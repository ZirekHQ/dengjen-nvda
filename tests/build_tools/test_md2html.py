import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TOOL = ROOT / "site_scons" / "site_tools" / "NVDATool"
TRANSLATED = (ROOT / "addon" / "doc").glob("*/readme.md")
# README.md is the English source; addon/doc/en/ is a gitignored copy of it.
SHIPPED = [ROOT / "README.md", *sorted(p for p in TRANSLATED if p.parent.name != "en")]


@pytest.fixture
def docs(monkeypatch):
    # nvda_stubs replaces markdown with an empty module.
    monkeypatch.delitem(sys.modules, "markdown", raising=False)
    # Loaded by path: the package's __init__ needs SCons.
    package = "nvda_tool_under_test"
    spec = importlib.util.spec_from_file_location(
        package, TOOL / "typings.py", submodule_search_locations=[str(TOOL)]
    )
    monkeypatch.setitem(sys.modules, package, importlib.util.module_from_spec(spec))
    spec = importlib.util.spec_from_file_location(f"{package}.docs", TOOL / "docs.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def build(docs, tmp_path, text, summary="Voices", extensions=()):
    source = tmp_path / "fr" / "readme.md"
    source.parent.mkdir(exist_ok=True)
    source.write_text(text, encoding="utf-8")
    dest = tmp_path / "readme.html"
    docs.md2html(
        source,
        dest,
        moFile=None,
        mdExtensions=list(extensions),
        addon_info={"addon_summary": summary, "addon_version": "1.2.3"},
    )
    return dest.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "markup",
    [
        "<script>alert(1)</script>",
        "Text <img src=x onerror=alert(1)> text",
        "<!-- hidden -->",
        '<div onclick="alert(1)">\n\nbody\n\n</div>',
    ],
)
def test_raw_html_stops_the_build_and_writes_nothing(docs, tmp_path, markup):
    with pytest.raises(ValueError, match="Raw HTML"):
        build(docs, tmp_path, f"# Title\n\n{markup}\n")
    assert not (tmp_path / "readme.html").exists()


def test_markup_shown_as_code_and_links_still_builds(docs, tmp_path):
    text = "# Title\n\nUse `<voice key>` & <https://example.com>.\n\n    <b>x</b>\n"
    html = build(docs, tmp_path, text)
    assert "<code>&lt;voice key&gt;</code>" in html
    assert 'href="https://example.com"' in html


def test_character_entities_are_not_raw_html(docs, tmp_path):
    html = build(docs, tmp_path, "Page&nbsp;suivante &copy; &#233; &#xE9;\n")
    assert "Page&nbsp;suivante &copy; &#233; &#xE9;" in html


@pytest.mark.parametrize(
    "markdown",
    [
        "[x](javascript:alert(1))",
        "[x](JavaScript:alert(1))",
        "[x](jav&#x09;ascript:alert(1))",
        "[x](data:text/html,a)",
        "[x](vbscript:a)",
        "![x](javascript:a)",
        "[x][ref]\n\n[ref]: javascript:alert(1)",
        "[x](&#106;avascript:alert(1))",
        "[x](java\tscript:alert(1))",
        "[x](<javascript:alert(1)>)",
    ],
)
def test_links_with_a_script_scheme_stop_the_build(docs, tmp_path, markdown):
    with pytest.raises(ValueError, match="Unsafe URL"):
        build(docs, tmp_path, f"# Title\n\n{markdown}\n")
    assert not (tmp_path / "readme.html").exists()


def test_an_attribute_list_cannot_add_a_script_link(docs, tmp_path):
    text = '[x](a){: href="javascript:alert(1)"}\n'
    with pytest.raises(ValueError, match="Unsafe URL"):
        build(docs, tmp_path, text, extensions=["attr_list"])


@pytest.mark.parametrize(
    "target",
    [
        "https://example.com/a?b=1&c=2",
        "http://example.com",
        "mailto:a@b.c",
        "#section",
        "page.html",
    ],
)
def test_web_mail_and_relative_links_still_build(docs, tmp_path, target):
    assert f'href="{target.replace("&", "&amp;")}"' in build(
        docs, tmp_path, f"[x]({target})\n"
    )


@pytest.mark.parametrize(
    "markdown",
    [
        'Use `href="javascript:alert(1)"` here.',
        '    src="data:text/html,a"\n',
        'Use `<a href="javascript:a">` here.',
    ],
)
def test_attribute_text_shown_as_code_still_builds(docs, tmp_path, markdown):
    assert "<code>" in build(docs, tmp_path, f"# Title\n\n{markdown}\n")


def test_the_translated_title_is_escaped(docs, tmp_path):
    html = build(docs, tmp_path, "# Title\n", summary="</title><script>x</script>")
    assert "<script>" not in html


@pytest.mark.parametrize("source", SHIPPED, ids=lambda path: path.parent.name)
def test_the_shipped_documentation_builds(docs, tmp_path, source):
    assert "<body>" in build(docs, tmp_path, source.read_text(encoding="utf-8"))
