---
name: review-pr
description: Thoroughly review a pull request
---

# Review PR <number>

1. `gh pr view <number> --json title,body,files,reviews` and `gh pr diff <number>`
2. Check correctness, tests for the change, the rules in `CLAUDE.md`, and the cases that go wrong here: meter resets, negative prices, VAT, netting, year and DST boundaries, restored state
3. A changed config entry, unique ID or storage format needs a migration
4. Post the findings: `gh pr review <number> --comment --body "<review>"`
