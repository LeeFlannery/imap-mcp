"""Plain text from email HTML, and from a partly fetched body part.

The HTML conversion is deliberately small and uses only the standard library: it keeps the
text a person would see, with line breaks at block elements and link targets in brackets,
and drops what a person would not see: scripts, styles, the document head, and elements
hidden with inline styles (display:none, visibility:hidden and the like) or the `hidden`
attribute. Hidden text matters here because it would reach the model while staying
invisible to a person reading the same mail. Elements hidden by a stylesheet class are not
detected.
"""

from __future__ import annotations

import base64
import binascii
import re
from html.parser import HTMLParser

# Content of these is never shown.
_SKIP = {"script", "style", "head", "title", "template", "svg", "math", "object", "iframe"}
# Never closed, so never pushed on the element stack.
_VOID = {
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta",
    "param", "source", "track", "wbr",
}  # fmt: skip
_BLOCK = {
    "address", "article", "aside", "blockquote", "center", "dd", "div", "dl", "dt",
    "fieldset", "figcaption", "figure", "footer", "form", "h1", "h2", "h3", "h4", "h5",
    "h6", "header", "hr", "li", "main", "nav", "ol", "p", "pre", "section", "table",
    "tbody", "thead", "tfoot", "tr", "ul",
}  # fmt: skip
_CELL = {"td", "th"}
_HIDDEN_STYLE = re.compile(
    r"display:none|visibility:hidden|mso-hide:all"
    r"|(?:^|;)(?:font-size|max-height|max-width|opacity):0(?:\.0*)?(?:px|pt|em|rem|%)?(?:;|$|!)"
)


def _hidden(attrs: dict[str, str | None]) -> bool:
    if "hidden" in attrs:
        return True
    style = re.sub(r"\s+", "", (attrs.get("style") or "").lower())
    return bool(_HIDDEN_STYLE.search(style))


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        # (tag, hides its content, link target to print after it, where its text starts)
        self.stack: list[tuple[str, bool, str | None, int]] = []
        self.hiding = 0

    def handle_starttag(self, tag: str, attrs) -> None:
        a = {k.lower(): v for k, v in attrs}
        if tag == "br" and not self.hiding:
            self.out.append("\n")
        if tag in _VOID:
            return
        hides = tag in _SKIP or _hidden(a)
        href = a.get("href") or ""
        link = (
            href.strip() if tag == "a" and re.match(r"(?i)(https?|mailto):", href.strip()) else None
        )
        self.stack.append((tag, hides, link, len(self.out)))
        self.hiding += hides
        if not self.hiding:
            if tag in _BLOCK:
                self.out.append("\n")
            if tag == "li":
                self.out.append("- ")
            elif tag in _CELL:
                self.out.append(" ")

    def handle_startendtag(self, tag: str, attrs) -> None:
        self.handle_starttag(tag, attrs)
        if tag not in _VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        # Close the nearest open element of this name, and anything left open inside it.
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                break
        else:
            return
        while len(self.stack) > i:
            name, hides, link, start = self.stack.pop()
            self.hiding -= hides
            if self.hiding:
                continue
            shown = "".join(self.out[start:]).strip()
            if link and shown not in (link, link.removeprefix("mailto:")):
                self.out.append(f" ({link})")
            if name in _BLOCK:
                self.out.append("\n")

    def handle_data(self, data: str) -> None:
        if not self.hiding:
            self.out.append(data)


def html_to_text(html: str) -> str:
    """The visible text of an HTML document, with paragraphs on their own lines."""
    parser = _Text()
    try:
        parser.feed(html)
        parser.close()
    except Exception:  # noqa: BLE001 -- hostile markup: keep whatever was read
        pass
    text = "".join(parser.out).replace("\xa0", " ")
    lines = (" ".join(line.split()) for line in text.splitlines())
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def decode_part(raw: bytes, encoding: str, charset: str, partial: bool) -> str:
    """Text of a body part fetched as raw bytes. With `partial`, the bytes are the start of
    the part, so an encoded unit or a multi-byte character cut off at the end is dropped."""
    encoding = encoding.lower()
    data = raw
    try:
        if encoding == "base64":
            data = re.sub(rb"[^A-Za-z0-9+/=]", b"", raw)
            data = base64.b64decode(data[: len(data) // 4 * 4])
        elif encoding == "quoted-printable":
            if partial:
                data = re.sub(rb"=[0-9A-Fa-f]?$", b"", raw)
            data = binascii.a2b_qp(data)
    except (binascii.Error, ValueError):
        data = raw
    try:
        text = data.decode(charset or "utf-8", errors="replace")
    except (LookupError, TypeError):  # unknown or non-text charset
        text = data.decode("utf-8", errors="replace")
    return text.rstrip("�") if partial else text
