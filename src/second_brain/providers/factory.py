"""Builds the configured providers. The one place that chooses between real and fake."""

from second_brain.config import EmbedderKind, Settings
from second_brain.providers.base import Embedder, ProviderError
from second_brain.providers.fake import FakeEmbedder
from second_brain.providers.mistral import MistralEmbedder


class UnconfiguredEmbedder:
    """Stands in when no key is set, so the app still starts (health, docs, reads) and a
    capture fails with a clear 503 instead of the process refusing to boot."""

    model = "unconfigured"

    async def embed(self, texts: list[str]) -> list[list[float]]:
        raise ProviderError("MISTRAL_API_KEY is not set (or set EMBEDDER=fake for local use)")


def build_embedder(settings: Settings) -> Embedder:
    if settings.embedder is EmbedderKind.FAKE:
        return FakeEmbedder()
    if settings.mistral_api_key is None:
        return UnconfiguredEmbedder()
    return MistralEmbedder(settings.mistral_api_key.get_secret_value(), settings.embedding_model)
