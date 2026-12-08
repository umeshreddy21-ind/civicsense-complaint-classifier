# CivicSense complaint classifier

This public repository contains the application source and calibrated model artifacts in `CivicSense-Complaint-Classifier-ai-upgrade.zip`. CivicSense is an independent student prototype, not a government service. It classifies English sample descriptions and does not forward public complaints.

## Evaluation

The current version uses a fresh 123-row grouped holdout, separate from grouped training and validation. Category accuracy / macro F1: 92.7% / 0.885 (baseline 91.1% / 0.871). Department: 92.7% / 0.877 (baseline 91.1% / 0.864). Urgency: 84.6% / 0.834 (baseline 80.5% / 0.800). Full class metrics, confusion matrices and calibration reports are in the archive at `models/evaluation.json`.

Out-of-scope screening is experimental: the guard uses six clearly synthetic training negatives and two synthetic threshold-validation negatives. It rejected 10 of 12 separate synthetic probes and falsely rejected 3 of 123 supported holdout complaints. This small probe set does not establish general reliability. The report includes all results and limitations.

## Render preview

The existing service is configured for privacy-safe preview mode. `CIVICSENSE_SAVE_SUBMISSIONS=false` prevents public complaint text from being stored. Preserve the existing Render service, service URL and `render.yaml` behavior.

## Better Stack

The app supports Sentry-compatible Better Stack error reporting and removes request/user data, complaint text, exception messages, breadcrumbs and local variables from events. Keep `BETTERSTACK_DSN` only in the existing Render environment settings. Never add the DSN to GitHub. The Blueprint sets `SENTRY_ENVIRONMENT=production`.

## Rebuild and test

From the extracted application folder, install `requirements.txt`, run `python train_model.py` to recreate grouped training/validation, fit models and run the final evaluation; or use `python train_model.py --build-only` to avoid reading the holdout. Run `python -m unittest discover -s tests -v` for application and privacy checks.

The CivicDex source card describes a small synthetic/realistic research seed with limited geographic coverage. Its scores should not be treated as real-world performance guarantees.
