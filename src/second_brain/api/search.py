"""Search route. Thin: parsing only, all logic is in the retrieval service."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BeforeValidator

from second_brain.api.query import Plan
from second_brain.auth.deps import require_owner
from second_brain.schemas.search import HitOut, SearchOut
from second_brain.services.retrieval import DEFAULT_K, Mode, SearchService

router = APIRouter(prefix="/search", tags=["search"], dependencies=[Depends(require_owner)])


def get_service(request: Request) -> SearchService:
    service: SearchService = request.app.state.search
    return service


def _unescape_plus(value: object) -> object:
    # An unencoded "+" in a query string arrives as a space.
    return value.replace(" ", "+") if isinstance(value, str) else value


@router.get("", response_model=SearchOut)
async def search(
    plan: Plan,
    service: Annotated[SearchService, Depends(get_service)],
    mode: Annotated[Mode, BeforeValidator(_unescape_plus), Query()] = Mode.HYBRID_RERANK,
    k: Annotated[int, Query(ge=1, le=50)] = DEFAULT_K,
) -> object:
    if not plan.search_text:
        raise HTTPException(422, "q is required; use GET /notes to list by filters alone")
    hits = await service.search(plan, mode, k)
    return SearchOut(mode=mode, hits=[HitOut.from_hit(hit) for hit in hits])
