"""The filter query parameters shared by the list and search routes."""

from datetime import date
from typing import Annotated

from fastapi import Depends, HTTPException, Query
from pydantic import ValidationError

from second_brain.services.query_plan import QueryPlan


def query_plan(
    q: Annotated[str, Query(max_length=1000, description="Search text")] = "",
    date_from: Annotated[date | None, Query(alias="from")] = None,
    date_to: Annotated[date | None, Query(alias="to")] = None,
    tags: Annotated[list[str] | None, Query(description="Repeat; all must match")] = None,
) -> QueryPlan:
    try:
        return QueryPlan(
            search_text=q, date_from=date_from, date_to=date_to, tags=tuple(tags or ())
        )
    except ValidationError as exc:
        raise HTTPException(422, exc.errors()[0]["msg"]) from exc


Plan = Annotated[QueryPlan, Depends(query_plan)]
