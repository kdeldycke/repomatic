---
title: Sync repomatic-managed files
docs: https://repomatic.net/workflows#sync-repomatic-sync-repomatic
footer: false
labels: [🤖 ci]
---

## ⚙️ Configuration

Relevant [`[tool.repomatic]`](https://repomatic.net/configuration) options:

- [`awesome-template.sync`](https://repomatic.net/configuration#awesome-template-sync)
- [`debug.sync`](https://repomatic.net/configuration#debug-sync)
- [`exclude`](https://repomatic.net/configuration#exclude)
- [`include`](https://repomatic.net/configuration#include)
- [`lint-repo.declined`](https://repomatic.net/configuration#lint-repo-declined)
- [`minimum-release-age`](https://repomatic.net/configuration#minimum-release-age)
- [`notification.unsubscribe`](https://repomatic.net/configuration#notification-unsubscribe)
- [`skills.location`](https://repomatic.net/configuration#skills-location)
- [`subagents.location`](https://repomatic.net/configuration#subagents-location)
- [`upstream-pin.sync`](https://repomatic.net/configuration#upstream-pin-sync)
- [`workflow.extend-paths`](https://repomatic.net/configuration#workflow-extend-paths)
- [`workflow.extra-paths`](https://repomatic.net/configuration#workflow-extra-paths)
- [`workflow.ignore-paths`](https://repomatic.net/configuration#workflow-ignore-paths)
- [`workflow.paths`](https://repomatic.net/configuration#workflow-paths)
- [`workflow.source-paths`](https://repomatic.net/configuration#workflow-source-paths)
- [`workflow.sync`](https://repomatic.net/configuration#workflow-sync)

> [!TIP]
> After adopting a newer `repomatic` release, run [`/repomatic-upgrade`](https://repomatic.net/agent-skills) in a fresh session to apply what it lets this repository adopt, reuse or drop, then audit its drift from the new tag.
