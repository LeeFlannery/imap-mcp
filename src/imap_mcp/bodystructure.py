"""Attachment metadata from IMAP BODYSTRUCTURE, never from message content.

BODYSTRUCTURE (RFC 3501 section 7.4.2) describes the MIME tree without transferring any part.
Fetching it does not set \\Seen. Everything here is defensive: the structure comes from a mail
server and describes mail written by strangers, so a malformed or hostile response yields no
attachments rather than an exception, and every size is bounded.
"""

from __future__ import annotations

import re
import unicodedata
from email import utils as email_utils
from email.header import decode_header, make_header
from typing import NamedTuple

MAX_ATTACHMENTS = 20
MAX_NAME_CHARS = 200
MAX_TYPE_CHARS = 100
MAX_DEPTH = 32
MAX_RESPONSE_CHARS = 1024 * 1024
_BIDI = {*range(0x202A, 0x202F), *range(0x2066, 0x206A)}
_TOKEN = re.compile(r'\s*(?:(\()|(\))|"((?:[^"\\]|\\.)*)"|([^\s()"]+))', re.DOTALL)
_RESPONSE_START = re.compile(r"\s*\d+\s+\(")
_UID = re.compile(r"\bUID\s+(\d+)")


def parse_sexp(text: str | bytes):
    """Parse one parenthesised IMAP value. NIL becomes None. Raises ValueError if malformed."""
    if isinstance(text, bytes):
        text = text.decode("utf-8", errors="replace")
    if len(text) > MAX_RESPONSE_CHARS:
        raise ValueError("structure too large")
    stack: list[list] = []
    root = None
    done = False
    pos = 0
    while True:
        match = _TOKEN.match(text, pos)
        if match is None:
            if text[pos:].strip():
                raise ValueError("unparseable structure")
            break
        pos = match.end()
        if done:
            break
        open_, close, quoted, atom = match.groups()
        if open_:
            if len(stack) >= MAX_DEPTH:
                raise ValueError("structure nested too deeply")
            stack.append([])
            continue
        if close:
            if not stack:
                raise ValueError("unbalanced parenthesis")
            value = stack.pop()
        elif quoted is not None:
            value = re.sub(r"\\(.)", r"\1", quoted, flags=re.DOTALL)
        else:
            value = None if atom.upper() == "NIL" else atom
        if stack:
            stack[-1].append(value)
        else:
            root, done = value, True
    if stack or not done:
        raise ValueError("incomplete structure")
    return root


def _clean(text: str, limit: int) -> str:
    kept = "".join(ch for ch in text if unicodedata.category(ch) != "Cc" and ord(ch) not in _BIDI)
    return kept.strip()[:limit]


def _params(raw) -> dict[str, str]:
    """Parameter list to {name: text}, decoding RFC 2231 continuations/charsets and RFC 2047."""
    if not isinstance(raw, list):
        return {}
    pairs = [
        (raw[i].lower(), raw[i + 1])
        for i in range(0, len(raw) - 1, 2)
        if isinstance(raw[i], str) and isinstance(raw[i + 1], str)
    ]
    try:
        decoded = email_utils.decode_params([("content-type", "x/y"), *pairs])[1:]
        values = {
            name.lower(): email_utils.unquote(email_utils.collapse_rfc2231_value(value))
            for name, value in decoded
        }
    except Exception:  # noqa: BLE001 - hostile input; fall back to the raw values
        values = dict(pairs)
    return {name: _decode_words(value) for name, value in values.items() if isinstance(value, str)}


def _decode_words(value: str) -> str:
    if "=?" not in value:
        return value
    try:
        return str(make_header(decode_header(value)))
    except Exception:  # noqa: BLE001 - unknown charset or bad encoding: keep the raw text
        return value


def _disposition(raw) -> tuple[str, dict[str, str]]:
    if isinstance(raw, list) and raw and isinstance(raw[0], str):
        return raw[0].lower(), _params(raw[1] if len(raw) > 1 else None)
    return "", {}


def _as_int(value) -> int:
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


class TextPart(NamedTuple):
    """The body part a list snippet is read from: its IMAP section number ("1", "1.2"), its
    subtype ("plain" or "html"), transfer encoding and charset."""

    section: str
    subtype: str
    encoding: str
    charset: str


class Summary(NamedTuple):
    """Attachments found in one BODYSTRUCTURE, whether the list stopped at MAX_ATTACHMENTS,
    and the part to read a snippet from (None when the message has no readable text part)."""

    attachments: list[dict]
    truncated: bool
    text: TextPart | None = None


class _State:
    def __init__(self) -> None:
        self.index = 0  # next get_email index
        self.found: list[dict] = []
        self.truncated = False


def _walk(part, state: _State, depth: int) -> None:
    """Visit parts in the order Python's Message.walk() does, numbering them the way
    imap-tools (and so get_email) numbers attachments."""
    if state.truncated:
        return
    if depth > MAX_DEPTH or not isinstance(part, list) or not part:
        raise ValueError("malformed body structure")
    if isinstance(part[0], list):  # multipart: child parts first, then subtype and extensions
        for child in part:
            if not isinstance(child, list):
                break
            _walk(child, state, depth + 1)
        return
    if (
        len(part) < 7
        or not isinstance(part[0], str)
        or not isinstance(part[1], str)
        or not (part[2] is None or isinstance(part[2], list))
        or not (isinstance(part[6], str) and part[6].isdecimal())
    ):
        raise ValueError("malformed body part")
    kind, subtype = part[0].lower(), part[1].lower()
    is_message = kind == "message" and subtype == "rfc822"
    # Extension data follows the basic fields: text adds a line count, message/rfc822 adds
    # envelope + body + line count; then md5, then the disposition.
    disposition_at = 9 if kind == "text" else 11 if is_message else 8
    dtype, dparams = _disposition(part[disposition_at] if len(part) > disposition_at else None)
    params = _params(part[2])
    has_name = "filename" in dparams or "name" in params
    name = dparams.get("filename") or params.get("name") or ""
    # imap-tools lists every non-multipart part with a Content-ID, a file name, or type
    # message/rfc822; its position in that list is get_email's (and save_attachment's) index.
    if part[3] is not None or has_name or is_message:
        index = state.index
        state.index += 1
        # Reported: only what a person would call an attachment, so inline body images
        # without a file name don't make has_attachments true.
        if dtype == "attachment" or (kind != "text" and name):
            if len(state.found) >= MAX_ATTACHMENTS:
                state.truncated = True
                return
            state.found.append(
                {
                    "index": index,
                    "filename": _clean(name, MAX_NAME_CHARS),
                    "content_type": _clean(f"{kind}/{subtype}", MAX_TYPE_CHARS),
                    "encoded_size": _as_int(part[6]),
                }
            )
    if is_message and len(part) > 8:  # Message.walk() continues into the attached message
        _walk(part[8], state, depth + 1)


def _find_text(part, section: str, depth: int, found: dict[str, TextPart]) -> None:
    """Record the first inline text/plain and text/html leaf, by IMAP section number.
    Attached messages and parts with a file name or an attachment disposition are skipped."""
    if depth > MAX_DEPTH or not isinstance(part, list) or not part or "plain" in found:
        return
    if isinstance(part[0], list):  # multipart: children are numbered 1, 2, ... under section
        for n, child in enumerate(part, 1):
            if not isinstance(child, list):
                break
            _find_text(child, f"{section}.{n}" if section else str(n), depth + 1, found)
        return
    if len(part) < 7 or not all(isinstance(x, str) for x in (part[0], part[1])):
        return
    if part[0].lower() != "text" or part[1].lower() not in ("plain", "html"):
        return
    dtype, dparams = _disposition(part[9] if len(part) > 9 else None)
    params = _params(part[2])
    if dtype == "attachment" or "filename" in dparams or "name" in params:
        return
    subtype = part[1].lower()
    encoding = part[5].lower() if isinstance(part[5], str) else "7bit"
    found.setdefault(
        subtype,
        # A single-part message's body is section 1.
        TextPart(section or "1", subtype, encoding, params.get("charset", "utf-8")),
    )


def text_part(structure) -> TextPart | None:
    """The part a snippet is read from: the first inline text/plain part, else the first
    inline text/html part, as get_email prefers plain text. None if there is neither."""
    found: dict[str, TextPart] = {}
    try:
        _find_text(structure, "", 0, found)
    except (RecursionError, ValueError, TypeError, IndexError):
        return None
    return found.get("plain") or found.get("html")


def summarize(structure) -> Summary | None:
    """Attachments in a parsed BODYSTRUCTURE: get_email index, file name, content type and
    encoded size in bytes (base64 is about a third bigger than the decoded file).

    An attachment is a part whose disposition is `attachment`, or a non-text part that has a
    file name, among the parts get_email lists. Inline images without a file name (signatures,
    body pictures) are not reported, but still take up an index. At most MAX_ATTACHMENTS are
    reported; `truncated` says there were more. Returns None when the structure is malformed:
    unknown is not the same as "no attachments".
    """
    state = _State()
    try:
        _walk(structure, state, 0)
    except (RecursionError, ValueError, TypeError, IndexError):
        return None
    return Summary(state.found, state.truncated, text_part(structure))


def _quote(raw: bytes) -> str:
    text = raw.decode("utf-8", errors="replace").replace("\r", " ").replace("\n", " ")
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _responses(data) -> list[str]:
    """Rebuild each FETCH response from imaplib's list, folding {n} literals into quoted strings."""
    responses: list[str] = []
    after_literal = False
    for item in data if isinstance(data, list) else []:
        if isinstance(item, tuple) and len(item) == 2 and all(isinstance(x, bytes) for x in item):
            head = re.sub(rb"\{\d+\}\s*$", b"", item[0]).decode("utf-8", errors="replace")
            piece, literal = head + _quote(item[1]), True
        elif isinstance(item, bytes):
            piece, literal = item.decode("utf-8", errors="replace"), False
        else:
            after_literal = False
            continue
        if not after_literal and _RESPONSE_START.match(piece):
            responses.append(piece)
        elif after_literal and responses:
            responses[-1] += piece
        after_literal = literal
    return responses


def attachments_from_fetch(data) -> dict[str, Summary | None]:
    """Map UID to its attachments from a `UID FETCH (UID BODYSTRUCTURE)` response.

    A structure that cannot be read maps its UID (when readable) to None: unknown. An empty
    list means the structure was read and has no attachments. Responses without a
    BODYSTRUCTURE (unsolicited FETCH updates, such as flag changes from another client) are
    ignored, and a later unreadable response never replaces one already read.
    """
    result: dict[str, Summary | None] = {}
    for text in _responses(data):
        try:
            items = parse_sexp(text[_RESPONSE_START.match(text).end() - 1 :])
        except ValueError:
            head, found, _ = text.partition("BODYSTRUCTURE")
            uid = _UID.search(head) if found else None
            if uid:
                result.setdefault(str(int(uid[1])), None)
            continue
        uid = structure = None
        has_structure = False
        for i in range(0, len(items), 2) if isinstance(items, list) else ():
            key = items[i].upper() if isinstance(items[i], str) else ""
            value = items[i + 1] if i + 1 < len(items) else None
            if key == "UID" and isinstance(value, str):
                uid = value
            elif key == "BODYSTRUCTURE":  # present but empty still means "asked, unreadable"
                structure, has_structure = value, True
        if has_structure and uid and uid.isdecimal():
            key = str(int(uid))
            summary = summarize(structure)
            if summary is not None or key not in result:
                result[key] = summary
    return result
