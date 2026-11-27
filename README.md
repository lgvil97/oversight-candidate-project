# Expense Policy Validator

Reads itemized expense receipts, puts each line item in a spend category, checks the receipt against nine policy documents (41 rules), and returns the exceptions it finds, each with its rule, its line items and the policy sentence behind it, plus a disposition of `flag`, `review` or `pass`.

```bash
uv sync                                    # Python 3.12 environment
uv run pytest -q                           # tests: no network, no key
uv run python -m validator run --offline   # re-run all 32 receipts from cached model responses, at no cost
uv run python -m evaluation                # rebuild outputs/metrics.json
uv run streamlit run viewer/app.py         # the viewer
```

Only a paid run (`python -m validator run`) needs `OPENROUTER_API_KEY`, in a local `.env` (see `.env.example`). More: [design](docs/design.md) · [evaluation](docs/evaluation.md) · [AWS design](docs/aws-design.md) · [local deployment](deploy/local/README.md) · [slides](docs/slides.pdf).

## Architecture

Five separate stages: normaliser, item classifier, policy retriever, policy engine, exception reporter ([diagram](docs/diagrams/pipeline.svg)). Only the first two call a model. The loader gives the pipeline receipts with no answer fields; the answers are loaded separately, for evaluation only, and tests enforce the split.

**One receipt end to end: RCP-014**, a supermarket receipt declared as Office Supplies ([sequence diagram](docs/diagrams/rcp-014.svg)). Its four lines are English, so the normaliser makes no model call. The classifier is shown the merchant, its category code and the lines, and returns three `household_goods` and one `alcohol` (cooking wine). The retriever selects 13 of the 36 rules. The engine raises ALC-03 on the wine (a supermarket is retail), HOUSE-01 on the household lines and DOC-03 (nothing on it is office supplies), plus the MCC-02 review signal: `flag`. The reporter attaches the policy sentence to each exception.

## Prompts

Two prompts, in `src/validator/prompts/`. **`classifier_v1.md`** asks what each item *is*: it carries the provided taxonomy and asks for a category, a confidence, and a recipient only when the line text names one, quoted exactly. The classifier is not shown the declared expense type, the attendee count, the approval reference, any employee field or any policy threshold, because the declared type is the employee's claim, which is the thing being audited. **`translator_v1.md`** translates non-English lines literally, as a separate step, so an error can be traced to translation or to classification.

Code guards check the model's answer before the engine sees it: the restricted flag comes from the taxonomy table, a recipient is kept only if its quote is in the line text, and a missing line or an unknown category becomes `other` at confidence 0.

## Policy engine

Plain deterministic Python with no model call. **Rule logic is code; everything else is data.** Each rule is one function, `(receipt, facts, params) -> Decision`. Every threshold, lookup table and rule entry lives in `config/policy.yaml`, which is checked against the policy documents on every load: if a document changes underneath it, loading fails and names the rule. I chose code over a rule language because about 16 of the 36 rules need sums, grouping and joins across receipts ([design, section 5.1](docs/design.md)).

The engine derives **facts** once per receipt, including which rule governs when several could apply. **Each rule returns exactly one decision**, and the list is the audit trace. **The disposition** is computed from the decisions; a rule that cannot be decided sends the receipt to review.

**Confidence threshold: 0.5.** An item below it raises an EXC-03 review signal and is left out of every other rule. It is low on purpose: a model's own confidence is weakly calibrated, and removing an item can change a disposition.

## Evaluation summary

On the 28 in-scope receipts (65 items), `anthropic/claude-haiku-5.5`, first and only prompt version:

| Configuration | Macro F1 | Restricted F1 | Dispositions | False positives | Missed violations |
|---|---|---|---|---|---|
| Keyword baseline alone | 0.286 | 0.581 | 15 of 28 | 1 of 9 | 9 of 16 |
| Keyword categories through the engine | 0.286 | 0.581 | 18 of 28 | 1 of 9 | 7 of 16 |
| **This system** | **1.000** | **1.000** | **28 of 28** | **0 of 9** | **0 of 16** |
| Correct categories through the engine | 1.000 | 1.000 | 28 of 28 | 0 of 9 | 0 of 16 |

**This shows the system works on this dataset; it is not an accuracy estimate.** The sample is small (zero false positives in 9 is consistent with a true rate up to 28%), the answers were visible during development, and the taxonomy shown to the classifier names several of the traps. A second classifier built with DSPy showed no difference beyond run-to-run noise. Failure cases and the base-rate answer are in [docs/evaluation.md](docs/evaluation.md).

## AI collaboration

I used Claude Code as the main assistant for design, code, tests and this write-up, and a second Claude model as an independent reviewer. I approved the written design before any code existed, and the build stopped for my review at the rule catalogue, the alcohol precedence and the gift logic. Mistakes the assistant made, and how each was caught:

- **A wrong engine shape.** It proposed resolving overrides after evaluating rules. An independent review showed that cannot work, because exclusions change the sums a rule calculates. Precedence is now settled before any rule runs.
- **A critical exception that could lose a line.** As first designed, the meal exclusion would have dropped the lunch line on RCP-022 before the government-official check. A review that traced all 32 receipts found it.
- **A secret-scan allowance that hid real leaks.** Its first fixes for false positives on the model cache allowed findings by file path. A test with a key planted in a cache file showed a real leak would have passed.

Every exception, review signal and disposition the engine gives on all 32 receipts is checked by a test against the answers.

## Spend

**$0.14 of the $5.00 budget**, all on `anthropic/claude-haiku-5.5` through OpenRouter: $0.013 for the run on all 32 receipts and $0.129 for the experiment (nine paid runs; the tenth reused the first run's cached answers). The spend ledger and the key's usage reported by OpenRouter agree to the cent. The model costs $0.10 and $0.50 per million tokens and supports schema-checked JSON; it matched every answer, so nothing justified a dearer one. The budget is enforced in code before every call.

**Services that received data.** My coding assistant (Claude Code, Anthropic) read the brief, the policy documents, the taxonomy and the receipts, including the answers. OpenRouter received the merchant name and category, the currency and each line's text, quantity and unit price, and routed the calls to Anthropic, Azure and Google endpoints with data collection denied. It never received an employee field, a declared expense type or an answer. Every request body is in `cache/llm/`. The repository is private on GitHub.

## What I would do next

1. Measure the false-positive rate on several hundred real clean receipts, and the miss rate on a sample of passed ones.
2. Build a harder labelled set whose answers I have not seen: more languages, misleading names, and items the taxonomy has no category for.
3. In the deployed service, re-evaluate related receipts when a new one arrives, and move the model call to Amazon Bedrock so receipt text stays in the company's account.
