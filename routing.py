"""Fictional department routing. No mail is sent from CivicSense."""

from __future__ import annotations

import re
from typing import Mapping, Sequence


DEPARTMENT_EMAILS = {
    "Water Supply": "water@civicsense.example",
    "Sanitation": "sanitation@civicsense.example",
    "Roads": "roads@civicsense.example",
    "Electricity": "electricity@civicsense.example",
    "Street Lighting": "streetlights@civicsense.example",
    "Public Transport": "transport@civicsense.example",
    "Drainage": "drainage@civicsense.example",
    "Irrigation": "irrigation@civicsense.example",
    "Pollution Control": "pollution@civicsense.example",
    "General Complaints": "support@civicsense.example",
}

# The model's existing labels remain authoritative. Irrigation and pollution are
# mapped for future model versions, but cannot be emitted unless a model exposes
# those labels as supported categories.
CATEGORY_TO_DEPARTMENT = {
    "water_supply": "Water Supply",
    "sanitation": "Sanitation",
    "roads": "Roads",
    "electricity": "Electricity",
    "street_lighting": "Street Lighting",
    "transport": "Public Transport",
    "drainage": "Drainage",
    "irrigation": "Irrigation",
    "pollution": "Pollution Control",
    "certificates": "General Complaints",
    "public_health": "General Complaints",
    "welfare": "General Complaints",
}


def normalize_category(value: str) -> str:
    value = re.sub(r"[^a-z0-9]+", "_", str(value).strip().casefold()).strip("_")
    aliases = {
        "water": "water_supply",
        "water_supply": "water_supply",
        "garbage": "sanitation",
        "streetlight": "street_lighting",
        "streetlights": "street_lighting",
        "street_lights": "street_lighting",
        "public_transport": "transport",
        "buses": "transport",
        "pollution_control": "pollution",
    }
    return aliases.get(value, value)


def route_for_category(
    category: str,
    supported_labels: Sequence[str],
    category_map: Mapping[str, str] | None = None,
    department_emails: Mapping[str, str] | None = None,
) -> dict | None:
    """Return a fictional route only for a category the model actually supports."""
    normalized = normalize_category(category)
    supported = {normalize_category(label) for label in supported_labels}
    if not normalized or normalized not in supported:
        return None

    mappings = CATEGORY_TO_DEPARTMENT if category_map is None else category_map
    emails = DEPARTMENT_EMAILS if department_emails is None else department_emails
    department = mappings.get(normalized, "General Complaints")
    recipient = emails.get(department)
    if not recipient or not recipient.endswith(".example"):
        return None
    return {"category": normalized, "department": department, "recipient": recipient}

