# Dynamic Energy Contract Calculator

A Home Assistant integration that calculates what your electricity and gas cost under a dynamic contract. It combines your meter readings with your own price sensor and adds markups, energy tax, VAT, fixed costs, Dutch netting and solar bonuses.

![Example summary sensors](assets/readme/example_summary_sensors.png)

<!-- ha-marketplace:exclude-start -->
## Installation

- **Home Assistant 2026.11 or later:** Settings → Marketplace, search for **Dynamic Energy Contract Calculator**, select **Install**. An earlier HACS installation is migrated automatically.
- **2026.10 and older:** download it in [HACS](https://hacs.xyz/) and restart Home Assistant.
- **Manual:** copy `custom_components/dynamic_energy_contract_calculator` to your `custom_components` directory and restart.

<!-- ha-marketplace:exclude-end -->

## Configuration

1. Go to **Settings → Devices & services → Add integration** and choose **Dynamic Energy Contract Calculator**.
2. Optionally select one or more [presets](#presets). In the next step, select your price sensors, check the tariffs and submit. With a home battery, see also [Storage tax correction](#storage-tax-correction-home-battery).
3. On the integration page, add one or more **energy sources**: a type (electricity consumption, electricity production or gas) and its cumulative meter sensors.

Everything can be changed later: tariffs through **Configure**, sources through the menu of each source.

Meters may report in any energy or volume unit Home Assistant knows; they are converted to kWh or m³. Several price sensors are added together, for example a market price and a surcharge helper. Prices must be per kWh or per m³.

### Price settings

Enter all amounts **excluding VAT**. If your price sensor already includes VAT, enter every amount including VAT and set `vat_percentage` to `0`.

| Setting | Meaning |
| --- | --- |
| `price_sensor`, `price_sensor_gas` | Sensors with the base price; several are added together |
| `per_unit_supplier_electricity_markup` | Supplier markup per kWh used |
| `per_unit_supplier_electricity_production_markup` | Supplier compensation per kWh fed in, on top of the base price |
| `per_unit_government_electricity_tax` | Energy tax per kWh |
| `per_unit_supplier_gas_markup`, `per_unit_government_gas_tax` | Markup and energy tax per m³ |
| `per_day_grid_operator_electricity_connection_fee`, `per_day_supplier_electricity_standing_charge` | Fixed electricity costs per day |
| `per_day_government_electricity_tax_rebate` | Energy tax rebate per day, subtracted from the fixed costs |
| `per_day_grid_operator_gas_connection_fee`, `per_day_supplier_gas_standing_charge` | Fixed gas costs per day |
| `vat_percentage` | VAT added to all costs |
| `production_price_include_vat` | Also add VAT to the feed-in price (default on). Turn it off when your supplier pays the bare market price |
| `netting_enabled`, `netting_end_date` | [Netting](#netting-salderingsregeling) and the first day without it |
| `average_prices_to_hourly` | Show hourly averages of quarter-hour prices in the current price sensors. Costs are always booked at the price of the moment |
| `solar_bonus_*`, `other_feed_in_device` | [Solar bonus](#solar-bonus) |
| `contract_start_date`, `reset_on_contract_anniversary` | Reset all meters on each contract anniversary |

New installations start with the statutory energy tax on gas. With a gas meter and a gas tax of `0`, a message appears under **Settings → Repairs**. If your gas price already includes the tax, as with an all-in fixed price, `0` is right and you can ignore the message.

### New tariffs on 1 January

Taxes and grid fees change every year. The integration does not fetch them.

From 1 January 2027 a message under **Settings → Repairs** offers to replace an old energy tax or tax rebate by the 2027 rate. Until you confirm, costs are booked with the old amount. Costs already booked do not change. Update your supplier tariffs and grid fees yourself, for example with a [preset](#presets).

## Sensors

Each meter gets a device `DECC: <meter name>`:

| Sensor | Content |
| --- | --- |
| Total kWh / Total m³ | Measured energy |
| Total Cost, Total Profit | Money paid and earned. With negative prices, consumption earns and production costs money. Gas only has a cost sensor |
| kWh During Cost, kWh During Profit | The energy booked on each of those two |

The device `DECC: Summary Sensors` combines them:

| Sensor | Content |
| --- | --- |
| Net Energy Cost (Total) | All costs minus all profits |
| Electricity / Gas Contract Fixed Costs (Total) | Daily amounts, added at midnight |
| Energy Contract Cost (Total) | Net energy cost plus fixed costs |
| Current Consumption / Production / Gas Consumption Price | All-in price now, with `net_prices_today` and `net_prices_tomorrow` when the price sensor offers a forecast |
| Solar Bonus (Total) | Bonus earned in this limit period |
| Storage Tax Correction (Estimate) | Only if turned on: [estimate](#storage-tax-correction-home-battery) for a home battery |
| Production / Delivery Price Positive, Solar Bonus Active | Binary sensors for automations |

## How it calculates

On every meter update the difference with the previous reading is multiplied by the current price:

```
consumption = (base price + markup + energy tax) × (1 + VAT)
production  = (base price + production markup) [× (1 + VAT) if production_price_include_vat]
fixed costs = (daily costs − tax rebate) × (1 + VAT), once per day
```

While a price sensor is unavailable the energy is kept and booked at the first price that comes back.

### Netting (salderingsregeling)

With netting enabled, energy fed in is credited with the energy tax (including VAT) charged earlier on the same number of kWh. While you have fed in more than you used, consumption carries no energy tax. The market price is not netted: each reading keeps its own price.

The Dutch scheme [ends on 1 January 2027](https://www.rijksoverheid.nl/onderwerpen/energie-thuis/salderingsregeling). From the day in `netting_end_date` the integration charges energy tax on all consumption and gives no tax credit, also halfway a contract year. Without a date of your own, that is 1 January 2027 when the country in Home Assistant is the Netherlands, and never in other countries. Clear the date if netting does not end for you. A feed-in surplus from before that day is not carried over. A message under Repairs reminds you to turn the option off.

Netting is settled per contract year, so set the contract start date and the yearly reset, or call `reset_all_meters` yourself.

### Solar bonus

An extra percentage on energy fed in, while the price it applies to is positive. Only energy that earned a bonus counts towards the limit.

| Setting `solar_bonus_…` | Zonneplan | NextEnergy 2026 | NextEnergy 2027 |
| --- | --- | --- | --- |
| `percentage` | 10 | 50 | 50 |
| `base` | market price + production markup | market price | market price |
| `window_mode` | sunrise to sunset | fixed hours, `start_hour` 6 to `end_hour` 22 | same as 2026 |
| `annual_kwh_limit` | 7,500 | 6,000 | none (a very high number) |
| `limit_period` | calendar year | contract year | contract year |
| `annual_euro_limit` | 0 (none) | 0 (none) | 75 |
| `limits_production_markup` | on from 2027 | off | off |
| `solar_only` | off | off | on |

- **`annual_euro_limit`** counts the bonus from 1 January 2027. A contract year that started earlier gets the maximum pro rata, so set the contract start date. NextEnergy does not say whether the €75 includes VAT; the integration compares it with the bonus as booked.
- **`limits_production_markup`** pays the production markup only within the bonus window and up to the kWh limit, as [Zonneplan](https://www.zonneplan.nl/energie/zonnebonus) does from 2027. It is paid at negative prices too, so those kWh also count towards the limit.
- **`solar_only`** stops the bonus when you turn on `other_feed_in_device`: you have a battery, a car that feeds back or a wind turbine. [NextEnergy](https://www.nextenergy.nl/2027) applies this from 2027. A bonus already earned stays.

Not included: Zonneplan pays no bonus on feed-in from its own battery, and suppliers must pay at least 50% of the bare supply price until 2030.

### Storage tax correction (home battery)

From 1 January 2027 a supplier may leave grid energy that you only store in a home battery and feed back out of the energy tax ([policy decree, section 4.11](https://zoek.officielebekendmakingen.nl/stcrt-2026-41157.html)). Turn it on in the **Home battery** section of the settings to estimate that amount. It is off by default.

> **This is an estimate, not an entitlement.** Suppliers take part voluntarily, may use another method and decide what you get. Ask whether yours takes part and whether your battery qualifies; control by a third party may exclude it.

You need cumulative energy sensors for the battery's charge and discharge that update several times per quarter-hour, and the meters of your grid connection as energy sources. Per quarter-hour:

```
grid to battery = min(import, charge)       the rest of the charge is solar energy
battery to grid = min(export, discharge)    the rest is used at home and stays taxed
correction      = grid share of the energy to the grid × energy tax [× (1 + VAT)]
```

The decree leaves these points open, so they are assumptions:

| Point | Assumption |
| --- | --- |
| Losses | Stay taxed. 85% of the charged energy comes out again (`efficiency`) |
| Mixed content | Discharging takes grid and solar energy in proportion to what is in the battery |
| Charging from grid and sun at once | Import goes to the battery first, which is favourable for you |
| VAT | Included (`include_vat`) |
| Content at the start | Unknown, so it earns nothing |

- Set `capacity` if you know it. It keeps a wrong `efficiency` from leaving energy in the calculation that is no longer in the battery.
- With several batteries, select the sensors of each one. Do not add a sensor that is the total of the others: that counts double.
- Energy from an outage or restart that spans several quarter-hours earns nothing, so the estimate can be too low.
- The correction is never part of a feed-in or production price. It is only subtracted from the net energy cost with `include_in_total`.
- It never applies before 2027 or while netting applies. A yearly reset clears the total, not the battery content.

## Presets

A preset only overwrites the settings it defines, so you can select several; they are applied in the order in which you select them. Under **Configure**, the form first shows the resulting amounts and saves them when you submit again. Load a 2027 preset from 1 January 2027. Presets keep your `vat_percentage` and follow it: with `0`, the amounts are filled in including VAT. Check the result against your own contract; the values and sources are in [`const.py`](custom_components/dynamic_energy_contract_calculator/const.py).

| Preset | Sets |
| --- | --- |
| Zonneplan 2026 | Electricity tariffs, netting and solar bonus. Grid fees depend on your grid operator |
| NextEnergy 2026 | Solar bonus terms only; NextEnergy does not publish its tariffs |
| Greenchoice Gas 2026 | A fixed gas contract. The gas price is in the markup, so use a price sensor (or number helper) with value 0 |
| Energy Tax 2027 | Energy tax on electricity and gas, and the tax rebate |
| Zonneplan 2027, NextEnergy 2027 | Electricity tax, rebate, solar bonus terms, no netting. Keeps your markups, standing charge and grid fees |
| Grid … Electricity 2027 | Grid fee up to 3x25A, for Coteq, Enexis, Liander, RENDO, Stedin and Westland |
| Grid … Gas 2027 | Grid fee up to a G6 meter and 500 to 4,000 m³ per year, for the same operators |

## Actions

| Action | Effect |
| --- | --- |
| `reset_all_meters` | Set all meters, the netting balance, the solar bonus and the storage tax correction to 0 |
| `reset_selected_meters` | Set the given sensors to 0; netting is unchanged |
| `set_meter_value` | Give one sensor a value |
| `set_netting` | Turn netting on or off |
| `set_netting_value` | Set the net consumption in kWh; negative means a feed-in surplus |

Example: a notification when the costs since the last reset pass €100.

```yaml
triggers:
  - trigger: numeric_state
    entity_id: sensor.decc_summary_sensors_energy_contract_cost_total
    above: 100
actions:
  - action: notify.mobile_app_phone
    data:
      message: "Energy costs have passed €100."
```

## Limitations and troubleshooting

- **Meter resets:** counting continues from the new reading. Energy used between the reset and the first reading after it is not booked. A meter that drops and is back at its old level at the next reading is treated as a glitch.
- **Long outages:** all energy used while Home Assistant or the meter was offline is booked at the price at the moment it returns.
- **Statistics:** lowering a value with `set_meter_value` looks like a meter reset in the long-term statistics.
- **Sensor unavailable:** the meter or one of the price sensors has no numeric value. If it lasts, a message appears under Settings → Repairs.
- **No cost sensors:** select a price sensor in the price settings.
- **Costs too high or too low:** check that amounts exclude VAT and that the tariffs are for the current year.

For bug reports, attach the diagnostics from the integration page.

## Removal

Open **Settings → Devices & services → Dynamic Energy Contract Calculator** and choose **Delete**.
