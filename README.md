# CivicSense

Describe a civic issue in English. CivicSense suggests a category, department and urgency level. Sign in to save the complaint and track its progress.

**[Try CivicSense](https://civicsense-complaint-classifier.onrender.com/#classify)** · [Run locally](#run-locally) · [Explore the code](#explore-the-code) · [Test results](https://github.com/umeshreddy21-ind/civicsense-complaint-classifier/actions/workflows/ci.yml)

## Try an example

Enter a description and select **Classify complaint**. These examples show how the app handles different requests.

| Description | Result |
| --- | --- |
| The streetlight beside the mobile repair shop has been dark for nine nights. | Street Lighting · Electricity Department · High urgency |
| My phone screen is cracked and the touch controls have stopped working. | Outside the supported services |
| Something is broken here. Can you please fix it soon? | Asks for more details |

**10 supported services** · Water Supply, Sanitation, Roads, Electricity, Street Lighting, Public Transport, Drainage, Certificates, Public Health and Welfare.

## How it works

1. **Preview.** Try the classifier without signing in. The public preview does not save your description.
2. **Save.** Sign in, enter the location, add an optional photo and give consent. An accepted complaint gets a reference number and starts as **Pending**.
3. **Track.** Open **History** to see your complaint and status changes. Authorized CivicSense administrators can review complaints, filter records and update the status to **Reviewed** or **Resolved**.

**Email drafts.** Select **Open email preview** on a saved complaint to review or copy the draft. It is not automatically forwarded to a government department. All recipient addresses are examples.

CivicSense is a student project. Check the suggestions before acting on them. For emergencies, contact the appropriate local service directly.

## Run locally

<details>
<summary>Start the Flask app with Python 3.14.7 and SQLite</summary>

Open the repository root in a terminal. Use a clean environment without a production database connection. If your system uses `python3`, use it for the first command.

```sh
python -m venv .venv
```

Activate the environment with `.\.venv\Scripts\Activate.ps1` in PowerShell or `source .venv/bin/activate` in Bash. Then run the following commands.

```sh
python -m pip install -r requirements.txt
python build_deployment.py
cd app_bundle/CivicSense-Complaint-Classifier
python -m flask --app app upgrade-complaint-status-history
python -m flask --app app run
```

Open [127.0.0.1:5000](http://127.0.0.1:5000/). The history command installs the local table needed for status updates. For a local administrator, run `python -m flask --app app create-admin` in the same directory.

</details>

## Explore the code

The app uses **Flask** and **scikit-learn** with HTML, CSS and JavaScript. It runs on **Render** with **PostgreSQL** for saved records.

| Find | Start here |
| --- | --- |
| Pages and forms | [Templates](templates/) and [styles and scripts](static/) |
| Sign-in, complaints and admin actions | [app.py](app.py) |
| Predictions and unsupported requests | [model.py](model.py) and [scope checks](scope_gate/README.md) |
| Accounts and status history | [database.py](database.py) and [migrations](migrations/) |
| Department addresses and drafts | [routing.py](routing.py) and [email_preview.py](email_preview.py) |
| Tests and deployment | [Tests](tests/), [GitHub Actions](.github/workflows/ci.yml) and [Render](render.yaml) |

[build_deployment.py](build_deployment.py) extracts the trained models from `CivicSense-Complaint-Classifier-ai-upgrade.zip` and adds the current source files. Edit the source in this repository and rebuild to refresh `app_bundle/`. You do not need to unzip files or retrain the models.

## Results and technical notes

<details>
<summary>How often does the classifier get it right?</summary>

The [synthetic evaluation](tests/reports/intent_audit.json) used 250 civic complaints and 250 unrelated requests. It also checked 25 vague descriptions separately.

| What the app did | Cases | Rate |
| --- | ---: | ---: |
| Chose the correct civic category | 235 of 250 | 94.0% |
| Accepted a supported complaint | 237 of 250 | 94.8% |
| Rejected an unrelated request | 229 of 250 | 91.6% |
| Withheld a prediction for a vague description | 25 of 25 | 100% |

Of the 250 civic complaints, 13 were rejected and 2 received the wrong category. The app accepted 21 unrelated requests. These examples were written for testing. Performance on real complaints may differ.

The [evaluation guide](scope_gate/README.md) explains the comparison with the previous version, the separate 100-case check and the earlier experiments. The app considers the subject, similar training examples and model scores together. Confidence scores estimate individual labels and do not measure the reliability of the entire decision.

</details>

<details>
<summary>Training data and the original model evaluation</summary>

The [CivicDex dataset](https://huggingface.co/datasets/JadeSamLee/civicdex) supplied 1,260 rows. Preparing the English text and removing duplicate and conflicting examples left 614 rows. The split kept similar descriptions together and assigned 393 rows to training, 98 to validation and 123 to a separate final test set.

The original training pipeline compared logistic regression, Complement Naive Bayes and linear support vector machines using word and character TF-IDF features. It used grouped cross-validation and fitted probability calibration on training folds. The table below compares the selected models with a logistic regression baseline on the 123 held-out rows. This measures the original prediction models separately from the scope checks above.

| Prediction | Selected model accuracy | Baseline accuracy | Selected model macro F1 |
| --- | ---: | ---: | ---: |
| Category | 92.7% | 91.1% | 0.885 |
| Department | 92.7% | 91.1% | 0.877 |
| Urgency | 84.6% | 80.5% | 0.834 |

The test set contains only four Welfare cases. See `models/evaluation.json` in the assembled app for the full metrics, confusion matrices and calibration results. Use `python train_model.py --build-only` in a separate assembled copy to rebuild the base models without evaluating the protected test set. Reserve the full evaluation for a frozen model. Keep the test data out of training and threshold selection.

</details>

<details>
<summary>Run the automated tests</summary>

With the environment active, start in the assembled app directory after stopping the local server.

```sh
python -m unittest discover -s ../../tests -p "test_*.py" -v
python -m pip check
cd ../..
node --test tests/form_controls.test.js
```

The JavaScript test needs Node.js. The [CI workflow](.github/workflows/ci.yml) also checks eight public previews, runs the synthetic evaluation and exercises concurrent updates, migrations and backup recovery in an isolated PostgreSQL database. See the [database guide](MIGRATION_RUNBOOK.md) for prerequisites and recovery steps.

</details>

<details>
<summary>Data, privacy and deployment</summary>

- **Access.** The owner and authorized CivicSense administrators can view a saved complaint. Use sample details for demos and keep sensitive information out of descriptions. The app hashes passwords and protects forms against cross-site request forgery.
- **Photos.** JPEG, PNG and WebP files up to 5 MB are accepted. The app re-encodes images as JPEG to strip metadata.
- **Records.** The app saves the status and its history entry together. Repeating the same status creates no extra event. Status changes are paused if the history table is missing. Confirmed administrator deletion of a complaint also removes its history.
- **Storage.** Local accounts use `data/civicsense_accounts.sqlite` by default. Render uses PostgreSQL. Hosted accounts require a private `DATABASE_URL` and a strong `SECRET_KEY` of at least 32 characters. Keep credentials out of Git.
- **Operations.** The [health check](https://civicsense-complaint-classifier.onrender.com/health) reports model and database readiness. Check the history table separately. Follow the [migration runbook](MIGRATION_RUNBOOK.md) before any production change. A downgrade deletes history entries.
- **Monitoring.** [monitoring.py](monitoring.py) removes sensitive request data from error reports. Configure the optional `BETTERSTACK_DSN` privately in Render. The free service may take time to wake up after a period of inactivity.

</details>
