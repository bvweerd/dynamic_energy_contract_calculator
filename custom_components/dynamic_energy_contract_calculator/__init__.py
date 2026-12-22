# custom_components/dynamic_energy_contract_calculator/__init__.py
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, TypeAlias

from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store

from .const import (
    CONF_CONFIGS,
    CONF_SOURCE_TYPE,
    CONF_SOURCES,
    CONTRACT_STORAGE_KEY_PREFIX,
    CONTRACT_STORAGE_VERSION,
    DOMAIN,
    NETTING_STORAGE_KEY_PREFIX,
    NETTING_STORAGE_VERSION,
    PLATFORMS,
    SOLAR_BONUS_STORAGE_KEY_PREFIX,
    SOLAR_BONUS_STORAGE_VERSION,
    SOURCE_TYPE_CONSUMPTION,
    STORAGE_TAX_STORAGE_KEY_PREFIX,
    STORAGE_TAX_STORAGE_VERSION,
    SUBENTRY_TYPE_SOURCE,
)
from .device_compat import move_device_to_subentry
from .services import async_register_services, async_unregister_services

if TYPE_CHECKING:  # pragma: no cover
    from .entity import BaseUtilitySensor
    from .netting import NettingTracker
    from .solar_bonus import SolarBonusTracker
    from .storage_tax import StorageTaxTracker

_LOGGER = logging.getLogger(__name__)

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


@dataclass
class RuntimeData:
    """Runtime data stored per config entry."""

    # Keyed by unique_id: entity_ids can be renamed while running
    entities: dict[str, BaseUtilitySensor] = field(default_factory=dict)
    netting_tracker: NettingTracker | None = None
    solar_bonus_tracker: SolarBonusTracker | None = None
    storage_tax_tracker: StorageTaxTracker | None = None


DynamicEnergyConfigEntry: TypeAlias = ConfigEntry[RuntimeData]


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Clean up persistent storage when a config entry is deleted."""
    for prefix, version in (
        (NETTING_STORAGE_KEY_PREFIX, NETTING_STORAGE_VERSION),
        (SOLAR_BONUS_STORAGE_KEY_PREFIX, SOLAR_BONUS_STORAGE_VERSION),
        (STORAGE_TAX_STORAGE_KEY_PREFIX, STORAGE_TAX_STORAGE_VERSION),
        (CONTRACT_STORAGE_KEY_PREFIX, CONTRACT_STORAGE_VERSION),
    ):
        store: Store[dict[str, Any]] = Store(
            hass, version, f"{prefix}_{entry.entry_id}", private=True
        )
        await store.async_remove()
    _LOGGER.debug("Removed persistent storage for entry %s", entry.entry_id)


async def async_setup(hass: HomeAssistant, config: dict[str, Any]) -> bool:
    """Set up the base integration (no YAML)."""
    hass.data.setdefault(DOMAIN, {})
    _LOGGER.info("Initialized Dynamic Energy Contract Calculator")
    return True


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Migrate config entry to current version."""
    _LOGGER.debug("Migrating from version %s", entry.version)

    if entry.version == 1:
        # Migrate: move CONF_CONFIGS list to sub-entries
        configs: list[dict[str, Any]] = entry.data.get(CONF_CONFIGS, [])
        _LOGGER.info(
            "Migrating entry %s from v1 to v2: creating %d sub-entries",
            entry.entry_id,
            len(configs),
        )

        # Build new entry data without CONF_CONFIGS
        new_data = {k: v for k, v in entry.data.items() if k != CONF_CONFIGS}

        # Pre-create ConfigSubentry objects so their auto-generated subentry_id is available
        subentries: list[tuple[ConfigSubentry, list[str]]] = []
        for config in configs:
            source_type = config.get(CONF_SOURCE_TYPE, SOURCE_TYPE_CONSUMPTION)
            sources: list[str] = config.get(CONF_SOURCES, [])
            subentry = ConfigSubentry(
                subentry_type=SUBENTRY_TYPE_SOURCE,
                title=source_type,
                data=MappingProxyType(
                    {
                        CONF_SOURCE_TYPE: source_type,
                        CONF_SOURCES: sources,
                    }
                ),
                unique_id=None,
            )
            subentries.append((subentry, sources))

        # Update entry to version 2 and register all sub-entries
        hass.config_entries.async_update_entry(entry, data=new_data, version=2)
        for subentry, _ in subentries:
            hass.config_entries.async_add_subentry(entry, subentry)
            _LOGGER.debug("Created sub-entry for source type: %s", subentry.title)

        # Build base_id -> subentry_id mapping for registry migration
        base_id_to_subentry: dict[str, str] = {
            sensor.replace(".", "_"): subentry.subentry_id
            for subentry, sources in subentries
            for sensor in sources
        }

        # Migrate entity registry: move source entities to their sub-entry
        ent_reg = er.async_get(hass)
        for entity_entry in er.async_entries_for_config_entry(ent_reg, entry.entry_id):
            if entity_entry.config_subentry_id is not None:
                continue
            uid = entity_entry.unique_id or ""
            for base_id, subentry_id in base_id_to_subentry.items():
                if uid.startswith(f"{DOMAIN}_{base_id}_"):
                    ent_reg.async_update_entity(
                        entity_entry.entity_id,
                        config_subentry_id=subentry_id,
                    )
                    break

        # Migrate device registry: move source devices to their sub-entry
        dev_reg = dr.async_get(hass)
        for device in dr.async_entries_for_config_entry(dev_reg, entry.entry_id):
            for domain, identifier in device.identifiers:
                if domain == DOMAIN and identifier in base_id_to_subentry:
                    move_device_to_subentry(
                        dev_reg,
                        device,
                        entry.entry_id,
                        base_id_to_subentry[identifier],
                    )
                    break

        _LOGGER.info("Migration to v2 complete for entry %s", entry.entry_id)
        return True

    _LOGGER.error("Cannot migrate from version %s", entry.version)
    return False


async def async_setup_entry(
    hass: HomeAssistant, entry: DynamicEnergyConfigEntry
) -> bool:
    """Set up a config entry by forwarding to sensor & binary_sensor platforms."""
    _LOGGER.info("Setting up entry %s", entry.entry_id)

    hass.data.setdefault(DOMAIN, {})

    # Register services once across all entries
    if not hass.data[DOMAIN].get("services_registered"):
        await async_register_services(hass)
        hass.data[DOMAIN]["services_registered"] = True

    # Initialize per-entry runtime data
    entry.runtime_data = RuntimeData()

    entry.async_on_unload(entry.add_update_listener(_update_listener))

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    _LOGGER.debug("Forwarded entry %s to platforms %s", entry.entry_id, PLATFORMS)
    return True


async def _update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Handle options update by reloading the config entry."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry and its platforms."""
    _LOGGER.info("Unloading entry %s", entry.entry_id)
    unload_ok = bool(await hass.config_entries.async_unload_platforms(entry, PLATFORMS))
    if unload_ok:
        for key in ("netting", "solar_bonus", "storage_tax"):
            tracker_map = hass.data[DOMAIN].get(key)
            if not isinstance(tracker_map, dict):
                continue
            tracker = tracker_map.pop(entry.entry_id, None)
            # Trackers batch their writes; a reload creates a new tracker
            # that loads from disk, so pending changes must be written first.
            flush = getattr(tracker, "async_flush", None)
            if flush is not None:
                await flush()
            if not tracker_map:
                hass.data[DOMAIN].pop(key)
        _LOGGER.debug("Successfully unloaded entry %s", entry.entry_id)

        # Unregister services if no other entries remain
        remaining = [
            e
            for e in hass.config_entries.async_entries(DOMAIN)
            if e.entry_id != entry.entry_id
        ]
        if not remaining and hass.data[DOMAIN].get("services_registered"):
            await async_unregister_services(hass)
            hass.data[DOMAIN]["services_registered"] = False
    else:
        _LOGGER.warning("Failed to unload entry %s", entry.entry_id)
    return unload_ok
