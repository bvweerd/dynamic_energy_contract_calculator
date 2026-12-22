"""Constants for the Dynamic Energy Contract Calculator integration."""

from datetime import date
from typing import Any

from homeassistant.const import Platform

# Domain of the integration
DOMAIN = "dynamic_energy_contract_calculator"
DOMAIN_ABBREVIATION = "DECC"

PLATFORMS: list[Platform] = [Platform.SENSOR, Platform.BINARY_SENSOR]

# Configuration keys
CONF_SOURCE_TYPE = "source_type"
CONF_SOURCES = "sources"
CONF_PRICE_SENSOR = "price_sensor"
CONF_PRICE_SENSOR_GAS = "price_sensor_gas"
CONF_PRICE_SETTINGS = "price_settings"

# Possible source types
SOURCE_TYPE_CONSUMPTION = "Electricity consumption"
SOURCE_TYPE_PRODUCTION = "Electricity production"
SOURCE_TYPE_GAS = "Gas consumption"

# allowed values for source_type
SOURCE_TYPES = [
    SOURCE_TYPE_CONSUMPTION,
    SOURCE_TYPE_PRODUCTION,
    SOURCE_TYPE_GAS,
]

CONF_CONFIGS = "configurations"

# Solar bonus: which amount the bonus percentage is applied to.
# Suppliers differ here. Zonneplan pays a percentage over the full feed-in
# compensation (market price + purchase allowance), NextEnergy pays a
# percentage over the bare exchange price only.
SOLAR_BONUS_BASE_MARKET_PLUS_MARKUP = "market_plus_markup"
SOLAR_BONUS_BASE_MARKET_ONLY = "market_only"
SOLAR_BONUS_BASE_OPTIONS = [
    SOLAR_BONUS_BASE_MARKET_PLUS_MARKUP,
    SOLAR_BONUS_BASE_MARKET_ONLY,
]

# Solar bonus: which part of the day qualifies for the bonus.
# Zonneplan uses sunrise to sunset, NextEnergy a fixed 06:00-22:00 window.
SOLAR_BONUS_WINDOW_SUNRISE_SUNSET = "sunrise_sunset"
SOLAR_BONUS_WINDOW_FIXED_HOURS = "fixed_hours"
SOLAR_BONUS_WINDOW_OPTIONS = [
    SOLAR_BONUS_WINDOW_SUNRISE_SUNSET,
    SOLAR_BONUS_WINDOW_FIXED_HOURS,
]

# Solar bonus: the period over which the annual kWh limit is counted.
# Zonneplan resets per calendar year, NextEnergy per contract year.
SOLAR_BONUS_LIMIT_CALENDAR_YEAR = "calendar_year"
SOLAR_BONUS_LIMIT_CONTRACT_YEAR = "contract_year"
SOLAR_BONUS_LIMIT_PERIOD_OPTIONS = [
    SOLAR_BONUS_LIMIT_CALENDAR_YEAR,
    SOLAR_BONUS_LIMIT_CONTRACT_YEAR,
]

PRICE_SETTINGS_KEYS = [
    "per_unit_supplier_electricity_markup",
    "per_unit_supplier_electricity_production_markup",
    "per_unit_government_electricity_tax",
    "per_unit_supplier_gas_markup",
    "per_unit_government_gas_tax",
    "per_day_grid_operator_electricity_connection_fee",
    "per_day_supplier_electricity_standing_charge",
    "per_day_government_electricity_tax_rebate",
    "per_day_grid_operator_gas_connection_fee",
    "per_day_supplier_gas_standing_charge",
    "vat_percentage",
    "production_price_include_vat",
    "netting_enabled",
    "average_prices_to_hourly",
    "solar_bonus_enabled",
    "solar_bonus_percentage",
    "solar_bonus_annual_kwh_limit",
    "solar_bonus_base",
    "solar_bonus_window_mode",
    "solar_bonus_start_hour",
    "solar_bonus_end_hour",
    "solar_bonus_limit_period",
    "contract_start_date",
    "reset_on_contract_anniversary",
]

DEFAULT_PRICE_SETTINGS = {
    "per_unit_supplier_electricity_markup": 0.02,
    "per_unit_supplier_electricity_production_markup": 0.0,
    "per_unit_government_electricity_tax": 0.09161,  # statutory 2026 rate
    "per_unit_supplier_gas_markup": 0.0,
    "per_unit_government_gas_tax": 0.0,
    "per_day_grid_operator_electricity_connection_fee": 0.25,
    "per_day_supplier_electricity_standing_charge": 0.25,
    "per_day_government_electricity_tax_rebate": 0.25,
    "per_day_grid_operator_gas_connection_fee": 0.0,
    "per_day_supplier_gas_standing_charge": 0.0,
    "vat_percentage": 21.0,
    "production_price_include_vat": True,
    "netting_enabled": False,
    "average_prices_to_hourly": True,
    "solar_bonus_enabled": False,
    "solar_bonus_percentage": 10.0,
    "solar_bonus_annual_kwh_limit": 7500.0,
    "solar_bonus_base": SOLAR_BONUS_BASE_MARKET_PLUS_MARKUP,
    "solar_bonus_window_mode": SOLAR_BONUS_WINDOW_SUNRISE_SUNSET,
    "solar_bonus_start_hour": 6.0,
    "solar_bonus_end_hour": 22.0,
    "solar_bonus_limit_period": SOLAR_BONUS_LIMIT_CALENDAR_YEAR,
    "contract_start_date": "",
    "reset_on_contract_anniversary": False,
}

# Preset configurations for common suppliers
# Zonneplan 2026: All values are EXCLUSIVE of VAT (21%)
# The integration will add VAT on top of these values
# Contract values (inclusive VAT) converted: value_incl_vat / 1.21
PRESET_ZONNEPLAN_2026 = {
    "per_unit_supplier_electricity_markup": 0.01653,  # €0.02 incl. VAT / 1.21
    "per_unit_supplier_electricity_production_markup": 0.02,  # €0.02 (No VAT on production)
    "per_unit_government_electricity_tax": 0.09161,  # statutory 2026 rate
    "per_unit_supplier_gas_markup": 0.0,
    "per_unit_government_gas_tax": 0.0,
    "per_day_grid_operator_electricity_connection_fee": 1.11438,
    "per_day_supplier_electricity_standing_charge": 0.17355,  # €0.21 incl. VAT / 1.21
    "per_day_government_electricity_tax_rebate": 1.42411,  # €519.80 per year / 365
    "per_day_grid_operator_gas_connection_fee": 0.0,
    "per_day_supplier_gas_standing_charge": 0.0,
    "vat_percentage": 21.0,
    "production_price_include_vat": False,  # No VAT on production compensation (teruglevering)
    "netting_enabled": True,
    "average_prices_to_hourly": False,  # settles per quarter-hour since 2026-08-01
    "solar_bonus_enabled": True,
    "solar_bonus_percentage": 10.0,
    "solar_bonus_annual_kwh_limit": 7500.0,
    # 10% over market price + €0.02 purchase allowance, sunrise to sunset,
    # 7500 kWh per calendar year.
    "solar_bonus_base": SOLAR_BONUS_BASE_MARKET_PLUS_MARKUP,
    "solar_bonus_window_mode": SOLAR_BONUS_WINDOW_SUNRISE_SUNSET,
    "solar_bonus_start_hour": 6.0,
    "solar_bonus_end_hour": 22.0,
    "solar_bonus_limit_period": SOLAR_BONUS_LIMIT_CALENDAR_YEAR,
    "reset_on_contract_anniversary": True,
}

# Greenchoice 2026: Gas only
# All values are EXCLUSIVE of VAT (21%)
# Contract: Nederlands Groen 1 jaar
PRESET_GREENCHOICE_GAS_2026 = {
    "per_unit_supplier_electricity_markup": 0.0,
    "per_unit_supplier_electricity_production_markup": 0.0,
    "per_unit_government_electricity_tax": 0.0,
    "per_day_grid_operator_electricity_connection_fee": 0.0,
    "per_day_supplier_electricity_standing_charge": 0.0,
    "per_day_government_electricity_tax_rebate": 0.0,
    "per_unit_supplier_gas_markup": 0.41050,  # €0.49671 incl. VAT / 1.21
    "per_unit_government_gas_tax": 0.60066,  # €0.7268 incl. VAT / 1.21
    "per_day_grid_operator_gas_connection_fee": 0.22249,  # €0.26921 incl. VAT / 1.21
    "per_day_supplier_gas_standing_charge": 0.43860,  # €0.53071 incl. VAT / 1.21
    "vat_percentage": 21.0,
    "production_price_include_vat": True,
    "netting_enabled": False,
    "average_prices_to_hourly": True,
    "solar_bonus_enabled": False,
    "solar_bonus_percentage": 10.0,
    "solar_bonus_annual_kwh_limit": 7500.0,
    "reset_on_contract_anniversary": False,
}

# NextEnergy 2026: Zonnebonus contract terms.
#
# Deliberately carries no supply tariffs. NextEnergy does not publish its
# inkoopvergoeding, vaste leveringskosten or netbeheerkosten: they depend on
# when a customer signed up and are only visible in the app. Comparison sites
# quote conflicting figures, so those fields are left out entirely — keys
# absent from a preset are not written, which keeps whatever the user
# configured from their own tarievenblad.
#
# Everything below is published by NextEnergy itself.
PRESET_NEXTENERGY_2026 = {
    # NextSolar is sold on charging no per-kWh feed-in cost.
    "per_unit_supplier_electricity_production_markup": 0.0,
    # NextEnergy settles on quarter-hour prices.
    "average_prices_to_hourly": False,
    # Zonnebonus: 50% over the bare exchange price, for electricity fed back
    # between 06:00 and 22:00, up to 6000 kWh per contract year, and never
    # negative when exchange prices are.
    "solar_bonus_enabled": True,
    "solar_bonus_percentage": 50.0,
    "solar_bonus_annual_kwh_limit": 6000.0,
    "solar_bonus_base": SOLAR_BONUS_BASE_MARKET_ONLY,
    "solar_bonus_window_mode": SOLAR_BONUS_WINDOW_FIXED_HOURS,
    "solar_bonus_start_hour": 6.0,
    "solar_bonus_end_hour": 22.0,
    "solar_bonus_limit_period": SOLAR_BONUS_LIMIT_CONTRACT_YEAR,
    "reset_on_contract_anniversary": True,
}

SUPPLIER_PRESETS: dict[str, dict[str, Any]] = {
    "zonneplan_2026": PRESET_ZONNEPLAN_2026,
    "nextenergy_2026": PRESET_NEXTENERGY_2026,
    "greenchoice_gas_2026": PRESET_GREENCHOICE_GAS_2026,
}

SUBENTRY_TYPE_SOURCE = "source"

# First day without the Dutch netting scheme (salderingsregeling). Energy fed
# in from this day on no longer offsets the energy tax on consumption, also
# within a contract year that started earlier.
# https://www.rijksoverheid.nl/onderwerpen/energie-thuis/salderingsregeling
NETTING_END_DATE = date(2027, 1, 1)

NETTING_STORAGE_VERSION = 1
NETTING_STORAGE_KEY_PREFIX = f"{DOMAIN}_netting"

SOLAR_BONUS_STORAGE_VERSION = 1
SOLAR_BONUS_STORAGE_KEY_PREFIX = f"{DOMAIN}_solar_bonus"

CONTRACT_STORAGE_VERSION = 1
CONTRACT_STORAGE_KEY_PREFIX = f"{DOMAIN}_contract"

# Seconds to batch tracker writes to disk. Energy meters can update every few
# seconds; writing the whole tracker state on each delta wears out SD cards.
STORAGE_SAVE_DELAY_SECONDS = 10
