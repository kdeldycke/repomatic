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

"""Checks of the tool configurations `repomatic init` writes or replaces.

A section `init` seeds once into `pyproject.toml` and never revisits misses the
knobs its template gains later. A section synced on every run can keep a bare
entry beside the anchored form that replaced it. A tool the registry dropped
leaves a section that no bundled job reads. A Dependabot config can ask for the
updates a repomatic job already runs.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

import tomlrt

from ..bundle import get_data_content
from ..checks import CheckResult
from ..components import SyncMode
from ..config import GitignoreConfig
from ..github.workflow_files import iter_jobs, steps_of
from ..gitignore import any_depth_rule, orphaned_rules, parse_rules
from ..tooling.registry import TOOL_REGISTRY

TYPE_CHECKING = False
if TYPE_CHECKING:
    from collections.abc import Container, Iterable, Iterator
    from pathlib import Path
    from typing import Any

    from ..config import Config
    from ..github.dependabot import DependabotConfig
    from .context import LintContext


def missing_template_entries(
    template: Mapping[str, Any],
    local: Mapping[str, Any],
    prefix: str = "",
) -> Iterator[tuple[str, str | None]]:
    """Yield the dotted paths a seeded tool section does not carry.

    Absence is the only thing reported. A scalar the repository tuned is its
    own answer, a key it added is none of the template's business, and a
    comment it rewrote is invisible here: all three are what
    {attr}`~repomatic.components.SyncMode.BOOTSTRAP` hands over on the first
    write. What that contract cannot express is a knob the template gained
    *afterwards*, which reaches nobody because `init` never revisits the
    section.

    A list is compared by membership, not by equality. An ignore list or a
    select list grows one entry at a time and its order carries no meaning, so
    equality would report every local addition as drift.

    :param template: The bundled template, parsed.
    :param local: The repository's own section, parsed.
    :param prefix: Dotted path of the table being walked, for recursion.
    :return: `(path, None)` per missing key, `(path, member)` per missing list
        member, named by {func}`template_member_name`.
    """
    for key, expected in template.items():
        path = f"{prefix}{key}"
        if key not in local:
            yield path, None
            continue
        found = local[key]
        if isinstance(expected, Mapping) and isinstance(found, Mapping):
            yield from missing_template_entries(expected, found, f"{path}.")
        elif isinstance(expected, list) and isinstance(found, list):
            for item in expected:
                if item not in found:
                    yield path, template_member_name(item)


def template_member_name(member: object) -> str:
    """Name one member of a template list the way a `lint-repo` line reads it.

    A scalar is its own name. A table has no text of its own, so its name is
    the inline table that writes it, like `{ fruit = "apple", ripe = true }`.
    That is the text a maintainer copies into the section, or quotes as the key
    of a {attr}`~repomatic.config.LintRepoConfig.declined` entry.

    :param member: One item of a list held by a bundled template.
    :return: The member as text, or as inline TOML when it is a table.
    """
    if not isinstance(member, Mapping):
        return str(member)
    plain = member.to_dict() if isinstance(member, tomlrt.Table) else dict(member)
    # tomlrt renders a value only as part of a document, so the table is
    # written under a throwaway key that is then cut off.
    rendered = tomlrt.dumps({"member": tomlrt.Table.inline(plain)})
    return rendered.removeprefix("member = ").rstrip("\n")


_BARE_TOML_KEY = re.compile(r"[A-Za-z0-9_-]+")
"""A TOML key that needs no quotes."""


def _dotted_toml_key(path: Iterable[str]) -> str:
    """Render a key path as the dotted TOML key that names it."""
    return ".".join(
        part if _BARE_TOML_KEY.fullmatch(part) else json.dumps(part, ensure_ascii=False)
        for part in path
    )


def _template_entry(path: str, member: str | None) -> str:
    """Name one bundled template entry the way a `lint-repo` line reads it."""
    return f"`{path}`" if member is None else f'`{path}` member "{member}"'


DEPENDABOT_DECLINED_PATH: Final[tuple[str, ...]] = ("dependabot", "updates")
"""The keys of a `lint-repo.declined` entry that keeps a Dependabot ecosystem.

The ecosystem is the last key, like the member of a list:
`dependabot.updates.github-actions`. `dependabot` names no tool config, so
{func}`check_bootstrap_config_drift` leaves every entry below it to
{func}`check_superseded_dependabot_updates`.
"""

GITIGNORE_DECLINED_PATH: Final[tuple[str, ...]] = ("gitignore", "extra-content")
"""The keys of a `lint-repo.declined` entry that declines a default `.gitignore` rule.

The rule is the last key, like the member of a list:
`gitignore.extra-content."docs/_linkcheck/"`. `gitignore` names no tool config,
so {func}`check_bootstrap_config_drift` leaves every entry below it to
{func}`check_gitignore_default_rules`.
"""


def check_bootstrap_config_drift(ctx: LintContext) -> Iterator[CheckResult]:
    """Report bundled knobs a seeded tool section never received.

    `init` writes the template of a
    {attr}`~repomatic.components.SyncMode.BOOTSTRAP` component once and hands
    the section over, so the repository owns every value from then on. That is
    deliberate, and this check does not argue with it. The gap it closes is
    narrower: a template that gains a knob *after* the seeding has no route into
    the repository and nothing that mentions the difference, so the section
    silently stops being the configuration repomatic ships.

    Advisory, and deliberately so. A repository may have dropped a template
    rule on purpose, and only its maintainer can tell that from a section left
    behind.

    The maintainer records that answer in
    {attr}`~repomatic.config.LintRepoConfig.declined`. A declined entry is
    reported as skipped, with its reason: the decision stays in the report and
    the warning stops. The record is checked like the section it speaks for.
    An entry that declines nothing is reported, since the next gap at its path
    would otherwise arrive already declined. An entry below
    {data}`GITIGNORE_DECLINED_PATH` declines a `.gitignore` rule instead, and
    {func}`check_gitignore_default_rules` reports it. An entry below
    {data}`DEPENDABOT_DECLINED_PATH` keeps a Dependabot ecosystem, and
    {func}`check_superseded_dependabot_updates` reports it.

    A section keeping its keys in the component's
    {attr}`~repomatic.components.ToolConfigComponent.legacy_table` is measured
    there, and the finding names that sub-table. An entry is declined at its
    path below the tool either way, without the sub-table.

    :return: One result per declined entry and one per adopted BOOTSTRAP
        section, then one per recorded entry that declines nothing.
    """
    tool_table = ctx.tool_table
    declined = ctx.config.lint_repo.declined_entries()
    seeded = {comp.tool_name: comp for comp in SyncMode.BOOTSTRAP.components()}
    # Tools whose section was compared with its template, and tools whose
    # template could not be read.
    measured: set[str] = set()
    unreadable: set[str] = set()
    # Entries that took a finding out of the report, and entries that only
    # lack a reason to do so.
    applied: set[tuple[str, ...]] = set()
    unreasoned: set[tuple[str, ...]] = set()
    # The members still reported under each list the section carries, keyed
    # like an entry naming the list itself.
    loose_members: dict[tuple[str, ...], list[str]] = {}

    for comp in seeded.values():
        local = tool_table.get(comp.tool_name)
        if not isinstance(local, Mapping):
            continue
        section = comp.tool_section
        legacy = local.get(comp.legacy_table) if comp.legacy_table else None
        if isinstance(legacy, Mapping):
            local = legacy
            section = f"{section}.{comp.legacy_table}"

        try:
            template = tomlrt.loads(get_data_content(comp.source_file))
        except (OSError, ValueError, tomlrt.TOMLParseError):
            unreadable.add(comp.tool_name)
            yield CheckResult(
                None,
                f"[{section}] drift: skipped (bundled"
                f" `{comp.source_file}` could not be read).",
            )
            continue
        measured.add(comp.tool_name)

        missing: list[tuple[str, str | None]] = []
        declines = False
        for path, member in missing_template_entries(template, local):
            if (path, member) in comp.customizable_entries:
                continue
            entry: tuple[str, ...] = (comp.tool_name, *path.split("."))
            if member is not None:
                entry = (*entry, member)
            reason = declined.get(entry)
            if isinstance(reason, str) and reason.strip():
                applied.add(entry)
                declines = True
                yield CheckResult(
                    None,
                    f"[{section}] declines {_template_entry(path, member)}:"
                    f" {reason.strip()}",
                )
                continue
            if entry in declined:
                unreasoned.add(entry)
            if member is not None:
                loose_members.setdefault(entry[:-1], []).append(member)
            missing.append((path, member))

        if missing:
            listed = ", ".join(_template_entry(*found) for found in missing)
            yield CheckResult(
                False,
                f"[{section}] does not carry"
                f" {listed} from the"
                f" bundled `{comp.source_file}`. `init` seeds this section"
                f" once and never revisits it, so a knob the template gained"
                f" since arrives only by hand. Copy what applies, and name what"
                f" stays out under `[tool.repomatic] lint-repo.declined` with"
                f" its reason.",
            )
            continue

        scope = "every other entry" if declines else "every entry"
        yield CheckResult(
            True,
            f"[{section}] carries {scope} of the bundled `{comp.source_file}`.",
        )

    for entry in declined:
        tool = entry[0]
        if entry in applied or tool in unreadable:
            continue
        if tool in {GITIGNORE_DECLINED_PATH[0], DEPENDABOT_DECLINED_PATH[0]}:
            # A `.gitignore` rule or a Dependabot ecosystem, which a check of
            # its own reports.
            continue
        named = (
            f"`[tool.repomatic] lint-repo.declined` entry `{_dotted_toml_key(entry)}`"
        )
        owner = seeded.get(tool)
        if entry in unreasoned:
            verdict = (
                "gives no reason, so the entry it names stays reported. Map it"
                " to the reason that entry stays out."
            )
        elif owner is None:
            verdict = (
                f"declines nothing: `{tool}` is not a tool config `init` seeds"
                f" once. Remove the entry."
            )
        elif tool not in measured:
            verdict = (
                f"declines nothing: the repository has no"
                f" `[{owner.tool_section}]` section. Remove the entry."
            )
        elif entry in loose_members:
            # The section gained the list after the entry was written, so the
            # gap is a member of it now, and so is the key that declines it.
            keys = ", ".join(
                f"`{_dotted_toml_key((*entry, member))}`"
                for member in loose_members[entry]
            )
            verdict = (
                f"declines nothing: `[{owner.tool_section}]` carries"
                f" `{'.'.join(entry[1:])}`, and an entry declines one of its"
                f" members by name: {keys}. Move the reason to that key."
            )
        else:
            verdict = (
                f"declines nothing: `[{owner.tool_section}]` carries what it"
                f" names, or the bundled `{owner.source_file}` does not. Remove"
                f" the entry."
            )
        yield CheckResult(False, f"{named} {verdict}")


_ANCHORED_EXCLUDE_HEAD = re.compile(r"^\^https://\(www\\\.\)\?")
"""The `^https://(www\\.)?` head of an anchored `[tool.lychee] exclude` entry."""


_ANCHORED_EXCLUDE_TAIL = re.compile(r"\(/\.\*\)\?\$$")
"""The `(/.*)?$` tail of an anchored `[tool.lychee] exclude` entry."""


_EXCLUDE_PATTERN_TOOLS = frozenset({"lychee"})
"""Synced tool configs whose array holds regex patterns rather than plain values.

{func}`check_superseded_local_excludes` reads a bare entry as the unanchored
form of an anchored one, which means something only for a list of patterns
matched against URLs. Every other synced array holds values with no
anchored/bare distinction, so the check stays out of them.
"""


RETIRED_TEMPLATE_EXCLUDES: Final[dict[str, dict[str, str]]] = {
    "lychee": {
        r"^https://star-history\.com/.*$": "8.0.0",
    },
}
"""Exclude entries a bundled template dropped, mapped to the release that dropped them.

Keyed by tool. An ongoing sync grafts a local-only array item back on, so an entry
the template drops turns local-only and survives every later sync. A section no
sync reaches, like `[tool.lychee]` outside an awesome list, keeps its hand copy
too. Nothing at runtime tells such an entry from one the repository added, so
record each removal from a bundled `exclude` array here, in the change that
ships it. A bare pattern the template anchored needs no entry:
{func}`anchored_exclude_core` recognizes that replacement on its own.
"""


def anchored_exclude_core(pattern: str) -> str | None:
    """Return the bare host pattern an anchored exclude entry supersedes.

    `^https://(www\\.)?x\\.com(/.*)?$` answers `x\\.com`. Anything else answers
    `None`: an entry not anchored on both ends replaced no bare form, and one
    carrying a path between the host and the closing anchor
    (`^https://www\\.npmjs\\.com/package/.*$`) has no bare form that was ever
    bundled on its own.

    :param pattern: One `[tool.lychee] exclude` entry.
    :return: The unanchored host pattern, or `None` when there is none.
    """
    if not _ANCHORED_EXCLUDE_HEAD.match(pattern):
        return None
    core = _ANCHORED_EXCLUDE_HEAD.sub("", pattern)
    if not _ANCHORED_EXCLUDE_TAIL.search(core):
        return None
    return _ANCHORED_EXCLUDE_TAIL.sub("", core)


def check_superseded_local_excludes(ctx: LintContext) -> Iterator[CheckResult]:
    """Report a local exclude entry the bundled template has anchored or dropped.

    An ongoing sync rebuilds a section from its template and grafts local-only
    content back on, and for an array the graft is a union by value: an item
    the template does not carry is appended after the ones it does. That is
    what keeps a repository's own entries alive across a sync, and it has no
    inverse. When the template *replaces* an entry instead of adding one, the
    old form becomes local-only by the next sync, so it is grafted back beside
    its own replacement and nothing ever retires it.

    Anchoring a bare host pattern is exactly that replacement, and the stale
    copy is not inert: lychee reads these entries as substring matches, so a
    bare `x\\.com` kept beside `^https://(www\\.)?x\\.com(/.*)?$` goes on
    excluding every domain ending in `x.com`, `cloudlinux.com` among them,
    which is what the anchored form was written to stop doing.

    The fix depends on what sits beside the stale entry. Where the anchored
    form is present, dropping the bare one is the whole fix. A section no sync
    reaches holds the bare form alone: lychee is an awesome-only component, so
    another repository keeps a copy nothing rebuilds unless
    `[tool.repomatic] include` opts it in. Dropping the entry there would stop
    excluding the host itself, so the result names the anchored form to write
    in its place.

    A template that drops an entry outright leaves the same leftover, with no
    replacement to pair it with. {data}`RETIRED_TEMPLATE_EXCLUDES` records those
    removals, and the result asks to drop the entry unless a link the repository
    still holds needs it.

    Advisory. Only the maintainer can separate a bare entry the template
    superseded from one the repository narrowed on purpose, or a dropped entry
    from one a link here still needs.

    ```{note}
    The test is deliberately narrow: it recognises the anchored/bare pair by
    string equality against the head and tail above, so it catches a template
    that anchored a host pattern and nothing else. A local entry broadened in
    some other way is not reported. Widening it means inverting a regex to
    compare match sets, which is not worth a dependency for one signature that
    already reached every repository the bundled `lychee.toml` deploys to.
    ```

    :return: One result per synced tool config holding exclude patterns.
    """
    for comp in SyncMode.ONGOING.components():
        if comp.tool_name not in _EXCLUDE_PATTERN_TOOLS:
            continue
        section = ctx.tool_table.get(comp.tool_name)
        if not isinstance(section, Mapping):
            continue
        local = section.get("exclude")
        if not isinstance(local, list):
            continue

        try:
            template = tomlrt.loads(get_data_content(comp.source_file))
        except (OSError, ValueError, tomlrt.TOMLParseError):
            yield CheckResult(
                None,
                f"[{comp.tool_section}] exclude drift: skipped (bundled"
                f" `{comp.source_file}` could not be read).",
            )
            continue

        bundled = template.get("exclude")
        if not isinstance(bundled, list):
            yield CheckResult(
                None,
                f"[{comp.tool_section}] exclude drift: skipped (bundled"
                f" `{comp.source_file}` declares no `exclude` array).",
            )
            continue
        anchors = {
            core: str(item)
            for item, core in (
                (item, anchored_exclude_core(str(item))) for item in bundled
            )
            if core is not None
        }
        stale = tuple(
            item
            for item in local
            if isinstance(item, str)
            and item not in bundled
            and not item.startswith("^")
            and item in anchors
        )
        retired = RETIRED_TEMPLATE_EXCLUDES.get(comp.tool_name, {})
        dropped = tuple(
            item
            for item in local
            if isinstance(item, str) and item in retired and item not in bundled
        )
        findings = []
        if stale:
            listed = ", ".join(f"`{item}`" for item in stale)
            fixes = []
            for item in stale:
                anchored = anchors[item]
                if anchored in local:
                    fixes.append(
                        f"Drop `{item}`: `{anchored}` beside it already"
                        f" excludes the host, and an ongoing sync never"
                        f" retires the bare form."
                    )
                else:
                    fixes.append(
                        f"Replace `{item}` with `{anchored}`: the section"
                        f" lacks the anchored form, so dropping the bare one"
                        f" would stop excluding the host itself."
                    )
            findings.append(
                f"[{comp.tool_section}] exclude carries {listed}, which the"
                f" bundled `{comp.source_file}` now anchors: lychee reads"
                f" these as substring matches, so a bare form keeps excluding"
                f" every domain ending in the same suffix. {' '.join(fixes)}"
            )
        findings.extend(
            f"[{comp.tool_section}] exclude carries `{item}`, which the bundled"
            f" `{comp.source_file}` dropped in `{retired[item]}`: an ongoing sync"
            f" never retires it. Drop it unless a link here still needs it."
            for item in dropped
        )
        if findings:
            yield CheckResult(False, " ".join(findings))
            continue

        yield CheckResult(
            True,
            f"[{comp.tool_section}] exclude carries no entry the bundled"
            f" `{comp.source_file}` superseded.",
        )


@dataclass(frozen=True)
class RetiredTool:
    """A tool the registry dropped, whose `[tool.X]` section can outlive it."""

    name: str
    """The tool, which is also the key of its section under `[tool]`."""

    release: str
    """The release that dropped the tool."""

    successor: str
    """The registry tool that took its place."""

    reads_pyproject: bool
    """Whether the tool reads its section itself.

    The section of such a tool stays live while anything still runs the tool.
    A tool that got its section only through the `repomatic run` bridge leaves
    it dead, whatever still runs the tool.
    """

    def runners(self, workflows: Mapping[Path, Mapping[str, Any]]) -> list[str]:
        """The workflow jobs that still run the tool and so read its section.

        A job counts when its `uses:`, or the `run:` or `uses:` of one of its
        steps, names the tool as a word, like `uv run mypy` or an action called
        `mypy-check`.

        :param workflows: Parsed workflow documents, keyed by path.
        :return: Each such job as `file.yaml:job-id`. Empty for a tool that does
            not read its section, since running it reads nothing there.
        """
        if not self.reads_pyproject:
            return []
        word = re.compile(rf"\b{re.escape(self.name)}\b")
        found = []
        for path, job_id, job in iter_jobs(workflows):
            texts = [job.get("uses")]
            for step in steps_of(job):
                texts.extend((step.get("run"), step.get("uses")))
            if any(isinstance(text, str) and word.search(text) for text in texts):
                found.append(f"{path.name}:{job_id}")
        return found


RETIRED_TOOLS: Final[tuple[RetiredTool, ...]] = (
    RetiredTool(
        "actionlint", release="9.0.0", successor="jactionlint", reads_pyproject=False
    ),
    RetiredTool("mypy", release="8.6.0", successor="ty", reads_pyproject=True),
)
"""The tools the registry dropped, for {func}`check_retired_tool_sections`.

Nothing at runtime tells the section of a dropped tool from the section of a
tool repomatic never ran, so record each drop here, in the change that ships it.
"""


def check_retired_tool_sections(ctx: LintContext) -> Iterator[CheckResult]:
    """Report the `[tool.X]` section of a tool the registry dropped.

    A dropped tool leaves its section in every repository that carried one: no
    sync removes a section, and no bundled job reads it any more.
    {data}`RETIRED_TOOLS` records each such tool.

    A tool that reads its section itself keeps the section live while the
    repository still runs it. A workflow job that runs it is found through
    {meth}`RetiredTool.runners`, and the section is then reported as skipped,
    with the job named. A pre-commit hook, a tox environment or an editor can
    run the tool too, where the check does not look.

    Advisory, for that reason: only the maintainer knows every place that runs
    the tool.

    :return: One result per section of a dropped tool, or one for a repository
        that carries none.
    """
    carried = [tool for tool in RETIRED_TOOLS if tool.name in ctx.tool_table]
    if not carried:
        yield CheckResult(True, "pyproject.toml configures no tool repomatic dropped.")
    for tool in carried:
        section = f"[tool.{tool.name}]"
        runners = tool.runners(ctx.workflows)
        if runners:
            listed = ", ".join(f"`{runner}`" for runner in runners)
            yield CheckResult(
                None,
                f"{section} stays, since {tool.name} reads it and still runs in"
                f" {listed}.",
            )
            continue
        if tool.reads_pyproject:
            reason = f"No workflow job runs {tool.name}, so nothing reads the section."
            unless = f", unless something else runs {tool.name}, like a pre-commit hook"
        else:
            reason = (
                f"Only `repomatic run` read the section, to translate it for"
                f" {tool.name}."
            )
            unless = ""
        yield CheckResult(
            False,
            f"{section} configures {tool.name}, which repomatic dropped in"
            f" `{tool.release}` for {tool.successor}. {reason} Move what still"
            f" applies to `[tool.{tool.successor}]` and drop the section{unless}.",
        )


def check_gitleaks_default_rules(ctx: LintContext) -> CheckResult:
    """Report a `[tool.gitleaks]` section that leaves gitleaks with no rule.

    `repomatic run gitleaks` translates the section into the config file it
    hands gitleaks, and a gitleaks config replaces the built-in rule set instead
    of adding to it. A section that holds only an allowlist therefore makes the
    `lint-secrets` job scan the history with no rule at all: the job stays green
    whatever the history leaks. The section keeps a rule set when it sets
    `extend.useDefault = true`, extends another config through `extend.path`,
    or declares `rules` of its own.

    gitleaks never reads the section in two cases, and the check skips both: a
    native `.gitleaks.toml` takes precedence over it, and `repomatic run` passes
    over an empty section, so gitleaks runs with its defaults.

    :return: A `CheckResult`, indeterminate when gitleaks does not read the
        section.
    """
    spec = TOOL_REGISTRY["gitleaks"]
    section = ctx.tool_table.get(spec.pyproject_key)
    if not isinstance(section, Mapping) or not section:
        return CheckResult(None, "[tool.gitleaks] rule set: skipped (no section).")
    native = spec.find_native_config()
    if native is not None:
        return CheckResult(
            None, f"[tool.gitleaks] rule set: skipped (`{native}` takes precedence)."
        )
    extend = section.get("extend")
    if not isinstance(extend, Mapping):
        extend = {}
    if extend.get("useDefault") is True or extend.get("path") or section.get("rules"):
        return CheckResult(True, "[tool.gitleaks] keeps a rule set to scan with.")
    return CheckResult(
        False,
        "[tool.gitleaks] sets neither `extend.useDefault = true`, an `extend.path`"
        " nor `rules`, so gitleaks scans with no rule at all and `lint-secrets`"
        " passes whatever the history leaks. Add `[tool.gitleaks.extend]` with"
        " `useDefault = true`.",
    )


def check_gitignore_default_rules(ctx: LintContext) -> Iterator[CheckResult]:
    """Report a `gitignore.extra-content` value that leaves out a default rule.

    Setting {attr}`~repomatic.config.GitignoreConfig.extra_content` replaces the
    default value wholesale, so a rule the default gains later never reaches a
    repository that set the key. `sync-gitignore` cannot name that rule: its
    {func}`~repomatic.gitignore.orphaned_rules` call compares the generated file
    with the file on disk, and a rule that no sync ever wrote is in neither. This
    check makes the same comparison between the default value and the configured
    one: comments and blank lines do not count. A configured rule also keeps the
    default rule whose {func}`~repomatic.gitignore.any_depth_rule` form it is,
    like `**/orchard/harvest/` for `orchard/harvest/`: it matches every path that
    rule matches.

    Advisory, and deliberately so. A repository may leave a default rule out on
    purpose, and only its maintainer can tell that from a rule it never got.

    The maintainer records that answer in
    {attr}`~repomatic.config.LintRepoConfig.declined`, below
    {data}`GITIGNORE_DECLINED_PATH`. As in {func}`check_bootstrap_config_drift`,
    a declined rule is reported as skipped with its reason, and an entry that
    declines nothing is reported in its turn.

    :return: One result per declined rule, one for the value, then one per
        recorded entry that declines nothing.
    """
    declined = {
        entry: reason
        for entry, reason in ctx.config.lint_repo.declined_entries().items()
        if entry[0] == GITIGNORE_DECLINED_PATH[0]
    }
    # Entries that took a rule out of the report, and entries that only lack a
    # reason to do so.
    applied: set[tuple[str, ...]] = set()
    unreasoned: set[tuple[str, ...]] = set()
    missing: list[str] = []
    configured = ctx.config.gitignore.extra_content
    kept = set(parse_rules(configured))
    for rule in orphaned_rules(GitignoreConfig().extra_content, configured):
        if any_depth_rule(rule) in kept:
            continue
        entry = (*GITIGNORE_DECLINED_PATH, rule)
        reason = declined.get(entry)
        if isinstance(reason, str) and reason.strip():
            applied.add(entry)
            yield CheckResult(
                None,
                f"[tool.repomatic] gitignore.extra-content declines `{rule}`:"
                f" {reason.strip()}",
            )
            continue
        if entry in declined:
            unreasoned.add(entry)
        missing.append(rule)

    if missing:
        listed = ", ".join(f"`{rule}`" for rule in missing)
        keys = ", ".join(
            f"`{_dotted_toml_key((*GITIGNORE_DECLINED_PATH, rule))}`"
            for rule in missing
        )
        yield CheckResult(
            False,
            "[tool.repomatic] gitignore.extra-content replaces its default and"
            f" leaves out {listed}, so `sync-gitignore` never writes"
            f" {'it' if len(missing) == 1 else 'them'}. Copy what applies into the"
            " value, and decline what stays out with its reason under"
            f" `[tool.repomatic] lint-repo.declined`, as {keys}.",
        )
    else:
        scope = "every other default rule" if applied else "every default rule"
        yield CheckResult(
            True, f"[tool.repomatic] gitignore.extra-content keeps {scope}."
        )

    for entry in declined:
        if entry in applied:
            continue
        named = (
            f"`[tool.repomatic] lint-repo.declined` entry `{_dotted_toml_key(entry)}`"
        )
        if entry in unreasoned:
            verdict = (
                "gives no reason, so the rule it names stays reported. Map it to"
                " the reason that rule stays out."
            )
        elif entry[:-1] != GITIGNORE_DECLINED_PATH:
            verdict = (
                "declines nothing: an entry below `gitignore` names one default"
                " rule, as the key after `gitignore.extra-content`. Move the"
                " reason to that key."
            )
        else:
            verdict = (
                "declines nothing: `gitignore.extra-content` keeps the rule it"
                " names, or the default does not carry it. Remove the entry."
            )
        yield CheckResult(False, f"{named} {verdict}")


def dependabot_kept_ecosystems(config: Config) -> dict[str, str]:
    """The ecosystems a repository keeps with Dependabot, mapped to the reason.

    Read from {attr}`~repomatic.config.LintRepoConfig.declined`, below
    {data}`DEPENDABOT_DECLINED_PATH`. An entry that gives no reason keeps
    nothing, as in every other check that reads the record.

    :param config: The `[tool.repomatic]` configuration.
    """
    return {
        entry[-1]: reason.strip()
        for entry, reason in config.lint_repo.declined_entries().items()
        if entry[:-1] == DEPENDABOT_DECLINED_PATH
        and isinstance(reason, str)
        and reason.strip()
    }


def _dependabot_finding(
    config: DependabotConfig, kept: Container[str], *, declined: bool
) -> str:
    """The warning of a Dependabot config that asks for a repomatic job's updates.

    :param config: The file, which holds at least one such entry.
    :param kept: The ecosystems the repository keeps with Dependabot.
    :param declined: Whether the record names any entry below `dependabot`,
        which keeps the file from the `init` deletion.
    """
    duplicates = config.duplicates(kept)
    labels = list(
        dict.fromkeys(f"{update.label} (`{update.updater}`)" for update in duplicates)
    )
    them = "it" if len(labels) == 1 else "them"
    message = (
        f"`{config.path}` asks Dependabot for updates that repomatic already"
        f" runs, so each bump arrives twice: {', '.join(labels)}."
    )
    uncovered = config.uncovered()
    if uncovered:
        others = ", ".join(dict.fromkeys(update.label for update in uncovered))
        message += (
            f" Remove {them} by hand, since the file also asks for updates no"
            f" repomatic job runs: {others}."
        )
    elif declined:
        message += (
            f" Remove {them} by hand: `[tool.repomatic] lint-repo.declined`"
            " keeps the file from the deletion of `repomatic init`."
        )
    else:
        message += (
            " The `sync-repomatic` job deletes the file, through `repomatic init"
            " --delete-unmodified`."
        )
    keys = ", ".join(
        f"`{_dotted_toml_key((*DEPENDABOT_DECLINED_PATH, ecosystem))}`"
        for ecosystem in dict.fromkeys(update.ecosystem for update in duplicates)
    )
    return (
        f"{message} To keep an ecosystem with Dependabot, decline it with its"
        f" reason under `[tool.repomatic] lint-repo.declined`, as {keys}."
    )


def check_superseded_dependabot_updates(ctx: LintContext) -> Iterator[CheckResult]:
    """Report a Dependabot config that asks for the updates a repomatic job runs.

    Each such entry makes a bump arrive twice: one pull request from the
    repomatic job, one from Dependabot.
    {class}`~repomatic.github.dependabot.DependabotConfig` reads each file and
    decides which entries a job covers, per its
    {attr}`~repomatic.github.dependabot.DependabotConfig.COVERED_ECOSYSTEMS`. A
    file that does not parse is reported as skipped, since nothing tells which
    updates it asks for.

    The fix depends on what else the file asks for.
    `repomatic init --delete-unmodified`, which the `sync-repomatic` job runs,
    deletes a file that holds nothing but covered entries. A file that also asks
    for an update no repomatic job runs stays, and the finding names the
    entries to remove by hand.

    Advisory, since a repository may keep an ecosystem with Dependabot on
    purpose. The maintainer records that answer in
    {attr}`~repomatic.config.LintRepoConfig.declined`, below
    {data}`DEPENDABOT_DECLINED_PATH`. As in
    {func}`check_gitignore_default_rules`, a kept ecosystem is reported as
    skipped with its reason, and an entry that declines nothing is reported in
    its turn. Any entry below `dependabot` also keeps the file from the `init`
    deletion.

    :return: One result per kept ecosystem and one per file, or one for a
        repository with no file, then one per recorded entry that declines
        nothing.
    """
    declined = {
        entry: reason
        for entry, reason in ctx.config.lint_repo.declined_entries().items()
        if entry[0] == DEPENDABOT_DECLINED_PATH[0]
    }
    kept = dependabot_kept_ecosystems(ctx.config)
    configs = ctx.dependabot_configs
    # Entries that kept an ecosystem out of the report, and entries that only
    # lack a reason to do so.
    applied: set[tuple[str, ...]] = set()
    unreasoned: set[tuple[str, ...]] = set()

    if not configs:
        yield CheckResult(
            True, "No Dependabot config asks for an update a repomatic job runs."
        )
    for config in configs:
        passed = config.verdict(kept)
        if passed is None:
            yield CheckResult(
                None, f"`{config.path}` updates: skipped ({config.error})."
            )
            continue
        ecosystems = dict.fromkeys(update.ecosystem for update in config.duplicates())
        for ecosystem in ecosystems:
            entry = (*DEPENDABOT_DECLINED_PATH, ecosystem)
            if ecosystem in kept:
                applied.add(entry)
                yield CheckResult(
                    None,
                    f"`{config.path}` keeps `{ecosystem}` with Dependabot:"
                    f" {kept[ecosystem]}",
                )
            elif entry in declined:
                unreasoned.add(entry)
        if passed:
            scope = "no other update" if ecosystems else "no update"
            yield CheckResult(
                True,
                f"`{config.path}` asks Dependabot for {scope} a repomatic job runs.",
            )
            continue
        yield CheckResult(
            False, _dependabot_finding(config, kept, declined=bool(declined))
        )

    if any(config.error is not None for config in configs):
        # A file that does not parse may hold the entry a record names.
        return
    for entry in declined:
        if entry in applied:
            continue
        named = (
            f"`[tool.repomatic] lint-repo.declined` entry `{_dotted_toml_key(entry)}`"
        )
        if entry in unreasoned:
            verdict = (
                "gives no reason, so the ecosystem it names stays reported. Map it"
                " to the reason that ecosystem stays with Dependabot."
            )
        elif entry[:-1] != DEPENDABOT_DECLINED_PATH:
            verdict = (
                "declines nothing: an entry below `dependabot` names one"
                " ecosystem, as the key after `dependabot.updates`. Move the"
                " reason to that key."
            )
        else:
            verdict = (
                f"declines nothing: no Dependabot config asks for `{entry[-1]}`"
                " updates that a repomatic job runs. Remove the entry."
            )
        yield CheckResult(False, f"{named} {verdict}")
