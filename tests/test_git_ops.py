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

"""Tests for Git operations module."""

from __future__ import annotations

import base64
import contextlib
import logging
import re
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from click_extra.testing import CliRunner
from packaging.version import Version

from repomatic.cli.main import repomatic
from repomatic.git_ops import (
    COMMIT_IDENTITY_EMAIL,
    COMMIT_IDENTITY_NAME,
    FULL_SHA_PATTERN,
    GitError,
    LeaseRejected,
    ObjectFormat,
    WorkTreeState,
    changed_paths,
    checkout,
    commit_exists,
    commit_staged,
    commit_tracked,
    count_commits_between,
    create_and_push_tag,
    create_branch,
    current_branch,
    deepen_until_related,
    delete_branch,
    delete_remote_branch,
    discard_changes,
    fetch_commit,
    fetch_remote_branch,
    force_push_branch,
    get_all_version_tags,
    get_commit,
    get_latest_tag_version,
    get_release_version_from_commits,
    git_dir_path,
    head_sha,
    is_ancestor,
    is_shallow,
    list_commits,
    merge_base,
    merge_texts,
    push_credentials,
    read_work_tree,
    rebase_onto,
    restore_paths,
    show_file,
    stage_all,
    tracked_paths,
    tree_sha,
)
from repomatic.metadata.project import is_version_bump_allowed
from repomatic.pyproject import get_current_version
from tests.conftest import make_shallow_clone, run_git, seed_commit

# --- Repository fixtures ---


@pytest.fixture
def git_workdir(tmp_path, monkeypatch, hermetic_git):
    """A working clone (cwd) of a bare `origin` remote, one commit on main."""
    remote = tmp_path / "remote.git"
    run_git("init", "--bare", "--initial-branch=main", str(remote), cwd=tmp_path)
    work = tmp_path / "work"
    run_git("clone", str(remote), str(work), cwd=tmp_path)
    run_git("checkout", "-B", "main", cwd=work)
    seed_commit(work, "seed.txt", "seed\n", "Seed commit")
    run_git("push", "--set-upstream", "origin", "main", cwd=work)
    monkeypatch.chdir(work)
    return work


@pytest.fixture
def shallow_clone(monkeypatch, hermetic_git, git_repository):
    """The SHAs of a depth-1 clone's remote history, the clone being the cwd.

    Runs once per object format, through {func}`~click_extra.pytest.git_repository`.
    """
    clone, shas = make_shallow_clone(git_repository)
    monkeypatch.chdir(clone)
    return shas


# --- Object formats ---


def test_object_format_names_the_shas_of_its_repository(
    hermetic_git, git_repository, git_object_format
):
    """A format's null SHA and pattern take the length of the SHAs git gives."""
    seed_commit(git_repository, "fruits.txt", "apple\n", "Add apple")
    head = run_git("rev-parse", "HEAD", cwd=git_repository).strip()
    tree = run_git("rev-parse", "HEAD^{tree}", cwd=git_repository).strip()
    object_format = ObjectFormat(git_object_format)

    assert len(head) == len(tree) == object_format.hex_length
    assert object_format.null_sha == "0" * len(head)
    assert ObjectFormat.is_null(object_format.null_sha)
    assert not ObjectFormat.is_null(head)
    assert re.fullmatch(FULL_SHA_PATTERN, head)
    assert re.fullmatch(FULL_SHA_PATTERN, tree)


@pytest.mark.parametrize(
    ("sha", "expected"),
    (
        pytest.param("0" * 40, True, id="sha1-null"),
        pytest.param("0" * 64, True, id="sha256-null"),
        pytest.param("", False, id="empty"),
        pytest.param("0" * 7, False, id="short"),
        pytest.param("0" * 50, False, id="no-format"),
        pytest.param("0" * 39 + "1", False, id="sha1-commit"),
        pytest.param("0" * 63 + "1", False, id="sha256-commit"),
    ),
)
def test_is_null_takes_the_null_sha_of_each_format(sha, expected):
    """Only 40 or 64 zeros are null, whatever the format of the repository."""
    assert ObjectFormat.is_null(sha) is expected


@pytest.mark.parametrize(
    ("sha", "matches"),
    (
        pytest.param("a" * 40, True, id="sha1"),
        pytest.param("a" * 64, True, id="sha256"),
        pytest.param("a" * 39, False, id="short"),
        pytest.param("a" * 50, False, id="no-format"),
        pytest.param("a" * 65, False, id="too-long"),
        pytest.param("A" * 40, False, id="uppercase"),
    ),
)
def test_full_sha_pattern_matches_each_format_length(sha, matches):
    """A full SHA has the length of a format, in the lowercase git prints."""
    assert bool(re.fullmatch(FULL_SHA_PATTERN, sha)) is matches


def test_full_sha_pattern_takes_a_whole_sha256_sha():
    """An unanchored search takes all 64 characters of a SHA-256 SHA."""
    sha = "b" * 64
    match = re.search(FULL_SHA_PATTERN, f"papaya@{sha} # v1.0.0")
    assert match is not None
    assert match.group() == sha


# --- Errors and reads ---


def test_git_error_carries_stderr(git_workdir):
    """A failure names the command and carries git's own error output."""
    with pytest.raises(GitError) as excinfo:
        get_commit("no-such-papaya")
    error = excinfo.value
    assert error.returncode == 128
    assert str(error).startswith("git log ")
    assert "no-such-papaya" in error.stderr
    assert error.stderr.strip() in str(error)
    # Callers handling any failed external command catch it too.
    assert isinstance(error, subprocess.CalledProcessError)
    assert isinstance(error, RuntimeError)


def test_show_file_reads_a_past_commit_in_place(git_workdir):
    """A past version of a file is read without moving `HEAD`."""
    first = head_sha()
    seed_commit(git_workdir, "seed.txt", "changed\n", "Change the seed")
    tip = head_sha()

    assert show_file(first, "seed.txt") == "seed\n"
    assert show_file(tip, "seed.txt") == "changed\n"
    assert show_file(first, "missing.txt") is None
    assert head_sha() == tip


# --- Work tree probes ---


def test_read_work_tree_lists_every_uncommitted_path(git_workdir):
    """Staged, unstaged, deleted and untracked paths all count, by their name."""
    seed_commit(git_workdir, "fruits.txt", "papaya\n", "Add fruits")
    (git_workdir / "seed.txt").write_text("changed\n", encoding="UTF-8")
    run_git("rm", "--quiet", "fruits.txt", cwd=git_workdir)
    orchard = git_workdir / "orchard"
    orchard.mkdir()
    (orchard / "kiwi pear.txt").write_text("kiwi\n", encoding="UTF-8")

    assert read_work_tree(git_workdir) == WorkTreeState(
        head_sha(), ("fruits.txt", "orchard/kiwi pear.txt", "seed.txt")
    )


def test_read_work_tree_before_the_first_commit(tmp_path, hermetic_git):
    """A tree with no commit yet has no `HEAD` to name."""
    run_git("init", "--initial-branch=main", cwd=tmp_path)
    (tmp_path / "seed.txt").write_text("seed\n", encoding="UTF-8")

    assert read_work_tree(tmp_path) == WorkTreeState(None, ("seed.txt",))


def test_work_tree_probes_need_the_top_level(git_workdir, tmp_path):
    """A directory below the top level, or outside any tree, reads as `None`."""
    orchard = git_workdir / "orchard"
    orchard.mkdir()
    meadow = tmp_path / "meadow"
    meadow.mkdir()

    for directory in (orchard, meadow):
        assert read_work_tree(directory) is None
        assert git_dir_path(directory, "papaya.json") is None


def test_git_dir_path_is_per_worktree(git_workdir, tmp_path):
    """Each linked worktree gets a path of its own, in the git directory."""
    linked = tmp_path / "linked"
    run_git("worktree", "add", "--quiet", "--detach", str(linked), cwd=git_workdir)

    main = git_dir_path(git_workdir, "papaya.json")
    branch = git_dir_path(linked, "papaya.json")

    assert main == git_workdir / ".git" / "papaya.json"
    assert branch is not None
    assert branch.parent.name == "linked"
    assert branch.parent.parent.name == "worktrees"


# --- Tags ---


def test_create_and_push_tag_publishes_the_tag(git_workdir, tmp_path):
    """The tag lands on the remote, at `HEAD` by default."""
    assert create_and_push_tag("v1.0.0") is True
    remote_tags = run_git("tag", "--list", cwd=tmp_path / "remote.git")
    assert remote_tags.split() == ["v1.0.0"]
    tagged = run_git("rev-list", "-n", "1", "v1.0.0", cwd=git_workdir)
    assert tagged.strip() == head_sha()


def test_create_and_push_tag_at_commit_without_push(git_workdir, tmp_path):
    """A tag can point at an older commit, and stay local."""
    base = head_sha()
    seed_commit(git_workdir, "fruits.txt", "papaya\n", "Add fruits")

    assert create_and_push_tag("v1.0.0", commit=base, push=False) is True
    tagged = run_git("rev-list", "-n", "1", "v1.0.0", cwd=git_workdir)
    assert tagged.strip() == base
    assert not run_git("tag", "--list", cwd=tmp_path / "remote.git").strip()


def test_create_and_push_tag_skips_an_existing_tag(git_workdir):
    """Re-running the tag step is a no-op, unless asked to fail."""
    assert create_and_push_tag("v1.0.0", push=False) is True
    assert create_and_push_tag("v1.0.0", push=False) is False
    with pytest.raises(ValueError, match="already exists"):
        create_and_push_tag("v1.0.0", push=False, skip_existing=False)


def test_create_and_push_tag_matches_the_exact_tag(git_workdir):
    """A tag whose name only ends like the one asked for is not a match."""
    run_git("tag", "release/v1.0.0", cwd=git_workdir)
    assert create_and_push_tag("v1.0.0", push=False) is True


def test_git_tag_command_reports_each_outcome(git_workdir, tmp_path):
    """The command reports a new tag, skips an existing one, or fails on it."""
    output = tmp_path / "github-output.txt"
    runner = CliRunner()

    result = runner.invoke(
        repomatic, ["git-tag", "--tag", "v1.0.0", "--output", str(output)]
    )
    assert result.exit_code == 0, result.output
    assert "Created and pushed tag 'v1.0.0'" in result.output
    assert output.read_text(encoding="UTF-8") == "created=true\n"

    result = runner.invoke(
        repomatic, ["git-tag", "--tag", "v1.0.0", "--output", str(output)]
    )
    assert result.exit_code == 0, result.output
    assert "Tag 'v1.0.0' already exists, skipped." in result.output
    assert output.read_text(encoding="UTF-8") == "created=false\n"

    result = runner.invoke(repomatic, ["git-tag", "--tag", "v1.0.1", "--no-push"])
    assert result.exit_code == 0, result.output
    assert "Created tag 'v1.0.1'" in result.output

    result = runner.invoke(
        repomatic, ["git-tag", "--tag", "v1.0.0", "--error-existing"]
    )
    assert result.exit_code == 1, result.output
    assert "Tag 'v1.0.0' already exists." in result.output


def test_version_tags_skip_names_that_do_not_parse(git_workdir):
    """A tag the glob selects but PEP 440 refuses is left out of every reader."""
    for tag in ("v1.2.3", "v1.2.3_hotfix", "v1.10.0", "nightly"):
        run_git("tag", tag, cwd=git_workdir)

    assert get_latest_tag_version() == Version("1.10.0")
    assert set(get_all_version_tags()) == {"1.2.3", "1.10.0"}


# --- Shallow clones ---


def test_fetch_commit_brings_a_commit_without_its_history(shallow_clone):
    """A commit fetched on its own is a boundary of its own."""
    oldest, tip = shallow_clone[0], shallow_clone[-1]
    assert is_shallow()
    assert not commit_exists(oldest)

    assert fetch_commit(oldest) is True
    assert commit_exists(oldest)
    assert merge_base(oldest, tip) is None
    # Already present: nothing to fetch.
    assert fetch_commit(oldest) is True


def test_fetch_commit_reports_a_commit_the_remote_does_not_serve(shallow_clone):
    assert fetch_commit("f" * 40) is False


def test_deepening_relates_a_commit_fetched_on_its_own(shallow_clone):
    """Presence of both ends is not enough to walk the range between them.

    The order `metadata` resolves its keys in can fetch the start of the range
    before the range itself is resolved. A range walked from there would stop
    at the boundary of the clone, and miss every commit below the tip.
    """
    start, end = shallow_clone[1], shallow_clone[-1]
    assert fetch_commit(start)

    assert deepen_until_related(start, end, depth=1) is True
    assert [commit.hash for commit in list_commits(start, end)] == shallow_clone[2:]


def test_deepening_gives_up_after_its_attempts(shallow_clone):
    start, end = shallow_clone[0], shallow_clone[-1]
    assert fetch_commit(start)

    assert deepen_until_related(start, end, attempts=1, depth=1) is False


def test_deepening_stops_on_a_complete_clone(git_workdir):
    """A complete clone has no boundary to deepen: unrelated commits stay so."""
    assert not is_shallow()
    assert deepen_until_related("f" * 40, head_sha()) is False


@pytest.mark.repo_maintenance
def test_get_latest_tag_version():
    """Test that we can retrieve the latest Git tag version."""
    latest = get_latest_tag_version()
    # In CI environments with shallow clones, tags may not be available.
    if latest is None:
        pytest.skip("No release tags available (shallow clone in CI).")
    assert isinstance(latest, Version)
    # Sanity check: version should be a reasonable semver.
    assert latest.major >= 0
    assert latest.minor >= 0
    assert latest.micro >= 0


@pytest.mark.repo_maintenance
def test_get_release_version_from_commits():
    """Test that get_release_version_from_commits returns expected type.

    This function searches recent commits for release messages matching
    ``[changelog] Release vX.Y.Z`` pattern and extracts the version.
    """
    result = get_release_version_from_commits()
    # Result can be None (no release commits) or a Version object.
    assert result is None or isinstance(result, Version)
    if result is not None:
        # Sanity check: version should be a reasonable semver.
        assert result.major >= 0
        assert result.minor >= 0
        assert result.micro >= 0


@pytest.mark.repo_maintenance
def test_get_release_version_from_commits_max_count():
    """Test that max_count parameter limits commit search."""
    # With max_count=1, we only check the HEAD commit.
    result = get_release_version_from_commits(max_count=1)
    assert result is None or isinstance(result, Version)

    # With max_count=0, no commits should be checked.
    result = get_release_version_from_commits(max_count=0)
    assert result is None


@pytest.mark.repo_maintenance
def test_is_version_bump_allowed_returns_bool():
    """Test that is_version_bump_allowed returns a boolean."""
    # Test minor check.
    result = is_version_bump_allowed("minor")
    assert isinstance(result, bool)

    # Test major check.
    result = is_version_bump_allowed("major")
    assert isinstance(result, bool)


def test_is_version_bump_allowed_invalid_part():
    """Test that is_version_bump_allowed raises for invalid parts."""
    with pytest.raises(ValueError, match="Invalid version part"):
        is_version_bump_allowed("patch")  # ty: ignore[invalid-argument-type]


@pytest.mark.repo_maintenance
def test_is_version_bump_allowed_current_repo():
    """Test the version bump check logic against the current repository state.

    This test verifies the correct behavior based on comparing current version
    in pyproject.toml against the latest Git tag.
    """
    current_version_str = get_current_version()
    assert current_version_str is not None
    current = Version(current_version_str)

    latest_tag = get_latest_tag_version()
    # In CI environments with shallow clones, tags may not be available.
    if latest_tag is None:
        pytest.skip("No release tags available (shallow clone in CI).")

    # Verify the logic matches what the function should return.
    minor_allowed = is_version_bump_allowed("minor")
    major_allowed = is_version_bump_allowed("major")

    # Expected: minor bump blocked if minor already ahead (within same major).
    expected_minor_blocked = current.major > latest_tag.major or (
        current.major == latest_tag.major and current.minor > latest_tag.minor
    )
    assert minor_allowed == (not expected_minor_blocked)

    # Expected: major bump blocked if major already ahead.
    expected_major_blocked = current.major > latest_tag.major
    assert major_allowed == (not expected_major_blocked)


@pytest.mark.parametrize(
    ("current", "released", "part", "allowed"),
    (
        # Only the patch moved since the release: neither part has been bumped
        # in this cycle, so both are still on the table.
        ("5.0.2", "5.0.1", "minor", True),
        ("5.0.2", "5.0.1", "major", True),
        # The minor was already bumped: bumping it again would double-increment,
        # but the major is untouched and still allowed.
        ("5.1.0", "5.0.1", "minor", False),
        ("5.1.0", "5.0.1", "major", True),
        # The major was already bumped, which blocks both parts.
        ("6.0.0", "5.0.1", "minor", False),
        ("6.0.0", "5.0.1", "major", False),
    ),
)
def test_is_version_bump_allowed_uses_commit_fallback(
    monkeypatch, current, released, part, allowed
):
    """With no tag reachable, the verdict comes from the release commit.

    The release workflow pushes its tag after the bump job starts, so a shallow
    clone or a plain race leaves `get_latest_tag_version` empty. Parsing the
    release commit is what keeps the guard working through that window; without
    the fallback the check fails open and allows a double increment.
    """
    monkeypatch.setattr(
        "repomatic.metadata.project.get_current_version",
        lambda: current,
    )
    monkeypatch.setattr(
        "repomatic.metadata.project.get_latest_tag_version", lambda: None
    )
    monkeypatch.setattr(
        "repomatic.metadata.project.get_release_version_from_commits",
        lambda: Version(released),
    )
    assert is_version_bump_allowed(part) is allowed


def test_is_version_bump_allowed_without_tags_or_commits(monkeypatch):
    """Nothing to compare against fails open, so a release is never blocked."""
    monkeypatch.setattr(
        "repomatic.metadata.project.get_current_version",
        lambda: "5.0.2",
    )
    monkeypatch.setattr(
        "repomatic.metadata.project.get_latest_tag_version", lambda: None
    )
    monkeypatch.setattr(
        "repomatic.metadata.project.get_release_version_from_commits", lambda: None
    )
    assert is_version_bump_allowed("minor") is True


# --- Branch primitives behind `repomatic pr-sync` ---
#
# These are the one part of this module whose contract lives in git's behaviour
# rather than in its argv, so they run against the real `git_workdir` clone
# instead of a mock.


def test_branch_cycle_publishes_and_restores(git_workdir):
    """A publish leaves the remote updated and the checkout exactly as found."""
    base_sha = head_sha()
    assert current_branch() == "main"
    assert fetch_remote_branch("sync-fruits") is None
    assert stage_all() is False

    (git_workdir / "fruits.txt").write_text("papaya\nquince\n", encoding="UTF-8")
    (git_workdir / "extra.txt").write_text("untracked\n", encoding="UTF-8")
    assert stage_all() is True
    create_branch("tmp-publish")
    published = commit_staged("Sync fruits")
    force_push_branch("tmp-publish", "sync-fruits", expected_sha=None)
    checkout("main")
    delete_branch("tmp-publish")

    assert head_sha() == base_sha
    # Untracked output went into the commit, so the tree comes back clean.
    assert not (git_workdir / "extra.txt").exists()
    assert fetch_remote_branch("sync-fruits") == published
    assert count_commits_between(base_sha, published) == 1


def test_discard_changes_drops_what_a_failed_commit_staged(git_workdir):
    """The index goes back to `HEAD` with the tree, untracked files aside.

    An updater whose commit fails after its `git add` leaves its diff staged.
    Restored from the index alone, the tree would keep that diff, and the
    whole-tree stage of the next updater would publish it in its own pull
    request.
    """
    (git_workdir / "seed.txt").write_text("papaya\n", encoding="UTF-8")
    (git_workdir / "fruits.txt").write_text("quince\n", encoding="UTF-8")
    assert stage_all() is True
    (git_workdir / "seed.txt").write_text("melon\n", encoding="UTF-8")
    (git_workdir / "leftover.txt").write_text("stray\n", encoding="UTF-8")

    discard_changes()

    assert (git_workdir / "seed.txt").read_text(encoding="UTF-8") == "seed\n"
    assert not (git_workdir / "fruits.txt").exists()
    assert (git_workdir / "leftover.txt").exists()
    assert run_git("diff", "--cached", "--name-only", cwd=git_workdir) == ""


def test_changed_paths_lists_what_a_reset_would_discard(git_workdir):
    """Staged and unstaged changes count, a rename as its two paths.

    An untracked file is no change: no reset to `HEAD` touches it.
    """
    assert changed_paths() == ()
    seed_commit(git_workdir, "pears.txt", "pear\n", "Seed pears")
    (git_workdir / "seed.txt").write_text("papaya\n", encoding="UTF-8")
    run_git("mv", "pears.txt", "plums.txt", cwd=git_workdir)
    (git_workdir / "kiwis.txt").write_text("kiwi\n", encoding="UTF-8")
    run_git("add", "kiwis.txt", cwd=git_workdir)
    (git_workdir / "notes.txt").write_text("untracked\n", encoding="UTF-8")

    assert changed_paths() == ("kiwis.txt", "pears.txt", "plums.txt", "seed.txt")


def test_tracked_paths_lists_the_index(git_workdir):
    """A staged file counts, an untracked one does not, and no name is quoted.

    Without `-z`, git quotes a path holding a non-ASCII character, so the
    accented name would never match the filter entry that spells it.
    """
    (git_workdir / "fruit salad").mkdir()
    seed_commit(git_workdir, "fruit salad/kiwi é.txt", "kiwi\n", "Seed kiwis")
    (git_workdir / "pears.txt").write_text("pear\n", encoding="UTF-8")
    run_git("add", "pears.txt", cwd=git_workdir)
    (git_workdir / "notes.txt").write_text("untracked\n", encoding="UTF-8")

    assert tracked_paths() == ("fruit salad/kiwi é.txt", "pears.txt", "seed.txt")


def test_tracked_paths_outside_a_checkout(tmp_path, monkeypatch, hermetic_git):
    """A directory in no git checkout raises, so a caller can report a skip."""
    monkeypatch.chdir(tmp_path)
    with pytest.raises(GitError):
        tracked_paths()


def test_stage_all_pathspec_leaves_everything_else_dirty(git_workdir):
    """A scoped stage commits its pathspec and nothing else.

    The case that needs it: a job installing its own tooling into the checkout,
    where the whole-tree default would publish the installation alongside the
    output. Anything outside the pathspec stays in the working tree, so it goes
    away with the throwaway branch instead of into the pull request.
    """
    (git_workdir / "fruits.txt").write_text("papaya\nquince\n", encoding="UTF-8")
    (git_workdir / "package-lock.json").write_text("{}\n", encoding="UTF-8")

    assert stage_all(["fruits.txt"]) is True
    create_branch("tmp-scoped")
    commit_staged("Sync fruits")

    # The lock file never reached the commit, and is still sitting in the tree.
    assert (git_workdir / "package-lock.json").exists()
    assert stage_all(["fruits.txt"]) is False
    assert stage_all() is True


def test_commit_tracked_leaves_untracked_files_out(git_workdir):
    """Only tracked files enter the commit, authored by the CI bot.

    The release commits carry what the freeze edited: a file a tool left in
    the checkout must not ride along into a published tag.
    """
    (git_workdir / "seed.txt").write_text("papaya\n", encoding="UTF-8")
    (git_workdir / "leftover.txt").write_text("stray\n", encoding="UTF-8")

    sha = commit_tracked("[changelog] Release v1.2.3")

    assert sha == head_sha()
    log = run_git("log", "-1", "--format=%an <%ae>%n%s", cwd=git_workdir)
    assert log.splitlines() == [
        f"{COMMIT_IDENTITY_NAME} <{COMMIT_IDENTITY_EMAIL}>",
        "[changelog] Release v1.2.3",
    ]
    assert run_git(
        "show", "--name-only", "--format=", "HEAD", cwd=git_workdir
    ).split() == ["seed.txt"]
    assert (git_workdir / "leftover.txt").exists()


def test_commit_tracked_refuses_an_empty_commit(git_workdir):
    """A freeze that changed nothing is an error, never an empty release commit."""
    with pytest.raises(GitError):
        commit_tracked("[changelog] Release v1.2.3")


def test_stage_all_pathspec_matching_nothing_reports_no_work(git_workdir):
    """A pathspec no dirty file matches is not a commit waiting to happen."""
    (git_workdir / "package-lock.json").write_text("{}\n", encoding="UTF-8")

    assert stage_all(["fruits.txt"]) is False


def test_stage_all_stale_pathspec_does_not_cost_the_others(git_workdir):
    """One unresolvable entry no longer takes the whole staging down with it.

    `git add` refuses the entire invocation on its first unmatched pathspec, so
    an allowlist naming output a run happened not to produce would stage
    nothing rather than stage the rest.
    """
    (git_workdir / "fruits.txt").write_text("papaya\nquince\n", encoding="UTF-8")

    assert stage_all(["fruits.txt", "vegetables.txt"]) is True
    create_branch("tmp-mixed")
    commit_staged("Sync fruits")
    assert not (git_workdir / "vegetables.txt").exists()


def test_rebuilding_the_same_output_yields_the_same_tree(git_workdir):
    """The comparison that keeps an unchanged job from re-pushing."""
    (git_workdir / "fruits.txt").write_text("papaya\nquince\n", encoding="UTF-8")
    stage_all()
    create_branch("tmp-first")
    first = commit_staged("Sync fruits")
    force_push_branch("tmp-first", "sync-fruits", expected_sha=None)
    checkout("main")
    delete_branch("tmp-first")

    (git_workdir / "fruits.txt").write_text("papaya\nquince\n", encoding="UTF-8")
    stage_all()
    create_branch("tmp-second")
    second = commit_staged("Sync fruits")
    # Deliberately not comparing commit SHAs: rebuilding the same tree on the
    # same parent within the same second reproduces the commit byte for byte,
    # so the two SHAs are equal as often as not. The tree is the stable signal,
    # which is why `_needs_push` compares that and never the commit.
    assert tree_sha(second) == tree_sha(first)

    (git_workdir / "fruits.txt").write_text(
        "papaya\nquince\nrhubarb\n", encoding="UTF-8"
    )
    stage_all()
    changed = commit_staged("Sync fruits again")
    assert tree_sha(changed) != tree_sha(first)


def test_force_push_refuses_an_outdated_lease(git_workdir):
    """A branch that moved since the caller looked is not silently overwritten."""

    def publish(content: str, branch: str, expected_sha: str | None) -> str:
        (git_workdir / "fruits.txt").write_text(content, encoding="UTF-8")
        stage_all()
        create_branch(branch)
        sha = commit_staged("Sync fruits")
        force_push_branch(branch, "sync-fruits", expected_sha=expected_sha)
        checkout("main")
        return sha

    observed = publish("papaya\nquince\n", "tmp-first", None)
    # A concurrent writer moves the branch on after this run read it.
    publish("papaya\nrhubarb\n", "tmp-concurrent", observed)

    # Our run now pushes against the tip it saw at the top, which is stale.
    (git_workdir / "fruits.txt").write_text("papaya\nsorrel\n", encoding="UTF-8")
    stage_all()
    create_branch("tmp-late")
    commit_staged("Sync fruits")
    with pytest.raises(LeaseRejected):
        force_push_branch("tmp-late", "sync-fruits", expected_sha=observed)


def test_force_push_tells_a_lost_lease_from_other_failures(git_workdir):
    """A push failing for another reason than a moved branch is no lost lease."""
    with pytest.raises(GitError) as excinfo:
        force_push_branch(
            "main", "sync-fruits", expected_sha=head_sha(), remote="nowhere"
        )
    assert not isinstance(excinfo.value, LeaseRejected)


def test_force_push_rejection_carries_stderr(git_workdir, caplog):
    """A rejected push raises with git's stderr, and logs nothing on its own."""
    caplog.set_level(logging.ERROR)

    def publish(content: str, branch: str, expected_sha: str | None) -> str:
        (git_workdir / "fruits.txt").write_text(content, encoding="UTF-8")
        stage_all()
        create_branch(branch)
        sha = commit_staged("Sync fruits")
        force_push_branch(branch, "sync-fruits", expected_sha=expected_sha)
        checkout("main")
        return sha

    observed = publish("papaya\nquince\n", "tmp-first", None)
    publish("papaya\nrhubarb\n", "tmp-concurrent", observed)

    (git_workdir / "fruits.txt").write_text("papaya\nsorrel\n", encoding="UTF-8")
    stage_all()
    create_branch("tmp-late")
    commit_staged("Sync fruits")
    with pytest.raises(GitError) as excinfo:
        force_push_branch("tmp-late", "sync-fruits", expected_sha=observed)

    assert str(excinfo.value).startswith("git push ")
    assert "sync-fruits" in str(excinfo.value)
    assert excinfo.value.stderr.strip() in str(excinfo.value)
    assert not caplog.records


def test_branch_deletion_is_idempotent(git_workdir):
    """Both deletions tolerate a branch that is already gone."""
    (git_workdir / "fruits.txt").write_text("papaya\nquince\n", encoding="UTF-8")
    stage_all()
    create_branch("tmp-delete")
    commit_staged("Sync fruits")
    force_push_branch("tmp-delete", "sync-fruits", expected_sha=None)
    checkout("main")

    delete_remote_branch("sync-fruits")
    assert fetch_remote_branch("sync-fruits") is None
    delete_remote_branch("sync-fruits")

    delete_branch("tmp-delete")
    delete_branch("tmp-delete")


# --- Push credentials ---


API_TOKEN = "kiwi-token"
"""The token of the GitHub API calls, which a push must send."""

CHECKOUT_TOKEN = "fig-token"
"""The token a test stores the way `actions/checkout` does."""


def _basic_header(token: str) -> str:
    """The `Authorization` value that git sends for *token*."""
    credential = base64.b64encode(f"x-access-token:{token}".encode()).decode()
    return f"basic {credential}"


@pytest.fixture
def api_token(monkeypatch):
    """Run as a GitHub Actions job whose API token is {data}`API_TOKEN`."""
    monkeypatch.setattr("repomatic.git_ops.is_github_ci", lambda: True)
    for name in (
        "GITHUB_SERVER_URL",
        "GITHUB_TOKEN",
        "GIT_CONFIG_COUNT",
        "REPOMATIC_PAT",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GH_TOKEN", API_TOKEN)


@pytest.fixture
def header_recorder(monkeypatch):
    """An HTTP remote that records the `Authorization` headers of each request.

    It answers each request with `403`, which ends a push at its first request.
    A sandbox can refuse the bind on the loopback: the test is then skipped.

    :return: The origin of the remote, and the headers of each request.
    """
    seen: list[list[str]] = []

    class Recorder(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            seen.append(self.headers.get_all("Authorization") or [])
            self.send_response(403)
            self.send_header("Content-Length", "0")
            self.end_headers()

        do_POST = do_GET

        def log_message(self, format: str, *args: object) -> None:
            """Keep the request lines out of the test output."""

    try:
        server = ThreadingHTTPServer(("127.0.0.1", 0), Recorder)
    except PermissionError as error:
        pytest.skip(f"cannot bind the remote on the loopback: {error}")
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(name.lower(), raising=False)
    # A refused credential must fail the push, not wait for a password.
    monkeypatch.setenv("GIT_TERMINAL_PROMPT", "0")
    with server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            yield f"http://127.0.0.1:{server.server_address[1]}", seen
        finally:
            server.shutdown()


def test_push_credentials_replace_the_checkout_header(api_token):
    """An empty value clears the stored header, then the API token's follows."""
    key = "http.https://github.com/.extraheader"
    assert push_credentials() == {
        "GIT_CONFIG_COUNT": "2",
        "GIT_CONFIG_KEY_0": key,
        "GIT_CONFIG_VALUE_0": "",
        "GIT_CONFIG_KEY_1": key,
        "GIT_CONFIG_VALUE_1": f"AUTHORIZATION: {_basic_header(API_TOKEN)}",
    }


def test_push_credentials_follow_the_entries_of_the_environment(api_token, monkeypatch):
    """The entries come after those of the environment, keyed on its server."""
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GITHUB_SERVER_URL", "https://orchard.example.com:8443/")
    credentials = push_credentials()
    key = "http.https://orchard.example.com:8443/.extraheader"
    assert credentials["GIT_CONFIG_COUNT"] == "3"
    assert credentials["GIT_CONFIG_KEY_1"] == credentials["GIT_CONFIG_KEY_2"] == key
    assert "GIT_CONFIG_KEY_0" not in credentials


@pytest.mark.parametrize(
    ("in_github_actions", "token"),
    (
        pytest.param(False, API_TOKEN, id="outside-github-actions"),
        pytest.param(True, "", id="no-token"),
    ),
)
def test_push_credentials_stay_empty(api_token, monkeypatch, in_github_actions, token):
    """A push keeps the credentials of the checkout when no API token applies."""
    monkeypatch.setattr("repomatic.git_ops.is_github_ci", lambda: in_github_actions)
    monkeypatch.setenv("GH_TOKEN", token)
    assert push_credentials() == {}


@pytest.mark.parametrize(
    "push",
    (
        pytest.param(
            lambda: force_push_branch("main", "sync-fruits", expected_sha=None),
            id="force-push",
        ),
        pytest.param(lambda: delete_remote_branch("sync-fruits"), id="delete"),
    ),
)
def test_pushes_send_the_api_token_alone(
    git_workdir, tmp_path, api_token, header_recorder, monkeypatch, push
):
    """A push sends the API token in place of the header the checkout stored.

    The stored header sits in an included file, as `actions/checkout` writes it.
    The push outside GitHub Actions is the control: the remote sees that header.
    """
    origin, seen = header_recorder
    run_git("remote", "set-url", "origin", f"{origin}/fruits.git", cwd=git_workdir)
    stored = tmp_path / "credentials.config"
    run_git(
        "config",
        "--file",
        str(stored),
        f"http.{origin}/.extraheader",
        f"AUTHORIZATION: {_basic_header(CHECKOUT_TOKEN)}",
        cwd=git_workdir,
    )
    run_git("config", "include.path", str(stored), cwd=git_workdir)
    monkeypatch.setenv("GITHUB_SERVER_URL", origin)

    for in_github_actions, token in ((False, CHECKOUT_TOKEN), (True, API_TOKEN)):
        seen.clear()
        monkeypatch.setattr(
            "repomatic.git_ops.is_github_ci", lambda value=in_github_actions: value
        )
        with contextlib.suppress(GitError):
            push()
        assert seen
        assert {tuple(headers) for headers in seen} == {(_basic_header(token),)}


def test_fetch_remote_branch_raises_when_the_remote_cannot_be_read(
    git_workdir, tmp_path
):
    """An unreachable remote is an error, not a missing branch."""
    run_git("remote", "set-url", "origin", str(tmp_path / "gone.git"), cwd=git_workdir)

    with pytest.raises(GitError) as excinfo:
        fetch_remote_branch("main")

    assert str(excinfo.value).startswith("git fetch ")
    assert excinfo.value.stderr.strip() in str(excinfo.value)


def test_fetch_remote_branch_raises_when_an_existing_branch_fails(git_workdir):
    """A branch the remote holds is never reported missing, whatever failed."""
    # Without its remote-tracking ref, the fetch has to write one, behind a lock.
    run_git("update-ref", "-d", "refs/remotes/origin/main", cwd=git_workdir)
    lock = git_workdir / ".git" / "refs" / "remotes" / "origin" / "main.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text("", encoding="UTF-8")

    with pytest.raises(GitError) as excinfo:
        fetch_remote_branch("main")

    assert "main.lock" in str(excinfo.value)


def test_is_ancestor_reads_both_directions(git_workdir):
    base = head_sha()
    (git_workdir / "fruits.txt").write_text("papaya\n", encoding="UTF-8")
    stage_all()
    create_branch("tmp-ahead")
    ahead = commit_staged("Add fruits")

    assert is_ancestor(base, ahead) is True
    assert is_ancestor(ahead, base) is False
    assert merge_base(base, ahead) == base


_FRUITS = "apple\nbanana\ncherry\ndate\nelderberry\nfig\ngrape\n"


@pytest.mark.parametrize(
    ("current", "other", "merged"),
    (
        pytest.param(
            _FRUITS.replace("apple", "apricot"),
            _FRUITS.replace("apple", "apricot"),
            _FRUITS.replace("apple", "apricot"),
            id="same-change-on-both-sides",
        ),
        pytest.param(
            _FRUITS.replace("apple", "apricot"),
            _FRUITS.replace("grape", "guava"),
            _FRUITS.replace("apple", "apricot").replace("grape", "guava"),
            id="changes-apart",
        ),
        pytest.param(
            _FRUITS.replace("apple", "apricot"),
            _FRUITS.replace("apple", "avocado"),
            None,
            id="conflict",
        ),
    ),
)
def test_merge_texts(hermetic_git, current, other, merged):
    assert merge_texts(current, _FRUITS, other) == merged


def test_merge_texts_raises_on_binary_texts(hermetic_git):
    with pytest.raises(GitError, match="Cannot merge binary files"):
        merge_texts("apple\0", "banana\0", "cherry\0")


def test_rebase_onto_replays_carried_commits(git_workdir, tmp_path):
    """The moved-base path: two job commits land on the newer base intact."""
    base = head_sha()
    # Two commits of the shape `prepare-release` produces.
    (git_workdir / "freeze.txt").write_text("frozen\n", encoding="UTF-8")
    stage_all()
    create_branch("tmp-carry")
    commit_staged("Freeze")
    (git_workdir / "unfreeze.txt").write_text("bumped\n", encoding="UTF-8")
    stage_all()
    commit_staged("Unfreeze")
    assert count_commits_between(base, "tmp-carry") == 2

    # Meanwhile the base moves on, touching an unrelated file.
    checkout("main")
    (git_workdir / "other.txt").write_text("elsewhere\n", encoding="UTF-8")
    stage_all()
    moved_base = commit_staged("Concurrent commit")
    assert is_ancestor(moved_base, "tmp-carry") is False

    assert rebase_onto(moved_base, base, "tmp-carry") is True
    assert count_commits_between(moved_base, "tmp-carry") == 2
    # Both the carried work and the base's own commit are present.
    assert (git_workdir / "freeze.txt").exists()
    assert (git_workdir / "unfreeze.txt").exists()
    assert (git_workdir / "other.txt").exists()


def test_rebase_onto_reports_a_conflict_without_leaving_one_behind(git_workdir):
    """A conflicting replay aborts cleanly, leaving the branch usable as-is."""
    base = head_sha()
    (git_workdir / "seed.txt").write_text("ours\n", encoding="UTF-8")
    stage_all()
    create_branch("tmp-conflict")
    carried = commit_staged("Our edit")

    checkout("main")
    (git_workdir / "seed.txt").write_text("theirs\n", encoding="UTF-8")
    stage_all()
    moved_base = commit_staged("Their edit")

    # `--strategy-option=theirs` resolves this overlap rather than conflicting,
    # so the replay succeeds and the carried content wins.
    assert rebase_onto(moved_base, base, "tmp-conflict") is True
    checkout("tmp-conflict")
    assert (git_workdir / "seed.txt").read_text(encoding="UTF-8") == "ours\n"
    assert head_sha() != carried
    # No rebase left in progress.
    assert current_branch() == "tmp-conflict"


def test_restore_paths_carries_a_file_without_moving_head(git_workdir):
    """A path travels from a branch while the checkout keeps its own tree.

    The property the sampling lane depends on: a job reads its accumulating
    store back from an open pull request and still runs the code of the branch
    it was called on.
    """
    (git_workdir / "readings.csv").write_text("papaya,12\n", encoding="UTF-8")
    stage_all()
    create_branch("pending")
    seed_commit(git_workdir, "seed.txt", "branch edit\n", "Diverge the branch")
    branch_tip = head_sha()

    checkout("main")
    main_tip = head_sha()
    restored = restore_paths(branch_tip, ["readings.csv"])

    assert restored == ("readings.csv",)
    assert (git_workdir / "readings.csv").read_text(encoding="UTF-8") == "papaya,12\n"
    # Only the named path travelled: `HEAD` and every other file stayed put.
    assert head_sha() == main_tip
    assert (git_workdir / "seed.txt").read_text(encoding="UTF-8") == "seed\n"


def test_restore_paths_skips_what_the_ref_does_not_carry(git_workdir):
    """A path missing from the ref is left alone, which is the first-run case."""
    assert restore_paths(head_sha(), ["never-committed.csv"]) == ()
    assert not (git_workdir / "never-committed.csv").exists()


def test_restore_paths_skips_a_path_outside_the_working_tree(git_workdir, tmp_path):
    """A path resolving outside the checkout is skipped, never reached for."""
    outsider = tmp_path / "elsewhere.csv"
    outsider.write_text("untouched\n", encoding="UTF-8")

    assert restore_paths(head_sha(), [outsider]) == ()
    assert outsider.read_text(encoding="UTF-8") == "untouched\n"
