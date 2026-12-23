import datetime as dt

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from imap_mcp import imap, server


def test_parse_since():
    assert server._parse_since(None) is None
    assert server._parse_since("2026-07-01") == dt.date(2026, 7, 1)
    with pytest.raises(ValueError):
        server._parse_since("July 1st")


def test_targets(config):
    assert [a.key for a in server._targets(None)] == ["alpha", "gmailish"]
    assert [a.key for a in server._targets("alpha")] == ["alpha"]
    assert server._targets("off") == []  # disabled account resolves to nothing
    with pytest.raises(KeyError):
        server._targets("nope")


def test_list_accounts_statuses(config, monkeypatch):
    class Box:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def open_box(account):
        if account.key == "gmailish":
            raise ConnectionRefusedError("nope")
        return Box()

    monkeypatch.setenv("ALPHA_PW", "pw")
    monkeypatch.setenv("BETA_PW", "pw")
    monkeypatch.setattr(imap, "open_box", open_box)

    status = {e["account"]: e["status"] for e in server.list_accounts()}
    assert status == {
        "alpha": "ok",
        "gmailish": "unreachable: ConnectionRefusedError",
        "off": "disabled",
    }

    monkeypatch.delenv("ALPHA_PW")
    status = {e["account"]: e["status"] for e in server.list_accounts()}
    assert status["alpha"] == "no-credential"


def test_list_emails_merges_and_sorts(config, monkeypatch):
    def fetch_rows(account, **kwargs):
        return {
            "alpha": [
                {"account": "alpha", "id": "1", "date": "2026-07-01T00:00:00+00:00"},
                {"account": "alpha", "id": "2", "date": "2026-07-03T00:00:00+00:00"},
            ],
            "gmailish": [
                {"account": "gmailish", "id": "9", "date": "2026-07-02T00:00:00+00:00"},
            ],
        }[account.key]

    monkeypatch.setattr(imap, "fetch_rows", fetch_rows)
    rows = server.list_emails()
    assert [(r["account"], r["id"]) for r in rows] == [
        ("alpha", "2"),
        ("gmailish", "9"),
        ("alpha", "1"),
    ]


def test_list_emails_single_account_passes_filters(config, monkeypatch):
    seen = {}

    def fetch_rows(account, **kwargs):
        seen[account.key] = kwargs
        return []

    monkeypatch.setattr(imap, "fetch_rows", fetch_rows)
    server.list_emails(account="alpha", since="2026-07-01", unread_only=True, limit=5)
    assert seen == {
        "alpha": {
            "folder": "INBOX",
            "since": dt.date(2026, 7, 1),
            "unread_only": True,
            "limit": 5,
        },
    }


def test_list_emails_account_failure_is_isolated(config, monkeypatch):
    def fetch_rows(account, **kwargs):
        if account.key == "alpha":
            raise TimeoutError("slow server")
        return [{"account": account.key, "id": "1", "date": "2026-07-01T00:00:00+00:00"}]

    monkeypatch.setattr(imap, "fetch_rows", fetch_rows)
    rows = server.list_emails()
    errors = [r for r in rows if "error" in r]
    assert errors == [{"account": "alpha", "error": "TimeoutError: slow server"}]
    assert [r["account"] for r in rows if "error" not in r] == ["gmailish"]


def test_search_emails_passes_query(config, monkeypatch):
    seen = {}

    def fetch_rows(account, **kwargs):
        seen[account.key] = kwargs
        return []

    monkeypatch.setattr(imap, "fetch_rows", fetch_rows)
    server.search_emails("invoice", since="2026-07-01", limit=10)
    assert set(seen) == {"alpha", "gmailish"}
    assert seen["alpha"] == {
        "folder": None,  # all folders by default
        "query": "invoice",
        "since": dt.date(2026, 7, 1),
        "limit": 10,
    }


def test_search_emails_single_folder(config, monkeypatch):
    seen = {}

    def fetch_rows(account, **kwargs):
        seen[account.key] = kwargs["folder"]
        return []

    monkeypatch.setattr(imap, "fetch_rows", fetch_rows)
    server.search_emails("invoice", account="alpha", folder="Sent")
    assert seen == {"alpha": "Sent"}


def test_list_folders(config, monkeypatch):
    monkeypatch.setattr(imap, "list_folders", lambda a: [f"{a.key}-INBOX"])
    assert server.list_folders("alpha") == ["alpha-INBOX"]


def test_get_email_found(config, monkeypatch):
    monkeypatch.setattr(
        imap, "fetch_one", lambda a, uid, folder: {"account": a.key, "id": uid, "folder": folder}
    )
    assert server.get_email("alpha", "42", "INBOX") == {
        "account": "alpha",
        "id": "42",
        "folder": "INBOX",
    }
    assert server.get_email("alpha", "42", "Sent")["folder"] == "Sent"


def test_get_email_requires_folder():
    import asyncio

    tools = {t.name: t for t in asyncio.run(server.mcp.list_tools())}
    assert "folder" in tools["get_email"].input_schema["required"]


def test_get_email_not_found(config, monkeypatch):
    monkeypatch.setattr(imap, "fetch_one", lambda a, uid, folder: None)
    assert server.get_email("alpha", "42", "INBOX")["error"] == "not found in INBOX"
    assert server.get_email("alpha", "42", "Sent")["error"] == "not found in Sent"


def test_all_tools_registered():
    import asyncio

    tools = {t.name for t in asyncio.run(server.mcp.list_tools())}
    assert tools == {
        "list_accounts",
        "list_folders",
        "list_emails",
        "search_emails",
        "get_email",
        "save_attachment",
    }


def test_save_attachment_disabled_without_dir(config, monkeypatch):
    monkeypatch.delenv("IMAP_MCP_ATTACHMENT_DIR", raising=False)
    called = []
    monkeypatch.setattr(imap, "save_attachment", lambda *a: called.append(a))
    out = server.save_attachment("alpha", "42", 0, "INBOX")
    assert "disabled" in out["error"]
    assert called == []


def test_save_attachment_uses_dir(config, monkeypatch, tmp_path):
    monkeypatch.setenv("IMAP_MCP_ATTACHMENT_DIR", str(tmp_path))
    seen = {}

    def save(a, uid, index, folder, dest, max_bytes):
        seen.update(account=a.key, uid=uid, index=index, folder=folder, dest=dest)
        seen["max_bytes"] = max_bytes
        return {"path": str(dest / "f.pdf"), "filename": "f.pdf"}

    monkeypatch.setattr(imap, "save_attachment", save)
    out = server.save_attachment("alpha", "42", 1, "Sent")
    assert seen == {
        "account": "alpha",
        "uid": "42",
        "index": 1,
        "folder": "Sent",
        "dest": tmp_path,
        "max_bytes": 25 * 1024 * 1024,
    }
    assert out["path"] == str(tmp_path / "f.pdf")
    assert (out["account"], out["folder"], out["id"]) == ("alpha", "Sent", "42")


def test_save_attachment_errors(config, monkeypatch, tmp_path):
    monkeypatch.setenv("IMAP_MCP_ATTACHMENT_DIR", str(tmp_path))

    def bad_index(*a):
        raise IndexError("index 3 is out of range")

    monkeypatch.setattr(imap, "save_attachment", bad_index)
    out = server.save_attachment("alpha", "42", 3, "INBOX")
    assert out["error"] == "IndexError: index 3 is out of range"
    monkeypatch.setattr(imap, "save_attachment", lambda *a: None)
    assert server.save_attachment("alpha", "42", 0, "Sent")["error"] == "not found in Sent"


def test_disabled_account_is_refused(config, monkeypatch, tmp_path):
    monkeypatch.setenv("IMAP_MCP_ATTACHMENT_DIR", str(tmp_path))
    called = []
    monkeypatch.setattr(imap, "save_attachment", lambda *a: called.append(a))
    monkeypatch.setattr(imap, "fetch_one", lambda *a: called.append(a))
    monkeypatch.setattr(imap, "list_folders", lambda *a: called.append(a))
    assert "disabled" in server.save_attachment("off", "42", 0, "INBOX")["error"]
    with pytest.raises(ToolError, match="PermissionError: account 'off' is disabled"):
        server.get_email("off", "42", "INBOX")
    with pytest.raises(ToolError, match="PermissionError: account 'off' is disabled"):
        server.list_folders("off")
    assert called == []


def test_get_email_rejects_uid_ranges(config, monkeypatch):
    monkeypatch.setattr(imap, "fetch_one", lambda *a: pytest.fail("must not fetch"))
    with pytest.raises(ToolError, match="ValueError: id must be a single numeric IMAP UID"):
        server.get_email("alpha", "1:*", "INBOX")


def test_save_attachment_os_error_is_reported_and_audited(config, monkeypatch, tmp_path):
    import json

    log = tmp_path / "audit.log"
    monkeypatch.setenv("IMAP_MCP_AUDIT_LOG", str(log))
    monkeypatch.setenv("IMAP_MCP_ATTACHMENT_DIR", str(tmp_path))

    def too_long(*a):
        raise FileNotFoundError("path too long")

    monkeypatch.setattr(imap, "save_attachment", too_long)
    out = server.save_attachment("alpha", "42", 0, "INBOX")
    assert out["error"] == "FileNotFoundError: path too long"
    assert json.loads(log.read_text(encoding="utf-8"))["messages"][0]["error"] == out["error"]


def test_disabled_account_is_refused_and_audited(config, monkeypatch, tmp_path):
    import json

    log = tmp_path / "audit.log"
    monkeypatch.setenv("IMAP_MCP_AUDIT_LOG", str(log))
    monkeypatch.setattr(imap, "fetch_one", lambda *a: pytest.fail("must not fetch"))
    monkeypatch.setattr(imap, "list_folders", lambda *a: pytest.fail("must not log in"))
    with pytest.raises(ToolError, match="disabled"):
        server.get_email("off", "42", "INBOX")
    with pytest.raises(ToolError, match="disabled"):
        server.list_folders("off")
    lines = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert [e["messages"][0]["error"] for e in lines] == [
        "PermissionError: account 'off' is disabled",
        "PermissionError: account 'off' is disabled",
    ]


def test_save_attachment_limit_from_env(config, monkeypatch, tmp_path):
    monkeypatch.setenv("IMAP_MCP_ATTACHMENT_DIR", str(tmp_path))
    seen = []
    monkeypatch.setattr(imap, "save_attachment", lambda *a: seen.append(a[-1]) or {})
    monkeypatch.setenv("IMAP_MCP_ATTACHMENT_MAX_MB", "0.5")
    server.save_attachment("alpha", "42", 0, "INBOX")
    assert seen == [512 * 1024]
    for bad in ("0", "-3", "lots"):
        monkeypatch.setenv("IMAP_MCP_ATTACHMENT_MAX_MB", bad)
        assert server.save_attachment("alpha", "42", 0, "INBOX")["error"].startswith("ValueError")
    assert len(seen) == 1


def test_save_attachment_refuses_relative_dir(config, monkeypatch):
    monkeypatch.setenv("IMAP_MCP_ATTACHMENT_DIR", "attachments")
    monkeypatch.setattr(imap, "save_attachment", lambda *a: pytest.fail("must not save"))
    out = server.save_attachment("alpha", "42", 0, "INBOX")
    assert "absolute" in out["error"]


def test_save_attachment_requires_folder():
    import inspect

    assert inspect.signature(server.save_attachment).parameters["folder"].default is (
        inspect.Parameter.empty
    )


def test_server_version_matches_pyproject():
    import tomllib
    from pathlib import Path

    from imap_mcp.server import mcp

    pyproject = tomllib.loads((Path(__file__).parents[1] / "pyproject.toml").read_text())
    assert mcp.version == pyproject["project"]["version"]


@pytest.mark.parametrize(
    ("asked", "used"), [(-1, 1), (0, 1), (1, 1), (25, 25), (200, 200), (201, 200), (10**9, 200)]
)
@pytest.mark.parametrize("tool", ["list_emails", "search_emails"])
def test_limit_is_clamped_to_1_through_200(config, monkeypatch, tool, asked, used):
    # A negative limit used to fetch nearly every message in the folder.
    seen = []

    def fetch_rows(account, **kwargs):
        seen.append(kwargs["limit"])
        return []

    monkeypatch.setattr(imap, "fetch_rows", fetch_rows)
    args = {"query": "x"} if tool == "search_emails" else {}
    getattr(server, tool)(account="alpha", limit=asked, **args)
    assert seen == [used]
