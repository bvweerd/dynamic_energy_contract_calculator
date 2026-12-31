"""The options flow: one form with sections, optionally filled in by presets."""

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.dynamic_energy_contract_calculator import netting
from custom_components.dynamic_energy_contract_calculator.const import (
    CONF_HOME_BATTERY,
    CONF_PRICE_SENSOR,
    CONF_PRICE_SENSOR_GAS,
    CONF_PRICE_SETTINGS,
    DEFAULT_HOME_BATTERY,
    DEFAULT_PRICE_SETTINGS,
    DOMAIN,
    NETTING_END_DATE,
)

STORED = {
    **DEFAULT_PRICE_SETTINGS,
    CONF_PRICE_SENSOR: ["sensor.not_loaded"],
    CONF_PRICE_SENSOR_GAS: [],
    "contract_start_date": "2025-05-01",
    "netting_end_date": "",
}


@pytest.fixture(autouse=True)
def _custom_integrations(enable_custom_integrations: None) -> None:
    """Load the integration from this repository."""


async def _open(hass: HomeAssistant, settings: dict | None = None):
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        data={CONF_PRICE_SETTINGS: STORED if settings is None else settings},
    )
    entry.add_to_hass(hass)
    return entry, await hass.config_entries.options.async_init(entry.entry_id)


async def test_saving_unchanged_keeps_the_stored_format(hass: HomeAssistant):
    """One submit saves; a price sensor that is not loaded does not block it."""
    entry, form = await _open(hass)
    assert form["type"] == FlowResultType.FORM
    assert form["step_id"] == "init"

    user_input = form["data_schema"](
        {
            "prices": {},
            "electricity": {},
            "gas": {},
            "solar_bonus": {},
            "contract": {"contract_start_date": "2025-05-01"},
            "home_battery": {},
        }
    )
    result = await hass.config_entries.options.async_configure(
        form["flow_id"], user_input
    )
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert entry.options == {
        CONF_PRICE_SENSOR: ["sensor.not_loaded"],
        CONF_PRICE_SENSOR_GAS: [],
        CONF_PRICE_SETTINGS: STORED,
        CONF_HOME_BATTERY: DEFAULT_HOME_BATTERY,
    }


def _sections(**changes: dict) -> dict:
    names = ("prices", "electricity", "gas", "solar_bonus", "contract", "home_battery")
    return {name: changes.get(name, {}) for name in names}


async def test_contract_start_date_can_be_cleared(hass: HomeAssistant):
    entry, form = await _open(hass)
    await hass.config_entries.options.async_configure(form["flow_id"], _sections())
    assert "contract_start_date" not in entry.options[CONF_PRICE_SETTINGS]


async def test_presets_are_shown_before_they_are_saved(hass: HomeAssistant):
    """Presets keep the edits in the same form and wait for a second submit."""
    entry, form = await _open(hass)
    review = await hass.config_entries.options.async_configure(
        form["flow_id"],
        {
            "supplier_presets": ["nextenergy_2026", "grid_liander_gas_2027"],
            **_sections(electricity={"per_unit_supplier_electricity_markup": 0.05}),
        },
    )
    assert review["type"] == FlowResultType.FORM
    assert review["step_id"] == "settings"
    assert entry.options == {}

    shown = review["data_schema"](_sections())
    assert shown["electricity"]["per_unit_supplier_electricity_markup"] == 0.05
    assert shown["solar_bonus"]["solar_bonus_percentage"] == 50.0
    assert shown["gas"]["per_day_grid_operator_gas_connection_fee"] > 0

    result = await hass.config_entries.options.async_configure(
        review["flow_id"], _sections()
    )
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_PRICE_SETTINGS]["solar_bonus_percentage"] == 50.0


async def test_later_preset_wins(hass: HomeAssistant):
    _, form = await _open(hass)
    review = await hass.config_entries.options.async_configure(
        form["flow_id"],
        {"supplier_presets": ["nextenergy_2026", "zonneplan_2026"], **_sections()},
    )
    shown = review["data_schema"](_sections())
    assert shown["solar_bonus"]["solar_bonus_percentage"] == 10.0


@pytest.mark.parametrize("stored", [{}, {"vat_percentage": 21.0}])
async def test_amounts_that_are_not_stored_are_shown_as_zero(
    hass: HomeAssistant, stored: dict
):
    """They are booked as 0, so saving another change must not add a default."""
    entry, form = await _open(hass, stored)
    await hass.config_entries.options.async_configure(form["flow_id"], _sections())
    saved = entry.options[CONF_PRICE_SETTINGS]
    assert saved["vat_percentage"] == 21.0
    amounts = {key: value for key, value in saved.items() if key.startswith("per_")}
    assert len(amounts) == 10
    assert set(amounts.values()) == {0.0}


async def test_sections_changed_by_a_preset_are_open(hass: HomeAssistant):
    _, form = await _open(hass)
    review = await hass.config_entries.options.async_configure(
        form["flow_id"],
        {"supplier_presets": ["grid_liander_gas_2027"], **_sections()},
    )
    is_open = {
        str(name): not value.options["collapsed"]
        for name, value in review["data_schema"].schema.items()
    }
    assert is_open["gas"]
    assert not is_open["solar_bonus"]


@pytest.mark.parametrize(("country", "end"), [("NL", "2027-01-01"), ("BE", None)])
async def test_netting_end_date_follows_the_country(
    hass: HomeAssistant, monkeypatch, country, end
):
    """The form suggests the end for the country; an empty date is stored."""
    monkeypatch.setattr(netting, "NETTING_END_DATE", NETTING_END_DATE)
    hass.config.country = country
    entry, form = await _open(hass, dict(DEFAULT_PRICE_SETTINGS))
    fields = form["data_schema"].schema["electricity"].schema.schema
    field = next(key for key in fields if key == "netting_end_date")
    assert (field.description or {}).get("suggested_value") == end

    await hass.config_entries.options.async_configure(form["flow_id"], _sections())
    assert entry.options[CONF_PRICE_SETTINGS]["netting_end_date"] == ""
    assert netting.netting_end(hass, entry.options[CONF_PRICE_SETTINGS]) is None
