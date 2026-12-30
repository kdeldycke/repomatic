# Copyright Kevin Deldycke <kevin@deldycke.com> and contributors.
#
# This program is Free Software; you can redistribute it and/or
# modify it under the terms of the GNU General Public License
# as published by the Free Software Foundation; either version 2
# of the License, or (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program; if not, write to the Free Software
# Foundation, Inc., 59 Temple Place - Suite 330, Boston, MA  02111-1307, USA.

"""Conformance of bundled skills to the Agent Skills specification.

Every bundled `SKILL.md` is checked against the [Agent Skills
spec](https://agentskills.io/specification), so a new or edited skill cannot
silently drift out of it. The last tests run the script that the
`wrapup-session` skill ships.

```{note}
The spec allows six frontmatter fields, and `argument-hint` is the single
deliberate deviation (see {data}`CLAUDE_CODE_EXTENSIONS`). Anything Claude Code
could express through another of its own extensions belongs in a spec field
instead: the recommended model rides in `compatibility` rather than a `model:`
key, which is why {func}`test_skill_compatibility_carries_the_model_hint`
exists. Pinning the extension set to exactly one entry is what stops that
budget creeping back, and it catches a misspelled field name
(`user_invocable` for `user-invocable`) that would otherwise parse as valid
YAML and be silently ignored. The same pin keeps `disable-model-invocation:`
out: every skill is model-invocable by design, and the permission layer, not
frontmatter, decides what it may do. Argue a new field here before adding it
to a skill.
```
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path

import pytest

from repomatic.bundle import get_data_content
from repomatic.components import COMPONENTS_BY_NAME, SKILL_FILENAME, _skill_dir
from repomatic.frontmatter import split_frontmatter
from repomatic.init.run import _copy_template_tree
from repomatic.skills import (
    RECOMMENDED_MODEL_RE,
    SKILL_PHASE_ORDER,
    skill_catalog,
    skill_launcher,
)

SCAN_SECTIONS = (
    "Messages of the user",
    "Files written by the editing tools",
    "Repositories of the git -C calls",
    "Background commands with no end notice",
    "Closing reports",
)
"""The titled sections that the transcript scanner prints, in their order."""

SESSION_SCAN = (
    Path(__file__).parent.parent
    / ".claude"
    / "skills"
    / "wrapup-session"
    / "scripts"
    / "session_scan.py"
)
"""The transcript scanner that the `wrapup-session` skill ships."""

SKILLS_PAGE = Path(__file__).parent.parent / "docs" / "agent-skills.md"
"""The hand-maintained page whose table must mirror the skill registry."""

SKILL_TABLE_ROW_RE = re.compile(r"^\|[^|]*\|\s*\[`/([a-z0-9-]+)`\]", re.MULTILINE)
"""The skill name out of a table row, read from the linked `/name` cell."""

SPEC_FIELDS = frozenset({
    "allowed-tools",
    "compatibility",
    "description",
    "license",
    "metadata",
    "name",
})
"""The six frontmatter fields the Agent Skills spec defines."""

CLAUDE_CODE_EXTENSIONS = frozenset({"argument-hint"})
"""The only non-spec frontmatter field bundled skills are allowed to carry.

Kept because no spec field expresses an autocomplete hint, and it degrades to
a no-op wherever it is not understood. Do not grow this set: reach for a spec
field first, the way `compatibility` now carries what `model:` used to.
"""

MAX_COMPATIBILITY_LENGTH = 500
"""Spec ceiling on the `compatibility` field."""

MAX_DESCRIPTION_LENGTH = 1024
"""Spec ceiling on the `description` field."""

MAX_NAME_LENGTH = 64
"""Spec ceiling on the `name` field."""

SKILL_NAME_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
"""Spec charset for `name`: lowercase alphanumerics and single inner hyphens.

The grouping enforces the three separate prohibitions at once: no leading
hyphen, no trailing hyphen, and no consecutive hyphens.
"""

skill_entries = pytest.mark.parametrize(
    "entry",
    COMPONENTS_BY_NAME["skills"].files,
    ids=lambda entry: entry.file_id,
)


def frontmatter(entry):
    """Parse the frontmatter of a bundled skill registry entry."""
    meta, _body = split_frontmatter(
        get_data_content(f"{entry.source}/{SKILL_FILENAME}")
    )
    return meta


@pytest.fixture
def exported_skill(tmp_path):
    """A synthetic bundled skill, already exported once to its destination.

    Stands in for a downstream repo right after `repomatic init skills`: the
    destination holds a pristine copy of the bundle.

    :return: The `(source, dest)` folder pair.
    """
    source = tmp_path / "bundled" / "papaya-report"
    source.mkdir(parents=True)
    (source / SKILL_FILENAME).write_text(
        "---\nname: papaya-report\ndescription: Chart papaya harvests.\n---\n",
        encoding="UTF-8",
    )
    dest = tmp_path / "out" / "papaya-report"
    _copy_template_tree(source, dest)
    return source, dest


@skill_entries
def test_skill_is_a_folder_holding_a_skill_md(entry):
    """The spec's unit of distribution: a folder entered through `SKILL.md`.

    Registering the folder rather than the file is what lets a skill grow
    `scripts/`, `references/` or `assets/` without touching the registry.
    """
    assert entry.tree, f"{entry.source} is not registered as a folder"
    root = files("repomatic.data").joinpath(entry.source)
    assert root.is_dir(), f"{entry.source} is not a directory"
    names = {child.name for child in root.iterdir()}
    assert SKILL_FILENAME in names, (
        f"{entry.source} has no {SKILL_FILENAME}: {sorted(names)}"
    )


@skill_entries
def test_skill_name_matches_directory(entry):
    """`name` is required, spec-shaped, and equal to the parent directory."""
    name = frontmatter(entry).get("name")
    assert name, f"{entry.source} has no name field"
    assert isinstance(name, str), f"{entry.source} name is not a string"
    assert len(name) <= MAX_NAME_LENGTH, f"{entry.source} name is too long"
    assert SKILL_NAME_RE.match(name), f"{entry.source} name {name!r} is malformed"
    assert entry.target == _skill_dir(name), (
        f"{entry.source} name {name!r} does not match its target {entry.target}"
    )


@skill_entries
def test_skill_description_within_spec_limit(entry):
    """`description` is required and fits the spec ceiling."""
    description = frontmatter(entry).get("description")
    assert description, f"{entry.source} has no description field"
    assert isinstance(description, str), f"{entry.source} description is not a string"
    assert len(description) <= MAX_DESCRIPTION_LENGTH, (
        f"{entry.source} description is {len(description)} characters, "
        f"over the {MAX_DESCRIPTION_LENGTH} limit"
    )


@skill_entries
def test_skill_compatibility_carries_the_model_hint(entry):
    """Every skill names its recommended model in `compatibility`.

    `model:` is a Claude Code extension the spec does not define, so the hint
    rides in a spec field instead of a bespoke key or a line of body prose:
    structured, greppable, and portable to any client that reads the spec.
    """
    compatibility = frontmatter(entry).get("compatibility")
    assert compatibility, f"{entry.source} has no compatibility field"
    assert RECOMMENDED_MODEL_RE.search(compatibility), (
        f"{entry.source} names no recommended model: {compatibility!r}"
    )


@skill_entries
def test_skill_optional_spec_fields_are_well_formed(entry):
    """`compatibility` and `metadata` hold what the spec says they hold.

    No bundled skill sets `metadata` today, so that half guards the shape a
    future one would have to honour rather than an invariant already in play.
    """
    meta = frontmatter(entry)
    compatibility = meta.get("compatibility")
    if compatibility is not None:
        assert isinstance(compatibility, str), (
            f"{entry.source} compatibility is not a string"
        )
        assert len(compatibility) <= MAX_COMPATIBILITY_LENGTH, (
            f"{entry.source} compatibility is {len(compatibility)} characters, "
            f"over the {MAX_COMPATIBILITY_LENGTH} limit"
        )
    metadata = meta.get("metadata")
    if metadata is not None:
        assert isinstance(metadata, dict), f"{entry.source} metadata is not a map"
        assert all(
            isinstance(key, str) and isinstance(value, str)
            for key, value in metadata.items()
        ), f"{entry.source} metadata is not a string-to-string map"


@skill_entries
def test_skill_allowed_tools_are_space_separated(entry):
    """`allowed-tools` uses the spec's space-separated string.

    Claude Code also accepts a comma-separated string and a YAML list, so a
    comma here still works locally while failing the spec.
    """
    allowed_tools = frontmatter(entry).get("allowed-tools")
    if allowed_tools is None:
        pytest.skip("skill declares no allowed-tools")
    assert isinstance(allowed_tools, str), (
        f"{entry.source} allowed-tools is not a string"
    )
    assert "," not in allowed_tools, (
        f"{entry.source} allowed-tools is comma-separated: {allowed_tools!r}"
    )


@skill_entries
def test_skill_frontmatter_fields_are_known(entry):
    """No field beyond the spec's six and the extensions we opted into."""
    unknown = set(frontmatter(entry)) - SPEC_FIELDS - CLAUDE_CODE_EXTENSIONS
    assert not unknown, f"{entry.source} has unknown frontmatter fields: {unknown}"


def test_skill_resource_folders_are_copied_verbatim(tmp_path):
    """`scripts/`, `references/` and `assets/` travel with a skill.

    This exercises the contract on a synthetic folder: whatever sits beside
    `SKILL.md` is copied as-is, with no per-file registration, and re-running
    changes nothing.
    """
    source = tmp_path / "bundled" / "papaya-report"
    for subdir in ("assets", "references", "scripts"):
        (source / subdir).mkdir(parents=True)
    (source / SKILL_FILENAME).write_text(
        "---\nname: papaya-report\ndescription: Chart papaya harvests.\n---\n",
        encoding="UTF-8",
    )
    (source / "references/REFERENCE.md").write_text("Yields.\n", encoding="UTF-8")
    (source / "scripts/harvest.sh").write_text("echo papaya\n", encoding="UTF-8")
    (source / "assets/template.md").write_text("Template.\n", encoding="UTF-8")

    dest = tmp_path / "out" / "papaya-report"
    created, updated = _copy_template_tree(source, dest)

    assert sorted(
        p.relative_to(dest).as_posix() for p in dest.rglob("*") if p.is_file()
    ) == [
        "SKILL.md",
        "assets/template.md",
        "references/REFERENCE.md",
        "scripts/harvest.sh",
    ]
    assert len(created) == 4
    assert updated == []
    assert _copy_template_tree(source, dest) == ([], [])


def test_drifted_skill_is_overwritten(exported_skill):
    """A downstream copy that fell behind the bundle is reconciled.

    Skills are copied verbatim, with no user-modified heuristic: content that
    differs from the bundle is rewritten, so a downstream repo picks up new
    frontmatter on its next `repomatic init`. Adding a leave-what-is-there
    guard here would strand every downstream repo on whichever revision it
    first received, which is why this is pinned rather than left to the
    idempotency check above (identical content exercises neither branch).
    """
    source, dest = exported_skill
    bundled = (source / SKILL_FILENAME).read_text(encoding="UTF-8")
    skill = dest / SKILL_FILENAME
    skill.write_text(
        "---\nname: papaya-report\ndescription: Old harvest charts.\n---\n",
        encoding="UTF-8",
    )

    created, updated = _copy_template_tree(source, dest)

    assert created == []
    assert updated == [skill]
    assert skill.read_text(encoding="UTF-8") == bundled


def test_local_files_beside_a_skill_survive(exported_skill):
    """Re-exporting creates and overwrites, but never prunes.

    Wiping whatever is not bundled would be an easy way to reconcile a drifted
    folder, and would take a downstream repo's own files with it. Retiring a
    bundled asset goes through a `REMOVED_ASSETS` tombstone instead.
    """
    source, dest = exported_skill
    local = dest / "harvest-notes.md"
    local.write_text("Papaya yields, local notes.\n", encoding="UTF-8")

    assert _copy_template_tree(source, dest) == ([], [])
    assert local.read_text(encoding="UTF-8") == "Papaya yields, local notes.\n"


def test_docs_table_lists_every_bundled_skill():
    """`docs/agent-skills.md` tabulates the registry, and nothing else.

    The page renders `list-skills` live right above the table, so a skill
    added to the registry shows up in the rendered output while the
    hand-maintained table below it keeps the old roster. Adding
    `repomatic-test-matrix` left exactly that gap, and only a reader
    comparing the two halves of one page would have caught it. Names only:
    the column padding belongs to `mdformat`.
    """
    documented = set(
        SKILL_TABLE_ROW_RE.findall(SKILLS_PAGE.read_text(encoding="UTF-8"))
    )
    bundled = {name for _phase, name, _description in skill_catalog()}
    assert documented == bundled, (
        f"docs/agent-skills.md table drifted from the registry. "
        f"Missing rows: {sorted(bundled - documented) or 'none'}. "
        f"Rows with no bundled skill: {sorted(documented - bundled) or 'none'}."
    )


@skill_entries
def test_skill_launcher_names_the_recommended_model(entry):
    """The launcher `init` prints spells the model the skill recommends.

    Read off `compatibility` rather than hard-coded, so a skill moving from
    Opus to Sonnet moves its launcher with it.
    """
    hint = RECOMMENDED_MODEL_RE.search(frontmatter(entry)["compatibility"])
    assert hint is not None
    assert skill_launcher(entry.file_id) == (
        f"claude --model {hint['model'].lower()} '/{entry.file_id}'"
    )


def test_skill_launcher_passes_arguments_through():
    """Extra words land in the prompt, where the skill reads them as `$ARGUMENTS`."""
    assert skill_launcher("repomatic-upgrade", "v7.14.0", "v7.15.0") == (
        "claude --model opus '/repomatic-upgrade v7.14.0 v7.15.0'"
    )


def test_skill_catalog_follows_the_phase_order():
    """The catalog lists the skills in lifecycle order, Setup first."""
    phases = [phase for phase, _name, _description in skill_catalog()]
    assert phases == sorted(phases, key=SKILL_PHASE_ORDER.index)


def test_skill_launcher_rejects_an_unknown_skill():
    """A launcher for a skill the registry does not ship is a mistake."""
    with pytest.raises(KeyError, match="papaya-report"):
        skill_launcher("papaya-report")


@dataclass(frozen=True)
class ScannedSession:
    """A synthetic Claude Code session, and what the scanner printed for it."""

    config: Path
    """The configuration folder of Claude Code that holds the transcript."""

    notes: Path
    """A file the session wrote outside any repository."""

    orchard: Path
    """The repository the session wrote to."""

    output: str
    """The standard output of the scanner, run on the transcript."""

    scratch: Path
    """The temporary folder of the scanner."""

    transcript: Path
    """The transcript of the session."""


def typed(stamp: str, text: str) -> dict[str, object]:
    """Build the transcript entry of a message the user typed."""
    return {
        "type": "user",
        "timestamp": stamp,
        "origin": {"kind": "human"},
        "message": {"role": "user", "content": text},
    }


def queued(stamp: str, text: str, sender: str) -> dict[str, object]:
    """Build the transcript entry of a message that arrived while a turn ran."""
    return {
        "type": "attachment",
        "timestamp": stamp,
        "attachment": {
            "type": "queued_command",
            "origin": {"kind": sender},
            "prompt": text,
        },
    }


def said(stamp: str, text: str) -> dict[str, object]:
    """Build the transcript entry of an answer."""
    return {
        "type": "assistant",
        "timestamp": stamp,
        "message": {"role": "assistant", "content": [{"type": "text", "text": text}]},
    }


def tool_call(
    stamp: str, call: str, name: str, folder: Path, **tool_input: object
) -> dict[str, object]:
    """Build the transcript entry of a tool call made from a folder."""
    return {
        "type": "assistant",
        "timestamp": stamp,
        "cwd": str(folder),
        "message": {
            "role": "assistant",
            "content": [
                {"type": "tool_use", "id": call, "name": name, "input": tool_input}
            ],
        },
    }


def tool_result(
    stamp: str, call: str, *, error: bool = False, task: str = ""
) -> dict[str, object]:
    """Build the transcript entry of a tool result.

    :param task: The ID of the background task that the call started, if any.
    """
    return {
        "type": "user",
        "timestamp": stamp,
        "message": {
            "role": "user",
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": call,
                    "is_error": error,
                    "content": "Done.",
                }
            ],
        },
        "toolUseResult": {"backgroundTaskId": task} if task else {"stdout": ""},
    }


def end_notice(task: str, status: str) -> str:
    """Build the text that tells a session that a background task ended."""
    return (
        f"<task-notification>\n<task-id>{task}</task-id>\n"
        f"<status>{status}</status>\n</task-notification>"
    )


def write_transcript(path: Path, entries: list[dict[str, object]]) -> None:
    """Write transcript entries to a file, one JSON object for each line.

    Claude Code writes each character as UTF-8, with no `\\u` escape.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(f"{json.dumps(entry, ensure_ascii=False)}\n" for entry in entries),
        encoding="UTF-8",
    )


def scan_environment(scratch: Path, **extra: str) -> dict[str, str]:
    """Build an environment for the scanner that names no Claude Code session.

    The suite can itself run inside a Claude Code session, whose variables
    would point the scanner to a real transcript.

    :param scratch: The folder that the scanner must see as the temporary one.
    """
    environment = {
        name: value
        for name, value in os.environ.items()
        if name not in {"CLAUDE_CODE_SESSION_ID", "CLAUDE_CONFIG_DIR"}
    }
    for name in ("TMPDIR", "TEMP", "TMP"):
        environment[name] = str(scratch)
    return environment | extra


def run_session_scan(
    *arguments: str, environment: dict[str, str]
) -> subprocess.CompletedProcess[str]:
    """Run the transcript scanner the way the skill does, as a script."""
    return subprocess.run(
        [sys.executable, str(SESSION_SCAN), *arguments],
        capture_output=True,
        check=False,
        encoding="UTF-8",
        env=environment,
        text=True,
    )


def scan_sections(output: str) -> dict[str, list[str]]:
    """Split the output of the scanner into the lines of each titled section."""
    sections: dict[str, list[str]] = {}
    lines: list[str] = []
    for line in output.splitlines():
        title = re.fullmatch(r"== (.+) ==", line)
        if title:
            lines = sections.setdefault(title[1], [])
        else:
            lines.append(line)
    # A blank line stands between two sections, and belongs to neither.
    for body in sections.values():
        while body and not body[-1]:
            body.pop()
    return sections


def expected_sections(session: ScannedSession) -> dict[str, list[str]]:
    """Give the lines that the scanner must print for the synthetic session."""
    orchard = Path(os.path.realpath(session.orchard))
    notes = Path(os.path.realpath(session.notes))
    long_message = ("Prune " * 60).strip()
    return {
        # A mid-turn message is no `user` entry. The summary of a context, the
        # body of a skill, the output of a command, an end notice and the
        # prompt of a spawned agent are no messages of the user.
        "Messages of the user": [
            "2031-03-01T08:00:00Z PROMPT   Plant the pear trees near the café",
            "2031-03-01T08:05:00Z MID-TURN Did the plum trees flower?",
            "2031-03-01T08:20:00Z COMMAND  /harvest pears",
            f"2031-03-01T08:25:00Z PROMPT   {long_message[:300]} [+59 characters]",
            "2031-03-01T08:28:00Z COMMAND  /wrapup-session",
            "2031-03-01T08:32:00Z PROMPT   List the plums",
            "2031-03-01T08:36:00Z PROMPT   Close the season",
            "2031-03-01T08:39:00Z MID-TURN Keep the plums cool",
        ],
        # The edit of `plum.md` failed, so it wrote nothing. The spawned agent
        # wrote `cherry.md`.
        "Files written by the editing tools": [
            f"{orchard} (repository):",
            f"    1 {orchard / 'cherry.md'}",
            f"    2 {orchard / 'pear.md'}",
            f"    1 {orchard / 'yield.ipynb'}",
            "(no repository):",
            f"    1 {notes}",
            "(writes to temporary files: 1)",
        ],
        # `status` and `diff` change nothing, and `$grove` names no folder that
        # the scanner can read.
        "Repositories of the git -C calls": [
            f"{orchard}: calls: 4, writes: add, commit",
            "(calls that name the repository with a shell expansion: 1)",
        ],
        # The other two background commands ended, each with its own notice.
        "Background commands with no end notice": [
            "2031-03-01T08:12:00Z task-water water the pear trees",
            "(3 started: 1 completed, 1 failed)",
        ],
        # The list of plums closes no session: its turn did not run the skill. An
        # answer that only names the list is no closing report either.
        "Closing reports": [
            "2 found, at: 2031-03-01T08:30:00Z, 2031-03-01T08:40:00Z",
            "",
            "--- 2031-03-01T08:40:00Z ---",
            "## Done",
            "",
            "- [x] D1 Pick the plums",
            "",
            "## Left to do",
            "",
            "none",
        ],
    }


@pytest.fixture(scope="module")
def scanned_session(tmp_path_factory: pytest.TempPathFactory) -> ScannedSession:
    """Run the scanner once on the transcript of a synthetic session.

    The entries copy the shapes that Claude Code `2.1.352` writes.
    """
    root = tmp_path_factory.mktemp("session")
    orchard = root / "orchard"
    (orchard / ".git").mkdir(parents=True)
    scratch = root / "scratch"
    scratch.mkdir()
    # A path under no repository and under no temporary folder. It needs no
    # file: the scanner reads the path from the transcript.
    notes = Path(root.anchor, "orchard-notes", "plum.md")
    config = root / "config"
    transcript = config / "projects" / "-orchard" / "0a1b2c3d.jsonl"

    write_transcript(
        transcript,
        [
            typed("2031-03-01T08:00:00.000Z", "Plant the pear trees near the café"),
            tool_call(
                "2031-03-01T08:01:00.000Z",
                "write-pear",
                "Write",
                orchard,
                file_path=str(orchard / "pear.md"),
            ),
            tool_result("2031-03-01T08:01:01.000Z", "write-pear"),
            tool_call(
                "2031-03-01T08:01:30.000Z",
                "edit-pear",
                "Edit",
                orchard,
                file_path=str(orchard / "pear.md"),
            ),
            tool_result("2031-03-01T08:01:31.000Z", "edit-pear"),
            tool_call(
                "2031-03-01T08:02:00.000Z",
                "edit-plum",
                "Edit",
                orchard,
                file_path=str(orchard / "plum.md"),
            ),
            tool_result("2031-03-01T08:02:01.000Z", "edit-plum", error=True),
            tool_call(
                "2031-03-01T08:03:00.000Z",
                "write-notes",
                "Write",
                orchard,
                file_path=str(notes),
            ),
            tool_result("2031-03-01T08:03:01.000Z", "write-notes"),
            tool_call(
                "2031-03-01T08:03:30.000Z",
                "write-apple",
                "Write",
                orchard,
                file_path=str(scratch / "apple.md"),
            ),
            tool_result("2031-03-01T08:03:31.000Z", "write-apple"),
            tool_call(
                "2031-03-01T08:04:00.000Z",
                "edit-yield",
                "NotebookEdit",
                orchard,
                notebook_path=str(orchard / "yield.ipynb"),
            ),
            tool_result("2031-03-01T08:04:01.000Z", "edit-yield"),
            queued("2031-03-01T08:05:00.000Z", "Did the plum trees flower?", "human"),
            tool_call(
                "2031-03-01T08:06:00.000Z",
                "git-commit",
                "Bash",
                orchard,
                command=(
                    f"git -C '{orchard}' add -- pear.md && "
                    f"git -C '{orchard}' -c commit.gpgsign=false commit "
                    "--message 'Plant the pears'"
                ),
            ),
            tool_result("2031-03-01T08:06:01.000Z", "git-commit"),
            tool_call(
                "2031-03-01T08:07:00.000Z",
                "git-read",
                "Bash",
                orchard,
                command=(
                    f'git -C "{orchard}" status --short; git -C . diff --stat; '
                    'git -C "$grove" status'
                ),
            ),
            tool_result("2031-03-01T08:07:01.000Z", "git-read"),
            tool_call(
                "2031-03-01T08:10:00.000Z",
                "job-prune",
                "Bash",
                orchard,
                command="prune the pear trees",
                run_in_background=True,
            ),
            tool_result("2031-03-01T08:10:01.000Z", "job-prune", task="task-prune"),
            tool_call(
                "2031-03-01T08:11:00.000Z",
                "job-graft",
                "Bash",
                orchard,
                command="graft the plum trees",
                run_in_background=True,
            ),
            tool_result("2031-03-01T08:11:01.000Z", "job-graft", task="task-graft"),
            tool_call(
                "2031-03-01T08:12:00.000Z",
                "job-water",
                "Bash",
                orchard,
                command="water the pear trees",
                run_in_background=True,
            ),
            tool_result("2031-03-01T08:12:01.000Z", "job-water", task="task-water"),
            queued(
                "2031-03-01T08:13:00.000Z",
                end_notice("task-prune", "completed"),
                "task-notification",
            ),
            {
                "type": "user",
                "timestamp": "2031-03-01T08:14:00.000Z",
                "origin": {"kind": "task-notification"},
                "message": {
                    "role": "user",
                    "content": end_notice("task-graft", "failed"),
                },
            },
            {
                "type": "user",
                "timestamp": "2031-03-01T08:15:00.000Z",
                "isCompactSummary": True,
                "message": {
                    "role": "user",
                    "content": "Summary: the user asked to plant the apple trees.",
                },
            },
            {
                "type": "user",
                "timestamp": "2031-03-01T08:16:00.000Z",
                "isMeta": True,
                "message": {
                    "role": "user",
                    "content": [{"type": "text", "text": "Base directory: /harvest"}],
                },
            },
            {
                "type": "user",
                "timestamp": "2031-03-01T08:20:00.000Z",
                "message": {
                    "role": "user",
                    "content": (
                        "<command-name>/harvest</command-name>\n"
                        "<command-message>harvest</command-message>\n"
                        "<command-args>pears</command-args>"
                    ),
                },
            },
            {
                "type": "user",
                "timestamp": "2031-03-01T08:20:01.000Z",
                "message": {
                    "role": "user",
                    "content": (
                        "<local-command-stdout>Harvest done</local-command-stdout>"
                    ),
                },
            },
            typed("2031-03-01T08:25:00.000Z", "Prune " * 60),
            {
                "type": "user",
                "timestamp": "2031-03-01T08:28:00.000Z",
                "message": {
                    "role": "user",
                    "content": (
                        "<command-message>wrapup-session</command-message>\n"
                        "<command-name>/wrapup-session</command-name>"
                    ),
                },
            },
            said(
                "2031-03-01T08:30:00.000Z",
                "**Done**\n\n- [x] D1 Plant the pears\n\n"
                "**Left to do** (before the frost)\n\n- [ ] T1 Push: the orchard",
            ),
            typed("2031-03-01T08:32:00.000Z", "List the plums"),
            said(
                "2031-03-01T08:35:00.000Z",
                "**Left to do**\n\n- [ ] T1 Report: the plums",
            ),
            typed("2031-03-01T08:36:00.000Z", "Close the season"),
            tool_call(
                "2031-03-01T08:37:00.000Z",
                "skill-wrapup",
                "Skill",
                orchard,
                skill="wrapup-session",
            ),
            tool_result("2031-03-01T08:37:01.000Z", "skill-wrapup"),
            said("2031-03-01T08:38:00.000Z", "The *Left to do* list is short."),
            queued("2031-03-01T08:39:00.000Z", "Keep the plums cool", "human"),
            said(
                "2031-03-01T08:40:00.000Z",
                "## Done\n\n- [x] D1 Pick the plums\n\n## Left to do\n\nnone",
            ),
        ],
    )
    write_transcript(
        transcript.with_suffix("") / "subagents" / "agent-picker.jsonl",
        [
            {
                "type": "user",
                "timestamp": "2031-03-01T08:08:00.000Z",
                "message": {"role": "user", "content": "Pick the cherries"},
            },
            tool_call(
                "2031-03-01T08:08:30.000Z",
                "write-cherry",
                "Write",
                orchard,
                file_path=str(orchard / "cherry.md"),
            ),
            tool_result("2031-03-01T08:08:31.000Z", "write-cherry"),
        ],
    )

    result = run_session_scan(str(transcript), environment=scan_environment(scratch))
    assert result.returncode == 0, result.stderr
    return ScannedSession(
        config=config,
        notes=notes,
        orchard=orchard,
        output=result.stdout,
        scratch=scratch,
        transcript=transcript,
    )


@pytest.mark.parametrize("title", SCAN_SECTIONS)
def test_session_scan_section(scanned_session: ScannedSession, title: str) -> None:
    """Each section of the scanner lists what the session did, and nothing else."""
    sections = scan_sections(scanned_session.output)
    assert list(sections) == list(SCAN_SECTIONS)
    assert sections[title] == expected_sections(scanned_session)[title]


def test_session_scan_reads_the_transcript_of_its_own_session(
    scanned_session: ScannedSession,
) -> None:
    """With no path, the scanner reads the transcript that Claude Code names.

    Claude Code gives a session its ID in `CLAUDE_CODE_SESSION_ID`, and keeps
    the transcript under the `projects` folder of its configuration folder.
    """
    result = run_session_scan(
        environment=scan_environment(
            scanned_session.scratch,
            CLAUDE_CODE_SESSION_ID=scanned_session.transcript.stem,
            CLAUDE_CONFIG_DIR=str(scanned_session.config),
        )
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == scanned_session.output


def test_session_scan_fails_without_a_transcript(
    scanned_session: ScannedSession,
) -> None:
    """Outside a Claude Code session, the scanner asks for a path and prints nothing."""
    result = run_session_scan(environment=scan_environment(scanned_session.scratch))
    assert result.returncode == 2
    assert result.stdout == ""
    assert "No transcript found" in result.stderr
