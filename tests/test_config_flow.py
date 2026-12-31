import json
from pathlib import Path

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.dynamic_energy_contract_calculator.config_flow import (
    ELECTRICITY_FIELDS,
    GAS_FIELDS,
    PRICE_SECTIONS,
    SOURCE_TYPE_OPTIONS,
    DynamicEnergyCalculatorConfigFlow,
    SourceSubEntryFlow,
    _apply_preset,
    _build_settings_schema,
    _get_price_sensors,
)
from custom_components.dynamic_energy_contract_calculator.const import (
    CONF_HOME_BATTERY,
    CONF_PRICE_SENSOR,
    CONF_PRICE_SENSOR_GAS,
    CONF_PRICE_SETTINGS,
    CONF_SOURCE_TYPE,
    CONF_SOURCES,
    DEFAULT_HOME_BATTERY,
    DEFAULT_PRICE_SETTINGS,
    DOMAIN,
    PRICE_SETTINGS_KEYS,
    SOURCE_TYPE_CONSUMPTION,
    SOURCE_TYPE_GAS,
    SOURCE_TYPE_PRODUCTION,
    SUBENTRY_TYPE_SOURCE,
    SUPPLIER_PRESETS,
)

COMPONENT = Path(__file__).parent.parent / "custom_components" / DOMAIN
SECTIONS = [*PRICE_SECTIONS, "home_battery"]
EMPTY = {name: {} for name in SECTIONS}


async def _start_setup(hass: HomeAssistant):
    return await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})


async def test_setup_loads_presets_and_saves_the_settings(
    hass: HomeAssistant, enable_custom_integrations: None
):
    hass.states.async_set("sensor.price", 0.2, {"unit_of_measurement": "EUR/kWh"})
    form = await _start_setup(hass)
    assert form["step_id"] == "user"

    form = await hass.config_entries.flow.async_configure(
        form["flow_id"], {"supplier_presets": ["zonneplan_2026"]}
    )
    assert form["type"] == FlowResultType.FORM
    assert form["step_id"] == "settings"

    result = await hass.config_entries.flow.async_configure(
        form["flow_id"], {**EMPTY, "prices": {CONF_PRICE_SENSOR: ["sensor.price"]}}
    )
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["title"] == "Dynamic Energy Contract Calculator"
    data = result["data"]
    assert set(data) == {
        CONF_PRICE_SENSOR,
        CONF_PRICE_SENSOR_GAS,
        CONF_PRICE_SETTINGS,
        CONF_HOME_BATTERY,
    }
    assert data[CONF_PRICE_SENSOR] == ["sensor.price"]
    assert data[CONF_PRICE_SETTINGS][CONF_PRICE_SENSOR] == ["sensor.price"]
    assert data[CONF_PRICE_SETTINGS]["netting_enabled"] is True
    assert data[CONF_HOME_BATTERY] == DEFAULT_HOME_BATTERY


@pytest.mark.parametrize(
    ("now", "gas_tax", "electricity_tax"),
    [("2026-12-31", 0.60066, 0.09161), ("2027-01-02", 0.6163, 0.0880)],
)
@pytest.mark.parametrize("presets", [[], ["zonneplan_2026"]])
async def test_new_entry_starts_with_the_statutory_energy_tax(
    hass: HomeAssistant, freezer, now, gas_tax, electricity_tax, presets
):
    freezer.move_to(now)
    flow = DynamicEnergyCalculatorConfigFlow()
    flow.hass = hass
    settings = flow.price_settings
    assert settings["per_unit_government_electricity_tax"] == electricity_tax

    # Also after a preset that is only about electricity
    form = await flow.async_step_user({"supplier_presets": presets})
    assert form["data_schema"](EMPTY)["gas"]["per_unit_government_gas_tax"] == gas_tax


def test_every_setting_is_in_one_section() -> None:
    """A setting outside the sections would be lost when the form is saved."""
    in_form = [key for keys in PRICE_SECTIONS.values() for key in keys]
    assert sorted(in_form) == sorted(
        [CONF_PRICE_SENSOR, CONF_PRICE_SENSOR_GAS, *PRICE_SETTINGS_KEYS]
    )
    # The default of the end date depends on the country
    assert {*DEFAULT_PRICE_SETTINGS, "netting_end_date"} == set(PRICE_SETTINGS_KEYS)
    assert GAS_FIELDS | ELECTRICITY_FIELDS <= set(in_form)


@pytest.mark.parametrize("language", ["en", "nl"])
def test_every_field_and_option_is_translated(language: str) -> None:
    texts = json.loads(
        (COMPONENT / "translations" / f"{language}.json").read_text("utf-8")
    )
    expected = {name: set(keys) for name, keys in PRICE_SECTIONS.items()}
    expected["home_battery"] = set(DEFAULT_HOME_BATTERY)
    for flow, step in (
        ("config", "settings"),
        ("options", "settings"),
        ("options", "init"),
    ):
        sections = texts[flow]["step"][step]["sections"]
        assert {
            name: set(texts["data"]) for name, texts in sections.items()
        } == expected
        assert all(section["name"] for section in sections.values())
    selectors = texts["selector"]
    assert set(selectors["supplier_presets"]["options"]) == set(SUPPLIER_PRESETS)
    assert set(selectors["source_type"]["options"]) == set(SOURCE_TYPE_OPTIONS)


async def test_price_sensors_are_recognised_by_unit(hass: HomeAssistant):
    for entity_id, attributes in {
        "input_number.electricity": {"unit_of_measurement": "EUR/kWh"},
        "input_number.gas": {"unit_of_measurement": "€/m³"},
        "sensor.gas": {"unit_of_measurement": "EUR/m³"},
        "sensor.monetary": {"device_class": "monetary"},
        "sensor.power": {"unit_of_measurement": "W"},
        "number.electricity": {"unit_of_measurement": "EUR/kWh"},
    }.items():
        hass.states.async_set(entity_id, 1, attributes)
    assert set(_get_price_sensors(hass)) == {
        "input_number.electricity",
        "input_number.gas",
        "sensor.gas",
        "sensor.monetary",
    }


def test_price_sensor_stored_as_text_is_shown_as_a_list() -> None:
    fields = _build_settings_schema(
        {CONF_PRICE_SENSOR: "sensor.price"}, DEFAULT_HOME_BATTERY, [], [], set()
    )
    prices = next(value for key, value in fields.items() if key == "prices")
    assert prices.schema({})[CONF_PRICE_SENSOR] == ["sensor.price"]


async def test_single_instance_abort(hass: HomeAssistant):
    """Test that a second instance is aborted."""
    flow = DynamicEnergyCalculatorConfigFlow()
    flow.hass = hass
    flow.context = {}

    entry = MockConfigEntry(domain=DOMAIN, data={}, entry_id="1")
    entry.add_to_hass(hass)

    result = await flow.async_step_user()
    assert result["type"] == FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_flow_shows_user_form_without_input(hass: HomeAssistant):
    """Test that the user step shows a form when no input given."""
    flow = DynamicEnergyCalculatorConfigFlow()
    flow.hass = hass
    flow.context = {}

    result = await flow.async_step_user()
    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "user"


async def test_get_energy_sensors_filters_electricity(hass: HomeAssistant):
    from custom_components.dynamic_energy_contract_calculator.config_flow import (
        _get_energy_sensors,
    )

    hass.states.async_set(
        "sensor.energy_total",
        0,
        {"device_class": "energy", "state_class": "total"},
    )
    hass.states.async_set(
        "sensor.energy_measure",
        0,
        {"device_class": "energy", "state_class": "measurement"},
    )
    hass.states.async_set(
        "sensor.gas_total",
        0,
        {"device_class": "gas", "state_class": "total"},
    )

    sensors = await _get_energy_sensors(hass, SOURCE_TYPE_CONSUMPTION)
    assert sensors == ["sensor.energy_total"]


async def test_get_energy_sensors_filters_gas(hass: HomeAssistant):
    from custom_components.dynamic_energy_contract_calculator.config_flow import (
        _get_energy_sensors,
    )

    hass.states.async_set(
        "sensor.energy_total",
        0,
        {"device_class": "energy", "state_class": "total"},
    )
    hass.states.async_set(
        "sensor.gas_total",
        0,
        {"device_class": "gas", "state_class": "total"},
    )
    hass.states.async_set(
        "sensor.gas_measure",
        0,
        {"device_class": "gas", "state_class": "measurement"},
    )

    sensors = await _get_energy_sensors(hass, SOURCE_TYPE_GAS)
    assert sensors == ["sensor.gas_total"]


async def test_source_subentry_flow_user_step(hass: HomeAssistant):
    """Test SourceSubEntryFlow user step selects source type."""
    flow = SourceSubEntryFlow()
    flow.hass = hass

    result = await flow.async_step_user({CONF_SOURCE_TYPE: "electricity_consumption"})
    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "select_sources"
    assert flow._source_type == SOURCE_TYPE_CONSUMPTION


async def test_source_subentry_flow_shows_form_without_input(hass: HomeAssistant):
    """Test SourceSubEntryFlow shows form when no input given."""
    flow = SourceSubEntryFlow()
    flow.hass = hass

    result = await flow.async_step_user()
    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "user"


async def test_source_subentry_flow_select_sources_creates_entry(hass: HomeAssistant):
    """Test that SourceSubEntryFlow creates a sub-entry with source data."""
    hass.states.async_set(
        "sensor.energy_meter",
        0,
        {"device_class": "energy", "state_class": "total"},
    )
    flow = SourceSubEntryFlow()
    flow.hass = hass
    flow.context = {"source": "user"}
    flow._source_type = SOURCE_TYPE_CONSUMPTION

    result = await flow.async_step_select_sources(
        {CONF_SOURCES: ["sensor.energy_meter"]}
    )
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_SOURCE_TYPE] == SOURCE_TYPE_CONSUMPTION
    assert result["data"][CONF_SOURCES] == ["sensor.energy_meter"]
    assert result["title"] == SOURCE_TYPE_CONSUMPTION


async def test_source_subentry_flow_shows_sources_form_without_input(
    hass: HomeAssistant,
):
    """Test select_sources shows a form when no input given."""
    hass.states.async_set(
        "sensor.energy",
        0,
        {"device_class": "energy", "state_class": "total"},
    )
    flow = SourceSubEntryFlow()
    flow.hass = hass
    flow._source_type = SOURCE_TYPE_CONSUMPTION

    result = await flow.async_step_select_sources()
    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "select_sources"


async def test_new_source_starts_without_a_sensor(hass: HomeAssistant):
    """The frontend selects the first sensor of a required field without default."""
    hass.states.async_set(
        "sensor.battery_charged",
        0,
        {"device_class": "energy", "state_class": "total_increasing"},
    )
    flow = SourceSubEntryFlow()
    flow.hass = hass
    flow._source_type = SOURCE_TYPE_CONSUMPTION

    form = await flow.async_step_select_sources()
    assert form["data_schema"]({}) == {CONF_SOURCES: []}

    result = await flow.async_step_select_sources({CONF_SOURCES: []})
    assert result["type"] == FlowResultType.FORM
    assert result["errors"] == {CONF_SOURCES: "source_sensor_missing"}


async def test_config_flow_get_supported_subentry_types(hass: HomeAssistant):
    """Test that the config flow returns SourceSubEntryFlow for 'source' sub-entry type."""
    entry = MockConfigEntry(domain=DOMAIN, data={}, entry_id="1")
    supported = DynamicEnergyCalculatorConfigFlow.async_get_supported_subentry_types(
        entry
    )
    assert SUBENTRY_TYPE_SOURCE in supported
    assert supported[SUBENTRY_TYPE_SOURCE] is SourceSubEntryFlow


async def test_apply_preset_updates_only_matching_fields() -> None:
    original = {
        **DEFAULT_PRICE_SETTINGS,
        "per_unit_supplier_electricity_markup": 1.0,
        "per_unit_supplier_gas_markup": 2.0,
    }

    gas_only = _apply_preset(
        original,
        {
            "per_unit_supplier_gas_markup": 0.4,
            "vat_percentage": 21.0,
            "per_unit_supplier_electricity_markup": 0.0,
        },
    )
    assert gas_only["per_unit_supplier_gas_markup"] == pytest.approx(0.4)
    assert gas_only["per_unit_supplier_electricity_markup"] == pytest.approx(1.0)

    electricity_only = _apply_preset(
        original,
        {
            "per_unit_supplier_electricity_markup": 0.2,
            "netting_enabled": True,
            "per_unit_supplier_gas_markup": 0.0,
        },
    )
    assert electricity_only["per_unit_supplier_electricity_markup"] == pytest.approx(
        0.2
    )
    assert electricity_only["per_unit_supplier_gas_markup"] == pytest.approx(2.0)
    assert electricity_only["netting_enabled"] is True

    mixed = _apply_preset(
        original,
        {
            "per_unit_supplier_electricity_markup": 0.3,
            "per_unit_supplier_gas_markup": 0.6,
        },
    )
    assert mixed["per_unit_supplier_electricity_markup"] == pytest.approx(0.3)
    assert mixed["per_unit_supplier_gas_markup"] == pytest.approx(0.6)


@pytest.mark.parametrize(
    ("option", "source_type", "offered", "selected"),
    [
        (
            "electricity_production",
            SOURCE_TYPE_PRODUCTION,
            ["sensor.energy", "sensor.not_loaded"],
            ["sensor.not_loaded"],
        ),
        ("gas_consumption", SOURCE_TYPE_GAS, ["sensor.gas"], []),
    ],
)
async def test_reconfigure_offers_the_sensors_of_the_chosen_type(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    option,
    source_type,
    offered,
    selected,
):
    """Switching to gas must not keep the electricity meter."""
    for name in ("energy", "gas"):
        hass.states.async_set(
            f"sensor.{name}", 0, {"device_class": name, "state_class": "total"}
        )
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        data={},
        subentries_data=[
            {
                "subentry_type": SUBENTRY_TYPE_SOURCE,
                "data": {
                    CONF_SOURCE_TYPE: SOURCE_TYPE_CONSUMPTION,
                    CONF_SOURCES: ["sensor.not_loaded"],
                },
                "title": SOURCE_TYPE_CONSUMPTION,
                "unique_id": None,
            }
        ],
    )
    entry.add_to_hass(hass)
    subentry_id = next(iter(entry.subentries))
    manager = hass.config_entries.subentries

    form = await manager.async_init(
        (entry.entry_id, SUBENTRY_TYPE_SOURCE),
        context={"source": "reconfigure", "subentry_id": subentry_id},
    )
    assert form["step_id"] == "reconfigure"
    form = await manager.async_configure(form["flow_id"], {CONF_SOURCE_TYPE: option})
    assert form["step_id"] == "select_sources"
    assert form["data_schema"]({}) == {CONF_SOURCES: selected}
    picker = form["data_schema"].schema[CONF_SOURCES]
    assert picker.config["include_entities"] == offered

    result = await manager.async_configure(form["flow_id"], {CONF_SOURCES: offered})
    assert result["type"] == FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    subentry = entry.subentries[subentry_id]
    assert subentry.title == source_type
    assert subentry.data == {CONF_SOURCE_TYPE: source_type, CONF_SOURCES: offered}


async def test_abandoned_setup_does_not_block_a_new_one(
    hass: HomeAssistant, enable_custom_integrations: None
) -> None:
    """Closing the browser tab leaves a flow behind; setup must still open."""
    for _ in range(2):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": "user"}
        )
        assert result["type"] == "form"
