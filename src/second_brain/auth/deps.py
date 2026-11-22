"""The single place that decides who may call a route (design rule 6).

Every router except health depends on `require_owner`. Until step 7 it lets every request
through, so nothing here may be exposed to a network before then. Step 7 replaces the body
with session, API-token and OAuth checks and sets `author` to the caller (the owner, or an
MCP client name); no route changes.
"""

from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends


@dataclass(frozen=True)
class Principal:
    author: str


async def require_owner() -> Principal:
    return Principal(author="owner")


Owner = Annotated[Principal, Depends(require_owner)]
