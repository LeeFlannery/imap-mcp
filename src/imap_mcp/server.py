"""Unified read-only email MCP server. Reads across all configured IMAP
mailboxes and exposes list/get/search tools to an MCP client."""

from __future__ import annotations

import datetime as dt
import imaplib
import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from importlib.metadata import version
from pathlib import Path

from imap_tools.errors import ImapToolsError
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from . import accounts as acct
from . import audit, imap

DEFAULT_ATTACHMENT_MAX_MB = 25

# Rows per account a list or search may return. A larger limit is capped and a
# limit below 1 becomes 1, quietly: a negative limit used to fetch almost every
# message in the folder, and a huge one every message.
MAX_LIMIT = 200

# The version lives only in pyproject.toml; read it from the installed package.
mcp = MCPServer("imap-mcp", version=version("imap-mcp"))


# Failures the caller can act on: bad arguments, unknown or disabled accounts,
# missing config or credentials, and mail server errors. The SDK shows a
# client only the text of a ToolError; any other exception reaches it as a
# bare "Error executing tool <name>", so these are re-raised as ToolError.
# Anything else is a bug and stays a crash, its text kept in the server log.
_USER_ERRORS = (ValueError, LookupError, OSError, RuntimeError, imaplib.IMAP4.error, ImapToolsError)


def _describe(e: Exception) -> str:
    # str() of a KeyError quotes its message; show the message as written.
    msg = e.args[0] if isinstance(e, KeyError) and len(e.args) == 1 else e
    return f"{type(e).__name__}: {msg}"


@contextmanager
def _shown_to_client() -> Iterator[None]:
    """Re-raise a failure from _USER_ERRORS as a ToolError the client can read."""
    try:
        yield
    except _USER_ERRORS as e:
        raise ToolError(_describe(e)) from e


def _audited[T](tool: str, args: dict, call: Callable[[], T]) -> T:
    """Run a tool body and write its audit line, also when it raises."""
    with _shown_to_client():
        try:
            result = call()
        except Exception as e:
            audit.record(tool, args, {"error": f"{type(e).__name__}: {e}"})
            raise
    audit.record(tool, args, result)
    return result


def _clamp_limit(limit: int) -> int:
    return min(max(int(limit), 1), MAX_LIMIT)


def _parse_since(since: str | None) -> dt.date | None:
    if not since:
        return None
    return dt.date.fromisoformat(since)  # raises ValueError on bad input


def _enabled(account: str) -> acct.Account:
    """The named account, refusing disabled ones."""
    a = acct.get_account(account)
    if not a.enabled:
        raise PermissionError(f"account {account!r} is disabled")
    return a


def _targets(account: str | None) -> list[acct.Account]:
    if account:
        a = acct.get_account(account)
        return [a] if a.enabled else []
    return acct.enabled_accounts()


@mcp.tool()
def list_accounts() -> list[dict]:
    """List configured mail accounts and whether each is reachable right now.

    Performs a live IMAP login per enabled account. Returns status so the caller
    knows which mailboxes are queryable.
    """
    with _shown_to_client():
        accounts = acct.all_accounts()
    out = []
    for a in accounts:
        entry = {"account": a.key, "label": a.label, "email": a.email, "enabled": a.enabled}
        if not a.enabled:
            entry["status"] = "disabled"
        elif not a.password():
            entry["status"] = "no-credential"
        else:
            try:
                with imap.open_box(a):
                    entry["status"] = "ok"
            except Exception as e:  # noqa: BLE001 -- report, don't crash
                entry["status"] = f"unreachable: {type(e).__name__}"
        out.append(entry)
    return out


@mcp.tool()
def list_folders(account: str) -> list[str]:
    """List the selectable folders of one account (INBOX, Sent, Archive, ...).

    Use the names as `folder` in list_emails, search_emails, and get_email.
    """
    return _audited(
        "list_folders", {"account": account}, lambda: imap.list_folders(_enabled(account))
    )


@mcp.tool()
def list_emails(
    account: str | None = None,
    folder: str = "INBOX",
    since: str | None = None,
    unread_only: bool = False,
    limit: int = 25,
) -> list[dict]:
    """List recent emails in one folder, newest first.

    account: account key (see list_accounts). Omit to merge ALL enabled accounts.
    folder: folder name (see list_folders), default INBOX.
    since: ISO date (YYYY-MM-DD) lower bound, optional.
    unread_only: only unseen messages.
    limit: max rows (per account when merging), 1 to 200; larger values are capped.

    Rows include has_attachments (true/false, or null when unknown) and
    attachments [{index, filename, content_type, encoded_size}]; pass index to
    save_attachment with the row's id and folder. attachments_truncated is true
    when more than 20 were found.
    """

    limit = _clamp_limit(limit)

    def run() -> list[dict]:
        imap.check_text("folder", folder)
        since_d = _parse_since(since)
        rows: list[dict] = []
        for a in _targets(account):
            try:
                rows.extend(
                    imap.fetch_rows(
                        a, folder=folder, since=since_d, unread_only=unread_only, limit=limit
                    )
                )
            except Exception as e:  # noqa: BLE001 -- per-account fail-safe
                rows.append({"account": a.key, "error": f"{type(e).__name__}: {e}"})
        rows.sort(key=imap.date_key, reverse=True)
        return rows

    args = {"account": account, "folder": folder, "since": since, "unread_only": unread_only}
    return _audited("list_emails", args | {"limit": limit}, run)


@mcp.tool()
def search_emails(
    query: str,
    account: str | None = None,
    folder: str | None = None,
    since: str | None = None,
    limit: int = 25,
) -> list[dict]:
    """Search emails across from/subject/body text, newest first.

    query: free text; matched against sender, subject, and body (IMAP OR).
    account: omit to search ALL enabled accounts.
    folder: folder name (see list_folders). Omit to search ALL folders.
    since: ISO date (YYYY-MM-DD) lower bound, optional.
    limit: max rows (per account when merging), 1 to 200; larger values are capped.

    Rows include has_attachments (true/false, or null when unknown) and
    attachments [{index, filename, content_type, encoded_size}]; pass index to
    save_attachment with the row's id and folder. attachments_truncated is true
    when more than 20 were found.
    """

    limit = _clamp_limit(limit)

    def run() -> list[dict]:
        # Checked once up front, so a bad value fails the call instead of
        # turning into one error row per account.
        imap.check_text("query", query)
        imap.check_text("folder", folder)
        since_d = _parse_since(since)
        rows: list[dict] = []
        for a in _targets(account):
            try:
                rows.extend(
                    imap.fetch_rows(a, folder=folder, query=query, since=since_d, limit=limit)
                )
            except Exception as e:  # noqa: BLE001
                rows.append({"account": a.key, "error": f"{type(e).__name__}: {e}"})
        rows.sort(key=imap.date_key, reverse=True)
        return rows

    args = {"query": query, "account": account, "folder": folder, "since": since}
    return _audited("search_emails", args | {"limit": limit}, run)


@mcp.tool()
def get_email(account: str, id: str, folder: str) -> dict:
    """Fetch one full email (plain-text body preferred) by account, folder and id.

    Pass the id AND folder from the same list_emails/search_emails row: IMAP
    UIDs are per folder, so an id from one folder means a different message in
    another. Reading does not mark the message as read.
    """

    def run() -> dict:
        a = _enabled(account)
        imap.check_uid(id)
        imap.check_text("folder", folder)
        msg = imap.fetch_one(a, id, folder)
        if msg is None:
            return {
                "account": account,
                "folder": folder,
                "id": id,
                "error": f"not found in {folder}",
            }
        return msg

    return _audited("get_email", {"account": account, "id": id, "folder": folder}, run)


def _attachment_limit() -> int:
    """Largest attachment save_attachment writes, in bytes (IMAP_MCP_ATTACHMENT_MAX_MB)."""
    raw = os.environ.get("IMAP_MCP_ATTACHMENT_MAX_MB") or str(DEFAULT_ATTACHMENT_MAX_MB)
    mb = float(raw)  # raises ValueError on bad input
    if mb <= 0:
        raise ValueError(f"IMAP_MCP_ATTACHMENT_MAX_MB must be positive, got {raw!r}")
    return int(mb * 1024 * 1024)


@mcp.tool()
def save_attachment(account: str, id: str, index: int, folder: str) -> dict:
    """Save one attachment of an email to the local attachment directory.

    Pass the id AND folder from the same list_emails/search_emails row (IMAP
    UIDs are per folder). index: the attachment's index from get_email's
    "attachments" list. Returns the saved file's path; read it with your own
    file tools. Only works when IMAP_MCP_ATTACHMENT_DIR is set; attachments
    over IMAP_MCP_ATTACHMENT_MAX_MB (default 25) are refused. Nothing is opened
    or executed, and the mailbox is not changed.
    """
    args = {"account": account, "id": id, "index": index, "folder": folder}
    dest = os.environ.get("IMAP_MCP_ATTACHMENT_DIR")
    if not dest:
        out = {"error": "attachment saving is disabled (IMAP_MCP_ATTACHMENT_DIR is not set)"}
    else:
        try:
            dest_dir = Path(dest).expanduser()
            if not dest_dir.is_absolute():
                raise ValueError(f"IMAP_MCP_ATTACHMENT_DIR must be an absolute path, got {dest!r}")
            a = _enabled(account)
            imap.check_text("folder", folder)
            out = imap.save_attachment(a, id, index, folder, dest_dir, _attachment_limit())
            if out is None:
                out = {"error": f"not found in {folder}"}
        except Exception as e:  # noqa: BLE001 -- report and audit every failure
            out = {"error": f"{type(e).__name__}: {e}"}
    out = {"account": account, "folder": folder, "id": id} | out
    audit.record("save_attachment", args, out)
    return out


def main() -> None:
    mcp.run()
