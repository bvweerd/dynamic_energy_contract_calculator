from __future__ import annotations

import logging
import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.components.sensor import (
    RestoreSensor,
    SensorDeviceClass,
    SensorExtraStoredData,
    SensorStateClass,
)
from homeassistant.const import (
    ATTR_UNIT_OF_MEASUREMENT,
    UnitOfEnergy,
    UnitOfVolume,
)
from homeassistant.core import Event, EventStateChangedData, HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import EnergyConverter, VolumeConverter

from .const import (
    SOLAR_BONUS_BASE_MARKET_PLUS_MARKUP,
    SOLAR_BONUS_WINDOW_SUNRISE_SUNSET,
    SOURCE_TYPE_CONSUMPTION,
    SOURCE_TYPE_GAS,
    SOURCE_TYPE_PRODUCTION,
)
from .netting import KWH_SPLIT_MODES
from .repair import async_clear_issue, async_report_issue
from .solar_bonus import markup_follows_bonus, solar_bonus_void

if TYPE_CHECKING:  # pragma: no cover - runtime import would create a cycle
    from .netting import NettingTracker
    from .solar_bonus import SolarBonusTracker

_LOGGER = logging.getLogger(__name__)

# Seconds to wait before creating an unavailable issue
UNAVAILABLE_GRACE_SECONDS = 60

PRICE_PROBLEM_UNAVAILABLE = "unavailable"
PRICE_PROBLEM_INVALID = "invalid"


def parse_finite(value: str) -> float:
    """Parse a sensor state, rejecting "nan" and "inf" with a ValueError.

    float() accepts both, and adding either to a total destroys it for good.
    """
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"not a finite number: {value}")
    return number


def meter_unit_factor(source_type: str, unit: str | None) -> float:
    """Return the factor from the meter's unit to kWh (or m³ for gas)."""
    if source_type == SOURCE_TYPE_GAS:
        if unit in VolumeConverter.VALID_UNITS:
            return VolumeConverter.convert(1.0, unit, UnitOfVolume.CUBIC_METERS)
    elif unit in EnergyConverter.VALID_UNITS:
        return EnergyConverter.convert(1.0, unit, UnitOfEnergy.KILO_WATT_HOUR)
    return 1.0


def read_price_sum(
    hass: HomeAssistant, sensor_ids: Sequence[str]
) -> tuple[float | None, dict[str, str]]:
    """Return the summed state of all price sensors and any problems found.

    The configured price is the sum of every price sensor, for example a
    market price plus a surcharge sensor. A partial sum is a wrong price, so
    the sum is None as soon as one sensor is missing, unavailable or not
    numeric. The second value maps each such sensor to
    PRICE_PROBLEM_UNAVAILABLE or PRICE_PROBLEM_INVALID.
    """
    total = 0.0
    problems: dict[str, str] = {}
    for sensor_id in sensor_ids:
        state = hass.states.get(sensor_id)
        if state is None or state.state in ("unknown", "unavailable"):
            problems[sensor_id] = PRICE_PROBLEM_UNAVAILABLE
            continue
        try:
            total += parse_finite(state.state)
        except (ValueError, TypeError):
            problems[sensor_id] = PRICE_PROBLEM_INVALID
    if problems or not sensor_ids:
        return None, problems
    return total, problems


@dataclass
class DynamicEnergyExtraStoredData(SensorExtraStoredData):
    """Restore data that also keeps the last energy meter reading."""

    last_energy: float | None
    last_energy_unit: str | None = None

    def as_dict(self) -> dict[str, Any]:
        data = super().as_dict()
        data["last_energy"] = self.last_energy
        data["last_energy_unit"] = self.last_energy_unit
        return data


class BaseUtilitySensor(RestoreSensor):
    _attr_native_value: float  # narrow the base class StateType to float
    # Whether this is a meter that starts again from zero each contract year
    _resets_with_contract_year = True
    # Set by the platform when a contract-year reset was missed while Home
    # Assistant was not running: the anniversary of that reset.
    _reset_on_restore: date | None = None

    def __init__(
        self,
        name: str | None,
        unique_id: str,
        unit: str,
        device_class: SensorDeviceClass | str | None,
        icon: str,
        visible: bool,
        device: DeviceInfo | None = None,
        translation_key: str | None = None,
    ):
        if name is not None:
            self._attr_name = name
        self._attr_translation_key = translation_key
        self._attr_has_entity_name = translation_key is not None
        self._attr_unique_id = unique_id
        self._attr_native_unit_of_measurement = unit
        if device_class is not None and not isinstance(device_class, SensorDeviceClass):
            device_class = SensorDeviceClass(device_class)
        self._attr_device_class = device_class
        self._attr_state_class = SensorStateClass.TOTAL
        self._attr_native_value = 0.0
        self._attr_available = True
        self._attr_icon = icon
        self._attr_entity_registry_enabled_default = visible
        self._attr_device_info = device

    @property
    def native_value(self) -> float:
        return round(self._attr_native_value or 0.0, 8)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        await self._async_restore_value()
        if self._reset_on_restore is not None:
            _LOGGER.debug("Restoring %s as zero for a missed reset", self.entity_id)
            self._attr_native_value = 0.0

    async def _async_restore_value(self) -> None:
        # Use RestoreSensor data first: this preserves the numeric value even when
        # the sensor was "unavailable" at shutdown (e.g. price sensor was down).
        last_sensor_data = await self.async_get_last_sensor_data()
        if last_sensor_data is not None and last_sensor_data.native_value is not None:
            try:
                self._attr_native_value = float(str(last_sensor_data.native_value))
                return
            except (ValueError, TypeError):
                pass
        # Fallback: use state machine value (works when sensor was available at shutdown)
        last_state = await self.async_get_last_state()
        if last_state is not None and last_state.state not in (
            "unknown",
            "unavailable",
        ):
            try:
                self._attr_native_value = float(last_state.state)
            except ValueError:
                self._attr_native_value = 0.0

    def _write_state_if_enabled(self) -> None:
        """Write the state, unless the entity is disabled in the registry.

        Home Assistant clears hass on a disabled entity; writing its state
        raises and would stop the reset or midnight run for all others.
        """
        if self.hass:
            self.async_write_ha_state()

    async def async_reset(self) -> None:
        """Reset the sensor value to zero."""
        self._attr_native_value = 0.0
        self._write_state_if_enabled()

    async def async_set_value(self, value: float) -> None:
        """Set the sensor to a specific value."""
        self._attr_native_value = round(value, 8)
        self._write_state_if_enabled()


class DynamicEnergySensor(BaseUtilitySensor):
    def __init__(
        self,
        hass: HomeAssistant,
        name: str,
        unique_id: str,
        energy_sensor: str,
        source_type: str,
        price_settings: dict[str, float],
        price_sensor: str | list[str] | None = None,
        mode: str = "kwh_total",
        unit: str = UnitOfEnergy.KILO_WATT_HOUR,
        device_class: SensorDeviceClass | str | None = None,
        icon: str = "mdi:flash",
        visible: bool = True,
        device: DeviceInfo | None = None,
        netting_tracker: NettingTracker | None = None,
        solar_bonus_tracker: SolarBonusTracker | None = None,
    ):
        super().__init__(
            None,
            unique_id,
            unit=unit,
            device_class=device_class,
            icon=icon,
            visible=visible,
            device=device,
            translation_key=mode,
        )
        # TOTAL_INCREASING is used for all sensor modes, including cost/profit sensors.
        # Rationale: on an unclean shutdown (power interrupt), the .storage/core.restore_state
        # file can be corrupted, causing async_get_last_state() to return None and the
        # sensor to start at 0. With TOTAL_INCREASING, HA's long-term statistics (LTS)
        # recorder detects the drop as a "meter reset" and adds the previous accumulated
        # value to its running sum, so the energy dashboard shows a continuous total.
        # With TOTAL, a reset to 0 would be taken at face value and history would be lost.
        # Trade-off: set_meter_value or tax adjustments that lower the value will also be
        # interpreted as a reset by LTS, causing double-counting in statistics.
        self._attr_state_class = SensorStateClass.TOTAL_INCREASING
        self.hass = hass
        self.energy_sensor = energy_sensor
        if isinstance(price_sensor, list):
            self.price_sensors = price_sensor
        elif price_sensor is None:
            self.price_sensors = []
        else:
            self.price_sensors = [price_sensor]
        self.price_sensor = self.price_sensors[0] if self.price_sensors else None
        self.input_sensors = [energy_sensor] + self.price_sensors
        self.mode = mode
        self.source_type = source_type
        self.price_settings = price_settings
        self._netting_tracker = netting_tracker
        self._solar_bonus_tracker = solar_bonus_tracker
        # Last meter reading, in the meter's own unit
        self._last_energy: float | None = None
        self._last_energy_unit: str | None = None
        # Reading before the meter last dropped, until the next reading shows
        # whether the drop was a reset or a glitch
        self._reading_before_drop: float | None = None
        self._energy_unavailable_since: datetime | None = None
        self._price_unavailable_since: datetime | None = None

    @property
    def _uses_netting(self) -> bool:
        return (
            self._netting_tracker is not None
            and self.source_type == SOURCE_TYPE_CONSUMPTION
            and self.mode == "cost_total"
        )

    @property
    def _uses_netting_kwh_split(self) -> bool:
        return (
            self._netting_tracker is not None
            and self.source_type == SOURCE_TYPE_CONSUMPTION
            and self.mode in KWH_SPLIT_MODES
        )

    @property
    def extra_restore_state_data(self) -> DynamicEnergyExtraStoredData:
        """Keep the meter baseline so a restart does not drop the next delta."""
        return DynamicEnergyExtraStoredData(
            self.native_value,
            self.native_unit_of_measurement,
            self._last_energy,
            self._last_energy_unit,
        )

    @property
    def _uses_netting_profit(self) -> bool:
        return (
            self._netting_tracker is not None
            and self.source_type == SOURCE_TYPE_CONSUMPTION
            and self.mode == "profit_total"
        )

    def _measure_delta(self, reading: float, unit: str | None) -> float:
        """Return the kWh or m³ since the last booked reading.

        The baseline only moves here for a first reading, a reset or a unit
        change; async_update advances it once the delta has been booked.
        """
        unit = unit or self._last_energy_unit
        factor = meter_unit_factor(self.source_type, unit)
        if self._last_energy is not None and unit != self._last_energy_unit:
            if self._last_energy_unit is not None:
                self._last_energy *= (
                    meter_unit_factor(self.source_type, self._last_energy_unit) / factor
                )
            self._reading_before_drop = None
        self._last_energy_unit = unit

        if self._last_energy is None:
            self._last_energy = reading
            return 0.0
        if reading < self._last_energy:
            # Meter reset: measure from the new value. Remember the old one,
            # because some meters briefly report 0 and then recover.
            if self._reading_before_drop is None:
                self._reading_before_drop = self._last_energy
            self._last_energy = reading
            return 0.0
        if reading > self._last_energy and self._reading_before_drop is not None:
            if reading >= self._reading_before_drop:
                # Back at the old level in one step: a glitch, not a reset
                self._last_energy = self._reading_before_drop
            self._reading_before_drop = None
        return (reading - self._last_energy) * factor

    async def async_update(self) -> None:
        _LOGGER.debug(
            "Updating %s (mode=%s) using %s",
            self.entity_id,
            self.mode,
            self.energy_sensor,
        )
        if self.source_type == SOURCE_TYPE_GAS:
            markup_consumption = self.price_settings.get(
                "per_unit_supplier_gas_markup", 0.0
            )
            markup_production = 0.0
            tax = self.price_settings.get("per_unit_government_gas_tax", 0.0)
        else:
            markup_consumption = self.price_settings.get(
                "per_unit_supplier_electricity_markup", 0.0
            )
            markup_production = self.price_settings.get(
                "per_unit_supplier_electricity_production_markup", 0.0
            )
            tax = self.price_settings.get("per_unit_government_electricity_tax", 0.0)

        vat_factor = self.price_settings.get("vat_percentage", 21.0) / 100.0 + 1.0

        energy_state = self.hass.states.get(self.energy_sensor)
        if energy_state is None or energy_state.state in ("unknown", "unavailable"):
            self._attr_available = False
            if self._energy_unavailable_since is None:
                self._energy_unavailable_since = dt_util.now()
            if dt_util.now() - self._energy_unavailable_since >= timedelta(
                seconds=UNAVAILABLE_GRACE_SECONDS
            ):
                _LOGGER.warning("Energy source %s is unavailable", self.energy_sensor)
                async_report_issue(
                    self.hass,
                    f"energy_unavailable_{self.energy_sensor}",
                    "energy_source_unavailable",
                    {"sensor": self.energy_sensor},
                )
            return
        self._attr_available = True
        if self._energy_unavailable_since is not None:
            async_clear_issue(self.hass, f"energy_unavailable_{self.energy_sensor}")
            async_clear_issue(self.hass, f"energy_invalid_{self.energy_sensor}")
            self._energy_unavailable_since = None

        try:
            current_energy = parse_finite(energy_state.state)
        except ValueError:
            self._attr_available = False
            if self._energy_unavailable_since is None:
                self._energy_unavailable_since = dt_util.now()
            if dt_util.now() - self._energy_unavailable_since >= timedelta(
                seconds=UNAVAILABLE_GRACE_SECONDS
            ):
                _LOGGER.warning(
                    "Energy source %s has invalid state", self.energy_sensor
                )
                async_report_issue(
                    self.hass,
                    f"energy_invalid_{self.energy_sensor}",
                    "energy_source_unavailable",
                    {"sensor": self.energy_sensor},
                )
            return

        delta = self._measure_delta(
            current_energy, energy_state.attributes.get(ATTR_UNIT_OF_MEASUREMENT)
        )

        _LOGGER.debug(
            "Current energy=%s, Last energy=%s, Delta=%s",
            current_energy,
            self._last_energy,
            delta,
        )

        if self.mode not in ("kwh_total", "m3_total") and not self.price_sensors:
            _LOGGER.debug(
                "Skipping update for %s due to missing price sensor", self.entity_id
            )
            self._attr_available = False
            return

        if self.mode in ("kwh_total", "m3_total"):
            self._attr_native_value += delta
            self._last_energy = current_energy
        elif self.price_sensors:
            total_price_or_none, problems = read_price_sum(
                self.hass, self.price_sensors
            )
            if total_price_or_none is None:
                for sensor_id, problem in problems.items():
                    _LOGGER.warning("Price sensor %s is %s", sensor_id, problem)
                self._attr_available = False
                if self._price_unavailable_since is None:
                    self._price_unavailable_since = dt_util.now()
                if dt_util.now() - self._price_unavailable_since >= timedelta(
                    seconds=UNAVAILABLE_GRACE_SECONDS
                ):
                    for sensor_id, problem in problems.items():
                        async_report_issue(
                            self.hass,
                            f"price_{problem}_{sensor_id}",
                            "price_sensor_unavailable",
                            {"sensor": sensor_id},
                        )
                return
            total_price = total_price_or_none
            self._attr_available = True
            if self._price_unavailable_since is not None:
                for sensor_id in self.price_sensors:
                    async_clear_issue(
                        self.hass, f"price_{PRICE_PROBLEM_UNAVAILABLE}_{sensor_id}"
                    )
                    async_clear_issue(
                        self.hass, f"price_{PRICE_PROBLEM_INVALID}_{sensor_id}"
                    )
                self._price_unavailable_since = None

            # The delta is consumed below; only advance the baseline now so
            # that the early return above (no valid price) keeps the delta
            # pending until the price sensors recover instead of dropping it.
            self._last_energy = current_energy

            adjusted_value = None
            taxable_value = 0.0
            # Solar bonus and netting tax credit for production. Kept separate
            # from adjusted_value: the sign of adjusted_value decides whether
            # the energy itself is cost or profit, while these credits are
            # always earned and always belong to the profit sensor.
            bonus_and_credit = 0.0
            # kWh already classified by the netting cost sensor (see
            # NettingTracker.async_add_pending_kwh).
            netted_kwh: float | None = None

            if self.source_type == SOURCE_TYPE_GAS:
                unit_price = (total_price + markup_consumption + tax) * vat_factor
                value = delta * unit_price
                adjusted_value = value
            elif self.source_type == SOURCE_TYPE_CONSUMPTION:
                gross_unit_price = (total_price + markup_consumption + tax) * vat_factor
                base_unit_price = (total_price + markup_consumption) * vat_factor
                tax_unit_price = tax * vat_factor
                value = delta * gross_unit_price

                if self._uses_netting:
                    netting_tracker = self._netting_tracker
                    assert netting_tracker is not None  # guaranteed by _uses_netting
                    base_value = delta * base_unit_price
                    (
                        _,
                        taxable_value,
                    ) = await netting_tracker.async_record_consumption(
                        self, delta, tax_unit_price
                    )
                    adjusted_value = base_value + taxable_value
                    # Only this sensor knows the netted value, so it decides
                    # for the kWh-split sensors whether this delta was a cost
                    # or a payout.
                    await netting_tracker.async_add_pending_kwh(
                        self.energy_sensor,
                        "kwh_during_cost_total"
                        if adjusted_value >= 0
                        else "kwh_during_profit_total",
                        delta,
                    )
                    if adjusted_value < 0:
                        # A negative netted value is a payout; the cost sensor
                        # cannot book it, so hand it to the profit sensor of
                        # the same energy source via the tracker.
                        await netting_tracker.async_add_pending_profit(
                            self.energy_sensor, -adjusted_value
                        )
                elif self._uses_netting_profit:
                    netting_tracker = self._netting_tracker
                    assert netting_tracker is not None
                    # With netting, the consumption profit comes from the
                    # netted value handed off by the cost sensor. The gross
                    # price would wrongly include energy tax that netting
                    # does not charge while the balance is negative.
                    adjusted_value = -await netting_tracker.async_claim_pending_profit(
                        self.energy_sensor
                    )
                elif self._uses_netting_kwh_split:
                    netting_tracker = self._netting_tracker
                    assert netting_tracker is not None
                    netted_kwh = await netting_tracker.async_claim_pending_kwh(
                        self.energy_sensor, self.mode
                    )
                    adjusted_value = value
                else:
                    adjusted_value = value
            elif self.source_type == SOURCE_TYPE_PRODUCTION:
                production_vat = (
                    vat_factor
                    if self.price_settings.get("production_price_include_vat", True)
                    else 1.0
                )
                markup_kwh: float | None = None
                if self._solar_bonus_tracker is not None and markup_follows_bonus(
                    self.price_settings
                ):
                    markup_kwh = self._solar_bonus_tracker.markup_kwh(
                        self.energy_sensor,
                        energy_state.last_updated,
                        delta,
                        self.price_settings,
                    )
                if markup_kwh is None:
                    unit_price = (total_price + markup_production) * production_vat
                    value = delta * unit_price
                else:
                    unit_price = total_price * production_vat
                    value = (
                        delta * total_price + markup_kwh * markup_production
                    ) * production_vat
                adjusted_value = value

                # Calculate solar bonus if enabled
                solar_bonus_amount = 0.0
                if (
                    self.mode == "profit_total"
                    and self._solar_bonus_tracker is not None
                    and self.price_settings.get("solar_bonus_enabled", False)
                ):
                    bonus_percentage = self.price_settings.get(
                        "solar_bonus_percentage", 10.0
                    )
                    annual_limit = self.price_settings.get(
                        "solar_bonus_annual_kwh_limit", 7500.0
                    )

                    (
                        solar_bonus_amount,
                        eligible_kwh,
                    ) = await self._solar_bonus_tracker.async_calculate_bonus(
                        delta_kwh=delta,
                        base_price=total_price,
                        production_markup=markup_production,
                        bonus_percentage=bonus_percentage,
                        annual_limit_kwh=annual_limit,
                        bonus_base=str(
                            self.price_settings.get(
                                "solar_bonus_base", SOLAR_BONUS_BASE_MARKET_PLUS_MARKUP
                            )
                        ),
                        window_mode=str(
                            self.price_settings.get(
                                "solar_bonus_window_mode",
                                SOLAR_BONUS_WINDOW_SUNRISE_SUNSET,
                            )
                        ),
                        start_hour=self.price_settings.get(
                            "solar_bonus_start_hour", 6.0
                        ),
                        end_hour=self.price_settings.get("solar_bonus_end_hour", 22.0),
                        annual_limit_euro=self.price_settings.get(
                            "solar_bonus_annual_euro_limit", 0.0
                        ),
                        limits_markup=markup_kwh is not None,
                        void=solar_bonus_void(self.price_settings),
                    )
                    if markup_kwh is not None:
                        self._solar_bonus_tracker.remember_markup_kwh(
                            self.energy_sensor,
                            energy_state.last_updated,
                            delta,
                            markup_kwh,
                        )

                    if solar_bonus_amount > 0:
                        bonus_and_credit += solar_bonus_amount
                        _LOGGER.debug(
                            "Solar bonus: %.2f kWh eligible, %.4f EUR bonus added",
                            eligible_kwh,
                            solar_bonus_amount,
                        )

                if self.mode == "profit_total" and self._netting_tracker is not None:
                    # Record production for netting and add credited tax to value
                    (
                        _credited_kwh,
                        credited_value,
                        _,
                    ) = await self._netting_tracker.async_record_production(
                        delta, tax * vat_factor
                    )
                    bonus_and_credit += credited_value
            else:
                _LOGGER.error("Unknown source_type: %s", self.source_type)
                return

            if self.source_type == SOURCE_TYPE_CONSUMPTION:
                unit_price_for_log = (
                    total_price + markup_consumption + tax
                ) * vat_factor
            elif self.source_type == SOURCE_TYPE_GAS:
                unit_price_for_log = unit_price
            else:
                unit_price_for_log = unit_price

            _LOGGER.debug(
                "Calculated price for %s: base=%s markup_c=%s markup_p=%s tax=%s vat=%s -> %s",
                self.entity_id,
                total_price,
                markup_consumption,
                markup_production,
                tax,
                vat_factor,
                unit_price_for_log,
            )
            _LOGGER.debug(
                "Delta: %5f, Unit price: %5f, Raw value: %5f, Adjusted value: %5f",
                delta,
                unit_price_for_log,
                value,
                adjusted_value,
            )

            # Consumed energy is a cost at a non-negative value; produced
            # energy is a cost only at a negative value (paying to feed in).
            if self.source_type == SOURCE_TYPE_PRODUCTION:
                energy_is_cost = adjusted_value < 0
            else:
                energy_is_cost = adjusted_value >= 0

            if netted_kwh is not None:
                self._attr_native_value += netted_kwh
            elif self.mode == "cost_total":
                if energy_is_cost:
                    self._attr_native_value += abs(adjusted_value)
            elif self.mode == "profit_total":
                if not energy_is_cost:
                    self._attr_native_value += abs(adjusted_value)
                if self.source_type == SOURCE_TYPE_PRODUCTION:
                    # Bonus and netting credit are earned regardless of the
                    # sign of the energy value itself. A negative energy value
                    # is already booked on the cost sensor; folding the credit
                    # into it here would double count that negative value.
                    self._attr_native_value += bonus_and_credit
            elif self.mode == "kwh_during_cost_total":
                if energy_is_cost:
                    self._attr_native_value += delta
            elif self.mode == "kwh_during_profit_total" and not energy_is_cost:
                self._attr_native_value += delta

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()

        last_extra_data = await self.async_get_last_extra_data()
        if last_extra_data is not None:
            stored = last_extra_data.as_dict()
            last_energy = stored.get("last_energy")
            self._last_energy_unit = stored.get("last_energy_unit")
            try:
                self._last_energy = (
                    float(last_energy) if last_energy is not None else None
                )
            except (TypeError, ValueError):
                self._last_energy = None

        if self._uses_netting:
            netting_tracker = self._netting_tracker
            assert netting_tracker is not None  # guaranteed by _uses_netting
            await netting_tracker.async_register_sensor(self)

        for entity_id in self.input_sensors:
            self.async_on_remove(
                async_track_state_change_event(
                    self.hass,
                    entity_id,
                    self._handle_input_event,
                )
            )

    async def _handle_input_event(self, event: Event[EventStateChangedData]) -> None:
        new_state = event.data.get("new_state")
        if new_state is not None and new_state.state not in ("unknown", "unavailable"):
            _LOGGER.debug(
                "State change detected for %s: %s",
                self.energy_sensor,
                new_state.state,
            )
        await self.async_update()
        self.async_write_ha_state()

    async def async_will_remove_from_hass(self) -> None:
        if self._uses_netting:
            netting_tracker = self._netting_tracker
            assert netting_tracker is not None  # guaranteed by _uses_netting
            await netting_tracker.async_unregister_sensor(self)
        await super().async_will_remove_from_hass()

    async def async_reset(self) -> None:
        # Note: Do NOT reset netting here - the netting tracker should be
        # reset separately via reset_all_meters service, not per-sensor reset.
        # This prevents netting from being reset multiple times when resetting
        # multiple sensors.
        await super().async_reset()

    async def async_set_value(self, value: float) -> None:
        # Note: Do NOT reset netting here - set_meter_value should only
        # change the sensor value, not affect the netting state
        await super().async_set_value(value)


__all__ = ["BaseUtilitySensor", "DynamicEnergySensor", "read_price_sum"]
