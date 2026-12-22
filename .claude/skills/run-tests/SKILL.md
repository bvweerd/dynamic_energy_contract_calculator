---
name: run-tests
description: Run the full test suite and provide a summary
---

# Run tests

1. `python -m pytest --tb=short`; it stops at the first failure, add `--maxfail=0` to see them all
2. Report the number passed, failed and skipped, and only the failing lines with context
