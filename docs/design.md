# Expense Policy Validator: design

This document records what the system does, how it is built, and why. It is the specification the code is written against.

## 1. Purpose

An audit team receives itemized expense receipts. The validator reads each receipt, puts every line item in a spend category, checks the receipt against nine written policy documents (41 rules), raises exceptions that cite their rule and line items, and gives the receipt a disposition: `flag`, `review` or `pass`.

The part that must be right is the policy engine. It is plain deterministic code, it is tested rule by rule, and every decision it makes can be traced to a sentence in a policy document.

## 2. Goals and non-goals

**Goals**

- Run end to end on all 32 receipts and report metrics on the 28 in scope.
- Keep the five components separate: normaliser, item classifier, policy retriever, policy engine, exception reporter.
- A deterministic engine with no model call inside it. The same inputs always give the same decisions.
- Every exception carries its rule ID, its policy document, its severity, its line items and the policy text behind it.
- Honest measurement, including where the system falls short and how much the numbers can be trusted.
- Re-running the evaluation costs nothing: model responses are cached and committed.

**Non-goals**

- A service deployed to AWS. The AWS design is a written page; it is also run locally on the AWS Emulator (section 10).
- Visual polish in the viewer.
- A general rule language. See section 5.1.

**Things that would make this a failure even if it runs**

- Answer labels or notes reaching a prompt or the pipeline's input.
- A model deciding a disposition or a rule outcome.
- An exception raised without evidence.
- Numbers reported without saying what they do and do not show.

## 3. Constraints

- `labels`, `line_items[].labels` and `notes` are used for evaluation only.
- The 21 categories in `category-taxonomy.md` are used as given.
- No vector database.
- Model calls go through OpenRouter. Total spend stays under $5. The key lives in a local `.env` and is never committed.
- Temperature 0 where the model accepts it; the model ID is recorded in every result.

## 4. Architecture

![The five-stage pipeline: loader, normaliser, classifier, retriever, engine, reporter, with the model client, cache, ledger, policy catalogue, evaluation and viewer](diagrams/pipeline.svg)

The same flow in text:

```
receipts.jsonl
     |
  loader ---------> Gold (labels, notes)  ---> evaluation only
     |
  Receipt (no answer fields)
     |
  1. Normaliser      clean text, translate non-English lines            [LLM, cached]
     |
  2. Item classifier category, confidence, recipient, item kind         [LLM, cached]
     |
  3. Policy retriever which rules could apply + their policy text       [code]
     |
  4. Policy engine   facts -> one decision per rule -> disposition      [code]
     |
  5. Exception reporter  decisions -> output JSON with evidence         [code]
     |
  outputs/results.jsonl ---> evaluation, viewer
```

### 4.1 Repository layout

```
config/policy.yaml        rule catalogue, thresholds, lookup tables
config/llm.yaml           model allowlist, prices, budget
data/                     policy docs, receipts, taxonomy (as provided)
docs/                     this document, the AWS design, the evaluation write-up
src/validator/            the pipeline (never imports evaluation)
  models.py  loader.py  llm.py  normaliser.py  classifier.py
  retriever.py  reporter.py  pipeline.py  baseline.py
  engine/    params.py  catalogue.py  facts.py  engine.py  disposition.py
             rules/  (alcohol, meals, gifts, technology, personal, documentation,
                      merchant, regional, timing, bans)
src/evaluation/           gold loading, metrics, evaluation runner
experiments/              DSPy classifier variants, repeated runs, tracking
deploy/local/             Docker Compose (AWS Emulator, MLflow) and the local deployment
viewer/app.py             Streamlit viewer
cache/llm/                cached model responses (committed)
outputs/                  results.jsonl, baseline.jsonl, metrics.json, run history
tests/
```

The provided `data/` folder is moved to the repository root unchanged. The brief itself is not committed.

### 4.2 Keeping the answers out of the pipeline

The loader is the only code that reads `receipts.jsonl`. It returns two separate objects per receipt: a `Receipt`, which has no `labels` or `notes` fields at all, and a `Gold` object. The pipeline only ever receives `Receipt`. Three tests guard this:

- nothing under `src/validator/` imports `evaluation`;
- the `Receipt` and `LineItem` types have no answer fields;
- no rendered prompt contains any gold `reason` or `notes` string.

### 4.3 Data handling

All JSON numbers are parsed straight into `Decimal` (`json.loads(..., parse_float=Decimal)`), so no amount ever passes through binary floating point. Comparisons at thresholds are exact.

USD amounts use the receipt's own `amount_usd` and `total_amount_usd` fields. A unit price in USD is `unit_price × fx_rate_to_usd`.

## 5. The policy engine

### 5.1 How rules are encoded: alternatives considered

| Option | Idea | Verdict |
|---|---|---|
| A | One Python function per rule, thresholds written inline | Rejected. The same number appears in several rules ($75 is both the meal cap and the itemization threshold), and nothing ties the code to the policy text. |
| **B** | **Rule logic in Python functions with one shared signature; every number, lookup table and piece of rule metadata in a config file; rules that share a shape generated from a template** | **Chosen.** |
| C | Rules as data in a YAML rule language read by a generic interpreter, or an off-the-shelf rule engine | Rejected for this rule set. See below. |

**Why not a rule language.** Of the 36 rules that raise something, about 20 are a simple test on a category or a field. About 16 are not: the alcohol rules choose one governing rule from entity and merchant, the meal caps add up one employee's receipts across a day, the gift rules group lines by recipient, two rules share one baggage allowance, one rule sums across a trip, and the uncertainty rule removes items from every other rule's calculation. Expressing those as data needs sums, division, grouping, joins across receipts and replacement semantics. That is a programming language, with an interpreter to write and test and no debugger or type checker. An off-the-shelf engine removes the interpreter work and adds a second language and a runtime to a component the brief asks to be plain, owned code.

**What rules-as-data would buy, and when it becomes worth it.** A rule base held as data can be queried ("which rules touch alcohol"), can carry effective dates so a receipt is judged under the policy in force on its transaction date, and restricts what a rule is able to do. Those matter when there are thousands of rules across many jurisdictions maintained by policy analysts. The triggers for moving further in that direction are: the same rule shape repeated with different numbers per country; non-engineers changing rules weekly; effective-dated policies; a need to query or diff the rule base.

**How B leaves that door open.** Every rule has the signature `(receipt, facts, params) -> Decision`. The engine does not care whether a rule was written by hand or generated from a row of data. Five rules already are generated: TECH-01, PERS-03, HOUSE-01, GIFT-02 and ENT-02 all say "every line in category X is a violation", so they are one template and five rows in the config. Moving another regular rule from code to data is a local change.

Scale in receipt volume does not bear on this choice. Either form evaluates a receipt in well under a millisecond; the model call dominates latency and cost.

### 5.2 The rule catalogue

`config/policy.yaml` holds, for every rule ID in the policy documents:

- the policy document it comes from, its severity and its kind (`exception`, `signal` or `mechanic`);
- its scope: `line` (cites line items) or `receipt` (cites none);
- its triggers: the coarse conditions under which it could apply (any of these categories present, MCC risk tier, declared expense type, entity, or always);
- a verbatim evidence quote from the policy document.

The same file holds every threshold with the rule it comes from, and the lookup tables: MCC risk tiers, the DOC-03 coverage table, entity country lists, country to home currency, the on-premise MCC set, approval reference prefixes, the category list with its restricted flags, and the category-ban rows.

Python holds only the logic. A rule function is bound to its catalogue entry by ID:

```python
@rule("TECH-02")
def tech_02(receipt, facts, p) -> Decision:
    """Peripherals above $200 per item need a pre-approval."""
    over = [i for i in facts.items
            if i.category == "computer_accessory" and i.unit_price_usd > p.tech02_item_cap_usd]
    if not over:
        return satisfied("no accessory above the per-item cap")
    if facts.approval_kind == "pre_approval":
        return waived("pre-approval recorded")
    return violated(over, "unit price above the per-item cap with no pre-approval")
```

**Checks made every time the catalogue loads** (the engine refuses to run if one fails):

- every rule ID found in the policy documents is in the catalogue, and the reverse;
- every `exception` and `signal` rule has exactly one implementation (a function or a template row); mechanics have none;
- every evidence quote is found in the text of its own rule (after stripping Markdown emphasis and collapsing whitespace);
- for exception rules, the catalogue severity appears in bold in the rule's own paragraph;
- every threshold's source quote is found in the text of the rule it comes from, and where that sentence states a number, the configured value is that number.

This is how a policy update is caught. If a document changes underneath the code, loading fails with the rule ID that no longer matches. Numbers change through the config, logic changes through reviewed code and tests.

A hash of the policy documents and the config is stamped on every result as `policy_version`.

### 5.3 Three steps: facts, evaluate, dispose

![The policy engine: a case, its related receipts and the policy config feed derive_facts; each rule returns one decision; the EXC-04 checks and the disposition follow. The alcohol decision table is shown as the worked example of precedence.](diagrams/engine.svg)

```
1. Facts     Derived once per receipt, from the receipt, its related receipts and the config.
2. Evaluate  Each retrieved rule reads the facts and returns exactly one Decision.
3. Dispose   EXC-01, a small pure function over the decisions.
```

Rules never read each other's decisions. Everything that decides *which* rule governs is settled in step 1, before any rule runs. The reason is that several overrides change the numbers a rule calculates: gift cards are left out of the gift cap sum, lines given to an official leave GIFT-01, uncertain items leave every calculation. Those cannot be repaired after the fact.

```python
class Outcome(Enum):
    NOT_APPLICABLE; SATISFIED; WAIVED; VIOLATED; SIGNAL; UNDETERMINED

@dataclass(frozen=True)
class Decision:
    rule_id: str
    outcome: Outcome
    severity: str | None          # set when VIOLATED
    line_ids: tuple[str, ...]     # empty for receipt-scope rules
    because: str                  # one plain sentence, shown in the viewer

def derive_facts(case, related, policy) -> Facts          # case = receipt + classified items
def evaluate(case, related, policy, rule_ids) -> EngineResult   # one Decision per rule, plus the disposition
def disposition(decisions) -> Literal["flag", "review", "pass"]
```

One rule gives one decision per receipt, so "each rule appears at most once per receipt" holds by construction. The full decision list is the audit trace: a line such as "ALC-01 not applicable: REG-01 governs alcohol for APAC employees" is shown in the viewer as written.

`UNDETERMINED` means the rule applies but the receipt lacks what is needed to decide it (section 5.6). The reporter emits it as a review signal under the rule's own ID, with the reason, so the receipt goes to `review` at least. The system never silently passes something it could not check.

**Enforced by the engine around every rule call:** a receipt-scope rule must return no line IDs; a line-scope violation must cite at least one line (EXC-04); no cited line is a service fee or an uncertain item.

### 5.4 Facts

| Fact | Meaning |
|---|---|
| `items`, `uncertain` | Line items split by the confidence threshold (EXC-03). Uncertain items are excluded from everything else. A non-itemized receipt's single line is `other` and never uncertain. |
| `approval_kind` | Parsed from `pre_approval_ref` by prefix: `pre_approval`, `vp_approval`, `manager_approval`, `baggage_delay`, or `unknown`. An unknown or absent reference waives nothing. |
| `is_meal_receipt`, `meal_spend_usd`, `per_person_usd` | As MEAL-01 defines them: declared as a meal type and containing food or drink (or not itemized); food, alcohol and service-fee lines only (the full total when not itemized); divided by the attendee count, or by one. |
| `meal_day` | The governing meal rule (MEAL-01, REG-02 or REG-03), its cap in USD, the per-person total over all of the employee's meal receipts on that date, and the receipts that contribute. |
| `alcohol_regime` | Exactly one of: REG-01 governs; ALC-03 governs (retail); on-premise and permitted (ALC-02 is then checked); on-premise and not permitted (ALC-01). |
| `official_lines` | Every line whose recipient is a government official, whatever its category, except service fees. This is built first and from all lines, because GIFT-04 covers meals as well as gifts. |
| `gifts` | The remaining gift lines partitioned: gift cards; employee gifts; client gifts grouped by recipient; unnamed gifts. Food, drink and gratuity lines on a meal receipt are left out here, and only here. |
| `baggage` | When a baggage-delay reference is recorded: the lines it can cover and their total across the receipts sharing that reference. |
| `otc_trip_total_usd` | OTC medication across all receipts of the same trip. |
| `split` | Whether the receipt belongs to a TIME-03 split group, and which threshold rule the split replaces. |

`related` is every other receipt that shares the employee and calendar date, the trip, or the approval reference. This makes the cross-receipt dependency explicit: a receipt that arrives later can change the decision on an earlier one.

### 5.5 Precedence

| Relation | Decided from |
|---|---|
| REG-01 replaces ALC-01, ALC-02 and ALC-03 for APAC employees | entity |
| Retail alcohol is ALC-03 alone; ALC-01 and ALC-02 apply only at MCC 5812, 5813 and 7011 (MCC-03: a bar is never retail) | MCC |
| ALC-02 applies only where ALC-01 permits the alcohol | declared type is Client Entertainment and attendee count is two or more |
| REG-02 (APAC) and REG-03 (EMEA) replace MEAL-01 and are reported under their own ID | entity |
| Gift cards are tested under GIFT-02 alone | category |
| GIFT-04 replaces GIFT-01 on lines given to an official | recipient type |
| Food, drink and gratuity lines on a meal receipt are not gifts under GIFT-01 | category and declared type |
| EXC-03 removes an uncertain item from every other rule | confidence |
| TIME-03 replaces the threshold rule it splits around | split group |

Not suppressed: MCC-02 is always its own signal, even beside exceptions. DOC-03 is reported in addition to item exceptions. MCC-01 and an item rule both report on the same receipt.

Alcohol is one decision table, checked in this order: APAC entity gives REG-01; otherwise a merchant outside the on-premise set gives ALC-03; otherwise Client Entertainment with two or more attendees gives ALC-02 (cap check); otherwise ALC-01.

### 5.6 Policy interpretations

Where the policy text leaves room, the engine takes these readings. Each is stated in the code next to the rule.

1. **Gift.** The policy's own test is used as written: a line is a gift when the receipt is declared as Client Gifts or when the line names who it is for. Category alone does not make a line a gift under GIFT-01. A named recipient whose type is unclear is treated as a client or prospect.
2. **Unnamed gifts.** Each unnamed gift line of $10 or more breaks GIFT-01 on its own. Only the line text can name a recipient, because the data has no other place for it.
3. **REG-03 and REG-04 on a non-euro receipt.** Both need the euro rate on the transaction date, and a receipt carries only its own currency's rate. The engine takes the rate from a related euro receipt of the same date when there is exactly one such rate, or from an optional rate supplied by the caller; without either the decision is `UNDETERMINED`, which sends the receipt to review (section 5.3). REG-04 applies to EMEA-entity employees, since it sits under the EMEA heading.
4. **REG-04 with no VAT field.** The data records no VAT number, so the rule's own text applies: treat it as missing. An EMEA receipt above EUR 50 therefore breaks REG-04.
5. **Approval references.** Only the `PA-` prefix exists in the data. The other prefixes in the config are placeholders, marked as assumptions.
6. **Split group beside other meals.** In a TIME-03 meal split, the receipts in the split group report TIME-03. Another meal receipt on the same over-cap day at a different merchant still reports the meal cap rule.
7. **HEALTH-01 with both severities on one receipt.** One decision, at the higher severity. It cites the prescription lines, and the OTC lines only when they are themselves in breach (over the trip total, or no trip).
8. **Items the taxonomy has no category for.** Mobile handsets, prescription medication and venue spend are category `other`. The classifier may add an item-kind hint; TECH-03, the medium branch of HEALTH-01 and ENT-01 act on it only when the category is `other`. The baggage carve-out covers personal-care lines only when the hint says essential toiletry.
9. **Which receipts a split covers.** A TIME-03 group is every receipt by the same employee at the same merchant on the same date, and every receipt in it must be within the threshold for it to be a split. The meal-cap test runs over the group's meal receipts and the gift-cap test over the receipts that name the same recipient; TIME-03 is raised on the receipts that take part, not on an unrelated receipt at the same merchant. One group can split more than one threshold at once (two non-itemized $50 meals split both the itemization threshold and the meal cap), and every rule split around stands down.
10. **A gift card for an employee** is tested by GIFT-02 alone. The policy says so for GIFT-01 and is silent for GIFT-03; the disposition is `flag` either way.
11. **Food and drink at a meal** are left out of GIFT-03 as well as GIFT-01: the meal rules govern them. GIFT-04 still covers them.
12. **Every line on a Client Gifts receipt is a gift,** as the policy's sentence says, except gratuities and service fees. An unnamed line of $10 or more on such a receipt therefore breaks GIFT-01 whatever its category.
13. **Domestic or international unknown.** The policy names no home currencies; the config lists them for the countries it names. For an employee from any other country, or a receipt with no currency, MEAL-01 is still decided when both caps give the same answer (at or below $75, or above $100) and is `UNDETERMINED` only in between.
14. **A rule that cannot be decided sends the receipt to review.** EXC-01 lists exceptions and review signals only. The engine reports an undecided rule as a review signal under the rule's own ID, because passing a receipt it could not check would be a silent failure. The cases are: REG-03 and REG-04 with no euro rate; MEAL-01 as in item 13; DOC-01 and MEAL-02 when no USD total is recorded or can be worked out from the rate; LAUNDRY-01 on a trip with no length; DOC-03 for a declared type that is not in the coverage table.
15. **Entity and line order.** The entity is derived from the employee's country through the config table, as the regional addendum defines it. Cited line items are listed in line-number order, so the output does not depend on input order.
16. **An itemized receipt that lists no items** is judged under DOC-01 as not itemized: above $75 it is an exception, because its contents cannot be audited.

### 5.7 Disposition (EXC-01)

- any violated rule at critical, high or medium severity gives `flag`;
- otherwise any violated rule at low severity, any signal, or any undetermined rule gives `review`;
- otherwise `pass`.

### 5.8 Uncertainty (EXC-03)

An item whose classifier confidence is below `exc03_min_confidence` raises one EXC-03 signal for the receipt, citing those items in its reason, and is excluded from every other rule. The starting threshold is **0.5**.

It is set low on purpose. No correct answer uses EXC-03, so every signal raised is unmatched, and removing an item can change a disposition. A model's self-reported confidence is also weakly calibrated. The evaluation reports a small table of confidence against correctness so the threshold can be judged against evidence.

## 6. The other components

### 6.1 Normaliser

- Deterministic cleaning: Unicode NFKC, trimmed and collapsed whitespace.
- Translation: for lines whose `language` is not `en`, one model call per receipt returns an English rendering per line. English lines pass through unchanged.
- Output per line: the raw text, the cleaned text and the English text.

Translation is a separate step so a wrong answer can be attributed to translation or to classification.

### 6.2 Item classifier

One model call per receipt, with a JSON-schema structured response validated on return.

**It receives:** the taxonomy (categories, examples, and its guidance on misleading names), the merchant name, the MCC and its description, and for each line its ID, raw text, English text, quantity and unit price with currency.

**It does not receive:** the declared expense type, the attendee count, the approval reference, any employee field, any policy threshold, or any answer field. The declared type is the employee's claim, which is the thing being audited; the classifier's job is to say what the item is.

**It returns per line:**

| Field | Values |
|---|---|
| `category` | one of the 21 |
| `confidence` | 0 to 1 |
| `recipient` | `name`, `type` (`client`, `employee`, `government_official`, `unclear`) and the exact `quote` from the line; or none |
| `kind` | `none`, `mobile_handset`, `prescription_medication`, `entertainment_venue`, `essential_toiletry` |
| `rationale` | one short sentence |

**Guards in code, after the model answers:**

- `restricted` is looked up from the taxonomy table, never taken from the model. The restricted-flag score is therefore a function of category accuracy, and the evaluation says so.
- A recipient is kept only if its quote is a substring of the line's raw or English text and the quote contains the recipient's name. This protects a critical exception (GIFT-04) from a person the line does not mention. Whether a named person is a client, an employee or an official remains the model's reading.
- A response that fails validation is retried once. If it fails again, the affected lines become `other` with confidence 0, which routes them to EXC-03 rather than to a guess.
- A non-itemized receipt is not sent to the model. Its single line is `other`.

No examples are built from the dataset's answers. The taxonomy file's own examples are used as provided; several of them describe trap items in the data, and the evaluation write-up says so.

### 6.3 Model access: one governed door

`llm.py` is the only code that can reach a model. Every call, from any component or experiment, passes through the same steps in this order:

1. **Allowlist.** The model ID must be listed in the config. This prevents an expensive model being called by accident.
2. **Cache.** The key is a hash of the model ID, the prompt version, the request body and a repetition index. Responses are stored one readable JSON file per key under `cache/llm/`, with token counts and cost, and committed. `--offline` makes a cache miss an error, so the evaluation re-runs without a key and without spend.
3. **Budget check.** The ledger total plus the worst-case cost of this call (input tokens plus `max_tokens`, at the model's listed price) must stay under `budget_usd`, set to 5.00. A lower cap applies per run, so a loop cannot drain the budget. A refused call raises an error; there is no silent fallback to another model or key.
4. **Call.** `max_tokens` is set on every request. `temperature: 0` is sent to any model that accepts it.
5. **Ledger.** One line is appended to `outputs/spend_ledger.jsonl`: time, purpose (component, experiment, repetition), model, tokens in and out, cost as reported by OpenRouter, and the cache key.

A `spend` command prints the ledger total by purpose and compares it with the change in the key's usage that OpenRouter reports since the baseline recorded at the start of the project. The README's Spend line is taken from it. The ledger is the record of this project's spend; the key's own figure can include usage that is not ours.

Because every request body is kept in the cache, the repository holds a complete record of what data left the machine and where it went.

Model: `anthropic/claude-haiku-5.5` through OpenRouter. It does not accept a temperature setting, so a single run is not exactly repeatable; reproducibility comes from the cache and the committed outputs, and section 6.7 measures how much runs differ.

### 6.4 Policy retriever

Deterministic, with no embeddings.

- Parses the nine policy documents into a rule index: rule ID, title, paragraph text, document.
- Selects the rules that could apply to a receipt by matching each catalogue entry's triggers against the receipt's metadata and its confident item categories.
- Returns each selected rule with its policy text and the reason it was retrieved.

The engine evaluates only what is retrieved. Triggers are deliberately coarse; the rule function decides precisely. One invariant is tested on every receipt and on synthetic cases: the engine's exceptions, signals and disposition over the retrieved rules equal those over all rules. Retrieval must never cost the engine a finding.

### 6.5 Exception reporter

Turns decisions into the output shape in the brief. Each violated decision becomes an exception with `rule_id`, `policy_doc`, `severity`, `line_ids`, `evidence` (the verbatim catalogue quote) and `explanation` (the decision's `because`). Each signal becomes a review signal. No model is involved, so explanations are reproducible and cannot invent facts.

Fields added to the brief's shape: per line, the English text, recipient, kind and rationale; per receipt, the full decision trace, the model ID, the prompt version and the policy version.

### 6.6 Keyword baseline

A matcher over raw descriptions using a list of restricted words written from the taxonomy and policy vocabulary, not from the receipts. A hit assigns the matching restricted category; no hit assigns `other`. Its disposition is `flag` on any hit and `pass` otherwise, which is the kind of system this project replaces.

### 6.7 Classifier experiment: direct call against DSPy

The classifier is an interface with interchangeable implementations. The model, the inputs, the output schema and everything downstream are held fixed; only how the prompt is produced changes.

| Variant | How the prompt is produced |
|---|---|
| A | Hand-written prompt, direct call, JSON-schema output |
| B | DSPy `Predict` from a typed signature, zero-shot, same taxonomy text |
| C | DSPy `Predict` after a DSPy optimizer has tuned instructions and examples on a synthetic development set |

**The development set.** DSPy's optimizers need labelled examples, and the dataset's labels may not be used as input or in a prompt. Variant C is therefore tuned on about 40 labelled line items written for this purpose from the taxonomy's vocabulary, stored in `experiments/devset.jsonl`. A test checks that no development item repeats a receipt line. The 65 real items stay untouched as the test set. The limitation is stated in the write-up: the people who wrote the development items had seen the real ones.

**DSPy uses the same door.** DSPy reaches the model through a small adapter class over `llm.py`, so all three variants share the cache, the budget cap and the ledger. The optimizer's own calls are counted.

**Measures.** The classification and disposition measures from section 7, tokens and cost per run, the rate of invalid outputs, and lines of code.

**Noise floor.** The model has no temperature setting, so each variant is run five times and reported as a mean and a range. A gap between variants smaller than the run-to-run range is reported as no difference.

**Which variant ships.** A, unless another beats it by more than the noise. The result is reported whichever way it falls.

**What was built.** Variants A and B were built and measured (five runs each; no difference beyond the noise floor; A ships). Variant C and its development set were not built: they were the second item on the cut list in section 12.

### 6.8 Experiment tracking

MLflow records the experiment. Its server runs in a container, started by the same Docker Compose file as the AWS Emulator (`deploy/local/compose.yaml`), with SQLite metadata and artifacts on a named volume. Both services are bound to `127.0.0.1` only. The MLflow client is installed with DSPy in an optional dependency group; the validator itself does not import either.

MLflow's artifacts are deliberately not stored in the emulator's S3: the emulator keeps state in memory only, so a restart would leave the database pointing at artifacts that no longer exist. In production the equivalent is a managed MLflow tracking server, or MLflow on containers with a database and S3; that is covered on the AWS design page.

**No separate AI gateway.** A model gateway gives per-team keys, budgets and rate limits. This system has one service and one key, OpenRouter is already an aggregating gateway, and the controls in section 6.3 enforce the cap, the allowlist and the ledger in code, where they are tested and work offline. Because the client speaks the OpenAI-compatible protocol, putting a gateway in front later is a change of base URL. The AWS page covers this as a step before production, when several services share model access, and names the AWS-native option for it.

- **Runs.** Each repetition of each variant is one MLflow run: parameters (variant, model, prompt version, policy version, repetition), metrics (the measures above, tokens and cost), and artifacts (the result file and the confusion matrix).
- **Per-call traces were not added.** The committed cache already holds every request and response, and the spend ledger every call's tokens and cost, so a trace view would show nothing new.
- **Prompt versions were not registered in MLflow.** The prompt files in git are the source of truth and each run records its prompt version as a parameter. A registry earns its place in production, where a prompt can change without a code deploy; here it was the first item on the cut list.

The MLflow database is not committed. A summary of the runs is exported to `outputs/experiments.json` and committed, and one command rebuilds the full MLflow record offline from the committed cache.

## 7. Evaluation

Reported on the 28 in-scope receipts (65 line items):

1. Macro F1 across categories, and F1 on the restricted decision.
2. A 3×3 disposition confusion matrix.
3. False positives on the 9 pass receipts.
4. Missed violations on the 16 flag receipts.
5. The keyword baseline on the same measures.
6. Two failure cases, each attributed to a stage.
7. The base-rate answer.

**Added, to make the numbers interpretable:**

- **Stage attribution table.** Four configurations on the same measures: keyword categories with keyword disposition; keyword categories through the engine; model categories through the engine; correct categories through the engine. The last isolates the engine from the classifier.
- Per-rule precision and recall, and how often a matched exception cites exactly the right lines.
- Retrieval recall: for every expected exception, whether its rule was retrieved.
- Confidence against correctness.
- The four timing receipts, reported separately.
- A run history: every prompt version with its scores, so the first run is visible beside the final one.

**What the write-up states plainly:**

- The developers and assistants have read the answers, so prompt iteration is tuning on the test set. The run history is the mitigation.
- The sample is small. With 9 pass receipts, observing zero false positives is still consistent with a true rate near 30%.
- The correct-categories configuration proves less than it sounds: the in-scope receipts never exercise the cross-receipt sums, and 11 rules never fire in the answers.

## 8. Testing

Tests are written before the code they test. The engine's tests need no model and no network.

1. **The brief's five named cases:** RCP-027, RCP-016, RCP-006 with RCP-026, RCP-031, RCP-028.
2. **Whole-dataset engine test:** with the correct categories and a small hand-written recipient fixture (read from the line text), the engine must reproduce every expected exception, its line IDs, every signal and the disposition for all 32 receipts.
3. **Boundary tests per threshold,** parametrised: just below, at, and just above, in the direction the rule states ("above", "or more", "up to but not including").
4. **Synthetic receipts for what the data never exercises:** each of the 11 rules that never fire in the answers; a day's meal cap across two merchants; a mixed domestic and international day; the per-trip OTC total; the shared baggage allowance; a split with a third receipt.
5. **Must-not-fire tests** on the 9 pass receipts.
6. **Uncertainty and approval tests:** an uncertain item leaves every calculation; each approval kind waives only its own rule.
7. **Disposition, exhaustively** over combinations of severities and signals.
8. **Determinism:** shuffled item and receipt order gives identical output.
9. **Structural invariants:** receipt-scope rules cite nothing; no service fee or uncertain item is cited; retrieval never changes the result.
10. **Catalogue against documents** (section 5.2) and malformed input.
11. **Leakage tests** (section 4.2).

Pipeline tests around the model use recorded responses from the cache.

## 9. Viewer

A Streamlit app that reads the committed outputs and the answers. Three views: the receipt list with the system's disposition beside the correct one and mismatches marked; the receipt detail with each line's category and confidence, the exceptions with their policy text, the decision trace, and the correct answer alongside; the metrics. It makes no model calls.

## 10. AWS design

A one-page written design in `docs/aws-design.md` covering architecture, where the policy documents live and how an update reaches the system, authentication and secrets, a monthly cost estimate at 50,000 receipts a day with the working shown, and what to add before production. Two properties of this design feed it directly: the catalogue check is the gate for a policy update, and `related` receipts mean results must be stored where they can be found by employee and date, trip, and approval reference.

**Local deployment on the AWS Emulator (required).** The written design is also deployed locally on the official AWS Emulator, so the architecture on the page is one that has been run. The same pipeline is wrapped in a handler with the Lambda signature; the policy documents and config live in S3, the model key in Secrets Manager and the results in DynamoDB. Scripts under `deploy/local/` start the emulator in Docker, create the resources and send receipts through the handler. It runs against the cached model responses, so it costs nothing. The handler runs in-process rather than inside an emulator Lambda, because the emulator's Python runtime cannot load pydantic's compiled core; `deploy/local/README.md` says what that does and does not prove.

Limits, stated in the README: the emulator keeps state in memory only, runs one account, and does not enforce IAM, so it says nothing about the authentication design. Which operations the installed emulator build supports is checked before any deployment code is written; a service it does not support is named as such rather than worked around silently.

## 11. Tools

Python 3.12, `uv` for the environment, `pydantic` for types, `pyyaml`, the `openai` client pointed at OpenRouter, `python-dotenv`, `pytest`, `ruff`, and `streamlit`. An optional `experiments` dependency group adds `dspy` and `mlflow`; nothing in the validator or its tests needs it.

## 12. Build order

1. Project scaffold, types, loader, config and the catalogue checks.
2. The engine: facts, rules, disposition, with tests first. Order of rules: those that fire on in-scope receipts, then those that must stay silent, then those that need an item-kind hint, then the timing rules.
3. Model client and cache, normaliser, classifier.
4. Retriever, reporter, pipeline, first committed outputs.
5. Evaluation and the keyword baseline.
6. Viewer.
7. AWS design page.
8. Local deployment on the AWS Emulator.
9. Classifier experiment (variants B, then C) with experiment tracking.
10. README and evaluation write-up.

The spend controls in section 6.3 are built with the model client in step 3, before the first paid call.

**If time runs short, cut in this order:** the prompt registry; variant C; TIME-03; the rules that need an item-kind hint; the extra evaluation tables beyond the correct-categories configuration; viewer refinements. The seven required evaluation items, the engine's tests, the committed outputs and the local deployment are never cut.
