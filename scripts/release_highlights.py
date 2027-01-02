"""The highlights of a release series, in .github/release-highlights.md.

`draft VERSION` starts the file for a new series from the features and breaking changes since the
last release. `notes TAG` prints the section for the GitHub release notes, which the website reads.
"""

import re
import subprocess
import sys
from pathlib import Path

HIGHLIGHTS_FILE = (
    Path(__file__).resolve().parent.parent / ".github" / "release-highlights.md"
)
DRAFT_MARK = "<!-- DRAFT:"
MAX_ITEMS = 4

_TITLE = re.compile(r"^# Highlights of (\d+\.\d+)$", re.MULTILINE)
_ITEM = re.compile(r"^- \*\*[^*]+:\*\* \S.*\.$")
_STABLE_TAG = re.compile(r"^v\d+\.\d+\.\d+$")
_FEATURE = re.compile(r"^feat(\([^)]*\))?:")
_BREAKING_SUBJECT = re.compile(r"^[a-zA-Z]+(\([^)]*\))?!:")
_BREAKING_BODY = re.compile(r"^BREAKING[ -]CHANGE:", re.MULTILINE)


def series_of(version):
    match = re.match(r"^v?(\d+\.\d+)\.\d+(-beta\.\d+)?$", version)
    if not match:
        raise ValueError(f"'{version}' is not a version like 4.2.1")
    return match[1]


def problems(text, version):
    """What keeps the file from being ready for a release of `version`, in plain words."""
    title = _TITLE.search(text)
    series = series_of(version)
    found = []
    if not title or title[1] != series:
        found.append(f"the first line must be '# Highlights of {series}'")
    if DRAFT_MARK in text:
        return [
            *found,
            "it is still a draft: edit the list, then delete the DRAFT comment",
        ]
    items = [line for line in text.splitlines() if line.startswith("- ")]
    if not 1 <= len(items) <= MAX_ITEMS:
        found.append(f"it needs 1 to {MAX_ITEMS} highlights and has {len(items)}")
    found += [
        f"this line must look like '- **Title:** A sentence.': {item}"
        for item in items
        if not _ITEM.match(item)
    ]
    return found


def draft_text(version, commits):
    """A draft from (subject, body) pairs, breaking changes first."""
    breaking = [
        s for s, b in commits if _BREAKING_SUBJECT.match(s) or _BREAKING_BODY.search(b)
    ]
    features = [s for s, _ in commits if _FEATURE.match(s) and s not in breaking]
    lines = [f"- BREAKING {subject}" for subject in breaking] + [
        f"- {s}" for s in features
    ]
    return "\n".join(
        [
            f"# Highlights of {series_of(version)}",
            "",
            f"{DRAFT_MARK} turn this list into 1 to {MAX_ITEMS} highlights for people who use the add-on,",
            "most important first, each like this:",
            "  - **Kurmanji voice:** The voice manager now offers a Kurmanji voice.",
            "Then delete this comment. The tests fail until you do. -->",
            "",
            *lines,
            "",
        ]
    )


def notes(text, tag):
    """The section for the release notes, or nothing when the file is not ready for `tag`."""
    if problems(text, tag):
        return ""
    items = [line for line in text.splitlines() if line.startswith("- ")]
    return "\n".join([f"## Highlights of {series_of(tag)}", "", *items, "", ""])


def _git(*args):
    return subprocess.run(
        ["git", *args], check=True, capture_output=True, encoding="utf-8"
    ).stdout


def commits_since_last_release():
    tags = _git("tag", "--list", "v*", "--merged", "HEAD", "--sort=-v:refname").split()
    last = next((tag for tag in tags if _STABLE_TAG.match(tag)), None)
    if last is None:
        raise RuntimeError("no vX.Y.Z tag found")
    log = _git("log", "-z", f"{last}..HEAD", "--pretty=%s%n%b")
    return [
        (subject, body)
        for subject, _, body in (
            entry.partition("\n") for entry in log.split("\0") if entry
        )
    ]


def main(argv):
    if len(argv) != 2 or argv[0] not in {"draft", "notes"}:
        print("usage: release_highlights.py draft VERSION | notes TAG", file=sys.stderr)
        return 2
    command, version = argv
    text = HIGHLIGHTS_FILE.read_text(encoding="utf-8")
    if command == "notes":
        section = notes(text, version)
        if not section:
            reasons = "; ".join(problems(text, version))
            print(f"::warning::No highlights for {version}: {reasons}", file=sys.stderr)
        sys.stdout.write(section)
        return 0
    title = _TITLE.search(text)
    if title and title[1] == series_of(version):
        print(f"{title[0][2:]} are already there")
        return 0
    HIGHLIGHTS_FILE.write_text(
        draft_text(version, commits_since_last_release()), encoding="utf-8"
    )
    print(f"Drafted the highlights of {series_of(version)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
