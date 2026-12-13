"""Caller-supplied strings must never smuggle extra IMAP commands to the server.

imap-tools quotes search values but passes CR and LF through, and imaplib
writes each command as one line ending in CRLF, so a line break in a query would
end the real command and start another one. Folder names are sent as modified
UTF-7, which already encodes control characters; they are refused too, as a
backstop. Every check here runs before a connection is opened.
"""

import json

import pytest
from imap_tools import OR
from imap_tools.utils import encode_folder
from mcp.server.mcpserver.exceptions import ToolError

from imap_mcp import accounts, imap, server

# The server shows argument errors to the client as a ToolError.
REJECTED = ToolError

INJECTIONS = [
    'x" \r\nA1 DELETE INBOX\r\n',
    "x\nA1 DELETE INBOX",
    "x\rA1 DELETE INBOX",
    "x\x00y",
    "x\ty",
    "x\x1by",
    "x\x7fy",
    "x\x85y",
]


class NoMailBox:
    """Fails the test if any code path tries to reach a mail server."""

    def __init__(self, *a, **kw):
        pytest.fail("a rejected value must not open an IMAP connection")


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.setattr(imap, "MailBox", NoMailBox)
    monkeypatch.setenv("ALPHA_PW", "pw")
    monkeypatch.setenv("BETA_PW", "pw")


def test_imap_tools_passes_line_breaks_through():
    """Why the check exists: the quoted criteria keep the raw CRLF."""
    assert "\r\nA1 DELETE INBOX" in str(OR(subject='x" \r\nA1 DELETE INBOX'))


def test_imap_tools_encodes_folder_line_breaks():
    """Why the folder check is only a backstop: CR and LF never reach the wire."""
    assert encode_folder("INBOX\r\nA1 DELETE INBOX") == b'"INBOX&AA0ACg-A1 DELETE INBOX"'


@pytest.mark.parametrize("value", INJECTIONS)
def test_check_text_rejects_control_characters(value):
    with pytest.raises(ValueError, match="query must not contain control characters"):
        imap.check_text("query", value)


@pytest.mark.parametrize(
    "value", [None, "", "invoice", "café ünïcode", '"quoted" \\ back', "[Gmail]/All Mail"]
)
def test_check_text_allows_ordinary_text(value):
    imap.check_text("query", value)


@pytest.mark.parametrize("value", INJECTIONS)
def test_fetch_rows_rejects_query(config, value):
    with pytest.raises(ValueError, match="query"):
        imap.fetch_rows(accounts.get_account("alpha"), folder=None, query=value)


@pytest.mark.parametrize("value", INJECTIONS)
def test_fetch_rows_rejects_folder(config, value):
    with pytest.raises(ValueError, match="folder"):
        imap.fetch_rows(accounts.get_account("alpha"), folder=value)


def test_open_box_rejects_folder(config):
    with (
        pytest.raises(ValueError, match="folder"),
        imap.open_box(accounts.get_account("alpha"), folder="INBOX\r\nA1 DELETE INBOX"),
    ):
        pass


def test_fetch_one_rejects_folder(config):
    with pytest.raises(ValueError, match="folder"):
        imap.fetch_one(accounts.get_account("alpha"), "42", "INBOX\r\nA1 DELETE INBOX")


def test_save_attachment_rejects_folder(config, tmp_path):
    dest = tmp_path / "attachments"
    with pytest.raises(ValueError, match="folder"):
        imap.save_attachment(
            accounts.get_account("alpha"), "42", 0, "INBOX\r\nA1 DELETE INBOX", dest
        )
    assert not dest.exists()


@pytest.mark.parametrize("value", INJECTIONS)
def test_search_emails_rejects_query_for_every_account(config, monkeypatch, value):
    monkeypatch.setattr(imap, "fetch_rows", lambda *a, **kw: pytest.fail("must not search"))
    with pytest.raises(REJECTED, match="query must not contain control characters"):
        server.search_emails(value)


def test_search_emails_rejects_folder(config, monkeypatch):
    monkeypatch.setattr(imap, "fetch_rows", lambda *a, **kw: pytest.fail("must not search"))
    with pytest.raises(REJECTED, match="folder must not contain control characters"):
        server.search_emails("invoice", folder="INBOX\r\nA1 DELETE INBOX")


def test_list_emails_rejects_folder(config, monkeypatch):
    monkeypatch.setattr(imap, "fetch_rows", lambda *a, **kw: pytest.fail("must not list"))
    with pytest.raises(REJECTED, match="folder must not contain control characters"):
        server.list_emails(folder="INBOX\nA1 DELETE INBOX")


def test_get_email_rejects_folder(config, monkeypatch):
    monkeypatch.setattr(imap, "fetch_one", lambda *a: pytest.fail("must not fetch"))
    with pytest.raises(REJECTED, match="folder must not contain control characters"):
        server.get_email("alpha", "42", "INBOX\nA1 DELETE INBOX")


def test_save_attachment_tool_reports_bad_folder(config, monkeypatch, tmp_path):
    dest = tmp_path / "attachments"
    monkeypatch.setenv("IMAP_MCP_ATTACHMENT_DIR", str(dest))
    monkeypatch.setattr(imap, "save_attachment", lambda *a: pytest.fail("must not fetch"))
    out = server.save_attachment("alpha", "42", 0, "INBOX\nA1 DELETE INBOX")
    assert "folder must not contain control characters" in out["error"]
    assert not dest.exists()


def test_rejected_search_is_audited(config, monkeypatch, tmp_path):
    log = tmp_path / "audit.log"
    monkeypatch.setenv("IMAP_MCP_AUDIT_LOG", str(log))
    with pytest.raises(REJECTED):
        server.search_emails("x\r\nA1 DELETE INBOX")
    (entry,) = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert entry["tool"] == "search_emails"
    assert "control characters" in entry["messages"][0]["error"]
