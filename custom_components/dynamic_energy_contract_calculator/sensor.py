"""Sensor platform for Dynamic Energy Contract Calculator."""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfEnergy, UnitOfVolume
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import (
    async_track_time_change,
)
from homeassistant.helpers.issue_registry import IssueSeverity
from homeassistant.util import dt as dt_util

from .const import (
    CONF_HOME_BATTERY,
    CONF_PRICE_SENSOR,
    CONF_PRICE_SENSOR_GAS,
    CONF_PRICE_SETTINGS,
    CONF_SOURCE_TYPE,
    CONF_SOURCES,
    DOMAIN,
    DOMAIN_ABBREVIATION,
    SOURCE_TYPE_CONSUMPTION,
    SOURCE_TYPE_GAS,
    SOURCE_TYPE_PRODUCTION,
    SUBENTRY_TYPE_SOURCE,
)
from .contract_reset import ContractYearReset, mark_missed_reset
from .device_compat import (
    device_subentry_ids,
    find_entry_device,
    move_device_to_subentry,
    remove_device_from_entry,
)
from .entity import BaseUtilitySensor, DynamicEnergySensor
from .netting import NettingTracker, netting_end
from .price_sensor import CurrentElectricityPriceSensor
from .repair import async_clear_issue, async_report_issue
from .solar_bonus import SolarBonusTracker, async_get_solar_bonus_tracker
from .storage_tax import StorageTaxTracker
from .summary_sensors import (
    DailyCostSensor,
    DailyElectricityCostSensor,
    DailyGasCostSensor,
    SolarBonusStatusSensor,
    StorageTaxCorrectionSensor,
    TotalCostSensor,
    TotalEnergyCostSensor,
)
from .tariffs import energy_tax_updates, statutory_gas_tax

_LOGGER = logging.getLogger(__name__)

# Device identifier shared by the summary sensors and the binary sensors.
SUMMARY_DEVICE_ID = "daily_electricity_cost"

SENSOR_MODES_ELECTRICITY: list[dict[str, Any]] = [
    {
        "key": "kwh_total",
        "translation_key": "kwh_total",
        "unit": UnitOfEnergy.KILO_WATT_HOUR,
        "device_class": "energy",
        "icon": "mdi:counter",
        "visible": True,
    },
    {
        "key": "cost_total",
        "translation_key": "cost_total",
        "unit": "€",
        "device_class": None,
        "icon": "mdi:cash",
        "visible": True,
    },
    {
        "key": "profit_total",
        "translation_key": "profit_total",
        "unit": "€",
        "device_class": None,
        "icon": "mdi:cash-plus",
        "visible": True,
    },
    {
        "key": "kwh_during_cost_total",
        "translation_key": "kwh_during_cost_total",
        "unit": UnitOfEnergy.KILO_WATT_HOUR,
        "device_class": "energy",
        "icon": "mdi:transmission-tower-export",
        "visible": True,
    },
    {
        "key": "kwh_during_profit_total",
        "translation_key": "kwh_during_profit_total",
        "unit": UnitOfEnergy.KILO_WATT_HOUR,
        "device_class": "energy",
        "icon": "mdi:transmission-tower-import",
        "visible": True,
    },
]

SENSOR_MODES_GAS: list[dict[str, Any]] = [
    {
        "key": "m3_total",
        "translation_key": "m3_total",
        "unit": UnitOfVolume.CUBIC_METERS,
        "device_class": "gas",
        "icon": "mdi:counter",
        "visible": True,
    },
    {
        "key": "cost_total",
        "translation_key": "cost_total",
        "unit": "€",
        "device_class": None,
        "icon": "mdi:cash",
        "visible": True,
    },
]

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    from . import DynamicEnergyConfigEntry

    typed_entry: DynamicEnergyConfigEntry = entry
    price_settings = entry.options.get(
        CONF_PRICE_SETTINGS, entry.data.get(CONF_PRICE_SETTINGS, {})
    )
    price_sensor = entry.options.get(
        CONF_PRICE_SENSOR, entry.data.get(CONF_PRICE_SENSOR)
    )
    price_sensor_gas = entry.options.get(
        CONF_PRICE_SENSOR_GAS, entry.data.get(CONF_PRICE_SENSOR_GAS)
    )
    if isinstance(price_sensor, str):
        price_sensor = [price_sensor]
    if isinstance(price_sensor_gas, str):
        price_sensor_gas = [price_sensor_gas]
    entities: list[BaseUtilitySensor] = []

    netting_enabled = bool(price_settings.get("netting_enabled"))
    netting_tracker: NettingTracker | None = None
    if netting_enabled:
        netting_map = hass.data.setdefault(DOMAIN, {}).setdefault("netting", {})
        tracker = netting_map.get(entry.entry_id)
        if tracker is None:
            tracker = await NettingTracker.async_create(
                hass, entry.entry_id, price_settings
            )
            netting_map[entry.entry_id] = tracker
        else:
            tracker.update_price_settings(price_settings)
        netting_tracker = tracker

    solar_bonus_tracker: SolarBonusTracker | None = None
    if price_settings.get("solar_bonus_enabled"):
        solar_bonus_tracker = await async_get_solar_bonus_tracker(
            hass, entry.entry_id, price_settings
        )

    storage_tax_tracker = await _async_create_storage_tax_tracker(
        hass, entry, price_settings
    )

    contract_year = ContractYearReset(
        hass,
        entry.entry_id,
        price_settings,
        netting_tracker,
        solar_bonus_tracker,
        storage_tax_tracker,
    )
    missed_reset = await contract_year.async_catch_up()

    # Per-entry list of DynamicEnergySensors (for TotalCostSensor aggregation)
    source_sensors: list[DynamicEnergySensor] = []
    current_unique_ids: set[str] = set()
    current_base_ids: set[str] = set()
    dev_reg = dr.async_get(hass)

    # Register source entities grouped per sub-entry so HA associates them correctly
    for subentry in entry.subentries.values():
        if subentry.subentry_type != SUBENTRY_TYPE_SOURCE:
            continue

        block = dict(subentry.data)
        source_type = block[CONF_SOURCE_TYPE]
        sources = block[CONF_SOURCES]
        subentry_entities: list[BaseUtilitySensor] = []

        mode_defs: list[dict[str, Any]]
        if source_type == SOURCE_TYPE_GAS:
            selected_price_sensor = price_sensor_gas
            mode_defs = SENSOR_MODES_GAS
        else:
            selected_price_sensor = price_sensor
            mode_defs = SENSOR_MODES_ELECTRICITY

        for sensor in sources:
            base_id = sensor.replace(".", "_")
            current_base_ids.add(base_id)
            state = hass.states.get(sensor)
            friendly_name = state.attributes.get("friendly_name") if state else sensor
            device_info = DeviceInfo(
                identifiers={(DOMAIN, base_id)},
                name=f"{DOMAIN_ABBREVIATION}: {friendly_name}",
                entry_type=DeviceEntryType.SERVICE,
                manufacturer="DynamicEnergyCalc",
                model=source_type,
            )

            for mode_def in mode_defs:
                mode = mode_def["key"]
                if not selected_price_sensor and mode not in ("kwh_total", "m3_total"):
                    continue
                uid = f"{DOMAIN}_{base_id}_{mode}"
                current_unique_ids.add(uid)
                tracker_arg = (
                    netting_tracker
                    if netting_tracker
                    and source_type in (SOURCE_TYPE_CONSUMPTION, SOURCE_TYPE_PRODUCTION)
                    else None
                )
                solar_tracker_arg = (
                    solar_bonus_tracker
                    if solar_bonus_tracker and source_type == SOURCE_TYPE_PRODUCTION
                    else None
                )
                sensor_entity = DynamicEnergySensor(
                    hass=hass,
                    name=mode_def.get("translation_key", mode),
                    unique_id=uid,
                    energy_sensor=sensor,
                    price_sensor=selected_price_sensor,
                    price_settings=price_settings,
                    mode=mode,
                    source_type=source_type,
                    unit=mode_def["unit"],
                    icon=mode_def["icon"],
                    visible=mode_def["visible"],
                    device=device_info,
                    netting_tracker=tracker_arg,
                    solar_bonus_tracker=solar_tracker_arg,
                )
                subentry_entities.append(sensor_entity)
                source_sensors.append(sensor_entity)

        # Give each source device the subentry it is configured in now. This
        # covers devices from pre-subentry installs (owned by the main entry)
        # and sources moved to another subentry by a reconfigure. It must
        # happen before async_add_entities so the device already has the
        # right subentry when HA processes the entities.
        for sensor in sources:
            base_id = sensor.replace(".", "_")
            existing = find_entry_device(dev_reg, (DOMAIN, base_id), entry.entry_id)
            if existing is None:
                continue
            owners = device_subentry_ids(existing, entry.entry_id)
            if owners and owners != {subentry.subentry_id}:
                move_device_to_subentry(
                    dev_reg, existing, entry.entry_id, subentry.subentry_id
                )

        mark_missed_reset(subentry_entities, missed_reset)
        async_add_entities(
            subentry_entities, True, config_subentry_id=subentry.subentry_id
        )
        entities.extend(subentry_entities)

    _async_remove_stale_sources(
        hass, entry.entry_id, current_unique_ids, current_base_ids
    )

    unique_id = f"{DOMAIN}_{SUMMARY_DEVICE_ID}"
    device_info = DeviceInfo(
        identifiers={(DOMAIN, SUMMARY_DEVICE_ID)},
        name=f"{DOMAIN_ABBREVIATION}: Summary Sensors",
        entry_type=DeviceEntryType.SERVICE,
        manufacturer="DynamicEnergyCalc",
        model="summary",
    )

    daily_electricity = DailyElectricityCostSensor(
        hass=hass,
        name="Electricity Contract Fixed Costs (Total)",
        unique_id=unique_id,
        price_settings=price_settings,
        device=device_info,
        netting_tracker=netting_tracker,
    )

    daily_gas = DailyGasCostSensor(
        hass=hass,
        name="Gas Contract Fixed Costs (Total)",
        unique_id=f"{DOMAIN}_daily_gas_cost",
        price_settings=price_settings,
        device=device_info,
    )

    net_cost = TotalCostSensor(
        hass=hass,
        name="Net Energy Cost (Total)",
        unique_id=f"{DOMAIN}_net_total_cost",
        device=device_info,
        source_sensors=source_sensors,
        netting_tracker=netting_tracker,
        storage_tax_tracker=(
            storage_tax_tracker
            if storage_tax_tracker is not None and storage_tax_tracker.in_total
            else None
        ),
    )

    energy_cost = TotalEnergyCostSensor(
        hass=hass,
        name="Energy Contract Cost (Total)",
        unique_id=f"{DOMAIN}_total_energy_cost",
        net_cost_unique_id=net_cost.unique_id or "",
        fixed_cost_unique_ids=[
            daily_electricity.unique_id or "",
            daily_gas.unique_id or "",
        ],
        device=device_info,
        netting_tracker=netting_tracker,
    )

    summary_entities: list[BaseUtilitySensor] = [
        daily_electricity,
        daily_gas,
        net_cost,
        energy_cost,
    ]

    # Add solar bonus sensor if enabled
    if solar_bonus_tracker is not None:
        summary_entities.append(
            SolarBonusStatusSensor(
                hass=hass,
                name="Solar Bonus (Total)",
                unique_id=f"{DOMAIN}_solar_bonus_total",
                device=device_info,
                solar_bonus_tracker=solar_bonus_tracker,
            )
        )

    if storage_tax_tracker is not None:
        summary_entities.append(
            StorageTaxCorrectionSensor(
                unique_id=f"{DOMAIN}_storage_tax_correction",
                device=device_info,
                tracker=storage_tax_tracker,
            )
        )

    if price_sensor:
        summary_entities.append(
            CurrentElectricityPriceSensor(
                hass=hass,
                name="Current Consumption Price",
                unique_id=f"{DOMAIN}_current_consumption_price",
                price_sensor=price_sensor,
                source_type=SOURCE_TYPE_CONSUMPTION,
                price_settings=price_settings,
                # MDI names these from the tower's point of view, which reads
                # backwards here: -export is tagged power-from-grid and
                # -import power-to-grid / return-to-grid. SENSOR_MODES_ELECTRICITY
                # above already follows that.
                icon="mdi:transmission-tower-export",
                device=device_info,
            )
        )
        summary_entities.append(
            CurrentElectricityPriceSensor(
                hass=hass,
                name="Current Production Price",
                unique_id=f"{DOMAIN}_current_production_price",
                price_sensor=price_sensor,
                source_type=SOURCE_TYPE_PRODUCTION,
                price_settings=price_settings,
                icon="mdi:transmission-tower-import",
                device=device_info,
                solar_bonus_tracker=solar_bonus_tracker,
            )
        )

    if price_sensor_gas:
        summary_entities.append(
            CurrentElectricityPriceSensor(
                hass=hass,
                name="Current Gas Consumption Price",
                unique_id=f"{DOMAIN}_current_gas_consumption_price",
                price_sensor=price_sensor_gas,
                source_type=SOURCE_TYPE_GAS,
                price_settings=price_settings,
                icon="mdi:gas-burner",
                device=device_info,
            )
        )

    # Summary sensors belong to the main config entry (no sub-entry)
    mark_missed_reset(summary_entities, missed_reset)
    async_add_entities(summary_entities, True)
    entities.extend(summary_entities)

    # Store entities and trackers in per-entry runtime_data
    typed_entry.runtime_data.entities = {
        ent.unique_id: ent for ent in entities if ent.unique_id
    }
    typed_entry.runtime_data.netting_tracker = netting_tracker
    typed_entry.runtime_data.solar_bonus_tracker = solar_bonus_tracker
    typed_entry.runtime_data.storage_tax_tracker = storage_tax_tracker
    if storage_tax_tracker is not None:
        storage_tax_tracker.async_start()

    _async_update_year_issues(hass, price_settings)
    _async_update_gas_tax_issue(hass, entry, price_settings)

    daily_sensors: list[DailyCostSensor] = [daily_electricity, daily_gas]

    async def handle_midnight(now: datetime) -> None:
        """Run the contract-year reset first, then add the new day's fixed costs.

        Both happen at 00:00. A single handler fixes their order, so the fixed
        costs of the first day of a contract year are not wiped by its reset.
        """
        await contract_year.async_handle_midnight(now.date(), entities)
        for daily_sensor in daily_sensors:
            await daily_sensor._handle_daily_addition(now)
        _async_update_year_issues(hass, price_settings)
        _async_update_gas_tax_issue(hass, entry, price_settings)

    # Run at midnight every day; unsubscribe when entry is unloaded
    entry.async_on_unload(
        async_track_time_change(hass, handle_midnight, hour=0, minute=0, second=0)
    )


async def _async_create_storage_tax_tracker(
    hass: HomeAssistant, entry: ConfigEntry, price_settings: dict[str, Any]
) -> StorageTaxTracker | None:
    """Create the tracker for the home battery, if the user turned it on."""
    battery = entry.options.get(CONF_HOME_BATTERY, entry.data.get(CONF_HOME_BATTERY))
    if not battery or not battery.get("enabled"):
        return None
    meters: dict[str, list[str]] = {
        SOURCE_TYPE_CONSUMPTION: [],
        SOURCE_TYPE_PRODUCTION: [],
    }
    for subentry in entry.subentries.values():
        if subentry.subentry_type == SUBENTRY_TYPE_SOURCE:
            source_type = subentry.data[CONF_SOURCE_TYPE]
            meters.get(source_type, []).extend(subentry.data[CONF_SOURCES])
    tracker = await StorageTaxTracker.async_create(
        hass,
        entry.entry_id,
        battery,
        price_settings,
        meters[SOURCE_TYPE_CONSUMPTION],
        meters[SOURCE_TYPE_PRODUCTION],
    )
    hass.data.setdefault(DOMAIN, {}).setdefault("storage_tax", {})[entry.entry_id] = (
        tracker
    )
    return tracker


@callback
def _async_update_year_issues(
    hass: HomeAssistant, price_settings: dict[str, Any]
) -> None:
    """Point out settings that a change of the rules made out of date."""
    if energy_tax_updates(price_settings):
        async_report_issue(
            hass,
            "energy_tax_outdated",
            "energy_tax_outdated",
            severity=IssueSeverity.WARNING,
            is_fixable=True,
        )
    else:
        async_clear_issue(hass, "energy_tax_outdated")
    end = netting_end(hass, price_settings)
    if price_settings.get("netting_enabled") and end and dt_util.now().date() >= end:
        async_report_issue(
            hass,
            "netting_ended",
            "netting_ended",
            {"date": end.isoformat()},
            severity=IssueSeverity.WARNING,
        )
    else:
        async_clear_issue(hass, "netting_ended")


@callback
def _async_update_gas_tax_issue(
    hass: HomeAssistant, entry: ConfigEntry, price_settings: dict[str, Any]
) -> None:
    """Point out that gas is booked without energy tax.

    Not fixable: 0 is right when the price or the markup already includes the
    tax, and only then the user can ignore the message for good.
    """
    has_gas = any(
        subentry.data.get(CONF_SOURCE_TYPE) == SOURCE_TYPE_GAS
        and subentry.data.get(CONF_SOURCES)
        for subentry in entry.subentries.values()
    )
    if has_gas and not price_settings.get("per_unit_government_gas_tax"):
        async_report_issue(
            hass,
            "gas_tax_missing",
            "gas_tax_missing",
            {"rate": f"{statutory_gas_tax(price_settings):.4f}"},
            severity=IssueSeverity.WARNING,
        )
    else:
        async_clear_issue(hass, "gas_tax_missing")


@callback
def _async_remove_stale_sources(
    hass: HomeAssistant,
    entry_id: str,
    current_unique_ids: set[str],
    current_base_ids: set[str],
) -> None:
    """Remove source entities and devices that are no longer configured.

    Reconfiguring a subentry can drop a source sensor, or drop the price
    sensor so that only the kWh modes remain. Their old entities would
    otherwise stay in the registry as unavailable forever.
    """
    ent_reg = er.async_get(hass)
    for entity_entry in er.async_entries_for_config_entry(ent_reg, entry_id):
        if (
            entity_entry.domain == "sensor"
            and entity_entry.config_subentry_id is not None
            and entity_entry.unique_id not in current_unique_ids
        ):
            _LOGGER.info("Removing stale entity %s", entity_entry.entity_id)
            ent_reg.async_remove(entity_entry.entity_id)

    dev_reg = dr.async_get(hass)
    for device in dr.async_entries_for_config_entry(dev_reg, entry_id):
        identifiers = {
            identifier for domain, identifier in device.identifiers if domain == DOMAIN
        }
        if not identifiers or identifiers & (current_base_ids | {SUMMARY_DEVICE_ID}):
            continue
        _LOGGER.info("Removing stale device %s", device.name)
        remove_device_from_entry(dev_reg, device, entry_id)
