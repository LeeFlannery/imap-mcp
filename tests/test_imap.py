import datetime as dt
import hashlib
from pathlib import Path
from types import SimpleNamespace

import pytest

from imap_mcp import accounts, imap


class FakeFolders:
    """Stands in for MailBox.folder; records every select and its mode."""

    def __init__(self, box):
        self.box = box
        self.selected = []

    def set(self, folder, readonly=False):
        if folder in FakeMailBox.failing:
            raise RuntimeError(f"cannot select {folder}")
        self.selected.append((folder, readonly))
        self.box.current = folder
        return ("OK", [])

    def list(self):
        # (name, flags) or (name, flags, delim); delim defaults to "/"
        return [
            SimpleNamespace(name=f[0], flags=f[1], delim=f[2] if len(f) > 2 else "/")
            for f in FakeMailBox.folders
        ]


class FakeMailBox:
    """Stands in for imap_tools.MailBox; records login/fetch args, no network."""

    instances = []
    messages = []
    folders = [("INBOX", ())]
    failing = set()

    def __init__(self, host, port=993):
        self.host = host
        self.port = port
        self.login_args = None
        self.fetch_kwargs = None
        self.logged_out = False
        self.current = None
        self.fetches = []
        self.folder = FakeFolders(self)
        FakeMailBox.instances.append(self)

    def login(self, email, password, initial_folder="INBOX"):
        self.login_args = (email, password, initial_folder)
        return self

    def fetch(self, criteria, **kwargs):
        self.fetch_criteria = criteria
        self.fetch_kwargs = kwargs
        msgs = FakeMailBox.messages
        if isinstance(msgs, dict):  # per-folder messages
            msgs = msgs.get(self.current, [])
        if kwargs.get("headers_only"):
            msgs = [SimpleNamespace(**{**vars(m), "text": "", "html": ""}) for m in msgs]
        self.fetches.append((self.current, kwargs))
        return iter(msgs)

    def logout(self):
        self.logged_out = True


@pytest.fixture(autouse=True)
def fake_mailbox(monkeypatch):
    FakeMailBox.instances = []
    FakeMailBox.messages = []
    FakeMailBox.folders = [("INBOX", ())]
    FakeMailBox.failing = set()
    monkeypatch.setattr(imap, "MailBox", FakeMailBox)


def fake_msg(**overrides):
    base = dict(
        uid="42",
        from_="sender@example.com",
        to=("rcpt@example.com",),
        cc=(),
        subject="Hello",
        date=dt.datetime(2026, 7, 30, 12, 0, tzinfo=dt.UTC),
        flags=("\\Seen",),
        text="line one\nline two",
        html="",
        headers={"message-id": ["<abc@example.com>"]},
        attachments=(),
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def msg_on(uid, day, mid=None):
    """A message dated 2026-07-<day> with its own Message-ID."""
    return fake_msg(
        uid=uid,
        date=dt.datetime(2026, 7, day, tzinfo=dt.UTC),
        headers={"message-id": [mid or f"<{uid}@example.com>"]},
    )


def test_open_box_requires_password(config):
    alpha = accounts.get_account("alpha")
    with pytest.raises(RuntimeError, match="ALPHA_PW"), imap.open_box(alpha):
        pass


def test_open_box_logs_in_and_out(config, monkeypatch):
    monkeypatch.setenv("ALPHA_PW", "s3cret")
    with imap.open_box(accounts.get_account("alpha")) as box:
        assert box.login_args == ("alpha@example.com", "s3cret", None)
        assert box.folder.selected == [("INBOX", True)]
        assert (box.host, box.port) == ("imap.example.com", 1993)
        assert not box.logged_out
    assert box.logged_out


def test_open_box_strips_spaces_for_gmail_only(config, monkeypatch):
    monkeypatch.setenv("BETA_PW", "abcd efgh ijkl mnop")
    with imap.open_box(accounts.get_account("gmailish")) as box:
        assert box.login_args[1] == "abcdefghijklmnop"

    monkeypatch.setenv("ALPHA_PW", "pass with spaces")
    with imap.open_box(accounts.get_account("alpha")) as box:
        assert box.login_args[1] == "pass with spaces"


def test_open_box_logs_out_when_select_fails(config, monkeypatch):
    monkeypatch.setenv("ALPHA_PW", "pw")
    FakeMailBox.failing = {"Nope"}
    with pytest.raises(RuntimeError), imap.open_box(accounts.get_account("alpha"), "Nope"):
        pass
    assert FakeMailBox.instances[-1].logged_out


def test_open_box_without_folder_selects_nothing(config, monkeypatch):
    monkeypatch.setenv("ALPHA_PW", "pw")
    with imap.open_box(accounts.get_account("alpha"), folder=None) as box:
        assert box.folder.selected == []


def test_list_folders_skips_unselectable(config, monkeypatch):
    monkeypatch.setenv("ALPHA_PW", "pw")
    FakeMailBox.folders = [
        ("INBOX", ()),
        ("[Gmail]", ("\\Noselect",)),
        ("Sent", ("\\Sent",)),
        ("Gone", ("\\NonExistent",)),
    ]
    assert imap.list_folders(accounts.get_account("alpha")) == ["INBOX", "Sent"]


def test_list_folders_flags_are_case_insensitive_and_names_unique(config, monkeypatch):
    monkeypatch.setenv("ALPHA_PW", "pw")
    FakeMailBox.folders = [
        ("INBOX", ()),
        ("INBOX", ()),
        ("Parent", ("\\NoSelect",)),
        ("Ghost", ("\\NONEXISTENT",)),
    ]
    assert imap.list_folders(accounts.get_account("alpha")) == ["INBOX"]


def test_date_key_orders_by_real_moment():
    rows = [
        {"id": "late", "date": "2026-07-01T08:30:00+00:00"},
        {"id": "early", "date": "2026-07-01T09:00:00+02:00"},  # 07:00 UTC
        {"id": "naive", "date": "1900-01-01T00:00:00"},
        {"id": "none", "date": None},
    ]
    rows.sort(key=imap.date_key, reverse=True)
    assert [r["id"] for r in rows] == ["late", "early", "naive", "none"]


def test_snippet_collapses_newlines_and_truncates():
    msg = fake_msg(text="a\nb\nc" + "x" * 500)
    snip = imap._snippet(msg)
    assert snip.startswith("a b c")
    assert len(snip) == 200


def test_snippet_falls_back_to_html():
    msg = fake_msg(text="", html="<p>hi</p>")
    assert imap._snippet(msg) == "<p>hi</p>"


def test_row_shape():
    msg = fake_msg(flags=())
    assert imap.row(msg, "alpha", "Sent") == {
        "account": "alpha",
        "folder": "Sent",
        "id": "42",
        "message_id": "<abc@example.com>",
        "from": "sender@example.com",
        "to": ["rcpt@example.com"],
        "subject": "Hello",
        "date": "2026-07-30T12:00:00+00:00",
        "unread": True,
        "snippet": "line one line two",
    }


def test_row_seen_flag_means_read():
    assert imap.row(fake_msg(), "alpha")["unread"] is False


@pytest.mark.parametrize(
    "kwargs, expected",
    [
        (dict(query=None, since=None, unread_only=False), "(ALL)"),
        (dict(query=None, since=dt.date(2026, 7, 1), unread_only=False), "(SINCE 1-Jul-2026)"),
        (dict(query=None, since=None, unread_only=True), "(UNSEEN)"),
    ],
)
def test_criteria_simple(kwargs, expected):
    assert str(imap._criteria(**kwargs)) == expected


def test_criteria_query_matches_from_subject_body():
    crit = str(imap._criteria("invoice", None, False))
    for token in ("FROM", "SUBJECT", "TEXT", "invoice"):
        assert token in crit


def test_criteria_combines_with_and():
    crit = str(imap._criteria("invoice", dt.date(2026, 7, 1), True))
    for token in ("invoice", "SINCE 1-Jul-2026", "UNSEEN"):
        assert token in crit


def test_fetch_rows_never_marks_seen(config, monkeypatch):
    monkeypatch.setenv("ALPHA_PW", "pw")
    FakeMailBox.messages = [fake_msg()]
    rows = imap.fetch_rows(accounts.get_account("alpha"), limit=7)

    assert [r["id"] for r in rows] == ["42"]
    assert (rows[0]["account"], rows[0]["folder"]) == ("alpha", "INBOX")
    box = FakeMailBox.instances[-1]
    assert box.folder.selected == [("INBOX", True)]
    kwargs = box.fetch_kwargs
    assert kwargs["mark_seen"] is False
    assert kwargs["reverse"] is True
    assert kwargs["limit"] == 7


def test_fetch_rows_all_folders_merges_newest_first(config, monkeypatch):
    monkeypatch.setenv("ALPHA_PW", "pw")
    FakeMailBox.folders = [("INBOX", ()), ("Box", ("\\Noselect",)), ("Sent", ())]
    FakeMailBox.messages = {
        "INBOX": [msg_on("1", 1)],
        "Sent": [msg_on("7", 3), msg_on("8", 2)],
    }
    rows = imap.fetch_rows(accounts.get_account("alpha"), folder=None, limit=2)

    assert [(r["folder"], r["id"]) for r in rows] == [("Sent", "7"), ("Sent", "8")]
    box = FakeMailBox.instances[-1]
    # headers pass over every folder, then a body pass only where rows survived
    assert box.folder.selected == [("INBOX", True), ("Sent", True), ("Sent", True)]
    assert [kw.get("headers_only") for _, kw in box.fetches] == [True, True, None]
    assert all(kw["mark_seen"] is False for _, kw in box.fetches)
    assert rows[0]["snippet"] == "line one line two"


def test_fetch_rows_all_folders_skips_virtual_spam_and_trash(config, monkeypatch):
    monkeypatch.setenv("ALPHA_PW", "pw")
    FakeMailBox.folders = [
        ("INBOX", ()),
        ("Starred", ("\\Flagged",)),
        ("Important", ("\\Important",)),
        ("Spam", ("\\Junk",)),
        ("Trash", ("\\Trash",)),
        ("Archive", ("\\Archive",)),
    ]
    imap.fetch_rows(accounts.get_account("alpha"), folder=None)
    picked = [f for f, _ in FakeMailBox.instances[-1].folder.selected]
    assert picked == ["INBOX", "Archive"]


def test_fetch_rows_all_folders_searches_only_all_mail_when_present(config, monkeypatch):
    # Gmail: archived mail lives only in All Mail, which holds everything but
    # spam and trash, so it is searched alone (and labels are not walked).
    monkeypatch.setenv("ALPHA_PW", "pw")
    FakeMailBox.folders = [
        ("INBOX", ()),
        ("Receipts", ()),
        ("[Gmail]", ("\\Noselect", "\\HasChildren")),
        ("[Gmail]/All Mail", ("\\HasNoChildren", "\\all")),
        ("[Gmail]/Starred", ("\\Flagged",)),
        ("[Gmail]/Spam", ("\\Junk",)),
        ("[Gmail]/Trash", ("\\Trash",)),
    ]
    FakeMailBox.messages = {
        "INBOX": [msg_on("1", 1)],
        "[Gmail]/All Mail": [msg_on("90", 2)],  # archived: in no other folder
    }
    rows = imap.fetch_rows(accounts.get_account("alpha"), folder=None)

    assert [(r["folder"], r["id"]) for r in rows] == [("[Gmail]/All Mail", "90")]
    picked = {f for f, _ in FakeMailBox.instances[-1].folder.selected}
    assert picked == {"[Gmail]/All Mail"}


def test_named_folder_still_searches_just_that_folder_on_gmail(config, monkeypatch):
    monkeypatch.setenv("ALPHA_PW", "pw")
    FakeMailBox.folders = [("INBOX", ()), ("[Gmail]/All Mail", ("\\All",))]
    FakeMailBox.messages = {"INBOX": [msg_on("1", 1)]}
    rows = imap.fetch_rows(accounts.get_account("alpha"), folder="INBOX")

    assert [(r["folder"], r["id"]) for r in rows] == [("INBOX", "1")]


def test_fetch_rows_all_folders_skips_trash_by_name_without_flags(config, monkeypatch):
    monkeypatch.setenv("ALPHA_PW", "pw")
    FakeMailBox.folders = [
        ("INBOX", (), "."),
        ("INBOX.Trash", (), "."),
        ("INBOX.Spam", (), "."),
        ("Junk", ()),
        ("Archive/TRASH", ()),
        ("Trash talk", ()),  # only an exact last segment counts
        ("Projects.Junkyard", (), "."),
    ]
    imap.fetch_rows(accounts.get_account("alpha"), folder=None)
    picked = [f for f, _ in FakeMailBox.instances[-1].folder.selected]
    assert picked == ["INBOX", "Trash talk", "Projects.Junkyard"]


@pytest.mark.parametrize(
    "name, delim, leaf",
    [
        ("INBOX.Trash", ".", "trash"),
        ("[Gmail]/Spam", "/", "spam"),
        ("Deleted Items", "/", "deleted items"),
        ("MANILA", "NIL", "manila"),  # flat hierarchy: imap-tools reports "NIL"
        ("Trash", None, "trash"),
    ],
)
def test_leaf(name, delim, leaf):
    assert imap._leaf(name, delim) == leaf


def test_list_folders_still_shows_trash(config, monkeypatch):
    monkeypatch.setenv("ALPHA_PW", "pw")
    FakeMailBox.folders = [("INBOX", ()), ("Trash", ("\\Trash",)), ("Spam", ())]
    assert imap.list_folders(accounts.get_account("alpha")) == ["INBOX", "Trash", "Spam"]


def test_fetch_rows_all_folders_drops_duplicate_message_ids(config, monkeypatch):
    monkeypatch.setenv("ALPHA_PW", "pw")
    FakeMailBox.folders = [("INBOX", ()), ("Archive", ())]
    FakeMailBox.messages = {
        "INBOX": [msg_on("1", 2, mid="<same@x>")],
        "Archive": [msg_on("9", 2, mid="<same@x>"), msg_on("5", 1)],
    }
    rows = imap.fetch_rows(accounts.get_account("alpha"), folder=None)
    assert [(r["folder"], r["id"]) for r in rows] == [("INBOX", "1"), ("Archive", "5")]


def test_fetch_rows_duplicate_keeps_inbox_copy_whatever_folder_order(config, monkeypatch):
    monkeypatch.setenv("ALPHA_PW", "pw")
    FakeMailBox.folders = [("Archive", ()), ("Sent", ()), ("INBOX", ())]
    FakeMailBox.messages = {
        "Archive": [msg_on("9", 2, mid="<same@x>")],
        "Sent": [msg_on("3", 3)],
        "INBOX": [msg_on("1", 2, mid="<same@x>"), msg_on("4", 1)],
    }
    rows = imap.fetch_rows(accounts.get_account("alpha"), folder=None)
    assert [(r["folder"], r["id"]) for r in rows] == [
        ("Sent", "3"),
        ("INBOX", "1"),
        ("INBOX", "4"),
    ]


def test_fetch_rows_folder_failure_is_isolated(config, monkeypatch):
    monkeypatch.setenv("ALPHA_PW", "pw")
    FakeMailBox.folders = [("INBOX", ()), ("Broken", ())]
    FakeMailBox.failing = {"Broken"}
    FakeMailBox.messages = {"INBOX": [fake_msg()]}
    rows = imap.fetch_rows(accounts.get_account("alpha"), folder=None)

    assert [r["id"] for r in rows if "error" not in r] == ["42"]
    assert [r for r in rows if "error" in r] == [
        {"account": "alpha", "folder": "Broken", "error": "RuntimeError: cannot select Broken"}
    ]


def test_fetch_rows_single_folder_failure_raises(config, monkeypatch):
    monkeypatch.setenv("ALPHA_PW", "pw")
    FakeMailBox.failing = {"Nope"}
    with pytest.raises(RuntimeError, match="Nope"):
        imap.fetch_rows(accounts.get_account("alpha"), folder="Nope")


def test_fetch_one_full_message(config, monkeypatch):
    monkeypatch.setenv("ALPHA_PW", "pw")
    FakeMailBox.messages = [fake_msg()]
    msg = imap.fetch_one(accounts.get_account("alpha"), "42", "Sent")

    assert msg == {
        "account": "alpha",
        "folder": "Sent",
        "id": "42",
        "from": "sender@example.com",
        "to": ["rcpt@example.com"],
        "cc": [],
        "subject": "Hello",
        "date": "2026-07-30T12:00:00+00:00",
        "unread": False,
        "message_id": "<abc@example.com>",
        "body": "line one\nline two",
        "attachments": [],
    }
    box = FakeMailBox.instances[-1]
    assert box.folder.selected == [("Sent", True)]
    assert box.fetch_kwargs["mark_seen"] is False


def test_fetch_one_not_found(config, monkeypatch):
    monkeypatch.setenv("ALPHA_PW", "pw")
    FakeMailBox.messages = []
    assert imap.fetch_one(accounts.get_account("alpha"), "42", "INBOX") is None


def att(filename, payload=b"data", content_type="application/pdf"):
    return SimpleNamespace(
        filename=filename, content_type=content_type, size=len(payload), payload=payload
    )


def test_fetch_one_lists_attachments(config, monkeypatch):
    monkeypatch.setenv("ALPHA_PW", "pw")
    FakeMailBox.messages = [fake_msg(attachments=(att("spec.pdf", b"12345"), att("logo.png")))]
    msg = imap.fetch_one(accounts.get_account("alpha"), "42", "INBOX")
    assert msg["attachments"] == [
        {"index": 0, "filename": "spec.pdf", "content_type": "application/pdf", "size": 5},
        {"index": 1, "filename": "logo.png", "content_type": "application/pdf", "size": 4},
    ]


@pytest.mark.parametrize(
    "name, expected",
    [
        ("spec v2.pdf", "spec v2.pdf"),
        ("../../evil.exe", "evil.exe"),
        ("..\\..\\evil.bat", "evil.bat"),
        ("a<b>:c|d?.pdf", "a_b__c_d_.pdf"),
        ("...", "attachment"),
        (None, "attachment"),
    ],
)
def test_safe_filename(name, expected):
    assert imap.safe_filename(name) == expected


def test_save_attachment_writes_inside_dir(config, monkeypatch, tmp_path):
    monkeypatch.setenv("ALPHA_PW", "pw")
    dest = tmp_path / "attachments"
    FakeMailBox.messages = [fake_msg(attachments=(att("x.txt"), att("../../evil.exe", b"MZ")))]
    out = imap.save_attachment(accounts.get_account("alpha"), "42", 1, "Sent", dest)

    path = dest / "alpha-Sent-42-1-evil.exe"
    assert out["path"] == str(path.resolve())
    assert path.read_bytes() == b"MZ"
    assert [p.name for p in dest.iterdir()] == ["alpha-Sent-42-1-evil.exe"]
    assert (out["filename"], out["size"], out["index"]) == ("../../evil.exe", 2, 1)
    box = FakeMailBox.instances[-1]
    assert box.folder.selected == [("Sent", True)]
    assert box.fetch_kwargs["mark_seen"] is False


def test_save_attachment_folder_name_cannot_escape(config, monkeypatch, tmp_path):
    monkeypatch.setenv("ALPHA_PW", "pw")
    dest = tmp_path / "attachments"
    FakeMailBox.messages = [fake_msg(attachments=(att("a.pdf"),))]
    out = imap.save_attachment(accounts.get_account("alpha"), "42", 0, "../../x", dest)
    assert Path(out["path"]).parent == dest.resolve()


def test_save_attachment_bad_index(config, monkeypatch, tmp_path):
    monkeypatch.setenv("ALPHA_PW", "pw")
    dest = tmp_path / "attachments"
    FakeMailBox.messages = [fake_msg(attachments=(att("a.pdf"),))]
    with pytest.raises(IndexError, match="1 attachment"):
        imap.save_attachment(accounts.get_account("alpha"), "42", 3, "INBOX", dest)
    assert not dest.exists()


def test_save_attachment_not_found(config, monkeypatch, tmp_path):
    monkeypatch.setenv("ALPHA_PW", "pw")
    FakeMailBox.messages = []
    assert imap.save_attachment(accounts.get_account("alpha"), "42", 0, "INBOX", tmp_path) is None


def test_save_attachment_keeps_account_and_full_folder(config, monkeypatch, tmp_path):
    monkeypatch.setenv("ALPHA_PW", "pw")
    monkeypatch.setenv("BETA_PW", "pw")
    dest = tmp_path / "attachments"
    FakeMailBox.messages = [fake_msg(attachments=(att("a.pdf"),))]
    one = imap.save_attachment(accounts.get_account("alpha"), "42", 0, "[Gmail]/Sent Mail", dest)
    two = imap.save_attachment(accounts.get_account("gmailish"), "42", 0, "[Gmail]/Sent Mail", dest)
    tag = hashlib.sha256(b"[Gmail]/Sent Mail").hexdigest()[:8]
    assert Path(one["path"]).name == f"alpha-_Gmail__Sent Mail-{tag}-42-0-a.pdf"
    assert Path(two["path"]).name == f"gmailish-_Gmail__Sent Mail-{tag}-42-0-a.pdf"


def test_safe_filename_keeps_extension_when_truncating():
    name = imap.safe_filename("y" * 300 + ".pdf", 80)
    assert len(name) == 80 and name.endswith(".pdf")


def test_save_attachment_long_folder_keeps_uid_and_index(config, monkeypatch, tmp_path):
    monkeypatch.setenv("ALPHA_PW", "pw")
    FakeMailBox.messages = [fake_msg(attachments=(att("a.pdf"),))]
    out = imap.save_attachment(
        accounts.get_account("alpha"), "42", 0, "F" * 300, tmp_path / "attachments"
    )
    tag = hashlib.sha256(b"F" * 300).hexdigest()[:8]
    assert Path(out["path"]).name == f"alpha-{'F' * 51}-{tag}-42-0-a.pdf"


def test_save_attachment_plain_folder_name_unchanged(config, monkeypatch, tmp_path):
    monkeypatch.setenv("ALPHA_PW", "pw")
    FakeMailBox.messages = [fake_msg(attachments=(att("a.pdf"),))]
    out = imap.save_attachment(accounts.get_account("alpha"), "42", 0, "Sent", tmp_path / "a")
    assert Path(out["path"]).name == "alpha-Sent-42-0-a.pdf"


@pytest.mark.parametrize(
    "first, second",
    [
        # Long folders that only differ past the 60-character cut.
        ("Clients/" + "Acme Corporation " * 4 + "Q1", "Clients/" + "Acme Corporation " * 4 + "Q2"),
        # Folders that clean to the same text.
        ("Projects/2026", "Projects_2026"),
        ("Re:Invoices", "Re?Invoices"),
    ],
)
def test_save_attachment_similar_folders_do_not_overwrite(
    config, monkeypatch, tmp_path, first, second
):
    monkeypatch.setenv("ALPHA_PW", "pw")
    dest = tmp_path / "attachments"
    acct = accounts.get_account("alpha")
    FakeMailBox.messages = [fake_msg(attachments=(att("a.pdf", b"one"),))]
    one = imap.save_attachment(acct, "42", 0, first, dest)
    FakeMailBox.messages = [fake_msg(attachments=(att("a.pdf", b"two"),))]
    two = imap.save_attachment(acct, "42", 0, second, dest)
    assert one["path"] != two["path"]
    assert Path(one["path"]).read_bytes() == b"one"
    assert Path(two["path"]).read_bytes() == b"two"


def test_name_part_stays_within_length():
    for text in ("x" * 500, "é" * 500, "a/b" * 100):
        part = imap._name_part(text, 60)
        assert len(part) <= 60
        assert part.isascii()


@pytest.mark.parametrize("uid", ["1:*", "*", "42,43", "", "-1", "4 2", "²", "١٢"])
def test_uid_must_be_single_number(config, monkeypatch, tmp_path, uid):
    monkeypatch.setenv("ALPHA_PW", "pw")
    with pytest.raises(ValueError, match="numeric"):
        imap.fetch_one(accounts.get_account("alpha"), uid, "INBOX")
    with pytest.raises(ValueError, match="numeric"):
        imap.save_attachment(accounts.get_account("alpha"), uid, 0, "INBOX", tmp_path)
    assert FakeMailBox.instances == []  # never even connected


def test_save_attachment_fetches_one_message(config, monkeypatch, tmp_path):
    monkeypatch.setenv("ALPHA_PW", "pw")
    FakeMailBox.messages = [fake_msg(attachments=(att("a.pdf"),))]
    imap.save_attachment(accounts.get_account("alpha"), "42", 0, "INBOX", tmp_path / "a")
    assert FakeMailBox.instances[-1].fetch_kwargs["limit"] == 1


def test_save_attachment_replaces_existing_link(config, monkeypatch, tmp_path):
    import os

    monkeypatch.setenv("ALPHA_PW", "pw")
    dest = tmp_path / "attachments"
    dest.mkdir()
    outside = tmp_path / "important.txt"
    outside.write_bytes(b"keep me")
    os.link(outside, dest / "alpha-INBOX-42-0-a.pdf")
    FakeMailBox.messages = [fake_msg(attachments=(att("a.pdf", b"new"),))]
    imap.save_attachment(accounts.get_account("alpha"), "42", 0, "INBOX", dest)
    assert outside.read_bytes() == b"keep me"
    assert (dest / "alpha-INBOX-42-0-a.pdf").read_bytes() == b"new"
    assert [p.name for p in dest.iterdir()] == ["alpha-INBOX-42-0-a.pdf"]  # no temp left


RAW_EML = (
    b"From: a@example.com\r\nTo: b@example.com\r\nSubject: s\r\nMIME-Version: 1.0\r\n"
    b'Content-Type: multipart/mixed; boundary="B"\r\n\r\n'
    b"--B\r\nContent-Type: text/plain\r\n\r\nhello\r\n"
    b'--B\r\nContent-Type: application/pdf; name="spec.pdf"\r\n'
    b'Content-Disposition: attachment; filename="spec.pdf"\r\n'
    b"Content-Transfer-Encoding: base64\r\n\r\nJVBERi0xLjQ=\r\n"
    b"--B\r\nContent-Type: image/png\r\nContent-ID: <logo>\r\n"
    b"Content-Transfer-Encoding: base64\r\n\r\niVBORw==\r\n"
    b"--B--\r\n"
)


def test_attachment_list_from_real_message():
    from imap_tools import MailMessage

    listed = imap._attachment_list(MailMessage.from_bytes(RAW_EML))
    assert [(a["index"], a["filename"], a["content_type"]) for a in listed] == [
        (0, "spec.pdf", "application/pdf"),
        (1, "", "image/png"),  # inline part without a name
    ]
    assert listed[0]["size"] == len(b"%PDF-1.4")


def test_save_unnamed_attachment_gets_a_name(config, monkeypatch, tmp_path):
    from imap_tools import MailMessage

    monkeypatch.setenv("ALPHA_PW", "pw")
    real = MailMessage.from_bytes(RAW_EML)
    FakeMailBox.messages = [fake_msg(attachments=tuple(real.attachments))]
    out = imap.save_attachment(accounts.get_account("alpha"), "42", 1, "INBOX", tmp_path / "a")
    assert Path(out["path"]).name == "alpha-INBOX-42-1-attachment"
    assert Path(out["path"]).read_bytes().startswith(b"\x89PNG")


def test_save_attachment_replaces_symlink_instead_of_following(config, monkeypatch, tmp_path):
    import os

    monkeypatch.setenv("ALPHA_PW", "pw")
    dest = tmp_path / "attachments"
    dest.mkdir()
    other = dest / "other.txt"
    other.write_bytes(b"keep me")
    try:
        os.symlink(other, dest / "alpha-INBOX-42-0-a.pdf")
    except OSError:
        pytest.skip("creating symlinks needs extra rights on this system")
    FakeMailBox.messages = [fake_msg(attachments=(att("a.pdf", b"new"),))]
    out = imap.save_attachment(accounts.get_account("alpha"), "42", 0, "INBOX", dest)
    assert other.read_bytes() == b"keep me"
    assert Path(out["path"]).name == "alpha-INBOX-42-0-a.pdf"
    assert not Path(out["path"]).is_symlink()


def test_save_attachment_over_limit_writes_nothing(config, monkeypatch, tmp_path):
    monkeypatch.setenv("ALPHA_PW", "pw")
    dest = tmp_path / "attachments"
    FakeMailBox.messages = [fake_msg(attachments=(att("big.pdf", b"x" * 11),))]
    with pytest.raises(ValueError, match="11 bytes, over the 10-byte limit"):
        imap.save_attachment(accounts.get_account("alpha"), "42", 0, "INBOX", dest, 10)
    assert not dest.exists()
    out = imap.save_attachment(accounts.get_account("alpha"), "42", 0, "INBOX", dest, 11)
    assert out["size"] == 11
