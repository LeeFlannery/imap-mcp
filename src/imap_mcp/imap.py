"""Read-only IMAP helpers built on imap-tools.

Every folder is selected with EXAMINE (readonly=True), so the server itself
rejects any change to the mailbox. Every fetch also uses mark_seen=False, so
imap-tools issues BODY.PEEK and reading a message never sets the \\Seen flag.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import imaplib
import os
import re
import ssl
import tempfile
from collections import defaultdict
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path

from imap_tools import AND, OR, MailBox

from .accounts import Account
from .bodystructure import Summary, TextPart, attachments_from_fetch
from .textify import decode_part, html_to_text

# Folders with these flags cannot be selected (containers, placeholders).
# IMAP flags are case-insensitive, so all flag checks compare lowercase.
_UNSELECTABLE = {"\\noselect", "\\nonexistent"}

# Skipped when searching all folders: virtual folders that repeat messages from
# elsewhere (Starred, Important), spam and trash. A \All folder is never part of
# that walk: when one exists it is searched on its own (see _search_folders).
_SKIP_IN_ALL = {"\\flagged", "\\important", "\\junk", "\\trash"}

# Also skipped by name (last path segment, lowercase), which covers servers
# without SPECIAL-USE flags.
_SKIP_NAMES_IN_ALL = {
    "trash",
    "spam",
    "junk",
    "junk email",
    "junk e-mail",
    "deleted items",
    "deleted messages",
}

_EPOCH = dt.datetime.min.replace(tzinfo=dt.UTC)

# Characters kept in saved attachment file names; everything else becomes "_".
_UNSAFE_NAME_CHARS = re.compile(r"[^A-Za-z0-9._() -]")

# Joins the parts of a saved attachment's file name. It is not a kept
# character, so it never appears inside a part.
NAME_SEP = "~"

# UIDs per BODYSTRUCTURE lookup on list/search rows.
ATTACHMENT_FETCH_CHUNK = 50

# Characters in a row's snippet, and how much of the text part is fetched to build it.
# HTML gets more, because a style block or layout tables often come before any text.
SNIPPET_CHARS = 200
SNIPPET_BYTES = {"plain": 4096, "html": 32768}

# Seconds a connection attempt or any single read from the mail server may take
# (IMAP_MCP_TIMEOUT). Without one, a server that stops answering hangs the tool call.
DEFAULT_TIMEOUT = 30.0

# C0 controls, DEL and C1 controls. imap-tools quotes search values but passes
# CR and LF through, so a line break in a query would end the IMAP command and
# start a new one, written by whoever wrote the value (for example a prompt
# injected through an email the client just read). Folder names are already
# safe (imap-tools sends them as modified UTF-7, which encodes control
# characters); they are checked too, as a backstop.
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f-\x9f]")


def timeout() -> float:
    """Socket timeout in seconds for every IMAP connection (IMAP_MCP_TIMEOUT)."""
    raw = os.environ.get("IMAP_MCP_TIMEOUT") or str(DEFAULT_TIMEOUT)
    seconds = float(raw)  # raises ValueError on bad input
    if not 0 < seconds < float("inf"):
        raise ValueError(f"IMAP_MCP_TIMEOUT must be a positive number of seconds, got {raw!r}")
    return seconds


def check_text(field: str, value: str | None) -> None:
    """Reject a caller-supplied string bound for the IMAP server if it holds a
    control character (line breaks, NUL, tabs and the like)."""
    if value is None:
        return
    found = _CONTROL_CHARS.search(value)
    if found:
        raise ValueError(
            f"{field} must not contain control characters such as line breaks"
            f" (found {found.group()!r})"
        )


@contextmanager
def open_box(account: Account, folder: str | None = "INBOX") -> Iterator[MailBox]:
    """Yield a logged-in mailbox with `folder` selected read-only (None selects
    nothing). Raises on failure."""
    check_text("folder", folder)
    pw = account.password()
    if not pw:
        raise RuntimeError(f"no password for {account.key} (env {account.password_env} unset)")
    # Google shows app passwords with spaces for readability; IMAP wants them bare.
    if account.host.endswith("gmail.com"):
        pw = pw.replace(" ", "")
    # Without a context, imaplib checks neither the certificate nor the host
    # name, and the password would go to whoever answers the connection.
    context = ssl.create_default_context()
    # imaplib keeps the timeout on the socket, so it covers every later read too.
    box = MailBox(account.host, port=account.port, timeout=timeout(), ssl_context=context)
    box.login(account.email, pw, initial_folder=None)
    try:
        if folder is not None:
            box.folder.set(folder, readonly=True)
        yield box
    finally:
        with suppress(Exception):
            box.logout()


def _leaf(name: str, delim: str | None) -> str:
    """Last path segment of a folder name, lowercase. imap-tools reports a
    flat hierarchy's delimiter as the string "NIL"."""
    flat = not delim or delim.upper() == "NIL"
    return (name if flat else name.rsplit(delim, 1)[-1]).lower()


def _folders(
    box: MailBox, skip: set[str] = frozenset(), skip_names: set[str] = frozenset()
) -> list[str]:
    """Selectable folder names, without duplicates, minus folders flagged in
    `skip` or whose last path segment is in `skip_names`."""
    names = []
    for f in box.folder.list():
        flags = {fl.lower() for fl in f.flags}
        if flags & (_UNSELECTABLE | skip) or _leaf(f.name, f.delim) in skip_names:
            continue
        names.append(f.name)
    return list(dict.fromkeys(names))


def _search_folders(box: MailBox) -> list[str]:
    """Folders searched when no folder is named.

    A \\All folder (RFC 6154; Gmail's All Mail) already holds every message
    except spam and trash, including archived mail that sits in no other
    folder, so when the account has one it is searched on its own. Otherwise
    every selectable folder is searched, minus spam, trash and virtual folders.
    """
    for f in box.folder.list():
        flags = {fl.lower() for fl in f.flags}
        if "\\all" in flags and not flags & _UNSELECTABLE:
            return [f.name]
    return _folders(box, skip=_SKIP_IN_ALL, skip_names=_SKIP_NAMES_IN_ALL)


def list_folders(account: Account) -> list[str]:
    """Names of all selectable folders in the account."""
    with open_box(account, folder=None) as box:
        return _folders(box)


def date_key(r: dict) -> dt.datetime:
    """Sort key for rows: the real moment in UTC, not the ISO string, so mixed
    UTC offsets order correctly. Rows without a date sort last."""
    if not r.get("date"):
        return _EPOCH
    d = dt.datetime.fromisoformat(r["date"])
    return d if d.tzinfo else d.replace(tzinfo=dt.UTC)


def _snippet_of(text: str) -> str:
    return " ".join(text.split())[:SNIPPET_CHARS]


def _snippet(msg) -> str:
    """Snippet from a fully fetched message (empty for a headers-only fetch)."""
    return _snippet_of(msg.text or html_to_text(msg.html or ""))


def _message_id(msg) -> str | None:
    return (msg.headers.get("message-id") or (None,))[0]


def row(msg, account_key: str, folder: str = "INBOX") -> dict:
    """Compact metadata row for list/search results."""
    return {
        "account": account_key,
        "folder": folder,
        "id": msg.uid,
        "message_id": _message_id(msg),
        "from": msg.from_,
        "to": list(msg.to),
        "subject": msg.subject,
        "date": msg.date.isoformat() if msg.date else None,
        "unread": "\\Seen" not in msg.flags,
        "snippet": _snippet(msg),
    }


def _attachments_by_uid(box: MailBox, uids: list[str]) -> dict[str, Summary | None]:
    """Attachment metadata from BODYSTRUCTURE only: no part content, no \\Seen.

    A refused or failed lookup leaves those messages' attachments unknown (None, reported as
    null); it never fails the listing. A dropped connection ends the lookup, since every
    later chunk would fail the same way.
    """
    found: dict[str, Summary | None] = {}
    for start in range(0, len(uids), ATTACHMENT_FETCH_CHUNK):
        chunk = ",".join(uids[start : start + ATTACHMENT_FETCH_CHUNK])
        try:
            status, data = box.client.uid("FETCH", chunk, "(UID BODYSTRUCTURE)")
        except (imaplib.IMAP4.abort, OSError):
            break
        except imaplib.IMAP4.error:
            continue
        if status != "OK":
            continue
        for uid, summary in attachments_from_fetch(data).items():
            # A stray reply for a UID from an earlier chunk never erases what was read.
            if summary is not None or uid not in found:
                found[uid] = summary
    return found


def _criteria(query: str | None, since: dt.date | None, unread_only: bool):
    parts = []
    if query:
        parts.append(OR(from_=query, subject=query, text=query))
    if since:
        parts.append(AND(date_gte=since))
    if unread_only:
        parts.append(AND(seen=False))
    if not parts:
        return AND(all=True)
    return AND(*parts) if len(parts) > 1 else parts[0]


def _charset(crit) -> str:
    """SEARCH charset: US-ASCII, which every server supports, unless the
    criteria hold other characters (a query such as "café"), then UTF-8."""
    return "US-ASCII" if str(crit).isascii() else "UTF-8"


def _fetch_folder(box: MailBox, account_key: str, folder: str, crit, limit: int) -> list[dict]:
    """Rows for the newest matches in one folder, from headers only: no body and no
    attachment is downloaded here (see _fill_rows)."""
    box.folder.set(folder, readonly=True)
    msgs = box.fetch(
        crit,
        charset=_charset(crit),
        limit=limit,
        reverse=True,  # newest first
        mark_seen=False,  # BODY.PEEK -- never touch \Seen
        bulk=True,
        headers_only=True,
    )
    return [row(m, account_key, folder) for m in msgs]


def _fill_trimmed_rows(box: MailBox, rows: list[dict]) -> None:
    """Fill snippets and attachments on the rows that survived the trim, one
    folder at a time: UIDs are only unique within a folder."""
    by_folder: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        _set_unknown_attachments(r)
        by_folder[r["folder"]].append(r)
    for folder, folder_rows in by_folder.items():
        try:
            box.folder.set(folder, readonly=True)
        except Exception:  # noqa: BLE001 -- rows keep empty snippet, unknown attachments
            continue
        _fill_rows(box, folder_rows)


def _uid_of(head: bytes, tail: object) -> str | None:
    """The UID in a FETCH response, which a server may put before or after the literal."""
    for text in (head, tail if isinstance(tail, bytes) else b""):
        found = re.search(rb"\bUID\s+(\d+)", text)
        if found:
            return str(int(found[1]))
    return None


def _snippet_bytes(box: MailBox, uids: list[str], section: str, size: int) -> dict[str, bytes]:
    """The first `size` bytes of body part `section` of each message, with BODY.PEEK so
    \\Seen is never set. Only that part is transferred, never the whole message."""
    found: dict[str, bytes] = {}
    for start in range(0, len(uids), ATTACHMENT_FETCH_CHUNK):
        chunk = ",".join(uids[start : start + ATTACHMENT_FETCH_CHUNK])
        try:
            status, data = box.client.uid("FETCH", chunk, f"(UID BODY.PEEK[{section}]<0.{size}>)")
        except (imaplib.IMAP4.abort, OSError):
            break
        except imaplib.IMAP4.error:
            continue
        if status != "OK":
            continue
        items = data if isinstance(data, list) else []
        for i, item in enumerate(items):
            if isinstance(item, tuple) and len(item) == 2 and isinstance(item[1], bytes):
                uid = _uid_of(item[0], items[i + 1] if i + 1 < len(items) else None)
                if uid and uid not in found:
                    found[uid] = item[1]
    return found


def _set_snippets(box: MailBox, rows: list[dict], parts: dict[str, TextPart]) -> None:
    """Set each row's snippet from the start of its text part, fetched in one request per
    section and part type for every 50 rows. Rows without a known text part keep ""."""
    groups: dict[tuple[str, str], list[str]] = defaultdict(list)
    for uid, part in parts.items():
        groups[(part.section, part.subtype)].append(uid)
    raw: dict[str, bytes] = {}
    for (section, subtype), uids in groups.items():
        raw |= _snippet_bytes(box, uids, section, SNIPPET_BYTES[subtype])
    for r in rows:
        part, data = parts.get(r["id"]), raw.get(r["id"])
        if part is None or data is None:
            continue
        partial = len(data) >= SNIPPET_BYTES[part.subtype]
        text = decode_part(data, part.encoding, part.charset, partial)
        r["snippet"] = _snippet_of(html_to_text(text) if part.subtype == "html" else text)


def _fill_rows(box: MailBox, rows: list[dict]) -> None:
    """Set snippets and attachments on rows from the selected folder. BODYSTRUCTURE gives
    the attachments and the text part; then only the start of that part is fetched for the
    snippet. A failure here never fails the listing: rows keep an empty snippet and
    unknown attachments."""
    for r in rows:
        r["snippet"] = ""
        _set_unknown_attachments(r)
    with suppress(Exception):
        found = _attachments_by_uid(box, [r["id"] for r in rows if r["id"]])
        parts: dict[str, TextPart] = {}
        for r in rows:
            summary = found.get(r["id"])
            if summary is not None:
                r["has_attachments"] = bool(summary.attachments)
                r["attachments"] = summary.attachments
                r["attachments_truncated"] = summary.truncated
                if summary.text is not None:
                    parts[r["id"]] = summary.text
        _set_snippets(box, rows, parts)


def _set_unknown_attachments(r: dict) -> None:
    r["has_attachments"] = None
    r["attachments"] = []
    r["attachments_truncated"] = False


def _inbox_first(r: dict) -> int:
    return 0 if r["folder"].upper() == "INBOX" else 1


def _dedupe(rows: list[dict]) -> list[dict]:
    """Drop repeats of the same message (same Message-ID) from other folders;
    the first row wins."""
    seen: set[str] = set()
    out = []
    for r in rows:
        mid = r.get("message_id")
        if mid and mid in seen:
            continue
        if mid:
            seen.add(mid)
        out.append(r)
    return out


def fetch_rows(
    account: Account,
    *,
    folder: str | None = "INBOX",
    query: str | None = None,
    since: dt.date | None = None,
    unread_only: bool = False,
    limit: int = 25,
) -> list[dict]:
    """Rows from one folder, or from every searchable folder when folder is None.

    Only headers are fetched first. Across folders, rows are then merged,
    duplicates removed and the newest `limit` kept. For the rows returned,
    BODYSTRUCTURE gives attachments and the text part, and the first few KB of
    that part give the snippet: no message is downloaded whole. A folder that
    fails comes back as an error row and the other folders still answer.
    """
    check_text("folder", folder)
    check_text("query", query)
    crit = _criteria(query, since, unread_only)
    with open_box(account, folder=None) as box:
        if folder is not None:
            rows = _fetch_folder(box, account.key, folder, crit, limit)
            _fill_rows(box, rows)
            return rows
        rows: list[dict] = []
        errors: list[dict] = []
        for name in _search_folders(box):
            try:
                rows.extend(_fetch_folder(box, account.key, name, crit, limit))
            except Exception as e:  # noqa: BLE001 -- per-folder fail-safe
                errors.append(
                    {"account": account.key, "folder": name, "error": f"{type(e).__name__}: {e}"}
                )
        # Keep the INBOX copy of a duplicate, then order by date (both sorts are stable).
        rows.sort(key=_inbox_first)
        rows = _dedupe(rows)
        rows.sort(key=date_key, reverse=True)
        rows = rows[:limit]
        _fill_trimmed_rows(box, rows)
    return rows + errors


def _attachment_list(msg) -> list[dict]:
    return [
        {"index": i, "filename": a.filename, "content_type": a.content_type, "size": a.size}
        for i, a in enumerate(msg.attachments)
    ]


def check_uid(uid: str) -> None:
    """Reject anything but a single numeric UID (no ranges, lists or `*`)."""
    if not re.fullmatch(r"[0-9]+", uid):
        raise ValueError(f"id must be a single numeric IMAP UID, got {uid!r}")


def _fetch_message(account: Account, uid: str, folder: str):
    check_uid(uid)
    check_text("folder", folder)
    with open_box(account, folder=folder) as box:
        return next(iter(box.fetch(AND(uid=uid), mark_seen=False, bulk=False, limit=1)), None)


def _name_part(text: str, max_len: int) -> str:
    """One piece of a file name: unsafe characters (including / and \\) become _.

    When cleaning or truncating changes the text, a short hash of the original
    is appended, so two long folder names that share a start (or names like
    "a/b" and "a_b") never map to the same file name and overwrite each other.
    """
    cleaned = _UNSAFE_NAME_CHARS.sub("_", text)
    if cleaned == text and len(text) <= max_len:
        return text
    tag = hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()[:8]
    return f"{cleaned[: max_len - len(tag) - 1]}-{tag}"


def safe_filename(name: str | None, max_len: int = 120) -> str:
    """A plain file name: no directories, no characters outside a small safe
    set, at most max_len characters with the extension kept."""
    base = (name or "").replace("\\", "/").rsplit("/", 1)[-1]
    base = _UNSAFE_NAME_CHARS.sub("_", base).strip(" .")
    if not base:
        return "attachment"
    if len(base) > max_len:
        suffix = Path(base).suffix[:16]
        base = base[: max_len - len(suffix)].rstrip(" .") + suffix
    return base


def save_attachment(
    account: Account,
    uid: str,
    index: int,
    folder: str,
    dest_dir: Path,
    max_bytes: int | None = None,
) -> dict | None:
    """Write attachment `index` of a message into dest_dir. Returns None if the
    message is not found; raises IndexError for a bad index and ValueError for
    an attachment larger than max_bytes (nothing is written then).

    The file name is built from account, folder, uid and index plus the cleaned
    original name, and is checked to resolve inside dest_dir. Nothing is opened
    or executed.
    """
    m = _fetch_message(account, uid, folder)
    if m is None:
        return None
    attachments = list(m.attachments)
    if not 0 <= index < len(attachments):
        raise IndexError(
            f"message has {len(attachments)} attachment(s); index {index} is out of range"
        )
    att = attachments[index]
    payload = att.payload
    if max_bytes is not None and len(payload) > max_bytes:
        raise ValueError(
            f"attachment is {len(payload)} bytes, over the {max_bytes}-byte limit"
            " (IMAP_MCP_ATTACHMENT_MAX_MB)"
        )
    dest_dir = dest_dir.resolve()
    dest_dir.mkdir(parents=True, exist_ok=True)
    # "~" is never in a cleaned part, so each part's boundaries are unambiguous:
    # with "-", folder "INBOX-1" and an attachment named "0-a.pdf" in INBOX
    # could produce the same name as another message and overwrite it.
    parts = (_name_part(account.key, 40), _name_part(folder, 60), m.uid, str(index))
    # Not resolved: the name has no separators, and a link at that name must
    # be replaced by os.replace below, not followed.
    path = dest_dir / NAME_SEP.join((*parts, safe_filename(att.filename, 80)))
    if path.parent != dest_dir:
        raise ValueError("attachment path escapes the attachment directory")
    # Write a temp file and rename it over the target, so an existing link at
    # that name is replaced instead of written through.
    fd, tmp = tempfile.mkstemp(dir=dest_dir, prefix=".part-")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(payload)
        os.replace(tmp, path)
    except BaseException:
        with suppress(OSError):
            os.unlink(tmp)
        raise
    return {
        "account": account.key,
        "folder": folder,
        "id": m.uid,
        "index": index,
        "filename": att.filename,
        "content_type": att.content_type,
        "size": len(payload),
        "path": str(path),
    }


def fetch_one(account: Account, uid: str, folder: str) -> dict | None:
    """Full message by UID in `folder`. Returns None if not found."""
    m = _fetch_message(account, uid, folder)
    if m is None:
        return None
    return {
        "account": account.key,
        "folder": folder,
        "id": m.uid,
        "from": m.from_,
        "to": list(m.to),
        "cc": list(m.cc),
        "subject": m.subject,
        "date": m.date.isoformat() if m.date else None,
        "unread": "\\Seen" not in m.flags,
        "message_id": _message_id(m),
        # HTML-only mail is converted to its visible text.
        "body": (m.text or html_to_text(m.html or "")).strip(),
        "attachments": _attachment_list(m),
    }
