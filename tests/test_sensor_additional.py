from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity import DeviceInfo
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.dynamic_energy_contract_calculator import sensor as sensor_module
from custom_components.dynamic_energy_contract_calculator.const import (
    CONF_PRICE_SENSOR,
    CONF_PRICE_SENSOR_GAS,
    CONF_PRICE_SETTINGS,
    CONF_SOURCE_TYPE,
    CONF_SOURCES,
    DOMAIN,
    SOURCE_TYPE_CONSUMPTION,
    SOURCE_TYPE_GAS,
    SOURCE_TYPE_PRODUCTION,
    SUBENTRY_TYPE_SOURCE,
)
from custom_components.dynamic_energy_contract_calculator.entity import (
    DynamicEnergySensor,
)
from custom_components.dynamic_energy_contract_calculator.sensor import (
    DailyElectricityCostSensor,
    DailyGasCostSensor,
    SolarBonusStatusSensor,
    TotalCostSensor,
    TotalEnergyCostSensor,
)
from custom_components.dynamic_energy_contract_calculator.sensor import (
    async_setup_entry as sensor_async_setup_entry,
)


async def test_dynamic_energy_sensor_modes(hass: HomeAssistant):
    price_settings = {"vat_percentage": 0.0, "production_price_include_vat": False}

    # profit_total with negative price
    sensor_profit = DynamicEnergySensor(
        hass,
        "Profit",
        "p1",
        "sensor.energy",
        SOURCE_TYPE_CONSUMPTION,
        price_settings,
        price_sensor="sensor.price",
        mode="profit_total",
    )
    sensor_profit._last_energy = 0
    hass.states.async_set("sensor.energy", 1)
    hass.states.async_set("sensor.price", -0.2)
    await sensor_profit.async_update()
    assert sensor_profit.native_value == pytest.approx(0.2)

    # kwh_during_cost_total for consumption
    sensor_kwh_cost = DynamicEnergySensor(
        hass,
        "KwhCost",
        "kc1",
        "sensor.energy",
        SOURCE_TYPE_CONSUMPTION,
        price_settings,
        price_sensor="sensor.price",
        mode="kwh_during_cost_total",
    )
    sensor_kwh_cost._last_energy = 0
    hass.states.async_set("sensor.energy", 2)
    hass.states.async_set("sensor.price", 0.5)
    await sensor_kwh_cost.async_update()
    assert sensor_kwh_cost.native_value == pytest.approx(2)

    # kwh_during_profit_total for production (also hits production_price_include_vat False)
    sensor_kwh_profit = DynamicEnergySensor(
        hass,
        "KwhProfit",
        "kp1",
        "sensor.prod",
        SOURCE_TYPE_PRODUCTION,
        price_settings,
        price_sensor="sensor.price",
        mode="kwh_during_profit_total",
    )
    sensor_kwh_profit._last_energy = 0
    hass.states.async_set("sensor.prod", 1)
    hass.states.async_set("sensor.price", 0.5)
    await sensor_kwh_profit.async_update()
    assert sensor_kwh_profit.native_value == pytest.approx(1)


async def test_dynamic_sensor_added_to_hass(hass: HomeAssistant):
    sensor = DynamicEnergySensor(
        hass,
        "Added",
        "aid",
        "sensor.energy",
        SOURCE_TYPE_CONSUMPTION,
        {},
        price_sensor="sensor.price",
        mode="cost_total",
    )

    called = []

    def fake_track(h, e_id, cb):
        called.append(e_id)
        return "unsub"

    sensor.async_on_remove = lambda unsub: called.append("unsub")

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(
            "custom_components.dynamic_energy_contract_calculator.entity.async_track_state_change_event",
            fake_track,
        )
        await sensor.async_added_to_hass()

    assert called == ["sensor.energy", "unsub", "sensor.price", "unsub"]


async def test_total_cost_sensor_added(hass: HomeAssistant):
    dummy = DynamicEnergySensor(
        hass,
        "D",
        "d1",
        "sensor.energy",
        SOURCE_TYPE_CONSUMPTION,
        {},
        price_sensor="sensor.price",
        mode="cost_total",
    )
    dummy.entity_id = "sensor.d_cost_d1"
    sensor = TotalCostSensor(
        hass,
        "Total",
        "tid",
        DeviceInfo(identifiers={("d", "1")}),
        source_sensors=[dummy],
    )
    called = []

    def fake_track(h, e_id, cb):
        called.append(e_id)
        return "unsub"

    sensor.async_on_remove = lambda unsub: called.append("unsub")

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(
            "custom_components.dynamic_energy_contract_calculator.summary_sensors.async_track_state_change_event",
            fake_track,
        )
        await sensor.async_added_to_hass()

    assert called == [dummy.entity_id, "unsub"]


async def test_daily_cost_sensors(hass: HomeAssistant):
    e = DailyElectricityCostSensor(
        hass,
        "E",
        "eid",
        {
            "per_day_grid_operator_electricity_connection_fee": 0.1,
            "vat_percentage": 0.0,
        },
        DeviceInfo(identifiers={("d", "1")}),
    )
    g = DailyGasCostSensor(
        hass,
        "G",
        "gid",
        {"per_day_supplier_gas_standing_charge": 0.2, "vat_percentage": 0.0},
        DeviceInfo(identifiers={("d", "2")}),
    )
    e.async_write_ha_state = lambda *a, **k: None
    g.async_write_ha_state = lambda *a, **k: None
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(
            "custom_components.dynamic_energy_contract_calculator.sensor.async_track_time_change",
            lambda *a, **k: "unsub",
        )
        await e.async_added_to_hass()
        await g.async_added_to_hass()

    await e.async_update()
    await g.async_update()
    # The day the sensors start is not charged; the next midnight is
    next_midnight = datetime.now() + timedelta(days=1)
    await e._handle_daily_addition(next_midnight)
    await g._handle_daily_addition(next_midnight)
    assert e.native_value > 0
    assert g.native_value > 0


async def test_total_energy_cost_sensor_branches(hass: HomeAssistant):
    er_reg = er.async_get(hass)
    er_reg.async_get_or_create("sensor", DOMAIN, "net_uid", suggested_object_id="net")
    er_reg.async_get_or_create(
        "sensor", DOMAIN, "fixed_uid", suggested_object_id="fixed"
    )
    hass.states.async_set("sensor.net", "bad")
    hass.states.async_set("sensor.fixed", "bad")
    sensor = TotalEnergyCostSensor(
        hass,
        "Total",
        "teid",
        net_cost_unique_id="net_uid",
        fixed_cost_unique_ids=["fixed_uid"],
        device=DeviceInfo(identifiers={("d", "3")}),
    )
    await sensor.async_update()
    assert sensor.native_value == 0

    called = []

    def fake_track(h, e_id, cb):
        called.append(e_id)
        return "unsub"

    sensor.async_on_remove = lambda unsub: called.append("unsub")

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(
            "custom_components.dynamic_energy_contract_calculator.summary_sensors.async_track_state_change_event",
            fake_track,
        )
        await sensor.async_added_to_hass()
    assert set(called) == {"sensor.net", "sensor.fixed", "unsub"}

    called_event = {}
    sensor.async_write_ha_state = lambda *a, **k: called_event.setdefault("write", True)

    async def fake_update():
        called_event.setdefault("update", True)

    sensor.async_update = fake_update
    event = type("E", (), {"data": {"entity_id": "sensor.net"}})()
    await sensor._handle_input_event(event)
    assert called_event == {"update": True, "write": True}


async def test_async_setup_entry_gas(hass: HomeAssistant):
    from custom_components.dynamic_energy_contract_calculator import async_setup
    from custom_components.dynamic_energy_contract_calculator.sensor import (
        async_setup_entry,
    )

    await async_setup(hass, {})
    hass.states.async_set("sensor.gas", 0)
    hass.states.async_set("sensor.gprice", 0)
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_PRICE_SENSOR_GAS: ["sensor.gprice"]},
        options={CONF_PRICE_SETTINGS: {}},
        subentries_data=[
            {
                "subentry_type": SUBENTRY_TYPE_SOURCE,
                "data": {
                    CONF_SOURCE_TYPE: SOURCE_TYPE_GAS,
                    CONF_SOURCES: ["sensor.gas"],
                },
                "title": SOURCE_TYPE_GAS,
                "unique_id": None,
            }
        ],
    )
    entry.add_to_hass(hass)
    from custom_components.dynamic_energy_contract_calculator import RuntimeData

    entry.runtime_data = RuntimeData()
    added = []

    async def add_entities(entities, update=False, config_subentry_id=None):
        added.extend(entities)

    await async_setup_entry(hass, entry, add_entities)
    await hass.async_block_till_done()
    assert isinstance(added, list)

    # Run the unload callbacks, as unloading the entry would
    await entry._async_process_on_unload(hass)


async def test_additional_branches(hass: HomeAssistant):
    price_settings = {"vat_percentage": 0.0, "production_price_include_vat": False}

    prod_sensor = DynamicEnergySensor(
        hass,
        "ProdCost",
        "pc3",
        "sensor.prod",
        SOURCE_TYPE_PRODUCTION,
        price_settings,
        price_sensor="sensor.price",
        mode="kwh_during_cost_total",
    )
    prod_sensor._last_energy = 0
    hass.states.async_set("sensor.prod", 2)
    hass.states.async_set("sensor.price", -0.5)
    await prod_sensor.async_update()
    assert prod_sensor.native_value == pytest.approx(2)

    cons_sensor = DynamicEnergySensor(
        hass,
        "ConsProfit",
        "cp4",
        "sensor.energy",
        SOURCE_TYPE_CONSUMPTION,
        price_settings,
        price_sensor="sensor.price",
        mode="kwh_during_profit_total",
    )
    cons_sensor._last_energy = 0
    hass.states.async_set("sensor.energy", 3)
    hass.states.async_set("sensor.price", -0.1)
    await cons_sensor.async_update()
    assert cons_sensor.native_value == pytest.approx(3)


async def test_solar_bonus_status_sensor_update(hass: HomeAssistant):
    tracker = type(
        "Tracker",
        (),
        {"year_production_kwh": 12.345, "total_bonus_euro": 6.789},
    )()
    sensor = SolarBonusStatusSensor(
        hass,
        "Solar Bonus",
        "solar-status",
        DeviceInfo(identifiers={("d", "solar-status")}),
        tracker,
    )

    await sensor.async_update()

    assert sensor.native_value == pytest.approx(6.789)
    assert sensor.extra_state_attributes == {
        "year_production_kwh": 12.35,
        "total_bonus_euro": 6.79,
    }


async def test_total_cost_sensor_added_with_platform_updates(hass: HomeAssistant):
    sensor = TotalCostSensor(
        hass,
        "Total",
        "with-platform",
        DeviceInfo(identifiers={("d", "platform")}),
        source_sensors=[],
    )
    sensor.platform = object()
    calls = {}
    sensor.async_write_ha_state = lambda *a, **k: (
        calls.setdefault("write", 0)
        or calls.__setitem__("write", calls.get("write", 0) + 1)
    )

    async def fake_update():
        calls["updated"] = True

    sensor.async_update = fake_update
    await sensor.async_added_to_hass()
    assert calls["updated"] is True


async def test_total_energy_cost_invalid_fixed_and_net_values(hass: HomeAssistant):
    er_reg = er.async_get(hass)
    er_reg.async_get_or_create(
        "sensor", DOMAIN, "net_uid_bad", suggested_object_id="net_bad"
    )
    er_reg.async_get_or_create(
        "sensor", DOMAIN, "fixed_uid_bad", suggested_object_id="fixed_bad"
    )
    hass.states.async_set("sensor.net_bad", "bad")
    hass.states.async_set("sensor.fixed_bad", "bad")
    sensor = TotalEnergyCostSensor(
        hass,
        "Total",
        "bad-values",
        net_cost_unique_id="net_uid_bad",
        fixed_cost_unique_ids=["fixed_uid_bad"],
        device=DeviceInfo(identifiers={("d", "bad-values")}),
    )
    await sensor.async_update()
    assert sensor.native_value == 0


async def test_total_energy_cost_invalid_value_branches(hass: HomeAssistant):
    sensor = TotalEnergyCostSensor(
        hass,
        "Total",
        "invalid-branches",
        net_cost_unique_id="",
        fixed_cost_unique_ids=[],
        device=DeviceInfo(identifiers={("d", "invalid-branches")}),
    )
    sensor.net_cost_entity_id = "sensor.net_invalid"
    sensor.fixed_cost_entity_ids = ["sensor.fixed_invalid"]
    hass.states.async_set("sensor.net_invalid", "not-a-number")
    hass.states.async_set("sensor.fixed_invalid", "not-a-number")
    await sensor.async_update()
    assert sensor.native_value == 0


async def test_total_energy_cost_added_with_platform_updates(hass: HomeAssistant):
    sensor = TotalEnergyCostSensor(
        hass,
        "Total",
        "platform-energy",
        net_cost_unique_id="",
        fixed_cost_unique_ids=[],
        device=DeviceInfo(identifiers={("d", "platform-energy")}),
    )
    sensor.platform = object()
    calls = {}
    sensor.async_write_ha_state = lambda *a, **k: (
        calls.setdefault("writes", 0)
        or calls.__setitem__("writes", calls.get("writes", 0) + 1)
    )

    async def fake_update():
        calls["updated"] = True

    sensor.async_update = fake_update
    await sensor.async_added_to_hass()
    assert calls["updated"] is True


async def test_sensor_async_setup_entry_creates_new_trackers(hass: HomeAssistant):
    from custom_components.dynamic_energy_contract_calculator import RuntimeData

    hass.data.setdefault(DOMAIN, {})
    hass.states.async_set("sensor.energy", 0, {"friendly_name": "Energy Meter"})
    hass.states.async_set("sensor.price", 0)
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_PRICE_SENSOR: ["sensor.price"]},
        options={
            CONF_PRICE_SETTINGS: {
                "netting_enabled": True,
                "solar_bonus_enabled": True,
                "contract_start_date": "2025-01-01",
            }
        },
        entry_id="entry-create",
        subentries_data=[
            {
                "subentry_type": SUBENTRY_TYPE_SOURCE,
                "data": {
                    CONF_SOURCE_TYPE: SOURCE_TYPE_PRODUCTION,
                    CONF_SOURCES: ["sensor.energy"],
                },
                "title": SOURCE_TYPE_PRODUCTION,
                "unique_id": None,
            }
        ],
    )
    entry.add_to_hass(hass)
    entry.runtime_data = RuntimeData()
    added = []

    async def add_entities(entities, update=False, config_subentry_id=None):
        added.extend(entities)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(
            sensor_module.NettingTracker,
            "async_create",
            AsyncMock(
                return_value=type(
                    "Netting",
                    (),
                    {
                        "tax_balance_per_sensor": {},
                        "net_consumption_kwh": 0.0,
                        "in_force": True,
                    },
                )()
            ),
        )
        mp.setattr(
            sensor_module.SolarBonusTracker,
            "async_create",
            AsyncMock(
                return_value=type(
                    "Solar",
                    (),
                    {
                        "year_production_kwh": 0.0,
                        "total_bonus_euro": 0.0,
                        "limit_period": "calendar_year",
                        "limit_reached": lambda self, limit: False,
                    },
                )()
            ),
        )
        await sensor_async_setup_entry(hass, entry, add_entities)

    assert "entry-create" in hass.data[DOMAIN]["netting"]
    assert "entry-create" in hass.data[DOMAIN]["solar_bonus"]

    # Run the unload callbacks, as unloading the entry would
    await entry._async_process_on_unload(hass)


async def test_sensor_async_setup_entry_reuses_trackers_and_anniversary_callback(
    hass: HomeAssistant,
):
    from custom_components.dynamic_energy_contract_calculator import RuntimeData

    class DummyTracker:
        def __init__(self):
            self.updated = None
            self.reset = 0
            self.next_anniversary = datetime(2026, 1, 2, tzinfo=UTC).date()
            self.tax_balance_per_sensor = {}
            self.net_consumption_kwh = 0.0
            self.in_force = True

        def update_price_settings(self, price_settings):
            self.updated = price_settings

        async def async_reset_year(self):
            self.reset += 1

        async def async_reset_all(self):
            self.reset += 1

        def get_next_anniversary_date(self):
            return self.next_anniversary

        limit_period = "calendar_year"

        def limit_reached(self, annual_limit_kwh):
            return False

    existing_netting = DummyTracker()
    existing_solar = DummyTracker()
    hass.data.setdefault(DOMAIN, {})
    hass.data[DOMAIN]["netting"] = {"entry-reuse": existing_netting}
    hass.data[DOMAIN]["solar_bonus"] = {"entry-reuse": existing_solar}
    hass.states.async_set("sensor.energy", 0, {"friendly_name": "Energy Meter"})
    hass.states.async_set("sensor.gas", 0, {"friendly_name": "Gas Meter"})
    hass.states.async_set("sensor.price", 0)
    hass.states.async_set("sensor.gas_price", 0)

    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_PRICE_SENSOR_GAS: "sensor.gas_price",
            CONF_PRICE_SENSOR: "sensor.price",
        },
        options={
            CONF_PRICE_SETTINGS: {
                "netting_enabled": True,
                "solar_bonus_enabled": True,
                "reset_on_contract_anniversary": True,
                "contract_start_date": "2025-01-02",
            }
        },
        entry_id="entry-reuse",
        subentries_data=[
            {
                "subentry_type": SUBENTRY_TYPE_SOURCE,
                "data": {
                    CONF_SOURCE_TYPE: SOURCE_TYPE_CONSUMPTION,
                    CONF_SOURCES: ["sensor.energy"],
                },
                "title": SOURCE_TYPE_CONSUMPTION,
                "unique_id": None,
            },
            {
                "subentry_type": SUBENTRY_TYPE_SOURCE,
                "data": {
                    CONF_SOURCE_TYPE: SOURCE_TYPE_GAS,
                    CONF_SOURCES: ["sensor.gas"],
                },
                "title": SOURCE_TYPE_GAS,
                "unique_id": None,
            },
            {
                "subentry_type": SUBENTRY_TYPE_SOURCE,
                "data": {
                    CONF_SOURCE_TYPE: SOURCE_TYPE_PRODUCTION,
                    CONF_SOURCES: ["sensor.energy"],
                },
                "title": SOURCE_TYPE_PRODUCTION,
                "unique_id": None,
            },
        ],
    )
    entry.add_to_hass(hass)
    entry.runtime_data = RuntimeData()
    added = []
    unloads = []

    def add_entities(entities, update=False, config_subentry_id=None):
        added.extend(entities)

    entry.async_on_unload = lambda unsub: unloads.append(unsub)

    scheduled = {}

    def fake_track_time_change(hass_arg, callback, **kwargs):
        scheduled["callback"] = callback
        return "unsub"

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(sensor_module, "async_track_time_change", fake_track_time_change)
        await sensor_async_setup_entry(hass, entry, add_entities)

    assert existing_netting.updated == entry.options[CONF_PRICE_SETTINGS]
    assert entry.runtime_data.netting_tracker is existing_netting
    assert entry.runtime_data.solar_bonus_tracker is existing_solar
    assert any(entity.unique_id == f"{DOMAIN}_solar_bonus_total" for entity in added)
    assert any(
        entity.unique_id == f"{DOMAIN}_current_gas_consumption_price"
        for entity in added
    )
    assert unloads == ["unsub"]

    for entity in added:
        entity.async_reset = AsyncMock()
        entity.async_write_ha_state = lambda *a, **k: None

    await scheduled["callback"](datetime(2026, 1, 2, 0, 0, tzinfo=UTC))
    assert existing_netting.reset == 1
    # The bonus limit is counted per calendar year here, so the contract
    # anniversary must leave it alone.
    assert existing_solar.reset == 0
    # Meters reset, prices and the tracker-backed bonus total do not
    resettable = [e for e in added if e._resets_with_contract_year]
    assert resettable
    assert all(e.async_reset.await_count == 1 for e in resettable)
    assert all(
        e.async_reset.await_count == 0
        for e in added
        if not e._resets_with_contract_year
    )
