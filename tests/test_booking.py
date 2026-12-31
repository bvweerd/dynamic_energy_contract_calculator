"""End-to-end tests of what the integration books, on a fully set up entry."""

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.dynamic_energy_contract_calculator import netting
from custom_components.dynamic_energy_contract_calculator.const import (
    CONF_PRICE_SENSOR,
    CONF_PRICE_SENSOR_GAS,
    CONF_PRICE_SETTINGS,
    CONF_SOURCE_TYPE,
    CONF_SOURCES,
    DOMAIN,
    NETTING_END_DATE,
    PRESET_ENERGY_TAX_2027,
    SOURCE_TYPE_CONSUMPTION,
    SOURCE_TYPE_GAS,
    SOURCE_TYPE_PRODUCTION,
    SUBENTRY_TYPE_SOURCE,
)
from custom_components.dynamic_energy_contract_calculator.repairs import (
    async_create_fix_flow,
)

AMS = ZoneInfo("Europe/Amsterdam")

SETTINGS = {
    "per_unit_government_electricity_tax": 0.10,
    "vat_percentage": 21.0,
    "production_price_include_vat": False,
}


@pytest.fixture(autouse=True)
def _custom_integrations(enable_custom_integrations):
    """Load the integration from custom_components."""


async def _setup(hass, sources, **settings):
    """Set up an entry with {entity_id: source_type} sources and 0.20 prices."""
    hass.states.async_set("sensor.price", "0.20")
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        data={
            CONF_PRICE_SENSOR: ["sensor.price"],
            CONF_PRICE_SENSOR_GAS: ["sensor.price"],
            CONF_PRICE_SETTINGS: {**SETTINGS, **settings},
        },
        subentries_data=[
            {
                "subentry_type": SUBENTRY_TYPE_SOURCE,
                "title": source_type,
                "unique_id": None,
                "data": {CONF_SOURCE_TYPE: source_type, CONF_SOURCES: [entity_id]},
            }
            for entity_id, source_type in sources.items()
        ],
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def _entity_id(hass, unique_suffix):
    entity_id = er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, f"{DOMAIN}_{unique_suffix}"
    )
    assert entity_id is not None
    return entity_id


def _value(hass, unique_suffix):
    return float(hass.states.get(_entity_id(hass, unique_suffix)).state)


async def _reading(hass, entity_id, value, unit="kWh"):
    hass.states.async_set(entity_id, str(value), {"unit_of_measurement": unit})
    await hass.async_block_till_done()


async def _midnight(hass, freezer, *ymd):
    moment = datetime(*ymd, tzinfo=AMS)
    freezer.move_to(moment)
    async_fire_time_changed(hass, moment)
    await hass.async_block_till_done()


# --- end of the netting scheme ---------------------------------------------


async def test_netting_stops_on_2027_01_01(hass, freezer, monkeypatch):
    """The last 2026 kWh is netted, the first 2027 kWh is not."""
    monkeypatch.setattr(netting, "NETTING_END_DATE", NETTING_END_DATE)
    freezer.move_to(datetime(2026, 12, 31, 23, 50, tzinfo=AMS))
    await _reading(hass, "sensor.used", 100)
    await _reading(hass, "sensor.fed", 100)
    await _setup(
        hass,
        {
            "sensor.used": SOURCE_TYPE_CONSUMPTION,
            "sensor.fed": SOURCE_TYPE_PRODUCTION,
        },
        netting_enabled=True,
    )
    await _reading(hass, "sensor.used", 110)
    assert _value(hass, "sensor_used_cost_total") == pytest.approx(10 * 0.30 * 1.21)

    freezer.move_to(datetime(2026, 12, 31, 23, 59, 59, tzinfo=AMS))
    await _reading(hass, "sensor.fed", 104)
    credit = 4 * 0.10 * 1.21
    assert _value(hass, "sensor_fed_profit_total") == pytest.approx(4 * 0.20 + credit)
    assert ir.async_get(hass).async_get_issue(DOMAIN, "netting_ended") is None

    await _midnight(hass, freezer, 2027, 1, 1)
    assert ir.async_get(hass).async_get_issue(DOMAIN, "netting_ended") is not None

    await _reading(hass, "sensor.fed", 114)
    assert _value(hass, "sensor_fed_profit_total") == pytest.approx(14 * 0.20 + credit)
    await _reading(hass, "sensor.used", 120)
    assert _value(hass, "sensor_used_cost_total") == pytest.approx(20 * 0.30 * 1.21)

    # The closing balance of 2026 stays visible
    state = hass.states.get(_entity_id(hass, "net_total_cost"))
    assert state.attributes["netting_enabled"] is False
    assert state.attributes["netting_net_consumption_kwh"] == 6


async def test_netting_surplus_is_not_carried_into_2027(hass, freezer, monkeypatch):
    """A 2026 feed-in surplus must not make 2027 consumption tax free."""
    monkeypatch.setattr(netting, "NETTING_END_DATE", NETTING_END_DATE)
    freezer.move_to(datetime(2026, 12, 31, 12, 0, tzinfo=AMS))
    await _reading(hass, "sensor.used", 0)
    await _reading(hass, "sensor.fed", 0)
    await _setup(
        hass,
        {
            "sensor.used": SOURCE_TYPE_CONSUMPTION,
            "sensor.fed": SOURCE_TYPE_PRODUCTION,
        },
        netting_enabled=True,
    )
    await _reading(hass, "sensor.fed", 500)
    await _midnight(hass, freezer, 2027, 1, 1)
    await _reading(hass, "sensor.used", 10)
    assert _value(hass, "sensor_used_cost_total") == pytest.approx(10 * 0.30 * 1.21)
    assert _value(hass, "sensor_used_kwh_during_cost_total") == 10


@pytest.mark.parametrize(
    ("country", "settings", "nets"),
    [
        ("NL", {}, False),
        (None, {}, False),  # the time zone is Europe/Amsterdam
        ("BE", {}, True),
        ("BE", {"netting_end_date": "2027-01-01"}, False),
        ("BE", {"netting_end_date": "2031-01-01"}, True),
        ("NL", {"netting_end_date": ""}, True),
    ],
)
async def test_netting_end_depends_on_country_and_setting(
    hass, freezer, monkeypatch, country, settings, nets
):
    """Netting must not stop for users outside the Netherlands."""
    monkeypatch.setattr(netting, "NETTING_END_DATE", NETTING_END_DATE)
    hass.config.country = country
    freezer.move_to(datetime(2027, 1, 5, 12, 0, tzinfo=AMS))
    await _reading(hass, "sensor.used", 0)
    await _reading(hass, "sensor.fed", 0)
    await _setup(
        hass,
        {
            "sensor.used": SOURCE_TYPE_CONSUMPTION,
            "sensor.fed": SOURCE_TYPE_PRODUCTION,
        },
        netting_enabled=True,
        **settings,
    )
    await _reading(hass, "sensor.fed", 10)
    await _reading(hass, "sensor.used", 10)
    tax = 0 if nets else 10 * 0.10 * 1.21
    assert _value(hass, "sensor_used_cost_total") == pytest.approx(
        10 * 0.20 * 1.21 + tax
    )
    issue = ir.async_get(hass).async_get_issue(DOMAIN, "netting_ended")
    assert (issue is None) is nets
    if issue:
        assert issue.translation_placeholders == {"date": "2027-01-01"}


async def test_no_netting_message_when_netting_is_off(hass, freezer, monkeypatch):
    monkeypatch.setattr(netting, "NETTING_END_DATE", NETTING_END_DATE)
    freezer.move_to(datetime(2027, 1, 5, 12, 0, tzinfo=AMS))
    await _setup(hass, {"sensor.used": SOURCE_TYPE_CONSUMPTION})
    assert ir.async_get(hass).async_get_issue(DOMAIN, "netting_ended") is None


def _energy_tax_issue(hass):
    return ir.async_get(hass).async_get_issue(DOMAIN, "energy_tax_outdated")


@pytest.mark.parametrize(
    ("day", "settings", "outdated"),
    [
        ((2026, 12, 31), {"per_unit_government_electricity_tax": 0.09161}, False),
        ((2027, 1, 1), {"per_unit_government_electricity_tax": 0.09161}, True),
        ((2027, 1, 1), {"per_unit_government_electricity_tax": 0.09157}, True),
        (
            (2027, 1, 1),
            {"per_unit_government_electricity_tax": 0.1108, "vat_percentage": 0},
            True,
        ),
        ((2027, 1, 1), {"per_unit_government_gas_tax": 0.60066}, True),
        ((2027, 1, 1), {"per_day_government_electricity_tax_rebate": 1.42411}, True),
        # €524.95 per year, the rebate of 2025
        ((2027, 1, 1), {"per_day_government_electricity_tax_rebate": 1.43822}, True),
        ((2027, 1, 1), {"per_unit_government_electricity_tax": 0.0}, False),
        ((2027, 1, 1), PRESET_ENERGY_TAX_2027, False),
    ],
)
async def test_outdated_energy_tax_is_reported(hass, freezer, day, settings, outdated):
    freezer.move_to(datetime(2026, 12, 30, 12, 0, tzinfo=AMS))
    await _setup(hass, {}, **settings)
    await _midnight(hass, freezer, *day)
    assert (_energy_tax_issue(hass) is not None) is outdated


async def _apply_energy_tax_fix(hass):
    """Confirm the repair as a user does, and wait for the reload."""
    flow = await async_create_fix_flow(hass, "energy_tax_outdated", None)
    flow.hass = hass
    flow.handler = DOMAIN
    flow.issue_id = "energy_tax_outdated"
    form = await flow.async_step_init()
    assert form["type"] == "form"
    result = await flow.async_step_confirm({})
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()


@pytest.mark.parametrize("restart", [False, True])
async def test_energy_tax_over_the_turn_of_the_year(hass, freezer, restart):
    """2026 costs keep the 2026 rate, and the fix applies the 2027 rate.

    A restart over the boundary must give the same result as staying up.
    """
    freezer.move_to(datetime(2026, 12, 31, 23, 0, tzinfo=AMS))
    entry = await _setup(
        hass,
        {"sensor.meter": SOURCE_TYPE_CONSUMPTION},
        per_unit_government_electricity_tax=0.09161,
        per_unit_supplier_electricity_markup=0.03,
        per_day_government_electricity_tax_rebate=1.42411,
    )
    await _reading(hass, "sensor.meter", 100)
    await _reading(hass, "sensor.meter", 110)
    cost = 10 * (0.20 + 0.03 + 0.09161) * 1.21
    assert _value(hass, "sensor_meter_cost_total") == pytest.approx(cost)
    assert _energy_tax_issue(hass) is None

    if restart:
        assert await hass.config_entries.async_unload(entry.entry_id)
        freezer.move_to(datetime(2027, 1, 1, 0, 30, tzinfo=AMS))
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    else:
        await _midnight(hass, freezer, 2027, 1, 1)
    assert _energy_tax_issue(hass) is not None
    assert _value(hass, "sensor_meter_cost_total") == pytest.approx(cost)

    await _apply_energy_tax_fix(hass)
    assert _energy_tax_issue(hass) is None
    settings = entry.options[CONF_PRICE_SETTINGS]
    assert settings["per_unit_government_electricity_tax"] == 0.0880
    assert settings["per_unit_supplier_electricity_markup"] == 0.03
    assert "per_unit_government_gas_tax" not in settings

    await _reading(hass, "sensor.meter", 110)
    await _reading(hass, "sensor.meter", 120)
    cost += 10 * (0.20 + 0.03 + 0.0880) * 1.21
    assert _value(hass, "sensor_meter_cost_total") == pytest.approx(cost)

    before = _value(hass, "daily_electricity_cost")
    await _midnight(hass, freezer, 2027, 1, 2)
    assert _value(hass, "daily_electricity_cost") - before == pytest.approx(
        -519.58 / 365 * 1.21, abs=1e-4
    )


def _gas_tax_issue(hass):
    return ir.async_get(hass).async_get_issue(DOMAIN, "gas_tax_missing")


@pytest.mark.parametrize(
    ("source_type", "settings", "reported"),
    [
        (SOURCE_TYPE_GAS, {}, True),
        (SOURCE_TYPE_GAS, {"per_unit_government_gas_tax": 0.0}, True),
        (SOURCE_TYPE_GAS, {"per_unit_government_gas_tax": 0.60066}, False),
        (SOURCE_TYPE_CONSUMPTION, {"per_unit_government_gas_tax": 0.0}, False),
    ],
)
async def test_gas_without_energy_tax_is_reported(
    hass, source_type, settings, reported
):
    entry = await _setup(hass, {"sensor.meter": source_type}, **settings)
    assert (_gas_tax_issue(hass) is not None) is reported
    # Only a message: the amounts of the user stay as they are
    assert entry.data[CONF_PRICE_SETTINGS] == {**SETTINGS, **settings}
    assert not entry.options


@pytest.mark.parametrize(
    ("year", "vat_percentage", "rate"),
    [(2026, 21, "0.6007"), (2026, 0, "0.7268"), (2027, 21, "0.6163")],
)
async def test_gas_tax_message_names_the_rate_to_fill_in(
    hass, freezer, year, vat_percentage, rate
):
    freezer.move_to(datetime(year, 6, 1, 12, 0, tzinfo=AMS))
    await _setup(hass, {"sensor.meter": SOURCE_TYPE_GAS}, vat_percentage=vat_percentage)
    assert _gas_tax_issue(hass).translation_placeholders == {"rate": rate}


async def test_ignored_gas_tax_message_stays_ignored(hass, freezer):
    """A gas price that includes the tax: 0 is right."""
    freezer.move_to(datetime(2026, 12, 30, 12, 0, tzinfo=AMS))
    entry = await _setup(hass, {"sensor.meter": SOURCE_TYPE_GAS})
    ir.async_ignore_issue(hass, DOMAIN, "gas_tax_missing", True)

    await _midnight(hass, freezer, 2026, 12, 31)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert _gas_tax_issue(hass).dismissed_version is not None

    await _reading(hass, "sensor.meter", 100, "m³")
    await _reading(hass, "sensor.meter", 110, "m³")
    assert _value(hass, "sensor_meter_cost_total") == pytest.approx(10 * 0.20 * 1.21)


async def test_energy_tax_fix_keeps_the_vat_basis(hass, freezer):
    freezer.move_to(datetime(2027, 1, 1, 12, 0, tzinfo=AMS))
    entry = await _setup(
        hass, {}, per_unit_government_electricity_tax=0.11085, vat_percentage=0
    )
    await _apply_energy_tax_fix(hass)
    settings = entry.options[CONF_PRICE_SETTINGS]
    assert settings["per_unit_government_electricity_tax"] == 0.10648
    assert settings["vat_percentage"] == 0


async def test_netting_queue_does_not_grow_per_reading(hass):
    await _reading(hass, "sensor.used", 0)
    entry = await _setup(
        hass, {"sensor.used": SOURCE_TYPE_CONSUMPTION}, netting_enabled=True
    )
    for reading in range(1, 21):
        await _reading(hass, "sensor.used", reading)
    tracker = entry.runtime_data.netting_tracker
    assert len(tracker._tax_contributions) == 1
    assert tracker.tax_balance == pytest.approx(20 * 0.10 * 1.21)


# --- meter readings --------------------------------------------------------


@pytest.mark.parametrize(
    ("source_type", "unit", "expected"),
    [
        (SOURCE_TYPE_CONSUMPTION, "Wh", 0.5),
        (SOURCE_TYPE_CONSUMPTION, "kWh", 500),
        (SOURCE_TYPE_CONSUMPTION, "MWh", 500_000),
        (SOURCE_TYPE_GAS, "L", 0.5),
        (SOURCE_TYPE_GAS, "m³", 500),
    ],
)
async def test_meter_unit_is_converted(hass, source_type, unit, expected):
    await _reading(hass, "sensor.meter", 1000, unit)
    await _setup(hass, {"sensor.meter": source_type})
    await _reading(hass, "sensor.meter", 1500, unit)
    mode = "m3_total" if source_type == SOURCE_TYPE_GAS else "kwh_total"
    assert _value(hass, f"sensor_meter_{mode}") == pytest.approx(expected)


async def test_changing_the_meter_unit_books_nothing(hass):
    await _reading(hass, "sensor.meter", 5, "MWh")
    await _setup(hass, {"sensor.meter": SOURCE_TYPE_CONSUMPTION})
    await _reading(hass, "sensor.meter", 5000, "kWh")
    assert _value(hass, "sensor_meter_kwh_total") == pytest.approx(0)
    await _reading(hass, "sensor.meter", 5001, "kWh")
    assert _value(hass, "sensor_meter_kwh_total") == pytest.approx(1)


async def test_meter_glitch_to_zero_is_not_booked(hass):
    """10000 -> 0 -> 10001 is 1 kWh, not 10001."""
    await _reading(hass, "sensor.meter", 10000)
    await _setup(hass, {"sensor.meter": SOURCE_TYPE_CONSUMPTION})
    await _reading(hass, "sensor.meter", 0)
    await _reading(hass, "sensor.meter", 10001)
    assert _value(hass, "sensor_meter_kwh_total") == pytest.approx(1)
    assert _value(hass, "sensor_meter_cost_total") == pytest.approx(0.30 * 1.21)


async def test_meter_glitch_while_the_price_is_missing(hass):
    await _reading(hass, "sensor.meter", 10000)
    await _setup(hass, {"sensor.meter": SOURCE_TYPE_CONSUMPTION})
    hass.states.async_set("sensor.price", "unavailable")
    await _reading(hass, "sensor.meter", 0)
    await _reading(hass, "sensor.meter", 10001)
    hass.states.async_set("sensor.price", "0.20")
    await hass.async_block_till_done()
    assert _value(hass, "sensor_meter_cost_total") == pytest.approx(0.30 * 1.21)


async def test_daily_meter_reset_keeps_counting(hass):
    await _reading(hass, "sensor.meter", 15)
    await _setup(hass, {"sensor.meter": SOURCE_TYPE_CONSUMPTION})
    for reading in (0, 1, 10, 16):
        await _reading(hass, "sensor.meter", reading)
    assert _value(hass, "sensor_meter_kwh_total") == pytest.approx(16)


@pytest.mark.parametrize("bad", ["nan", "inf", "-inf"])
async def test_non_finite_states_do_not_destroy_the_totals(hass, bad):
    await _reading(hass, "sensor.meter", 0)
    await _setup(hass, {"sensor.meter": SOURCE_TYPE_CONSUMPTION})
    await _reading(hass, "sensor.meter", bad)
    hass.states.async_set("sensor.price", bad)
    await _reading(hass, "sensor.meter", 1)
    hass.states.async_set("sensor.price", "0.20")
    await hass.async_block_till_done()
    assert _value(hass, "sensor_meter_cost_total") == pytest.approx(0.30 * 1.21)


# --- fixed costs, disabled and renamed entities ----------------------------


async def test_disabled_sensor_does_not_block_midnight(hass, freezer):
    """Gas-only users disable the electricity sensors; gas costs must go on."""
    freezer.move_to(datetime(2026, 6, 1, 12, 0, tzinfo=AMS))
    er.async_get(hass).async_get_or_create(
        "sensor",
        DOMAIN,
        f"{DOMAIN}_daily_electricity_cost",
        disabled_by=er.RegistryEntryDisabler.USER,
    )
    entry = await _setup(
        hass,
        {},
        per_day_supplier_gas_standing_charge=1.0,
        contract_start_date="2025-06-03",
        reset_on_contract_anniversary=True,
    )
    await _midnight(hass, freezer, 2026, 6, 2)
    assert _value(hass, "daily_gas_cost") == pytest.approx(1.21)

    # The contract-year reset goes on as well: only the new day is left
    await _midnight(hass, freezer, 2026, 6, 3)
    assert _value(hass, "daily_gas_cost") == pytest.approx(1.21)

    await hass.services.async_call(DOMAIN, "reset_all_meters", blocking=True)
    assert _value(hass, "daily_gas_cost") == 0
    assert entry.runtime_data.entities


async def test_daily_costs_after_a_suspended_host(hass, freezer):
    freezer.move_to(datetime(2026, 6, 1, 12, 0, tzinfo=AMS))
    await _setup(hass, {}, per_day_supplier_gas_standing_charge=1.0)
    await _midnight(hass, freezer, 2026, 6, 4)
    assert _value(hass, "daily_gas_cost") == pytest.approx(3 * 1.21)


async def test_renamed_sensors_keep_working(hass):
    await _reading(hass, "sensor.meter", 0)
    await _setup(hass, {"sensor.meter": SOURCE_TYPE_CONSUMPTION})
    await _reading(hass, "sensor.meter", 10)
    ent_reg = er.async_get(hass)
    for suffix, new_id in (
        ("sensor_meter_kwh_total", "sensor.my_kwh"),
        ("net_total_cost", "sensor.my_net_cost"),
    ):
        ent_reg.async_update_entity(_entity_id(hass, suffix), new_entity_id=new_id)
    await hass.async_block_till_done()

    await hass.services.async_call(
        DOMAIN,
        "set_meter_value",
        {"entity_id": "sensor.my_kwh", "value": 42},
        blocking=True,
    )
    assert _value(hass, "sensor_meter_kwh_total") == 42

    total = _entity_id(hass, "total_energy_cost")
    entity = hass.data["entity_components"]["sensor"].get_entity(total)
    await entity.async_update()
    assert entity.native_value == pytest.approx(10 * 0.30 * 1.21)


async def test_services_reject_foreign_entities_and_nan(hass):
    await _setup(hass, {})
    for service, data in (
        ("reset_selected_meters", {"entity_ids": ["sensor.price"]}),
        ("set_meter_value", {"entity_id": "sensor.price", "value": 1}),
    ):
        with pytest.raises(ServiceValidationError):
            await hass.services.async_call(DOMAIN, service, data, blocking=True)
    with pytest.raises(Exception, match="finite"):
        await hass.services.async_call(
            DOMAIN,
            "set_meter_value",
            {"entity_id": _entity_id(hass, "net_total_cost"), "value": "nan"},
            blocking=True,
        )
