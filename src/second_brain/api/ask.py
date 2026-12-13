"""The ask route. Thin: content negotiation only, the graph is in the answering service."""

import json
import logging
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse

from second_brain.auth.deps import require_owner
from second_brain.providers.base import ProviderError
from second_brain.schemas.answer import AskRequest, AskResult, Progress
from second_brain.services.answering import AnswerService

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/ask", tags=["ask"], dependencies=[Depends(require_owner)])


def get_service(request: Request) -> AnswerService:
    service: AnswerService = request.app.state.answers
    return service


def _event(name: str, data: str) -> str:
    return f"event: {name}\ndata: {data}\n\n"


async def _stream(service: AnswerService, body: AskRequest) -> AsyncIterator[str]:
    try:
        async for item in service.ask(body):
            if isinstance(item, Progress):
                yield _event("progress", item.model_dump_json())
            else:
                yield _event("result", item.model_dump_json())
    except ProviderError as exc:
        # The response has started, so the status is already 200.
        yield _event("error", json.dumps({"detail": str(exc)}))
    except Exception:
        # A cut stream would leave the client waiting with no reason. The detail stays in
        # the log: it could carry note text.
        logger.exception("ask failed while streaming")
        yield _event("error", json.dumps({"detail": "internal error"}))


@router.post(
    "",
    response_model=AskResult,
    responses={200: {"content": {"text/event-stream": {}}, "description": "JSON, or progress"}},
)
async def ask(
    body: AskRequest, service: Annotated[AnswerService, Depends(get_service)], request: Request
) -> object:
    """Answers from the notes with verified quotes. Send `Accept: text/event-stream` to get
    `progress` events followed by the `result` event; otherwise the result is one JSON body."""
    if "text/event-stream" in request.headers.get("accept", ""):
        return StreamingResponse(_stream(service, body), media_type="text/event-stream")
    try:
        result = None
        async for item in service.ask(body):
            if isinstance(item, AskResult):
                result = item
    except ProviderError as exc:
        raise HTTPException(503, str(exc)) from exc
    return result
