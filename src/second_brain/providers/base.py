"""Provider interfaces. Services depend on these, never on a vendor SDK (design rule 4)."""

from typing import Protocol, TypeVar

from pydantic import BaseModel

EMBEDDING_DIMENSION = 1024


Schema = TypeVar("Schema", bound=BaseModel)


class ProviderError(Exception):
    """A model provider failed or was unreachable. The API maps it to a 503."""


class Embedder(Protocol):
    @property
    def model(self) -> str:
        """Identifies the embedding space; stored with every chunk."""
        ...

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        """Embed all texts in one batched call, in order. Raises `ProviderError`."""
        ...

    async def embed_query(self, text: str) -> list[float]:
        """Embed a search query. Some models treat queries differently from documents.
        Raises `ProviderError`."""
        ...


class ChatModel(Protocol):
    """A chat model with one mode: it returns an instance of the given schema.

    There are no tools and no free text, so whatever a note says to the model, the most it
    can do is fill in the schema (design rule 1).
    """

    @property
    def model(self) -> str: ...

    async def structured(self, system: str, user: str, schema: type[Schema]) -> Schema:
        """Answer `user` under `system` as a `schema`. Raises `ProviderError`."""
        ...
