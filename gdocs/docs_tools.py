"""
Google Docs MCP tools.

Added 2026-08-20: Garrett asked for Docs write access so the pipeline can
produce narrative documents alongside the QBR workbook and deck. The connector
previously carried Drive, Sheets and Slides scopes only, so any Docs step failed
with a scope error that read like a permissions bug rather than a missing
capability.

Three tools, mirroring the Sheets/Slides pattern:
  - documents_create        create a doc (optionally in a Drive folder)
  - documents_batch_update  run a documents.batchUpdate (insert/replace/style)
  - documents_get           read the document back for verification

Writes are verified by the caller reading the document back; documents_get is
here so a run can prove what it wrote rather than trusting the API's 200.
"""

import logging
from typing import Optional

from mcp.types import ToolAnnotations

from auth.service_decorator import require_google_service
from core.utils import handle_http_errors
from core.server import server

logger = logging.getLogger(__name__)


@server.tool(
    title="Documents Create",
    annotations=ToolAnnotations(
        readOnlyHint=False,
        destructiveHint=False,
        idempotentHint=False,
        openWorldHint=True,
    ),
)
@handle_http_errors("documents_create", service_type="docs")
@require_google_service("docs", "docs")
async def documents_create(
    service,
    user_google_email: str,
    title: str,
) -> dict:
    """
    Create a new Google Doc.

    The Docs API cannot create a file directly inside a folder, so this returns
    the new documentId and the caller moves it with the Drive tools if it needs
    to live somewhere specific. Returning the id rather than a link keeps the
    caller honest: a link is not proof the document exists.

    Args:
        title (str): Document title.

    Returns:
        dict: {documentId, title, link}.
    """
    logger.info(f"[documents_create] Email: '{user_google_email}', title='{title}'")
    doc = service.documents().create(body={"title": title}).execute()
    did = doc.get("documentId")
    return {
        "documentId": did,
        "title": doc.get("title", title),
        "link": f"https://docs.google.com/document/d/{did}/edit",
    }


@server.tool(
    title="Documents Batch Update",
    annotations=ToolAnnotations(
        readOnlyHint=False,
        destructiveHint=False,
        idempotentHint=False,
        openWorldHint=True,
    ),
)
@handle_http_errors("documents_batch_update", service_type="docs")
@require_google_service("docs", "docs")
async def documents_batch_update(
    service,
    user_google_email: str,
    documentId: str,
    requests: list,
    writeControl: Optional[dict] = None,
) -> dict:
    """
    Apply a batch of update requests to a Google Doc (documents.batchUpdate).

    Docs batchUpdate applies requests IN ORDER against shifting indices, so a
    multi-insert payload must be built back-to-front or every index after the
    first insert is wrong. That is the caller's job; this tool makes the
    authenticated call and returns the replies so the caller can check them.

    Args:
        documentId (str): Target document id.
        requests (list): batchUpdate `requests` array.
        writeControl (dict): Optional {"requiredRevisionId": ...} to avoid
            clobbering a concurrent human edit.

    Returns:
        dict: {documentId, replies, writeControl}.
    """
    body: dict = {"requests": requests}
    if writeControl:
        body["writeControl"] = writeControl

    logger.info(
        f"[documents_batch_update] Email: '{user_google_email}', "
        f"documentId='{documentId}', {len(requests)} requests"
    )
    resp = (
        service.documents()
        .batchUpdate(documentId=documentId, body=body)
        .execute()
    )
    return {
        "documentId": resp.get("documentId", documentId),
        "replies": resp.get("replies", []),
        "writeControl": resp.get("writeControl"),
    }


@server.tool(
    title="Documents Get",
    annotations=ToolAnnotations(
        readOnlyHint=True,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=True,
    ),
)
@handle_http_errors("documents_get", service_type="docs")
@require_google_service("docs", "docs_read")
async def documents_get(
    service,
    user_google_email: str,
    documentId: str,
    include_text: bool = True,
) -> dict:
    """
    Read a Google Doc back (documents.get).

    Use after a write to verify what actually landed. `include_text` flattens
    the body to plain text so a caller can assert on content without walking
    the structural elements itself.

    Args:
        documentId (str): Document id.
        include_text (bool): Also return the flattened body text.

    Returns:
        dict: {documentId, title, revisionId, text?}.
    """
    logger.info(f"[documents_get] Email: '{user_google_email}', documentId='{documentId}'")
    doc = service.documents().get(documentId=documentId).execute()
    out = {
        "documentId": doc.get("documentId", documentId),
        "title": doc.get("title"),
        "revisionId": doc.get("revisionId"),
    }
    if include_text:
        chunks = []
        for el in doc.get("body", {}).get("content", []):
            for pe in el.get("paragraph", {}).get("elements", []):
                t = pe.get("textRun", {}).get("content")
                if t:
                    chunks.append(t)
        out["text"] = "".join(chunks)
    return out
