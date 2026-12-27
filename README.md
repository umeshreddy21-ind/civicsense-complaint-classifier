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

The previously released scope gate was experimental. Its separate scope model was trained on six explicitly developer-authored synthetic negative examples. Two other synthetic negatives and the 98 supported validation examples were used to set its original similarity threshold. On the old 12-example unsupported probe, it rejected 10 and accepted 2; the passport example used for calibration was not an unseen test. Those results remain in the existing evaluation files and were not changed.

This branch trains only the scope guard on the 393 existing civic training rows and 30 additional synthetic unsupported examples. The category, department and urgency models and their calibration remain unchanged. A separate development set selected a two-evidence rejection rule; a narrow explicit intent check covers passport application/appointment requests because passports are outside the ten trained categories.

On a fresh 70-example synthetic evaluation set, the old similarity-only gate accepted 15/40 supported complaints and rejected 16/20 unsupported complaints. The new gate accepted 38/40 supported complaints and rejected 16/20 unsupported complaints. It accepted all 10 ambiguous examples. Among the 40 supported examples, the model assigned the correct category to 28. Four unsupported examples were accepted. These manually authored examples are too small to establish reliable general out-of-scope detection or real-world classifier accuracy. See `scope_gate/README.md` and its JSON reports for the exact per-category results and limitations. The locked 123-row grouped holdout and its report were not opened, trained on or used for threshold selection in this work.

## Run locally

Install the pinned dependencies, reassemble the app from the existing model archive and start the prototype:

```powershell
pip install -r requirements.txt
python build_deployment.py
cd app_bundle/CivicSense-Complaint-Classifier
python app.py
```

Public classifier previews are never saved or forwarded. `POST /submit` only runs the classifier and renders the result; it does not create a database row. The Render blueprint sets `CIVICSENSE_SAVE_SUBMISSIONS=false`, although the route itself is no-save regardless of that variable. An empty complaints table is therefore expected when only the public classifier is used. A failed signed-in save cannot be ruled out from an empty table alone.

Signed-in complaint records are stored in CivicSense's configured database only after a user signs in and checks the separate complaint-consent box. `POST /complaints/new` validates the description and location fields, classifies the description, builds a fictional email preview, and commits the complaint through SQLAlchemy. Database write errors trigger rollback and an error message. The account owner and authorized CivicSense administrators may access a saved record. It is not automatically forwarded to a government department. Users should not place passwords, payment details, or unrelated personal information in complaint descriptions. The app requires English input.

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
- Users can view their own complaint history and records. Authorized administrators have a separately checked dashboard with search across references and complaint text, category, department, urgency, status and date filters, department totals, and 25-record pages. Status changes preserve the active filters. Admins can permanently delete one selected complaint after a confirmation prompt and CSRF-protected POST; that route does not delete the user or their other complaints.
- Passwords are stored as Werkzeug password hashes. Flask-WTF CSRF protection covers state-changing forms. Session cookies are HttpOnly and SameSite=Lax; Render uses Secure cookies.
- Uploaded JPEG, PNG and WebP files are limited to 5 MB, decoded and re-encoded as JPEG to strip metadata.
- SQLAlchemy `create_all` creates only the existing core account tables. It never installs the status-history table; a reviewed, explicit migration is required in every environment.

Complaint details show a chronological status history. New submissions create a Pending event; administrator changes record previous status, new status, authenticated administrator ID, a name snapshot and timestamp in the same transaction as the complaint update. Saving the same status creates no duplicate. Failed writes roll back both rows. Existing complaints receive one clearly labelled baseline event when the migration runs; the app does not invent older status changes. If the history table is absent, status changes are paused with a clear message and no complaint status is changed.

The migration file is `migrations/complaint_status_history.py`. On an approved target database, run `flask --app app upgrade-complaint-status-history` from the assembled app directory. For a local database, run the same command before testing status updates. The command creates only the new table and idempotently inserts baseline entries. It does not delete or rewrite existing complaint rows. The reversible `downgrade` helper drops the history table and its audit entries; do not run that against production. No migration was run against production for this branch.

#### Production migration runbook (plan only)

This command must not be run on production until the owner has reviewed and approved the target. First verify the Neon project, `production` branch, and database identity without displaying a connection URL. Take and verify a Neon backup/restore point or a secure database export before the schema change. The current custom migration has no Alembic version table; its installation state is checked by table presence.

Read-only preflight queries:

```sql
SELECT current_database();
SELECT to_regclass('public.users') AS users_table,
       to_regclass('public.complaints') AS complaints_table,
       to_regclass('public.complaint_status_history') AS history_table;
SELECT count(*) AS complaint_rows FROM public.complaints;
```

After separate approval, the documented execution command is:

```text
flask --app app upgrade-complaint-status-history
```

Read-only postflight queries should confirm the history table exists, compare the complaint row count with preflight, and check history totals:

```sql
SELECT to_regclass('public.complaint_status_history') AS history_table;
SELECT count(*) AS complaint_rows FROM public.complaints;
SELECT count(*) AS history_rows,
       count(*) FILTER (WHERE event_type = 'baseline') AS baseline_rows
FROM public.complaint_status_history;
```

The additive schema is one `complaint_status_history` table: an integer history ID; complaint ID with cascade-delete foreign key; previous/new statuses; nullable admin ID with set-null foreign key; actor-name snapshot; event type; and timestamp. It adds valid-status/event check constraints and indexes for complaint, complaint plus time, and admin. No existing table is altered. The CLI wraps the create/backfill in one SQLAlchemy transaction. PostgreSQL supports transactional DDL, but this branch has no isolated PostgreSQL integration test, so PostgreSQL rollback behavior is not claimed as verified here. SQLite's legacy transaction mode can leave the new table behind after a test failure; rerunning the migration is idempotent and creates exactly one baseline event per complaint. The isolated SQLite test covers safe retry and unchanged complaint statuses. The migration has no data-preserving downgrade: its `downgrade` helper drops all status-history rows. If a completed production migration needs recovery, restore from the verified backup rather than running `downgrade` against production.

#### Independent synthetic classifier check

The manually authored test-only examples and results are documented in [the synthetic readiness report](tests/reports/synthetic-readiness-2026-12-27.md). The current unchanged model assigned the exact expected category to 34/50 supported examples, rejected 6/50 supported examples, assigned 10/50 to a wrong civic category, and accepted 30/50 unsupported or unclear examples. This is a small diagnostic sample, not evidence of reliable real-world accuracy or out-of-scope detection. The separate fixed smoke examples also recorded one street-lighting complaint as Roads; see `tests/application_regression_report.json`. Neither evaluation was used to change models, thresholds, or calibration, and the locked holdout was not read.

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

The base model ZIP remains unchanged. `build_deployment.py` safely extracts its artifacts and overlays Flask, templates, static files, migrations and scope-gate data into `app_bundle/CivicSense-Complaint-Classifier`. It overlays the separately trained `scope_gate/scope_guard.joblib` into the assembled app. The existing category, department and urgency artifacts and Better Stack scrubber remain intact.

For a checkout of the public repository, first run python build_deployment.py. From the generated app_bundle/CivicSense-Complaint-Classifier directory, run python -m unittest discover -s REPOSITORY_PATH/tests -v and python REPOSITORY_PATH/tests/run_regression_suite.py. Replace REPOSITORY_PATH with the checkout's local folder. This tests the same reassembled source and model artifacts that Render builds. The regression probe does not access the locked holdout.

The current application tests use isolated SQLite databases and fictional users and complaints. The test suite includes category coverage, passport-versus-passport-office scope checks, status history actor/timestamp tracking, same-status idempotency, migration idempotency, rollback behavior, and unauthorized status updates. It does not run against production PostgreSQL or modify production records.

The application tests use temporary local SQLite databases and fictional users/complaints. Run them against the same freshly assembled source and model files used by Render from the generated `app_bundle/CivicSense-Complaint-Classifier` directory:

```powershell
python -m unittest discover -s REPOSITORY_PATH/tests -v
python REPOSITORY_PATH/tests/run_regression_suite.py
python -m compileall -q REPOSITORY_PATH
python -m pip check
```

The deployable account workflow requires a real persistent PostgreSQL service to verify database availability and migrations. This change does not create or attach a Render database and must not be deployed until the existing service's PostgreSQL URL and SECRET_KEY have been reviewed and configured.
