"""Offline PostgreSQL smoke tests for hosts where even loopback TCP is unavailable.

Run after build_deployment.py. Requires PostgreSQL 16+ on PATH.
Checks PostgreSQL SQL and storage directly. Does not test driver connections or
concurrent sessions. Never point this at an existing data directory.
"""
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from postgres_readiness import isolate


def verify(data, opts):
    import sqlalchemy as sa
    from sqlalchemy.dialects import postgresql
    from sqlalchemy.schema import CreateIndex, CreateTable
    from database import User, Complaint
    from migrations.complaint_status_history import upgrade, _history_table

    if (data / "postmaster.pid").exists():
        raise RuntimeError("Offline test requires a stopped disposable cluster")
    md=sa.MetaData()
    users=User.__table__.to_metadata(md)
    complaints=Complaint.__table__.to_metadata(md)
    h=_history_table(md)
    dialect=postgresql.dialect()
    def compile_sql(statement):
        return ' '.join(str(statement.compile(dialect=dialect,compile_kwargs={'literal_binds':True})).split())+';'
    def create(table):
        return [compile_sql(CreateTable(table))]+[compile_sql(CreateIndex(i)) for i in table.indexes]
    # Capture the insert-select built by the actual migration, without adapting its logic.
    engine=sa.create_engine("sqlite://")
    md.create_all(engine,tables=[users,complaints])
    sqls=[]
    @sa.event.listens_for(engine,"before_execute")
    def get_sql(conn, clause, multiparams, params, execution_options):
        if getattr(clause,"is_insert",False):
            sqls.append(compile_sql(clause))
    upgrade(engine)
    engine.dispose()
    assert len(sqls)==1
    def rows(t,**kw):
        for col in t.c:
            if col.name in kw or col.nullable or (col.primary_key and col.name=='id'):continue
            if isinstance(col.type,sa.DateTime): val=sa.func.now()
            elif isinstance(col.type,sa.Boolean): val=False
            elif isinstance(col.type,sa.Float): val=.5
            else: val='fictional'
            kw[col.name]=val
        return compile_sql(t.insert().values(**kw))
    def check(n, expr):
        return "SELECT CASE WHEN ("+expr+") THEN 'case"+str(n)+"_ok' ELSE 'case"+str(n)+"_failed' END AS outcome;"
    lock="LOCK TABLE complaints IN SHARE ROW EXCLUSIVE MODE NOWAIT;"
    statements=create(users)+create(complaints)+['BEGIN;',lock]+create(h)+sqls+['COMMIT;',
        check(1,"(SELECT count(*) FROM complaint_status_history)=0"),
        'DROP TABLE complaint_status_history;',
        rows(users,user_id='u',email='u@example.test',account_status='active'),
        rows(complaints,user_id='u',complaint_id='demo',complaint_status='Pending'),
        'BEGIN;',lock]+create(h)+sqls+['ROLLBACK;',
        check(18,"to_regclass('public.complaint_status_history') IS NULL"),
        'BEGIN;',lock]+create(h)+sqls+['COMMIT;',
        check(2,"(SELECT count(*) FROM complaint_status_history)=1"),
        check(3,"(SELECT count(*) FROM pg_constraint WHERE conrelid='complaint_status_history'::regclass AND contype in ('p','f','c'))=5 AND (SELECT count(*) FROM pg_indexes WHERE tablename='complaint_status_history')=4"),
        check(4,"EXISTS(SELECT 1 FROM complaint_status_history h JOIN complaints c USING(complaint_id) WHERE event_type='baseline' AND h.new_status=c.complaint_status AND h.changed_at=c.updated_at AND previous_status IS NULL AND admin_user_id IS NULL)"),
        'BEGIN;',lock]+sqls+['COMMIT;',
        check(5,"(SELECT count(*) FROM complaint_status_history)=1"),
        check(6,"EXISTS(SELECT 1 FROM complaints WHERE complaint_id='demo' AND complaint_status='Pending' AND user_id='u')"),
        check(7,"EXISTS(SELECT 1 FROM users WHERE user_id='u' AND email='u@example.test')"),
        'BEGIN;', "UPDATE complaints SET complaint_status='Reviewed';",
        "INSERT INTO complaint_status_history (complaint_id,new_status,actor_name,event_type,changed_at) VALUES ('demo','invalid','demo','admin_update',now());",
        'ROLLBACK;',
        check(13,"(SELECT count(*) FROM complaint_status_history)=1 AND EXISTS(SELECT 1 FROM complaints WHERE complaint_status='Pending')")]
    def execute(path, lines, expected, constraint_error=False):
        result = subprocess.run(
            [shutil.which("postgres"), "--single", "-D", path, "postgres"],
            input="\n".join(lines) + "\n", text=True, capture_output=True, **opts
        )
        output = result.stdout + result.stderr
        observed = re.findall(r"case\d+_(?:ok|failed)", output)
        if observed != [f"case{i}_ok" for i in expected]:
            raise AssertionError(f"Unexpected PostgreSQL results {observed}")
        if output.count("ERROR:") != int(constraint_error) or "FATAL:" in output:
            raise AssertionError("Unexpected PostgreSQL diagnostic")
        if constraint_error and "ck_complaint_status_history_new_status" not in output:
            raise AssertionError("Wrong error during rollback test")
        print("PostgreSQL standalone PASS", observed, flush=True)

    execute(data, statements, [1,18,2,3,4,5,6,7,13], constraint_error=True)
    changes = []
    for n, old, new in [(8, "Pending", "Reviewed"), (9, "Reviewed", "Resolved")]:
        changes.extend([
            "BEGIN;",
            "SELECT complaint_status FROM complaints WHERE complaint_id='demo' FOR UPDATE;",
            f"UPDATE complaints SET complaint_status='{new}' WHERE complaint_id='demo' AND complaint_status='{old}';",
            "INSERT INTO complaint_status_history (complaint_id,previous_status,new_status,"
            "admin_user_id,actor_name,event_type,changed_at) "
            f"VALUES ('demo','{old}','{new}','u','Demo admin','admin_update',now());",
            "COMMIT;",
            check(n, f"EXISTS(SELECT 1 FROM complaints c JOIN complaint_status_history h USING(complaint_id) "
                     f"WHERE c.complaint_status='{new}' AND h.new_status='{new}' AND h.previous_status='{old}')")
        ])
    changes.extend([
        check(11, "(SELECT count(*) FROM complaint_status_history WHERE admin_user_id='u' "
                  "AND actor_name='Demo admin' AND changed_at IS NOT NULL)=2"),
        check(12, "(SELECT string_agg(new_status,',' ORDER BY changed_at,history_id) "
                  "FROM complaint_status_history)='Pending,Reviewed,Resolved'"),
    ])
    execute(data, changes, [8,9,11,12])
    # The single-user process exits cleanly before taking the physical copy.
    if (data / "postmaster.pid").exists():
        raise RuntimeError("Cluster still running")
    backup = data.parent / "offline_copy"
    shutil.copytree(data, backup)
    execute(data, ["DROP TABLE complaint_status_history;",
                   check(19, "to_regclass('public.complaint_status_history') IS NULL "
                             "AND (SELECT count(*) FROM complaints)=1 AND (SELECT count(*) FROM users)=1")], [19])
    restored = data.parent / "restored"
    shutil.copytree(backup, restored)
    execute(restored, [
        check(20, "(SELECT count(*) FROM users)=1 AND (SELECT count(*) FROM complaints)=1 "
                  "AND (SELECT count(*) FROM complaint_status_history)=3 "
                  "AND (SELECT complaint_status FROM complaints WHERE complaint_id='demo')='Resolved'"),
        changes[-2], changes[-1],
        "DELETE FROM complaints WHERE complaint_id='demo';",
        check(21, "NOT EXISTS (SELECT 1 FROM complaint_status_history) AND (SELECT count(*) FROM users)=1")
    ], [20,11,12,21])


if __name__ == "__main__":
    isolate()
    with tempfile.TemporaryDirectory(prefix="civicsense-offline-") as directory:
        data = Path(directory).resolve() / "data"
        opts = {"timeout": 300, "check": True,
                "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}
        import secrets
        pw = data.parent / "pw"
        with pw.open("x", encoding="ascii") as handle:
            pw.chmod(0o600)
            handle.write(secrets.token_hex(32) + "\n")
        try:
            subprocess.run([shutil.which("initdb"), "-D", data, "--no-locale", "-E", "UTF8",
                            "-U", "fixture", "-A", "scram-sha-256", "--pwfile", pw], **opts)
        finally:
            pw.unlink(missing_ok=True)
        verify(data, opts)
