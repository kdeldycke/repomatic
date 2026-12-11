# {octicon}`download` Installation

```{sidebar}
[![Packaging status](https://repology.org/badge/vertical-allrepos/python%3Arepomatic.svg)](https://repology.org/project/python%3Arepomatic/versions)
```

## Quick start

```shell-session
$ cd my-project
$ uvx -- repomatic init
$ git add .
$ git commit -m "Update repomatic files"
$ git push
```

Works for both new and existing repositories. Run `repomatic init --help` to see available components and options: the workflows then take it from there, opening issues and PRs to guide any remaining setup.

## Start a new project

In a repository without `pyproject.toml`, `repomatic init` sets up only the workflows that need no Python project. For a Python project, write a minimal `pyproject.toml` first:

```toml
[build-system]
build-backend = "uv_build"
requires = ["uv-build>=0.8"]

[project]
name = "papaya"
version = "0.0.1"
description = "Sort papayas by ripeness"
requires-python = ">=3.11"

[tool.uv]
build-backend.module-root = ""
```

`module-root = ""` keeps the package folder at the root of the repository, beside `pyproject.toml`. Then create the package, lock its dependencies, and copy the `description` to the GitHub repository, which `lint-repo` compares with it:

```shell-session
$ mkdir papaya
$ touch papaya/__init__.py
$ uv lock
$ gh repo edit --description "Sort papayas by ripeness"
$ uvx -- repomatic init
$ git add .
$ git commit -m "Start the project"
$ git push
```

The first push opens the setup guide issue, which asks for the `REPOMATIC_PAT` secret and the repository settings.

## Try it now

Thanks to `uv`, you can run it in one command, without installation or venv:

`````{tab-set}

````{tab-item} Latest release
```shell-session
$ uvx -- repomatic --help
```

```{click:run}
from repomatic.cli.main import repomatic
result = invoke(repomatic, args=['--help'])
assert result.exit_code == 0
```
````

````{tab-item} Specific version
```shell-session
$ uvx -- repomatic==9.0.0 --help
```
````

````{tab-item} Development version
```shell-session
$ uvx --from "repomatic @ git+https://github.com/kdeldycke/repomatic" -- repomatic --help
```
````

`````

```{todo}
Once the `setup-uv` pin of the workflows reaches a uv release that ships [astral-sh/uv#22533](https://github.com/astral-sh/uv/pull/22533), run the [`test-package-install`](workflows.md#package-install-test-package-install) job in a SHA-256 repository, then delete this item.

Until then, uv installs from a git repository only when the repository uses the default object format of the local Git ([astral-sh/uv#16007](https://github.com/astral-sh/uv/issues/16007)). uv `0.13.9` creates its cache database in that default format, so a fetch over `file://` from a SHA-256 repository fails with `fatal: mismatched algorithms: client sha1; server sha256`, with or without a commit in the URL. Its `GitOid` type also [takes exactly 40 hex characters](https://github.com/astral-sh/uv/blob/6b2d39dcc390293d51c9c0d2bbcd650f4bcbfdce/crates/uv-git-types/src/oid.rs#L59). This stops the *Development version* command above, the git installs of `test-package-install`, and the recipe of [§ Trying an unreleased fix from downstream](contributing.md#trying-an-unreleased-fix-from-downstream). Once Git 3.0 makes SHA-256 the default, a fetch from a SHA-1 repository fails in turn: under `GIT_DEFAULT_HASH=sha256`, uv `0.13.9` reports `fatal: couldn't find remote ref`.
```

## Installation methods

`repomatic` is available on a couple of package managers:

`````{tab-set}
:orientation: vertical
````{tab-item} uv
Easiest way is to [install `uv`](https://docs.astral.sh/uv/getting-started/installation/), then install `repomatic` system-wide with the [`uv tool`](https://docs.astral.sh/uv/guides/tools/#installing-tools) command:

```{code-block} shell-session
$ uv tool install repomatic
```
````

````{tab-item} pip
You can install the latest stable release and its dependencies with a simple `pip` call:

```{code-block} shell-session
$ python -m pip install repomatic
```

If you have difficulties to use `pip`, see [`pip`'s own installation instructions](https://pip.pypa.io/en/stable/installation/).
````

````{tab-item} pipx
[`pipx`](https://pipx.pypa.io/stable/how-to/install-pipx.html) is a great way to install Python applications globally:

```{code-block} shell-session
$ pipx install repomatic
```
````

````{tab-item} Arch Linux
A `repomatic` package is [available on AUR](https://aur.archlinux.org/packages/python-repomatic), and installs with the AUR helper of your choice, like `paru`:

```{code-block} shell-session
$ paru -S python-repomatic
```
````

`````

## Support envelope

The compatibility table below keeps the [support envelope](https://kdeldycke.github.io/click-extra/python-directives.html#the-support-envelope) of `repomatic`. Outside of it, these are obsolete:

<!-- envelope python -->

- Python versions before `3.8` (2019-10-14)

<!-- envelope-end -->

## Python compatibility

Each cell holds one of three states:

- ✅: the release declares support for that Python.
- ❌: the `requires-python` of the release rules that Python out.
- `–`: the release neither claimed nor forbade that Python, usually because that Python was not out yet when the release declared its requirements.

See [three states, two sources](https://kdeldycke.github.io/click-extra/python-directives.html#three-states-two-sources). The table keeps the [support envelope](https://kdeldycke.github.io/click-extra/python-directives.html#the-support-envelope) of `repomatic`, so the oldest releases drop off as the oldest supported Python moves up.

<!-- matrix python -->

| `repomatic` ↴ \\ Python → | `3.15` | `3.14` | `3.13` | `3.12` | `3.11` | `3.10` | `3.9` | `3.8` |
| :------------------------ | :----: | :----: | :----: | :----: | :----: | :----: | :---: | :---: |
| `8.x`                     |   ✅   |   ✅   |   ✅   |   ✅   |   ✅   |   ❌   |  ❌   |  ❌   |
| `7.16.x` → `7.18.x`       |   ✅   |   ✅   |   ✅   |   ✅   |   ✅   |   ✅   |  ❌   |  ❌   |
| `4.25.x` → `7.15.x`       |   –    |   ✅   |   ✅   |   ✅   |   ✅   |   ✅   |  ❌   |  ❌   |
| `4.20.x` → `4.24.x`       |   –    |   ✅   |   ✅   |   ✅   |   ✅   |   ❌   |  ❌   |  ❌   |
| `4.15.x` → `4.19.x`       |   –    |   –    |   ✅   |   ✅   |   ✅   |   ❌   |  ❌   |  ❌   |
| `4.7.x` → `4.14.x`        |   –    |   –    |   ✅   |   ✅   |   ✅   |   ✅   |  ❌   |  ❌   |
| `4.4.x` → `4.6.x`         |   –    |   –    |   –    |   ✅   |   ✅   |   ✅   |  ✅   |  ❌   |
| `4.0.x` → `4.3.x`         |   –    |   –    |   –    |   ✅   |   ✅   |   ✅   |  ✅   |  ✅   |

<!-- matrix-end -->

## Binaries

To ease deployment, standalone executables of `repomatic`'s latest version are available as direct downloads for several platforms and architectures:

| Platform    | `arm64`                                                                                                                                           | `x64`                                                                                                                                         |
| :---------- | ------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------- |
| **Linux**   | [Download `repomatic-9.0.0-linux-arm64.bin`](https://github.com/kdeldycke/repomatic/releases/download/v9.0.0/repomatic-9.0.0-linux-arm64.bin)     | [Download `repomatic-9.0.0-linux-x64.bin`](https://github.com/kdeldycke/repomatic/releases/download/v9.0.0/repomatic-9.0.0-linux-x64.bin)     |
| **macOS**   | [Download `repomatic-9.0.0-macos-arm64.bin`](https://github.com/kdeldycke/repomatic/releases/download/v9.0.0/repomatic-9.0.0-macos-arm64.bin)     | [Download `repomatic-9.0.0-macos-x64.bin`](https://github.com/kdeldycke/repomatic/releases/download/v9.0.0/repomatic-9.0.0-macos-x64.bin)     |
| **Windows** | [Download `repomatic-9.0.0-windows-arm64.exe`](https://github.com/kdeldycke/repomatic/releases/download/v9.0.0/repomatic-9.0.0-windows-arm64.exe) | [Download `repomatic-9.0.0-windows-x64.exe`](https://github.com/kdeldycke/repomatic/releases/download/v9.0.0/repomatic-9.0.0-windows-x64.exe) |

That way you have a chance to try it out without installing Python or `uv`. Or embed it in your CI/CD pipelines running on minimal images. Or run it on old platforms without worrying about dependency hell.

Binaries of all past releases, with their VirusTotal analyses, are cataloged on the [binaries page](binaries.md).

## Release verification

Every binary is signed with a [build provenance attestation](https://docs.github.com/en/actions/how-tos/secure-your-work/use-artifact-attestations/use-artifact-attestations) at release time. After downloading one, verify it with the [`gh` CLI](https://cli.github.com):

```shell-session
$ gh attestation verify repomatic-9.0.0-linux-x64.bin --repo kdeldycke/repomatic --signer-repo kdeldycke/repomatic
```

`--signer-repo kdeldycke/repomatic` is required because the release runs from the reusable `_release-engine.yaml` workflow whose signing identity is `kdeldycke/repomatic`. Downstream projects that build binaries through the same reusable workflow verify with their own `--repo` but keep `--signer-repo kdeldycke/repomatic`.

The PyPI distributions carry their own [PEP 740](https://peps.python.org/pep-0740/) attestations, visible and verifiable on the [PyPI project page](https://pypi.org/project/repomatic/).

## Man pages

`repomatic` exposes a `--man` option on its root command, which typesets the manual and pages it, the way `man` does:

```{code-block} shell-session
$ repomatic --man
```

To get the roff source instead, ask for the `man` rendering of `--help-format`:

```{code-block} shell-session
$ repomatic --help-format man
```

The full command tree is also pre-rendered as static `.1` files:

- Bundled as `repomatic-manpages.tar.gz` on every [GitHub release](https://github.com/kdeldycke/repomatic/releases). Download, extract, and copy to `${MANPATH%%:*}/man1/` (typically `/usr/local/share/man/man1/`).
- Rendered as browser-viewable HTML siblings under [https://repomatic.net/man/](man.md), which indexes the whole set.

Downstream packagers can regenerate them from source as part of their build phase:

```{code-block} shell-session
$ click-extra wrap --help-format man --output-dir /usr/share/man/man1/ -- repomatic.cli.main:repomatic
```

The generator honors `SOURCE_DATE_EPOCH` for reproducible builds. See the [`click-extra` man-page reference](https://kdeldycke.github.io/click-extra/man-page.html#generating-man-pages) for other invocation forms (uvx for build sandboxes, `.py` file paths, and the programmatic API).
