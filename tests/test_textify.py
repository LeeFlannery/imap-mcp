import base64

import pytest

from imap_mcp.textify import decode_part, html_to_text


def test_keeps_visible_text_with_paragraphs_and_entities():
    html = "<html><body><p>Hi &amp; welcome,</p><p>Line one<br>Line two</p></body></html>"
    assert html_to_text(html) == "Hi & welcome,\n\nLine one\nLine two"


def test_drops_head_scripts_and_styles():
    html = (
        "<html><head><title>Subject</title><style>p{color:red}</style></head>"
        "<body><script>steal()</script><p>Body</p><noscript>shown</noscript></body></html>"
    )
    assert html_to_text(html) == "Body\nshown"


@pytest.mark.parametrize(
    "hidden",
    [
        '<div style="display:none">X</div>',
        '<div style="DISPLAY: NONE !important">X</div>',
        '<span style="visibility:hidden">X</span>',
        '<div style="mso-hide:all">X</div>',
        '<span style="font-size:0">X</span>',
        '<span style="color:#fff; font-size: 0px">X</span>',
        '<div style="max-height:0;overflow:hidden">X</div>',
        '<div style="opacity:0">X</div>',
        "<div hidden>X</div>",
        '<div style="display:none"><p>deep <b>X</b></p></div>',
    ],
)
def test_drops_text_a_person_cannot_see(hidden):
    # Hidden text would reach the model while staying invisible to the reader.
    assert html_to_text(f"<p>before</p>{hidden}<p>after</p>") == "before\n\nafter"


def test_keeps_small_but_visible_text():
    assert html_to_text('<span style="font-size:0.8em">fine print</span>') == "fine print"


def test_links_show_their_target_once():
    html = (
        '<a href="https://example.com/pay">Pay now</a> '
        '<a href="https://example.com">https://example.com</a> '
        '<a href="mailto:a@example.com">a@example.com</a> '
        '<a href="javascript:evil()">click</a>'
    )
    assert html_to_text(html) == (
        "Pay now (https://example.com/pay) https://example.com a@example.com click"
    )


def test_lists_and_tables():
    html = "<ul><li>one<li>two</ul><table><tr><td>a<td>b</tr><tr><td>c</td></tr></table>"
    assert html_to_text(html) == "- one\n- two\n\na b\n\nc"


def test_unclosed_and_broken_markup_does_not_lose_text():
    assert html_to_text("<p>open <b>bold <p>next</div></span>") == "open bold\nnext"
    assert html_to_text("<div style='display:none'>never closed") == ""
    assert html_to_text("plain text, no tags") == "plain text, no tags"
    assert html_to_text("") == ""


def test_decode_base64_cut_mid_way():
    raw = base64.b64encode("héllo wörld".encode())
    assert decode_part(raw, "BASE64", "utf-8", partial=False) == "héllo wörld"
    assert decode_part(raw[:9], "base64", "utf-8", partial=True) == "héllo"


def test_decode_quoted_printable_cut_mid_escape():
    assert decode_part(b"caf=C3=A9 =C3", "quoted-printable", "utf-8", partial=True) == "café "
    assert decode_part(b"caf=C3=A9 =", "quoted-printable", "utf-8", partial=True) == "café "


def test_decode_charset_and_cut_multibyte_character():
    assert decode_part("grüße".encode("latin-1"), "8bit", "ISO-8859-1", False) == "grüße"
    assert decode_part("grüße".encode()[:-2], "8bit", "utf-8", partial=True) == "grü"


@pytest.mark.parametrize("charset", ["x-unknown", "rot13", ""])
def test_decode_unknown_or_non_text_charset_falls_back_to_utf8(charset):
    assert decode_part(b"hello", "7bit", charset, partial=False) == "hello"
