"""
Google Docs MCP tools.

Three generic tools wrap the Docs v1 API:
  - docs_get              — documents.get → the full document resource
  - docs_batch_update     — documents.batchUpdate passthrough for arbitrary edits
  - docs_replace_all_text — batched replaceAllText with per-item occurrence counts

All three ride on the Drive scopes the server already requests (the Docs API
accepts https://www.googleapis.com/auth/drive for writes and drive.readonly for
documents.get, per the docs v1 discovery document), so enabling this module
changes nothing about the OAuth consent surface and existing tokens keep
working. The Docs API itself must be enabled in the user's Cloud project.
"""

import logging
from typing import Optional

from mcp.types import ToolAnnotations

from auth.service_decorator import require_google_service
from core.utils import handle_http_errors
from core.server import server

logger = logging.getLogger(__name__)


@server.tool(
    title="Get Google Doc",
    annotations=ToolAnnotations(
        readOnlyHint=True,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=True,
    ),
)
@handle_http_errors("docs_get", is_read_only=True, service_type="docs")
@require_google_service("docs", "drive_read")
async def docs_get(
    service,
    user_google_email: str,
    documentId: str,
    fields: Optional[str] = None,
    includeTabsContent: bool = False,
) -> dict:
    """
    Read a Google Doc's content and structure (documents.get).

    The returned resource's `body.content` elements carry startIndex/endIndex
    for every paragraph and text run — use them to compute the index arguments
    that docs_batch_update requests need, and to verify an edit landed.

    Args:
        documentId (str): Target document id.
        fields (str): Optional partial-response field mask (e.g.
            `title,body(content(startIndex,endIndex,paragraph))`) to keep large
            documents readable.
        includeTabsContent (bool): Set True for documents with multiple tabs —
            the default response only carries the first tab's content in
            `body`, while `tabs[]` holds the rest. Note docs_replace_all_text
            applies across ALL tabs regardless.

    Returns:
        dict: The (masked) document resource, including `title`, `documentId`,
              and `body.content` (plus `tabs` when includeTabsContent is True).
    """
    logger.info(
        f"[docs_get] Email: '{user_google_email}', "
        f"documentId='{documentId}', fields={fields!r}, "
        f"includeTabsContent={includeTabsContent}"
    )
    req = service.documents().get(
        documentId=documentId, fields=fields, includeTabsContent=includeTabsContent
    )
    return req.execute()


@server.tool(
    title="Batch Update Google Doc",
    annotations=ToolAnnotations(
        readOnlyHint=False,
        destructiveHint=False,
        idempotentHint=False,
        openWorldHint=True,
    ),
)
@handle_http_errors("docs_batch_update", service_type="docs")
@require_google_service("docs", "drive")
async def docs_batch_update(
    service,
    user_google_email: str,
    documentId: str,
    requests: list,
    writeControl: Optional[dict] = None,
) -> dict:
    """
    Apply a batch of edit requests to a Google Doc (documents.batchUpdate).

    Accepts any Docs API request type (insertText, deleteContentRange,
    updateTextStyle, insertTable, insertInlineImage, ...). Indexes shift as
    earlier requests in the batch insert or delete content, so order edits from
    the END of the document toward the start, or send one request per call.
    Get current indexes from docs_get first. Pass `writeControl` with the
    revision id from docs_get to fail fast if the document changed since —
    otherwise stale indexes edit the wrong ranges silently.

    Args:
        documentId (str): Target document id.
        requests (list): The batchUpdate `requests` array (list of request dicts).
        writeControl (dict): Optional {"requiredRevisionId": "..."}.

    Returns:
        dict: {documentId, replies, writeControl} — one reply per request, in
              order.
    """
    logger.info(
        f"[docs_batch_update] Email: '{user_google_email}', "
        f"documentId='{documentId}', {len(requests)} requests"
    )
    body = {"requests": requests}
    if writeControl:
        body["writeControl"] = writeControl
    resp = service.documents().batchUpdate(documentId=documentId, body=body).execute()
    return {
        "documentId": resp.get("documentId", documentId),
        "replies": resp.get("replies", []),
        "writeControl": resp.get("writeControl", {}),
    }


@server.tool(
    title="Replace All Text in Google Doc",
    annotations=ToolAnnotations(
        readOnlyHint=False,
        destructiveHint=False,
        idempotentHint=False,
        openWorldHint=True,
    ),
)
@handle_http_errors("docs_replace_all_text", service_type="docs")
@require_google_service("docs", "drive")
async def docs_replace_all_text(
    service,
    user_google_email: str,
    documentId: str,
    replacements: list,
    matchCase: bool = True,
) -> dict:
    """
    Find-and-replace text across a Google Doc (documents.batchUpdate with one
    replaceAllText request per item). Preserves surrounding formatting, so it
    is the safest way to fill placeholders in a template document.

    Args:
        documentId (str): Target document id.
        replacements (list): List of {"find": str, "replace": str} dicts. Each
            may override the default case behavior with its own "matchCase".
        matchCase (bool): Default case-sensitivity for items that don't set
            their own. Defaults to True.

    Returns:
        dict: {documentId, results:[{find, replace, occurrencesChanged}]} —
              an item with occurrencesChanged 0 means its `find` text was not
              in the document; verify with docs_get if that is unexpected.
    """
    logger.info(
        f"[docs_replace_all_text] Email: '{user_google_email}', "
        f"documentId='{documentId}', {len(replacements)} replacements"
    )
    requests = [
        {
            "replaceAllText": {
                "containsText": {
                    "text": item["find"],
                    "matchCase": bool(item.get("matchCase", matchCase)),
                },
                "replaceText": item.get("replace", ""),
            }
        }
        for item in replacements
    ]
    resp = (
        service.documents()
        .batchUpdate(documentId=documentId, body={"requests": requests})
        .execute()
    )
    replies = resp.get("replies", [])
    results = []
    for i, item in enumerate(replacements):
        reply = replies[i] if i < len(replies) else {}
        results.append(
            {
                "find": item["find"],
                "replace": item.get("replace", ""),
                "occurrencesChanged": (reply.get("replaceAllText") or {}).get(
                    "occurrencesChanged", 0
                ),
            }
        )
    return {"documentId": resp.get("documentId", documentId), "results": results}
