# Dynamic Energy Contract Calculator
Home Assistant custom integration that calculates electricity and gas costs from dynamic prices. Domain: `dynamic_energy_contract_calculator`. Code, comments and docs are in English; Dutch only in `translations/nl.json`.

## Commands
- Install: `pip install -r requirements.txt`, then align habluetooth with Home Assistant as in `.github/workflows/ci.yml`. Needs Linux (Docker or WSL)
- Tests: `python -m pytest`
- Lint, format and types: `pre-commit run --all-files`

## Structure (`custom_components/dynamic_energy_contract_calculator/`)
- `__init__.py` — setup, unload, migration to config entry version 2 (sources as subentries)
- `config_flow.py` — config, options and source subentry flows
- `sensor.py` — sensor platform setup, midnight handler, clean-up of removed sources
- `entity.py` — `BaseUtilitySensor` (restore, reset) and `DynamicEnergySensor` (books each meter delta)
- `summary_sensors.py` — fixed costs, totals, solar bonus total
- `price_sensor.py` — current prices and the forecast attributes
- `binary_sensor.py` — price positive, solar bonus active
- `netting.py`, `solar_bonus.py` — trackers with their own storage, shared by the sensors of an entry
- `contract.py`, `contract_reset.py` — anniversary dates and the yearly reset
- `const.py` — settings, defaults, presets with their sources, `NETTING_END_DATE`
- `tariffs.py` — finds energy tax settings from before the new year
- `repair.py` — creates and clears issues; `repairs.py` — Home Assistant's platform for the fix flows
- `device_compat.py` — device registry differences between Home Assistant releases

## Rules for the calculation
- All settings and presets exclude VAT
- With netting, the cost sensor of a meter decides and hands the result to the profit and kWh sensors through the tracker, so entity order matters
- Advance `_last_energy` only when the delta is booked; it is in the meter's own unit
- The price sensors must show the same bonus the tracker books
- Unique IDs and storage keys are user data: changing them needs a migration

## New tariffs every year
- Take amounts from an official source (Belastingdienst, Ministry of Finance, ACM, the supplier itself) and put the URL in `const.py`; leave out what is not published
- Add new presets and keep the old ones. Never change a value the user chose: offer it through the repair flow

## Conventions
- mypy strict, ruff defaults. CI also tests the oldest supported Home Assistant (Python 3.13)
- Every bug fix gets a regression test; bookings are tested end to end in `tests/test_booking.py`
- `tests/conftest.py` keeps netting in force regardless of today's date
- `version` in `manifest.json` is not the released version: releases are tagged by hand and `release.yml` patches the tag into the manifest
- PRs target `dev`; commit titles follow Conventional Commits
