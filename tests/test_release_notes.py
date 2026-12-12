"""The release workflow publishes notes from CHANGELOG.md with
scripts/release_notes.py. These tests keep that script honest, and check that
the version in pyproject.toml always has a CHANGELOG entry to publish."""

import importlib.util
import textwrap
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

_spec = importlib.util.spec_from_file_location("release_notes", ROOT / "scripts/release_notes.py")
release_notes = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(release_notes)

CHANGELOG = textwrap.dedent("""\
    # Changelog

    ## [Unreleased]

    - Something new ([#9])

    ## [0.2.0] - 2027-01-01

    ### Breaking

    - `get_email` needs a folder,
      because UIDs are per folder. ([#3])

    ```sh
    uvx imap-mcp
    ```

    ## [0.1.0] - 2026-12-08

    - First release.

    ## [0.0.1] - 2026-01-01

    [Unreleased]: https://example.com/compare
    [0.2.0]: https://example.com/0.2.0
    [#3]: https://example.com/pull/3
    [#9]: https://example.com/pull/9
    """)


def test_extracts_one_section_with_its_links():
    notes = release_notes.section(CHANGELOG, "v0.2.0")
    assert notes.startswith("### Breaking\n")
    assert "First release" not in notes
    assert "Something new" not in notes
    assert notes.endswith("[#3]: https://example.com/pull/3\n")
    assert "[#9]:" not in notes


def test_v_prefix_is_optional():
    assert release_notes.section(CHANGELOG, "0.1.0") == release_notes.section(CHANGELOG, "v0.1.0")


def test_unwraps_paragraphs_but_not_code():
    notes = release_notes.section(CHANGELOG, "0.2.0")
    assert "- `get_email` needs a folder, because UIDs are per folder. ([#3])" in notes
    assert "```sh\nuvx imap-mcp\n```" in notes


def test_last_section_stops_before_link_definitions():
    assert release_notes.section(CHANGELOG, "0.1.0") == "- First release.\n"


def test_missing_section_fails():
    with pytest.raises(release_notes.NotesError, match=r"no '## \[9.9.9\]'"):
        release_notes.section(CHANGELOG, "9.9.9")


def test_empty_section_fails():
    with pytest.raises(release_notes.NotesError, match="empty"):
        release_notes.section(CHANGELOG, "0.0.1")


def test_cli_exit_codes(tmp_path, capsys):
    path = tmp_path / "CHANGELOG.md"
    path.write_text(CHANGELOG)
    assert release_notes.main(["x", "v0.1.0", str(path)]) == 0
    assert capsys.readouterr().out == "- First release.\n"
    assert release_notes.main(["x", "v9.9.9", str(path)]) == 1
    assert release_notes.main(["x"]) == 2


def test_current_version_has_changelog_entry():
    """Bumping the version without a CHANGELOG section would break the release."""
    version = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    notes = release_notes.section((ROOT / "CHANGELOG.md").read_text(), version)
    assert notes.strip()
