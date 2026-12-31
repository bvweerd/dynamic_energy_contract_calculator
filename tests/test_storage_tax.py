"""The estimated energy tax correction for a home battery."""

from datetime import UTC, datetime, timedelta

import pytest
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)
from test_booking import AMS, SETTINGS, _custom_integrations, _reading, _value

from custom_components.dynamic_energy_contract_calculator.config_flow import (
    PRICE_SECTIONS,
)
from custom_components.dynamic_energy_contract_calculator.const import (
    CONF_HOME_BATTERY,
    CONF_PRICE_SENSOR,
    CONF_PRICE_SETTINGS,
    CONF_SOURCE_TYPE,
    CONF_SOURCES,
    DEFAULT_HOME_BATTERY,
    DOMAIN,
    SOURCE_TYPE_CONSUMPTION,
    SOURCE_TYPE_PRODUCTION,
    SUBENTRY_TYPE_SOURCE,
)
from custom_components.dynamic_energy_contract_calculator.diagnostics import (
    async_get_config_entry_diagnostics,
)

__all__ = ["_custom_integrations"]

RATE = 0.10 * 1.21  # SETTINGS: energy tax plus VAT
KEY = "storage_tax_correction"
METERS = ("sensor.used", "sensor.fed", "sensor.charge", "sensor.discharge")


class House:
    """Four cumulative meters and a clock."""

    def __init__(self, hass, freezer, start):
        self.hass = hass
        self.freezer = freezer
        self.now = start
        self.readings = dict.fromkeys(METERS, 100.0)
        freezer.move_to(start)

    async def setup(self, settings=None, **battery):
        for entity_id, value in self.readings.items():
            await _reading(self.hass, entity_id, value)
        self.hass.states.async_set("sensor.price", "0.20")
        self.entry = MockConfigEntry(
            domain=DOMAIN,
            version=2,
            data={
                CONF_PRICE_SENSOR: ["sensor.price"],
                CONF_PRICE_SETTINGS: {**SETTINGS, **(settings or {})},
                CONF_HOME_BATTERY: {
                    **DEFAULT_HOME_BATTERY,
                    "enabled": True,
                    "charge_sensors": ["sensor.charge"],
                    "discharge_sensors": ["sensor.discharge"],
                    "efficiency": 100.0,
                    **battery,
                },
            },
            subentries_data=[
                {
                    "subentry_type": SUBENTRY_TYPE_SOURCE,
                    "title": source_type,
                    "unique_id": None,
                    "data": {CONF_SOURCE_TYPE: source_type, CONF_SOURCES: [entity_id]},
                }
                for entity_id, source_type in (
                    ("sensor.used", SOURCE_TYPE_CONSUMPTION),
                    ("sensor.fed", SOURCE_TYPE_PRODUCTION),
                )
            ],
        )
        self.entry.add_to_hass(self.hass)
        assert await self.hass.config_entries.async_setup(self.entry.entry_id)
        await self.hass.async_block_till_done()
        return self

    async def flow(self, **kwh):
        """Add energy to the meters in the current quarter-hour."""
        for name, delta in kwh.items():
            entity_id = f"sensor.{name}"
            self.readings[entity_id] += delta
            await _reading(self.hass, entity_id, self.readings[entity_id])

    async def tick(self, moment=None):
        """Go to the next quarter-hour (or *moment*) and let the timers run."""
        self.now = moment or self.now + timedelta(minutes=15)
        self.freezer.move_to(self.now + timedelta(seconds=6))
        async_fire_time_changed(self.hass, self.now + timedelta(seconds=6))
        await self.hass.async_block_till_done()

    async def quarter(self, **kwh):
        await self.flow(**kwh)
        await self.tick()

    async def stop(self):
        assert await self.hass.config_entries.async_unload(self.entry.entry_id)

    async def start(self):
        assert await self.hass.config_entries.async_setup(self.entry.entry_id)
        await self.hass.async_block_till_done()

    @property
    def tracker(self):
        return self.entry.runtime_data.storage_tax_tracker

    @property
    def euro(self):
        return _value(self.hass, KEY)


@pytest.fixture
def house(hass, freezer):
    return House(hass, freezer, datetime(2027, 3, 1, 12, 0, tzinfo=AMS))


# --- what earns a correction -------------------------------------------------


async def test_grid_energy_that_is_fed_back(hass, house):
    await house.setup()
    await house.quarter(used=2, charge=2)
    assert house.euro == 0
    await house.quarter(fed=1.5, discharge=2)
    # 0.5 kWh was used at home and stays taxed
    assert house.euro == pytest.approx(1.5 * RATE)
    state = hass.states.get(
        "sensor.decc_summary_sensors_storage_tax_correction_estimate"
    )
    assert state.attributes["corrected_kwh"] == 1.5
    assert state.attributes["battery_grid_kwh"] == 0
    assert state.attributes["active"] is True
    assert state.attributes["estimate"] is True


async def test_solar_energy_earns_nothing(house):
    await house.setup()
    await house.quarter(charge=3, fed=1)
    await house.quarter(discharge=3, fed=3)
    assert house.euro == 0


async def test_mixed_content_is_taken_in_proportion(house):
    await house.setup()
    await house.quarter(used=1, charge=4)  # 1 from the grid, 3 from the sun
    await house.quarter(discharge=2, fed=2)
    assert house.euro == pytest.approx(0.5 * RATE)
    await house.quarter(discharge=2, fed=2)
    assert house.euro == pytest.approx(1.0 * RATE)
    # The battery is empty: more discharge than was charged earns nothing
    await house.quarter(discharge=2, fed=2)
    assert house.euro == pytest.approx(1.0 * RATE)


async def test_losses_stay_taxed(house):
    await house.setup(efficiency=80.0)
    await house.quarter(used=10, charge=10)
    await house.quarter(discharge=10, fed=10)
    assert house.euro == pytest.approx(8 * RATE)


async def test_capacity_limits_the_content(house):
    """Without a cap an efficiency set too high would let the ledger grow."""
    await house.setup(capacity=5.0)
    await house.quarter(charge=5)
    await house.quarter(used=5, charge=5)
    assert house.tracker.grid_content == pytest.approx(2.5)
    assert house.tracker.solar_content == pytest.approx(2.5)


async def test_flows_in_different_quarters_do_not_match(house):
    """Importing in one quarter and charging in the next is solar charging."""
    await house.setup()
    await house.quarter(used=2)
    await house.quarter(charge=2)
    await house.quarter(discharge=2)
    await house.quarter(fed=2)
    assert house.euro == 0


async def test_vat_can_be_left_out(house):
    await house.setup(include_vat=False)
    await house.quarter(used=1, charge=1)
    await house.quarter(discharge=1, fed=1)
    assert house.euro == pytest.approx(0.10)


# --- when it applies ---------------------------------------------------------


async def test_nothing_before_the_start_date(hass, freezer):
    """The quarter before midnight is 2026, and so is what it charged."""
    house = House(hass, freezer, datetime(2026, 12, 31, 23, 45, tzinfo=AMS))
    await house.setup(start_date="2020-01-01")
    assert house.tracker.active is False
    await house.quarter(used=2, charge=2, discharge=1, fed=1)
    assert house.euro == 0
    assert house.tracker.active is True
    await house.quarter(discharge=1, fed=1)
    assert house.euro == 0
    await house.quarter(used=2, charge=2)
    await house.quarter(discharge=1, fed=1)
    assert house.euro == pytest.approx(RATE)


async def test_nothing_while_netting_applies(house):
    """conftest keeps the netting scheme in force."""
    await house.setup(settings={"netting_enabled": True})
    await house.quarter(used=2, charge=2)
    await house.quarter(discharge=2, fed=2)
    assert house.euro == 0
    assert house.tracker.active is False


async def test_off_by_default(hass, house):
    await house.setup(enabled=False)
    assert house.tracker is None
    assert (
        er.async_get(hass).async_get_entity_id("sensor", DOMAIN, f"{DOMAIN}_{KEY}")
        is None
    )
    diagnostics = await async_get_config_entry_diagnostics(hass, house.entry)
    assert diagnostics["storage_tax"] == {"enabled": False}


@pytest.mark.parametrize(
    "start",
    [
        datetime(2027, 3, 28, 0, 30, tzinfo=UTC),  # 02:00 becomes 03:00
        datetime(2027, 10, 31, 0, 30, tzinfo=UTC),  # 03:00 becomes 02:00
    ],
)
async def test_clock_change(hass, freezer, start):
    """Every quarter counts once, also in the hour that repeats or is skipped."""
    house = await House(hass, freezer, start).setup()
    for _ in range(6):
        await house.quarter(used=1, charge=1)
        await house.quarter(discharge=1, fed=1)
    assert house.euro == pytest.approx(6 * RATE)


# --- totals ------------------------------------------------------------------


@pytest.mark.parametrize("in_total", [False, True])
async def test_net_total_only_on_request(hass, house, in_total):
    await house.setup(include_in_total=in_total)
    price = _value(hass, "current_production_price")
    await house.quarter(used=1, charge=1)
    await house.quarter(discharge=1, fed=1)
    without = 1 * 0.30 * 1.21 - 1 * 0.20
    expected = without - RATE if in_total else without
    assert _value(hass, "net_total_cost") == pytest.approx(expected)
    assert _value(hass, "total_energy_cost") == pytest.approx(expected)
    assert _value(hass, "sensor_fed_profit_total") == pytest.approx(0.20)
    # It must never look like a higher feed-in price
    assert _value(hass, "current_production_price") == price == 0.20


async def test_reset_leaves_the_battery_content(hass, house):
    await house.setup(include_in_total=True)
    await house.quarter(used=2, charge=2)
    await house.quarter(discharge=1, fed=1)
    await hass.services.async_call(DOMAIN, "reset_all_meters", blocking=True)
    await hass.async_block_till_done()
    assert house.euro == 0
    assert _value(hass, "net_total_cost") == 0
    await house.quarter(discharge=1, fed=1)
    assert house.euro == pytest.approx(RATE)

    entity_id = "sensor.decc_summary_sensors_storage_tax_correction_estimate"
    await hass.services.async_call(
        DOMAIN, "set_meter_value", {"entity_id": entity_id, "value": 5}, blocking=True
    )
    await house.quarter(used=1, charge=1)
    await house.quarter(discharge=1, fed=1)
    assert house.euro == pytest.approx(5 + RATE)


async def test_contract_year_reset_includes_the_last_quarter(hass, freezer):
    house = House(hass, freezer, datetime(2027, 5, 31, 23, 30, tzinfo=AMS))
    await house.setup(
        settings={
            "contract_start_date": "2026-06-01",
            "reset_on_contract_anniversary": True,
        }
    )
    await house.quarter(used=1, charge=1)
    await house.quarter(discharge=1, fed=1)
    assert house.now == datetime(2027, 6, 1, 0, 0, tzinfo=AMS)
    assert house.euro == 0


# --- unreliable meters and restarts ------------------------------------------


async def test_meter_reset_and_glitch(house):
    await house.setup()
    await house.flow(used=1, charge=1)
    house.readings["sensor.charge"] = 0.0
    await house.flow(charge=0)
    await house.flow(charge=1)
    await house.quarter(used=1)
    assert house.tracker.grid_content == pytest.approx(2)

    before = house.readings["sensor.discharge"]
    house.readings["sensor.discharge"] = 0.0
    await house.flow(discharge=0)
    house.readings["sensor.discharge"] = before
    await house.quarter(discharge=1, fed=5)
    assert house.euro == pytest.approx(RATE)


async def test_unit_is_converted(hass, house):
    await house.setup()
    for reading in (100_000, 102_000):
        await _reading(hass, "sensor.charge", reading, "Wh")
    await house.quarter(used=5)
    assert house.tracker.grid_content == pytest.approx(2)


async def test_short_outage_within_a_quarter_changes_nothing(hass, house):
    await house.setup()
    await _reading(hass, "sensor.charge", "unavailable")
    await house.quarter(used=2, charge=2)
    assert house.tracker.grid_content == pytest.approx(2)


async def test_long_outage_never_earns_a_correction(hass, house):
    """The energy of several quarters cannot be matched with one quarter."""
    await house.setup()
    await _reading(hass, "sensor.charge", "unavailable")
    await house.quarter(used=2)
    await house.quarter(used=2, charge=4)
    assert house.tracker.grid_content == 0
    assert house.tracker.solar_content == pytest.approx(4)

    await house.quarter(used=4, charge=4)
    await _reading(hass, "sensor.discharge", "unknown")
    await house.quarter(fed=4)
    await house.quarter(discharge=4, fed=4)
    assert house.euro == 0
    # It did leave the battery
    assert house.tracker.grid_content == pytest.approx(2)


async def test_restart_within_a_quarter(house):
    await house.setup()
    await house.flow(used=1, charge=1)
    await house.stop()
    house.readings["sensor.used"] += 1
    house.readings["sensor.charge"] += 1
    for entity_id in ("sensor.used", "sensor.charge"):
        await _reading(house.hass, entity_id, house.readings[entity_id])
    await house.start()
    await house.tick()
    assert house.tracker.grid_content == pytest.approx(2)


async def test_restart_after_hours(house):
    """Totals and content survive; the energy in between is not matched."""
    await house.setup()
    await house.quarter(used=4, charge=4)
    await house.quarter(discharge=1, fed=1)
    await house.flow(discharge=1, fed=1)
    await house.stop()
    house.now += timedelta(hours=3)
    house.freezer.move_to(house.now)
    await house.flow(used=5, charge=5)
    await house.start()
    # The quarter that was cut off is settled with what was measured
    assert house.euro == pytest.approx(2 * RATE)
    await house.tick()
    assert house.tracker.grid_content == pytest.approx(2)
    assert house.tracker.solar_content == pytest.approx(5)


async def test_crash_does_not_count_twice(house, hass_storage):
    """After a crash totals and readings both go back to the last quarter."""
    await house.setup()
    await house.quarter(used=4, charge=4)
    await house.flow(discharge=1, fed=1)
    snapshot = house.tracker._data_to_save()
    await house.quarter()
    assert house.euro == pytest.approx(RATE)
    await house.stop()
    key = next(key for key in hass_storage if "_storage_tax_" in key)
    hass_storage[key]["data"] = snapshot
    await house.start()
    assert house.euro == pytest.approx(RATE)
    await house.quarter()
    assert house.euro == pytest.approx(RATE)


async def test_suspended_host(house):
    await house.setup()
    house.now += timedelta(hours=3)
    house.freezer.move_to(house.now)
    await house.quarter(used=5, charge=5)
    assert house.tracker.grid_content == 0


# --- several batteries -------------------------------------------------------


async def test_several_batteries_are_added_up_once(hass, house):
    await _reading(hass, "sensor.charge_2", 0)
    await house.setup(
        charge_sensors=["sensor.charge", "sensor.charge_2", "sensor.charge"]
    )
    await _reading(hass, "sensor.charge_2", 2)
    await house.quarter(used=10, charge=1)
    assert house.tracker.grid_content == pytest.approx(3)
    # One import kWh cannot charge two batteries
    await _reading(hass, "sensor.charge_2", 4)
    await house.quarter(used=1, charge=2)
    assert house.tracker.grid_content == pytest.approx(4)
    assert house.tracker.solar_content == pytest.approx(3)


# --- settings ----------------------------------------------------------------


async def _battery_form(hass, entry, **changes):
    result = await hass.config_entries.options.async_init(entry.entry_id)
    battery = {
        **DEFAULT_HOME_BATTERY,
        "enabled": True,
        "charge_sensors": ["sensor.charge"],
        "discharge_sensors": ["sensor.discharge"],
        **changes,
    }
    form = {**{name: {} for name in PRICE_SECTIONS}, "home_battery": battery}
    return await hass.config_entries.options.async_configure(result["flow_id"], form)


async def test_options_flow_turns_it_on(hass, house):
    await house.setup(enabled=False)
    result = await _battery_form(hass, house.entry)
    assert result["type"] == FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert house.entry.options[CONF_HOME_BATTERY]["enabled"] is True
    assert house.tracker is not None
    diagnostics = await async_get_config_entry_diagnostics(hass, house.entry)
    assert diagnostics["storage_tax"]["enabled"] is True


@pytest.mark.parametrize(
    ("changes", "error"),
    [
        ({"start_date": "2026-12-31"}, "start_too_early"),
        ({"efficiency": 150}, "efficiency_out_of_range"),
        ({"capacity": -1}, "capacity_negative"),
        ({"charge_sensors": []}, "battery_sensor_missing"),
        (
            {"discharge_sensors": ["sensor.charge"]},
            "sensor_used_twice",
        ),
        ({"charge_sensors": ["sensor.used"]}, "sensor_used_twice"),
    ],
)
async def test_options_flow_errors(hass, house, changes, error):
    # A configured sensor stays selectable; the others must be energy sensors
    await house.setup(charge_sensors=["sensor.charge", "sensor.used"])
    for entity_id in METERS:
        hass.states.async_set(
            entity_id,
            "100",
            {
                "unit_of_measurement": "kWh",
                "device_class": "energy",
                "state_class": "total_increasing",
            },
        )
    result = await _battery_form(hass, house.entry, **changes)
    assert result["errors"] == {"base": error}


async def test_saved_battery_does_not_block_another_change(hass, house):
    """A source added later may use a battery sensor; tariffs must stay editable."""
    await house.setup(charge_sensors=["sensor.import"])
    result = await hass.config_entries.options.async_init(house.entry.entry_id)
    form = {name: {} for name in [*PRICE_SECTIONS, "home_battery"]}
    form["gas"] = {"per_unit_supplier_gas_markup": 0.12}
    result = await hass.config_entries.options.async_configure(result["flow_id"], form)
    assert result["type"] == FlowResultType.CREATE_ENTRY
