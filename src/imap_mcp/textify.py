"""Plain text from email HTML, and from a partly fetched body part.

The HTML conversion is deliberately small and uses only the standard library: it keeps the
text a person would see, with line breaks at block elements and link targets in brackets,
and drops what the markup itself hides: scripts, styles, the document head, and elements
hidden with the `hidden` attribute or common inline styles (display:none, visibility:hidden,
font-size:0 and the like). Hidden text matters here because it would reach the model while
staying invisible to a person reading the same mail. This is a filter for the usual cases,
not a guarantee: text hidden by a stylesheet class, by matching colors, by a 1px font or by
positioning is not detected.

The opposite mistake, dropping text a person does see, is worse, so hiding follows CSS and
HTML rules: a child can undo an inherited font-size:0 or visibility:hidden (email builders
put font-size:0 on layout wrappers), and tags HTML allows to be left out (</head>, </p>,
</li>, </td>, ...) are closed where a browser would close them.
"""

from __future__ import annotations

import base64
import binascii
import re
from collections import defaultdict
from html.parser import HTMLParser
from typing import NamedTuple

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
_ROWS = {"tbody", "thead", "tfoot"}
_TABLE_PARTS = {"table", "caption", "tr"} | _ROWS | _CELL
_HEADING = {"h1", "h2", "h3", "h4", "h5", "h6"}
# Anything else ends an unclosed <head>.
_IN_HEAD = {"base", "link", "meta", "script", "style", "template", "title"}
# An end tag, or an implied one, never reaches out of these.
_SCOPE = ("table", "caption", "td", "th", "button", "object", "template")
# Opening one of the first closes an open one of the second, unless one of the third is
# in between.
_IMPLIED_END = [
    (_BLOCK - _TABLE_PARTS | {"table"}, ("p",), _SCOPE),
    ({"a"}, ("a",), _SCOPE),
    ({"li"}, ("li",), ("ul", "ol", *_SCOPE)),
    ({"dt", "dd"}, ("dt", "dd"), ("dl", *_SCOPE)),
    (_CELL, ("td", "th"), ("table",)),
    ({"tr"}, ("tr",), ("table",)),
    (_ROWS, tuple(_ROWS), ("table",)),
]
_ZERO = r"[+-]?(?:0+(?:\.0*)?|\.0+)(?:[a-z]+|%)?"
_FONT_SHORTHAND_ZERO = re.compile(rf"(?:^|\s){_ZERO}\s*(?:/|\s)")


def _declarations(style: str) -> dict[str, str]:
    """Inline style as {property: value}: the last one wins, unless an earlier one is
    !important. The `font` shorthand is reduced to the font-size it sets."""
    found: dict[str, tuple[bool, str]] = {}
    for declaration in re.sub(r"/\*.*?(?:\*/|\Z)", "", style.lower(), flags=re.DOTALL).split(";"):
        name, _, value = declaration.partition(":")
        value, bang, _ = value.partition("!")
        name, value = name.strip(), value.strip()
        if name == "font" and value not in ("", "inherit"):
            name, value = "font-size", "0" if _FONT_SHORTHAND_ZERO.search(value) else "medium"
        if value and (bang or not found.get(name, (False, ""))[0]):
            found[name] = (bool(bang), value)
    return {name: value for name, (_, value) in found.items()}


def _is_zero(value: str | None) -> bool:
    return value is not None and re.fullmatch(_ZERO, value) is not None


class _Look(NamedTuple):
    """How an element's own text is shown."""

    gone: bool = False  # not rendered, and nothing inside can undo that
    invisible: bool = False  # visibility:hidden; a child can be visible again
    zero_size: bool = False  # font-size:0; a child can set a real size

    @property
    def hides_text(self) -> bool:
        return self.gone or self.invisible or self.zero_size


def _look(tag: str, attrs: dict[str, str | None], parent: _Look) -> _Look:
    css = _declarations(attrs.get("style") or "")
    clipped = "hidden" in css.get("overflow", "") and (
        _is_zero(css.get("max-height")) or _is_zero(css.get("max-width"))
    )
    gone = (
        parent.gone
        or tag in _SKIP
        or "hidden" in attrs
        or css.get("display") == "none"
        or _is_zero(css.get("opacity"))
        or clipped
    )
    invisible = parent.invisible
    if css.get("visibility") in ("hidden", "collapse"):
        invisible = True
    elif css.get("visibility") in ("visible", "initial"):
        invisible = False
    zero_size = parent.zero_size
    size = css.get("font-size")
    if _is_zero(size):
        zero_size = True
    elif size is None:
        zero_size = zero_size and not (tag == "font" and attrs.get("size"))
    elif not re.search(r"(?<!r)em$|ex$|ch$|%$|^(?:larger|smaller|inherit|unset)$", size):
        zero_size = False  # an absolute size; the others are relative to the parent's zero
    return _Look(gone, invisible, zero_size)


class _Text(HTMLParser):
    """Every step takes constant time however deep the markup nests (open elements are
    found by name through `open`, never by walking the stack), so hostile markup can't
    stall the server."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.stack: list[tuple[str, _Look]] = []
        self.open: dict[str, list[int]] = defaultdict(list)  # tag: its positions in stack
        # The open link: its position in stack, target, where its text starts in out, and
        # whether it shows something besides text.
        self.link: tuple[int, str, int, bool] | None = None

    def _current(self) -> _Look:
        return self.stack[-1][1] if self.stack else _Look()

    def _nearest(self, tags) -> int:
        """Position of the innermost open element with one of these names, or -1."""
        return max((self.open[t][-1] for t in tags if self.open.get(t)), default=-1)

    def _close_to(self, position: int) -> None:
        """Close the element at `position` and anything left open inside it."""
        while len(self.stack) > position:
            if self.link and self.link[0] == len(self.stack) - 1:
                self._end_link()
            tag, look = self.stack.pop()
            self.open[tag].pop()
            if tag in _BLOCK and not self._current().gone:
                self.out.append("\n")

    def _end_link(self) -> None:
        position, target, start, visible = self.link
        self.link = None
        shown = "".join(self.out[start:]).strip()
        if (shown or visible) and shown not in (target, target.removeprefix("mailto:")):
            self.out.append(f" ({target})")

    def handle_starttag(self, tag: str, attrs) -> None:
        if self.stack and self.stack[-1][0] == "title":
            return  # a title holds only text
        # noscript is transparent: scripts never run in mail.
        if tag == "noscript":
            return
        if self.stack and self.stack[-1][0] == "head" and tag not in _IN_HEAD:
            self._close_to(len(self.stack) - 1)
        if tag in _TABLE_PARTS - {"table"} and self._nearest(("table",)) < 0:
            return  # a browser ignores table parts outside a table
        for starts, closes, limits in _IMPLIED_END:
            if tag in starts:
                position = self._nearest(closes)
                if position > self._nearest(limits):
                    self._close_to(position)
        if tag in _HEADING and self.stack and self.stack[-1][0] in _HEADING:
            self._close_to(len(self.stack) - 1)
        a = {k.lower(): v for k, v in attrs}
        parent = self._current()
        if tag in _VOID:
            if tag in ("br", "hr") and not parent.gone:
                self.out.append("\n")
            elif tag == "img" and self.link and not (parent.gone or parent.invisible):
                self.link = (*self.link[:3], True)
            return
        look = _look(tag, a, parent)
        if tag == "a" and self.link:  # links don't nest
            self._end_link()
        self.open[tag].append(len(self.stack))
        self.stack.append((tag, look))
        if tag == "a":
            href = (a.get("href") or "").strip()
            if re.match(r"(?i)(https?|mailto):", href):
                self.link = (len(self.stack) - 1, href, len(self.out), not look.hides_text)
        if tag in _BLOCK and not look.gone:
            self.out.append("\n")
        if not look.hides_text:
            if tag == "li":
                self.out.append("- ")
            elif tag in _CELL:
                self.out.append(" ")

    def handle_startendtag(self, tag: str, attrs) -> None:
        # As in a browser, the slash in <div/> means nothing outside SVG and MathML.
        foreign = tag in ("svg", "math") or self._nearest(("svg", "math")) >= 0
        self.handle_starttag(tag, attrs)
        if foreign:
            self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        if tag in ("html", "body"):
            return  # a browser puts whatever follows in the body, inside what is still open
        limits = () if tag == "table" else ("table",) if tag in _TABLE_PARTS else _SCOPE
        position = self._nearest((tag,))
        if position >= 0 and position >= self._nearest(limits):
            self._close_to(position)

    def handle_data(self, data: str) -> None:
        if self.stack and self.stack[-1][0] == "head" and data.strip():
            self._close_to(len(self.stack) - 1)
        if not self._current().hides_text:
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
