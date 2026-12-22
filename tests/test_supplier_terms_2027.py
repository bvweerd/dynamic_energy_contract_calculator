"""The 2027 feed-in terms of Zonneplan and NextEnergy, booked end to end."""

from datetime import datetime

import pytest
from homeassistant.helpers import entity_registry as er
from test_booking import AMS, _custom_integrations, _reading, _setup, _value

from custom_components.dynamic_energy_contract_calculator.config_flow import (
    _apply_preset,
)
from custom_components.dynamic_energy_contract_calculator.const import (
    DEFAULT_PRICE_SETTINGS,
    DOMAIN,
    PRESET_NEXTENERGY_2026,
    PRESET_NEXTENERGY_2027,
    PRESET_ZONNEPLAN_2026,
    PRESET_ZONNEPLAN_2027,
    SOURCE_TYPE_PRODUCTION,
)

__all__ = ["_custom_integrations"]

FED = {"sensor.fed": SOURCE_TYPE_PRODUCTION}
MARKUP = "per_unit_supplier_electricity_production_markup"


async def _sun(hass, up):
    hass.states.async_set("sun.sun", "above_horizon" if up else "below_horizon")
    await hass.async_block_till_done()


async def _price(hass, value):
    hass.states.async_set("sensor.price", str(value))
    await hass.async_block_till_done()


def _binary(hass, entry, key):
    entity_id = er.async_get(hass).async_get_entity_id(
        "binary_sensor", DOMAIN, f"{entry.entry_id}_{key}"
    )
    return hass.states.get(entity_id).state


async def _zonneplan(hass, freezer, **settings):
    freezer.move_to(datetime(2027, 6, 1, 12, 0, tzinfo=AMS))
    await _sun(hass, True)
    await _reading(hass, "sensor.fed", 0)
    return await _setup(
        hass, FED, **{**PRESET_ZONNEPLAN_2027, MARKUP: 0.02, **settings}
    )


async def test_zonneplan_pays_the_allowance_by_day_only(hass, freezer):
    await _zonneplan(hass, freezer)
    await _reading(hass, "sensor.fed", 10)
    by_day = 10 * (0.20 + 0.02) * 1.10
    assert _value(hass, "sensor_fed_profit_total") == pytest.approx(by_day)
    assert _value(hass, "current_production_price") == pytest.approx(0.22 * 1.10)

    freezer.move_to(datetime(2027, 6, 1, 23, 30, tzinfo=AMS))
    await _sun(hass, False)
    await _reading(hass, "sensor.fed", 15)
    assert _value(hass, "sensor_fed_profit_total") == pytest.approx(by_day + 5 * 0.20)
    await _price(hass, 0.10)
    assert _value(hass, "current_production_price") == pytest.approx(0.10)


async def test_zonneplan_allowance_ends_at_the_limit(hass, freezer):
    """A delta over the limit is split; the bonus and allowance end together."""
    await _zonneplan(hass, freezer, solar_bonus_annual_kwh_limit=8.0)
    await _reading(hass, "sensor.fed", 10)
    booked = 8 * 0.22 * 1.10 + 2 * 0.20
    assert _value(hass, "sensor_fed_profit_total") == pytest.approx(booked)
    assert _value(hass, "current_production_price") == pytest.approx(0.20)
    await _reading(hass, "sensor.fed", 11)
    assert _value(hass, "sensor_fed_profit_total") == pytest.approx(booked + 0.20)


async def test_zonneplan_negative_prices(hass, freezer):
    """The allowance needs no positive price, and its kWh use up the limit."""
    entry = await _zonneplan(hass, freezer, solar_bonus_annual_kwh_limit=10.0)
    await _price(hass, -0.05)
    await _reading(hass, "sensor.fed", 4)
    assert _value(hass, "sensor_fed_cost_total") == pytest.approx(4 * 0.03)
    assert _value(hass, "sensor_fed_profit_total") == 0
    assert entry.runtime_data.solar_bonus_tracker.year_production_kwh == 4


async def test_all_sensors_agree_when_a_delta_crosses_the_limit(hass, freezer):
    """The kWh sensors update after the profit sensor has used up the limit."""
    entry = await _zonneplan(hass, freezer, solar_bonus_annual_kwh_limit=10.0)
    assert _binary(hass, entry, "production_price_positive") == "on"
    await _price(hass, -0.01)
    assert _binary(hass, entry, "production_price_positive") == "on"
    await _reading(hass, "sensor.fed", 11)
    # 11 x -0.01 + 10 x 0.02 is positive, plus 10% over 10 kWh x 0.01
    assert _value(hass, "sensor_fed_profit_total") == pytest.approx(0.09 + 0.01)
    assert _value(hass, "sensor_fed_kwh_during_profit_total") == 11
    assert _value(hass, "sensor_fed_kwh_during_cost_total") == 0
    # Without the allowance the price is negative
    assert _binary(hass, entry, "production_price_positive") == "off"

    await _reading(hass, "sensor.fed", 12)
    assert _value(hass, "sensor_fed_cost_total") == pytest.approx(0.01)
    assert _value(hass, "sensor_fed_kwh_during_cost_total") == 1


async def test_zonneplan_forecast_shows_the_allowance_by_day_only(hass, freezer):
    freezer.move_to(datetime(2027, 6, 1, 12, 0, tzinfo=AMS))
    await _setup(hass, FED, **{**PRESET_ZONNEPLAN_2027, MARKUP: 0.02})
    hass.states.async_set(
        "sensor.price",
        "0.20",
        {
            "raw_today": [
                {
                    "start": f"2027-06-01T{hour}:00:00+02:00",
                    "end": f"2027-06-01T{hour}:15:00+02:00",
                    "value": 0.20,
                }
                for hour in ("02", "12")
            ]
        },
    )
    await hass.async_block_till_done()
    entity_id = er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, f"{DOMAIN}_current_production_price"
    )
    prices = hass.states.get(entity_id).attributes["net_prices_today"]
    assert [entry["value"] for entry in prices] == pytest.approx([0.20, 0.22 * 1.10])


async def _nextenergy(hass, freezer, now, **settings):
    freezer.move_to(now)
    await _reading(hass, "sensor.fed", 0)
    return await _setup(
        hass,
        FED,
        **{
            **PRESET_NEXTENERGY_2027,
            "contract_start_date": "2026-07-01",
            **settings,
        },
    )


async def test_nextenergy_maximum_is_pro_rata_in_the_first_year(hass, freezer):
    """1 January to 1 July 2027 is 181 days: 75 x 181 / 365."""
    entry = await _nextenergy(hass, freezer, datetime(2027, 3, 1, 12, 0, tzinfo=AMS))
    assert _binary(hass, entry, "solar_bonus_active") == "on"
    await _reading(hass, "sensor.fed", 1000)
    maximum = 75 * 181 / 365
    assert _value(hass, "solar_bonus_total") == pytest.approx(maximum)
    assert _value(hass, "sensor_fed_profit_total") == pytest.approx(200 + maximum)
    assert _binary(hass, entry, "solar_bonus_active") == "off"
    assert _value(hass, "current_production_price") == pytest.approx(0.20)

    # The next contract year has the full maximum
    freezer.move_to(datetime(2027, 7, 2, 12, 0, tzinfo=AMS))
    await _reading(hass, "sensor.fed", 3000)
    assert _value(hass, "solar_bonus_total") == pytest.approx(75)


async def test_nextenergy_bonus_of_2026_does_not_count(hass, freezer):
    """A bonus earned before 2027 stays, on top of the new maximum."""
    entry = await _nextenergy(hass, freezer, datetime(2026, 12, 30, 12, 0, tzinfo=AMS))
    await _reading(hass, "sensor.fed", 1000)
    assert _value(hass, "solar_bonus_total") == pytest.approx(100)

    assert await hass.config_entries.async_unload(entry.entry_id)
    freezer.move_to(datetime(2027, 1, 2, 12, 0, tzinfo=AMS))
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await _reading(hass, "sensor.fed", 1000)
    await _reading(hass, "sensor.fed", 1100)
    assert _value(hass, "solar_bonus_total") == pytest.approx(110)

    # The part of 2027 survives a restart as well
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await _reading(hass, "sensor.fed", 3000)
    assert _value(hass, "solar_bonus_total") == pytest.approx(100 + 75 * 181 / 365)


async def test_nextenergy_bonus_lapses_with_another_device(hass, freezer):
    entry = await _nextenergy(
        hass,
        freezer,
        datetime(2027, 3, 1, 12, 0, tzinfo=AMS),
        other_feed_in_device=True,
    )
    await _reading(hass, "sensor.fed", 10)
    assert _value(hass, "sensor_fed_profit_total") == pytest.approx(2.0)
    assert _value(hass, "solar_bonus_total") == 0
    assert _value(hass, "current_production_price") == pytest.approx(0.20)
    assert _binary(hass, entry, "solar_bonus_active") == "off"


async def test_another_device_changes_nothing_for_other_suppliers(hass, freezer):
    await _zonneplan(hass, freezer, other_feed_in_device=True)
    await _reading(hass, "sensor.fed", 10)
    assert _value(hass, "sensor_fed_profit_total") == pytest.approx(10 * 0.22 * 1.10)


@pytest.mark.parametrize("preset", [PRESET_ZONNEPLAN_2026, PRESET_NEXTENERGY_2026])
async def test_new_settings_do_not_change_existing_entries(hass, freezer, preset):
    """An entry from before the settings existed keeps its results in 2027."""
    freezer.move_to(datetime(2027, 3, 1, 21, 30, tzinfo=AMS))
    await _sun(hass, False)
    await _reading(hass, "sensor.fed", 0)
    old = {
        key: value
        for key, value in preset.items()
        if key
        not in (
            "solar_bonus_annual_euro_limit",
            "solar_bonus_limits_production_markup",
            "solar_bonus_solar_only",
        )
    }
    await _setup(hass, FED, **{**old, "production_price_include_vat": False})
    await _reading(hass, "sensor.fed", 1000)
    # Zonneplan 2026: allowance at night, no bonus. NextEnergy 2026: 50%, uncapped
    assert _value(hass, "sensor_fed_profit_total") == pytest.approx(
        220 if preset is PRESET_ZONNEPLAN_2026 else 300
    )


def test_switching_supplier_clears_the_other_suppliers_terms():
    settings = _apply_preset(dict(DEFAULT_PRICE_SETTINGS), PRESET_NEXTENERGY_2027)
    assert settings["solar_bonus_annual_euro_limit"] == 75
    assert settings["solar_bonus_solar_only"] is True
    settings = _apply_preset(settings, PRESET_ZONNEPLAN_2027)
    assert settings["solar_bonus_annual_euro_limit"] == 0
    assert settings["solar_bonus_solar_only"] is False
    assert settings["solar_bonus_limits_production_markup"] is True
    settings = _apply_preset(settings, PRESET_NEXTENERGY_2026)
    assert settings["solar_bonus_limits_production_markup"] is False


def test_presets_never_answer_for_the_user():
    """Whether another device is present is a fact only the user knows."""
    for preset in (PRESET_ZONNEPLAN_2027, PRESET_NEXTENERGY_2027):
        assert "other_feed_in_device" not in preset
