# CivicSense complaint classifier

This public repository hosts a student prototype that classifies English civic-service complaint descriptions. The complete source, trained models, English CSV, validation report and evaluation artifacts are in `CivicSense-Complaint-Classifier-betterstack.zip`. The archive excludes the original multilingual source CSVs and the local SQLite database.

## Render preview

The Render service runs in preview-only mode: it returns a prediction but does not store the submitted text. History and dashboard navigation are hidden in this mode. The public page is for sample text only; do not enter contact details or sensitive complaint information. It is not connected to a government agency.

## Better Stack error reporting

The app supports the Sentry-compatible Better Stack Python SDK. Exception events remove request/user data, breadcrumbs, extras, contexts, exception messages and local variables so complaint text and request metadata are not sent. Monitoring stays disabled when `BETTERSTACK_DSN` is unset.

To enable it, copy the DSN from **Better Stack → Errors → Applications → your application → Ingest**. In Render, open **Dashboard → civicsense-complaint-classifier → Environment → Environment Variables → Add Environment Variable**, add `BETTERSTACK_DSN`, save and redeploy. Keep the secret out of Git. The Blueprint sets `SENTRY_ENVIRONMENT=production`.

## Deploy

In Render, create a Blueprint from this public Git repository and select `render.yaml`. The service uses Render's free web plan. Free services can sleep when idle and do not have a persistent filesystem. See [Render free instance limits](https://render.com/docs/free).

The source archive is MIT-compatible CivicDex research/prototype data plus the application source; consult the included README and dataset card before reuse.
