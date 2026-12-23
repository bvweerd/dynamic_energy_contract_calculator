"""Sensors that add up costs: fixed costs, totals and the solar bonus."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from homeassistant.components.sensor import SensorExtraStoredData
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.event import (
    async_track_state_change_event,
)
from homeassistant.util import dt as dt_util

from .const import (
    DOMAIN,
)
from .contract import (
    parse_contract_date,
)
from .entity import BaseUtilitySensor, DynamicEnergySensor
from .netting import NettingTracker, netting_in_force
from .solar_bonus import SolarBonusTracker
from .storage_tax import StorageTaxTracker

_LOGGER = logging.getLogger(__name__)


def _build_netting_attributes(
    tracker: NettingTracker | None,
) -> dict[str, float | bool]:
    if tracker is None:
        return {"netting_enabled": False}
    balances = tracker.tax_balance_per_sensor
    total_balance = round(sum(balances.values()), 8)
    return {
        "netting_enabled": netting_in_force(),
        "netting_net_consumption_kwh": round(tracker.net_consumption_kwh, 8),
        "netting_tax_balance_eur": total_balance,
    }


class NettingStatusMixin:
    _netting_tracker: NettingTracker | None

    def _update_netting_attributes(self) -> None:
        self._attr_extra_state_attributes = _build_netting_attributes(
            self._netting_tracker
        )


class SolarBonusStatusSensor(BaseUtilitySensor):
    """Sensor showing solar bonus statistics."""

    def __init__(
        self,
        hass: HomeAssistant,
        name: str,
        unique_id: str,
        device: DeviceInfo,
        solar_bonus_tracker: SolarBonusTracker,
    ):
        super().__init__(
            name=name,
            unique_id=unique_id,
            unit="€",
            device_class=None,
            icon="mdi:solar-power",
            visible=True,
            device=device,
            translation_key="solar_bonus_total",
        )
        self.hass = hass
        self._solar_bonus_tracker = solar_bonus_tracker

    # The value mirrors the tracker, which follows its own limit period. A
    # contract-year reset must not zero it while the tracker keeps counting.
    _resets_with_contract_year = False

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            self._solar_bonus_tracker.async_add_listener(self._handle_tracker_update)
        )

    @callback
    def _handle_tracker_update(self) -> None:
        self.async_schedule_update_ha_state(True)

    async def async_reset(self) -> None:
        """Show the tracker's value; resetting the tracker is done separately."""
        await self.async_update()
        self.async_write_ha_state()

    async def async_update(self) -> None:
        """Update sensor with current solar bonus stats."""
        self._attr_native_value = self._solar_bonus_tracker.total_bonus_euro
        self._attr_extra_state_attributes = {
            "year_production_kwh": round(
                self._solar_bonus_tracker.year_production_kwh, 2
            ),
            "total_bonus_euro": round(self._solar_bonus_tracker.total_bonus_euro, 2),
        }


class StorageTaxCorrectionSensor(BaseUtilitySensor):
    """Estimated energy tax correction for a home battery.

    The tracker holds the value; resets and corrections go to the tracker.
    """

    # The tracker is reset with the contract year, also when this sensor is not
    _resets_with_contract_year = False

    def __init__(
        self, unique_id: str, device: DeviceInfo, tracker: StorageTaxTracker
    ) -> None:
        super().__init__(
            name=None,
            unique_id=unique_id,
            unit="€",
            device_class=None,
            icon="mdi:home-battery",
            visible=True,
            device=device,
            translation_key="storage_tax_correction",
        )
        self._tracker = tracker

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        await self.async_update()
        self.async_on_remove(self._tracker.async_add_listener(self._handle_update))

    @callback
    def _handle_update(self) -> None:
        self.async_schedule_update_ha_state(True)

    async def async_reset(self) -> None:
        await self.async_set_value(0.0)

    async def async_set_value(self, value: float) -> None:
        self._tracker.async_set_total(value)
        await super().async_set_value(value)

    async def async_update(self) -> None:
        self._attr_native_value = self._tracker.total_euro
        self._attr_extra_state_attributes = {
            "estimate": True,
            "active": self._tracker.active,
            "corrected_kwh": round(self._tracker.total_kwh, 3),
            "battery_grid_kwh": round(self._tracker.grid_content, 3),
            "battery_solar_kwh": round(self._tracker.solar_content, 3),
            "included_in_total": self._tracker.in_total,
        }


class TotalCostSensor(NettingStatusMixin, BaseUtilitySensor):
    def __init__(
        self,
        hass: HomeAssistant,
        name: str,
        unique_id: str,
        device: DeviceInfo,
        source_sensors: list[DynamicEnergySensor],
        netting_tracker: NettingTracker | None = None,
        storage_tax_tracker: StorageTaxTracker | None = None,
    ):
        super().__init__(
            name=None,
            unique_id=unique_id,
            unit="€",
            device_class=None,
            icon="mdi:scale-balance",
            visible=True,
            device=device,
            translation_key="net_total_cost",
        )
        self.hass = hass
        self._source_sensors = source_sensors
        self._netting_tracker = netting_tracker
        # Only set when the user wants the estimate in this total
        self._storage_tax_tracker = storage_tax_tracker
        self._update_netting_attributes()

    async def async_update(self) -> None:
        cost_total = 0.0
        profit_total = 0.0

        for entity in self._source_sensors:
            if entity.mode == "cost_total":
                try:
                    cost_total += float(entity.native_value or 0.0)
                except ValueError:
                    continue
            elif entity.mode == "profit_total":
                try:
                    profit_total += float(entity.native_value or 0.0)
                except ValueError:
                    continue
        if self._storage_tax_tracker is not None:
            profit_total += self._storage_tax_tracker.total_euro
        _LOGGER.debug("Aggregated cost=%s profit=%s", cost_total, profit_total)
        self._attr_native_value = round(cost_total - profit_total, 8)
        self._update_netting_attributes()

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        for entity in self._source_sensors:
            if entity.entity_id:
                self.async_on_remove(
                    async_track_state_change_event(
                        self.hass,
                        entity.entity_id,
                        self._handle_input_event,
                    )
                )
        if self._storage_tax_tracker is not None:
            self.async_on_remove(
                self._storage_tax_tracker.async_add_listener(self._handle_storage_tax)
            )
        if self.platform is not None:
            await self.async_update()
            self.async_write_ha_state()

    @callback
    def _handle_storage_tax(self) -> None:
        self.async_schedule_update_ha_state(True)

    async def _handle_input_event(self, event: Event[EventStateChangedData]) -> None:
        _LOGGER.debug(
            "%s changed, updating %s", event.data.get("entity_id"), self.entity_id
        )
        await self.async_update()
        self.async_write_ha_state()


@dataclass
class DailyCostExtraStoredData(SensorExtraStoredData):
    """Restore data that also keeps the date the daily cost was last added."""

    last_charged_date: str | None

    def as_dict(self) -> dict[str, Any]:
        data = super().as_dict()
        data["last_charged_date"] = self.last_charged_date
        return data


class DailyCostSensor(BaseUtilitySensor):
    """Fixed costs that are added once per day, at midnight.

    The midnight addition is driven by the platform (see
    _async_setup_midnight_handler) so that a contract-year reset on the same
    midnight always runs first. Midnights missed while Home Assistant was not
    running are added when the sensor is restored.
    """

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._last_charged_date: date | None = None

    def _calculate_daily_cost(self) -> float:  # pragma: no cover - abstract
        raise NotImplementedError

    @property
    def extra_restore_state_data(self) -> DailyCostExtraStoredData:
        return DailyCostExtraStoredData(
            self.native_value,
            self.native_unit_of_measurement,
            self._last_charged_date.isoformat() if self._last_charged_date else None,
        )

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        today = dt_util.now().date()
        last_charged: date | None = None
        last_extra_data = await self.async_get_last_extra_data()
        if last_extra_data is not None:
            last_charged = parse_contract_date(
                last_extra_data.as_dict().get("last_charged_date")
            )
        # After a missed contract-year reset only the days of the new
        # contract year are still owed.
        if self._reset_on_restore is not None and (
            last_charged is None or last_charged < self._reset_on_restore
        ):
            last_charged = self._reset_on_restore - timedelta(days=1)
        if last_charged is None or last_charged > today:
            # First run (or a clock that went backwards): start counting from
            # today without charging for it, as before.
            self._last_charged_date = today
            return
        missed_days = (today - last_charged).days
        if missed_days > 0:
            _LOGGER.info(
                "Adding %d missed day(s) of fixed costs to %s",
                missed_days,
                self.entity_id,
            )
            self._attr_native_value += missed_days * self._calculate_daily_cost()
        self._last_charged_date = today

    async def _handle_daily_addition(self, now: datetime) -> None:
        if self._last_charged_date == now.date():
            return
        # More than one day when the host was suspended over a midnight
        days = 1
        if self._last_charged_date is not None:
            days = max(1, (now.date() - self._last_charged_date).days)
        addition = days * self._calculate_daily_cost()
        _LOGGER.debug(
            "Adding daily cost %s at %s to %s",
            addition,
            now,
            self.entity_id,
        )
        self._attr_native_value += addition
        self._last_charged_date = now.date()
        self._write_state_if_enabled()


class DailyElectricityCostSensor(NettingStatusMixin, DailyCostSensor):
    def __init__(
        self,
        hass: HomeAssistant,
        name: str,
        unique_id: str,
        price_settings: dict[str, float],
        device: DeviceInfo,
        netting_tracker: NettingTracker | None = None,
    ):
        super().__init__(
            name=None,
            unique_id=unique_id,
            unit="€",
            device_class=None,
            icon="mdi:currency-eur",
            visible=True,
            device=device,
            translation_key="daily_electricity_cost_total",
        )
        self.hass = hass
        self.price_settings = price_settings
        self._netting_tracker = netting_tracker
        self._update_netting_attributes()

    def _calculate_daily_cost(self) -> float:
        vat = self.price_settings.get("vat_percentage", 21.0)
        surcharge = self.price_settings.get(
            "per_day_grid_operator_electricity_connection_fee", 0.0
        )
        standing = self.price_settings.get(
            "per_day_supplier_electricity_standing_charge", 0.0
        )
        rebate = self.price_settings.get(
            "per_day_government_electricity_tax_rebate", 0.0
        )

        subtotal = surcharge + standing - rebate
        total = subtotal * (1 + vat / 100)
        _LOGGER.debug(
            "Daily electricity cost calc: surcharge=%s standing=%s rebate=%s vat=%s -> %s",
            surcharge,
            standing,
            rebate,
            vat,
            total,
        )
        return round(total, 8)

    async def async_update(self) -> None:
        self._update_netting_attributes()

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._update_netting_attributes()

    async def _handle_daily_addition(self, now: datetime) -> None:
        self._update_netting_attributes()
        await super()._handle_daily_addition(now)


class DailyGasCostSensor(DailyCostSensor):
    def __init__(
        self,
        hass: HomeAssistant,
        name: str,
        unique_id: str,
        price_settings: dict[str, float],
        device: DeviceInfo,
    ):
        super().__init__(
            name=None,
            unique_id=unique_id,
            unit="€",
            device_class=None,
            icon="mdi:currency-eur",
            visible=True,
            device=device,
            translation_key="daily_gas_cost_total",
        )
        self.hass = hass
        self.price_settings = price_settings

    def _calculate_daily_cost(self) -> float:
        vat = self.price_settings.get("vat_percentage", 21.0)
        standing = self.price_settings.get("per_day_supplier_gas_standing_charge", 0.0)
        surcharge = self.price_settings.get(
            "per_day_grid_operator_gas_connection_fee", 0.0
        )

        subtotal = standing + surcharge
        total = subtotal * (1 + vat / 100)
        _LOGGER.debug(
            "Daily gas cost calc: standing=%s surcharge=%s vat=%s -> %s",
            standing,
            surcharge,
            vat,
            total,
        )
        return round(total, 8)

    async def async_update(self) -> None:
        pass


class TotalEnergyCostSensor(NettingStatusMixin, BaseUtilitySensor):
    def __init__(
        self,
        hass: HomeAssistant,
        name: str,
        unique_id: str,
        net_cost_unique_id: str,
        fixed_cost_unique_ids: list[str],
        device: DeviceInfo,
        netting_tracker: NettingTracker | None = None,
    ):
        super().__init__(
            name=None,
            unique_id=unique_id,
            unit="€",
            device_class=None,
            icon="mdi:currency-eur",
            visible=True,
            device=device,
            translation_key="total_energy_cost",
        )
        self.hass = hass
        self.net_cost_unique_id = net_cost_unique_id
        self.fixed_cost_unique_ids = fixed_cost_unique_ids
        self.net_cost_entity_id: str | None = None
        self.fixed_cost_entity_ids: list[str] = []
        self._netting_tracker = netting_tracker
        self._update_netting_attributes()

    async def async_update(self) -> None:
        net_cost = 0.0
        fixed_cost = 0.0

        # Look the entity IDs up again: the user can rename them at any time
        if self.platform is not None:
            self._resolve_entity_ids()
        if self.net_cost_entity_id:
            net_state = self.hass.states.get(self.net_cost_entity_id)
        else:
            net_state = None
        if net_state and net_state.state not in ("unknown", "unavailable"):
            try:
                net_cost = float(net_state.state)
            except ValueError:
                pass

        for fid in self.fixed_cost_entity_ids:
            fixed_state = self.hass.states.get(fid)
            if fixed_state and fixed_state.state not in ("unknown", "unavailable"):
                try:
                    fixed_cost += float(fixed_state.state)
                except ValueError:
                    continue
        total = net_cost + fixed_cost
        _LOGGER.debug(
            "Total energy cost calc: net=%s fixed=%s -> %s",
            net_cost,
            fixed_cost,
            total,
        )
        self._attr_native_value = round(total, 8)
        self._update_netting_attributes()

    def _resolve_entity_ids(self) -> None:
        ent_reg = er.async_get(self.hass)
        self.net_cost_entity_id = ent_reg.async_get_entity_id(
            "sensor", DOMAIN, self.net_cost_unique_id
        )
        self.fixed_cost_entity_ids = [
            entity_id
            for uid in self.fixed_cost_unique_ids
            if (entity_id := ent_reg.async_get_entity_id("sensor", DOMAIN, uid))
        ]

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._resolve_entity_ids()

        for entity_id in [self.net_cost_entity_id, *self.fixed_cost_entity_ids]:
            if entity_id:
                self.async_on_remove(
                    async_track_state_change_event(
                        self.hass,
                        entity_id,
                        self._handle_input_event,
                    )
                )
        if self.platform is not None:
            await self.async_update()
            self.async_write_ha_state()

    async def _handle_input_event(self, event: Event[EventStateChangedData]) -> None:
        _LOGGER.debug(
            "Recalculating total energy cost due to %s", event.data.get("entity_id")
        )
        await self.async_update()
        self.async_write_ha_state()
