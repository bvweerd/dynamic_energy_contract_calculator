"""Reset of meters and trackers on each contract anniversary."""

from __future__ import annotations

import logging
from datetime import date
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import (
    CONTRACT_STORAGE_KEY_PREFIX,
    CONTRACT_STORAGE_VERSION,
    SOLAR_BONUS_LIMIT_CONTRACT_YEAR,
)
from .contract import (
    is_anniversary,
    latest_anniversary,
    parse_contract_date,
)
from .entity import BaseUtilitySensor
from .netting import NettingTracker
from .solar_bonus import SolarBonusTracker
from .storage_tax import StorageTaxTracker

_LOGGER = logging.getLogger(__name__)


def mark_missed_reset(
    entities: list[BaseUtilitySensor], missed_reset: date | None
) -> None:
    """Make the entities restore as zero when a contract-year reset was missed."""
    if missed_reset is None:
        return
    for entity in entities:
        if entity._resets_with_contract_year:
            entity._reset_on_restore = missed_reset


class ContractYearReset:
    """Reset meters and trackers on each contract anniversary.

    The date of the last reset is stored so an anniversary that passed while
    Home Assistant was not running is still applied at the next start.
    """

    def __init__(
        self,
        hass: HomeAssistant,
        entry_id: str,
        price_settings: dict[str, Any],
        netting_tracker: NettingTracker | None,
        solar_bonus_tracker: SolarBonusTracker | None,
        storage_tax_tracker: StorageTaxTracker | None = None,
    ) -> None:
        self._start: date | None = None
        if price_settings.get("reset_on_contract_anniversary"):
            self._start = parse_contract_date(
                price_settings.get("contract_start_date", "")
            )
        self._netting_tracker = netting_tracker
        self._solar_bonus_tracker = solar_bonus_tracker
        self._storage_tax_tracker = storage_tax_tracker
        self._store: Store[dict[str, Any]] = Store(
            hass,
            CONTRACT_STORAGE_VERSION,
            f"{CONTRACT_STORAGE_KEY_PREFIX}_{entry_id}",
            private=True,
        )

    async def _async_reset_trackers(self) -> None:
        if self._netting_tracker is not None:
            await self._netting_tracker.async_reset_all()
        if self._storage_tax_tracker is not None:
            self._storage_tax_tracker.async_set_total(0.0)
        # The solar bonus limit follows its own period. A calendar-year limit
        # must not restart on the contract anniversary, and a contract-year
        # limit already rolls over by itself; resetting it here keeps it in
        # step with the meters.
        if (
            self._solar_bonus_tracker is not None
            and self._solar_bonus_tracker.limit_period
            == SOLAR_BONUS_LIMIT_CONTRACT_YEAR
        ):
            await self._solar_bonus_tracker.async_reset_year()

    async def async_catch_up(self) -> date | None:
        """Apply a reset missed while not running; return its anniversary.

        Entities are not restored yet at this point, so the caller marks them
        to restore as zero instead.
        """
        if self._start is None:
            return None
        anniversary = latest_anniversary(self._start, dt_util.now().date())
        stored = await self._store.async_load() or {}
        last_reset = parse_contract_date(stored.get("last_reset"))
        missed = last_reset is not None and last_reset < anniversary
        if missed:
            _LOGGER.info(
                "Contract anniversary %s passed while not running, resetting meters",
                anniversary,
            )
            await self._async_reset_trackers()
        if last_reset is None or missed:
            # Without a stored date (first run, or an upgrade) there is no
            # way to tell whether a reset was missed, so assume it was not.
            await self._store.async_save({"last_reset": anniversary.isoformat()})
        return anniversary if missed else None

    async def async_handle_midnight(
        self, today: date, entities: list[BaseUtilitySensor]
    ) -> None:
        if self._start is None or not is_anniversary(self._start, today):
            return
        _LOGGER.info("Contract anniversary reached, resetting all meters")
        await self._async_reset_trackers()
        for entity in entities:
            if entity._resets_with_contract_year:
                await entity.async_reset()
        await self._store.async_save({"last_reset": today.isoformat()})
