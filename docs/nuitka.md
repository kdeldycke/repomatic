# {octicon}`file-binary` Nuitka compilation

The release engine compiles every selected `[project.scripts]` entry point into a self-contained, one-file executable with [Nuitka](https://github.com/Nuitka/Nuitka), for each supported platform and architecture. This page is the canonical home for how those builds work and how fast they are; the surfaces it drives are documented on their own pages:

| Page                                                                         | Covers                                                                                           |
| ---------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------ |
| [Installation](install.md)                                                   | Download URLs and release attestation checks.                                                    |
| [Binaries](binaries.md)                                                      | The per-release executable catalog, VirusTotal scans, minimum OS floors, and development builds. |
| [Configuration](configuration.md)                                            | The `[tool.repomatic]` `nuitka.*` options (`dev-targets`, `entry-points`, `extras`, …).          |
| [Tool runner](tool-runner.md#nuitka)                                         | The pinned Nuitka version and the `[tool.nuitka]` → CLI-flags bridge.                            |
| [Reusable workflows](workflows.md#github-workflows-release-engine-yaml-jobs) | The `compile-binaries` and `test-binaries` job wiring inside the release engine.                 |

## Build targets

One compile job per target, each on one of the six runners the test matrix already covers, so a published binary is built on an image the suite is validated against (see the [runner inventory](test-matrix.md#github-hosted-runner-inventory)):

```{python:render}
from repomatic.release.binary import NUITKA_BUILD_TARGETS

print("| Target | Runner | Architecture | Extension |")
print("| ------ | ------ | ------------ | --------- |")
for target_id, target in NUITKA_BUILD_TARGETS.items():
    print(
        f"| `{target_id}` | `{target.runner}` | `{target.arch.id}` "
        f"| `.{target.extension}` |"
    )
```

Linux targets compile inside digest-pinned `manylinux_2_28` containers and macOS targets pin `MACOSX_DEPLOYMENT_TARGET`, so every binary carries a stable, measured OS floor instead of inheriting whatever the runner image ships. The floors, and what they open execution to, are documented in [](binaries.md#minimum-os-requirements); {py:func}`repomatic.release.verify.verify_binary_floor` fails the build when a linked floor exceeds the declared one.

## Build cadence

Compiling the full fleet on every push is the expensive habit this design retired: a release push triggers ~96 jobs against an account-wide cap of 40 concurrent Linux runners and 5 macOS ones, and queue time, not compile time, dominated release latency. Three cadences share the work:

- **Ordinary pushes** compile only the `[tool.repomatic] nuitka.dev-targets` canary subset (default `["linux-arm64"]`, the fastest and cheapest builder; set `[]` to disable dev builds entirely). The binary self-tests in place inside the compile job and refreshes the rolling dev pre-release. This is a single job. It takes about 4.5 minutes when the compile cache hits, and about 12 minutes when it misses: [Compile caching](#compile-caching) says how often each one happens.
- **The weekly schedule** (Monday 00:43 UTC, batched with the other weekly maintenance jobs) rebuilds every target: it refreshes the dev pre-release with a complete binary set, and surfaces platform-specific breakage before release day. It also saves the compile cache of each target again. That does not keep the weekly-only targets warm: see [Compile caching](#compile-caching).
- **Release commits and manual `workflow_dispatch` runs** build the full fleet. Release commits additionally run the standalone `test-binaries` jobs, which re-validate each artifact on a pristine VM through the same upload/download round-trip a user's download takes.

Scheduled and dispatched runs own a run-scoped concurrency group, so a later push can neither cancel them nor be cancelled by them. Targets listed in `nuitka.unstable-targets` build with `continue-on-error`, and every compile job carries a 45-minute execution timeout so a hung build frees its runner slot instead of squatting it for GitHub's 360-minute default.

## Compile caching

Most of what Nuitka compiles is the standard library and dependencies, which barely change between builds, so the C-object caches are persisted across runs with `actions/cache` on canary and weekly builds. Release commits build cold, on purpose: see the [supply-chain posture](#supply-chain-posture) below. `NUITKA_CACHE_DIR` relocates every Nuitka cache (C objects, downloads, demoted-module bytecode) under the workspace, one cache entry per target, keyed per commit with a prefix `restore-keys` fallback: every caching run restores the latest previous snapshot and saves a fresh one, and the compiler caches hash compiler, flags and sources themselves, so a stale snapshot degrades to misses, never to wrong objects. `repomatic run nuitka` resets any cache past 2 GiB before the build, because Nuitka's clcache has no size cap. Since `4.3` it prunes by age: at most once a week, it deletes every entry written more than 30 days ago, and a cache hit does not refresh that date.

Each platform caches through a different mechanism:

| Target      | Object cache              | Provisioning                                                            |
| ----------- | ------------------------- | ----------------------------------------------------------------------- |
| `windows-*` | Nuitka's internal clcache | Built into Nuitka, on by default for MSVC.                              |
| `macos-*`   | none                      | ccache is disabled on macOS with `--disable-cache=ccache`, see below.   |
| `linux-*`   | ccache `3.7.7`            | Installed from EPEL inside the `manylinux_2_28` container, non-fatally. |

The compile job exports two ccache settings, and Nuitka hands ccache the job's environment ([`SconsUtils.py`](https://github.com/Nuitka/Nuitka/blob/bd72512cbd711aec66d559dd074a5c2bbc1ca3b7/nuitka/build/SconsUtils.py#L336-L337)). `CCACHE_COMPILERCHECK=content` hashes the compiler's content, in place of the default check of its mtime and size. `CCACHE_DIR` names the cache directory outright: since `4.3`, Nuitka otherwise gives ccache one subdirectory per Python ABI (`ccache/3.14`), where the saved caches hold no object.

Cold versus warm-cache execution time of the compile job, per target. The `linux-arm64` row holds the medians of the 43 builds measured below: the 23 builds without a hit give the cold figure, and the 20 builds with hits give the warm one. The other rows come from `7.9.0.dev0` (Nuitka `4.1.3`, ~470-495 C files per binary):

| Target          | Cold     | Warm       | Warm hit rate    |
| --------------- | -------- | ---------- | ---------------- |
| `linux-arm64`   | 11.8 min | 4.5 min    | 503 to 511 files |
| `linux-x64`     | 11.9 min | 3.4 min    | 470/470          |
| `windows-x64`   | 17.4 min | 6.0 min    | 495/495          |
| `windows-arm64` | 15.5 min | 6.5 min    | 494/495          |
| `macos-arm64`   | 10.5 min | not cached | 0/470 across VMs |
| `macos-x64`     | 11.0 min | not cached | 0/470 across VMs |

The residual warm time is the part caching cannot touch: Nuitka's Python-level compilation, linking, onefile payload compression, and the self-test. The one cache-missing module on warm Windows builds is the version module the pre-bake step stamps per build.

Up to `4.3.5`, Nuitka turned its own install location into the `-I` flags of every C compilation, and ccache hashes those flags ([Nuitka#3996](https://github.com/Nuitka/Nuitka/issues/3996)), so the compile cache hit only while Nuitka sat at the same path. `4.4` links its include directories into the build directory under stable names, except on MSVC. The [tool runner](tool-runner.md#nuitka) layers Nuitka over the project virtualenv with `uv run --with`, and the compile job runs `setup-uv` without a cache, so uv builds the layer in a new directory every time. On `4.4`, a [`linux-arm64` canary](https://github.com/kdeldycke/repomatic/actions/runs/46133825989/job/140949277043) run from such a layer hit 367 of 369 files. The [build before it](https://github.com/kdeldycke/repomatic/actions/runs/46126701711/job/140923312070), with Nuitka installed in the virtualenv, hit 366.

MSVC builds keep the absolute paths, which their cache key leaves out: Nuitka [turns off](https://github.com/Nuitka/Nuitka/blob/bd72512cbd711aec66d559dd074a5c2bbc1ca3b7/nuitka/build/SconsCaching.py#L335-L336) the direct mode of its clcache, whose key then [strips `/I`](https://github.com/Nuitka/Nuitka/blob/bd72512cbd711aec66d559dd074a5c2bbc1ca3b7/nuitka/build/inline_copy/clcache/clcache/caching.py#L643-L678) and [hashes the `/EP` output](https://github.com/Nuitka/Nuitka/blob/bd72512cbd711aec66d559dd074a5c2bbc1ca3b7/nuitka/build/inline_copy/clcache/clcache/caching.py#L613-L640), which carries no line markers.

On Linux, one link changes its name with each Nuitka release. Nuitka rewrites the internal headers of Python into `$NUITKA_CACHE_DIR/adapted_headers/{hash}`, a hash of the Nuitka version and of the headers ([`_getPythonInternalHeadersAndHash`](https://github.com/Nuitka/Nuitka/blob/71e0bc60d0dc74c88a1e603813b1a2faedbb7963/nuitka/build/AdaptPythonHeaderFiles.py#L343-L360)). It links that directory under its own name ([`_getIncludeFallbackName`](https://github.com/Nuitka/Nuitka/blob/71e0bc60d0dc74c88a1e603813b1a2faedbb7963/nuitka/build/SconsStableIncludePaths.py#L90-L113)), so the `-I` flag of every compilation changes with each release ([Nuitka#4235](https://github.com/Nuitka/Nuitka/issues/4235)). The first build of each Linux target after the Nuitka pin moves therefore misses every file. The [first canary on `4.4.3`](https://github.com/kdeldycke/repomatic/actions/runs/50622736604/job/156211069846) missed 375 of 375, although `4.4.2` and `4.4.3` changed no header.

```{todo}
When the Nuitka pin carries the fix of [Nuitka#4235](https://github.com/Nuitka/Nuitka/issues/4235), wait for the pin move after it. Check that its first Linux canary hits the files the new release left unchanged. Then delete the paragraph above, and move the `Nuitka#4235` entry of [](upstream.md#open-upstream) to [](upstream.md#upstreamed-from-repomatic).
```

On Nuitka `4.3.5` and earlier, a `uv run --with` layer defeated the compile cache. uv keeps such a layer in a directory of its cache that it names at random (`…/setup-uv-cache/archive-v0/{random}/…`), so the hashed compiler arguments changed each time uv built the layer again. That defeated both of ccache's modes at once: the direct-mode manifest key hashes the raw arguments (two instrumented dispatches produced 471 manifest names each, zero overlap, with the argument lines byte-identical after normalizing the random segment), and preprocessor mode fails too because the preprocessed output's linemarkers embed the same paths. ccache's `base_dir` setting could not hide the directory either: its random name sat below the runner work root. repomatic `7.18.0` to `8.5.0` installed Nuitka into the project virtualenv instead, at the same path on every runner.

uv gave the layer its random name when it built it, then kept it in its cache, so the name lasted as long as the uv cache did. `setup-uv` saves the uv cache under a key that names the architecture, the OS, the Python version and a hash of `pyproject.toml` and `uv.lock`. It saves a key once, and never writes to a key that exists.

On macOS and Windows the key carries the runner's own OS, and other jobs on the same runner share it. The uv cache that the compile job restores there holds no Nuitka, because another job saved it first. The compile job therefore built a new layer on every run. All 16 macOS and Windows compile jobs of the four weekly runs from 2026-09-21 to 2026-10-12 did so. This is the cause of the macOS 0/470 hit rate in the table above.

macOS ccache stays disabled anyway (`--disable-cache=ccache`): Nuitka's auto-downloaded `4.2.1` x86-64 build ships without a checksum ([Nuitka#3997](https://github.com/Nuitka/Nuitka/issues/3997)) and runs under Rosetta on arm, where the wrapper overhead measurably slowed builds. Re-enabling would take a native, checksummed ccache handed to Nuitka via its `NUITKA_CCACHE_BINARY` hook, for a payoff bounded by the weekly-and-releases cadence.

Linux resolved Nuitka through the same kind of directory, and hit anyway while its `setup-uv` key lasted. Its compile job runs in the `manylinux_2_28` container, so its key carries `almalinux-8.10`, which no job outside that container carries. The compile job saved the uv cache itself, with the Nuitka layer in it. Each later build under the same key got the same directory name back, and ccache hit.

The directory name on Linux therefore changed with the `setup-uv` key, each time `pyproject.toml` or `uv.lock` changed. Between 2026-09-20 and 2026-10-12, under that layered install, 43 `linux-arm64` builds used the compile cache, on Nuitka `4.2.1` to `4.3` and 508 to 512 C files. They fall into two groups:

| Builds | Cache hits       | Duration of the compile job   |
| -----: | ---------------- | ----------------------------- |
|     20 | 503 to 511 files | 3.6 to 5.8 min, median 4.5    |
|     23 | none             | 10.4 to 13.2 min, median 11.8 |

The 23 builds without a hit had five causes:

| Cause                                                                                                                                                                                                                            | Builds |
| -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -----: |
| A change to `pyproject.toml` or `uv.lock` gave the job a new `setup-uv` key, and uv built a new Nuitka environment.                                                                                                              |     18 |
| The Nuitka pin moved and the key did not. The restored uv cache held no layer for the new version, so uv built one on every run, and `setup-uv` does not save under a key that exists. Every build missed until the key changed. |      2 |
| One of the 18 builds above also ran without ccache, because the EPEL download failed. The build after it found no object for the new environment.                                                                                |      1 |
| The 2 GiB guard reset the cache.                                                                                                                                                                                                 |      1 |
| On Nuitka `4.3`, a commit changed a header that every C file includes (see below).                                                                                                                                               |      1 |

A build that misses every file stores a complete new set of objects, about 93 MiB on `linux-arm64`, beside the sets that no build can use again. The limit of ccache `3.7.7` itself is [5 GB by default](https://github.com/ccache/ccache/blob/26912b280b839e102482db8c9e63f00a95b58486/doc/MANUAL.adoc?plain=1#L473-L478), above the guard, so the cache only grows. It went from 747 MiB to 2064 MiB in 11 days, then the guard reset it.

The install into the virtualenv removed the first two causes, 20 builds of the 23. A probe measured it on two `linux-arm64` runners that shared a compile cache and no uv cache. With Nuitka in the virtualenv, the second runner hit 510 of 512 files. With the layered install, it hit 0.

A frame type description is a short string that lists the kinds of the local variables of one function. Nuitka `4.3` declared every distinct description of the whole program in `__constants.h`, which every generated C file includes, so a commit that added or removed one description invalidated every object. The canary build of [`1db4858b3`](https://github.com/kdeldycke/repomatic/commit/1db4858b3ce0984085e33480d9d061aa3c4cd6a0) missed all 512 files that way, and a second build of the same commit hit 511. Nuitka `4.3.1` fixed it ([Nuitka#4087](https://github.com/Nuitka/Nuitka/issues/4087)): a new description no longer changes the C code of the other modules.

The three targets that only the weekly run builds did not stay warm in that period. In the four weekly runs, `linux-x64`, `windows-x64` and `windows-arm64` found no compile cache to restore in 7 builds of 12. Each of the 12 builds saved its own. GitHub evicts an entry that no run used for 7 days, and the weekly run comes back after 7 days. Of the 5 builds that restored a cache, 4 hit nothing. `linux-x64` started all four builds under a new `setup-uv` key. The one build with hits was `windows-x64`, with 472 files of 530.

A Windows build on a newer runner image than its snapshot misses every file. Nuitka's clcache hashes the modification time and the size of the compiler binary into every key ([`getCompilerHash`](https://github.com/Nuitka/Nuitka/blob/8ba9ccdf78268aba8bb21b79ed72fc9a4d44887d/nuitka/build/inline_copy/clcache/clcache/caching.py#L1105-L1116)), so a compiler that a new image installs again changes every key, even at the same version. The Linux builds compile in the `manylinux_2_28` container, whose compiler does not change with the runner image, and ccache hashes the content of that compiler.

Two consecutive weekly runs on Nuitka `4.4` show a build on the image of its snapshot, then a build on a newer image:

| Build                                                                                               | Image of the snapshot | Image of the build | Cache hits  |
| :-------------------------------------------------------------------------------------------------- | :-------------------- | :----------------- | :---------- |
| [`windows-x64`](https://github.com/kdeldycke/repomatic/actions/runs/46386266232/job/141737604364)   | `20261123.321.1`      | `20261123.321.1`   | 357 of 371  |
| [`windows-arm64`](https://github.com/kdeldycke/repomatic/actions/runs/46386266232/job/141737604368) | `20261123.225.2`      | `20261123.225.2`   | 357 of 371  |
| [`windows-x64`](https://github.com/kdeldycke/repomatic/actions/runs/47784826398/job/146512759891)   | `20261123.321.1`      | `20261129.326.1`   | none of 374 |
| [`windows-arm64`](https://github.com/kdeldycke/repomatic/actions/runs/47784826398/job/146512759851) | `20261123.225.2`      | `20261127.230.1`   | none of 374 |

Only the weekly run and a manual dispatch build the Windows targets with the cache. Of the four weekly runs on Nuitka `4.4` to `4.4.3`, three started on a newer image than their snapshot. None of their six Windows builds hit a file.

On the image of its snapshot, a build can also miss every file after a change of Nuitka or CPython. From Nuitka `4.3.3` to `4.4.3`, every Windows build on the image of its snapshot hit, except four:

- Both targets of a [build on Nuitka `4.3.5`](https://github.com/kdeldycke/repomatic/actions/runs/44095979357) hit none of the 368 files of a `4.3.4` snapshot. Not every Nuitka release does this: a [build on `4.3.4`](https://github.com/kdeldycke/repomatic/actions/runs/43179168954) hit 338 of the 368 files of a `4.3.3` snapshot.
- Both targets of a [build on CPython `3.14.9`](https://github.com/kdeldycke/repomatic/actions/runs/41402147989) hit none of the 370 files of a `3.14.8` snapshot.

To inspect a cache, the compile job logs Nuitka's own hit/miss summary (`Cached C files (using ccache) with result …` on Linux, `Compiled … C files using clcache with … cache hits` on Windows) plus a per-subdirectory size report. To reset one, delete its entries: `gh cache list --key nuitka-` then `gh cache delete {key}`; the next build re-seeds it.

## Supply-chain posture

The compile job resolves every input through a pinned, cooldown-gated channel: the CLI and its dependencies from the hash-pinned `uv.lock` under the workflow-wide `UV_EXCLUDE_NEWER`, Nuitka itself as an exact registry pin walked forward under `minimum-release-age`, actions as SHA pins, and the Linux ccache from EPEL, a GPG-verified distro archive that the cooldown doctrine deliberately leaves to the distro's own staging.

The compile cache is the one input no cooldown concept covers, and it gets a structural control instead. GitHub scopes cache writes by ref, so fork pull requests can never write entries the engine restores; the residual writer set is code already running in main-ref workflows, which is why every action there is SHA-pinned and cooled. Against the remaining sliver (a cache entry is a tar archive extracted into the workspace, and a poisoned compiler object would flow silently into a signed, published, immutable binary), **release commits neither restore nor save the cache**: every published artifact compiles from source on a fresh VM, and cache contents can influence only throwaway canary and weekly builds. macOS additionally runs with ccache disabled, removing the one unchecksummed download (Nuitka's `ccache-4.2.1.zip` from nuitka.net, fetched with no hash at the call site, [Nuitka#3997](https://github.com/Nuitka/Nuitka/issues/3997)) from the pipeline.

Detection layers back the prevention: artifact attestation binds every binary to the exact run that built it, `verify-binary` checks architecture and OS floors, the self-test executes the binary, and every release is submitted to VirusTotal. None of these would catch a competent backdoor on their own; the cold-release rule is what keeps them from having to.

## Link-time optimization

Nuitka's `--lto=auto` (the default, and what repomatic runs) disables LTO outright above 250 compiled modules, and these builds sit far past that threshold, so no LTO runs and no flag is set in `[tool.nuitka]`. Forcing `--lto=yes` would slow every build for a marginal runtime gain on a CLI whose cost is cold-start, and on MSVC it would compile objects with `/GL`, which no object cache can store. Leave it alone.

## Upstream workarounds

Two Nuitka issues shape the integration; each workaround names its ticket and lives next to the code it patches:

- [Nuitka#3909](https://github.com/Nuitka/Nuitka/issues/3909): since `4.2` Nuitka reads `[tool.nuitka]`, but only under `--project`, a mode that takes its entry points from the project configuration and refuses `--main-entry-point`. repomatic compiles one entry point per job and names it on the command line, so the [tool runner](tool-runner.md#nuitka) keeps translating the section into CLI flags at build time. Two upstream defects block the swap even for a project willing to leave its entry points to that mode: `--project` needs `uv_build` inside Nuitka's own environment ([Nuitka#3967](https://github.com/Nuitka/Nuitka/issues/3967)), and warns on four standard `[tool.uv]` keys ([Nuitka#3968](https://github.com/Nuitka/Nuitka/issues/3968)). `4.4` closed the second report, but silences only `index`, `managed` and `sources`: the four keys still warn. The first report is closed too, but its fix, due in `4.5`, only makes the error message clearer: Nuitka still does not install `uv_build` itself.
- [Nuitka#3997](https://github.com/Nuitka/Nuitka/issues/3997): `getCachedDownload()` fetches and executes build tools (ccache, winlibs MinGW64, `depends.exe`, `appimagetool`, NSIS) with no integrity check, trusting TLS alone. repomatic's exposure is the macOS ccache auto-download; `--disable-cache=ccache` (unconditional on macOS, see [supply-chain posture](#supply-chain-posture)) is what keeps that unverified binary out of the pipeline until Nuitka pins a digest at the call site.

Nuitka `4.3` fixed five other reports, and repomatic dropped the workaround for each. Nuitka `4.3.1` fixed [Nuitka#4087](https://github.com/Nuitka/Nuitka/issues/4087), which needed none. Nuitka `4.3.3` fixed [Nuitka#4136](https://github.com/Nuitka/Nuitka/issues/4136), and repomatic dropped the plugin that guarded the `--main-entry-point` launcher. Nuitka `4.4` fixed [Nuitka#3996](https://github.com/Nuitka/Nuitka/issues/3996), and repomatic dropped the install of Nuitka into the project virtualenv and the `ccache.conf` it wrote. [](upstream.md#upstreamed-from-repomatic) lists them.

Neither shim has a deadline. [Nuitka#3909](https://github.com/Nuitka/Nuitka/issues/3909) shipped in `4.2` and retired nothing, because the fix reaches `--project` builds only. For [Nuitka#3997](https://github.com/Nuitka/Nuitka/issues/3997), Nuitka `develop` now checks each pinned download against a SHA256 digest it ships, the macOS ccache archive included. The check is due in `4.5`.

```{todo}
When the Nuitka pin reaches `4.5`, decide whether macOS keeps `--disable-cache=ccache`. The ccache download is then verified, but it is still an x86-64 build, which runs under Rosetta on arm64, and the macOS targets build only on the weekly run, a dispatch or a release. Then rewrite the reasons here, in [](nuitka.md#supply-chain-posture), in the macOS paragraph of [](nuitka.md#compile-caching), in {attr}`~repomatic.release.binary.BuildTarget.nuitka_flags` and in the `Nuitka#3997` entry of [](upstream.md#nuitka-binary-builds).
```

## Troubleshooting

- **A build fails outright**: the job uploads Nuitka's `nuitka-crash-report.xml` as a run artifact before the failure gate trips.
- **`verify-binary` fails**: a toolchain, runner-image or container update raised the binary's actual glibc or macOS floor above the declared one. That gate exists precisely to stop the floor from drifting silently; fix the environment rather than the declaration.
- **A command fails in the binary alone, on a data file the package ships**: a binary holds only the data files `[tool.nuitka]` names, and the build passes without them. `include-data-dir` also leaves out each file Nuitka reads as code, like a `.py` script: name those in an `include-data-files` entry. The build log reports the data files of each entry.
- **A release shipped without some binaries**: expected behavior, not an incident. Publishing is deliberately not held hostage by a failing build cell, and immutable releases make the gap permanent for that version; the next release carries the missing target. See the [release workflow documentation](workflows.md#publish-release-publish-release).
- **A cache behaves suspiciously**: caches self-invalidate on compiler and source changes and auto-reset past 2 GiB, so poisoning is unlikely; deleting the target's `nuitka-*` cache entries forces a clean rebuild.
