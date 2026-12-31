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
CONF_HOME_BATTERY = "home_battery"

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

# A maximum in euros replaces NextEnergy's kWh limit from this day. A contract
# year that started earlier gets the maximum pro rata, per day out of 365.
SOLAR_BONUS_EURO_LIMIT_START = date(2027, 1, 1)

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
    "netting_end_date",
    "average_prices_to_hourly",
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
    "other_feed_in_device",
    "contract_start_date",
    "reset_on_contract_anniversary",
]

DEFAULT_PRICE_SETTINGS = {
    "per_unit_supplier_electricity_markup": 0.02,
    "per_unit_supplier_electricity_production_markup": 0.0,
    "per_unit_government_electricity_tax": 0.09161,  # statutory 2026 rate
    "per_unit_supplier_gas_markup": 0.0,
    "per_unit_government_gas_tax": 0.60066,  # statutory 2026 rate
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
    # In euros, 0 for no maximum
    "solar_bonus_annual_euro_limit": 0.0,
    # Pay the production markup only for the kWh the solar bonus covers
    "solar_bonus_limits_production_markup": False,
    # No bonus at all when other_feed_in_device is set
    "solar_bonus_solar_only": False,
    # The user has a battery, a car that feeds back or a wind turbine
    "other_feed_in_device": False,
    "contract_start_date": "",
    "reset_on_contract_anniversary": False,
}

# Extra terms that only the 2027 contracts have. Every preset with a solar bonus
# sets all three, so that loading another supplier's preset clears them.
_NO_2027_BONUS_TERMS = {
    "solar_bonus_annual_euro_limit": 0.0,
    "solar_bonus_limits_production_markup": False,
    "solar_bonus_solar_only": False,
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
    **_NO_2027_BONUS_TERMS,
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
    "per_day_grid_operator_gas_connection_fee": 0.43860,  # €0.53071 incl. VAT / 1.21
    # €0.26921 incl. VAT / 1.21: Greenchoice's fixed supply cost of €98.26 per year
    "per_day_supplier_gas_standing_charge": 0.22249,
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
    **_NO_2027_BONUS_TERMS,
    "reset_on_contract_anniversary": True,
}

# Government energy tax from 1 January 2027, excluding VAT, for up to 10,000 kWh
# and 170,000 m³ per year; including VAT €0.10648 and €0.74572. Published by the
# Ministry of Finance, rounded to 0.01 cent:
# https://www.rijksfinancien.nl/sites/default/files/bestanden/belastingplan-2027/pakket-belastingplan-2027/Fiscale-sleuteltabel-2027-incl-correctie-tarieven-energiebelasting-zelfstandigenaftrek.pdf
# The rebate (€519.58 per year, €628.69 including VAT) is also on
# https://www.rijksoverheid.nl/vraag-en-antwoord/energie-thuis/opbouw-energierekening
ENERGY_TAX_2027_START = date(2027, 1, 1)
PRESET_ENERGY_TAX_2027 = {
    "per_unit_government_electricity_tax": 0.0880,
    "per_unit_government_gas_tax": 0.6163,
    "per_day_government_electricity_tax_rebate": 1.42351,  # €519.58 / 365
}

# Energy tax from before 2027, excluding VAT: the statutory rates of 2024 to 2026
# and the values that earlier presets of this integration used.
OUTDATED_ENERGY_TAX: dict[str, tuple[float, ...]] = {
    "per_unit_government_electricity_tax": (0.09161, 0.10154, 0.1088),
    "per_unit_government_gas_tax": (0.60066, 0.57816, 0.58301),
    "per_day_government_electricity_tax_rebate": (1.42411, 1.17707, 1.43822, 1.42975),
}

# Zonneplan 2027: only what Zonneplan has published for 2027, on
# https://www.zonneplan.nl/energie/wijzigingen-in-onze-productvoorwaarden-2027
# and https://www.zonneplan.nl/energie/zonnebonus. The purchase allowance is now
# part of the bonus: from sunrise to sunset, up to 7,500 kWh. Only the 10% also
# needs a positive price. The amount of the allowance, the standing charge and
# the grid fees are left out, so they keep the user's own values, and with them
# the VAT percentage: those amounts may have been entered including VAT.
PRESET_ZONNEPLAN_2027 = {
    "per_unit_government_electricity_tax": PRESET_ENERGY_TAX_2027[
        "per_unit_government_electricity_tax"
    ],
    "per_day_government_electricity_tax_rebate": PRESET_ENERGY_TAX_2027[
        "per_day_government_electricity_tax_rebate"
    ],
    "production_price_include_vat": False,
    "netting_enabled": False,
    "average_prices_to_hourly": False,
    "solar_bonus_enabled": True,
    "solar_bonus_percentage": 10.0,
    "solar_bonus_annual_kwh_limit": 7500.0,
    "solar_bonus_base": SOLAR_BONUS_BASE_MARKET_PLUS_MARKUP,
    "solar_bonus_window_mode": SOLAR_BONUS_WINDOW_SUNRISE_SUNSET,
    "solar_bonus_limit_period": SOLAR_BONUS_LIMIT_CALENDAR_YEAR,
    "solar_bonus_annual_euro_limit": 0.0,
    "solar_bonus_limits_production_markup": True,
    "solar_bonus_solar_only": False,
}

# NextEnergy 2027: articles 10.2 to 10.7 of the product terms of 30 November 2026,
# linked from https://www.nextenergy.nl/meer-info/voorwaarden, summarised on
# https://www.nextenergy.nl/2027. The bonus percentage is in the customer's own
# contract; 50% is what NextEnergy advertises. A different maximum in the contract
# takes precedence over the 75 euros. The sales fee on feed-in is not published.
PRESET_NEXTENERGY_2027 = {
    "per_unit_government_electricity_tax": PRESET_ENERGY_TAX_2027[
        "per_unit_government_electricity_tax"
    ],
    "per_day_government_electricity_tax_rebate": PRESET_ENERGY_TAX_2027[
        "per_day_government_electricity_tax_rebate"
    ],
    "netting_enabled": False,
    "average_prices_to_hourly": False,
    "solar_bonus_enabled": True,
    "solar_bonus_percentage": 50.0,
    "solar_bonus_annual_kwh_limit": 1_000_000.0,  # no longer a limit in kWh
    "solar_bonus_base": SOLAR_BONUS_BASE_MARKET_ONLY,
    "solar_bonus_window_mode": SOLAR_BONUS_WINDOW_FIXED_HOURS,
    "solar_bonus_start_hour": 6.0,
    "solar_bonus_end_hour": 22.0,
    "solar_bonus_limit_period": SOLAR_BONUS_LIMIT_CONTRACT_YEAR,
    "solar_bonus_annual_euro_limit": 75.0,
    "solar_bonus_limits_production_markup": False,
    "solar_bonus_solar_only": True,
    "reset_on_contract_anniversary": True,
}

# Grid operator fees for 2027 in € per year, excluding VAT, as set by the ACM:
# https://www.acm.nl/nl/energie/elektriciteit-en-gas/energietarieven/netbeheerkosten
# Electricity up to 3x25A: connection, capacity, fixed charge, meter.
# Gas up to a G6 meter and 500 to 4,000 m³ per year: connection, 3 times the
# capacity tariff (calculation capacity 3), fixed charge, meter.
GRID_FEES_2027 = {
    "coteq": (
        21.84 + 314.00 + 18.00 + 30.54,
        79.77 + 3 * 43.20 + 18.00 + 36.40,
    ),
    "enexis": (
        47.58 + 363.88 + 18.00 + 25.24,
        43.75 + 3 * 58.44 + 18.00 + 22.61,
    ),
    "liander": (
        45.04 + 382.52 + 17.99 + 35.81,
        51.14 + 3 * 48.84 + 17.99 + 29.27,
    ),
    "rendo": (
        49.10 + 301.60 + 18.00 + 44.19,
        54.86 + 3 * 51.12 + 18.00 + 26.18,
    ),
    "stedin": (
        53.60 + 346.00 + 18.00 + 42.61,
        70.58 + 3 * 56.83 + 18.00 + 36.47,
    ),
    "westland": (
        36.96 + 313.84 + 18.00 + 38.88,
        39.84 + 3 * 38.36 + 18.00 + 32.68,
    ),
}

SUPPLIER_PRESETS: dict[str, dict[str, Any]] = {
    "zonneplan_2026": PRESET_ZONNEPLAN_2026,
    "nextenergy_2026": PRESET_NEXTENERGY_2026,
    "greenchoice_gas_2026": PRESET_GREENCHOICE_GAS_2026,
    "energy_tax_2027": PRESET_ENERGY_TAX_2027,
    "zonneplan_2027": PRESET_ZONNEPLAN_2027,
    "nextenergy_2027": PRESET_NEXTENERGY_2027,
}
for _operator, (_electricity, _gas) in GRID_FEES_2027.items():
    SUPPLIER_PRESETS[f"grid_{_operator}_electricity_2027"] = {
        "per_day_grid_operator_electricity_connection_fee": round(_electricity / 365, 5)
    }
    SUPPLIER_PRESETS[f"grid_{_operator}_gas_2027"] = {
        "per_day_grid_operator_gas_connection_fee": round(_gas / 365, 5)
    }

SUBENTRY_TYPE_SOURCE = "source"

# The netting_end_date setting is the first day without netting; empty for no end.
# It is not in DEFAULT_PRICE_SETTINGS, because its default depends on the country.
CONF_NETTING_END_DATE = "netting_end_date"

# First day without the Dutch netting scheme (salderingsregeling). Energy fed
# in from this day on no longer offsets the energy tax on consumption, also
# within a contract year that started earlier.
# https://www.rijksoverheid.nl/onderwerpen/energie-thuis/salderingsregeling
NETTING_END_DATE = date(2027, 1, 1)

NETTING_STORAGE_VERSION = 1
NETTING_STORAGE_KEY_PREFIX = f"{DOMAIN}_netting"

SOLAR_BONUS_STORAGE_VERSION = 1
SOLAR_BONUS_STORAGE_KEY_PREFIX = f"{DOMAIN}_solar_bonus"

# First day on which energy that a home battery feeds back can be left out of
# the energy tax: https://zoek.officielebekendmakingen.nl/stcrt-2026-41157.html
STORAGE_TAX_START = date(2027, 1, 1)
DEFAULT_HOME_BATTERY: dict[str, Any] = {
    "enabled": False,
    "start_date": STORAGE_TAX_START.isoformat(),
    "charge_sensors": [],
    "discharge_sensors": [],
    # Assumptions: % of the charged energy that comes out again, and usable kWh
    # (0 for unknown)
    "efficiency": 85.0,
    "capacity": 0.0,
    "include_vat": True,
    "include_in_total": False,
}

STORAGE_TAX_STORAGE_VERSION = 1
STORAGE_TAX_STORAGE_KEY_PREFIX = f"{DOMAIN}_storage_tax"

CONTRACT_STORAGE_VERSION = 1
CONTRACT_STORAGE_KEY_PREFIX = f"{DOMAIN}_contract"

# Seconds to batch tracker writes to disk. Energy meters can update every few
# seconds; writing the whole tracker state on each delta wears out SD cards.
STORAGE_SAVE_DELAY_SECONDS = 10
