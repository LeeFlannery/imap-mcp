import base64
import time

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
        '<div style="display:/* */none">X</div>',
        '<div style="display:none"/>X</div>',
        '<div style="display:none!important;display:block">X</div>',
        '<span style="font:0/0 a">X</span>',
        '<div style="font-size:0"><span style="font-size:2em">X</span></div>',
        '<div style="display:none"><p style="display:block;font-size:14px">X</p></div>',
        '<a style="display:none" href="https://example.com/X">X</a>',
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


# The body MJML 4 generates for one text and one button, attributes trimmed.
MJML = """<!doctype html><html><head><title></title><style>#outlook a{padding:0}</style></head>
<body style="word-spacing:normal;">
<div style="display:none;font-size:1px;max-height:0px;overflow:hidden;">Preview line</div>
<div><!--[if mso | IE]><table><tr><td style="line-height:0px;font-size:0px;"><![endif]-->
<div style="margin:0px auto;max-width:600px;"><table role="presentation"><tbody><tr>
<td style="direction:ltr;font-size:0px;padding:20px 0;text-align:center;">
<div style="font-size:0px;text-align:left;display:inline-block;width:100%;"><table><tbody>
<tr><td style="font-size:0px;padding:10px 25px;">
<div style="font-family:Arial;font-size:13px;line-height:1;">Your invoice is due Friday</div>
</td></tr><tr><td style="font-size:0px;padding:10px 25px;"><table><tr><td>
<a href="https://example.com/pay" style="font-size:13px;mso-padding-alt:0px;">Pay now</a>
</td></tr></table></td></tr></tbody></table></div></td></tr></tbody></table></div></div>
</body></html>"""


def test_keeps_newsletter_text_inside_zero_font_size_wrappers():
    # Email builders put font-size:0 on wrappers and set the real size on the text.
    assert html_to_text(MJML) == "Your invoice is due Friday\n\nPay now (https://example.com/pay)"


@pytest.mark.parametrize(
    "html",
    [
        '<div style="visibility:hidden"><p style="visibility:visible">Seen</p></div>',
        '<div style="font-size:0"><font size="2">Seen</font></div>',
        '<div style="display:none;display:block">Seen</div>',
        '<div style="max-height:0">Seen</div>',  # not clipped without overflow:hidden
        '<a style="mso-hide:all">Seen</a>',  # hidden in Outlook only
    ],
)
def test_keeps_text_css_makes_visible(html):
    assert html_to_text(html) == "Seen"


@pytest.mark.parametrize(
    "html",
    [
        "<html><head><meta charset=utf-8><title>X</title><body><p>Seen</p></body></html>",
        "<html><head><style>p{}</style><p>Seen</p>",
        "<head><title>X</title>Seen",
        '<p style="display:none">X<p>Seen',
        '<p style="display:none">X<div>Seen</div>',
        '<ul><li style="display:none">X<li>Seen</ul>',
        '<dl><dt style="display:none">X<dd>Seen</dl>',
        '<table><tr><td style="display:none">X<td>Seen</table>',
        '<table><tr style="display:none"><td>X<tr><td>Seen</table>',
        '<a style="display:none">X<a>Seen</a>',
    ],
)
def test_hiding_ends_where_html_closes_an_unclosed_tag(html):
    assert html_to_text(html).removeprefix("- ") == "Seen"


def test_a_stray_end_tag_in_a_cell_does_not_reveal_hidden_text():
    html = '<div style="display:none"><table><tr><td></div>X</td></tr></table>X</div>seen'
    assert html_to_text(html) == "seen"


def test_image_links_keep_their_target():
    html = '<td style="font-size:0"><a href="https://example.com"><img src="x"></a></td>'
    assert html_to_text(html) == "(https://example.com)"


@pytest.mark.parametrize(
    "html",
    [
        "<b>" * 40_000 + "</i>" * 40_000,
        "<div>x" * 40_000 + "</div>" * 40_000,
        "<table><td>" + "<b>" * 40_000 + "</div>" * 40_000,
        '<a href="http://x">x<table><td>' * 20_000,
    ],
    ids=["unmatched", "nested", "stray-in-cell", "nested-links"],
)
def test_hostile_nesting_takes_linear_time(html):
    # Walking the open elements per tag took over 40 s on the first of these.
    start = time.perf_counter()
    html_to_text(html)
    assert time.perf_counter() - start < 10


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
    assert html_to_text(html) == "- one\n\n- two\n\na b\n\nc"


def test_unclosed_and_broken_markup_does_not_lose_text():
    assert html_to_text("<p>open <b>bold <p>next</div></span>") == "open bold\n\nnext"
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
