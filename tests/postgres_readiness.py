"""Run explicitly after build_deployment.py, with initdb and pg_ctl on PATH.

No connection string argument is accepted. Tests only use a new local cluster.
"""
from contextlib import contextmanager
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
BUNDLE = ROOT / "app_bundle" / "CivicSense-Complaint-Classifier"


def isolate():
    for name in list(os.environ):
        if name.startswith(("PG", "RENDER", "SENTRY", "BETTERSTACK", "CIVICSENSE")) or name in (
            "DATABASE_URL", "SECRET_KEY", "DEPLOYMENT_ENV"
        ):
            del os.environ[name]
    os.environ["DATABASE_URL"] = "sqlite:///:memory:"
    sys.path.insert(0, str(BUNDLE))


@contextmanager
def cluster():
    from sqlalchemy import URL, create_engine

    tools = [shutil.which(name) for name in ("initdb", "pg_ctl")]
    if not all(tools):
        raise RuntimeError("Add the local PostgreSQL bin directory to PATH")
    initdb, pg_ctl = tools
    with tempfile.TemporaryDirectory(prefix="civicsense-pg-") as directory:
        root = Path(directory).resolve()
        data = root / "data"
        pw = root / "pw"
        password = secrets.token_hex(32)
        with open(pw, "x", encoding="ascii") as file:
            pw.chmod(0o600)
            file.write(password + "\n")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        run_opts = {"check": True, "timeout": 245, "stdin": subprocess.DEVNULL,
                    "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}
        try:
            subprocess.run([initdb, "-D", data, "--no-sync", "--no-locale", "-E", "UTF8", "-U", "fixture",
                            "-c", "max_connections=20", "-c", "shared_buffers=16MB",
                            "-A", "scram-sha-256", "--pwfile", pw], **run_opts)
        finally:
            pw.unlink(missing_ok=True)
        # The clients use authenticated loopback TCP. Avoid the distribution's
        # system-owned socket directory on unprivileged Linux CI runners.
        if os.name != "nt":
            with (data / "postgresql.conf").open("a", encoding="utf-8") as config:
                config.write("\nunix_socket_directories = ''\n")
        ctl = [pg_ctl, "-D", data, "-w", "-t", "55"]
        try:
            try:
                subprocess.run(ctl + ["-l", root / "log", "-o",
                                      f"-h 127.0.0.1 -p {port} -c timezone=GMT", "start"], **run_opts)
            except subprocess.CalledProcessError:
                if (root / "log").is_file():
                    for line in (root / "log").read_text(errors="replace").splitlines():
                        if any(label in line for label in ("FATAL:", "WARNING:", "could not ")):
                            print(line[:220])
                raise
            url = URL.create("postgresql+psycopg", username="fixture", password=password,
                             host="127.0.0.1", port=port, database="postgres",
                             query={"connect_timeout": "4"})
            engine = create_engine(url, hide_parameters=True)
            try:
                with engine.connect() as conn:
                    location, version = conn.exec_driver_sql(
                        "SELECT current_setting('data_directory'), current_setting('server_version')"
                    ).one()
                    if Path(location).resolve() != data:
                        raise RuntimeError("Refusing to test a different cluster")
                    print("Verified disposable PostgreSQL", version)
                yield engine
            finally:
                engine.dispose()
        finally:
            if (data / "postmaster.pid").exists():
                subprocess.run(ctl + ["-m", "fast", "stop"], **run_opts)


def exercise(url):
    """Exercise the assembled routes, substituting only inference and telemetry."""
    import re
    from types import ModuleType
    from unittest.mock import patch
    from sqlalchemy import event, inspect, select
    from sqlalchemy.exc import OperationalError
    from werkzeug.security import generate_password_hash

    model, monitoring = ModuleType("model"), ModuleType("monitoring")
    model.ComplaintClassifier = type("UnusedClassifier", (), {"ready": True})
    monitoring.initialize_error_monitoring = lambda *args: False
    monitoring.capture_exception = lambda *args: None
    # Dedicated test executable. Keep Flask's imported modules in the normal import cache.
    sys.modules.update(model=model, monitoring=monitoring)
    from app import create_app
    from database import Complaint, ComplaintStatusHistory as History, User, db, utcnow
    from migrations.complaint_status_history import upgrade, downgrade, TABLE_NAME
    app = create_app({"TESTING": True, "SQLALCHEMY_DATABASE_URI": url,
                      "WTF_CSRF_ENABLED": True})
    with app.app_context():
        engine = db.engine
    postgres = engine.dialect.name == "postgresql"
    print("Backend:", engine.dialect.name, flush=True)

    def check(number, passed):
        if not passed:
            raise AssertionError(f"Failed case {number}")
        print("PASS", number, flush=True)

    def snapshot(entity):
        with engine.connect() as connection:
            return connection.execute(select(entity.__table__).order_by(
                *entity.__table__.primary_key.columns)).all()

    def events():
        return [row for row in snapshot(History) if row.complaint_id == "CS-TEST1"]

    def status():
        return snapshot(Complaint)[0].complaint_status

    def signed_in(email):
        client = app.test_client()
        page = client.get("/login")
        csrf = re.search(rb'name="csrf_token" value="([^"]+)"', page.data).group(1).decode()
        result = client.post("/login", data={"email": email, "password": password, "csrf_token": csrf})
        if result.status_code != 302:
            raise AssertionError("Login failed")
        return client, csrf

    route = "/admin/complaint/CS-TEST1/status"

    def change(pair, value):
        client, csrf = pair
        return client.post(route, data={"status": value, "csrf_token": csrf})

    try:
        upgrade(engine)
        check(1, inspect(engine).has_table(TABLE_NAME) and not snapshot(History))
        downgrade(engine)
        password = secrets.token_urlsafe(24)
        with app.app_context():
            owner = User(full_name="Demo Owner", email="owner@example.test",
                         password_hash=generate_password_hash(password))
            admin = User(full_name="Demo Admin", email="admin@example.test", is_admin=True,
                         password_hash=generate_password_hash(password))
            db.session.add_all([owner, admin])
            for i, state in enumerate(("Pending", "Reviewed", "Resolved"), 1):
                db.session.add(Complaint(
                    owner=owner, complaint_id=f"CS-TEST{i}", submitted_name=owner.full_name,
                    submitted_email=owner.email, complaint_description="A fictional pothole",
                    district="Example", city="Example", area="Example", street_address="Demo Lane",
                    category="roads", department="Roads Department", urgency="medium",
                    category_confidence=.8, department_confidence=.8, urgency_confidence=.8,
                    email_recipient="roads@example.test", email_subject="Demo", email_preview="Demo",
                    complaint_status=state,
                ))
            db.session.commit()
            admin_id = admin.user_id
        staff = signed_in("admin@example.test")
        resident = signed_in("owner@example.test")
        users, complaints = snapshot(User), snapshot(Complaint)
        response = change(staff, "Reviewed")
        check(15, response.status_code == 302 and status() == "Pending"
              and b"Status updates are paused" in staff[0].get(response.location).data
              and not inspect(engine).has_table(TABLE_NAME))
        with engine.begin() as connection:
            upgrade(connection)
        check(2, len(snapshot(History)) == 3)
        schema = inspect(engine)
        check(3, schema.get_pk_constraint(TABLE_NAME)["constrained_columns"] == ["history_id"]
              and {f["referred_table"] for f in schema.get_foreign_keys(TABLE_NAME)}
              == {"users", "complaints"}
              and {tuple(idx["column_names"]) for idx in schema.get_indexes(TABLE_NAME)}
              >= {("complaint_id",), ("admin_user_id",), ("complaint_id", "changed_at")}
              and len(schema.get_check_constraints(TABLE_NAME)) == 2)
        baseline = snapshot(History)
        check(4, {h.complaint_id: (h.new_status, h.changed_at) for h in baseline}
              == {c.complaint_id: (c.complaint_status, c.updated_at) for c in complaints}
              and all(h.event_type == "baseline" and h.previous_status is None
                      and h.admin_user_id is None for h in baseline))
        upgrade(engine)
        check(5, snapshot(History) == baseline)
        check(6, snapshot(Complaint) == complaints)
        check(7, snapshot(User) == users)
        check(14, change(resident, "Reviewed").status_code == 403
              and staff[0].post(route, data={"status": "Reviewed"}).status_code == 400
              and snapshot(History) == baseline and snapshot(Complaint) == complaints)
        begin = utcnow()
        r = change(staff, "Reviewed")
        check(8, r.status_code == 302 and staff[0].get(r.location).status_code == 200
              and status() == "Reviewed" and events()[-1].previous_status == "Pending"
              and events()[-1].new_status == "Reviewed")
        r = change(staff, "Resolved")
        check(9, r.status_code == 302 and status() == "Resolved"
              and events()[-1].previous_status == "Reviewed" and events()[-1].new_status == "Resolved")
        end = utcnow()
        before = events()
        check(10, len(before) == 3 and change(staff, "Resolved").status_code == 302
              and events() == before)
        check(11, all(h.actor_name == "Demo Admin" and h.admin_user_id == admin_id
                      and h.event_type == "admin_update"
                      and (not postgres or h.changed_at.tzinfo is not None)
                      and begin <= h.changed_at.replace(tzinfo=begin.tzinfo) <= end
                      for h in before[1:]))
        page = resident[0].get("/complaint/CS-TEST1")
        listing = page.data.split(b'status-history-list">', 1)[-1].split(b"</ol>", 1)[0]
        check(12, page.status_code == 200 and b"Status tracking started" in listing
              and re.findall(rb'>(Pending|Reviewed|Resolved)</span>', listing)
              == [b"Pending", b"Reviewed", b"Resolved"]
              and [h.changed_at for h in before] == sorted(h.changed_at for h in before))

        def failed_insert(conn, cursor, statement, *args):
            if statement.lower().startswith("insert into complaint_status_history"):
                raise OperationalError(None, None, RuntimeError("synthetic write failure"))

        event.listen(engine, "after_cursor_execute", failed_insert)
        try:
            failed = change(staff, "Pending")
        finally:
            event.remove(engine, "after_cursor_execute", failed_insert)
        check(13, failed.status_code == 302 and b"could not be confirmed" in
              staff[0].get(failed.location).data and events() == before and status() == "Resolved")

        with patch.object(engine, "connect", side_effect=OperationalError(
                None, None, RuntimeError("synthetic disconnect"))):
            health = staff[0].get("/health")
            unavailable = change(staff, "Pending")
        check(16, health.status_code == unavailable.status_code == 503
              and not health.json["persistent_storage_ready"]
              and b"synthetic disconnect" not in unavailable.data
              and events() == before and status() == "Resolved")
        # Restore into a second blank database on this same disposable cluster.
        if postgres:
            from sqlalchemy import create_engine
            target = "restore_" + secrets.token_hex(6)
            with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
                conn.exec_driver_sql(f"CREATE DATABASE {target}")
            env = dict(os.environ, PGPASSWORD=url.password, PGHOST="127.0.0.1",
                       PGPORT=str(url.port), PGUSER=url.username)
            options = {"env": env, "check": True, "timeout": 60,
                       "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}
            with tempfile.TemporaryDirectory() as folder:
                dump = Path(folder) / "fixture.dump"
                subprocess.run(["pg_dump", "-Fc", "-f", dump, url.database], **options)
                subprocess.run(["pg_restore", "--exit-on-error", "-d", target, dump], **options)
            restored = create_engine(url.set(database=target), hide_parameters=True)
        else:
            from sqlalchemy import create_engine
            restored = create_engine("sqlite:///:memory:")
            with engine.connect() as src, restored.connect() as dest:
                src.connection.driver_connection.backup(dest.connection.driver_connection)
        try:
            with restored.connect() as conn:
                for entity in (User, Complaint, History):
                    rows = conn.execute(select(entity.__table__).order_by(
                        *entity.__table__.primary_key.columns)).all()
                    check("restore " + entity.__tablename__, rows == snapshot(entity))
        finally:
            restored.dispose()

        if postgres:
            from concurrent.futures import ThreadPoolExecutor
            from threading import Barrier
            members = [signed_in("admin@example.test") for _ in range(2)]
            rendezvous = Barrier(2, timeout=10)

            def simultaneous_update(member):
                rendezvous.wait()
                return change(member, "Reviewed").status_code

            with ThreadPoolExecutor(max_workers=2) as pool:
                codes = list(pool.map(simultaneous_update, members))
            check("simultaneous admins", codes == [302, 302] and len(events()) == len(before) + 1
                  and events()[-1].previous_status == "Resolved" and status() == "Reviewed")
            check("return to resolved", change(staff, "Resolved").status_code == 302
                  and status() == "Resolved")
        saved = snapshot(Complaint)
        downgrade(engine)
        check("downgrade (destructive)", not inspect(engine).has_table(TABLE_NAME)
              and snapshot(User) == users and snapshot(Complaint) == saved)
        if postgres:
            with engine.begin() as first:
                upgrade(first)
                try:
                    with engine.begin() as second:
                        second.exec_driver_sql("SET LOCAL lock_timeout = '2s'")
                        upgrade(second)
                except OperationalError as exc:
                    if getattr(exc.orig, "sqlstate", None) != "55P03":
                        raise
                else:
                    raise AssertionError("Concurrent migration was not refused")
            upgrade(engine)
            check(17, len(snapshot(History)) == 3 and len(events()) == 1)
            downgrade(engine)
        else:
            print("SKIP 17: PostgreSQL required")
        with engine.connect() as interrupted:
            tx = interrupted.begin()
            upgrade(interrupted)
            tx.rollback()
        if postgres and inspect(engine).has_table(TABLE_NAME):
            raise AssertionError("PostgreSQL DDL survived rollback")
        upgrade(engine)
        check(18, len(snapshot(History)) == 3 and len(events()) == 1
              and events()[0].new_status == "Resolved" and snapshot(Complaint) == saved
              and snapshot(User) == users)
    finally:
        engine.dispose()


if __name__ == "__main__":
    isolate()
    if sys.argv[1:] == ["--sqlite"]:
        exercise("sqlite:///:memory:")
    elif not sys.argv[1:]:
        with cluster() as local:
            exercise(local.url)
    else:
        raise SystemExit("Run without arguments for PostgreSQL or with --sqlite for a control")
