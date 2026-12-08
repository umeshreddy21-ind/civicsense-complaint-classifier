# CivicSense complaint classifier

This public repository hosts a student prototype that classifies English civic-service complaint descriptions. The complete source, trained models, English CSV, validation report and evaluation artifacts are in `CivicSense-Complaint-Classifier.zip`. The archive excludes the original multilingual source CSVs and the local SQLite database.

## Render preview

The Render service runs in preview-only mode: it returns a prediction but does not store the submitted text. History and dashboard navigation are hidden in this mode. The public page is for sample text only; do not enter contact details or sensitive complaint information. It is not connected to a government agency.

## Deploy

In Render, create a Blueprint from this public Git repository and select `render.yaml`. The service uses Render's free web plan. Free services can sleep when idle and do not have a persistent filesystem. See [Render free instance limits](https://render.com/docs/free).

The source archive is MIT-compatible CivicDex research/prototype data plus the application source; consult the included README and dataset card before reuse.
