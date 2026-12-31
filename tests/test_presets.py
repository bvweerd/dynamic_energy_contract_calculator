"""Test supplier preset configurations."""

import pytest

from custom_components.dynamic_energy_contract_calculator.config_flow import (
    _apply_preset,
)
from custom_components.dynamic_energy_contract_calculator.const import (
    DEFAULT_PRICE_SETTINGS,
    PRESET_GREENCHOICE_GAS_2026,
    PRESET_NEXTENERGY_2026,
    PRESET_ZONNEPLAN_2026,
    SOLAR_BONUS_BASE_MARKET_ONLY,
    SOLAR_BONUS_LIMIT_CONTRACT_YEAR,
    SOLAR_BONUS_WINDOW_FIXED_HOURS,
    SUPPLIER_PRESETS,
)


def test_zonneplan_preset_exists():
    """Test that Zonneplan preset is available."""
    assert "zonneplan_2026" in SUPPLIER_PRESETS
    assert SUPPLIER_PRESETS["zonneplan_2026"] == PRESET_ZONNEPLAN_2026


def test_zonneplan_preset_structure():
    """Test that Zonneplan preset has correct structure and values."""
    preset = PRESET_ZONNEPLAN_2026

    # Test consumption costs (exclusive VAT - will be multiplied by 1.21)
    # Updated to 2026 tariffs
    assert abs(preset["per_unit_supplier_electricity_markup"] - 0.01653) < 0.00001
    assert abs(preset["per_unit_government_electricity_tax"] - 0.09161) < 0.00001
    assert (
        abs(preset["per_day_supplier_electricity_standing_charge"] - 0.17355) < 0.00001
    )
    assert (
        abs(preset["per_day_grid_operator_electricity_connection_fee"] - 1.11438)
        < 0.00001
    )
    assert abs(preset["per_day_government_electricity_tax_rebate"] - 1.42411) < 0.00001

    # Test production revenue (no VAT on production compensation)
    assert (
        abs(preset["per_unit_supplier_electricity_production_markup"] - 0.02) < 0.00001
    )

    # Test VAT settings (prices are exclusive of VAT, integration calculates VAT)
    assert preset["vat_percentage"] == 21.0
    assert preset["production_price_include_vat"] is False

    # Test netting is enabled
    assert preset["netting_enabled"] is True

    # Test solar bonus settings
    assert preset["solar_bonus_enabled"] is True
    assert preset["solar_bonus_percentage"] == 10.0
    assert preset["solar_bonus_annual_kwh_limit"] == 7500.0

    # Test gas settings (not used for Zonneplan electricity)
    assert preset["per_unit_supplier_gas_markup"] == 0.0
    assert preset["per_unit_government_gas_tax"] == 0.0
    assert preset["per_day_grid_operator_gas_connection_fee"] == 0.0
    assert preset["per_day_supplier_gas_standing_charge"] == 0.0


def test_zonneplan_vat_calculation():
    """Test that VAT calculation yields correct inclusive prices."""
    preset = PRESET_ZONNEPLAN_2026
    vat_factor = 1.21

    # Test per-unit costs: exclusive * 1.21 should equal inclusive
    # Inkoopvergoeding: €0.02 inclusive
    assert (
        abs((preset["per_unit_supplier_electricity_markup"] * vat_factor) - 0.02)
        < 0.0001
    )

    # Energiebelasting 2026: €0.1108 inclusive (0.09161 * 1.21)
    assert (
        abs((preset["per_unit_government_electricity_tax"] * vat_factor) - 0.1108)
        < 0.0001
    )

    # Test daily costs: (exclusive * 1.21) should match original daily inclusive
    # Vaste leveringskosten 2026: €6.39/month = €0.21/day inclusive
    daily_standing_charge_incl = (
        preset["per_day_supplier_electricity_standing_charge"] * vat_factor
    )
    assert abs(daily_standing_charge_incl - 0.21) < 0.005

    # Netbeheerkosten 2026: €41.01/month = €1.35/day inclusive
    daily_connection_fee_incl = (
        preset["per_day_grid_operator_electricity_connection_fee"] * vat_factor
    )
    assert abs(daily_connection_fee_incl - (41.01 / 30.416667)) < 0.005

    # Vermindering energiebelasting 2026: €628.96/year = €1.72/day inclusive
    daily_rebate_incl = preset["per_day_government_electricity_tax_rebate"] * vat_factor
    assert abs(daily_rebate_incl - (628.96 / 365)) < 0.005


def test_zonneplan_daily_costs_calculation():
    """Test that daily costs match Zonneplan 2026 monthly rates (with VAT)."""
    preset = PRESET_ZONNEPLAN_2026
    vat_factor = 1.21

    # Calculate monthly costs from daily rates (including VAT)
    # Using 30.416667 days per month (365/12)
    days_per_month = 30.416667

    # Vaste leveringskosten 2026: €6.39 per maand (inclusive VAT)
    monthly_standing_charge = (
        preset["per_day_supplier_electricity_standing_charge"]
        * days_per_month
        * vat_factor
    )
    assert abs(monthly_standing_charge - 6.39) < 0.01

    # Netbeheerkosten 2026: €41.01 per maand (inclusive VAT)
    monthly_connection_fee = (
        preset["per_day_grid_operator_electricity_connection_fee"]
        * days_per_month
        * vat_factor
    )
    assert abs(monthly_connection_fee - 41.01) < 0.01

    # Vermindering energiebelasting 2026: €52.41 per maand (inclusive VAT)
    monthly_rebate = (
        preset["per_day_government_electricity_tax_rebate"]
        * days_per_month
        * vat_factor
    )
    assert abs(monthly_rebate - 628.96 / 12) < 0.01


def test_nextenergy_preset_exists():
    """Test that the NextEnergy preset is available."""
    assert "nextenergy_2026" in SUPPLIER_PRESETS
    assert SUPPLIER_PRESETS["nextenergy_2026"] == PRESET_NEXTENERGY_2026


def test_nextenergy_preset_zonnebonus_terms():
    """The preset carries NextEnergy's published Zonnebonus conditions."""
    preset = PRESET_NEXTENERGY_2026

    assert preset["solar_bonus_enabled"] is True
    # 50% over the bare exchange price
    assert preset["solar_bonus_percentage"] == 50.0
    assert preset["solar_bonus_base"] == SOLAR_BONUS_BASE_MARKET_ONLY
    # Fixed 06:00-22:00 window rather than sunrise to sunset
    assert preset["solar_bonus_window_mode"] == SOLAR_BONUS_WINDOW_FIXED_HOURS
    assert preset["solar_bonus_start_hour"] == 6.0
    assert preset["solar_bonus_end_hour"] == 22.0
    # 6000 kWh per contract year, not per calendar year
    assert preset["solar_bonus_annual_kwh_limit"] == 6000.0
    assert preset["solar_bonus_limit_period"] == SOLAR_BONUS_LIMIT_CONTRACT_YEAR
    # NextEnergy settles on quarter-hour prices
    assert preset["average_prices_to_hourly"] is False


def test_nextenergy_preset_carries_no_supply_tariffs():
    """NextEnergy does not publish supply tariffs, so the preset omits them.

    Absent keys are never written, so loading this preset must not reset
    tariffs the user entered from their own contract.
    """
    unpublished = {
        "per_unit_supplier_electricity_markup",
        "per_unit_government_electricity_tax",
        "per_day_grid_operator_electricity_connection_fee",
        "per_day_supplier_electricity_standing_charge",
        "per_day_government_electricity_tax_rebate",
    }
    assert unpublished.isdisjoint(PRESET_NEXTENERGY_2026)


def test_nextenergy_preset_preserves_existing_settings():
    """Loading the NextEnergy preset leaves gas and electricity tariffs alone."""
    current = dict(DEFAULT_PRICE_SETTINGS)
    current.update(
        {
            "per_unit_supplier_electricity_markup": 0.0181,
            "per_day_supplier_electricity_standing_charge": 0.1735,
            "per_unit_supplier_gas_markup": 0.4105,
            "per_day_supplier_gas_standing_charge": 0.4386,
        }
    )

    result = _apply_preset(current, PRESET_NEXTENERGY_2026)

    # Tariffs the user configured survive untouched
    assert result["per_unit_supplier_electricity_markup"] == 0.0181
    assert result["per_day_supplier_electricity_standing_charge"] == 0.1735
    assert result["per_unit_supplier_gas_markup"] == 0.4105
    assert result["per_day_supplier_gas_standing_charge"] == 0.4386

    # The bonus terms are applied
    assert result["solar_bonus_percentage"] == 50.0
    assert result["solar_bonus_base"] == SOLAR_BONUS_BASE_MARKET_ONLY
    assert result["solar_bonus_annual_kwh_limit"] == 6000.0


def test_nextenergy_and_greenchoice_presets_compose():
    """Electricity from NextEnergy and gas from Greenchoice must coexist."""
    combined = _apply_preset(dict(DEFAULT_PRICE_SETTINGS), PRESET_NEXTENERGY_2026)
    combined = _apply_preset(combined, PRESET_GREENCHOICE_GAS_2026)

    # Gas preset must not clear the NextEnergy Zonnebonus terms
    assert combined["solar_bonus_enabled"] is True
    assert combined["solar_bonus_percentage"] == 50.0
    assert combined["solar_bonus_annual_kwh_limit"] == 6000.0
    assert combined["solar_bonus_base"] == SOLAR_BONUS_BASE_MARKET_ONLY

    # And the gas tariffs are loaded
    assert combined["per_unit_supplier_gas_markup"] == pytest.approx(0.41050)


def test_greenchoice_fixed_costs_are_not_swapped():
    """Greenchoice charges €98.26 per year; the rest is for the grid operator."""
    standing = PRESET_GREENCHOICE_GAS_2026["per_day_supplier_gas_standing_charge"]
    grid = PRESET_GREENCHOICE_GAS_2026["per_day_grid_operator_gas_connection_fee"]
    assert standing * 365 * 1.21 == pytest.approx(98.26, abs=0.01)
    # The total the preset has always booked
    assert standing + grid == pytest.approx(0.66109)


def test_preset_keeps_the_contract_start_date():
    """Loading a preset must not wipe the date the user entered."""
    current = {**DEFAULT_PRICE_SETTINGS, "contract_start_date": "2025-05-01"}
    for preset in SUPPLIER_PRESETS.values():
        assert _apply_preset(current, preset)["contract_start_date"] == "2025-05-01"


def test_zonneplan_rebate_is_the_statutory_amount():
    """€519.80 per year without VAT (Belastingdienst, 2026)."""
    rebate = PRESET_ZONNEPLAN_2026["per_day_government_electricity_tax_rebate"]
    assert rebate * 365 == pytest.approx(519.80, abs=0.01)


def test_energy_tax_2027_preset_changes_only_the_energy_tax():
    """It must be safe to load on top of any supplier's tariffs."""
    current = _apply_preset(dict(DEFAULT_PRICE_SETTINGS), PRESET_ZONNEPLAN_2026)
    result = _apply_preset(current, SUPPLIER_PRESETS["energy_tax_2027"])
    changed = {key for key in result if result[key] != current.get(key)}
    assert changed == {
        "per_unit_government_electricity_tax",
        "per_unit_government_gas_tax",
        "per_day_government_electricity_tax_rebate",
    }


def test_presets_for_2027_do_not_net():
    for name, preset in SUPPLIER_PRESETS.items():
        if name.endswith("_2027"):
            assert not preset.get("netting_enabled")


def test_grid_presets_match_the_published_household_totals():
    """The ACM totals for 2027, including VAT, for 3x25A and average gas use."""
    for operator, total in (("liander", 878.80), ("stedin", 914.47)):
        electricity = SUPPLIER_PRESETS[f"grid_{operator}_electricity_2027"]
        gas = SUPPLIER_PRESETS[f"grid_{operator}_gas_2027"]
        assert len(electricity) == len(gas) == 1
        per_day = sum(electricity.values()) + sum(gas.values())
        assert abs(per_day * 365 * 1.21 - total) < 0.03


@pytest.mark.parametrize(
    "name",
    [n for n, p in SUPPLIER_PRESETS.items() if n.endswith("_2027")],
)
def test_presets_for_2027_follow_the_vat_basis_of_the_user(name):
    """With a price sensor that includes VAT, all amounts are entered including it."""
    preset = SUPPLIER_PRESETS[name]
    markup = "per_unit_supplier_electricity_markup"
    including = _apply_preset(
        {**DEFAULT_PRICE_SETTINGS, "vat_percentage": 0.0, markup: 0.02}, preset
    )
    excluding = _apply_preset(
        {**DEFAULT_PRICE_SETTINGS, "vat_percentage": 21.0, markup: 0.02}, preset
    )

    # The user's own amounts and VAT setting belong together
    assert including["vat_percentage"] == 0.0
    assert including[markup] == excluding[markup] == 0.02
    for key, value in preset.items():
        assert excluding[key] == value
        if key.startswith(("per_unit_", "per_day_")):
            assert including[key] == pytest.approx(value * 1.21, abs=0.00001)
        else:
            assert including[key] == value


def test_combined_presets_keep_one_vat_basis():
    """A later preset must not add VAT to amounts that already include it."""
    settings = {**DEFAULT_PRICE_SETTINGS, "vat_percentage": 0.0}
    for name in ("zonneplan_2026", "greenchoice_gas_2026"):
        settings = _apply_preset(settings, SUPPLIER_PRESETS[name])
    assert settings["vat_percentage"] == 0.0
    assert settings["per_unit_supplier_electricity_markup"] == pytest.approx(
        0.02, abs=1e-5
    )
    assert settings["per_unit_supplier_gas_markup"] == pytest.approx(0.49671, abs=1e-4)
    # Zonneplan pays this amount without VAT
    assert settings["per_unit_supplier_electricity_production_markup"] == 0.02
