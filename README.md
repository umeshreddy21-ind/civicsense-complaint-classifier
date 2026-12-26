# CivicSense — AI-Based Smart Complaint Classification

CivicSense is an independent student prototype that classifies English descriptions of civic-service issues and suggests a category, department and urgency. It is not an official government service and does not forward complaints.

## Dataset

The [CivicDex dataset](https://huggingface.co/datasets/JadeSamLee/civicdex) has 1,260 source rows across two files. Its English preparation contains 614 usable rows after deduplicating repeated texts and excluding conflicting duplicates. CivicDex is a small research seed with synthetic and realistic examples and limited geographic coverage; it is not a representative collection of official citizen complaints.

The released model uses 393 training examples, 98 validation examples and a fresh 123-row grouped holdout. Character TF-IDF near-duplicate groups at cosine similarity 0.86 were kept in one partition. The holdout labels are used only by the final evaluation step, after model selection, calibration and thresholds are frozen.

## Model and evaluation

The training workflow compares word and character TF-IDF with Logistic Regression, Complement Naive Bayes and calibrated Linear SVM models. Candidate selection uses grouped cross-validation and the separate validation partition. Sigmoid calibration is fitted only on training folds; prediction labels come from the selected estimator, while confidence cards show the calibrated probability assigned to that predicted label.

On the 123-row grouped holdout, compared with the original Logistic Regression recipe refit on the same training rows:

| Target | Model | Accuracy | Macro F1 | Weighted F1 | Log loss | Multiclass Brier |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Category | New | 92.7% | 0.885 | 0.922 | 0.475 | 0.176 |
| Category | Baseline | 91.1% | 0.871 | 0.906 | 1.020 | 0.433 |
| Department | New | 92.7% | 0.877 | 0.922 | 0.399 | 0.140 |
| Department | Baseline | 91.1% | 0.864 | 0.907 | 0.975 | 0.417 |
| Urgency | New | 84.6% | 0.834 | 0.845 | 0.459 | 0.251 |
| Urgency | Baseline | 80.5% | 0.800 | 0.803 | 0.621 | 0.341 |

Per-class precision, recall and F1, confusion matrices, calibration curves, and the full test protocol are in `models/evaluation.json`. The holdout has four welfare cases, so its small-class estimate remains uncertain. These results describe this dataset and split; they do not establish real-world service accuracy.

## Out-of-scope screening

Out-of-scope detection is experimental. Its separate scope model was trained on six explicitly developer-authored synthetic negative examples. Two other synthetic negatives and the 98 supported validation examples were used to set the rejection threshold. Validation rejected 2/2 negatives and falsely rejected 1/98 supported examples.

On a separate, newly authored 12-example unsupported probe set, the frozen gate rejected 10 and accepted 2. It also falsely rejected 3/123 supported complaints in the grouped holdout. These small synthetic samples are not enough to establish reliable general out-of-scope detection. The passport example was included in threshold calibration and is not an unseen test. See `data/processed/oos_validation_examples.json`, `data/processed/oos_independent_holdout.json` and `models/evaluation.json` for fixture labels and detailed results.

## Run locally

Install the pinned dependencies, reassemble the app from the existing model archive and start the prototype:

```powershell
pip install -r requirements.txt
python build_deployment.py
cd app_bundle/CivicSense-Complaint-Classifier
python app.py
```

Public classifier previews are never saved. Signed-in complaint records are stored only after separate user consent. The app requires English input.

To rebuild the grouped split, run model comparison, train and calibrate, and produce a final holdout report:

```powershell
python train_model.py
```

Use `python train_model.py --build-only` to rebuild using training and validation data without reading the locked holdout.

Run application tests from the assembled app directory so the shipped models are available:

```powershell
python -m unittest discover -s REPOSITORY_PATH/tests -v
```

## Monitoring and Render

The app supports Sentry-compatible Better Stack error reporting. Events are scrubbed of request/user fields, complaint text, exception messages, breadcrumbs and local variables. `BETTERSTACK_DSN` is optional and must be stored only in the existing Render service's environment settings; never commit it. `SENTRY_ENVIRONMENT=production` is declared in `render.yaml`.

The existing Render service serves a privacy-safe preview and uses the root `render.yaml` to extract the published app archive. Free service instances may sleep while idle. Keep the current service and URL; do not create another service for this project.

## Scope and privacy

CivicSense is an educational prototype. A predicted urgency is not an emergency triage decision. Do not submit identity, contact, financial or other sensitive information. The public preview does not save complaint text or show complaint history.

## Accounts and saved complaint demonstrations

The signed-in workflow is separate from the public classifier preview:

- Public /submit requests are classified in memory and never saved.
- Registration requires consent to store a profile. Complaint creation requires separate consent before storing complaint text, location fields and an optional image.
- Users can view only their own complaint history and records. Administrators have a separately checked dashboard with search across references and complaint text, category, department, urgency, status and date filters, department totals, and 25-record pages. Status changes preserve the active filters. Admins can permanently delete one selected complaint after a confirmation prompt and CSRF-protected POST; that route does not delete the user or their other complaints.
- Passwords are stored as Werkzeug password hashes. Flask-WTF CSRF protection covers state-changing forms. Session cookies are HttpOnly and SameSite=Lax; Render uses Secure cookies.
- Uploaded JPEG, PNG and WebP files are limited to 5 MB, decoded and re-encoded as JPEG to strip metadata.
- SQLAlchemy create_all creates missing tables but does not migrate or modify existing table schemas. Apply and review a migration before future schema changes.

Admin status changes catch SQLAlchemy write errors, roll back the session and tell the administrator that the result could not be confirmed so they can refresh and check the stored status. Server logs contain the operation and exception class only; monitoring uses the existing request-data scrubber. Status history is not included: it requires a reviewed schema migration and a defined administrator identity retention policy, while this app currently uses `create_all` rather than a migration tool. Existing status values remain Pending, Reviewed and Resolved.

For local development, run python app.py; it uses data/civicsense_accounts.sqlite. On Render, account features stay disabled unless the existing service has both a PostgreSQL DATABASE_URL and a strong SECRET_KEY of at least 32 characters. The app does not fall back to temporary SQLite for hosted account storage. Set these values in the existing service's private environment settings; do not commit secrets. The blueprint declares them as unsynchronized values and does not create a database or paid resource. Keep the free web service as configured. Until persistent PostgreSQL and the key are configured, the hosted classifier remains a no-save preview.

After persistent PostgreSQL is configured, create the first administrator from a secure shell with flask --app app create-admin. The command prompts for credentials without accepting a password on the command line. Do not create admin accounts by changing public form fields.

### Fictional email routing

Saved records contain a preview only. No SMTP client, email API, or send action exists. All ten reserved demonstration routes use .example addresses:

| Demo department | Fictional address |
| --- | --- |
| Water Supply | water@civicsense.example |
| Sanitation | sanitation@civicsense.example |
| Roads | roads@civicsense.example |
| Electricity | electricity@civicsense.example |
| Street Lighting | streetlights@civicsense.example |
| Public Transport | transport@civicsense.example |
| Drainage | drainage@civicsense.example |
| Irrigation | irrigation@civicsense.example |
| Pollution Control | pollution@civicsense.example |
| General Complaints | support@civicsense.example |

Irrigation and Pollution Control routes are defined for completeness but are not emitted unless the trained classifier supports those labels. Preview text explains that no department received the complaint.

### Render source assembly

The model ZIP remains unchanged. build_deployment.py safely extracts its existing model artifacts and overlays tracked Flask, template, static, monitoring and dependency files into app_bundle/CivicSense-Complaint-Classifier. Render builds and runs this assembled directory. This keeps the trained models and existing Better Stack privacy scrubber intact while deploying tracked source changes.

For a checkout of the public repository, first run python build_deployment.py. From the generated app_bundle/CivicSense-Complaint-Classifier directory, run python -m unittest discover -s REPOSITORY_PATH/tests -v and python REPOSITORY_PATH/tests/run_regression_suite.py. Replace REPOSITORY_PATH with the checkout's local folder. This tests the same reassembled source and model artifacts that Render builds. The regression probe does not access the locked holdout.

The fixed Flask route probe currently matches 6 of 8 expected examples. The electricity and public transport complaints are falsely rejected by the existing scope gate; the bank and passport examples are rejected. In the artifact metadata, the nonzero minimum scope feature is nearest training-text character TF-IDF cosine similarity (`0.273877`). The electricity and public transport smoke examples score `0.2479` and `0.2716`, respectively, while the sanitation smoke example scores `0.5006`; each is an inference-time diagnosis, not new threshold-selection evidence. Full actual category, department, urgency and calibrated confidence outputs are recorded in `tests/application_regression_report.json`. These eight examples are a small smoke set, not evidence of reliable general out-of-scope detection. The AI artifacts and untouched 123-row grouped holdout were not changed or used for selection or threshold tuning in this application work. This UI and database-management change does not claim a classifier improvement.

The application tests use temporary local SQLite databases and fictional users/complaints. Run them against the same freshly assembled source and model files used by Render from the generated `app_bundle/CivicSense-Complaint-Classifier` directory:

```powershell
python -m unittest discover -s REPOSITORY_PATH/tests -v
python REPOSITORY_PATH/tests/run_regression_suite.py
python -m compileall -q REPOSITORY_PATH
python -m pip check
```

The deployable account workflow requires a real persistent PostgreSQL service to verify database availability and migrations. This change does not create or attach a Render database and must not be deployed until the existing service's PostgreSQL URL and SECRET_KEY have been reviewed and configured.

