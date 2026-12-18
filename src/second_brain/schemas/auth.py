"""Request and response bodies for login and API tokens."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, SecretStr

from second_brain.auth.tokens import READ


class LoginRequest(BaseModel):
    password: SecretStr


class WhoAmI(BaseModel):
    author: str
    scopes: list[str]
    via: Literal["session", "token"]


class TokenCreate(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    scopes: list[str] = Field(default=[READ], description="notes:read and/or notes:write")
    expires_in_days: int | None = Field(default=None, ge=1, le=3650)


class TokenOut(BaseModel):
    id: uuid.UUID
    name: str
    prefix: str
    scopes: list[str]
    created_at: datetime
    expires_at: datetime | None
    last_used_at: datetime | None
    revoked_at: datetime | None

    model_config = {"from_attributes": True}


class TokenCreated(TokenOut):
    token: str = Field(
        description="The token itself. It is shown once and cannot be fetched again."
    )


class GrantOut(BaseModel):
    """What the owner approved for an app, such as a Claude connector."""

    id: uuid.UUID
    client_name: str = Field(description="What the app calls itself; not verified")
    scopes: list[str]
    created_at: datetime
    last_used_at: datetime | None
    revoked_at: datetime | None

    model_config = {"from_attributes": True}
