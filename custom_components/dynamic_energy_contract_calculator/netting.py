"""Helpers for handling netting, such as the Dutch salderingsregeling.

The Dutch netting regulation (salderingsregeling) allows consumers to offset
their electricity consumption against their production (e.g., from solar panels).
Energy tax is only charged on the NET consumption (consumption - production).

This implementation tracks consumption with historical tax rates, so that when
the tax rate changes mid-contract, the correct rate is applied to consumption
that occurred during each period. Production is credited against consumption
in FIFO order, ensuring accurate tax calculations.

The Dutch scheme ends on NETTING_END_DATE; other countries have their own end
date or none, see netting_end. From that day the tracker keeps its last balance, but consumption is taxed in full and production earns no tax credit.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING, Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import (
    CONF_NETTING_END_DATE,
    NETTING_END_DATE,
    NETTING_STORAGE_KEY_PREFIX,
    NETTING_STORAGE_VERSION,
    SOURCE_TYPE_CONSUMPTION,
    STORAGE_SAVE_DELAY_SECONDS,
)
from .contract import parse_contract_date

# Modes of the consumption sensors that split kWh by whether the netted value
# was a cost or a payout.
KWH_SPLIT_MODES = ("kwh_during_cost_total", "kwh_during_profit_total")

if TYPE_CHECKING:  # pragma: no cover
    from .entity import DynamicEnergySensor

_LOGGER = logging.getLogger(__name__)


def default_netting_end(hass: HomeAssistant) -> date | None:
    """Return the first day without netting for the country of the user.

    Only the Dutch scheme has a known end date for everybody. Without a country
    in Home Assistant, the time zone tells whether this is the Netherlands.
    """
    country = hass.config.country
    if country == "NL" or (not country and hass.config.time_zone == "Europe/Amsterdam"):
        return NETTING_END_DATE
    return None


def netting_end(hass: HomeAssistant, price_settings: Mapping[str, Any]) -> date | None:
    """Return the first day without netting, or None when it does not end."""
    if CONF_NETTING_END_DATE not in price_settings:
        return default_netting_end(hass)
    return parse_contract_date(price_settings[CONF_NETTING_END_DATE])


def netting_in_force(hass: HomeAssistant, price_settings: Mapping[str, Any]) -> bool:
    """Return whether the netting scheme still applies today (local date)."""
    end = netting_end(hass, price_settings)
    return end is None or dt_util.now().date() < end


@dataclass
class TaxContribution:
    """A record of taxable consumption with the rate at time of consumption.

    This allows accurate tax calculation when rates change mid-contract.
    Each contribution represents kWh consumed at a specific tax rate.
    """

    kwh: float
    tax_rate: float  # per_unit_government_electricity_tax at time of consumption
    vat_factor: float  # VAT multiplier (e.g., 1.21) at time of consumption

    @property
    def tax_amount(self) -> float:
        """Calculate the tax for this contribution (including VAT)."""
        return round(self.kwh * self.tax_rate * self.vat_factor, 8)

    def to_dict(self) -> dict[str, float]:
        """Serialize to dictionary for storage."""
        return {
            "kwh": round(self.kwh, 8),
            "tax_rate": self.tax_rate,
            "vat_factor": self.vat_factor,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TaxContribution:
        """Deserialize from dictionary."""
        return cls(
            kwh=float(data.get("kwh", 0.0)),
            tax_rate=float(data.get("tax_rate", 0.0)),
            vat_factor=float(data.get("vat_factor", 1.21)),
        )


class NettingTracker:
    """Coordinate netting adjustments across sensors.

    The tracker maintains:
    - net_consumption_kwh: The total net consumption (consumption - production)
    - tax_contributions: A FIFO queue of consumption records with historical rates

    When production occurs, it's credited against consumption in FIFO order,
    removing the corresponding tax contributions. This ensures that tax rates
    from when consumption occurred are used, even if rates change later.
    """

    def __init__(
        self,
        hass: HomeAssistant,
        entry_id: str,
        store: Store[dict[str, Any]],
        initial_state: dict[str, Any] | None,
        price_settings: dict[str, Any] | None = None,
    ) -> None:
        self._hass = hass
        self._lock = asyncio.Lock()
        self._store = store
        self._entry_id = entry_id
        self._net_consumption_kwh: float = 0.0
        self._tax_contributions: list[TaxContribution] = []
        self._sensors: dict[str, DynamicEnergySensor] = {}
        self._price_settings = price_settings or {}
        # Negative netted consumption values handed off by the cost sensor,
        # keyed by energy source entity_id, awaiting pickup by the matching
        # profit sensor.
        self._pending_profit: dict[str, float] = {}
        # kWh classified by the cost sensor from the netted value, keyed by
        # energy source and then by kWh-split mode, awaiting pickup by the
        # kwh_during_cost_total / kwh_during_profit_total sensors.
        self._pending_kwh: dict[str, dict[str, float]] = {}

        if initial_state:
            self._net_consumption_kwh = float(
                initial_state.get("net_consumption_kwh", 0.0)
            )
            pending = initial_state.get("pending_consumption_profit", {})
            if isinstance(pending, dict):
                for source_id, amount in pending.items():
                    try:
                        value = float(amount)
                    except (TypeError, ValueError):
                        continue
                    if value > 0:
                        self._pending_profit[str(source_id)] = value
            pending_kwh = initial_state.get("pending_consumption_kwh", {})
            if isinstance(pending_kwh, dict):
                for source_id, per_mode in pending_kwh.items():
                    if not isinstance(per_mode, dict):
                        continue
                    for mode, amount in per_mode.items():
                        try:
                            value = float(amount)
                        except (TypeError, ValueError):
                            continue
                        if mode in KWH_SPLIT_MODES and value > 0:
                            self._pending_kwh.setdefault(str(source_id), {})[mode] = (
                                value
                            )
            # Restore tax contributions from storage
            contributions_data = initial_state.get("tax_contributions", [])
            if isinstance(contributions_data, list):
                for entry in contributions_data:
                    if isinstance(entry, dict):
                        try:
                            contrib = TaxContribution.from_dict(entry)
                            if contrib.kwh > 0:
                                self._add_contribution(contrib)
                        except (TypeError, ValueError):
                            continue
            _LOGGER.debug(
                "Restored netting state: net_consumption_kwh=%.4f, %d tax contributions",
                self._net_consumption_kwh,
                len(self._tax_contributions),
            )

    @classmethod
    async def async_create(
        cls,
        hass: HomeAssistant,
        entry_id: str,
        price_settings: dict[str, Any] | None = None,
    ) -> NettingTracker:
        """Create a tracker and restore persisted state."""
        storage_key = f"{NETTING_STORAGE_KEY_PREFIX}_{entry_id}"
        store: Store[dict[str, Any]] = Store(
            hass,
            NETTING_STORAGE_VERSION,
            storage_key,
            private=True,
        )
        initial = await store.async_load() or {}
        return cls(hass, entry_id, store, initial, price_settings)

    def _add_contribution(self, contribution: TaxContribution) -> None:
        """Queue a contribution, merging it with the last one at equal rates.

        Meters report every few seconds. One entry per report would grow the
        queue, and the file it is saved to, by millions of entries a year.
        """
        if self._tax_contributions:
            last = self._tax_contributions[-1]
            if (last.tax_rate, last.vat_factor) == (
                contribution.tax_rate,
                contribution.vat_factor,
            ):
                last.kwh += contribution.kwh
                return
        self._tax_contributions.append(contribution)

    def update_price_settings(self, price_settings: dict[str, Any]) -> None:
        """Update the price settings (e.g., after config reload)."""
        self._price_settings = price_settings

    @property
    def in_force(self) -> bool:
        """Return whether netting still applies today."""
        return netting_in_force(self._hass, self._price_settings)

    @property
    def net_consumption_kwh(self) -> float:
        """Return the current net electricity consumption (kWh)."""
        return self._net_consumption_kwh

    @property
    def tax_rate(self) -> float:
        """Return the current energy tax rate per kWh (excluding VAT)."""
        return float(
            self._price_settings.get("per_unit_government_electricity_tax", 0.0)
        )

    @property
    def vat_factor(self) -> float:
        """Return the VAT multiplier (e.g., 1.21 for 21% VAT)."""
        vat_percentage = float(self._price_settings.get("vat_percentage", 21.0))
        return 1.0 + vat_percentage / 100.0

    @property
    def tax_balance(self) -> float:
        """Calculate the total energy tax from all contributions (including VAT).

        This sums the tax from all consumption records, each using the rate
        that was in effect when the consumption occurred. This ensures correct
        tax calculation even when rates change mid-contract.
        """
        return round(sum(c.tax_amount for c in self._tax_contributions), 8)

    @property
    def tax_balance_per_sensor(self) -> dict[str, float]:
        """Return tax balance distributed across registered consumption sensors.

        Only consumption cost sensors register with the tracker. For
        simplicity, the full balance is assigned to the first one.
        """
        consumption_sensors = [
            uid
            for uid, sensor in self._sensors.items()
            if sensor.source_type == SOURCE_TYPE_CONSUMPTION
        ]
        result = dict.fromkeys(consumption_sensors, 0.0)
        if consumption_sensors:
            result[consumption_sensors[0]] = self.tax_balance
        return result

    async def async_register_sensor(self, sensor: DynamicEnergySensor) -> None:
        """Register a cost sensor that participates in netting."""
        async with self._lock:
            uid = sensor.unique_id
            if uid is not None:
                self._sensors[uid] = sensor

    async def async_unregister_sensor(self, sensor: DynamicEnergySensor) -> None:
        """Remove a cost sensor from the tracker."""
        async with self._lock:
            uid = sensor.unique_id
            if uid is not None:
                self._sensors.pop(uid, None)

    async def async_reset_sensor(self, sensor: DynamicEnergySensor) -> None:
        """Reset is a no-op for individual sensors.

        Tax balance is calculated from the contributions queue.
        """

    async def async_record_consumption(
        self,
        sensor: DynamicEnergySensor,
        delta_kwh: float,
        tax_unit_price: float,
    ) -> tuple[float, float]:
        """Record consumption and return the taxable kWh and value.

        Each consumption is recorded with the current tax rate, so that
        future rate changes don't affect historical consumption.

        Args:
            sensor: The consumption sensor recording the delta
            delta_kwh: The consumption delta in kWh
            tax_unit_price: The energy tax rate per kWh (used for return value)

        Returns:
            Tuple of (taxable_kwh, taxable_value) - the portion that is taxable
            after applying netting rules.
        """
        if delta_kwh <= 0:
            return 0.0, 0.0
        if not self.in_force:
            return delta_kwh, round(delta_kwh * tax_unit_price, 8)

        async with self._lock:
            net_before = self._net_consumption_kwh
            net_after = net_before + delta_kwh

            # Only the portion that brings net consumption above 0 is taxable
            taxable_kwh = max(net_after, 0.0) - max(net_before, 0.0)
            taxable_value = round(taxable_kwh * tax_unit_price, 8)

            self._net_consumption_kwh = net_after

            # Record the taxable consumption with current rates
            if taxable_kwh > 0:
                contribution = TaxContribution(
                    kwh=taxable_kwh,
                    tax_rate=self.tax_rate,
                    vat_factor=self.vat_factor,
                )
                self._add_contribution(contribution)
                _LOGGER.debug(
                    "Added tax contribution: %.4f kWh @ %.4f rate, %.2f%% VAT",
                    taxable_kwh,
                    self.tax_rate,
                    (self.vat_factor - 1) * 100,
                )

            await self._async_save_state()
            return taxable_kwh, taxable_value

    async def async_record_production(
        self,
        delta_kwh: float,
        tax_unit_price: float,
    ) -> tuple[float, float, list[tuple[DynamicEnergySensor, float]]]:
        """Record production and credit against consumption in FIFO order.

        When production reduces net consumption below what was previously
        taxed, the corresponding tax contributions are removed from the queue.
        This ensures tax credits use the rate from when consumption occurred.

        Args:
            delta_kwh: The production delta in kWh
            tax_unit_price: The energy tax rate per kWh, used as fallback for
                credited kWh not covered by recorded contributions (e.g., state
                restored from storage without a contributions queue)

        Returns:
            Tuple of (credited_kwh, credited_value, sensor_adjustments).
            sensor_adjustments is always empty in this model.
        """
        if delta_kwh <= 0 or not self.in_force:
            return 0.0, 0.0, []

        async with self._lock:
            net_before = self._net_consumption_kwh
            net_after = net_before - delta_kwh

            # The portion that reduces positive net consumption gets tax credit
            credited_kwh = max(net_before, 0.0) - max(net_after, 0.0)

            self._net_consumption_kwh = net_after

            # Remove tax contributions in FIFO order for the credited kWh.
            # The credited value is derived from the removed contributions so
            # the credit matches the tax that was actually charged, even if
            # the tax rate or VAT changed since the consumption occurred.
            credited_value = 0.0
            if credited_kwh > 0:
                remaining_credit = credited_kwh
                while remaining_credit > 0 and self._tax_contributions:
                    contrib = self._tax_contributions[0]
                    if contrib.kwh <= remaining_credit:
                        # Remove entire contribution
                        remaining_credit -= contrib.kwh
                        credited_value += contrib.tax_amount
                        self._tax_contributions.pop(0)
                        _LOGGER.debug(
                            "Removed tax contribution: %.4f kWh @ %.4f rate",
                            contrib.kwh,
                            contrib.tax_rate,
                        )
                    else:
                        # Partial removal
                        credited_value += (
                            remaining_credit * contrib.tax_rate * contrib.vat_factor
                        )
                        contrib.kwh = round(contrib.kwh - remaining_credit, 8)
                        _LOGGER.debug(
                            "Reduced tax contribution by %.4f kWh, %.4f kWh remaining",
                            remaining_credit,
                            contrib.kwh,
                        )
                        remaining_credit = 0
                # Credited kWh not covered by the queue (legacy restored state):
                # fall back to the current rate.
                if remaining_credit > 0:
                    credited_value += remaining_credit * tax_unit_price
            credited_value = round(credited_value, 8)

            await self._async_save_state()
            return credited_kwh, credited_value, []

    async def async_add_pending_profit(self, source_id: str, amount: float) -> None:
        """Hand off a negative netted consumption value to the profit sensor.

        When netting makes the consumption value negative (a payout), the
        cost sensor cannot book it. The amount is parked here, keyed by the
        energy source, until the matching profit sensor claims it.
        """
        if amount <= 0:
            return
        async with self._lock:
            self._pending_profit[source_id] = round(
                self._pending_profit.get(source_id, 0.0) + amount, 8
            )
            await self._async_save_state()

    async def async_claim_pending_profit(self, source_id: str) -> float:
        """Return and clear the pending profit for the given energy source."""
        async with self._lock:
            amount = self._pending_profit.pop(source_id, 0.0)
            if amount:
                await self._async_save_state()
            return amount

    async def async_add_pending_kwh(
        self, source_id: str, mode: str, delta_kwh: float
    ) -> None:
        """Hand off kWh to the kWh-split sensor *mode* of the energy source.

        With netting, only the cost sensor knows whether the netted value of a
        delta is a cost or a payout. It parks the kWh here so the
        kwh_during_cost_total and kwh_during_profit_total sensors split kWh
        the same way the euro sensors split the money.
        """
        if delta_kwh <= 0 or mode not in KWH_SPLIT_MODES:
            return
        async with self._lock:
            per_mode = self._pending_kwh.setdefault(source_id, {})
            per_mode[mode] = round(per_mode.get(mode, 0.0) + delta_kwh, 8)
            await self._async_save_state()

    async def async_claim_pending_kwh(self, source_id: str, mode: str) -> float:
        """Return and clear the pending kWh for the energy source and mode."""
        async with self._lock:
            per_mode = self._pending_kwh.get(source_id)
            if not per_mode:
                return 0.0
            amount = per_mode.pop(mode, 0.0)
            if not per_mode:
                self._pending_kwh.pop(source_id, None)
            if amount:
                await self._async_save_state()
            return amount

    async def async_reset_all(self) -> None:
        """Reset the entire tracker state."""
        async with self._lock:
            self._net_consumption_kwh = 0.0
            self._tax_contributions.clear()
            self._pending_profit.clear()
            self._pending_kwh.clear()
            await self._async_save_state()
            _LOGGER.info(
                "Netting tracker reset: net_consumption_kwh=0.0, contributions cleared"
            )

    async def async_set_net_consumption(self, value: float) -> None:
        """Set the net consumption kWh value directly.

        This also adjusts the tax contributions to match the new value,
        using the current tax rate for any positive net consumption.
        """
        async with self._lock:
            self._net_consumption_kwh = round(value, 8)

            # Rebuild tax contributions to match new net consumption
            # Clear existing and create a single contribution for positive net
            self._tax_contributions.clear()
            if value > 0:
                contribution = TaxContribution(
                    kwh=value,
                    tax_rate=self.tax_rate,
                    vat_factor=self.vat_factor,
                )
                self._tax_contributions.append(contribution)
                _LOGGER.info(
                    "Netting set to %.4f kWh, created tax contribution @ %.4f rate",
                    value,
                    self.tax_rate,
                )
            else:
                _LOGGER.info("Netting set to %.4f kWh (no tax contribution)", value)

            await self._async_save_state()

    def _data_to_save(self) -> dict[str, Any]:
        return {
            "net_consumption_kwh": round(self._net_consumption_kwh, 8),
            "tax_contributions": [c.to_dict() for c in self._tax_contributions],
            "pending_consumption_profit": {
                source_id: round(amount, 8)
                for source_id, amount in self._pending_profit.items()
            },
            "pending_consumption_kwh": {
                source_id: {mode: round(kwh, 8) for mode, kwh in per_mode.items()}
                for source_id, per_mode in self._pending_kwh.items()
            },
        }

    async def _async_save_state(self) -> None:
        """Schedule a write of the tracker state to storage."""
        self._store.async_delay_save(self._data_to_save, STORAGE_SAVE_DELAY_SECONDS)

    async def async_flush(self) -> None:
        """Write the tracker state to storage now (e.g. before unload)."""
        await self._store.async_save(self._data_to_save())
