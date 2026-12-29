"""Add a complaint status audit table without changing existing tables.

Run ``flask --app app upgrade-complaint-status-history`` only after reviewing
the target database. The migration is idempotent and records each existing
complaint's current status as a baseline; it does not invent earlier events.
"""

from __future__ import annotations

from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    exists,
    func,
    insert,
    inspect,
    literal,
    select,
)
from sqlalchemy.engine import Connection, Engine


TABLE_NAME = "complaint_status_history"


def is_installed(bind: Engine | Connection) -> bool:
    return inspect(bind).has_table(TABLE_NAME)


def _history_table(metadata: MetaData) -> Table:
    return Table(
        TABLE_NAME,
        metadata,
        Column("history_id", Integer, primary_key=True, autoincrement=True),
        Column(
            "complaint_id",
            String(24),
            ForeignKey("complaints.complaint_id", ondelete="CASCADE"),
            nullable=False,
        ),
        Column("previous_status", String(32), nullable=True),
        Column("new_status", String(32), nullable=False),
        Column("admin_user_id", String(36), ForeignKey("users.user_id", ondelete="SET NULL"), nullable=True),
        Column("actor_name", String(120), nullable=False),
        Column("event_type", String(32), nullable=False),
        Column("changed_at", DateTime(timezone=True), nullable=False),
        CheckConstraint(
            "new_status IN ('Pending', 'Reviewed', 'Resolved')",
            name="ck_complaint_status_history_new_status",
        ),
        CheckConstraint(
            "event_type IN ('submitted', 'admin_update', 'baseline')",
            name="ck_complaint_status_history_event_type",
        ),
        Index("ix_complaint_status_history_complaint_changed", "complaint_id", "changed_at"),
        Index("ix_complaint_status_history_complaint_id", "complaint_id"),
        Index("ix_complaint_status_history_admin_user_id", "admin_user_id"),
    )


def upgrade(bind: Engine | Connection) -> None:
    """Create the new table and add one honest baseline per existing record."""
    if isinstance(bind, Engine):
        with bind.begin() as connection:
            upgrade(connection)
        return
    if not inspect(bind).has_table("complaints") or not inspect(bind).has_table("users"):
        raise RuntimeError("The existing users and complaints tables must be present first.")
    if bind.dialect.name == "postgresql":
        # Fail before DDL if another migration or a complaint writer is active.
        # Hold the lock until the caller commits the baseline in this transaction.
        bind.exec_driver_sql("LOCK TABLE complaints IN SHARE ROW EXCLUSIVE MODE NOWAIT")
    metadata = MetaData()
    # Reflect only the existing table definitions so the new foreign keys can
    # resolve without emitting any DDL for users or complaints.
    Table("users", metadata, autoload_with=bind)
    Table("complaints", metadata, autoload_with=bind)
    history = _history_table(metadata)
    if not inspect(bind).has_table(TABLE_NAME):
        history.create(bind)
    else:
        history = Table(TABLE_NAME, MetaData(), autoload_with=bind)

    complaints = Table("complaints", MetaData(), autoload_with=bind)
    existing_event = exists(
        select(literal(1)).select_from(history).where(history.c.complaint_id == complaints.c.complaint_id)
    )
    baseline_rows = select(
        complaints.c.complaint_id,
        literal(None, type_=String(32)),
        complaints.c.complaint_status,
        literal(None, type_=String(36)),
        literal("Status at history activation"),
        literal("baseline"),
        func.coalesce(complaints.c.updated_at, complaints.c.created_at),
    ).where(~existing_event)
    bind.execute(
        insert(history).from_select(
            [
                "complaint_id",
                "previous_status",
                "new_status",
                "admin_user_id",
                "actor_name",
                "event_type",
                "changed_at",
            ],
            baseline_rows,
        )
    )


def downgrade(bind: Engine | Connection) -> None:
    """Remove the new history table; this drops the audit records it contains."""
    if isinstance(bind, Engine):
        with bind.begin() as connection:
            downgrade(connection)
        return
    if inspect(bind).has_table(TABLE_NAME):
        Table(TABLE_NAME, MetaData(), autoload_with=bind).drop(bind)
