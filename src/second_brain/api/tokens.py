"""API token management. Needs the owner's session: a token cannot mint or revoke tokens."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request

from second_brain.auth.deps import require_session
from second_brain.auth.tokens import TokenError, TokenService
from second_brain.schemas.auth import TokenCreate, TokenCreated, TokenOut

router = APIRouter(prefix="/tokens", tags=["tokens"], dependencies=[Depends(require_session)])


def get_service(request: Request) -> TokenService:
    service: TokenService = request.app.state.tokens
    return service


Service = Annotated[TokenService, Depends(get_service)]


@router.post("", response_model=TokenCreated, status_code=201)
async def create_token(body: TokenCreate, service: Service) -> object:
    expires = (
        datetime.now(UTC) + timedelta(days=body.expires_in_days) if body.expires_in_days else None
    )
    try:
        raw, record = await service.create(body.name, body.scopes, expires)
    except TokenError as exc:
        raise HTTPException(422, str(exc)) from exc
    return TokenCreated.model_validate(
        {**TokenOut.model_validate(record).model_dump(), "token": raw}
    )


@router.get("", response_model=list[TokenOut])
async def list_tokens(service: Service) -> object:
    return await service.list_tokens()


@router.delete("/{token_id}", status_code=204)
async def revoke_token(token_id: uuid.UUID, service: Service) -> None:
    if not await service.revoke(token_id=token_id):
        raise HTTPException(404, "No live token with that id")
