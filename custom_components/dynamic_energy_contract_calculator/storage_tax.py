"""Estimate of the energy tax on grid energy that a home battery feeds back.

From 1 January 2027 a supplier may leave energy that was taken from the grid,
only stored in a home battery and fed back through the same connection out of
the energy tax: https://zoek.officielebekendmakingen.nl/stcrt-2026-41157.html

The decree prescribes no calculation, so this is an estimate. Per quarter-hour:

- grid to battery = min(import, charge), the rest of the charge is solar energy;
- battery to grid = min(export, discharge), the rest is used at home.

A ledger keeps the grid and solar energy in the battery, after conversion
losses. Discharging takes both in proportion to their share. The correction is
the grid share of the energy fed back, times the energy tax.

Energy that cannot be placed in a quarter-hour (a meter or Home Assistant was
away) never earns a correction.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from datetime import date, datetime
from typing import Any

from homeassistant.const import (
    ATTR_UNIT_OF_MEASUREMENT,
    EVENT_HOMEASSISTANT_STOP,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import (
    Event,
    EventStateChangedData,
    HomeAssistant,
    State,
    callback,
)
from homeassistant.helpers.event import (
    async_track_state_change_event,
    async_track_time_change,
)
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import (
    DEFAULT_HOME_BATTERY,
    SOURCE_TYPE_CONSUMPTION,
    STORAGE_SAVE_DELAY_SECONDS,
    STORAGE_TAX_START,
    STORAGE_TAX_STORAGE_KEY_PREFIX,
    STORAGE_TAX_STORAGE_VERSION,
)
from .contract import parse_contract_date
from .entity import meter_unit_factor, parse_finite
from .netting import netting_in_force

_LOGGER = logging.getLogger(__name__)

IMPORT = "import"
EXPORT = "export"
CHARGE = "charge"
DISCHARGE = "discharge"
# Battery energy that cannot be placed in a quarter-hour
CHARGE_UNPLACED = "charge_unplaced"
DISCHARGE_UNPLACED = "discharge_unplaced"

_UNPLACED = {CHARGE: CHARGE_UNPLACED, DISCHARGE: DISCHARGE_UNPLACED}
_FLOWS = (IMPORT, EXPORT, CHARGE, DISCHARGE, CHARGE_UNPLACED, DISCHARGE_UNPLACED)

_QUARTER_SECONDS = 900
# A gap that started in an unknown quarter-hour
_GAP_UNKNOWN = -1


def _quarter(moment: datetime) -> int:
    """Return the number of the quarter-hour, in UTC so DST plays no part."""
    return int(moment.timestamp() // _QUARTER_SECONDS)


@dataclass
class _Meter:
    """The last reading of one cumulative meter."""

    reading: float | None = None  # kWh
    unit: str | None = None
    # Reading before the meter dropped, until it is clear whether that was a
    # reset or a glitch
    before_drop: float | None = None
    # Quarter-hour since which the meter gives no valid reading
    gap_since: int | None = None

    def measure(self, state: State) -> float:
        """Return the kWh since the previous reading and remember this one."""
        self.unit = state.attributes.get(ATTR_UNIT_OF_MEASUREMENT) or self.unit
        reading = parse_finite(state.state) * meter_unit_factor(
            SOURCE_TYPE_CONSUMPTION, self.unit
        )
        previous, self.reading = self.reading, reading
        if previous is None:
            return 0.0
        if reading < previous:
            if self.before_drop is None:
                self.before_drop = previous
            return 0.0
        if reading > previous and self.before_drop is not None:
            if reading >= self.before_drop:
                previous = self.before_drop
            self.before_drop = None
        return reading - previous


class StorageTaxTracker:
    """Estimate the energy tax correction for one config entry."""

    def __init__(
        self,
        hass: HomeAssistant,
        store: Store[dict[str, Any]],
        stored: Mapping[str, Any],
        battery: Mapping[str, Any],
        price_settings: Mapping[str, Any],
        import_meters: list[str],
        export_meters: list[str],
    ) -> None:
        self._hass = hass
        self._store = store
        self._battery = {**DEFAULT_HOME_BATTERY, **battery}
        self._price_settings = price_settings
        self._listeners: list[Callable[[], None]] = []
        self._unsubscribe: list[Callable[[], None]] = []
        start = parse_contract_date(self._battery["start_date"])
        self.start_date: date = max(start or STORAGE_TAX_START, STORAGE_TAX_START)

        self.total_kwh = float(stored.get("total_kwh", 0.0))
        self.total_euro = float(stored.get("total_euro", 0.0))
        self.grid_content = float(stored.get("grid_content", 0.0))
        self.solar_content = float(stored.get("solar_content", 0.0))
        self._quarter: int | None = stored.get("quarter")
        flows = stored.get("flows", {})
        self._flows = {flow: float(flows.get(flow, 0.0)) for flow in _FLOWS}

        # A set per flow, so a sensor that is listed twice counts once
        stored_meters = stored.get("meters", {})
        self._meters: dict[tuple[str, str], _Meter] = {
            (flow, entity_id): _Meter(**stored_meters.get(f"{flow} {entity_id}", {}))
            for flow, entity_ids in (
                (IMPORT, import_meters),
                (EXPORT, export_meters),
                (CHARGE, self._battery["charge_sensors"]),
                (DISCHARGE, self._battery["discharge_sensors"]),
            )
            for entity_id in sorted(set(entity_ids))
        }

    @classmethod
    async def async_create(
        cls,
        hass: HomeAssistant,
        entry_id: str,
        battery: Mapping[str, Any],
        price_settings: Mapping[str, Any],
        import_meters: list[str],
        export_meters: list[str],
    ) -> StorageTaxTracker:
        """Create a tracker and restore its state."""
        store: Store[dict[str, Any]] = Store(
            hass,
            STORAGE_TAX_STORAGE_VERSION,
            f"{STORAGE_TAX_STORAGE_KEY_PREFIX}_{entry_id}",
            private=True,
        )
        stored = await store.async_load() or {}
        return cls(
            hass, store, stored, battery, price_settings, import_meters, export_meters
        )

    @property
    def in_total(self) -> bool:
        """Return whether the user wants the correction in the net total."""
        return bool(self._battery["include_in_total"])

    @property
    def active(self) -> bool:
        """Return whether energy fed back right now can earn a correction."""
        return self._active_on(dt_util.now().date())

    def _active_on(self, day: date) -> bool:
        if self._price_settings.get("netting_enabled") and netting_in_force(
            self._hass, self._price_settings
        ):
            return False
        return day >= self.start_date

    # --- meter readings ----------------------------------------------------

    @callback
    def async_start(self) -> None:
        """Start following the meters."""
        self._advance()
        for (flow, entity_id), meter in self._meters.items():
            self._read(flow, meter, self._hass.states.get(entity_id))
        self._unsubscribe = [
            async_track_state_change_event(
                self._hass,
                {entity_id for _flow, entity_id in self._meters},
                self._handle_state,
            ),
            async_track_time_change(
                self._hass, self._handle_quarter, minute=(0, 15, 30, 45), second=5
            ),
            self._hass.bus.async_listen(EVENT_HOMEASSISTANT_STOP, self._handle_stop),
        ]
        self._save()

    @callback
    def _handle_state(self, event: Event[EventStateChangedData]) -> None:
        self._advance()
        for (flow, entity_id), meter in self._meters.items():
            if entity_id == event.data["entity_id"]:
                self._read(flow, meter, event.data["new_state"])

    @callback
    def _handle_quarter(self, now: datetime) -> None:
        self._advance()

    @callback
    def _handle_stop(self, event: Event) -> None:
        self._save()

    def _read(self, flow: str, meter: _Meter, state: State | None) -> None:
        assert self._quarter is not None  # set by _advance
        try:
            if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
                raise ValueError("no reading")
            delta = meter.measure(state)
        except ValueError:
            if meter.gap_since is None:
                meter.gap_since = self._quarter
            return
        gap_since, meter.gap_since = meter.gap_since, None
        if gap_since is None or gap_since == self._quarter:
            self._flows[flow] += delta
        elif flow in _UNPLACED:
            self._flows[_UNPLACED[flow]] += delta

    @callback
    def _advance(self) -> None:
        """Settle the quarter-hour that ended, if any."""
        now = _quarter(dt_util.utcnow())
        if now == self._quarter:
            return
        if self._quarter is not None:
            self._settle(self._quarter)
            if now != self._quarter + 1 or not self._unsubscribe:
                # A restart or a suspended host: the next reading of each meter
                # covers more than one quarter-hour
                for meter in self._meters.values():
                    meter.gap_since = _GAP_UNKNOWN
        self._quarter = now
        self._save()

    # --- the ledger --------------------------------------------------------

    def _settle(self, quarter: int) -> None:
        flows, self._flows = self._flows, dict.fromkeys(_FLOWS, 0.0)
        start = dt_util.as_local(dt_util.utc_from_timestamp(quarter * _QUARTER_SECONDS))
        if not self._active_on(start.date()):
            self.grid_content = self.solar_content = 0.0
            return

        from_grid = min(flows[IMPORT], flows[CHARGE])
        from_solar = flows[CHARGE] - from_grid + flows[CHARGE_UNPLACED]
        # Unplaced energy left the battery earlier than this quarter's charge
        self._take(flows[DISCHARGE_UNPLACED])
        self._put(from_grid, from_solar)
        grid_taken = self._take(flows[DISCHARGE])
        if flows[DISCHARGE] <= 0:
            return
        to_grid = min(flows[EXPORT], flows[DISCHARGE])
        kwh = grid_taken * to_grid / flows[DISCHARGE]
        if kwh <= 0:
            return
        rate = self._price_settings.get("per_unit_government_electricity_tax", 0.0)
        if self._battery["include_vat"]:
            rate *= 1 + self._price_settings.get("vat_percentage", 21.0) / 100
        self.total_kwh += kwh
        self.total_euro += kwh * rate
        _LOGGER.debug("Storage tax correction: %.4f kWh at %.5f", kwh, rate)
        self._notify()

    def _put(self, grid: float, solar: float) -> None:
        """Store energy, minus the losses of the whole cycle."""
        efficiency = self._battery["efficiency"] / 100
        self.grid_content += grid * efficiency
        self.solar_content += solar * efficiency
        capacity = self._battery["capacity"]
        content = self.grid_content + self.solar_content
        if 0 < capacity < content:
            self.grid_content *= capacity / content
            self.solar_content *= capacity / content

    def _take(self, kwh: float) -> float:
        """Take energy in proportion to the content; return the grid part."""
        content = self.grid_content + self.solar_content
        if kwh <= 0 or content <= 0:
            return 0.0
        share = min(1.0, kwh / content)
        grid = self.grid_content * share
        self.grid_content -= grid
        self.solar_content -= self.solar_content * share
        return grid

    # --- totals, storage and listeners ---------------------------------------

    @callback
    def async_set_total(self, euro: float) -> None:
        """Set the total. Zero is a reset, which leaves the battery content."""
        # At midnight the last quarter-hour still belongs to the old total
        self._advance()
        self.total_euro = euro
        if euro == 0:
            self.total_kwh = 0.0
        self._save()
        self._notify()

    @callback
    def async_add_listener(self, listener: Callable[[], None]) -> Callable[[], None]:
        """Call *listener* when the total changes; returns the unsubscriber."""
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    def _notify(self) -> None:
        for listener in list(self._listeners):
            listener()

    def _data_to_save(self) -> dict[str, Any]:
        return {
            "total_kwh": self.total_kwh,
            "total_euro": self.total_euro,
            "grid_content": self.grid_content,
            "solar_content": self.solar_content,
            "quarter": self._quarter,
            "flows": self._flows,
            "meters": {
                f"{flow} {entity_id}": asdict(meter)
                for (flow, entity_id), meter in self._meters.items()
            },
        }

    def _save(self) -> None:
        """Save once per quarter-hour, not per reading.

        Totals and readings are in one file, so after a crash both go back to
        the same moment and nothing is counted twice.
        """
        self._store.async_delay_save(self._data_to_save, STORAGE_SAVE_DELAY_SECONDS)

    async def async_flush(self) -> None:
        """Stop following the meters and write the state now."""
        for unsubscribe in self._unsubscribe:
            unsubscribe()
        self._unsubscribe = []
        await self._store.async_save(self._data_to_save())
