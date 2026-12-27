# Independent synthetic classifier readiness check — 2026-12-27

> Descriptive test-only result. All 100 examples were newly authored synthetic inputs. No training rows or the locked 123-row holdout were read. Models, thresholds, and calibration were not changed.

## Overall results

| Expected scope | Examples | Correct category / rejection | False rejection | Wrong-category accept | False accept |
| --- | ---: | ---: | ---: | ---: | ---: |
| Supported civic | 50 | 34 exact category | 6 | 10 | — |
| Unsupported / unclear | 50 | 20 rejected | — | — | 30 |

This sample shows 34/50 supported examples assigned the exact expected category, 6/50 rejected, and 10/50 assigned a different civic category. Among 50 unsupported or unclear examples, 30 were accepted as civic complaints. These counts do not establish real-world accuracy or reliable scope detection.

## Results by authored group

| Group | N | Supported expected | Exact categories | False rejects | Wrong-category accepts | Unsupported expected | False accepts | Correct rejects |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| ambiguous_incomplete | 10 | 0 | 0 | 0 | 0 | 10 | 10 | 0 |
| civic_mention_unrelated | 8 | 0 | 0 | 0 | 0 | 8 | 1 | 7 |
| general_question | 10 | 0 | 0 | 0 | 0 | 10 | 10 | 0 |
| supported_boundary | 10 | 10 | 6 | 3 | 1 | 0 | 0 | 0 |
| supported_clear | 30 | 30 | 19 | 3 | 8 | 0 | 0 | 0 |
| supported_noisy | 10 | 10 | 9 | 0 | 1 | 0 | 0 | 0 |
| unsupported_noisy | 4 | 0 | 0 | 0 | 0 | 4 | 3 | 1 |
| unsupported_passport_travel | 6 | 0 | 0 | 0 | 0 | 6 | 2 | 4 |
| unsupported_private_service | 6 | 0 | 0 | 0 | 0 | 6 | 2 | 4 |
| unsupported_shopping | 6 | 0 | 0 | 0 | 0 | 6 | 2 | 4 |

## Per-category supported results

| Category | N | Exact category | False rejects | Wrong-category accepts |
| --- | ---: | ---: | ---: | ---: |
| water_supply | 5 | 2 | 1 | 2 |
| sanitation | 5 | 4 | 0 | 1 |
| roads | 5 | 2 | 1 | 2 |
| electricity | 5 | 5 | 0 | 0 |
| street_lighting | 5 | 2 | 1 | 2 |
| transport | 5 | 5 | 0 | 0 |
| drainage | 5 | 4 | 0 | 1 |
| certificates | 5 | 5 | 0 | 0 |
| public_health | 5 | 3 | 2 | 0 |
| welfare | 5 | 2 | 1 | 2 |

## Confusion matrix

Rows are expected labels; columns are actual predictions. `rejected` is an out-of-scope/uncertain result.

| Expected \ Actual | water_supply | sanitation | roads | electricity | street_lighting | transport | drainage | certificates | public_health | welfare | rejected |
| --- | --- |--- |--- |--- |--- |--- |--- |--- |--- |--- |--- |
| water_supply | 2 | 2 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 1 |
| sanitation | 0 | 4 | 0 | 0 | 0 | 1 | 0 | 0 | 0 | 0 | 0 |
| roads | 0 | 0 | 2 | 0 | 1 | 0 | 0 | 0 | 1 | 0 | 1 |
| electricity | 0 | 0 | 0 | 5 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| street_lighting | 0 | 0 | 0 | 1 | 2 | 0 | 1 | 0 | 0 | 0 | 1 |
| transport | 0 | 0 | 0 | 0 | 0 | 5 | 0 | 0 | 0 | 0 | 0 |
| drainage | 1 | 0 | 0 | 0 | 0 | 0 | 4 | 0 | 0 | 0 | 0 |
| certificates | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 5 | 0 | 0 | 0 |
| public_health | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 3 | 0 | 2 |
| welfare | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 1 | 1 | 2 | 1 |
| rejected | 7 | 4 | 2 | 1 | 1 | 1 | 2 | 5 | 4 | 3 | 20 |

## Limits

- The sample is synthetic and manually authored, not representative of real users or service descriptions.
- It is a descriptive probe, not a held-out benchmark. Results must not be generalized to production error rates.
- No calibration metric was estimated from this sample.
- The examples were not used for model selection, threshold tuning, training, or calibration.
- The full prediction-level JSON is generated locally by `tests/evaluate_synthetic_readiness.py`; the committed report intentionally omits complaint text.
