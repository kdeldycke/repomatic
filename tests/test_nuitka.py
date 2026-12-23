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

"""Tests for `repomatic.tooling.nuitka`: what `repomatic run nuitka` adds.

Also checks the `[tool.nuitka]` table of this repository.
"""

from __future__ import annotations

import glob
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import patch

import pytest
import tomlrt

from repomatic.config import Config
from repomatic.release.binary import NUITKA_BUILD_TARGETS
from repomatic.tooling import nuitka
from repomatic.tooling.nuitka import (
    install_extras,
    nuitka_params,
    prepare_compile_cache,
    prepare_nuitka_build,
)
from repomatic.tooling.registry import TOOL_REGISTRY

TYPE_CHECKING = False
if TYPE_CHECKING:
    from collections.abc import Iterable

    from repomatic.metadata.core import Metadata

NUITKA_CODE_SUFFIXES = (
    ".bin",
    ".dll",
    ".dylib",
    ".exe",
    ".py",
    ".pyc",
    ".pyd",
    ".pyi",
    ".pyo",
    ".pyw",
    ".pyx",
    ".so",
)
"""Suffixes of the files `--include-data-dir` leaves out of a binary.

Nuitka `4.4.3` reads such a file as code, and reports nothing when it skips
one. It also skips a shared library with a version suffix, like `libkiwi.so.1`,
which this list does not match. `--include-data-files` has no such filter.
"""

REPO_ROOT = Path(__file__).parent.parent

PACKAGE_ROOT = REPO_ROOT / "repomatic"

MACOS_ARM = NUITKA_BUILD_TARGETS["macos-arm64"]
LINUX_ARM = NUITKA_BUILD_TARGETS["linux-arm64"]


def _metadata(**config: Any) -> Metadata:
    """A stand-in for `Metadata`, carrying a configuration and nothing else."""
    return cast("Metadata", SimpleNamespace(config=Config(**config)))


@pytest.fixture
def on_target(monkeypatch):
    """Pretend this machine compiles for the given build target."""

    def pretend(target):
        monkeypatch.setattr(nuitka, "current_build_target", lambda: target)

    return pretend


def test_registry_wires_the_hooks():
    """The `nuitka` entry runs both hooks of this module."""
    spec = TOOL_REGISTRY["nuitka"]
    assert spec.computed_params is nuitka_params
    assert spec.prepare is prepare_nuitka_build


@pytest.mark.parametrize(
    ("target", "expected"),
    (
        pytest.param(
            MACOS_ARM,
            ["--nofollow-import-to=tkinter", "--disable-cache=ccache"],
            id="macos",
        ),
        pytest.param(LINUX_ARM, ["--nofollow-import-to=tkinter"], id="linux"),
        pytest.param(None, ["--nofollow-import-to=tkinter"], id="no-target"),
    ),
)
def test_nuitka_params(on_target, target, expected):
    on_target(target)
    assert nuitka_params(_metadata()) == expected


def test_nuitka_params_follow_the_nofollow_setting(on_target):
    on_target(LINUX_ARM)
    metadata = _metadata(nuitka_nofollow_imports=["kiwi", "papaya"])
    assert nuitka_params(metadata) == [
        "--nofollow-import-to=kiwi",
        "--nofollow-import-to=papaya",
    ]


def test_install_extras_runs_one_inexact_sync():
    """Every extra rides one sync, which removes nothing the venv holds."""
    with patch.object(nuitka, "run_uv") as run_uv:
        install_extras(["sbom", "fruits"])
    run_uv.assert_called_once_with([
        "uv",
        "--no-progress",
        "sync",
        "--frozen",
        "--inexact",
        "--extra",
        "sbom",
        "--extra",
        "fruits",
    ])


def test_install_extras_without_extras_runs_nothing():
    with patch.object(nuitka, "run_uv") as run_uv:
        install_extras([])
    run_uv.assert_not_called()


def test_prepare_compile_cache_without_a_cache(tmp_path):
    """A first build has no cache to trim, and gets none created."""
    cache_dir = tmp_path / ".nuitka-cache"
    prepare_compile_cache(cache_dir)
    assert not cache_dir.exists()


@pytest.mark.parametrize(("size", "kept"), ((100, True), (101, False)))
def test_prepare_compile_cache_resets_an_oversized_cache(
    tmp_path, monkeypatch, size, kept
):
    """A cache past the cap starts a fresh lineage."""
    monkeypatch.setattr(nuitka, "COMPILE_CACHE_CAP", 100)
    cache_dir = tmp_path / ".nuitka-cache"
    (cache_dir / "clcache").mkdir(parents=True)
    (cache_dir / "clcache" / "object.o").write_bytes(b"\0" * size)

    prepare_compile_cache(cache_dir)

    assert (cache_dir / "clcache" / "object.o").exists() is kept


def test_prepare_nuitka_build_on_a_runner(tmp_path, monkeypatch, on_target):
    """A CI compile job gets its cache prepared and its target's environment."""
    on_target(MACOS_ARM)
    monkeypatch.setenv("NUITKA_CACHE_DIR", str(tmp_path / ".nuitka-cache"))
    with patch.object(nuitka, "prepare_compile_cache") as prepare:
        env = prepare_nuitka_build(_metadata())
    # macOS keeps no compile cache.
    prepare.assert_not_called()
    assert env == {"MACOSX_DEPLOYMENT_TARGET": MACOS_ARM.floor}

    on_target(LINUX_ARM)
    with patch.object(nuitka, "prepare_compile_cache") as prepare:
        env = prepare_nuitka_build(_metadata())
    prepare.assert_called_once_with(tmp_path / ".nuitka-cache")
    assert env == {}


def test_prepare_nuitka_build_leaves_a_local_cache_alone(monkeypatch, on_target):
    """Outside CI, no cache was relocated, so none is touched."""
    on_target(LINUX_ARM)
    monkeypatch.delenv("NUITKA_CACHE_DIR", raising=False)
    with (
        patch.object(nuitka, "prepare_compile_cache") as prepare,
        patch.object(nuitka, "install_extras") as install,
    ):
        prepare_nuitka_build(_metadata(nuitka_extras=["sbom"]))
    prepare.assert_not_called()
    install.assert_called_once_with(["sbom"])


def _data_dir_destinations(entries: Iterable[str]) -> set[str]:
    """Where each file of the `include-data-dir` *entries* goes in a binary.

    Nuitka `4.4.3` keeps the path each file has below the source folder, and
    leaves out a file whose suffix is in {data}`NUITKA_CODE_SUFFIXES`.
    """
    destinations = set()
    for entry in entries:
        source, destination = entry.split("=", 1)
        for path in (REPO_ROOT / source).rglob("*"):
            if path.is_file() and not path.name.endswith(NUITKA_CODE_SUFFIXES):
                kept = path.relative_to(REPO_ROOT / source).as_posix()
                destinations.add(PurePosixPath(destination, kept).as_posix())
    return destinations


def _data_file_destinations(entries: Iterable[str]) -> set[str]:
    """Where each file of the `include-data-files` *entries* goes in a binary.

    Follows how Nuitka `4.4.3` reads an entry. `pattern=folder/` puts each match
    in the folder, under its own name. `source=folder/=pattern` keeps the path
    each match has below the source folder.
    """
    destinations = set()
    for entry in entries:
        if entry.count("=") == 1:
            pattern, destination = entry.split("=")
            source = None
        else:
            source, destination, pattern = entry.split("=", 2)
            pattern = f"{source}/{pattern}"
        for match in glob.glob(pattern, root_dir=REPO_ROOT, recursive=True):
            path = Path(match)
            if source is not None:
                kept = path.relative_to(source).as_posix()
            elif destination.endswith("/"):
                kept = path.name
            else:
                kept = ""
            destinations.add(PurePosixPath(destination, kept).as_posix())
    return destinations


def _is_module(path: Path) -> bool:
    """Whether *path* is a Python file that each folder above it makes importable.

    Nuitka compiles such a file. A script below a folder with no `__init__.py`
    is data.
    """
    folders = path.relative_to(REPO_ROOT).parents[:-1]
    return path.suffix == ".py" and all(
        (REPO_ROOT / folder / "__init__.py").is_file() for folder in folders
    )


@pytest.mark.once
def test_every_data_file_of_the_package_reaches_the_binary() -> None:
    """Each file of the package that is no module has a `[tool.nuitka]` entry.

    The wheel holds the whole package folder. A binary holds the data files
    these entries name and no other, and its build stays green when one is
    missing: the command that reads the file then fails in the binary alone.
    `--include-data-dir` also leaves out a file whose suffix is in
    {data}`NUITKA_CODE_SUFFIXES`, like the script a bundled skill ships.
    """
    pyproject = tomlrt.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="UTF-8"))
    options = pyproject["tool"]["nuitka"]
    shipped = _data_dir_destinations(
        str(entry) for entry in options["include-data-dir"]
    ) | _data_file_destinations(str(entry) for entry in options["include-data-files"])

    lost = []
    for path in sorted(PACKAGE_ROOT.rglob("*")):
        # The wheel leaves out the first two, and no command reads `py.typed`.
        if "__pycache__" in path.parts or path.name in {".DS_Store", "py.typed"}:
            continue
        if not path.is_file() or _is_module(path):
            continue
        relative = path.relative_to(REPO_ROOT).as_posix()
        if relative not in shipped:
            lost.append(relative)

    assert not lost, f"Files no binary holds: {lost}"
