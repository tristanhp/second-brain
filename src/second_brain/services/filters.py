"""The filters of a query plan as SQL, shared by retrieval and the notes list.

One definition, so every search mode and the list agree on what "last week" includes.
The fragments are constants and every value is a bound parameter.
"""

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from second_brain.services.query_plan import QueryPlan

# The question's words, stemmed as the index is, joined with OR: under AND semantics a
# natural-language question matches nothing. Lexemes are quoted so none is read as syntax.
OR_TSQUERY = r"""
    (SELECT string_agg(
                '''' || replace(replace(lexeme, '\', '\\'), '''', '''''') || '''', ' | '
            )::tsquery
       FROM unnest(to_tsvector('english', :search_text)))
"""


def note_filters(plan: QueryPlan, timezone: ZoneInfo) -> tuple[str, dict[str, object]]:
    """Conditions on the `notes` table, always excluding deleted notes.

    A date range covers whole days in the owner's time zone, both ends included, and
    matches a note that was created or updated inside it. A note must carry every tag.
    """
    conditions = ["notes.deleted_at IS NULL"]
    params: dict[str, object] = {}
    bounds: list[str] = []
    if plan.date_from:
        bounds.append("{column} >= :range_start")
        params["range_start"] = _midnight(plan.date_from, timezone)
    if plan.date_to:
        bounds.append("{column} < :range_end")
        params["range_end"] = _midnight(plan.date_to + timedelta(days=1), timezone)
    if bounds:
        either = " OR ".join(
            "(" + " AND ".join(b.format(column=column) for b in bounds) + ")"
            for column in ("notes.created_at", "notes.updated_at")
        )
        conditions.append(f"({either})")
    if plan.tags:
        conditions.append("notes.tags @> CAST(:tags AS text[])")
        params["tags"] = list(plan.tags)
    return " AND ".join(conditions), params


def _midnight(day: date, timezone: ZoneInfo) -> datetime:
    return datetime.combine(day, time.min, tzinfo=timezone)
