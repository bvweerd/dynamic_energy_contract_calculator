"""Yearly change of the statutory energy tax."""

from __future__ import annotations

from typing import Any

from homeassistant.util import dt as dt_util

from .const import (
    DEFAULT_PRICE_SETTINGS,
    ENERGY_TAX_2027_START,
    OUTDATED_ENERGY_TAX,
    PRESET_ENERGY_TAX_2027,
)

_STATUTORY_VAT_FACTOR = 1.21
_TOLERANCE = 0.0002


def to_vat_basis(price_settings: dict[str, Any]) -> float:
    """Return the factor from an amount without VAT to the user's own basis.

    1 when the integration adds the statutory VAT. Users whose price sensor
    includes VAT enter all amounts including it, with a VAT percentage of 0.
    """
    vat_percentage = price_settings.get(
        "vat_percentage", DEFAULT_PRICE_SETTINGS["vat_percentage"]
    )
    return float(_STATUTORY_VAT_FACTOR / (1 + vat_percentage / 100))


def statutory_gas_tax(price_settings: dict[str, Any]) -> float:
    """Return the current energy tax per m³ on the user's own VAT basis."""
    key = "per_unit_government_gas_tax"
    rate: Any = DEFAULT_PRICE_SETTINGS[key]
    if dt_util.now().date() >= ENERGY_TAX_2027_START:
        rate = PRESET_ENERGY_TAX_2027[key]
    return float(rate) * to_vat_basis(price_settings)


def energy_tax_updates(price_settings: dict[str, Any]) -> dict[str, float]:
    """Return the settings that still hold an energy tax from before 2027.

    Maps each of them to its 2027 value, and is empty before 1 January 2027.
    Any other value is the user's own and is left alone. Amounts are compared
    including VAT, so settings entered with VAT included and a VAT percentage
    of 0 are recognised too, and get a new value on the same basis.
    """
    if dt_util.now().date() < ENERGY_TAX_2027_START:
        return {}
    to_setting = to_vat_basis(price_settings)
    return {
        key: round(PRESET_ENERGY_TAX_2027[key] * to_setting, 5)
        for key, old_rates in OUTDATED_ENERGY_TAX.items()
        if any(
            abs(price_settings.get(key, 0.0) - rate * to_setting) < _TOLERANCE
            for rate in old_rates
        )
    }
