"""SQLAlchemy models for opt-in CivicSense user and complaint records."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from flask_login import UserMixin
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import CheckConstraint, Index, LargeBinary


db = SQLAlchemy()

STATUS_OPTIONS = ("Pending", "Reviewed", "Resolved")
ALLOWED_STATUSES = frozenset(STATUS_OPTIONS)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class User(UserMixin, db.Model):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("account_status IN ('active', 'deletion_requested')", name="ck_users_account_status"),
    )

    user_id = db.Column(db.String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    full_name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(254), nullable=False, unique=True, index=True)
    phone_number = db.Column(db.String(32), nullable=True)
    password_hash = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)
    account_status = db.Column(db.String(32), nullable=False, default="active")
    is_admin = db.Column(db.Boolean, nullable=False, default=False)
    profile_consent_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    deletion_requested_at = db.Column(db.DateTime(timezone=True), nullable=True)

    complaints = db.relationship(
        "Complaint",
        back_populates="owner",
        cascade="all, delete-orphan",
        order_by="desc(Complaint.created_at)",
    )

    def get_id(self) -> str:
        return self.user_id

    @property
    def is_active(self) -> bool:
        return self.account_status == "active"


class Complaint(db.Model):
    __tablename__ = "complaints"
    __table_args__ = (
        CheckConstraint(
            "complaint_status IN ('Pending', 'Reviewed', 'Resolved')",
            name="ck_complaints_status",
        ),
        Index("ix_complaints_owner_created", "user_id", "created_at"),
    )

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    complaint_id = db.Column(db.String(24), nullable=False, unique=True, index=True)
    user_id = db.Column(
        db.String(36),
        db.ForeignKey("users.user_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    submitted_name = db.Column(db.String(120), nullable=False)
    submitted_email = db.Column(db.String(254), nullable=False)
    submitted_phone = db.Column(db.String(32), nullable=True)
    complaint_description = db.Column(db.Text, nullable=False)
    district = db.Column(db.String(120), nullable=False)
    city = db.Column(db.String(120), nullable=False)
    area = db.Column(db.String(160), nullable=False)
    street_address = db.Column(db.String(240), nullable=False)
    landmark = db.Column(db.String(180), nullable=True)
    category = db.Column(db.String(80), nullable=False)
    department = db.Column(db.String(120), nullable=False)
    urgency = db.Column(db.String(40), nullable=False)
    category_confidence = db.Column(db.Float, nullable=False)
    department_confidence = db.Column(db.Float, nullable=False)
    urgency_confidence = db.Column(db.Float, nullable=False)
    complaint_status = db.Column(db.String(32), nullable=False, default="Pending")
    email_routing_status = db.Column(db.String(80), nullable=False, default="Email Prepared – Demo Only")
    email_recipient = db.Column(db.String(254), nullable=False)
    email_subject = db.Column(db.String(240), nullable=False)
    email_preview = db.Column(db.Text, nullable=False)
    photo_data = db.Column(LargeBinary, nullable=True)
    photo_mime_type = db.Column(db.String(40), nullable=True)
    consent_complaint_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    owner = db.relationship("User", back_populates="complaints")

