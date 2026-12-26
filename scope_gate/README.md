# Experimental scope-gate data and workflow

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
