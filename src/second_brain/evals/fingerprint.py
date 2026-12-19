"""What a live run depends on, hashed by part.

CI cannot call the model, so it checks that the committed live results were made with the
code, settings, notes and questions it has in front of it. Source files are hashed by their
syntax tree: comments and formatting do not make a run stale.
"""

import ast
import hashlib
import json
from pathlib import Path

from second_brain.config import Settings
from second_brain.evals.workspace import Workspace

# Every file that shapes a prompt, what is retrieved for it, or how a reply is judged.
# Chunking, titles and the notes themselves are covered by the digest of the index.
_SOURCES = (
    "providers/mistral.py",
    "schemas/answer.py",
    "services/answering.py",
    "services/filters.py",
    "services/query_plan.py",
    "services/rerank.py",
    "services/retrieval.py",
)
_PACKAGE = Path(__file__).resolve().parent.parent


def source_digest(source: str) -> str:
    return _sha(ast.dump(ast.parse(source)))


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


async def fingerprint(settings: Settings, workspace: Workspace) -> dict[str, str]:
    """Call it on the titled index, which is what the live run answers from."""
    values = [
        settings.chat_model,
        settings.embedding_model,
        settings.reranker_model_sha256,
        settings.relevance_floor,
    ]
    parts = {
        name: source_digest((_PACKAGE / name).read_text(encoding="utf-8")) for name in _SOURCES
    }
    parts["model settings"] = _sha(json.dumps(values))
    parts["indexed notes"] = (await workspace.index_digest())[:16]
    parts["golden set"] = _sha(workspace.golden.model_dump_json())
    return parts
