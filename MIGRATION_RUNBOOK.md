# Complaint status history migration runbook

**Plan only. No production migration is approved.** Keep the public preview and existing records intact. The application health check does not verify history readiness. The application factory can create missing core tables, so never import the production app to perform the initial read-only checks.

## Before approval

1. Confirm a deployable revision. Run the full CI workflow against that revision. In a clean local environment install the assembled requirements, put PostgreSQL 16+ binaries on PATH and run the following from the repository root. Prefer the same PostgreSQL major release as production. Use an ordinary account allowed to start a local database and connect to loopback. No database URL is required.

   ```sh
   python build_deployment.py
   python -m pip install -r app_bundle/CivicSense-Complaint-Classifier/requirements.txt
   python tests/postgres_readiness.py
   python tests/postgres_readiness.py --sqlite
   node tests/form_controls.test.js
   ```

   The first database command creates its own authenticated cluster and verifies the data directory before testing. It exercises two sessions, concurrent admin requests and dump/restore. The SQLite control runs separately. If loopback is blocked, `python tests/postgres_offline.py` exercises PostgreSQL SQL and a cold backup using a fresh single-user cluster. It cannot validate Flask connectivity or concurrency.

2. Verify the existing Render service, Git revision, worker configuration and database binding through approved private controls. Match the project, production branch, database, schema and effective role independently. Never copy a connection URL into a report or a terminal command. An editor session does not establish the runtime identity. Check for unexpected search-path entries and shadow tables.
3. In the intended database, use the following read-only checks. Stop if either core table is missing, history already exists unexpectedly, permissions are insufficient or pre-existing data is invalid. For an existing history table compare all columns, types, keys, checks, indexes and baseline coverage before deciding how to proceed. The migration trusts an existing table.

```sql
BEGIN READ ONLY;
SELECT current_database(), current_user, current_schema(), current_schemas(false),
       current_setting('server_version'),
       to_regclass('public.users'), to_regclass('public.complaints'),
       to_regclass('public.complaint_status_history'),
       has_schema_privilege('public','USAGE'), has_schema_privilege('public','CREATE');
SELECT has_table_privilege('public.users','SELECT'),
       has_table_privilege('public.complaints','SELECT'),
       has_table_privilege('public.complaints','UPDATE'),
       has_column_privilege('public.users','user_id','REFERENCES'),
       has_column_privilege('public.complaints','complaint_id','REFERENCES');
SELECT (SELECT count(*) FROM public.users) AS users, count(*) AS complaints,
       count(*) FILTER (WHERE complaint_status IS NULL OR complaint_status NOT IN
         ('Pending','Reviewed','Resolved')) AS bad_status,
       count(*) FILTER (WHERE coalesce(updated_at, created_at) IS NULL) AS missing_time
FROM public.complaints;
ROLLBACK;
```

4. Confirm the migration role can acquire the required PostgreSQL table lock and create the table, foreign keys, indexes and owned sequence. Confirm how the runtime role obtains access to the new objects. Plan any grants separately. Confirm the intended recovery window, exact pre-change recovery time, operator and retention. Obtain separate permission for backup creation or a restore exercise. Verify a restorable copy in isolation and agree how later writes would be reconciled. Stop if the only evidence is a short retention window.
5. Obtain separate approvals for code publication, deployment and the production migration. Record the exact revision, target, maintenance window, backup reference, release owner and rollback owner.

## Approved execution only

1. Pause and drain complaint writes and admin changes, including old workers. Recheck counts and the recovery point. Use a single approved operator and transaction with finite lock and statement timeouts. Confirm the app bundle contains the reviewed migration. Run from the assembled application folder using the approved runtime configuration.

```sh
flask --app app upgrade-complaint-status-history
```

2. Stop on a lock conflict, disconnect or unknown commit outcome. Inspect schema and counts before any retry. Never force another writer off the database. The new lock protects the transaction only. A request that checked the old schema before the lock could otherwise save a complaint without an event.
3. Before reopening writes, check the constraints, three named secondary indexes, primary key, two foreign keys, grants and sequence usage. Compare counts to the preflight. On first activation expect one baseline per original complaint, zero invalid/missing rows and zero duplicates. A baseline uses the last known time and does not reconstruct past transitions.

```sql
BEGIN READ ONLY;
SELECT (SELECT count(*) FROM public.users) AS users,
       (SELECT count(*) FROM public.complaints) AS complaints,
       count(*) AS events, count(*) FILTER (WHERE event_type='baseline') AS baselines
FROM public.complaint_status_history;
SELECT count(*) AS missing_or_incorrect
FROM public.complaints c WHERE NOT EXISTS (
    SELECT 1 FROM public.complaint_status_history h
    WHERE h.complaint_id=c.complaint_id AND h.event_type='baseline'
      AND h.new_status=c.complaint_status AND h.previous_status IS NULL
      AND h.admin_user_id IS NULL AND h.changed_at=coalesce(c.updated_at,c.created_at)
);
SELECT count(*) AS duplicate_groups FROM (
    SELECT complaint_id FROM public.complaint_status_history
    WHERE event_type='baseline' GROUP BY complaint_id HAVING count(*)>1
) d;
SELECT conname, contype, convalidated FROM pg_constraint
WHERE conrelid='public.complaint_status_history'::regclass;
SELECT indexname FROM pg_indexes WHERE schemaname='public'
AND tablename='complaint_status_history';
SELECT has_table_privilege('public.complaint_status_history','SELECT'),
       has_table_privilege('public.complaint_status_history','INSERT'),
       has_sequence_privilege(pg_get_serial_sequence('public.complaint_status_history','history_id'),'USAGE');
ROLLBACK;
```

4. Check the live commit, health response and sanitized logs. Resume writes only after validation. Keep all status-change smoke tests in an isolated environment unless further approval specifically covers production test data.

## Recovery

A failed PostgreSQL transaction rolls back DDL and data. If commit is uncertain, keep writes paused and inspect the target read-only. A committed migration should normally be retained while the problem is diagnosed. **Downgrade drops every history row.** Never use it as a production undo step. Preserve events, rehearse recovery on a separate authorized copy, validate accounts, complaints and events, reconcile changes since the restore point and obtain explicit approval before any restore or cutover. Recheck the exact deployment and monitor health and logs after recovery.
