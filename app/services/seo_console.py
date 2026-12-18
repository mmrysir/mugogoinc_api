"""Pure SEO Console scoring, status and recommendation helpers.

No database or external API calls live here, which keeps the scoring rules
deterministic and easy to unit-test.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Iterable, Optional, Sequence

from app.models.seo_console import SeoPlaybookItem, SeoPlaybookPillar

HEALTHY_MIN = 80
NEEDS_REVIEW_MIN = 50


def current_cycle_label(now: Optional[datetime] = None) -> str:
    now = now or datetime.now(timezone.utc)
    quarter = (now.month - 1) // 3 + 1
    return f"{now.year}-Q{quarter}"


def status_for_score(score: int) -> str:
    if score >= HEALTHY_MIN:
        return "Healthy"
    if score >= NEEDS_REVIEW_MIN:
        return "Needs Review"
    return "Action Required"


def valid_item_ids(items: Iterable[SeoPlaybookItem]) -> set[str]:
    return {item.id for item in items}


def filter_checked_ids(
    items: Sequence[SeoPlaybookItem], checked_item_ids: Iterable[str]
) -> list[str]:
    """Keep only IDs belonging to the pillar, deduplicated, preserving order."""
    valid = valid_item_ids(items)
    seen: set[str] = set()
    filtered: list[str] = []
    for item_id in checked_item_ids or []:
        if not isinstance(item_id, str):
            continue
        if item_id in valid and item_id not in seen:
            seen.add(item_id)
            filtered.append(item_id)
    return filtered


def filter_notes(
    items: Sequence[SeoPlaybookItem], notes: dict | None
) -> dict[str, str]:
    valid = valid_item_ids(items)
    if not isinstance(notes, dict):
        return {}
    return {
        str(key): str(value)
        for key, value in notes.items()
        if key in valid
    }


def score_for_items(
    items: Sequence[SeoPlaybookItem], checked_item_ids: Iterable[str]
) -> int:
    checked = set(filter_checked_ids(items, checked_item_ids))
    total = sum(int(item.weight) for item in items if item.id in checked)
    # Defensive clamp: a pillar's weights are validated to sum to 100, but a
    # legacy/manual row must still never produce an out-of-band score.
    return max(0, min(100, total))


def build_recommendation(
    pillar: SeoPlaybookPillar,
    items: Sequence[SeoPlaybookItem],
    checked_item_ids: Iterable[str],
    notes: dict | None,
    cycle_label: str,
) -> str:
    """Build a ready-to-copy plain-text client summary for a pillar run."""
    ordered = sorted(items, key=lambda item: (item.sort_order, item.label))
    checked = set(filter_checked_ids(ordered, checked_item_ids))
    score = score_for_items(ordered, checked)
    status = status_for_score(score)

    completed = [item for item in ordered if item.id in checked]
    remaining = [item for item in ordered if item.id not in checked]
    clean_notes = filter_notes(ordered, notes)

    lines: list[str] = [
        f"{pillar.title} — {cycle_label}",
        f"Status: {status} ({score}/100)",
    ]

    if completed:
        lines.append("")
        lines.append("Completed:")
        for item in completed:
            lines.append(
                f"• {item.label}: {item.client_recommendation_template}"
            )

    if remaining:
        lines.append("")
        lines.append("Next steps:")
        for item in remaining:
            lines.append(f"• {item.label}")

    noted = [item for item in completed if clean_notes.get(item.id, "").strip()]
    if noted:
        lines.append("")
        lines.append("Evidence notes:")
        for item in noted:
            lines.append(f"• {item.label}: {clean_notes[item.id].strip()}")

    return "\n".join(lines)


__all__ = [
    "current_cycle_label",
    "status_for_score",
    "valid_item_ids",
    "filter_checked_ids",
    "filter_notes",
    "score_for_items",
    "build_recommendation",
]
