# Evaluation

All figures are from `outputs/metrics.json` and `outputs/experiments.json`, which `uv run python -m evaluation` and `uv run --extra experiments python -m experiments.run --offline --no-mlflow` rebuild from committed files at no cost. Unless stated, they cover the 28 in-scope receipts (65 line items), with model `anthropic/claude-haiku-5.5` and prompt `v1`.

## How far these numbers can be trusted

Three things limit every figure below, so they come first.

1. **The answers were visible during development.** I and the assistants read the correct answers while building. Changing a prompt after looking at results would be tuning on the test set. The run history (`outputs/run_history.jsonl`) is the protection: it has one line, because prompt `v1` was the first prompt run and was never revised.
2. **The sample is small.** There are 9 clean receipts. Observing 0 false positives in 9 is still consistent, at 95% confidence, with a true false-positive rate of up to 28%.
3. **The taxonomy the classifier is shown names several of the traps.** The provided taxonomy file says that beer-battered cod, an Arnold Palmer and a virgin mojito are food, and that cooking wine is alcohol. Those items are in the data. The classifier's score on them shows it follows the taxonomy, not that it would resolve an unseen trap.

## 1. Classification

| Measure | Result |
|---|---|
| Macro F1 across categories | 1.000 (65 of 65 items) |
| F1 on the restricted decision | 1.000 |

**What macro F1 says about the engine's inputs.** The engine branches on the exact category, not only on whether an item is restricted: TECH-02 needs `computer_accessory`, LAUNDRY-01 needs `laundry_service`, the meal rules need `food_beverage` and `alcohol`, and a `service_fee` must never be cited. Macro F1 gives every category equal weight, so a rare category the engine depends on counts as much as a common one. At 1.000 the engine received the category it needed for every item. Macro F1 hides how many items stand behind each category: 7 of the 19 categories present have a single item, and one error on any of those would move the score by more than five points.

**What restricted F1 says.** In this system the restricted flag is looked up from the taxonomy table by category and never taken from the model, so restricted F1 cannot be better than the categories allow. It answers a narrower question: was any restricted item missed or invented? It is not enough on its own. The keyword baseline scores 0.581 on it and still gives the engine too little to work with (macro F1 0.286), because it knows only the ten restricted categories.

**Confidence.** All 65 items came back at confidence 0.9 or above, and all were correct. The uncertainty rule (EXC-03, threshold 0.5) therefore never fired, and this data cannot show whether the model's confidence is calibrated.

## 2. Disposition confusion matrix

Rows are the correct disposition, columns what the system gave.

| | flag | review | pass |
|---|---|---|---|
| **flag** (16) | 16 | 0 | 0 |
| **review** (3) | 0 | 3 | 0 |
| **pass** (9) | 0 | 0 | 9 |

## 3. False positives

0 of the 9 receipts that should pass were flagged or sent to review.

## 4. Missed violations

0 of the 16 receipts that should be flagged were passed or downgraded.

All 26 expected exceptions were raised and no other; each cites exactly the expected line items. Every expected exception's rule was among the rules retrieved for its receipt. Per rule, the 20 rules that appear in the answers each have precision and recall 1.00. The four timing receipts, reported separately, are also correct: RCP-020 and RCP-021 as a split transaction (TIME-03), RCP-029 and RCP-030 as timing signals.

## 5. Keyword baseline and stage attribution

The baseline matches restricted words, taken from the taxonomy and the policy text and not from the receipts, against the raw line text. Four configurations on the same measures show which stage each gain comes from.

| Configuration | Macro F1 | Restricted F1 | Dispositions correct | False positives | Missed violations |
|---|---|---|---|---|---|
| Keyword categories, keyword disposition | 0.286 | 0.581 | 15 of 28 | 1 of 9 | 9 of 16 |
| Keyword categories, policy engine | 0.286 | 0.581 | 18 of 28 | 1 of 9 | 7 of 16 |
| Model categories, policy engine | 1.000 | 1.000 | 28 of 28 | 0 of 9 | 0 of 16 |
| Correct categories, policy engine | 1.000 | 1.000 | 28 of 28 | 0 of 9 | 0 of 16 |

- **Row 1 to row 2: the engine alone is worth 3 receipts** even on poor categories, because merchant and documentation rules need no category.
- **Row 2 to row 3: classification is worth 10 receipts.** The keyword matcher is the weak stage, not the rules.
- **Row 4 isolates the engine.** With correct inputs it reproduces every answer. This proves less than it sounds: no in-scope receipt exercises a sum across receipts, and 11 of the 31 exception rules never appear in the answers. Those are covered only by synthetic tests.

**Where the baseline does better.** On these measures, nowhere. It is correct where a restricted item has a plain English name: it flags 7 of the 16 flag receipts by itself. It also costs nothing, runs instantly, is fully repeatable and sends no data anywhere, which the model path cannot claim.

## 6. Two failure cases

The shipped configuration got no in-scope receipt wrong, so both cases come from the other configurations that were measured. Each shows a different stage failing.

**RCP-019, classification stage (DSPy variant, one run in five).** The model returned no answer for the line `タブレットケース` (tablet case). The code guard turned the missing line into `other` at confidence 0, which raised an EXC-03 signal and left the line out of every rule. The receipt was still flagged, because the tablet on line 1 was classified, but the TECH-01 exception cited one line instead of two and carried a signal the answer does not have. What I would change: nothing in the guard, which did its job of refusing to guess. I would retry a response that omits a line before accepting it, as an invalid response is already retried.

**RCP-004, classification stage (keyword baseline).** "Beer battered cod & chips" matched the word "beer" and became `alcohol`. Alone, the baseline flagged a clean receipt. Through the engine it raised ALC-01, a high-severity false accusation on a team meal. The rule logic was right for the input it was given. What I would change is the stage itself: classify by what the item is, which the model path does. The baseline's other weakness is the opposite error: it has no word for the German "Weisswein" on RCP-025, so a real violation passes.

No failure was traced to translation, retrieval or rule logic on this data. Retrieval is tested never to change a result, on these receipts and on 666 generated ones.

## 7. The base-rate question

More than half of these receipts contain a violation; a real stream has a few percent. False positives are counted on clean receipts only, so the rate itself does not depend on the mix, but 9 clean receipts cannot pin it down: zero observed is consistent with anything up to 28%. At a 3% violation rate the same rate matters far more, because clean receipts outnumber violations by about 30 to 1: even a 5% false-positive rate would mean roughly 6 of every 10 flags are wrong. Before trusting this in production I would measure the false-positive rate on several hundred real clean receipts (about 300 with no false positive are needed to bound it below 1%), the precision of each rule from auditor decisions, and the miss rate by auditing a random sample of passed receipts.

## Classifier experiment

The same classifier interface with the prompt produced in two ways, five runs each, because the model has no temperature setting and runs differ.

| Variant | Macro F1, mean (range) | Dispositions correct | Cost per run |
|---|---|---|---|
| A: hand-written prompt, direct call | 1.000 (1.000 to 1.000) | 28 of 28 in every run | $0.0126 |
| B: DSPy `Predict`, zero-shot | 0.994 (0.972 to 1.000) | 28 of 28 in every run | $0.0157 |

The noise floor is the largest run-to-run range of a metric: 0.028 for macro F1 and 1 item for categories correct. The gap between the variants (0.006) is inside it, so the result is **no difference**, and variant A ships. The floor here is set by B's own one imperfect run, so on these numbers no other verdict was possible; what the repetitions do show is that A gave the same answer five times and B did not. B costs about 25% more per run because the prompt DSPy generates is longer, and it needed about three times the variant-specific code (187 lines against 64). A third variant, tuned by a DSPy optimizer on a synthetic development set, was planned and not built.
