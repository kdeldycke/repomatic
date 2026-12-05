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

"""Spot the local edits `repomatic init` overwrites in a skill or agent copy.

`init` replaces each skill and agent copy it manages with the one the running
release bundles. An edit a repository made to its copy, and never sent
upstream, is lost to that rewrite, and the diff shows the loss as routine sync
churn.

A copy holds no local edit when it matches a file that the release the
repository adopted before the run bundled: the release its upstream `uses:`
pins name. The wheel of that release holds every such file, so `init` reads it
from PyPI and compares digests, in the normalized form `init` writes to disk.

A copy with local edits loses none of them when the new copy already holds them
all, like edits ported upstream before the release. A three-way merge of those
edits into the new copy then changes nothing. Its base is the file that the
wheel bundled at the same path.
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass, field
from functools import cached_property
from io import BytesIO
from pathlib import PurePosixPath
from zipfile import BadZipFile, ZipFile

from ..components import RemovedAsset
from ..file_ops import normalize_text
from ..git_ops import GitError, merge_texts
from ..http import FetchError, get_bytes
from ..pypi import release_wheel
from .upgrade import pins_running_release

CHECKED_COMPONENTS = frozenset(("skills", "subagents"))
"""Components whose copies `init` checks for local edits before it overwrites them.

Skills and agents are prose a repository edits by hand. The bundled file of
`labels` differs from the shipped one for another reason: it is staged for one
command.
"""


def shipped_files(package: str, version: str) -> dict[str, str] | None:
    """The text of each data file one release of *package* bundled.

    Reads the wheel PyPI serves for *version*, once its SHA-256 matches the one
    PyPI records. Keeps every text file under the `data/` folder of the
    package.

    :param package: The PyPI package name.
    :param version: The bare version of the release.
    :return: Each text, keyed by its path under `data/`, like
        `skills/papaya/SKILL.md`. `None` when the wheel could not be read.
    """
    wheel = release_wheel(package, version)
    if wheel is None:
        return None
    url, sha256 = wheel
    try:
        data = get_bytes(url)
    except FetchError as error:
        logging.debug(f"Could not download {url}: {error}")
        return None
    if hashlib.sha256(data).hexdigest() != sha256:
        logging.warning(f"{url} does not match the SHA-256 PyPI records for it.")
        return None
    texts: dict[str, str] = {}
    try:
        with ZipFile(BytesIO(data)) as archive:
            for info in archive.infolist():
                if info.is_dir():
                    continue
                parts = PurePosixPath(info.filename).parts
                if parts[1:2] != ("data",):
                    continue
                try:
                    text = archive.read(info).decode("UTF-8")
                except UnicodeDecodeError:
                    # A binary asset: no prose to compare.
                    continue
                texts[PurePosixPath(*parts[2:]).as_posix()] = text
    except BadZipFile as error:
        logging.warning(f"{url} is not a readable wheel: {error}")
        return None
    return texts


def _lf(text: str) -> str:
    """Return *text* with its CRLF line endings turned into LF.

    Skills and agents are Markdown prose, where a carriage return carries no
    meaning of its own.
    """
    return text.replace("\r\n", "\n")


def holds_edits(new: str, base: str, current: str) -> bool:
    """Whether *new* already holds every edit that turns *base* into *current*.

    Merges those edits into *new*, all three texts in the normalized form
    `init` writes to disk. A merge that changes nothing found each edit in
    *new*.

    :return: `False` on a conflict, and when git cannot merge the texts.
    """
    expected = normalize_text(new)
    try:
        merged = merge_texts(expected, normalize_text(base), normalize_text(current))
    except GitError as error:
        logging.debug(f"Could not merge the local edits: {error}")
        return False
    return merged == expected


@dataclass
class LocalEditGuard:
    """Spot the overwrites of one `init` run that lose a local edit."""

    package: str
    """PyPI name of the upstream package, like `repomatic`."""

    previous: str
    """Bare version of the release the repository adopted before the run."""

    _reported_unread: bool = field(default=False, init=False)
    """Whether {meth}`check` already reported that {attr}`shipped` is unknown."""

    @cached_property
    def shipped(self) -> dict[str, str] | None:
        """The text of each file {attr}`previous` bundled, by its path under `data/`.

        Read on first use, so a run that overwrites no copy reads nothing.
        `None` when the wheel could not be read.
        """
        return shipped_files(self.package, self.previous)

    @cached_property
    def shipped_digests(self) -> frozenset[str]:
        """The digests of {attr}`shipped`, in the form `init` writes to disk.

        Hashed with {meth}`~repomatic.components.RemovedAsset.digest`. The folder
        layout of the release does not matter, so a wheel that bundled a skill
        under another path still counts.
        """
        return frozenset(
            RemovedAsset.digest(text) for text in (self.shipped or {}).values()
        )

    def check(
        self, label: str, source: str, current: str, new: str
    ) -> tuple[bool, str | None]:
        """Whether *new*, replacing *current*, loses a local edit, and the warning.

        Line endings are no edit: a Windows checkout with `core.autocrlf` holds
        each copy with CRLF line endings, where a release bundles LF. So the
        texts are compared with LF line endings.

        :param label: The repository-relative path of the copy.
        :param source: The path of the bundled file under `data/`, like
            `skills/papaya/SKILL.md`.
        :param current: The text of the copy on disk.
        :param new: The bundled text about to replace it.
        :return: `(lost, warning)`. *lost* is `True` and *warning* names the
            copy when *current* matches no file {attr}`previous` bundled, and
            *new* lacks one of its edits: see {func}`holds_edits`. When that
            release cannot be read, *lost* is `False`, and one warning for the
            whole run says nothing was checked. Otherwise `(False, None)`, as
            for a change of trailing whitespace or of line endings only.
        """
        current, new = _lf(current), _lf(new)
        if normalize_text(current) == normalize_text(new):
            return False, None
        # When the repository already pins the running release, that release
        # bundled *new* itself, so any other text is a local edit.
        if not pins_running_release(f"v{self.previous}"):
            shipped = self.shipped
            if shipped is None:
                if self._reported_unread:
                    return False, None
                self._reported_unread = True
                return False, (
                    f"Could not read the {self.package} `{self.previous}` wheel"
                    " from PyPI, so no overwritten skill or agent was checked for"
                    " local edits."
                )
            if RemovedAsset.digest(current) in self.shipped_digests:
                return False, None
            base = shipped.get(source)
            if base is not None and holds_edits(new, _lf(base), current):
                return False, None
        return True, (
            f"Overwrote local edits in {label}: it matches no file"
            f" {self.package} `{self.previous}` bundled. Restore them from git"
            " and port them upstream, or the next sync reverts them again."
        )
