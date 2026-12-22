---
name: validate-hacs
description: Validate the HACS integration for compliance
---

# Validate HACS

The `HACS validation` and `hassfest` jobs in CI check the manifest, `hacs.json` and file structure. Read their result with `gh pr checks` or `gh run list`. Also check that:

- `README.md` keeps its `ha-marketplace:exclude` markers around the installation section
- every import that is not part of Home Assistant is in `requirements` in `manifest.json`
