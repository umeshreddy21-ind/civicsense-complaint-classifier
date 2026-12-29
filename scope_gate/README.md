# CivicSense intent checks

The live prediction path in `model.py` now uses `intent.py` and `intent_config.json`. It combines a character TF-IDF index of short service and non-service subjects with a logistic regression over the original category and department estimates, margin, nearest training similarity, scope probability, and contextual features. It reduces the weight of a landmark following the main subject. Category selection combines retrieval scores with the original category probabilities. The department follows the trained mapping. The underlying probability models and urgency classifier have not been refit. The original probability for a selected label is not a calibrated probability of the entire new decision.

The previous rule accepted the laptop repair example because its scope score rose from 0.351 to 0.398, above the 0.375 threshold, despite 0.211 similarity and only 0.310 category confidence. The original guard used 393 supported rows and 30 synthetic negatives. The previous thresholds and old evaluation reports remain for baseline reproduction.

## Reproduce the comparison

Use the pinned app requirements and run these commands from the repository root.

```sh
python build_deployment.py
python tests/audit_intent.py
python tests/evaluate_synthetic_readiness.py --app-dir app_bundle/CivicSense-Complaint-Classifier
```

For an intentional refit, run `python scope_gate/fit_intent.py` after assembly and reassemble before testing. The index reads `intent_training.txt`. Logistic regression uses 188 synthetic examples in `gate_fit.txt`. A grid search uses the 58 existing development rows plus 60 in `intent_validation.txt` to select the scope threshold, minimum subject evidence and category blend. The objective gives equal importance to category correctness and rejection. All evaluation fixtures are excluded from fitting. Do not tune on the audit or the locked 123-row civic holdout.

## Results on fictional examples

The new [audit](../tests/reports/intent_audit.json) includes both confusion matrices and class metrics. It uses 25 independently written examples per civic category and 25 per unrelated group, plus 25 separate ambiguous controls. The script checks normalized exact duplicates across the new cases and the listed synthetic splits. The authorship and topic selection can bias these results. They do not estimate real-user performance.

| Measure | Baseline 2834035 | Candidate |
|---|---:|---:|
| Correct civic category | 154/250 | 235/250 |
| Supported requests accepted | 237/250 | 237/250 |
| Unrelated requests rejected | 88/250 | 229/250 |
| Unclear descriptions withheld | 2/25 | 25/25 |
| Scope precision | 59.4% | 91.9% |
| Scope recall | 94.8% | 94.8% |
| Scope F1 | 73.0% | 93.3% |

Across the separate 100-case readiness sample, category accuracy moved from 34/50 to 36/50 and rejection moved from 20/50 to 39/50. The 95% goals remain unmet. On the larger audit 13 valid cases were withheld, 2 were routed to the wrong category and 21 unrelated cases were accepted. Incidental mentions of civic terms remain difficult. Keep a reviewer in the loop and collect independently labelled real examples before autonomous routing.

## Historical scope experiments


All examples in this folder are fictional and manually authored. They are not citizen reports or a representative benchmark.

## Dataset roles

- `synthetic_training_negatives.jsonl`: 30 unsupported examples used to train the experimental scope guard. The positive examples come only from the 393 indices in the existing civic training split. Category, department and urgency models are not retrained.
- `development_validation.jsonl`: 30 supported, 18 unsupported and 10 ambiguous examples. These are used to select only the scope-gate operating thresholds.
- `independent_evaluation.jsonl`: a separate 70-example set (40 supported, 20 unsupported and 10 ambiguous). It is evaluated once after thresholds are frozen. Do not use it for threshold tuning.
- `exploratory_pilot_pre_guard.jsonl` and its matching report are retained as an earlier pilot from before the explicit passport intent guard. They are not final independent evidence and must not be used for tuning.

IDs and exact text are unique across the training, development and final independent files. The scope guard training script checks the existing dataset checksum and uses only the locked civic training indices. It does not load the civic validation/test rows or final holdout reports. Do not run `evaluate_holdout.py` for this work.

## Reproduce the scope experiment

From the repository root:

```powershell
python build_deployment.py
python scope_gate/train_scope_guard.py --dataset-dir app_bundle/CivicSense-Complaint-Classifier/data/processed
python build_deployment.py
```

Then from the assembled application directory:

```powershell
python scope_gate/tune_scope_gate.py
python scope_gate/evaluate_independent_scope.py
```

The tuner reads only `development_validation.jsonl` and writes `selected_thresholds.json`. The final evaluator reads the independent file and writes a report; it does not write thresholds. The production model uses two evidence values and rejects only when both are below their development-selected floors. A narrow explicit intent guard rejects a direct passport application/appointment request because passports are outside the ten supported labels; mentioning a passport office as a location alone does not trigger it.

## Observed independent results

With the frozen threshold floors (`similarity < 0.28` and scope-guard supported probability `< 0.375` must both hold to reject):

- Supported acceptance: 38/40 (95%). The legacy similarity-only gate accepted 15/40 on this synthetic set.
- Unsupported rejection: 16/20 (80%), with 4 false acceptances. The legacy gate also rejected 16/20.
- Ambiguous examples rejected: 0/10. The current interface does not distinguish an ambiguous case from an accepted low-confidence prediction; this remains a limitation.
- Accepted examples with the correct category: 28/40. Some descriptions still receive a wrong civic category even when the scope gate accepts them.
- The two passport examples were rejected by the explicit unsupported-intent check.

These results support a narrower conclusion: the combined gate reduced false rejection on this manually authored supported sample without changing the count of unsupported false acceptances. The sample is too small to establish general out-of-scope reliability. The unchanged 123-row grouped civic holdout and its report were not opened, retrained or tuned against.
