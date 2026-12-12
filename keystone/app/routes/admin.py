import base64
import binascii
import logging

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.auth import require_admin
from app.conversations import list_unanswered_questions
from app.documents import (
    add_document,
    delete_document,
    document_name_from_filename,
    extract_text,
    get_allowed_documents,
    list_audiences,
)
from app.ratings import list_ratings

logger = logging.getLogger("knowledge_finder")

MAX_UPLOAD_BYTES = 5 * 1024 * 1024

router = APIRouter(prefix="/api/v1/admin")


class UploadRequest(BaseModel):
    """Body of POST /api/v1/admin/documents: a txt, md or pdf file encoded in base64 and its audience."""

    file_name: str = Field(min_length=1, max_length=255)
    content_base64: str = Field(min_length=0, max_length=(MAX_UPLOAD_BYTES * 4) // 3 + 4)
    audience: str = Field(min_length=1, max_length=40)


@router.get("/documents")
def list_documents(admin_user: dict = Depends(require_admin)) -> dict:
    """List all documents (without their text) and the audiences a document can be given.

    Parameters
    ----------
    admin_user : dict
        The Knowledge admin.

    Returns
    -------
    dict
        {"documents": [{"id", "name", "audience", "num_chars"}], "audiences": [{"value", "label"}]}.
    """
    document_summaries = [
        {"id": document["id"], "name": document["name"], "audience": document["audience"],
         "num_chars": len(document["content"])}
        for document in get_allowed_documents(admin_user)
    ]
    return {"documents": document_summaries, "audiences": list_audiences()}


@router.post("/documents")
def upload_document(upload_request: UploadRequest, admin_user: dict = Depends(require_admin)) -> dict:
    """Upload a txt/md/pdf document for everyone, one department or one team.

    Parameters
    ----------
    upload_request : UploadRequest
        File name, base64 content and audience.
    admin_user : dict
        The Knowledge admin.

    Returns
    -------
    dict
        {"id", "name", "audience"}.

    Raises
    ------
    HTTPException
        400 if the file is not valid base64, its type or audience is invalid, or no text could be extracted.
    """
    try:
        file_bytes = base64.b64decode(upload_request.content_base64, validate=True)
    except (binascii.Error, ValueError) as error:
        raise HTTPException(status_code=400, detail="The file could not be read. Please upload it again.") from error
    try:
        document_text = extract_text(upload_request.file_name, file_bytes)
        document = add_document(
            document_name_from_filename(upload_request.file_name), upload_request.audience, document_text,
            admin_user["id"],
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    logger.info("Knowledge admin %s uploaded '%s' for %s.", admin_user["id"], document["name"], document["audience"])
    return dict(document)


@router.delete("/documents/{document_id}")
def remove_document(document_id: int, admin_user: dict = Depends(require_admin)) -> dict:
    """Delete a document (it is marked as deleted and never used again).

    Parameters
    ----------
    document_id : int
        Id of the document to delete.
    admin_user : dict
        The Knowledge admin.

    Returns
    -------
    dict
        {"status": "deleted"}.

    Raises
    ------
    HTTPException
        404 if the document does not exist.
    """
    if not delete_document(document_id):
        raise HTTPException(status_code=404, detail="Document not found")
    logger.info("Knowledge admin %s deleted document %d.", admin_user["id"], document_id)
    return {"status": "deleted"}


@router.get("/ratings")
def ratings_list(admin_user: dict = Depends(require_admin)) -> list[dict]:
    """List every answer rating, newest first, for the Knowledge admin ratings view.

    Parameters
    ----------
    admin_user : dict
        The Knowledge admin.

    Returns
    -------
    list of dict
        [{"id", "is_positive", "question", "answer", "asker_role", "cited_documents", "created_at",
        "is_chat_deleted"}].
    """
    return list_ratings()


@router.get("/unanswered")
def unanswered_list(admin_user: dict = Depends(require_admin)) -> list[dict]:
    """List the questions answered with "No answer found.", newest first, for the Knowledge admin (S4).

    Parameters
    ----------
    admin_user : dict
        The Knowledge admin.

    Returns
    -------
    list of dict
        [{"question", "asker_role", "created_at"}].
    """
    return list_unanswered_questions()
