"""Tests for the current price sensors and their forecast."""

from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import DeviceInfo

from custom_components.dynamic_energy_contract_calculator import (
    price_sensor as sensor_module,
)
from custom_components.dynamic_energy_contract_calculator.const import (
    SOLAR_BONUS_BASE_MARKET_ONLY,
    SOLAR_BONUS_WINDOW_FIXED_HOURS,
    SOURCE_TYPE_CONSUMPTION,
    SOURCE_TYPE_GAS,
    SOURCE_TYPE_PRODUCTION,
)
from custom_components.dynamic_energy_contract_calculator.sensor import (
    CurrentElectricityPriceSensor,
)


async def test_current_price_sensor_update_branches(hass: HomeAssistant):
    price = CurrentElectricityPriceSensor(
        hass,
        "Price",
        "cp1",
        price_sensor="sensor.p",
        source_type=SOURCE_TYPE_CONSUMPTION,
        price_settings={"vat_percentage": 0.0},
        icon="mdi:flash",
        device=DeviceInfo(identifiers={("d", "4")}),
    )
    # unavailable
    await price.async_update()
    assert not price.available
    hass.states.async_set("sensor.p", "bad")
    await price.async_update()
    assert not price.available

    hass.states.async_set("sensor.p", 1.0)
    await price.async_update()
    assert price.native_value == pytest.approx(1.0)

    gas = CurrentElectricityPriceSensor(
        hass,
        "Gas",
        "cp2",
        price_sensor="sensor.gp",
        source_type=SOURCE_TYPE_GAS,
        price_settings={
            "per_unit_supplier_gas_markup": 0.1,
            "per_unit_government_gas_tax": 0.1,
            "vat_percentage": 0.0,
        },
        icon="mdi:gas-burner",
        device=DeviceInfo(identifiers={("d", "5")}),
    )
    hass.states.async_set("sensor.gp", 1.0)
    await gas.async_update()
    assert gas.native_value == pytest.approx(1.2)

    prod = CurrentElectricityPriceSensor(
        hass,
        "Prod",
        "cp3",
        price_sensor="sensor.pp",
        source_type=SOURCE_TYPE_PRODUCTION,
        price_settings={"production_price_include_vat": True, "vat_percentage": 0.0},
        icon="mdi:flash",
        device=DeviceInfo(identifiers={("d", "6")}),
    )
    hass.states.async_set("sensor.pp", 2.0)
    await prod.async_update()
    assert prod.native_value == pytest.approx(2.0)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(
            "custom_components.dynamic_energy_contract_calculator.price_sensor.async_track_state_change_event",
            lambda *a, **k: "unsub",
        )
        await prod.async_added_to_hass()


async def test_current_price_invalid_source(hass: HomeAssistant):
    sensor = CurrentElectricityPriceSensor(
        hass,
        "Bad",
        "bid",
        price_sensor="sensor.p",
        source_type="other",
        price_settings={"vat_percentage": 0.0},
        icon="mdi:flash",
        device=DeviceInfo(identifiers={("d", "bad")}),
    )
    hass.states.async_set("sensor.p", 1)
    await sensor.async_update()
    assert sensor.native_value == 0


async def test_current_price_helper_methods_cover_edge_cases(hass: HomeAssistant):
    sensor = CurrentElectricityPriceSensor(
        hass,
        "Helper",
        "helper-id",
        price_sensor="sensor.price",
        source_type=SOURCE_TYPE_PRODUCTION,
        price_settings={
            "production_price_include_vat": False,
            "average_prices_to_hourly": True,
            "solar_bonus_enabled": True,
            "solar_bonus_percentage": 10.0,
            "vat_percentage": 0.0,
        },
        icon="mdi:flash",
        device=DeviceInfo(identifiers={("d", "helper")}),
    )

    assert sensor._merge_price_lists(None, None) is None
    merged = sensor._merge_price_lists(
        [{"value": "bad"}, {"value": 1.0}],
        [{"value": 2.5, "price": 2.5}, {"value": 3.0}, {"value": 4.0, "price": 4.0}],
    )
    assert merged == [
        {"value": 2.5, "price": 2.5},
        {"value": 4.0},
        {"value": 4.0, "price": 4.0},
    ]

    assert sensor._is_daylight_at("not-a-timestamp") is False

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(sensor_module, "_ASTRAL_AVAILABLE", False)
        assert sensor._is_daylight_at(datetime(2026, 1, 1, 12, 0, 0)) is True
        assert sensor._get_sunrise_sunset_times(datetime(2026, 1, 1).date()) == (
            None,
            None,
        )

    split_entry = {
        "start": "2026-01-01T06:00:00+00:00",
        "end": "2026-01-01T09:00:00+00:00",
        "price": 0.5,
    }
    split = sensor._split_entry_at_sunrise_sunset(
        split_entry,
        datetime(2026, 1, 1, 7, 0, tzinfo=UTC),
        datetime(2026, 1, 1, 8, 0, tzinfo=UTC),
    )
    assert [entry["start"] for entry in split] == [
        "2026-01-01T06:00:00+00:00",
        "2026-01-01T07:00:00+00:00",
        "2026-01-01T08:00:00+00:00",
    ]
    assert sensor._split_entry_at_sunrise_sunset({"price": 1.0}, None, None) == [
        {"price": 1.0}
    ]


async def test_current_price_average_and_convert_helpers(hass: HomeAssistant):
    sensor = CurrentElectricityPriceSensor(
        hass,
        "Helper",
        "helper-convert",
        price_sensor="sensor.price",
        source_type=SOURCE_TYPE_PRODUCTION,
        price_settings={
            "production_price_include_vat": False,
            "average_prices_to_hourly": True,
            "solar_bonus_enabled": True,
            "solar_bonus_percentage": 10.0,
            "vat_percentage": 0.0,
        },
        icon="mdi:flash",
        device=DeviceInfo(identifiers={("d", "helper-convert")}),
    )

    averaged = sensor._average_to_hourly(
        [
            {
                "start": "2026-01-01T10:00:00+00:00",
                "end": "2026-01-01T10:15:00+00:00",
                "value": 1,
            },
            {
                "start": "2026-01-01T10:15:00+00:00",
                "end": "2026-01-01T10:30:00+00:00",
                "price": 3,
            },
            {
                "start": "2026-01-01T10:30:00+00:00",
                "end": "2026-01-01T10:45:00+00:00",
                "value": "bad",
            },
            {"foo": "bar"},
        ]
    )
    assert averaged[0]["start"] == "2026-01-01T10:00:00+00:00"
    assert averaged[0]["end"] == "2026-01-01T11:00:00+00:00"
    assert averaged[0]["value"] == pytest.approx(2.0)

    sensor.price_settings["average_prices_to_hourly"] = False
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(sensor, "_get_sunrise_sunset_times", lambda _date: (None, None))
        mp.setattr(sensor, "_is_daylight_at", lambda timestamp: "10:" in str(timestamp))
        converted = sensor._convert_raw_prices(
            [
                {
                    "start": "2026-01-01T10:00:00+00:00",
                    "end": "2026-01-01T10:30:00+00:00",
                    "value": 1,
                },
                {
                    "start": "2026-01-01T11:00:00+00:00",
                    "end": "2026-01-01T11:30:00+00:00",
                    "price": "bad",
                },
                {"start": "invalid", "end": "2026-01-01T12:30:00+00:00", "value": 2},
                {"foo": "bar"},
            ]
        )

    assert converted[0]["value"] == pytest.approx(1.1)
    assert converted[0]["solar_bonus_applied"] is True
    assert converted[1]["value"] == pytest.approx(2.0)
    assert converted[1]["solar_bonus_applied"] is False
    assert sensor._convert_raw_prices("invalid") is None


async def test_convert_raw_prices_fixed_window_market_only(hass: HomeAssistant):
    """Forecast prices follow the fixed window and the market-only bonus base.

    A fixed window is defined in local clock hours, so UTC forecast
    timestamps are converted first (hass runs on Europe/Amsterdam here).
    """
    sensor = CurrentElectricityPriceSensor(
        hass,
        "Helper",
        "helper-nextenergy",
        price_sensor="sensor.price",
        source_type=SOURCE_TYPE_PRODUCTION,
        price_settings={
            "production_price_include_vat": False,
            "average_prices_to_hourly": True,
            "per_unit_supplier_electricity_production_markup": -0.022,
            "solar_bonus_enabled": True,
            "solar_bonus_percentage": 50.0,
            "solar_bonus_base": SOLAR_BONUS_BASE_MARKET_ONLY,
            "solar_bonus_window_mode": SOLAR_BONUS_WINDOW_FIXED_HOURS,
            "solar_bonus_start_hour": 6.0,
            "solar_bonus_end_hour": 22.0,
            "vat_percentage": 0.0,
        },
        icon="mdi:flash",
        device=DeviceInfo(identifiers={("d", "helper-nextenergy")}),
    )

    converted = sensor._convert_raw_prices(
        [
            {"start": "2026-06-15T03:00:00+00:00", "value": 0.10},  # 05:00 local
            {"start": "2026-06-15T10:00:00+00:00", "value": 0.10},  # 12:00 local
            {"start": "2026-06-15T20:00:00+00:00", "value": 0.10},  # 22:00 local
            # 13:00 local, below the feed-in charge: the bonus is still due on
            # the market price, even though the net compensation is negative.
            {"start": "2026-06-15T11:00:00+00:00", "value": 0.015},
        ]
    )
    by_start = {entry["start"]: entry for entry in converted}

    # Outside the 06:00-22:00 local window: compensation only, no bonus
    before = by_start["2026-06-15T03:00:00+00:00"]
    assert before["solar_bonus_applied"] is False
    assert before["value"] == pytest.approx(0.10 - 0.022)

    # 22:00 local is the exclusive end of the window
    after = by_start["2026-06-15T20:00:00+00:00"]
    assert after["solar_bonus_applied"] is False
    assert after["value"] == pytest.approx(0.10 - 0.022)

    # Inside the window: 50% of the market price on top of the compensation
    midday = by_start["2026-06-15T10:00:00+00:00"]
    assert midday["solar_bonus_applied"] is True
    assert midday["value"] == pytest.approx(0.10 - 0.022 + 0.05)

    low = by_start["2026-06-15T11:00:00+00:00"]
    assert low["solar_bonus_applied"] is True
    assert low["value"] == pytest.approx(0.015 - 0.022 + 0.0075)

    # An unusable timestamp cannot be placed in the window, so no bonus
    assert sensor._is_in_bonus_window_at("not-a-timestamp") is False
    # A naive timestamp is read as local time
    assert sensor._is_in_bonus_window_at(datetime(2026, 6, 15, 12, 0, 0)) is True


async def test_current_price_scheduling_and_cleanup(hass: HomeAssistant):
    sensor = CurrentElectricityPriceSensor(
        hass,
        "Schedule",
        "schedule-id",
        price_sensor="sensor.price",
        source_type=SOURCE_TYPE_CONSUMPTION,
        price_settings={"vat_percentage": 0.0},
        icon="mdi:flash",
        device=DeviceInfo(identifiers={("d", "schedule")}),
    )
    now = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
    sensor._net_today = [
        {
            "start": "2026-01-01T11:00:00+00:00",
            "end": "2026-01-01T12:00:00+00:00",
            "value": 1.2,
        }
    ]
    sensor._net_tomorrow = [
        {
            "start": "2026-01-02T09:00:00+00:00",
            "end": "2026-01-02T10:00:00+00:00",
            "value": 2.2,
        }
    ]

    scheduled = {}

    def fake_track_point_in_time(hass_arg, callback, when):
        scheduled["when"] = when
        scheduled["callback"] = callback
        return lambda: scheduled.setdefault("unsub_called", True)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(sensor_module.dt_util, "now", lambda: now)
        mp.setattr(
            sensor_module,
            "async_track_point_in_time",
            fake_track_point_in_time,
        )
        sensor._schedule_next_price_change()
        assert scheduled["when"] == datetime(2026, 1, 1, 11, 0, tzinfo=UTC)

        sensor._price_change_unsub = lambda: scheduled.setdefault(
            "cleanup_called", True
        )
        await sensor.async_will_remove_from_hass()

    assert scheduled["cleanup_called"] is True


async def test_current_price_schedule_sunrise_sunset_update(hass: HomeAssistant):
    sensor = CurrentElectricityPriceSensor(
        hass,
        "Sun",
        "sun-id",
        price_sensor="sensor.price",
        source_type=SOURCE_TYPE_PRODUCTION,
        price_settings={
            "production_price_include_vat": False,
            "solar_bonus_enabled": True,
            "average_prices_to_hourly": False,
            "vat_percentage": 0.0,
        },
        icon="mdi:flash",
        device=DeviceInfo(identifiers={("d", "sun")}),
    )
    hass.states.async_set("sensor.price", 1.5)
    now = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
    sunrise = now + timedelta(hours=1)
    sunset = now + timedelta(hours=5)
    tomorrow_sunrise = now + timedelta(days=1, hours=1)
    tomorrow_sunset = now + timedelta(days=1, hours=5)
    calls = {}
    sensor.async_write_ha_state = lambda *args, **kwargs: (
        calls.setdefault("write", 0)
        or calls.__setitem__("write", calls.get("write", 0) + 1)
    )

    def fake_track_point_in_time(hass_arg, callback, when):
        calls["when"] = when
        calls["callback"] = callback
        return lambda: calls.setdefault("unsub", True)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(sensor_module.dt_util, "now", lambda: now)
        mp.setattr(
            sensor,
            "_get_sunrise_sunset_times",
            lambda date_obj: (
                (sunrise, sunset)
                if date_obj == now.date()
                else (tomorrow_sunrise, tomorrow_sunset)
            ),
        )
        mp.setattr(
            sensor_module,
            "async_track_point_in_time",
            fake_track_point_in_time,
        )

        sensor._schedule_bonus_window_updates()
        assert calls["when"] == sunrise

        # Advance the clock to sunrise so _price_with_solar_bonus sees a time
        # that is inside the bonus window (sunrise <= now < sunset).
        mp.setattr(sensor_module.dt_util, "now", lambda: sunrise)
        await calls["callback"](sunrise)

    # Sunrise is what this update exists for, so the state it writes has to
    # carry the bonus — 1.5 + 10% — like the forecast attributes do.
    assert sensor.native_value == pytest.approx(1.65)


async def test_current_price_more_helper_branches(hass: HomeAssistant):
    sensor = CurrentElectricityPriceSensor(
        hass,
        "More Helpers",
        "more-helpers",
        price_sensor="sensor.price",
        source_type=SOURCE_TYPE_CONSUMPTION,
        price_settings={"vat_percentage": 0.0},
        icon="mdi:flash",
        device=DeviceInfo(identifiers={("d", "more-helpers")}),
    )

    assert sensor._normalize_price_entries("bad") is None
    assert (
        sensor._normalize_price_entries(["bad", {"foo": "bar"}, {"value": "bad"}])
        is None
    )
    assert sensor._extract_price_entries(None, ("raw_today",)) is None
    assert (
        sensor._extract_price_entries(
            type("State", (), {"attributes": {"raw_today": "bad"}})(), ("raw_today",)
        )
        is None
    )

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(sensor_module, "_ASTRAL_AVAILABLE", True)
        mp.setattr(
            sensor_module,
            "_astral_sun",
            lambda *a, **k: (_ for _ in ()).throw(ValueError("boom")),
        )
        assert sensor._is_daylight_at(datetime(2026, 1, 1, 8, 0, 0)) is True

    assert sensor._average_to_hourly([]) == []
    fallback_prices = [{"foo": "bar"}]
    assert sensor._average_to_hourly(fallback_prices) == fallback_prices
    assert sensor._get_sunrise_sunset_times("bad-date") == (None, None)
    assert sensor._split_entry_at_sunrise_sunset(
        {"start": "bad", "end": "2026-01-01T09:00:00+00:00"},
        None,
        None,
    ) == [{"start": "bad", "end": "2026-01-01T09:00:00+00:00"}]

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(sensor_module, "_ASTRAL_AVAILABLE", True)
        mp.setattr(sensor.hass.config, "latitude", None)
        assert sensor._is_daylight_at(datetime(2026, 1, 1, 8, 0, tzinfo=UTC)) is True

    merged = sensor._merge_price_lists(
        [{"value": "bad"}],
        [{"value": 1.5}, {"value": 2.0, "price": 2.0}],
    )
    assert merged[0]["value"] == pytest.approx(1.5)
    assert merged[1]["price"] == pytest.approx(2.0)
    merged_existing_price = sensor._merge_price_lists(
        [{"value": 1.0, "price": 1.0}],
        [{"value": 2.0}, {"value": "bad"}],
    )
    assert merged_existing_price[0]["price"] == pytest.approx(3.0)

    avg = sensor._average_to_hourly(
        [
            "bad",
            {"time": datetime(2026, 1, 1, 10, 15), "price": 1.0},
            {"time": object(), "price": 2.0},
            {"time": datetime(2026, 1, 1, 10, 30), "price": 3.0},
            {"time": datetime(2026, 1, 1, 10, 45), "foo": 1},
            {"time": datetime(2026, 1, 1, 11, 0), "value": 4.0},
        ]
    )
    assert avg[0]["time"].startswith("2026-01-01T10:00:00")
    assert avg[1]["value"] == pytest.approx(4.0)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(sensor_module, "_ASTRAL_AVAILABLE", True)
        mp.setattr(
            sensor_module,
            "_astral_sun",
            lambda *a, **k: {
                "sunrise": datetime(2026, 1, 1, 7, 0, tzinfo=UTC),
                "sunset": datetime(2026, 1, 1, 17, 0, tzinfo=UTC),
            },
        )
        assert sensor._is_daylight_at(datetime(2026, 1, 1, 8, 0, 0)) is True

    split = sensor._split_entry_at_sunrise_sunset(
        {
            "time": "2026-01-01T06:00:00+00:00",
            "end": "2026-01-01T09:00:00+00:00",
            "price": 1.0,
        },
        datetime(2026, 1, 1, 7, 0, tzinfo=UTC),
        None,
    )
    assert split[0]["time"] == "2026-01-01T06:00:00+00:00"

    split_obj = sensor._split_entry_at_sunrise_sunset(
        {
            "start": datetime(2026, 1, 1, 6, 0, tzinfo=UTC),
            "end": datetime(2026, 1, 1, 9, 0, tzinfo=UTC),
            "price": 1.0,
        },
        None,
        datetime(2026, 1, 1, 8, 0, tzinfo=UTC),
    )
    assert split_obj[-1]["end"] == "2026-01-01T09:00:00+00:00"


async def test_current_price_update_current_price_fallback_and_tomorrow(
    hass: HomeAssistant,
):
    sensor = CurrentElectricityPriceSensor(
        hass,
        "Update Current",
        "update-current",
        price_sensor=["sensor.a", "sensor.b"],
        source_type=SOURCE_TYPE_CONSUMPTION,
        price_settings={"vat_percentage": 0.0},
        icon="mdi:flash",
        device=DeviceInfo(identifiers={("d", "update-current")}),
    )
    now = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
    sensor._net_today = [{"start": "bad", "end": "bad", "value": 1.0}]
    sensor._net_tomorrow = [
        {
            "start": "2026-01-01T09:00:00+00:00",
            "end": "2026-01-01T11:00:00+00:00",
            "value": 2.5,
        }
    ]

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(sensor_module.dt_util, "now", lambda: now)
        sensor._update_current_price()
    assert sensor.native_value == pytest.approx(2.5)

    sensor._net_today = [
        {
            "start": "2026-01-01T09:00:00+00:00",
            "end": "2026-01-01T11:00:00+00:00",
            "value": 4.2,
        }
    ]
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(sensor_module.dt_util, "now", lambda: now)
        sensor._update_current_price()
    assert sensor.native_value == pytest.approx(4.2)

    sensor._net_today = [
        {"start": "2026-01-01T09:00:00+00:00", "end": None, "value": 9.0}
    ]
    sensor._net_tomorrow = [{"start": "bad", "end": "bad", "value": 3.0}]
    hass.states.async_set("sensor.a", "bad")
    hass.states.async_set("sensor.b", 1.2)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(sensor_module.dt_util, "now", lambda: now)
        sensor._update_current_price()
    # A partial sum is not a price: keep the old value, mark unavailable
    assert sensor.native_value == pytest.approx(4.2)
    assert sensor.available is False

    hass.states.async_set("sensor.a", 0.3)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(sensor_module.dt_util, "now", lambda: now)
        sensor._update_current_price()
    assert sensor.native_value == pytest.approx(1.5)
    assert sensor.available is True


async def test_current_price_schedule_next_change_no_future_event(hass: HomeAssistant):
    sensor = CurrentElectricityPriceSensor(
        hass,
        "No Future",
        "no-future",
        price_sensor="sensor.price",
        source_type=SOURCE_TYPE_CONSUMPTION,
        price_settings={"vat_percentage": 0.0},
        icon="mdi:flash",
        device=DeviceInfo(identifiers={("d", "no-future")}),
    )
    sensor._price_change_unsub = lambda: None
    sensor._net_today = [{"start": "bad"}]
    sensor._net_tomorrow = [{"end": "2026-01-01T11:00:00+00:00"}]
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(
            sensor_module.dt_util,
            "now",
            lambda: datetime(2026, 1, 1, 12, 0, tzinfo=UTC),
        )
        sensor._schedule_next_price_change()
    assert sensor._price_change_unsub is None


async def test_current_price_next_change_callback_runs(hass: HomeAssistant):
    sensor = CurrentElectricityPriceSensor(
        hass,
        "Next Change",
        "next-change",
        price_sensor="sensor.price",
        source_type=SOURCE_TYPE_CONSUMPTION,
        price_settings={"vat_percentage": 0.0},
        icon="mdi:flash",
        device=DeviceInfo(identifiers={("d", "next-change")}),
    )
    now = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
    sensor._net_today = [
        {
            "start": "2026-01-01T11:00:00+00:00",
            "end": "2026-01-01T12:00:00+00:00",
            "value": 1.0,
        }
    ]
    called = {"writes": 0, "updates": 0, "reschedules": 0}
    sensor.async_write_ha_state = lambda *a, **k: called.__setitem__(
        "writes", called["writes"] + 1
    )
    sensor._update_current_price = lambda: called.__setitem__(
        "updates", called["updates"] + 1
    )

    def fake_reschedule():
        called["reschedules"] += 1

    def fake_track_point_in_time(hass_arg, callback, when):
        called["callback"] = callback
        return lambda: None

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(sensor_module.dt_util, "now", lambda: now)
        mp.setattr(sensor_module, "async_track_point_in_time", fake_track_point_in_time)
        sensor._schedule_next_price_change()
        sensor._schedule_next_price_change = fake_reschedule
        await called["callback"](now + timedelta(hours=1))

    assert called["writes"] == 1
    assert called["updates"] == 1
    assert called["reschedules"] == 1


async def test_current_price_convert_non_averaged_branches(hass: HomeAssistant):
    sensor = CurrentElectricityPriceSensor(
        hass,
        "Convert More",
        "convert-more",
        price_sensor="sensor.price",
        source_type=SOURCE_TYPE_PRODUCTION,
        price_settings={
            "production_price_include_vat": False,
            "average_prices_to_hourly": False,
            "solar_bonus_enabled": True,
            "solar_bonus_percentage": 10.0,
            "vat_percentage": 0.0,
        },
        icon="mdi:flash",
        device=DeviceInfo(identifiers={("d", "convert-more")}),
    )
    fake_dt = type(
        "FakeDt",
        (),
        {
            "year": 2026,
            "month": 1,
            "day": 1,
            "hour": 12,
            "date": lambda self: datetime(2026, 1, 1).date(),
        },
    )()

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(sensor, "_get_sunrise_sunset_times", lambda date_obj: (None, None))
        mp.setattr(
            sensor,
            "_split_entry_at_sunrise_sunset",
            lambda entry, sunrise, sunset: [entry],
        )
        mp.setattr(sensor, "_is_daylight_at", lambda timestamp: True)
        converted = sensor._convert_raw_prices(
            [
                {"start": fake_dt, "end": "2026-01-01T13:00:00+00:00", "value": 1.0},
                {"start": "bad", "end": "2026-01-01T13:00:00+00:00", "value": 2.0},
                {"foo": "bar"},
                "bad",
            ]
        )

    assert len(converted) == 2
    assert all(entry["solar_bonus_applied"] is True for entry in converted)


async def test_current_price_convert_averaged_split_defensive_branches(
    hass: HomeAssistant,
):
    sensor = CurrentElectricityPriceSensor(
        hass,
        "Convert Split",
        "convert-split",
        price_sensor="sensor.price",
        source_type=SOURCE_TYPE_PRODUCTION,
        price_settings={
            "production_price_include_vat": False,
            "average_prices_to_hourly": True,
            "solar_bonus_enabled": True,
            "solar_bonus_percentage": 10.0,
            "vat_percentage": 0.0,
        },
        icon="mdi:flash",
        device=DeviceInfo(identifiers={("d", "convert-split")}),
    )
    fake_dt = type(
        "FakeDt",
        (),
        {
            "date": lambda self: datetime(2026, 1, 1).date(),
            "year": 2026,
            "month": 1,
            "day": 1,
            "hour": 12,
        },
    )()

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(sensor, "_get_sunrise_sunset_times", lambda date_obj: (None, None))
        mp.setattr(
            sensor,
            "_split_entry_at_sunrise_sunset",
            lambda entry, sunrise, sunset: [entry],
        )
        mp.setattr(sensor, "_is_daylight_at", lambda timestamp: True)
        converted = sensor._convert_raw_prices(
            [
                {"start": fake_dt, "end": "2026-01-01T13:00:00+00:00", "value": 1.0},
                {"start": "bad", "end": "2026-01-01T13:00:00+00:00", "value": 2.0},
                {"value": 3.0},
                "bad",
            ]
        )

    assert len(converted) >= 1


async def test_current_price_convert_split_timestamp_defensive_branches(
    hass: HomeAssistant,
):
    sensor = CurrentElectricityPriceSensor(
        hass,
        "Convert Split Defensive",
        "convert-split-defensive",
        price_sensor="sensor.price",
        source_type=SOURCE_TYPE_PRODUCTION,
        price_settings={
            "production_price_include_vat": False,
            "average_prices_to_hourly": True,
            "solar_bonus_enabled": True,
            "solar_bonus_percentage": 10.0,
            "vat_percentage": 0.0,
        },
        icon="mdi:flash",
        device=DeviceInfo(identifiers={("d", "convert-split-defensive")}),
    )

    fake_dt = type(
        "FakeDt",
        (),
        {
            "date": lambda self: datetime(2026, 1, 1).date(),
        },
    )()

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(sensor, "_average_to_hourly", lambda raw_prices: raw_prices)
        mp.setattr(sensor, "_get_sunrise_sunset_times", lambda date_obj: (None, None))
        mp.setattr(
            sensor,
            "_split_entry_at_sunrise_sunset",
            lambda entry, sunrise, sunset: [entry],
        )
        mp.setattr(sensor, "_is_daylight_at", lambda timestamp: True)
        converted = sensor._convert_raw_prices(
            [
                {"start": fake_dt, "end": "2026-01-01T13:00:00+00:00", "value": 1.0},
                {"start": "bad", "end": "2026-01-01T13:00:00+00:00", "value": 2.0},
                {"end": "2026-01-01T13:00:00+00:00", "value": 3.0},
            ]
        )

    assert converted[0]["solar_bonus_applied"] is True


async def test_current_price_async_update_without_averaging_schedules_sunrise(
    hass: HomeAssistant,
):
    sensor = CurrentElectricityPriceSensor(
        hass,
        "No Averaging",
        "no-averaging",
        price_sensor="sensor.price",
        source_type=SOURCE_TYPE_PRODUCTION,
        price_settings={
            "production_price_include_vat": False,
            "average_prices_to_hourly": False,
            "solar_bonus_enabled": True,
            "vat_percentage": 0.0,
        },
        icon="mdi:flash",
        device=DeviceInfo(identifiers={("d", "no-averaging")}),
    )
    hass.states.async_set("sensor.price", 1.0, {"raw_today": [], "raw_tomorrow": []})
    called = {}
    sensor._schedule_bonus_window_updates = lambda: called.setdefault("scheduled", True)

    # Pin daylight rather than depend on the wall clock at test time
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(sensor, "_is_daylight_at", lambda timestamp: True)
        await sensor.async_update()

    assert sensor.native_value == pytest.approx(1.1)
    assert called["scheduled"] is True

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(sensor, "_is_daylight_at", lambda timestamp: False)
        await sensor.async_update()

    assert sensor.native_value == pytest.approx(1.0)


async def test_current_price_handle_sunrise_sunset_callback_invalid_float(
    hass: HomeAssistant,
):
    sensor = CurrentElectricityPriceSensor(
        hass,
        "Sun Invalid",
        "sun-invalid",
        price_sensor="sensor.price",
        source_type=SOURCE_TYPE_PRODUCTION,
        price_settings={
            "production_price_include_vat": False,
            "solar_bonus_enabled": True,
            "average_prices_to_hourly": False,
            "vat_percentage": 0.0,
        },
        icon="mdi:flash",
        device=DeviceInfo(identifiers={("d", "sun-invalid")}),
    )
    hass.states.async_set("sensor.price", "bad")
    now = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
    calls = {"writes": 0}
    sensor.async_write_ha_state = lambda *a, **k: calls.__setitem__(
        "writes", calls["writes"] + 1
    )

    def fake_track_point_in_time(hass_arg, callback, when):
        calls["callback"] = callback
        return lambda: None

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(sensor_module.dt_util, "now", lambda: now)
        mp.setattr(
            sensor,
            "_get_sunrise_sunset_times",
            lambda date_obj: (now + timedelta(hours=1), None),
        )
        mp.setattr(sensor_module, "async_track_point_in_time", fake_track_point_in_time)
        sensor._schedule_bonus_window_updates()
        await calls["callback"](now + timedelta(hours=1))

    assert calls["writes"] == 1


async def test_get_sunrise_sunset_times_astral_failure_returns_none(
    hass: HomeAssistant,
):
    """_get_sunrise_sunset_times returns (None, None) and logs debug when astral raises."""
    from datetime import date
    from unittest.mock import patch

    sensor = CurrentElectricityPriceSensor(
        hass,
        "SunFail",
        "sunfail-id",
        price_sensor="sensor.price",
        source_type=SOURCE_TYPE_PRODUCTION,
        price_settings={"vat_percentage": 21.0, "solar_bonus_enabled": True},
        icon="mdi:flash",
        device=DeviceInfo(identifiers={("d", "sunfail")}),
    )
    with patch(
        "custom_components.dynamic_energy_contract_calculator.price_sensor._astral_sun",
        side_effect=ValueError("astral boom"),
    ):
        sunrise, sunset = sensor._get_sunrise_sunset_times(date(2025, 6, 1))
    assert sunrise is None
    assert sunset is None


async def test_split_entry_at_sunrise_sunset_bad_timestamps_returns_original(
    hass: HomeAssistant,
):
    """_split_entry_at_sunrise_sunset returns [entry] for unparsable timestamps."""
    from datetime import datetime as dt

    sensor = CurrentElectricityPriceSensor(
        hass,
        "SplitFail",
        "splitfail-id",
        price_sensor="sensor.price",
        source_type=SOURCE_TYPE_PRODUCTION,
        price_settings={"vat_percentage": 21.0},
        icon="mdi:flash",
        device=DeviceInfo(identifiers={("d", "splitfail")}),
    )
    entry = {"start": "not-a-date", "end": "also-not", "value": 0.1}
    sentinel_sunrise = dt(2025, 6, 1, 5, 0, tzinfo=UTC)
    sentinel_sunset = dt(2025, 6, 1, 21, 0, tzinfo=UTC)
    result = sensor._split_entry_at_sunrise_sunset(
        entry, sentinel_sunrise, sentinel_sunset
    )
    assert result == [entry]


async def test_current_price_state_includes_solar_bonus_without_averaging(
    hass: HomeAssistant,
):
    """Without averaging the state is calculated directly, and must carry the bonus.

    net_prices_today already includes it, so a state without it contradicts
    the sensor's own attributes.
    """
    sensor = CurrentElectricityPriceSensor(
        hass,
        "Direct Price",
        "direct-price",
        price_sensor="sensor.price",
        source_type=SOURCE_TYPE_PRODUCTION,
        price_settings={
            "production_price_include_vat": False,
            "average_prices_to_hourly": False,
            "per_unit_supplier_electricity_production_markup": 0.02,
            "solar_bonus_enabled": True,
            "solar_bonus_percentage": 10.0,
            "vat_percentage": 0.0,
        },
        icon="mdi:flash",
        device=DeviceInfo(identifiers={("d", "direct-price")}),
    )
    hass.states.async_set("sensor.price", 0.10)
    sensor._schedule_bonus_window_updates = lambda: None

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(sensor, "_is_daylight_at", lambda timestamp: True)
        await sensor.async_update()

    assert sensor.native_value == pytest.approx(0.132)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(sensor, "_is_daylight_at", lambda timestamp: False)
        await sensor.async_update()

    assert sensor.native_value == pytest.approx(0.12)


async def test_current_price_fallback_includes_solar_bonus(hass: HomeAssistant):
    """The averaged path falls back to a direct calculation, which needs the bonus too.

    A price sensor that publishes no raw_today leaves _update_current_price
    with nothing to match, so averaging being enabled is no guarantee the
    state comes from the converted forecast.
    """
    sensor = CurrentElectricityPriceSensor(
        hass,
        "Fallback Price",
        "fallback-price",
        price_sensor="sensor.price",
        source_type=SOURCE_TYPE_PRODUCTION,
        price_settings={
            "production_price_include_vat": False,
            "average_prices_to_hourly": True,
            "per_unit_supplier_electricity_production_markup": 0.02,
            "solar_bonus_enabled": True,
            "solar_bonus_percentage": 10.0,
            "vat_percentage": 0.0,
        },
        icon="mdi:flash",
        device=DeviceInfo(identifiers={("d", "fallback-price")}),
    )
    hass.states.async_set("sensor.price", 0.10)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(sensor, "_is_daylight_at", lambda timestamp: True)
        await sensor.async_update()

    assert sensor.native_value == pytest.approx(0.132)


async def test_scheduled_sun_event_writes_bonus_price(hass: HomeAssistant):
    """The sunrise/sunset update exists to change the price, so it must apply the bonus."""
    sensor = CurrentElectricityPriceSensor(
        hass,
        "Sun Event",
        "sun-event-bonus",
        price_sensor="sensor.price",
        source_type=SOURCE_TYPE_PRODUCTION,
        price_settings={
            "production_price_include_vat": False,
            "average_prices_to_hourly": False,
            "per_unit_supplier_electricity_production_markup": 0.02,
            "solar_bonus_enabled": True,
            "solar_bonus_percentage": 10.0,
            "vat_percentage": 0.0,
        },
        icon="mdi:flash",
        device=DeviceInfo(identifiers={("d", "sun-event-bonus")}),
    )
    hass.states.async_set("sensor.price", 0.10)
    now = datetime(2026, 1, 1, 10, 0, tzinfo=UTC)
    sunrise = now + timedelta(hours=1)
    calls = {}
    sensor.async_write_ha_state = lambda *a, **k: calls.setdefault("write", True)

    def fake_track_point_in_time(hass_arg, callback, when):
        calls["callback"] = callback
        return lambda: None

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(sensor_module.dt_util, "now", lambda: now)
        mp.setattr(
            sensor,
            "_get_sunrise_sunset_times",
            lambda date_obj: (sunrise, now + timedelta(hours=5)),
        )
        mp.setattr(sensor, "_is_daylight_at", lambda timestamp: True)
        mp.setattr(sensor_module, "async_track_point_in_time", fake_track_point_in_time)
        sensor._schedule_bonus_window_updates()
        await calls["callback"](sunrise)

    assert sensor.native_value == pytest.approx(0.132)
    assert calls["write"] is True


async def test_schedule_bonus_window_updates_fixed_hours(hass: HomeAssistant):
    """A fixed window schedules on its clock hours, not on the sun."""
    sensor = CurrentElectricityPriceSensor(
        hass,
        "Fixed Window",
        "fixed-window-schedule",
        price_sensor="sensor.price",
        source_type=SOURCE_TYPE_PRODUCTION,
        price_settings={
            "production_price_include_vat": False,
            "average_prices_to_hourly": False,
            "solar_bonus_enabled": True,
            "solar_bonus_window_mode": SOLAR_BONUS_WINDOW_FIXED_HOURS,
            "solar_bonus_start_hour": 6.0,
            "solar_bonus_end_hour": 22.0,
            "vat_percentage": 0.0,
        },
        icon="mdi:flash",
        device=DeviceInfo(identifiers={("d", "fixed-window-schedule")}),
    )
    calls: dict[str, Any] = {}

    def fake_track_point_in_time(hass_arg, callback, when):
        calls["when"] = when
        return lambda: None

    def run_at(local_hour: int) -> datetime:
        pinned = datetime(
            2026, 6, 15, local_hour, 30, tzinfo=ZoneInfo("Europe/Amsterdam")
        )
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(sensor_module.dt_util, "now", lambda: pinned)
            mp.setattr(
                sensor_module,
                "_astral_sun",
                lambda *a, **k: pytest.fail("fixed window must not consult the sun"),
            )
            mp.setattr(
                sensor_module,
                "async_track_point_in_time",
                fake_track_point_in_time,
            )
            sensor._schedule_bonus_window_updates()
        return calls["when"]

    # Before the window opens: next edge is today's start hour
    assert run_at(4).hour == 6
    assert run_at(4).date() == date(2026, 6, 15)

    # Inside the window: next edge is today's end hour
    assert run_at(12).hour == 22
    assert run_at(12).date() == date(2026, 6, 15)

    # After it closes: next edge is tomorrow's start hour
    assert run_at(23).hour == 6
    assert run_at(23).date() == date(2026, 6, 16)


async def test_current_price_state_matches_attributes_nextenergy(
    hass: HomeAssistant,
):
    """The state must not contradict net_prices_today for a NextEnergy setup.

    NextEnergy settles on quarter-hour prices, so average_prices_to_hourly is
    off and the state is calculated directly instead of read from the
    converted forecast. Both paths have to agree, including on the
    market-only bonus base.
    """
    sensor = CurrentElectricityPriceSensor(
        hass,
        "NextEnergy Production",
        "nextenergy-state",
        price_sensor="sensor.price",
        source_type=SOURCE_TYPE_PRODUCTION,
        price_settings={
            "production_price_include_vat": False,
            "average_prices_to_hourly": False,
            "per_unit_supplier_electricity_production_markup": 0.0,
            "solar_bonus_enabled": True,
            "solar_bonus_percentage": 50.0,
            "solar_bonus_base": SOLAR_BONUS_BASE_MARKET_ONLY,
            "solar_bonus_window_mode": SOLAR_BONUS_WINDOW_FIXED_HOURS,
            "solar_bonus_start_hour": 6.0,
            "solar_bonus_end_hour": 22.0,
            "vat_percentage": 0.0,
        },
        icon="mdi:flash",
        device=DeviceInfo(identifiers={("d", "nextenergy-state")}),
    )
    hass.states.async_set(
        "sensor.price",
        0.10,
        {"raw_today": [{"start": "2026-06-15T10:00:00+00:00", "value": 0.10}]},
    )
    # The pinned clock is in the past, so a real timer would fire at once on
    # an entity that was never added to a platform.
    sensor._schedule_bonus_window_updates = lambda: None

    # 12:00 local, inside the 06:00-22:00 window
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(
            sensor_module.dt_util,
            "now",
            lambda: datetime(2026, 6, 15, 10, 0, tzinfo=UTC),
        )
        await sensor.async_update()

    assert sensor.native_value == pytest.approx(0.15)
    forecast = sensor.extra_state_attributes["net_prices_today"]
    assert forecast[0]["value"] == pytest.approx(0.15)
    assert sensor.native_value == pytest.approx(forecast[0]["value"])

    # 04:00 local, outside the window
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(
            sensor_module.dt_util,
            "now",
            lambda: datetime(2026, 6, 15, 2, 0, tzinfo=UTC),
        )
        await sensor.async_update()

    assert sensor.native_value == pytest.approx(0.10)
