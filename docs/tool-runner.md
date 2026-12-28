# {octicon}`tools` Tool runner

`repomatic run` is a unified entry point for running external linters, formatters, and security scanners. It installs each tool at a pinned version, resolves configuration through a strict precedence chain, and invokes the tool.

## Why not run the tools directly?

Once a project leans on a dozen tools, the same three chores repeat for each, and `repomatic run` takes care of all of them:

- Configuration stays in `pyproject.toml`, one reviewed file rather than a dotfile per tool. Even tools that can't read `pyproject.toml` themselves get their `[tool.X]` table translated to a temporary native config at run time, following the [precedence chain](#config-resolution) below.
- Installation is automatic: binaries come from GitHub Releases and are checksum-verified, each checksum recorded only after the upstream attestation of the download verified, for the tools that publish one, PyPI tools run through `uvx`, tools that need your project and its dependencies (ty, Nuitka) run from a `uv run --with` layer over the project virtualenv, and npm tools install from the npm registry (Node.js required).
- Versions are pinned and re-verified on each use, so a check behaves the same on your laptop and in CI instead of drifting with whatever each machine happens to have installed.

```{todo}
Drop the `[tool.X]` translation layer for each tool that grows native `pyproject.toml` support, as lychee already has. The standing upstream requests, all still unshipped:
[biome#9239](https://github.com/biomejs/biome/discussions/9239),
[gitleaks#2066](https://github.com/gitleaks/gitleaks/issues/2066),
[zizmor#322](https://github.com/orgs/zizmorcore/discussions/322#discussioncomment-15919620).
The same request for shfmt ([sh#1268](https://github.com/mvdan/sh/issues/1268)) was declined.
[Nuitka#3909](https://github.com/Nuitka/Nuitka/issues/3909) shipped in `4.2`, but only for `--project` builds, which take their entry points from the project configuration. repomatic names one entry point per build on the command line, so the nuitka bridge stays.
```

## Quick start

Run a tool against your project:

```shell-session
$ repomatic run yamllint -- .
```

The `--` separates repomatic's own options from the arguments forwarded to the tool. Everything after `--` is passed through verbatim.

List all managed tools and their resolved config source:

```{click:source}
:hide-source:
from repomatic.cli.main import repomatic
```

```{click:run}
result = invoke(repomatic, args=['run', '--list'])
assert result.exit_code == 0
```

## Available tools

```{python:render}
from repomatic.tooling.registry import tool_summary

print(tool_summary())
```

- **Binary**: downloaded as platform-specific executables from GitHub Releases.
- **PyPI**: installed via `uvx`.
- **PyPI (venv)**: run from a `uv run --with` layer over the project virtualenv, because they need your project and its dependencies. In a repository without a `uv.lock`, they run in an isolated environment instead.
- **npm**: installed from the npm registry into a throwaway prefix and run via `node_modules/.bin`. The one backend that needs a foreign runtime (Node.js and npm on `PATH`). The npm on `PATH` only installs the pinned `npm` of this registry, and that npm installs the tool, so the cooldown holds whatever npm the machine provides. Integrity is npm's own per-tarball verification, then an `npm audit signatures` pass that checks the registry signature and the Sigstore provenance of every installed package and fails the install on a mismatch; there is no repomatic-pinned checksum.

## Config resolution

When `repomatic run <tool>` is invoked, configuration is resolved through a 4-level precedence chain. The first match wins: no merging across levels.

```mermaid
flowchart TD
    run([repomatic run TOOL]) --> l1{native config file?}
    l1 -->|yes| u1[Level 1. Use the in-repo config file]
    l1 -->|no| l2{tool.X in pyproject.toml?}
    l2 -->|yes| u2[Level 2. Use tool.X, translate if needed]
    l2 -->|no| l3{bundled default?}
    l3 -->|yes| u3[Level 3. repomatic bundled baseline]
    l3 -->|no| u4[Level 4. Bare invocation, tool defaults]
```

> [!TIP]
> Run `repomatic --verbosity INFO run <tool>` to see which config level was selected and the exact command line being executed. This is useful for debugging unexpected behavior. For full detail (config file contents, environment, caching), use `--verbosity DEBUG`.

### Level 1: native config file

If the tool's own config file exists in the repo (like `ruff.toml` or `.yamllint.yaml`), repomatic defers to it entirely. Your repo stays in control.

```shell-session
$ ls ruff.toml
ruff.toml
$ repomatic run ruff -- check .
# Uses ruff.toml directly — repomatic does nothing special.
```

### Level 2: `[tool.X]` in `pyproject.toml`

If no native config file is found but your `pyproject.toml` has a `[tool.<name>]` section, repomatic uses it. Tools that read `pyproject.toml` natively (ruff, ty, bump-my-version, etc.) read the section themselves. For tools that don't, repomatic translates the section into the tool's native format and passes it via a temporary config file.

```{note}
When the tool's native format is also TOML (like gitleaks), the translation keeps the comments from your `[tool.X]` section and only drops the `[tool.X]` prefix. Translations to another format (YAML, JSON) carry the values only: a TOML comment has no equivalent to map onto.
```

```toml
# pyproject.toml
[tool.yamllint.rules.line-length]
max = 120

[tool.yamllint.rules.truthy]
check-keys = false
```

```shell-session
$ repomatic run yamllint -- .
# Translates [tool.yamllint] to YAML, passes via --config-file.
```

All tools that support `[tool.X]` sections in `pyproject.toml`, whether natively or via repomatic's translation bridge:

| Tool                                                                                | Customizes                          | Section                                                                                              | Support                                                                                                                                   |
| :---------------------------------------------------------------------------------- | :---------------------------------- | :--------------------------------------------------------------------------------------------------- | :---------------------------------------------------------------------------------------------------------------------------------------- |
| [arbitre](https://github.com/jdx/arbitre)                                           | Workflow linting rules              | [`[tool.arbitre]`](https://kdeldycke.github.io/click-extra/config-formats.html#pyproject-toml)       | [repomatic bridge](https://kdeldycke.github.io/click-extra/config-formats.html#pyproject-toml) → YAML                                     |
| [biome](https://biomejs.dev)                                                        | JSON/JS formatting and linting      | [`[tool.biome]`](https://kdeldycke.github.io/click-extra/config-formats.html#pyproject-toml)         | [repomatic bridge](https://kdeldycke.github.io/click-extra/config-formats.html#pyproject-toml) → JSON                                     |
| [bump-my-version](https://callowayproject.github.io/bump-my-version/)               | Version bump patterns and files     | [`[tool.bumpversion]`](https://callowayproject.github.io/bump-my-version/reference/configuration/)   | Native                                                                                                                                    |
| [coverage.py](https://coverage.readthedocs.io/en/latest/config.html)                | Code coverage reporting             | [`[tool.coverage.*]`](https://coverage.readthedocs.io/en/latest/config.html#configuration-reference) | Native                                                                                                                                    |
| [gitleaks](https://github.com/gitleaks/gitleaks)                                    | Secret detection rules              | [`[tool.gitleaks]`](https://kdeldycke.github.io/click-extra/config-formats.html#pyproject-toml)      | [repomatic bridge](https://kdeldycke.github.io/click-extra/config-formats.html#pyproject-toml) → TOML                                     |
| [lychee](https://lychee.cli.rs)                                                     | Link checking rules                 | [`[tool.lychee]`](https://lychee.cli.rs/guides/config/)                                              | Native                                                                                                                                    |
| [mdformat](https://mdformat.readthedocs.io/en/stable/users/configuration_file.html) | Markdown formatting options         | [`[tool.mdformat]`](https://mdformat.readthedocs.io/en/stable/users/configuration_file.html)         | Native (via [`mdformat-pyproject`](https://github.com/csala/mdformat-pyproject))                                                          |
| [nuitka](https://github.com/Nuitka/Nuitka)                                          | Standalone binary compilation       | [`[tool.nuitka]`](https://nuitka.net/doc/user-manual.html)                                           | [repomatic bridge](#nuitka) → CLI flags ([native support is `--project`-only: Nuitka#3909](https://github.com/Nuitka/Nuitka/issues/3909)) |
| [pyproject-fmt](https://pyproject-fmt.readthedocs.io/en/latest/)                    | `pyproject.toml` formatting         | [`[tool.pyproject-fmt]`](https://pyproject-fmt.readthedocs.io/en/latest/)                            | Native                                                                                                                                    |
| [pytest](https://docs.pytest.org/en/stable/reference/customize.html)                | Test runner options                 | [`[tool.pytest]`](https://docs.pytest.org/en/stable/reference/customize.html#pyproject-toml)         | Native                                                                                                                                    |
| [ruff](https://docs.astral.sh/ruff/configuration/)                                  | Linting and formatting rules        | [`[tool.ruff]`](https://docs.astral.sh/ruff/configuration/#configuring-ruff)                         | Native                                                                                                                                    |
| [ty](https://docs.astral.sh/ty/reference/configuration/)                            | Static type checking                | [`[tool.ty]`](https://docs.astral.sh/ty/configuration/)                                              | Native                                                                                                                                    |
| [typos](https://github.com/crate-ci/typos)                                          | Spell-checking exceptions           | [`[tool.typos]`](https://github.com/crate-ci/typos/blob/master/docs/reference.md)                    | Native                                                                                                                                    |
| [uv](https://docs.astral.sh/uv/reference/settings/)                                 | Package resolution and build config | [`[tool.uv]`](https://docs.astral.sh/uv/reference/settings/)                                         | Native                                                                                                                                    |
| [yamllint](https://yamllint.readthedocs.io)                                         | YAML linting rules                  | [`[tool.yamllint]`](https://kdeldycke.github.io/click-extra/config-formats.html#pyproject-toml)      | [repomatic bridge](https://kdeldycke.github.io/click-extra/config-formats.html#pyproject-toml) → YAML                                     |
| [zizmor](https://docs.zizmor.sh)                                                    | Workflow security scanning          | [`[tool.zizmor]`](https://kdeldycke.github.io/click-extra/config-formats.html#pyproject-toml)        | [repomatic bridge](https://kdeldycke.github.io/click-extra/config-formats.html#pyproject-toml) → YAML                                     |

See [Click Extra's inventory of `pyproject.toml`-aware tools](https://kdeldycke.github.io/click-extra/config-formats.html#pyproject-toml) for a broader list.

### Level 3: bundled default

If the repo has no config at all, repomatic falls back to its own bundled defaults (stored in `repomatic/data/`). These provide sensible baseline rules so that tools produce useful results even without any project-specific configuration.

Tools with bundled defaults: arbitre, mdformat, ruff, yamllint, zizmor.

```{note}
A tool with no flag to name its config file, like mdformat or shfmt, gets its translated or bundled config written into the working directory for the length of the run. Both tools look for their config from each file's own directory up, so that config reaches only the files below the working directory. Run them from the repository that holds the files: `repomatic run` warns about each target outside it. `--verify` is not affected, because it formats copies made inside the working directory.
```

### Level 4: bare invocation

If none of the above applies (no config file, no `[tool.X]`, no bundled default), the tool runs with its own built-in defaults. Tools like oxipng work this way: all behavior is controlled through CLI flags.

### Checking the active config source

To see which precedence level is active for each tool in your repo:

```{click:run}
result = invoke(repomatic, args=['run', '--list'])
assert result.exit_code == 0
```

The "Config source" column shows whether the tool is using a native config file (level 1), `[tool.X]` (level 2), a bundled default (level 3), or bare invocation (level 4).

## Tutorial: adding yamllint to your project

This walkthrough covers a common scenario: running yamllint on a project that has no YAML linting configured.

### Step 1: run with defaults

With no config file and no `[tool.yamllint]` section in `pyproject.toml`, repomatic uses its bundled default:

```shell-session
$ repomatic run yamllint -- .
```

The bundled config enforces strict YAML rules. If that produces too many warnings, customize it.

### Step 2: customize via `pyproject.toml`

Instead of creating a `.yamllint.yaml` file, add a section to your `pyproject.toml`:

```toml
[tool.yamllint.rules.line-length]
max = 120

[tool.yamllint.rules.truthy]
check-keys = false
```

Now `repomatic run yamllint -- .` translates this to YAML, passes it via `--config-file`, and cleans up the temporary file afterward.

### Step 3: graduate to a native config file

If your yamllint config grows complex, create a `.yamllint.yaml` directly. Once that file exists, repomatic defers to it (level 1 takes precedence) and the `[tool.yamllint]` section in `pyproject.toml` is ignored.

### Cleaning up unmodified configs

If you previously ran `repomatic init` and have a native config file that is identical to the bundled default, `repomatic init --delete-unmodified` removes it:

```shell-session
$ repomatic init --delete-unmodified
```

The same flag deletes a `.github/dependabot.yml` whose every update a repomatic job already runs: see the [`sync-repomatic`](workflows.md#sync-repomatic-sync-repomatic) job.

## Overriding tool versions

To run a tool at a version the registry does not pin:

```shell-session
$ repomatic run shfmt --version 3.14.0 --skip-checksum -- .
```

`--skip-checksum` is required because the registry only stores checksums for the pinned version. For binary tools, `--checksum` lets you provide the correct SHA-256 for the new version instead of skipping verification entirely:

```shell-session
$ repomatic run shfmt --version 3.14.0 --checksum abc123... -- .
```

## Binary caching

`repomatic run` downloads platform-specific binaries (arbitre, biome, gitleaks, labelmaker, lychee, etc.) from GitHub Releases. To avoid re-downloading on every invocation, binaries are cached under a platform-appropriate user cache directory:

| Platform | Default cache path                                          |
| :------- | :---------------------------------------------------------- |
| Linux    | `$XDG_CACHE_HOME/repomatic` or `~/.cache/repomatic`         |
| macOS    | `$XDG_CACHE_HOME/repomatic` or `~/Library/Caches/repomatic` |
| Windows  | `%LOCALAPPDATA%\repomatic\Cache`                            |

A download is verified against the SHA-256 checksum the registry records, then cached with a digest of the extracted binary. Each later use checks the cached binary against that digest, and downloads it again on a mismatch. A failed download is tried again, except on a client error (`4xx`), which gets the same answer every time. With a token in `REPOMATIC_PAT`, `GH_TOKEN` or `GITHUB_TOKEN`, a binary published as a GitHub release asset downloads through the REST API, the route `gh release download` takes. That route still works when GitHub slows down or refuses anonymous requests. The token goes to `api.github.com` only, and the download falls back to the release URL when the API route fails.

The cache also holds the configs repomatic generates from `[tool.X]` sections and bundled defaults, one file per distinct content, so two checkouts with different settings never share a file. Entries older than 30 days are auto-purged.

Two environment variables change these settings for every repository on the machine:

| Environment variable      | Default               | Description                                                 |
| :------------------------ | :-------------------- | :---------------------------------------------------------- |
| `REPOMATIC_CACHE_DIR`     | *(platform-specific)* | Override the cache directory path.                          |
| `REPOMATIC_CACHE_MAX_AGE` | `30`                  | Auto-purge entries older than this many days. `0` disables. |

Cache management commands:

```shell-session
$ repomatic cache show
$ repomatic cache clean
$ repomatic cache clean --tool ruff --max-age 7
$ repomatic cache path
```

Use `--no-cache` on `repomatic run` to bypass the cache entirely.

## Running with no arguments

Some tools declare the arguments and target files CI would pass on their behalf, so `repomatic run <tool>` with nothing after it runs the same invocation:

```shell-session
$ repomatic run yamllint
$ repomatic run mdformat
```

The first lints each YAML file of the repository that `.gitignore` keeps, matching what the `lint-yaml` job runs. The second walks every Markdown file in the repository and formats each one in turn, matching what the `format-markdown` job runs. A tool with no declared defaults runs bare, exactly as before.

```{note}
This only fires on a **bare** invocation. Passing any argument after `--` suppresses the tool's default arguments and paths, handing the command line to you. Splicing repomatic's defaults into a caller-driven command could otherwise build something like `biome format … check .`, which is not a command anyone meant to run.

Managed configuration is not suppressed with them. A tool's default flags and its resolved config file are still applied on top of whatever you pass, so repeating one yourself produces a duplicate the tool then rejects: `repomatic run zizmor -- --offline .` fails because `--offline` is already a zizmor default flag.
```

When a tool's defaults are file-driven and the repository holds no matching file, the tool is skipped rather than invoked with no path: a formatter handed zero paths does not no-op, it walks the entire tree in write mode.

A tool that formats several file types takes `--paths` to run its default arguments on another of them. A bare `repomatic run biome` formats the JSON files, and `repomatic run biome --paths javascript_files` the JavaScript files, as the [`format-javascript`](workflows.md#format-javascript-format-javascript) job does.

## Passing extra arguments

Everything after `--` is forwarded to the tool:

```shell-session
$ repomatic run ruff -- check --fix .
$ repomatic run zizmor -- --persona auditor .github/workflows/
$ repomatic run biome -- format --write src/
```

For tools with subcommands (ruff, biome, gitleaks), the subcommand goes after `--` as the first argument.

## Verifying without writing

`--verify` reports which targets a tool would rewrite, without touching the working tree:

```shell-session
$ repomatic run mdformat --verify -- changelog.md
```

Each file it would rewrite gets a `Would rewrite:` line, followed by the unified diff of the change. Both go to the standard output, so a caller that redirects it keeps them together. A file that is not UTF-8 text gets a one-line note in place of the diff:

```shell-session
$ repomatic run mdformat --verify -- harvest.md
Would rewrite: harvest.md
--- harvest.md
+++ harvest.md
@@ -1,2 +1,3 @@
 # Mango
+
 Ripe.
```

It runs the write path against throwaway copies of the targets and diffs the results, rather than trusting the tool's own `--check` or `--dry-run` mode. That distinction matters for a tool whose check mode relies on a repomatic post-processing step that only runs after an actual write: for those, `--check` can report drift the write path would reconcile, or miss drift the write path would introduce. `--verify` is the authoritative answer either way.

With no arguments after the tool name, `--verify` resolves the same defaults a bare `repomatic run <tool>` would, so `repomatic run mdformat --verify` checks every Markdown file in the repository.

## Publishing fixes before failing on findings

A fixer applies each fix it can, then exits non-zero on what it leaves for a human, like an ambiguous typo. In a CI job, that exit stops the job before a later step publishes the fixes. `--no-fail-on-findings` exits `0` for that outcome alone:

```shell-session
$ repomatic run typos --no-fail-on-findings
```

Every other failure, like a config error or a crash, keeps its exit code. The flag applies only to a tool that keeps one exit code for its findings, and the section of that tool in [Tool details](#tool-details) names the code. To still fail the job on the findings, run the tool again without the flag in a later step: the `fix-typos` job does so after it syncs its pull request.

```{todo}
Give `format-python`, `format-markdown`, `format-shell` and `format-json` the same sync-then-fail shape as `fix-typos`. A file their tool cannot handle still stops each job before its sync, which leaves a stale pull request open. Each of those tools spends one exit code on both that file and a real error: `ruff format` `0.17.7` exits `2` for an unparsable file and for an unknown flag, mdformat `1.0.0` and shfmt `3.15.0` exit `1`, and so does Biome `2.6.11`. So no `findings_exit_code` can tell the two apart. Declare one for each tool that gains a distinct exit code, or parse the tool's output in the runner to separate them.
```

## A known mdformat defect

mdformat deletes the content of a backtick code span inside the alt-text of a Markdown image. It keeps the words around it and leaves a double space:

```text
![A pear's `ripen` stage in a crate](pear.svg)
```

becomes:

```text
![A pear's  stage in a crate](pear.svg)
```

The same text in an ordinary link keeps its characters, so the defect belongs to the image-alt path alone.

This is mdformat itself, not a plugin that repomatic bundles: it occurs with a bare `mdformat` and no plugins loaded. `repomatic run mdformat` therefore cannot prevent it, and the `format-markdown` job carries it into every consuming repository. The loss is silent, it applies to prose that is already committed, and no check reports it. It is silent because the bundled configuration turns validation off. A configuration of your own that keeps validation on makes mdformat stop on `Could not format` instead, and write nothing.

mdformat tracks the defect as [hukkin/mdformat#414](https://github.com/hukkin/mdformat/issues/414), where the maintainer records that a proper fix needs `markdown-it-py` synced with markdown-it `14.0.0`. `markdown-it-py` `4.3.0` keeps the code span in the alt-text, but the renderer of mdformat still drops it.

`markdown-it-py` `4.2.0` and older made mdformat delete a backslash escape and an entity from the alt-text too, so `![A 3 \* 4 crate of pears &amp; plums](pear.svg)` lost both characters. [hukkin/mdformat#599](https://github.com/hukkin/mdformat/issues/599) tracks that loss, and [executablebooks/markdown-it-py#445](https://github.com/executablebooks/markdown-it-py/issues/445) reports its cause. `markdown-it-py` `4.3.0` fixes that cause, and `repomatic run mdformat` resolves that release: the alt-text keeps each character. mdformat can still write an escape or an entity as its plain character, as it does in link text.

Write image alt-text without code spans until mdformat corrects this. Rewording the alt-text is the stable repair: the next `format-markdown` run deletes a restored code span again.

## Tool details

```{python:render}
from repomatic.tooling.registry import tool_reference

print(tool_reference())
```

The runner's own API is documented on the [`repomatic.tooling.runner`](repomatic.tooling.runner.md) page, and the binary installs on the [`repomatic.tooling.binaries`](repomatic.tooling.binaries.md) page.
