from __future__ import annotations

import copy
import logging
from datetime import date
from typing import TYPE_CHECKING, Any

from homeassistant import config_entries
from homeassistant.config_entries import (
    ConfigFlowContext,
    ConfigFlowResult,
    ConfigSubentryFlow,
    SubentryFlowResult,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.data_entry_flow import section
from homeassistant.helpers.selector import selector

from .const import (
    CONF_HOME_BATTERY,
    CONF_NETTING_END_DATE,
    CONF_PRICE_SENSOR,
    CONF_PRICE_SENSOR_GAS,
    CONF_PRICE_SETTINGS,
    CONF_SOURCE_TYPE,
    CONF_SOURCES,
    DEFAULT_HOME_BATTERY,
    DEFAULT_PRICE_SETTINGS,
    DOMAIN,
    SOLAR_BONUS_BASE_OPTIONS,
    SOLAR_BONUS_LIMIT_PERIOD_OPTIONS,
    SOLAR_BONUS_WINDOW_OPTIONS,
    SOURCE_TYPE_GAS,
    SOURCE_TYPES,
    STORAGE_TAX_START,
    SUBENTRY_TYPE_SOURCE,
    SUPPLIER_PRESETS,
)
from .netting import default_netting_end
from .tariffs import energy_tax_updates, to_vat_basis

_LOGGER = logging.getLogger(__name__)

if TYPE_CHECKING:  # pragma: no cover
    # Home Assistant 2026.10+ validates with probatio and aliases voluptuous to it
    # at runtime, so Core's signatures expect probatio types. Older releases still
    # ship voluptuous, which is why the runtime import stays as it is.
    import probatio as vol
else:
    import voluptuous as vol

STEP_SELECT_SOURCES = "select_sources"
STEP_SETTINGS = "settings"

FIELD_PRESETS = "supplier_presets"
SECTION_HOME_BATTERY = "home_battery"

# The sections of the settings form and the price settings in each of them. The
# sections only exist in the form: the settings are stored without them.
PRICE_SECTIONS: dict[str, tuple[str, ...]] = {
    "prices": (
        CONF_PRICE_SENSOR,
        CONF_PRICE_SENSOR_GAS,
        "vat_percentage",
        "average_prices_to_hourly",
    ),
    "electricity": (
        "per_unit_supplier_electricity_markup",
        "per_unit_supplier_electricity_production_markup",
        "per_unit_government_electricity_tax",
        "per_day_grid_operator_electricity_connection_fee",
        "per_day_supplier_electricity_standing_charge",
        "per_day_government_electricity_tax_rebate",
        "production_price_include_vat",
        "netting_enabled",
        CONF_NETTING_END_DATE,
    ),
    "gas": (
        "per_unit_supplier_gas_markup",
        "per_unit_government_gas_tax",
        "per_day_grid_operator_gas_connection_fee",
        "per_day_supplier_gas_standing_charge",
    ),
    "solar_bonus": (
        "solar_bonus_enabled",
        "solar_bonus_percentage",
        "solar_bonus_base",
        "solar_bonus_window_mode",
        "solar_bonus_start_hour",
        "solar_bonus_end_hour",
        "solar_bonus_annual_kwh_limit",
        "solar_bonus_annual_euro_limit",
        "solar_bonus_limit_period",
        "solar_bonus_limits_production_markup",
        "solar_bonus_solar_only",
        "other_feed_in_device",
    ),
    "contract": (
        "contract_start_date",
        "reset_on_contract_anniversary",
    ),
}
OPEN_SECTIONS = {"prices", "electricity"}

# Translation keys cannot contain spaces or capitals, the stored values do.
SOURCE_TYPE_OPTIONS = {
    source_type.lower().replace(" ", "_"): source_type for source_type in SOURCE_TYPES
}

# Field categories for smart preset loading
GAS_CORE_FIELDS = {
    "per_unit_supplier_gas_markup",
    "per_unit_government_gas_tax",
    "per_day_grid_operator_gas_connection_fee",
    "per_day_supplier_gas_standing_charge",
}

ELECTRICITY_CORE_FIELDS = {
    "per_unit_supplier_electricity_markup",
    "per_unit_supplier_electricity_production_markup",
    "per_unit_government_electricity_tax",
    "per_day_grid_operator_electricity_connection_fee",
    "per_day_supplier_electricity_standing_charge",
    "per_day_government_electricity_tax_rebate",
}

GAS_FIELDS = GAS_CORE_FIELDS

ELECTRICITY_FIELDS = ELECTRICITY_CORE_FIELDS | {
    "production_price_include_vat",
    "netting_enabled",
    "solar_bonus_enabled",
    "solar_bonus_percentage",
    "solar_bonus_annual_kwh_limit",
    "solar_bonus_base",
    "solar_bonus_window_mode",
    "solar_bonus_start_hour",
    "solar_bonus_end_hour",
    "solar_bonus_limit_period",
    "solar_bonus_annual_euro_limit",
    "solar_bonus_limits_production_markup",
    "solar_bonus_solar_only",
    "contract_start_date",
    "reset_on_contract_anniversary",
}

# Price settings rendered as a dropdown instead of a free-text field.
SELECT_FIELD_OPTIONS = {
    "solar_bonus_base": SOLAR_BONUS_BASE_OPTIONS,
    "solar_bonus_window_mode": SOLAR_BONUS_WINDOW_OPTIONS,
    "solar_bonus_limit_period": SOLAR_BONUS_LIMIT_PERIOD_OPTIONS,
}

GENERAL_FIELDS = {
    "vat_percentage",
    "average_prices_to_hourly",
}


def _get_price_sensors(hass: HomeAssistant) -> list[str]:
    """Return all price sensor entity_ids available in hass."""
    return [
        state.entity_id
        for state in hass.states.async_all()
        if (state.domain in ["sensor", "input_number"])
        and (
            state.attributes.get("device_class") == "monetary"
            or state.attributes.get("unit_of_measurement") == "€/m³"
            or state.attributes.get("unit_of_measurement") == "EUR/m³"
            or state.attributes.get("unit_of_measurement") == "€/kWh"
            or state.attributes.get("unit_of_measurement") == "EUR/kWh"
        )
    ]


async def _get_energy_sensors(
    hass: HomeAssistant, source_type: str | None
) -> list[str]:
    """Return available energy or gas sensors with total state class."""
    device_class = "gas" if source_type == SOURCE_TYPE_GAS else "energy"
    return sorted(
        [
            state.entity_id
            for state in hass.states.async_all("sensor")
            if state.attributes.get("device_class") == device_class
            and state.attributes.get("state_class") in ("total", "total_increasing")
        ]
    )


def _with_configured(available: list[str], configured: list[str]) -> list[str]:
    """Return *available* plus the configured sensors missing from it."""
    return [*available, *(s for s in dict.fromkeys(configured) if s not in available)]


def _apply_preset(
    price_settings: dict[str, Any], preset: dict[str, Any]
) -> dict[str, Any]:
    """Apply a supplier preset to current price settings.

    Detects the preset type and only updates relevant fields. Amounts in a preset
    exclude VAT and are converted to the basis of the user. The VAT percentage
    itself is kept: another one would also apply to the amounts and prices that
    the preset does not set. Returns a new dict with the updated settings.
    """
    factor = to_vat_basis(price_settings)
    with_vat = GAS_CORE_FIELDS | ELECTRICITY_CORE_FIELDS
    if not preset.get("production_price_include_vat", True):
        # The supplier pays this amount without VAT
        with_vat = with_vat - {"per_unit_supplier_electricity_production_markup"}
    preset = {
        key: round(value * factor, 5) if key in with_vat else value
        for key, value in preset.items()
        if key != "vat_percentage"
    }
    result = dict(price_settings)
    has_gas = any(preset.get(field, 0) != 0 for field in GAS_CORE_FIELDS)
    has_electricity = any(
        preset.get(field, 0) != 0 for field in ELECTRICITY_CORE_FIELDS
    )
    for key, value in preset.items():
        if has_gas and not has_electricity:
            if key in GAS_FIELDS or key in GENERAL_FIELDS:
                result[key] = value
        elif has_electricity and not has_gas:
            if key in ELECTRICITY_FIELDS or key in GENERAL_FIELDS:
                result[key] = value
        else:
            result[key] = value
    return result


def _as_list(value: str | list[str] | None) -> list[str]:
    """Return configured sensors as a list; old entries may hold one string."""
    return [value] if isinstance(value, str) else list(value or [])


def _sensor_selector(
    available: list[str], configured: list[str], entity_filter: dict[str, Any]
) -> Any:
    """Return a selector for several of the *available* sensors.

    A configured sensor that is not loaded right now must stay selectable;
    without it the form cannot be submitted.
    """
    return selector(
        {
            "entity": {
                "multiple": True,
                "include_entities": _with_configured(available, configured),
                "filter": entity_filter,
            }
        }
    )


def _source_type_selector() -> Any:
    return selector(
        {
            "select": {
                "options": list(SOURCE_TYPE_OPTIONS),
                "mode": "dropdown",
                "translation_key": CONF_SOURCE_TYPE,
            }
        }
    )


def _energy_sensor_selector(
    available: list[str], configured: list[str], source_type: str | None = None
) -> Any:
    device_class = "gas" if source_type == SOURCE_TYPE_GAS else "energy"
    return _sensor_selector(
        available, configured, {"domain": "sensor", "device_class": device_class}
    )


def _presets_schema() -> dict[Any, Any]:
    """Return the field to load one or more presets."""
    return {
        vol.Optional(FIELD_PRESETS, default=[]): selector(
            {
                "select": {
                    "options": list(SUPPLIER_PRESETS),
                    "multiple": True,
                    "mode": "dropdown",
                    "translation_key": FIELD_PRESETS,
                }
            }
        )
    }


def _price_field(
    key: str, price_settings: dict[str, Any], all_prices: list[str]
) -> tuple[Any, Any]:
    """Return the schema key and validator of one price setting."""
    if key in (CONF_PRICE_SENSOR, CONF_PRICE_SENSOR_GAS):
        sensors = _as_list(price_settings.get(key))
        return vol.Required(key, default=sensors), _sensor_selector(
            all_prices, sensors, {"domain": ["sensor", "input_number"]}
        )
    default = DEFAULT_PRICE_SETTINGS.get(key)
    current = price_settings.get(key, default)
    if key in ("contract_start_date", CONF_NETTING_END_DATE):
        # A default would come back when the user clears the field
        description = {"suggested_value": current} if current else None
        return vol.Optional(key, description=description), selector({"date": {}})
    if key in SELECT_FIELD_OPTIONS:
        return vol.Required(key, default=current), selector(
            {
                "select": {
                    "options": SELECT_FIELD_OPTIONS[key],
                    "mode": "dropdown",
                    "translation_key": key,
                }
            }
        )
    if isinstance(default, bool):
        return vol.Required(key, default=current), bool
    return vol.Required(key, default=current), vol.Coerce(float)


def _build_home_battery_schema(
    battery: dict[str, Any], all_sensors: list[str]
) -> vol.Schema:
    """Build the section for the storage tax correction."""
    fields: dict[str, Any] = {
        "enabled": bool,
        "start_date": selector({"date": {}}),
        "charge_sensors": _energy_sensor_selector(
            all_sensors, battery["charge_sensors"]
        ),
        "discharge_sensors": _energy_sensor_selector(
            all_sensors, battery["discharge_sensors"]
        ),
        # Their ranges are checked in _home_battery_error: Home Assistant cannot
        # show a translated error for a validator inside a section.
        "efficiency": vol.Coerce(float),
        "capacity": vol.Coerce(float),
        "include_vat": bool,
        "include_in_total": bool,
    }
    return vol.Schema(
        {
            vol.Required(key, default=battery[key]): validator
            for key, validator in fields.items()
        }
    )


def _build_settings_schema(
    price_settings: dict[str, Any],
    battery: dict[str, Any],
    all_prices: list[str],
    all_energy: list[str],
    open_sections: set[str],
) -> dict[Any, Any]:
    """Return the sections of the settings form."""
    fields: dict[Any, Any] = {}
    for name, keys in PRICE_SECTIONS.items():
        schema = vol.Schema(
            dict(_price_field(key, price_settings, all_prices) for key in keys)
        )
        fields[vol.Required(name)] = section(
            schema, {"collapsed": name not in open_sections}
        )
    fields[vol.Required(SECTION_HOME_BATTERY)] = section(
        _build_home_battery_schema(battery, all_energy),
        {"collapsed": not battery["enabled"]},
    )
    return fields


def _home_battery_error(battery: dict[str, Any], grid_meters: set[str]) -> str | None:
    """Return the error in the settings for the storage tax correction."""
    if not battery["enabled"]:
        return None
    if date.fromisoformat(battery["start_date"]) < STORAGE_TAX_START:
        return "start_too_early"
    if not 1 <= battery["efficiency"] <= 100:
        return "efficiency_out_of_range"
    if battery["capacity"] < 0:
        return "capacity_negative"
    charge = set(battery["charge_sensors"])
    discharge = set(battery["discharge_sensors"])
    if not charge or not discharge:
        return "battery_sensor_missing"
    if charge & discharge or grid_meters & (charge | discharge):
        return "sensor_used_twice"
    return None


class _SettingsFlowMixin:
    """The settings form, shared by the config and options flows."""

    price_settings: dict[str, Any]
    home_battery: dict[str, Any]
    entry_title = ""
    _open_sections = OPEN_SECTIONS

    if TYPE_CHECKING:
        hass: HomeAssistant

    def _grid_meters(self) -> set[str]:
        """Return the grid meters that are already configured."""
        return set()

    def _saved_home_battery(self) -> dict[str, Any] | None:
        """Return the battery settings that are already in use."""
        return None

    def _load_presets(self, presets: list[str]) -> None:
        """Fill in the presets, in the order in which they were selected.

        Opens the sections they changed, so that no new amount stays hidden.
        """
        before = self.price_settings
        for preset in presets:
            self.price_settings = _apply_preset(
                self.price_settings, SUPPLIER_PRESETS[preset]
            )
        self._open_sections = OPEN_SECTIONS | {
            name
            for name, keys in PRICE_SECTIONS.items()
            if any(self.price_settings.get(key) != before.get(key) for key in keys)
        }

    def _store_input(self, user_input: dict[str, Any]) -> None:
        """Take over the submitted sections."""
        self.price_settings = {
            key: value
            for name in PRICE_SECTIONS
            for key, value in user_input[name].items()
        }
        # Without a value the default of the country would apply again
        self.price_settings.setdefault(CONF_NETTING_END_DATE, "")
        self.home_battery = {**self.home_battery, **user_input[SECTION_HOME_BATTERY]}

    def _entry_data(self) -> dict[str, Any]:
        """Return the settings in the format in which an entry stores them."""
        return {
            CONF_PRICE_SENSOR: self.price_settings.get(CONF_PRICE_SENSOR, []),
            CONF_PRICE_SENSOR_GAS: self.price_settings.get(CONF_PRICE_SENSOR_GAS, []),
            CONF_PRICE_SETTINGS: self.price_settings,
            CONF_HOME_BATTERY: self.home_battery,
        }

    async def _settings_step(
        self,
        step_id: str,
        user_input: dict[str, Any] | None,
        *,
        offer_presets: bool = False,
    ) -> ConfigFlowResult:
        """Show the settings form and save it when it is submitted."""
        errors: dict[str, str] = {}
        if user_input is not None:
            self._store_input(user_input)
            if presets := user_input.get(FIELD_PRESETS):
                # Show the resulting amounts before anything is saved
                self._load_presets(presets)
                return await self.async_step_settings()
            error = None
            # A battery that was already saved must not block another change
            if self.home_battery != self._saved_home_battery():
                error = _home_battery_error(self.home_battery, self._grid_meters())
            if error is None:
                return self.async_create_entry(  # type: ignore[attr-defined, no-any-return]
                    title=self.entry_title, data=self._entry_data()
                )
            # The frontend does not show errors of fields inside a section
            errors["base"] = error

        if CONF_NETTING_END_DATE not in self.price_settings:
            end = default_netting_end(self.hass)
            self.price_settings[CONF_NETTING_END_DATE] = end.isoformat() if end else ""
        fields = _build_settings_schema(
            self.price_settings,
            self.home_battery,
            _get_price_sensors(self.hass),
            await _get_energy_sensors(self.hass, None),
            self._open_sections,
        )
        if offer_presets:
            fields = {**_presets_schema(), **fields}
        return self.async_show_form(  # type: ignore[attr-defined, no-any-return]
            step_id=step_id, data_schema=vol.Schema(fields), errors=errors
        )

    async def async_step_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Check the settings, filled in with the selected presets."""
        return await self._settings_step(STEP_SETTINGS, user_input)


class DynamicEnergyCalculatorConfigFlow(
    _SettingsFlowMixin, config_entries.ConfigFlow, domain=DOMAIN
):
    """Handle a config flow for Dynamic Energy Contract Calculator."""

    VERSION = 2
    entry_title = "Dynamic Energy Contract Calculator"

    def __init__(self) -> None:
        super().__init__()
        self.context: ConfigFlowContext = {}
        self.price_settings: dict[str, Any] = {
            **copy.deepcopy(DEFAULT_PRICE_SETTINGS),
            **energy_tax_updates(DEFAULT_PRICE_SETTINGS),
        }
        self.home_battery: dict[str, Any] = copy.deepcopy(DEFAULT_HOME_BATTERY)

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Offer the presets before showing the settings."""
        # A form left open in a closed browser tab must not block a new attempt.
        await self.async_set_unique_id(DOMAIN, raise_on_progress=False)
        if self._async_current_entries():
            return self.async_abort(reason="already_configured")
        if user_input is not None:
            self._load_presets(user_input.get(FIELD_PRESETS, []))
            return await self.async_step_settings()
        return self.async_show_form(
            step_id="user", data_schema=vol.Schema(_presets_schema())
        )

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> config_entries.OptionsFlow:
        return DynamicEnergyCalculatorOptionsFlowHandler(config_entry)

    @classmethod
    def async_get_supported_subentry_types(
        cls,
        config_entry: config_entries.ConfigEntry,
    ) -> dict[str, type[ConfigSubentryFlow]]:
        """Return supported sub-entry types."""
        return {SUBENTRY_TYPE_SOURCE: SourceSubEntryFlow}


class SourceSubEntryFlow(ConfigSubentryFlow):
    """Flow handler for adding/editing a source sub-entry."""

    def __init__(self) -> None:
        super().__init__()
        self._source_type: str | None = None
        self._sources: list[str] = []
        self._reconfiguring = False

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Select source type."""
        if user_input is not None:
            self._source_type = SOURCE_TYPE_OPTIONS[user_input[CONF_SOURCE_TYPE]]
            return await self.async_step_select_sources()

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {vol.Required(CONF_SOURCE_TYPE): _source_type_selector()}
            ),
        )

    async def async_step_select_sources(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Select energy sensors for this source."""
        errors: dict[str, str] = {}
        if user_input is not None:
            if sources := user_input.get(CONF_SOURCES):
                title = self._source_type or "Source"
                data = {CONF_SOURCE_TYPE: self._source_type, CONF_SOURCES: sources}
                if self._reconfiguring:
                    return self.async_update_and_abort(
                        self._get_entry(),
                        self._get_reconfigure_subentry(),
                        title=title,
                        data=data,
                    )
                return self.async_create_entry(title=title, data=data)
            errors[CONF_SOURCES] = "source_sensor_missing"

        all_sensors = await _get_energy_sensors(self.hass, self._source_type)

        return self.async_show_form(
            step_id=STEP_SELECT_SOURCES,
            data_schema=vol.Schema(
                {
                    # Without a default the frontend selects the first sensor
                    vol.Required(
                        CONF_SOURCES, default=self._sources
                    ): _energy_sensor_selector(
                        all_sensors, self._sources, self._source_type
                    )
                }
            ),
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Change the source type; the matching sensors follow in the next step."""
        stored = self._get_reconfigure_subentry().data
        stored_type = stored.get(CONF_SOURCE_TYPE)
        if user_input is not None:
            self._reconfiguring = True
            self._source_type = SOURCE_TYPE_OPTIONS[user_input[CONF_SOURCE_TYPE]]
            # A gas meter cannot measure electricity, or the other way around
            if (self._source_type == SOURCE_TYPE_GAS) == (
                stored_type == SOURCE_TYPE_GAS
            ):
                self._sources = list(stored.get(CONF_SOURCES, []))
            return await self.async_step_select_sources()

        current_option = next(
            (key for key, value in SOURCE_TYPE_OPTIONS.items() if value == stored_type),
            vol.UNDEFINED,
        )
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_SOURCE_TYPE, default=current_option
                    ): _source_type_selector()
                }
            ),
        )


class DynamicEnergyCalculatorOptionsFlowHandler(
    _SettingsFlowMixin, config_entries.OptionsFlow
):
    """Handle updates to a config entry (options)."""

    def __init__(self, config_entry: config_entries.ConfigEntry) -> None:
        self.price_settings: dict[str, Any] = copy.deepcopy(
            config_entry.options.get(
                CONF_PRICE_SETTINGS, config_entry.data.get(CONF_PRICE_SETTINGS)
            )
            or {}
        )
        # An amount that is not stored is booked as 0. The form must show that
        # and not the default for new installations, because saving stores it.
        for key in GAS_CORE_FIELDS | ELECTRICITY_CORE_FIELDS:
            self.price_settings.setdefault(key, 0.0)
        self.home_battery: dict[str, Any] = {
            **copy.deepcopy(DEFAULT_HOME_BATTERY),
            **config_entry.options.get(
                CONF_HOME_BATTERY, config_entry.data.get(CONF_HOME_BATTERY, {})
            ),
        }
        self._saved_battery = copy.deepcopy(self.home_battery)
        self._configured_meters = {
            sensor
            for subentry in config_entry.subentries.values()
            for sensor in subentry.data.get(CONF_SOURCES, [])
        }

    def _grid_meters(self) -> set[str]:
        return self._configured_meters

    def _saved_home_battery(self) -> dict[str, Any] | None:
        return self._saved_battery

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Edit the settings, or load presets into them."""
        return await self._settings_step("init", user_input, offer_presets=True)
