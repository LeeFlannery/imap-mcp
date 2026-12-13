"""What an MCP client actually sees when a tool fails.

These go through the SDK in-process (mcp.Client against the server), so they
cover the wrapping the SDK does around a tool's exception, not just what the
tool function raises.
"""

import json
from types import SimpleNamespace

import pytest
from mcp import Client

from imap_mcp import imap, server


@pytest.fixture
def anyio_backend():
    return "asyncio"


async def call(tool: str, args: dict):
    async with Client(server.mcp) as client:
        return await client.call_tool(tool, args)


def text(result) -> str:
    return "\n".join(c.text for c in result.content)


@pytest.mark.anyio
async def test_bad_id_message_reaches_client(config, monkeypatch):
    monkeypatch.setattr(imap, "fetch_one", lambda *a: pytest.fail("must not fetch"))
    result = await call("get_email", {"account": "alpha", "id": "1:*", "folder": "INBOX"})
    assert result.is_error
    assert "id must be a single numeric IMAP UID, got '1:*'" in text(result)


@pytest.mark.anyio
async def test_disabled_account_message_reaches_client(config):
    result = await call("list_folders", {"account": "off"})
    assert result.is_error
    assert "PermissionError: account 'off' is disabled" in text(result)


@pytest.mark.anyio
async def test_unknown_account_message_reaches_client(config):
    result = await call("get_email", {"account": "nope", "id": "1", "folder": "INBOX"})
    assert result.is_error
    assert "KeyError: unknown account 'nope'; known: alpha, gmailish, off" in text(result)


@pytest.mark.anyio
async def test_bad_since_message_reaches_client(config):
    result = await call("search_emails", {"query": "x", "since": "July 1st"})
    assert result.is_error
    assert "ValueError: Invalid isoformat string: 'July 1st'" in text(result)


@pytest.mark.anyio
async def test_mail_server_error_reaches_client(config, monkeypatch):
    def down(*a):
        raise ConnectionRefusedError("connection refused")

    monkeypatch.setattr(imap, "list_folders", down)
    result = await call("list_folders", {"account": "alpha"})
    assert result.is_error
    assert "ConnectionRefusedError: connection refused" in text(result)


@pytest.mark.anyio
async def test_missing_config_message_reaches_client(tmp_path, monkeypatch):
    from imap_mcp import accounts

    monkeypatch.setenv("IMAP_MCP_ACCOUNTS", str(tmp_path / "missing.toml"))
    accounts._load.cache_clear()
    try:
        result = await call("list_accounts", {})
    finally:
        accounts._load.cache_clear()
    assert result.is_error
    assert "FileNotFoundError" in text(result)
    assert "missing.toml" in text(result)


@pytest.mark.anyio
async def test_bug_text_stays_on_the_server(config, monkeypatch):
    def broken(*a):
        raise TypeError("internal detail")

    monkeypatch.setattr(imap, "list_folders", broken)
    result = await call("list_folders", {"account": "alpha"})
    assert result.is_error
    # mcp 2.1+ withholds the text of an unexpected exception; 2.0 still shows it.
    assert text(result).startswith("Error executing tool list_folders")


@pytest.mark.anyio
async def test_failure_is_still_audited(config, tmp_path, monkeypatch):
    log = tmp_path / "audit.log"
    monkeypatch.setenv("IMAP_MCP_AUDIT_LOG", str(log))
    await call("get_email", {"account": "alpha", "id": "abc", "folder": "INBOX"})
    entry = json.loads(log.read_text(encoding="utf-8"))
    assert entry["tool"] == "get_email"
    assert entry["messages"][0]["error"] == (
        "ValueError: id must be a single numeric IMAP UID, got 'abc'"
    )


def _one_attachment(monkeypatch, size: int):
    att = SimpleNamespace(filename="a.pdf", payload=b"x" * size)
    msg = SimpleNamespace(uid="42", attachments=[att])
    monkeypatch.setattr(imap, "_fetch_message", lambda *a: msg)


@pytest.mark.anyio
async def test_save_attachment_bad_index_reaches_client(config, monkeypatch, tmp_path):
    dest = tmp_path / "attachments"
    monkeypatch.setenv("IMAP_MCP_ATTACHMENT_DIR", str(dest))
    _one_attachment(monkeypatch, 10)
    args = {"account": "alpha", "id": "42", "index": 3, "folder": "INBOX"}
    result = await call("save_attachment", args)
    assert "index 3 is out of range" in text(result)
    assert not dest.exists() or list(dest.iterdir()) == []


@pytest.mark.anyio
async def test_save_attachment_size_cap_reaches_client(config, monkeypatch, tmp_path):
    dest = tmp_path / "attachments"
    monkeypatch.setenv("IMAP_MCP_ATTACHMENT_DIR", str(dest))
    monkeypatch.setenv("IMAP_MCP_ATTACHMENT_MAX_MB", "0.000001")
    _one_attachment(monkeypatch, 10)
    args = {"account": "alpha", "id": "42", "index": 0, "folder": "INBOX"}
    result = await call("save_attachment", args)
    assert "over the 1-byte limit" in text(result)
    assert not dest.exists() or list(dest.iterdir()) == []
