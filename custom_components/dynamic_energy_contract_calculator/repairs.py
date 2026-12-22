"""Fix flows for the repair issues of this integration."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.components.repairs import ConfirmRepairFlow, RepairsFlow
from homeassistant.core import HomeAssistant

from .const import CONF_PRICE_SETTINGS, DOMAIN
from .tariffs import energy_tax_updates

if TYPE_CHECKING:
    # Not in the oldest Home Assistant release this integration supports
    from homeassistant.components.repairs import RepairsFlowResult


class EnergyTaxRepairFlow(ConfirmRepairFlow):
    """Replace the energy tax from before 2027 by the 2027 rates."""

    async def async_step_confirm(
        self, user_input: dict[str, str] | None = None
    ) -> RepairsFlowResult:
        """Update the settings once the user confirms."""
        if user_input is not None:
            for entry in self.hass.config_entries.async_entries(DOMAIN):
                settings = entry.options.get(
                    CONF_PRICE_SETTINGS, entry.data.get(CONF_PRICE_SETTINGS, {})
                )
                if updates := energy_tax_updates(settings):
                    # The update listener reloads the entry
                    self.hass.config_entries.async_update_entry(
                        entry,
                        options={
                            **(entry.options or entry.data),
                            CONF_PRICE_SETTINGS: {**settings, **updates},
                        },
                    )
        return await super().async_step_confirm(user_input)


async def async_create_fix_flow(
    hass: HomeAssistant,
    issue_id: str,
    data: dict[str, str | int | float | None] | None,
) -> RepairsFlow:
    """Create the fix flow of an issue."""
    return EnergyTaxRepairFlow()
