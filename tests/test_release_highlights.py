import re
import subprocess

import pytest

from scripts import release_highlights as rh

GOOD = "# Highlights of 4.3\n\n- **Pauses:** You can set the pause between sentences.\n"
COMMITS = [
    ("feat: add a pause setting (#1)", ""),
    ("fix: stop a crash (#2)", ""),
    ("feat(voices)!: drop old lists (#3)", ""),
    ("fix: change the config file (#4)", "Why.\n\nBREAKING CHANGE: the file moved."),
]


def test_the_highlights_are_ready_for_the_version_in_buildvars():
    build_vars = (rh.HIGHLIGHTS_FILE.parent.parent / "buildVars.py").read_text(
        encoding="utf-8"
    )
    version = re.search(r'addon_version="([^"]+)"', build_vars)[1]
    found = rh.problems(rh.HIGHLIGHTS_FILE.read_text(encoding="utf-8"), version)
    assert not found, (
        f".github/release-highlights.md is not ready for {version}: {found}"
    )


def test_finished_highlights_have_no_problems():
    assert rh.problems(GOOD, "4.3.0") == []
    assert rh.problems(GOOD, "4.3.7") == []


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (GOOD.replace("4.3", "4.2"), "# Highlights of 4.3"),
        ("# Highlights of 4.3\n", "has 0"),
        (GOOD + "- **A:** B.\n" * 4, "has 5"),
        (GOOD + "- feat: add a thing (#1)\n", "must look like"),
        (GOOD + f"{rh.DRAFT_MARK} x -->\n", "still a draft"),
    ],
)
def test_unfinished_highlights_say_what_is_wrong(text, expected):
    found = rh.problems(text, "4.3.0")
    assert len(found) == 1
    assert expected in found[0]


def test_a_draft_lists_breaking_changes_then_features_and_is_not_ready():
    text = rh.draft_text("5.0.0", COMMITS)
    subjects = [
        line for line in text.splitlines() if line.startswith("- ") and "**" not in line
    ]
    assert subjects == [
        "- BREAKING feat(voices)!: drop old lists (#3)",
        "- BREAKING fix: change the config file (#4)",
        "- feat: add a pause setting (#1)",
    ]
    assert rh.problems(text, "5.0.0") == [
        "it is still a draft: edit the list, then delete the DRAFT comment"
    ]


def test_notes_name_the_series():
    assert rh.notes(GOOD, "v4.3.1") == (
        "## Highlights of 4.3\n\n- **Pauses:** You can set the pause between sentences.\n\n"
    )


def test_notes_are_empty_for_another_series_and_for_a_draft():
    assert rh.notes(GOOD, "v4.4.0-beta.1") == ""
    assert rh.notes(rh.draft_text("4.3.0", COMMITS), "v4.3.0") == ""


def test_a_bad_version_is_refused():
    with pytest.raises(ValueError, match="not a version"):
        rh.series_of("4.3")


@pytest.fixture
def repo(tmp_path, monkeypatch):
    def git(*args):
        identity = [
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@example.test",
            "-c",
            "commit.gpgsign=false",
        ]
        subprocess.run(
            ["git", *identity, *args], cwd=tmp_path, check=True, capture_output=True
        )

    git("init", "-q")
    for message, tag in [
        ("feat: old", "v4.2.1"),
        ("feat: new é", "v4.3.0-beta.1"),
        ("fix: small", None),
    ]:
        git("commit", "-q", "--allow-empty", "-m", message)
        if tag:
            git("tag", tag)
    file = tmp_path / "highlights.md"
    file.write_text(GOOD.replace("4.3", "4.2"), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(rh, "HIGHLIGHTS_FILE", file)
    return file


def test_a_new_series_starts_a_draft_from_the_commits_since_the_last_stable_tag(repo):
    assert rh.main(["draft", "4.3.0"]) == 0
    text = repo.read_text(encoding="utf-8")
    assert text.startswith("# Highlights of 4.3\n")
    assert "- feat: new é\n" in text
    assert "old" not in text
    assert "small" not in text


def test_a_patch_release_keeps_the_highlights(repo):
    before = repo.read_text(encoding="utf-8")
    assert rh.main(["draft", "4.2.2"]) == 0
    assert repo.read_text(encoding="utf-8") == before


def test_the_notes_command_warns_and_never_fails_a_release(repo, capsys):
    assert rh.main(["notes", "v4.3.0"]) == 0
    out, err = capsys.readouterr()
    assert out == ""
    assert "No highlights for v4.3.0: the first line must be" in err


def test_an_unknown_command_shows_the_usage(capsys):
    assert rh.main(["nothing"]) == 2
    assert "usage" in capsys.readouterr().err
