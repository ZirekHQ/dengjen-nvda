"""RULE-051 (P0): a mirror override is used only when it is an https URL with a host."""

import pytest
from support import CONFIG, LOG

DEFAULT = "https://huggingface.example/default"


@pytest.mark.parametrize("override", [None, "", "   ", "\t\n ", "///", " / "])
def test_rule051_blank_override_returns_default_without_warning(di, override):
    assert di.normalize_hosting_url(override, DEFAULT) is DEFAULT
    assert LOG.at("warning") == []


@pytest.mark.parametrize(
    "override, candidate",
    [
        ("http://h/x", "http://h/x"),
        ("  http://h/x/  ", "http://h/x"),
        ("https://", "https:"),
        ("https:///path", "https:///path"),
        ("ftp://h/x", "ftp://h/x"),
        ("h/x", "h/x"),
        ("https://[", "https://["),
    ],
)
def test_rule051_unusable_override_returns_default_and_warns(di, override, candidate):
    assert di.normalize_hosting_url(override, DEFAULT) is DEFAULT
    assert LOG.at("warning") == [
        (
            "warning",
            f"Ignoring hosting override that is not an https URL: {candidate!r}",
            {},
        )
    ]


@pytest.mark.parametrize(
    "override, expected",
    [
        ("https://h/x//", "https://h/x"),
        ("  https://h/x/  ", "https://h/x"),
        ("https://h/", "https://h"),
        ("https://h", "https://h"),
        ("HTTPS://Host/Mirror", "HTTPS://Host/Mirror"),
        ("\thttps://h:8443/a/b///\n", "https://h:8443/a/b"),
    ],
)
def test_rule051_https_override_is_trimmed(di, override, expected):
    assert di.normalize_hosting_url(override, DEFAULT) == expected
    assert LOG.at("warning") == []


def test_rule051_unparseable_url_value_error_falls_back_to_default(di):
    assert di.normalize_hosting_url("https://[", DEFAULT) == DEFAULT


def test_rule051_hosting_url_reads_hosting_section_by_setting(di, monkeypatch):
    monkeypatch.setattr(
        di, "DengjenConfig", {"hosting": {"piper": "https://mirror.example/p/"}}
    )
    assert di.hosting_url("piper", DEFAULT) == "https://mirror.example/p"


def test_rule051_hosting_url_missing_setting_returns_default(di, monkeypatch):
    monkeypatch.setattr(di, "DengjenConfig", {"hosting": {"other": "https://m"}})
    assert di.hosting_url("piper", DEFAULT) is DEFAULT


def test_rule051_hosting_url_http_setting_returns_default_and_warns(di, monkeypatch):
    monkeypatch.setattr(di, "DengjenConfig", {"hosting": {"piper": "http://m/"}})
    assert di.hosting_url("piper", DEFAULT) is DEFAULT
    assert len(LOG.at("warning")) == 1


def test_rule051_hosting_url_uses_stub_config_section(di):
    CONFIG["hosting"]["kokoro"] = " https://k.example// "
    assert di.hosting_url("kokoro", DEFAULT) == "https://k.example"
