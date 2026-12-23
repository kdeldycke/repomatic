# {octicon}`git-pull-request` Contributing

This page holds the commands and the rules for developing `kdeldycke/repomatic` itself. The rules are rendered from its [`AGENTS.md`](https://github.com/kdeldycke/repomatic/blob/main/AGENTS.md). The section on downstream repositories below says which patterns other repositories can mirror. Maintainers also follow [§ Upstream development](upstream-development.md).

## Development commands

### Run the tests

```shell-session
# Run all tests, with the dependency set CI uses.
$ uv run --frozen --group test -- pytest

# Run a single test file.
$ uv run --frozen --group test -- pytest tests/test_changelog.py
```

### Build the documentation

```shell-session
$ uv run --frozen --all-extras --group docs -- sphinx-build -b html --fail-on-warning docs "$(mktemp -d)"
```

This is the build of the `docs` workflow, which writes to `docs/_build` in a clean checkout. Locally, build into a new directory each time, as above: the dead-link check reads every HTML file of the output directory, so a page left from an earlier build fails `--fail-on-warning`. Sphinx names the directory on its last line. The `docs` group includes the `test` group, which the API pages of the test suite need. `--fail-on-warning` matches CI, where `[tool.repomatic] sphinx.fail-on-warning` fails the build on any warning.

```{todo}
Replace the `prune_build_artifacts()` hook of `docs/conf.py` with the one that click-extra [`10.6.0`](https://github.com/kdeldycke/click-extra/releases/tag/v10.6.0) ships, once `uv.lock` holds that release. Delete `prune_build_artifacts()` and `setup()`, set `click_extra_prune_build_artifacts = True`, and delete the imports that only they use. Then raise the `click-extra[sphinx]` floor of the `docs` group to `>=10.6`.
```

### Run the CLI

```shell-session
$ uv run -- repomatic --help
```

## `AGENTS.md` file

```{include} ../AGENTS.md
:start-line: 2
```
