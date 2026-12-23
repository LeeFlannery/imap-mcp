"""Live checks of what imap-mcp promises, run against the demo's mail server.

Tool calls go through an MCP client, as a visitor's would. Each check returns
(passed, evidence); one that crashes counts as failed.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import ssl
import time
from collections.abc import Awaitable, Callable

from mcp import Client

from imap_mcp import accounts, imap
from imap_mcp.server import mcp

Result = tuple[bool, str]


async def _call(client: Client, tool: str, **args):
    """(result, None) or (None, error text)."""
    reply = await client.call_tool(tool, args)
    if reply.is_error:
        return None, reply.content[0].text
    if reply.structured_content is None:  # get_email answers in text only
        return json.loads(reply.content[0].text), None
    return reply.structured_content["result"], None


async def merges_accounts(client: Client) -> Result:
    rows, _ = await _call(client, "search_emails", query="invoice")
    found = sorted({r["account"] for r in rows if "error" not in r})
    return found == [
        "personal",
        "work",
    ], f"One search for “invoice” found mail in: {', '.join(found)}."


async def survives_dead_server(client: Client) -> Result:
    rows, _ = await _call(client, "list_emails")
    errors = [r for r in rows if "error" in r]
    mail = len(rows) - len(errors)
    ok = mail > 0 and [r["account"] for r in errors] == ["old-isp"]
    return ok, f"{mail} messages listed, plus {len(errors)} error row for the account that is down."


async def reading_keeps_unread(client: Client) -> Result:
    async def unread():
        rows, _ = await _call(client, "list_emails", account="personal", unread_only=True)
        return {r["id"]: r["subject"] for r in rows}

    before = await unread()
    if not before:
        return False, "No unread message to test with."
    uid, subject = next(iter(before.items()))
    await _call(client, "get_email", account="personal", id=uid, folder="INBOX")
    return uid in await unread(), f"Opened “{subject}”. It is still unread."


async def refuses_line_breaks(client: Client) -> Result:
    _, error = await _call(client, "search_emails", query="lease\r\nA1 DELETE INBOX")
    return bool(error) and "control characters" in error, error or "The query was accepted."


async def refuses_id_ranges(client: Client) -> Result:
    _, error = await _call(client, "get_email", account="personal", id="1:*", folder="INBOX")
    return bool(error) and "single numeric" in error, error or "The range was accepted."


def _flags(account: accounts.Account) -> list[set[str]]:
    """The flags of every message in INBOX, oldest first."""
    with imap.open_box(account) as box:
        _, data = box.client.uid("FETCH", "1:*", "(FLAGS)")
        rows = [d.decode().split("FLAGS (", 1)[1].split(")")[0] for d in data if d]
        # \Recent is the server's own marker for new mail, not a change.
        return [set(r.split()) - {"\\Recent"} for r in rows]


def _writes_change_nothing() -> Result:
    # First show that the command itself works, through a writable connection
    # to a mailbox that isn't one of imap-mcp's accounts. Otherwise "nothing
    # changed" could just mean the command was broken.
    inbox = accounts.get_account("personal")
    control = dataclasses.replace(inbox, key="control", email="robin@control.example")
    with imap.open_box(control, folder=None) as box:
        box.folder.set("INBOX", readonly=False)
        box.client.uid("STORE", "1", "+FLAGS", "(\\Flagged)")
    control_flags = _flags(control)[0]
    with imap.open_box(control, folder=None) as box:
        box.folder.set("INBOX", readonly=False)
        box.client.uid("STORE", "1", "-FLAGS", "(\\Flagged)")
    if "\\Flagged" not in control_flags:
        return False, "The control write did not work, so this check proves nothing."

    before = _flags(inbox)
    with imap.open_box(inbox) as box:  # exactly how imap-mcp opens a folder
        box.client.uid("STORE", "1:*", "+FLAGS", "(\\Seen \\Deleted)")
        box.client.expunge()
    after = _flags(inbox)
    unread = [sum("\\Seen" not in flags for flags in state) for state in (before, after)]
    return bool(before) and before == after, (
        "Tried to mark every message read and delete it over imap-mcp's own connection. "
        f"Before: {len(before)} messages, {unread[0]} unread. "
        f"After: {len(after)} messages, {unread[1]} unread. "
        "The same kind of command did work on a writable connection to a test mailbox."
    )


async def writes_change_nothing(client: Client) -> Result:
    return await asyncio.to_thread(_writes_change_nothing)


def _refuses_wrong_certificate() -> Result:
    # The demo's certificate is for "localhost", so the same server under
    # another name must be refused before the password is sent.
    account = dataclasses.replace(accounts.get_account("personal"), host="127.0.0.1")
    try:
        with imap.open_box(account):
            return False, "Logged in to a server whose certificate is for another name."
    except ssl.SSLCertVerificationError as e:
        return True, f"Refused before login: {e.verify_message}"


async def refuses_wrong_certificate(client: Client) -> Result:
    return await asyncio.to_thread(_refuses_wrong_certificate)


CHECKS: list[tuple[str, Callable[[Client], Awaitable[Result]]]] = [
    ("Writes change nothing", writes_change_nothing),
    ("Reading a message leaves it unread", reading_keeps_unread),
    ("One search covers every account", merges_accounts),
    ("A dead mail server doesn't stop the others", survives_dead_server),
    ("A query can't smuggle in a mail command", refuses_line_breaks),
    ("An id can't be widened to a range", refuses_id_ranges),
    ("A certificate for another name is refused", refuses_wrong_certificate),
]


async def run() -> list[dict]:
    out = []
    async with Client(mcp) as client:
        for name, check in CHECKS:
            start = time.perf_counter()
            try:
                passed, evidence = await check(client)
            except Exception as e:  # noqa: BLE001 -- a crash is a failed check
                passed, evidence = False, f"The check crashed: {type(e).__name__}"
            ms = round((time.perf_counter() - start) * 1000)
            out.append({"name": name, "passed": passed, "evidence": evidence, "ms": ms})
    return out
