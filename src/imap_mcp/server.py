"""Unified read-only email MCP server. Reads across all configured IMAP
mailboxes and exposes list/get/search tools to an MCP client."""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable
from importlib.metadata import version

from mcp.server.mcpserver import MCPServer

from . import accounts as acct
from . import audit, imap

# The version lives only in pyproject.toml; read it from the installed package.
mcp = MCPServer("imap-mcp", version=version("imap-mcp"))


def _audited[T](tool: str, args: dict, call: Callable[[], T]) -> T:
    """Run a tool body and write its audit line, also when it raises."""
    try:
        result = call()
    except Exception as e:
        audit.record(tool, args, {"error": f"{type(e).__name__}: {e}"})
        raise
    audit.record(tool, args, result)
    return result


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
    out = []
    for a in acct.all_accounts():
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
    limit: max rows (per account when merging).
    """

    def run() -> list[dict]:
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
    limit: max rows (per account when merging).
    """

    def run() -> list[dict]:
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
        msg = imap.fetch_one(_enabled(account), id, folder)
        if msg is None:
            return {
                "account": account,
                "folder": folder,
                "id": id,
                "error": f"not found in {folder}",
            }
        return msg

    return _audited("get_email", {"account": account, "id": id, "folder": folder}, run)


def main() -> None:
    mcp.run()
