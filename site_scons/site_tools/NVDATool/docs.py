import gettext
import html
import re
from html.parser import HTMLParser
from pathlib import Path

import markdown

from .typings import AddonInfo

_CHARACTER_ENTITY = re.compile(r"&(#[0-9]+|#[xX][0-9a-fA-F]+|[a-zA-Z][a-zA-Z0-9]*);")
_URL_ATTRIBUTES = frozenset({"href", "src"})
_SCHEME = re.compile(r"([a-zA-Z][a-zA-Z0-9+.-]*):")
_CONTROL_OR_SPACE = re.compile(r"[\x00-\x20]")
_SAFE_SCHEMES = frozenset({"http", "https", "mailto"})


# Extensions that use htmlStash for their own output, such as fenced_code, fail here too.
def _render_without_raw_html(source: Path, text: str, extensions: list[str]) -> str:
    renderer = markdown.Markdown(extensions=extensions)
    rendered = renderer.convert(text)
    stashed = map(str, renderer.htmlStash.rawHtmlBlocks)
    markup = [block for block in stashed if not _CHARACTER_ENTITY.fullmatch(block)]
    if markup:
        raise ValueError(f"Raw HTML in {source}: {markup[0]!r}")
    unsafe = _first_unsafe_url(rendered)
    if unsafe:
        raise ValueError(f"Unsafe URL in {source}: {unsafe!r}")
    return rendered


class _UrlAttributes(HTMLParser):
    def __init__(self):
        super().__init__()
        self.urls: list[str] = []

    def handle_starttag(self, tag, attrs):
        self.urls += [
            value for name, value in attrs if name in _URL_ATTRIBUTES and value
        ]


def _first_unsafe_url(rendered: str) -> str | None:
    collector = _UrlAttributes()
    collector.feed(rendered)
    for raw in collector.urls:
        scheme = _SCHEME.match(_CONTROL_OR_SPACE.sub("", raw))
        if scheme and scheme[1].lower() not in _SAFE_SCHEMES:
            return raw
    return None


def md2html(
    source: str | Path,
    dest: str | Path,
    *,
    moFile: str | Path | None,
    mdExtensions: list[str],
    addon_info: AddonInfo,
):
    if isinstance(source, str):
        source = Path(source)
    if isinstance(dest, str):
        dest = Path(dest)
    if isinstance(moFile, str):
        moFile = Path(moFile)

    try:
        with moFile.open("rb") as f:
            _ = gettext.GNUTranslations(f).gettext
    except Exception:
        summary = addon_info["addon_summary"]
    else:
        summary = _(addon_info["addon_summary"])
    version = addon_info["addon_version"]
    title = f"{summary} {version}"
    lang = source.parent.name.replace("_", "-")
    headerDic = {
        '[[!meta title="': "# ",
        '"]]': " #",
    }
    with source.open("r", encoding="utf-8") as f:
        mdText = f.read()
    for k, v in headerDic.items():
        mdText = mdText.replace(k, v, 1)
    htmlText = _render_without_raw_html(source, mdText, mdExtensions)
    docText = "\n".join(
        (
            "<!DOCTYPE html>",
            f'<html lang="{lang}">',
            "<head>",
            '<meta charset="UTF-8">',
            '<meta name="viewport" content="width=device-width, initial-scale=1.0">',
            '<link rel="stylesheet" type="text/css" href="../style.css" media="screen">',
            f"<title>{html.escape(title)}</title>",
            "</head>\n<body>",
            htmlText,
            "</body>\n</html>",
        )
    )
    with dest.open("w", encoding="utf-8") as f:
        f.write(docText)  # type: ignore
