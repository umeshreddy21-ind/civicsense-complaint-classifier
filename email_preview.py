"""Build a private, fictional email preview; this module has no send capability."""

from __future__ import annotations

from datetime import datetime


PREVIEW_STATUS = "Email Prepared – Demo Only"
PREVIEW_NOTICE = "This is a demonstration email preview. No actual email has been sent to the recipient."


def build_email_preview(
    *,
    complaint_id: str,
    recipient: str,
    routing_department: str,
    category: str,
    predicted_department: str,
    urgency: str,
    complaint_description: str,
    user_name: str,
    user_email: str,
    user_phone: str | None,
    district: str,
    city: str,
    area: str,
    street_address: str,
    landmark: str | None,
    category_confidence: float,
    department_confidence: float,
    urgency_confidence: float,
    submitted_at: datetime,
) -> tuple[str, str]:
    """Return a subject and body using only user-submitted values and predictions."""
    category_label = category.replace("_", " ").title()
    subject = f"New Civic Complaint – {category_label} – {complaint_id}"
    phone = user_phone.strip() if user_phone and user_phone.strip() else "Not provided"
    landmark_value = landmark.strip() if landmark and landmark.strip() else "Not provided"
    submitted = submitted_at.astimezone().strftime("%Y-%m-%d %H:%M %Z")
    body = (
        f"To: {recipient}\n"
        f"Subject: {subject}\n\n"
        f"Dear {routing_department} Department,\n\n"
        "A complaint has been prepared for review through the CivicSense demonstration. "
        "No email has been sent and no department has received this information.\n\n"
        "USER DETAILS:\n"
        f"- Name: {user_name}\n"
        f"- Email: {user_email}\n"
        f"- Phone: {phone}\n\n"
        "COMPLAINT DETAILS:\n"
        f"- Complaint ID: {complaint_id}\n"
        f"- Category: {category_label}\n"
        f"- AI-predicted department: {predicted_department}\n"
        f"- Demo routing department: {routing_department}\n"
        f"- Urgency: {urgency}\n"
        f"- Submission date: {submitted}\n"
        f"- Calibrated category confidence: {category_confidence * 100:.1f}%\n"
        f"- Calibrated department confidence: {department_confidence * 100:.1f}%\n"
        f"- Calibrated urgency confidence: {urgency_confidence * 100:.1f}%\n\n"
        "PROBLEM LOCATION:\n"
        f"- District: {district}\n"
        f"- City or town: {city}\n"
        f"- Area or locality: {area}\n"
        f"- Street or address: {street_address}\n"
        f"- Nearby landmark: {landmark_value}\n\n"
        "PROBLEM DESCRIPTION (as supplied):\n"
        f"{complaint_description}\n\n"
        "REVIEW REQUEST:\n"
        "Please review the reported issue at the location above and assess whether any "
        "appropriate action is needed. No additional impact, damage, or injury has been "
        "assumed beyond the information supplied by the user.\n\n"
        "Regards,\n"
        "CivicSense\n"
        "AI-Based Civic Complaint Classification\n\n"
        "Automated Complaint Notification – Demo Only\n"
        "No email has been sent."
    )
    return subject, body

