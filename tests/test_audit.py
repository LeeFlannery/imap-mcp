import json
import os
import stat

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from imap_mcp import audit, imap, server


def test_record_is_noop_without_env(tmp_path, monkeypatch):
    monkeypatch.delenv("IMAP_MCP_AUDIT_LOG", raising=False)
    audit.record("get_email", {}, {"id": "1"})
    assert list(tmp_path.iterdir()) == []


def test_record_logs_metadata_never_bodies(tmp_path, monkeypatch):
    log = tmp_path / "audit.log"
    monkeypatch.setenv("IMAP_MCP_AUDIT_LOG", str(log))
    msg = {
        "account": "alpha",
        "folder": "Sent",
        "id": "42",
        "from": "a@example.com",
        "subject": "Hi",
        "date": "2026-07-30T12:00:00+00:00",
        "snippet": "secret snippet",
        "body": "secret body",
    }
    audit.record("get_email", {"account": "alpha", "id": "42"}, msg)
    audit.record("search_emails", {"query": "x"}, [msg, {"account": "beta", "error": "E"}])

    lines = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert [e["tool"] for e in lines] == ["get_email", "search_emails"]
    assert lines[0]["args"] == {"account": "alpha", "id": "42"}
    assert lines[0]["messages"] == [
        {
            "account": "alpha",
            "folder": "Sent",
            "id": "42",
            "from": "a@example.com",
            "subject": "Hi",
            "date": "2026-07-30T12:00:00+00:00",
        }
    ]
    assert lines[1]["messages"][1] == {"account": "beta", "error": "E"}
    assert "secret" not in log.read_text(encoding="utf-8")


def test_record_survives_unwritable_path(tmp_path, monkeypatch):
    monkeypatch.setenv("IMAP_MCP_AUDIT_LOG", str(tmp_path))  # a directory, not a file
    audit.record("get_email", {}, {"id": "1"})  # must not raise


def test_tools_write_audit_lines(config, tmp_path, monkeypatch):
    log = tmp_path / "audit.log"
    monkeypatch.setenv("IMAP_MCP_AUDIT_LOG", str(log))
    row = {"account": "alpha", "folder": "INBOX", "id": "1", "date": "2026-07-01"}
    monkeypatch.setattr(imap, "fetch_rows", lambda a, **kw: [dict(row, account=a.key)])
    monkeypatch.setattr(imap, "fetch_one", lambda a, uid, folder: dict(row, id=uid))
    monkeypatch.setattr(imap, "list_folders", lambda a: ["INBOX"])

    server.list_folders("alpha")
    server.list_emails(account="alpha")
    server.search_emails("invoice", account="alpha")
    server.get_email("alpha", "7", "INBOX")

    lines = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert [e["tool"] for e in lines] == [
        "list_folders",
        "list_emails",
        "search_emails",
        "get_email",
    ]
    assert lines[2]["args"]["query"] == "invoice"
    assert lines[3]["messages"][0]["id"] == "7"


def test_save_attachment_is_audited_without_contents(config, tmp_path, monkeypatch):
    log = tmp_path / "audit.log"
    monkeypatch.setenv("IMAP_MCP_AUDIT_LOG", str(log))
    monkeypatch.setenv("IMAP_MCP_ATTACHMENT_DIR", str(tmp_path))
    monkeypatch.setattr(
        imap,
        "save_attachment",
        lambda *a: {"filename": "f.pdf", "path": "/x/f.pdf", "size": 3, "payload": "secret"},
    )
    server.save_attachment("alpha", "42", 0, "INBOX")
    entry = json.loads(log.read_text(encoding="utf-8"))
    assert entry["tool"] == "save_attachment"
    assert entry["messages"][0]["filename"] == "f.pdf"
    assert entry["messages"][0]["path"] == "/x/f.pdf"
    assert "secret" not in log.read_text(encoding="utf-8")


def test_failed_calls_are_audited(config, tmp_path, monkeypatch):
    log = tmp_path / "audit.log"
    monkeypatch.setenv("IMAP_MCP_AUDIT_LOG", str(log))

    def down(*a, **kw):
        raise ConnectionRefusedError("down")

    monkeypatch.setattr(imap, "fetch_one", down)
    monkeypatch.setattr(imap, "list_folders", down)

    with pytest.raises(ToolError, match="ConnectionRefusedError: down"):
        server.get_email("alpha", "7", "INBOX")
    with pytest.raises(ToolError, match="ConnectionRefusedError: down"):
        server.list_folders("alpha")
    with pytest.raises(ToolError, match="KeyError: unknown account 'nope'"):
        server.list_folders("nope")
    with pytest.raises(ToolError, match="ValueError"):
        server.search_emails("invoice", since="July 1st")

    lines = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert [e["tool"] for e in lines] == [
        "get_email",
        "list_folders",
        "list_folders",
        "search_emails",
    ]
    assert lines[0]["args"] == {"account": "alpha", "id": "7", "folder": "INBOX"}
    assert lines[0]["messages"] == [{"error": "ConnectionRefusedError: down"}]
    assert lines[2]["messages"][0]["error"].startswith("KeyError")
    assert lines[3]["args"]["query"] == "invoice"


@pytest.mark.skipif(os.name == "nt", reason="POSIX permission bits")
def test_log_is_created_owner_only(tmp_path, monkeypatch):
    log = tmp_path / "audit.log"
    monkeypatch.setenv("IMAP_MCP_AUDIT_LOG", str(log))
    old = os.umask(0)  # even a permissive umask must not widen it
    try:
        audit.record("get_email", {}, {"id": "1"})
    finally:
        os.umask(old)
    assert stat.S_IMODE(log.stat().st_mode) == 0o600


def test_log_appends(tmp_path, monkeypatch):
    log = tmp_path / "audit.log"
    monkeypatch.setenv("IMAP_MCP_AUDIT_LOG", str(log))
    audit.record("get_email", {}, {"id": "1"})
    audit.record("get_email", {}, {"id": "2"})
    ids = [json.loads(line)["messages"][0]["id"] for line in log.read_text().splitlines()]
    assert ids == ["1", "2"]
