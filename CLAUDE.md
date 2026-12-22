# Dynamic Energy Contract Calculator
Home Assistant custom integration that calculates electricity and gas costs from dynamic prices. Domain: `dynamic_energy_contract_calculator`. Code, comments and docs are in English; Dutch only in `translations/nl.json`.

## Commands
- Install: `pip install -r requirements.txt`, then align habluetooth with Home Assistant as in `.github/workflows/ci.yml`. Needs Linux (Docker or WSL)
- Tests: `python -m pytest`
- Lint, format and types: `pre-commit run --all-files`

## Where to look (`custom_components/dynamic_energy_contract_calculator/`)
- Booking of meter deltas: `entity.py`; the summary and price sensors only add up or display
- `netting.py`, `solar_bonus.py` and `storage_tax.py` are trackers with their own storage, shared by the sensors of an entry
- `repairs.py` is Home Assistant's platform for fix flows; `repair.py` creates and clears the issues
- `device_compat.py` hides device registry differences between Home Assistant releases

## Rules for the calculation
- All settings and presets exclude VAT
- With netting, the cost sensor of a meter decides and hands the result to the profit and kWh sensors through the tracker, so entity order matters
- Advance `_last_energy` only when the delta is booked; it is in the meter's own unit
- The price sensors must show the same bonus the tracker books
- The storage tax correction is an estimate: never add it to a production price, because solar energy would get it too and other integrations read that price
- Unique IDs and storage keys are user data: changing them needs a migration

## New tariffs every year
- Take amounts from an official source (Belastingdienst, Ministry of Finance, ACM, the supplier itself) and put the URL in `const.py`; leave out what is not published
- A preset with a solar bonus sets every bonus term, so that switching supplier clears the old ones
- Add new presets and keep the old ones. Never change a value the user chose: offer it through the repair flow

## Conventions
- mypy strict, ruff defaults. CI also tests the oldest supported Home Assistant (Python 3.13)
- Every bug fix gets a regression test; bookings are tested end to end in `tests/test_booking.py`
- `tests/conftest.py` keeps netting in force regardless of today's date
- `version` in `manifest.json` is not the released version: releases are tagged by hand and `release.yml` patches the tag into the manifest
- PRs target `dev`; commit titles follow Conventional Commits
