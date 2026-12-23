"""Attachment metadata from canned IMAP BODYSTRUCTURE responses (no network, no real mail)."""

import pytest

from imap_mcp.bodystructure import (
    MAX_ATTACHMENTS,
    MAX_NAME_CHARS,
    TextPart,
    attachments_from_fetch,
    parse_sexp,
    summarize,
    text_part,
)


def atts(structure) -> list[dict]:
    """Reported attachments of a BODYSTRUCTURE given as text."""
    return summarize(parse_sexp(structure)).attachments


def wrap(structure: str, uid: int = 7) -> list:
    return [f"1 (UID {uid} BODYSTRUCTURE {structure})".encode()]


PLAIN = '("TEXT" "PLAIN" ("CHARSET" "UTF-8") NIL NIL "7BIT" 120 4 NIL NIL NIL)'
HTML = '("TEXT" "HTML" ("CHARSET" "UTF-8") NIL NIL "QUOTED-PRINTABLE" 900 20 NIL NIL NIL)'
PDF = (
    '("APPLICATION" "PDF" ("NAME" "report.pdf") NIL NIL "BASE64" 4096 NIL '
    '("ATTACHMENT" ("FILENAME" "report.pdf")) NIL NIL)'
)


def test_plain_message_has_no_attachments():
    assert atts(PLAIN) == []


def test_nested_multipart_finds_attachment():
    mixed = (
        f'(({PLAIN} {HTML} "ALTERNATIVE" ("BOUNDARY" "b2") NIL NIL NIL) {PDF} "MIXED" NIL NIL NIL)'
    )
    assert atts(mixed) == [
        {
            "index": 0,
            "filename": "report.pdf",
            "content_type": "application/pdf",
            "encoded_size": 4096,
        }
    ]


def test_deeply_nested_multipart():
    inner = f'({PDF} "MIXED" NIL NIL NIL)'
    outer = f'(({PLAIN} {inner} "RELATED" NIL NIL NIL) "MIXED" NIL NIL NIL)'
    assert [a["filename"] for a in atts(outer)] == ["report.pdf"]


def test_inline_image_with_content_id_only_is_not_an_attachment():
    image = (
        '("IMAGE" "PNG" ("NAME" NIL) "<cid1@example.com>" NIL "BASE64" 300 NIL '
        '("INLINE" NIL) NIL NIL)'
    )
    # Inline, no filename: a signature or body image, not an attachment.
    assert atts(f'({PLAIN} {image} "RELATED" NIL NIL NIL)') == []
    # get_email still lists it (it has a Content-ID), so the next attachment is index 1.
    mixed = f'(({PLAIN} {image} "RELATED" NIL NIL NIL) {PDF} "MIXED" NIL NIL NIL)'
    assert [(a["index"], a["filename"]) for a in atts(mixed)] == [(1, "report.pdf")]


def test_non_text_part_with_filename_and_no_disposition_is_an_attachment():
    part = '("IMAGE" "JPEG" ("NAME" "photo.jpg") NIL NIL "BASE64" 2048 NIL NIL NIL NIL)'
    assert atts(f'({PLAIN} {part} "MIXED" NIL NIL NIL)') == [
        {"index": 0, "filename": "photo.jpg", "content_type": "image/jpeg", "encoded_size": 2048}
    ]


def test_text_part_with_attachment_disposition_counts():
    part = (
        '("TEXT" "CSV" ("CHARSET" "UTF-8") NIL NIL "7BIT" 55 3 NIL '
        '("ATTACHMENT" ("FILENAME" "data.csv")) NIL NIL)'
    )
    assert [a["filename"] for a in atts(f'({PLAIN} {part} "MIXED" NIL NIL NIL)')] == ["data.csv"]


def test_text_part_with_filename_but_no_disposition_is_body_text():
    part = '("TEXT" "PLAIN" ("NAME" "body.txt") NIL NIL "7BIT" 10 1 NIL NIL NIL NIL)'
    assert atts(part) == []
    # Named, so get_email lists it: it still takes index 0.
    assert [a["index"] for a in atts(f'({part} {PDF} "MIXED" NIL NIL NIL)')] == [1]


def test_attached_message_and_the_attachments_inside_it_are_listed_in_get_email_order():
    forwarded = (
        '("MESSAGE" "RFC822" ("NAME" "fwd.eml") NIL NIL "7BIT" 5000 '
        f"(NIL NIL NIL NIL NIL NIL NIL NIL NIL NIL) ({PDF}) 80 NIL "
        '("ATTACHMENT" ("FILENAME" "fwd.eml")) NIL NIL)'
    )
    result = atts(f'({PLAIN} {forwarded} "MIXED" NIL NIL NIL)')
    # Message.walk() (and so get_email) visits the attached message, then its parts.
    assert [(a["index"], a["filename"], a["content_type"]) for a in result] == [
        (0, "fwd.eml", "message/rfc822"),
        (1, "report.pdf", "application/pdf"),
    ]


def test_unnamed_attached_message_is_counted_but_not_reported():
    forwarded = (
        '("MESSAGE" "RFC822" NIL NIL NIL "7BIT" 5000 '
        f'(NIL NIL NIL NIL NIL NIL NIL NIL NIL NIL) ({PLAIN} {PDF} "MIXED" NIL NIL NIL) 80 '
        "NIL NIL NIL NIL)"
    )
    result = atts(f'({PLAIN} {forwarded} "MIXED" NIL NIL NIL)')
    assert [(a["index"], a["filename"]) for a in result] == [(1, "report.pdf")]


def test_rfc2231_extended_filename():
    part = (
        '("APPLICATION" "PDF" NIL NIL NIL "BASE64" 10 NIL '
        '("ATTACHMENT" ("FILENAME*" "utf-8\'\'r%C3%A9sum%C3%A9.pdf")) NIL NIL)'
    )
    assert atts(part)[0]["filename"] == "résumé.pdf"


def test_rfc2231_continuations():
    part = (
        '("APPLICATION" "PDF" NIL NIL NIL "BASE64" 10 NIL '
        '("ATTACHMENT" ("FILENAME*0*" "utf-8\'\'long%20na" "FILENAME*1*" "me%20" '
        '"FILENAME*2" "x.pdf")) NIL NIL)'
    )
    assert atts(part)[0]["filename"] == "long name x.pdf"


def test_rfc2047_encoded_filename():
    part = (
        '("APPLICATION" "PDF" NIL NIL NIL "BASE64" 10 NIL '
        '("ATTACHMENT" ("FILENAME" "=?UTF-8?B?w6l0w6kucGRm?=")) NIL NIL)'
    )
    assert atts(part)[0]["filename"] == "été.pdf"


def test_rfc2047_with_bad_charset_does_not_crash():
    part = (
        '("APPLICATION" "PDF" NIL NIL NIL "BASE64" 10 NIL '
        '("ATTACHMENT" ("FILENAME" "=?no-such-charset?Q?abc?=")) NIL NIL)'
    )
    assert len(atts(part)) == 1


def test_name_falls_back_to_content_type_name_param():
    part = (
        '("APPLICATION" "ZIP" ("NAME" "a.zip") NIL NIL "BASE64" 9 NIL ("ATTACHMENT" NIL) NIL NIL)'
    )
    assert atts(part)[0]["filename"] == "a.zip"


def test_unnamed_attachment_without_content_id_is_not_listed_like_get_email():
    # imap-tools skips a part with no file name, no Content-ID and no message type, so
    # get_email has no index for it and save_attachment can't reach it.
    part = '("APPLICATION" "ZIP" NIL NIL NIL "BASE64" 9 NIL ("ATTACHMENT" NIL) NIL NIL)'
    assert atts(part) == []


def test_unnamed_attachment_with_content_id_has_empty_name():
    part = '("APPLICATION" "ZIP" NIL "<z@x>" NIL "BASE64" 9 NIL ("ATTACHMENT" NIL) NIL NIL)'
    assert atts(part) == [
        {"index": 0, "filename": "", "content_type": "application/zip", "encoded_size": 9}
    ]


def test_names_truncated_and_control_characters_removed():
    name = "a" * 500
    part = (
        '("APPLICATION" "PDF" NIL NIL NIL "BASE64" 10 NIL '
        f'("ATTACHMENT" ("FILENAME" "{name}")) NIL NIL)'
    )
    assert len(atts(part)[0]["filename"]) == MAX_NAME_CHARS
    evil = (
        '("APPLICATION" "PDF" NIL NIL NIL "BASE64" 10 NIL '
        '("ATTACHMENT" ("FILENAME" "a\x07b\u202ec")) NIL NIL)'
    )
    assert "\x07" not in atts(evil)[0]["filename"]


def test_attachment_list_is_capped_and_says_so():
    parts = " ".join(PDF for _ in range(MAX_ATTACHMENTS + 15))
    summary = summarize(parse_sexp(f'({parts} "MIXED" NIL NIL NIL)'))
    assert len(summary.attachments) == MAX_ATTACHMENTS
    assert summary.truncated is True
    assert [a["index"] for a in summary.attachments] == list(range(MAX_ATTACHMENTS))


def test_exactly_the_cap_is_not_truncated():
    parts = " ".join(PDF for _ in range(MAX_ATTACHMENTS))
    summary = summarize(parse_sexp(f'({parts} "MIXED" NIL NIL NIL)'))
    assert len(summary.attachments) == MAX_ATTACHMENTS
    assert summary.truncated is False


def test_quoted_string_escapes():
    part = (
        '("APPLICATION" "PDF" NIL NIL NIL "BASE64" 10 NIL '
        '("ATTACHMENT" ("FILENAME" "say \\"hi\\".pdf")) NIL NIL)'
    )
    assert atts(part)[0]["filename"] == 'say "hi".pdf'


def test_fetch_response_maps_uid_to_attachments():
    data = [
        f"1 (UID 7 BODYSTRUCTURE {PLAIN})".encode(),
        f'2 (UID 8 BODYSTRUCTURE ({PLAIN} {PDF} "MIXED" NIL NIL NIL))'.encode(),
    ]
    result = attachments_from_fetch(data)
    assert result["7"].attachments == []
    assert [a["filename"] for a in result["8"].attachments] == ["report.pdf"]


def test_fetch_response_with_imaplib_literal_split():
    # imaplib hands a {n} literal as a (head, literal) tuple followed by the remainder.
    data = [
        (
            b'1 (UID 9 BODYSTRUCTURE (("APPLICATION" "PDF" ("NAME" {7}',
            b"lit.pdf",
        ),
        b') NIL NIL "BASE64" 10 NIL ("ATTACHMENT" ("FILENAME" "lit.pdf")) NIL NIL) "MIXED"))',
    ]
    assert attachments_from_fetch(data)["9"].attachments[0]["filename"] == "lit.pdf"


def test_fetch_response_uid_after_bodystructure_and_flags():
    data = [f"1 (FLAGS (\\Seen) BODYSTRUCTURE {PDF} UID 11)".encode()]
    assert attachments_from_fetch(data)["11"].attachments[0]["filename"] == "report.pdf"


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "(",
        "((((",
        '("TEXT" "PLAIN"',
        "NIL",
        '("APPLICATION")',
        '("APPLICATION" "PDF" "notalist" NIL NIL "BASE64" "notanint" NIL "notalist" NIL NIL)',
        '(("APPLICATION" "PDF") "MIXED")',
        "{99}",
        '"unterminated',
        "(" * 5000 + ")" * 5000,
    ],
)
def test_malformed_structures_are_unknown_not_empty_and_do_not_raise(bad):
    data = [f"1 (UID 5 BODYSTRUCTURE {bad})".encode()]
    assert attachments_from_fetch(data) == {"5": None}


def test_unparseable_text_before_uid_is_unreadable_and_skipped():
    assert attachments_from_fetch([b"1 (BODYSTRUCTURE ((("]) == {}


def test_response_without_bodystructure_is_ignored():
    # An unsolicited FETCH (another client changed flags) is not an answer to our lookup.
    assert attachments_from_fetch([b"1 (UID 5 FLAGS (\\Seen))"]) == {}


def test_unsolicited_fetch_after_the_reply_does_not_erase_it():
    data = [
        f"1 (UID 9 BODYSTRUCTURE {PDF})".encode(),
        b"1 (UID 9 FLAGS (\\Seen) MODSEQ (12))",
    ]
    assert [a["filename"] for a in attachments_from_fetch(data)["9"].attachments] == ["report.pdf"]


def test_unreadable_duplicate_does_not_erase_a_read_structure():
    data = [f"1 (UID 9 BODYSTRUCTURE {PDF})".encode(), b"1 (UID 9 BODYSTRUCTURE ((("]
    assert attachments_from_fetch(data)["9"].attachments[0]["filename"] == "report.pdf"


def test_summarize_distinguishes_unknown_from_none_found():
    assert atts(PLAIN) == []
    assert summarize(None) is None
    assert summarize(["x"]) is None


def test_garbage_items_are_skipped():
    assert attachments_from_fetch([None, b")", b"garbage", 42]) == {}
    assert attachments_from_fetch(None) == {}


# --- The text part a list snippet is read from ---------------------------------------------

LATIN_B64 = '("TEXT" "PLAIN" ("CHARSET" "ISO-8859-1") NIL NIL "BASE64" 120 4 NIL NIL NIL)'
TEXT_FILE = (
    '("TEXT" "PLAIN" ("NAME" "notes.txt") NIL NIL "7BIT" 10 1 NIL '
    '("ATTACHMENT" ("FILENAME" "notes.txt")) NIL NIL)'
)


def tp(structure) -> TextPart | None:
    return text_part(parse_sexp(structure))


def test_single_part_body_is_section_1():
    assert tp(PLAIN) == TextPart("1", "plain", "7bit", "UTF-8")


def test_alternative_prefers_plain_wherever_it_is():
    assert tp(f'({HTML} {PLAIN} "ALTERNATIVE" NIL NIL NIL)').section == "2"
    assert tp(f'({PLAIN} {HTML} "ALTERNATIVE" NIL NIL NIL)').section == "1"


def test_nested_alternative_inside_mixed():
    structure = f'(({PLAIN} {HTML} "ALTERNATIVE" NIL NIL NIL) {PDF} "MIXED" NIL NIL NIL)'
    assert tp(structure) == TextPart("1.1", "plain", "7bit", "UTF-8")


def test_html_only_mail_uses_the_html_part():
    assert tp(f'({HTML} {PDF} "MIXED" NIL NIL NIL)') == TextPart(
        "1", "html", "quoted-printable", "UTF-8"
    )


def test_encoding_and_charset_come_from_the_part():
    assert tp(LATIN_B64) == TextPart("1", "plain", "base64", "ISO-8859-1")


def test_attached_text_files_and_attached_messages_are_not_the_body():
    assert tp(f'({TEXT_FILE} {HTML} "MIXED" NIL NIL NIL)').section == "2"
    message = (
        f'("MESSAGE" "RFC822" NIL NIL NIL "7BIT" 500 (NIL NIL NIL NIL NIL NIL NIL NIL NIL NIL) '
        f"{PLAIN} 10 NIL NIL NIL NIL)"
    )
    assert tp(f'({PDF} {message} "MIXED" NIL NIL NIL)') is None


def test_no_text_part_or_malformed_structure_is_none():
    assert tp(f'({PDF} {PDF} "MIXED" NIL NIL NIL)') is None
    assert text_part(None) is None
    assert text_part(["x"]) is None


def test_summary_carries_the_text_part():
    summary = summarize(parse_sexp(f'({PLAIN} {PDF} "MIXED" NIL NIL NIL)'))
    assert summary.text == TextPart("1", "plain", "7bit", "UTF-8")
