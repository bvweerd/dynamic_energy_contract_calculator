# custom_components/dynamic_energy_contract_calculator/services.py
from __future__ import annotations

import logging
import math
from typing import TYPE_CHECKING, Any

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv

from .const import CONF_PRICE_SETTINGS, DOMAIN

if TYPE_CHECKING:  # pragma: no cover
    # Home Assistant 2026.10+ validates with probatio and aliases voluptuous to it
    # at runtime, so Core's signatures expect probatio types. Older releases still
    # ship voluptuous, which is why the runtime import stays as it is.
    import probatio as vol

    from .entity import BaseUtilitySensor
else:
    import voluptuous as vol

_LOGGER = logging.getLogger(__name__)


def _finite_float(value: Any) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise vol.Invalid("expected a finite number")
    return number


# ─── service schemas ──────────────────────────────────────────────────────────

RESET_ALL_SCHEMA = vol.Schema({})

RESET_SENSORS_SCHEMA = vol.Schema(
    {vol.Required("entity_ids"): vol.All(cv.ensure_list, [cv.entity_id])}
)

SET_VALUE_SCHEMA = vol.Schema(
    {
        vol.Required("entity_id"): cv.entity_id,
        vol.Required("value"): vol.All(vol.Coerce(float), _finite_float),
    }
)

SET_NETTING_SCHEMA = vol.Schema(
    {
        vol.Required("enabled"): bool,
    }
)

SET_NETTING_VALUE_SCHEMA = vol.Schema(
    {
        vol.Required("value"): vol.All(vol.Coerce(float), _finite_float),
    }
)

# ─── registration ──────────────────────────────────────────────────────────────


async def async_register_services(hass: HomeAssistant) -> None:
    """Register custom services for Dynamic Energy Contract Calculator."""
    hass.services.async_register(
        DOMAIN, "reset_all_meters", _handle_reset_all, schema=RESET_ALL_SCHEMA
    )
    hass.services.async_register(
        DOMAIN,
        "reset_selected_meters",
        _handle_reset_sensors,
        schema=RESET_SENSORS_SCHEMA,
    )
    hass.services.async_register(
        DOMAIN, "set_meter_value", _handle_set_value, schema=SET_VALUE_SCHEMA
    )
    hass.services.async_register(
        DOMAIN, "set_netting", _handle_set_netting, schema=SET_NETTING_SCHEMA
    )
    hass.services.async_register(
        DOMAIN,
        "set_netting_value",
        _handle_set_netting_value,
        schema=SET_NETTING_VALUE_SCHEMA,
    )
    _LOGGER.debug("Dynamic Energy Contract Calculator services registered.")


async def async_unregister_services(hass: HomeAssistant) -> None:
    """Remove custom services when no entries remain."""
    hass.services.async_remove(DOMAIN, "reset_all_meters")
    hass.services.async_remove(DOMAIN, "reset_selected_meters")
    hass.services.async_remove(DOMAIN, "set_meter_value")
    hass.services.async_remove(DOMAIN, "set_netting")
    hass.services.async_remove(DOMAIN, "set_netting_value")
    _LOGGER.debug("Dynamic Energy Contract Calculator services unregistered.")


# ─── service handlers ─────────────────────────────────────────────────────────


async def _handle_reset_all(call: ServiceCall) -> None:
    """Reset **all** dynamic-energy sensors back to zero."""
    _LOGGER.info("Service reset_all_meters called")
    for entry in call.hass.config_entries.async_entries(DOMAIN):
        if entry.state != ConfigEntryState.LOADED:
            continue
        runtime = getattr(entry, "runtime_data", None)
        if runtime is None:
            continue
        for entity_id, ent in runtime.entities.items():
            if hasattr(ent, "async_reset"):
                _LOGGER.debug("  resetting %s", entity_id)
                await ent.async_reset()
        if runtime.netting_tracker is not None:
            await runtime.netting_tracker.async_reset_all()
        # Without this the bonus total would jump back to the tracker's value
        # and the annual limit would stay used up.
        if runtime.solar_bonus_tracker is not None:
            await runtime.solar_bonus_tracker.async_reset_year()
        # Also when its sensor is disabled
        if runtime.storage_tax_tracker is not None:
            runtime.storage_tax_tracker.async_set_total(0.0)


def _find_entities(
    hass: HomeAssistant, entity_ids: list[str]
) -> list[BaseUtilitySensor]:
    """Return the entities for *entity_ids*, or raise when one is not ours."""
    known: dict[str, BaseUtilitySensor] = {}
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.state != ConfigEntryState.LOADED:
            continue
        runtime = getattr(entry, "runtime_data", None)
        if runtime is not None:
            known.update({ent.entity_id: ent for ent in runtime.entities.values()})
    if missing := [entity_id for entity_id in entity_ids if entity_id not in known]:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="unknown_entity",
            translation_placeholders={"entity_ids": ", ".join(missing)},
        )
    return [known[entity_id] for entity_id in entity_ids]


async def _handle_reset_sensors(call: ServiceCall) -> None:
    """Reset only the specified sensors back to zero."""
    to_reset: list[str] = call.data["entity_ids"]
    _LOGGER.info("Service reset_selected_meters called: %s", to_reset)
    for entity in _find_entities(call.hass, to_reset):
        await entity.async_reset()


async def _handle_set_value(call: ServiceCall) -> None:
    """Set a value on a single sensor."""
    entity_id: str = call.data["entity_id"]
    value: float = call.data["value"]
    _LOGGER.info("Service set_meter_value called: %s → %s", entity_id, value)
    for entity in _find_entities(call.hass, [entity_id]):
        await entity.async_set_value(value)


async def _handle_set_netting(call: ServiceCall) -> None:
    """Enable or disable netting via config entry options."""
    enabled: bool = call.data["enabled"]
    _LOGGER.info("Service set_netting called: enabled=%s", enabled)

    entries = call.hass.config_entries.async_entries(DOMAIN)
    for entry in entries:
        if entry.state != ConfigEntryState.LOADED:
            continue

        current_options = dict(entry.options) if entry.options else dict(entry.data)
        price_settings = dict(current_options.get(CONF_PRICE_SETTINGS, {}))
        price_settings["netting_enabled"] = enabled
        current_options[CONF_PRICE_SETTINGS] = price_settings

        # The entry's update listener reloads it when the options change, so
        # an explicit reload here would reload it a second time.
        call.hass.config_entries.async_update_entry(entry, options=current_options)
        _LOGGER.info("Netting set to %s for entry %s", enabled, entry.entry_id)


async def _handle_set_netting_value(call: ServiceCall) -> None:
    """Set the netting net_consumption_kwh value directly."""
    value: float = call.data["value"]
    _LOGGER.info("Service set_netting_value called: value=%s", value)

    for entry in call.hass.config_entries.async_entries(DOMAIN):
        if entry.state != ConfigEntryState.LOADED:
            continue
        runtime = getattr(entry, "runtime_data", None)
        if runtime is None:
            continue
        tracker = runtime.netting_tracker
        if tracker is not None:
            await tracker.async_set_net_consumption(value)
            _LOGGER.info(
                "Netting net_consumption_kwh set to %s for entry %s",
                value,
                entry.entry_id,
            )
