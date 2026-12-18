"""Notes routes. Thin: parsing and status codes only, all logic is in the service."""

import uuid
from typing import Annotated

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
)
from fastapi.responses import JSONResponse

from second_brain.api.query import Plan
from second_brain.auth.deps import Writer, read_access
from second_brain.providers.base import ProviderError
from second_brain.schemas.notes import (
    ConflictOut,
    NoteCreate,
    NoteOut,
    NotePage,
    NoteUpdate,
    RestoreRequest,
    VersionOut,
)
from second_brain.services.importer import parse_markdown
from second_brain.services.notes import (
    InvalidNoteError,
    NoteDraft,
    NoteNotFoundError,
    NoteService,
    VersionConflictError,
)

# Each route names its scope: a write needs `notes:write` and nothing else, so a token
# that may only capture can capture without being able to read anything back.
router = APIRouter(prefix="/notes", tags=["notes"])
READS = [Depends(read_access)]


def get_service(request: Request) -> NoteService:
    service: NoteService = request.app.state.notes
    return service


Service = Annotated[NoteService, Depends(get_service)]


def handle_note_errors(request: Request, exc: Exception) -> JSONResponse:
    """Maps service errors to responses; registered on the app in `main`."""
    if isinstance(exc, NoteNotFoundError):
        return JSONResponse({"detail": str(exc)}, status_code=404)
    if isinstance(exc, InvalidNoteError):
        return JSONResponse({"detail": str(exc)}, status_code=422)
    if isinstance(exc, VersionConflictError):
        body = ConflictOut(detail=str(exc), current=NoteOut.model_validate(exc.current))
        return JSONResponse(body.model_dump(mode="json"), status_code=409)
    if isinstance(exc, ProviderError):
        detail = str(exc) if request.method == "GET" else f"{exc}; nothing was stored"
        return JSONResponse({"detail": detail}, status_code=503)
    raise exc


def _draft(body: NoteCreate) -> NoteDraft:
    return NoteDraft(body.content, body.title, body.tags, body.kind, body.url)


@router.post("", response_model=NoteOut, status_code=201)
async def create_note(
    body: NoteCreate, service: Service, owner: Writer, response: Response
) -> object:
    note, created = await service.capture(_draft(body), author=owner.author)
    if not created:
        response.status_code = 200
    return note


@router.post("/upload", response_model=NoteOut, status_code=201)
async def upload_note(
    service: Service,
    owner: Writer,
    response: Response,
    file: Annotated[UploadFile, File(description="A .md file")],
    tags: Annotated[str | None, Form(description="Comma-separated, optional")] = None,
) -> object:
    try:
        parsed = parse_markdown((await file.read()).decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise HTTPException(422, f"cannot read file: {exc}") from exc
    draft = parsed.draft
    if tags:
        extra = [t for t in tags.split(",") if t.strip()]
        draft = NoteDraft(
            draft.content, draft.title, [*(draft.tags or []), *extra], draft.kind, draft.url
        )
    note, created = await service.capture(draft, author=owner.author)
    if not created:
        response.status_code = 200
    return note


@router.get("", response_model=NotePage, dependencies=READS)
async def list_notes(
    service: Service,
    plan: Plan,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> object:
    notes, total = await service.list_notes(plan, limit=limit, offset=offset)
    return {"notes": notes, "total": total, "limit": limit, "offset": offset}


@router.get("/{note_id}", response_model=NoteOut, dependencies=READS)
async def get_note(note_id: uuid.UUID, service: Service) -> object:
    return await service.get(note_id)


@router.put("/{note_id}", response_model=NoteOut, responses={409: {"model": ConflictOut}})
async def update_note(
    note_id: uuid.UUID, body: NoteUpdate, service: Service, owner: Writer
) -> object:
    return await service.update(
        note_id, _draft(body), base_version=body.base_version, author=owner.author
    )


@router.delete("/{note_id}", status_code=204)
async def delete_note(note_id: uuid.UUID, service: Service, _: Writer) -> None:
    await service.delete(note_id)


@router.get("/{note_id}/versions", response_model=list[VersionOut], dependencies=READS)
async def list_versions(note_id: uuid.UUID, service: Service) -> object:
    return await service.versions(note_id)


@router.post("/{note_id}/restore", response_model=NoteOut)
async def restore_version(
    note_id: uuid.UUID, body: RestoreRequest, service: Service, owner: Writer
) -> object:
    return await service.restore(note_id, body.version, author=owner.author)
