# {octicon}`package-dependents` Packaging

Distribution and packaging reference for `repomatic`, aimed at downstream packagers.

## Dependencies

This is a graph of the Python package's dependencies. Boxes hold the directly-declared dependencies (main set and each development group), drawn as hexagons; transitive dependencies render outside the boxes as ovals:

```mermaid assets/dependencies.mmd
:align: center
```

## Build backends

A repomatic-managed project declares `uv_build` as its build backend. Distribution channels do not all have it: a packager whose toolchain predates `uv-build`, or whose policy forbids fetching it, falls back to setuptools, and setuptools then runs its own automatic package discovery over the repository root.

The flat-layout finder of setuptools `84.2.1` skips a fixed list of top-level directory names, like `docs`, `tests`, `scripts` and `dist`. It also skips each name that starts with a dot or an underscore. It ignores a name that is not a Python identifier, like `my-assets`. It takes every other top-level directory for a package, even one with no Python file. It stops the build when it finds more than one package, so that no directory ships by accident. A repository with an `assets` directory beside its package fails this way:

```text
error: Multiple top-level packages discovered in a flat-layout: ['assets', 'my_package'].
```

A repository with only skipped directories beside its package builds as it is, until someone adds another top-level directory. The fix is one section naming the package explicitly:

```toml
[tool.setuptools]
# Distributors lacking uv-build fall back to setuptools, whose automatic
# discovery then takes every top-level directory it does not skip, like assets/,
# for a package and fails. uv-build ignores this section entirely, relying on
# [tool.uv] build-backend instead, so it costs a released wheel nothing.
packages.find.include = ["my_package*"]
```

Two things make this worth knowing rather than obvious. It is invisible upstream: `uv build`, `uv sync` and every wheel published from CI ignore the section, so the failure only ever appears in a downstream packager's build log, after the release that added the directory. And the trailing `*` matters, since it is what keeps subpackages in.

`repomatic init` does not write this section. The value it must carry is the package's own import name, and a bundled template can only approximate that with a list of directories to exclude, which is a worse default than the one line a project can write once and never revisit.

## Test suite

The sdist on PyPI ships the test suite and the repository files it reads, so you can build and test `repomatic` from one archive, without a GitHub tag tarball. The wheel holds the `repomatic` package alone.

Run `pytest` from the unpacked sdist, with the `test` dependency group installed. The tests that check this repository's own git checkout (its history, its development-state workflows, its symlinks) skip themselves outside a git checkout.
