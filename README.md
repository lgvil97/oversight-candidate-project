# Expense Policy Validator

Reads itemized expense receipts, puts each line item in a spend category, checks the receipt against nine written policy documents, and returns the exceptions it finds, each with its rule, its line items and the policy text behind it, plus a disposition of `flag`, `review` or `pass`. The design is in [docs/design.md](docs/design.md). This README is a placeholder until the build is complete.

## Setup

```bash
uv sync            # Python 3.12 environment with all dependencies
uv run pytest -q   # tests need no network and no API key
uv run ruff check
```

A paid model run needs `OPENROUTER_API_KEY` in a local `.env` file (see `.env.example`). The file is never committed.
