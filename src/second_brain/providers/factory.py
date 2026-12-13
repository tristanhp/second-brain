"""Builds the configured providers. The one place that chooses between real and fake."""

from second_brain.config import ChatKind, EmbedderKind, Settings
from second_brain.providers.base import ChatModel, Embedder, ProviderError, Schema
from second_brain.providers.fake import FakeChat, FakeEmbedder
from second_brain.providers.mistral import MistralChat, MistralEmbedder


class UnconfiguredEmbedder:
    """Stands in when no key is set, so the app still starts (health, docs, reads) and a
    capture fails with a clear 503 instead of the process refusing to boot."""

    model = "unconfigured"

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        raise ProviderError("MISTRAL_API_KEY is not set (or set EMBEDDER=fake for local use)")

    async def embed_query(self, text: str) -> list[float]:
        return (await self.embed_documents([text]))[0]


class UnconfiguredChat:
    """The chat counterpart of `UnconfiguredEmbedder`."""

    model = "unconfigured"

    async def structured(self, system: str, user: str, schema: type[Schema]) -> Schema:
        raise ProviderError("MISTRAL_API_KEY is not set (or set CHAT=fake for local use)")


def _key(settings: Settings) -> str | None:
    # Compose passes an unset key through as an empty string.
    if settings.mistral_api_key is None:
        return None
    return settings.mistral_api_key.get_secret_value() or None


def build_chat(settings: Settings) -> ChatModel:
    if settings.chat is ChatKind.FAKE:
        return FakeChat()
    key = _key(settings)
    return MistralChat(key, settings.chat_model) if key else UnconfiguredChat()


def build_embedder(settings: Settings) -> Embedder:
    if settings.embedder is EmbedderKind.FAKE:
        return FakeEmbedder()
    # Compose passes an unset key through as an empty string.
    if settings.mistral_api_key is None or not settings.mistral_api_key.get_secret_value():
        return UnconfiguredEmbedder()
    return MistralEmbedder(settings.mistral_api_key.get_secret_value(), settings.embedding_model)
