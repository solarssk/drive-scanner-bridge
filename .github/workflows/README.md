# Workflows

**In short:** what each workflow does, when it runs, and whether it can block a merge.
Release steps are in [docs/releasing.md](../../docs/releasing.md). Rules for changing
workflows are in [AGENTS.md](../AGENTS.md).

## Overview

Three checks block a merge. See [required checks](../../docs/maintenance.md#required-status-checks)
before changing job names.

| When | Workflow | Result |
|---|---|---|
| PR, main or manual | [CI](ci.yml) | [Build, tests and reports](#the-jobs-in-ciyml) |
| PR or description edit | [Docs impact](docs-impact.yml) | Compare declaration with changed files |
| PR or main | [Verify standard](verify-standard.yml) | Check the playbook tier |
| Push, PR or Monday 06:30 UTC | [CodeQL](codeql.yml) | Analyze Python and workflows |
| Image inputs change, release or manual run | [Publish image](release-image.yml) | Dry run on PRs. Build, scan and produce an SBOM per platform. |
| Main or manual from main | [Release](release.yml) | Tag, notes, image and milestone |
| Monday 06:00 UTC or manual | [Weekly scan](weekly-image-scan.yml) | Check the published image |
| Main, protection change or Wednesday 04:00 UTC | [Scorecard](scorecard.yml) | Publish the repository score |

Dependabot is configured in [`../dependabot.yml`](../dependabot.yml): pip, github-actions
and docker, weekly and grouped.

## How they connect

```mermaid
flowchart TD
    PR["Pull request"] --> CI["ci.yml"]
    PR --> CQ["codeql.yml"]
    PR -. "image inputs changed" .-> DRY["release-image.yml<br/>dry run"]
    CI --> G{"3 required<br/>checks green?"}
    G -- "yes" --> MAIN["main"]
    MAIN --> REL["release.yml"]
    REL -. "version moved" .-> PUB["release-image.yml<br/>publish"]
    MON["Mondays"] --> WK["weekly-image-scan.yml"]
    MON --> CQ
```

## The jobs in `ci.yml`

| Job (check name) | What it does |
|---|---|
| `smbclient` (`Scanner interoperability`) | Checks both scanner transports on loopback with Samba, synthetic admission and a NetBIOS handshake adapter |
| `test` (`Unit tests`) | Installs the hash-locked dev tools, then ruff, mypy, pytest with coverage, `pip-audit`, and a lock-consistency check |
| `sonar` (`Sonar`) | Checks token presence, runs SonarQube Cloud and waits for the quality gate. |
| `codecov` (`Codecov`) | Uploads coverage and test results independently. Either upload can fail the job. |
| `build-image` (`Build uploader image`) | Builds uploader and receiver images. Tests fresh startup, restored volumes, IP handoff, rejected logins and authenticated transfers on both ports. Trivy blocks fixable CRITICAL findings in either image. |
| `compose-lint` (`Validate docker-compose.yml`) | Renders both layouts and checks both single-service configurations |
| `lint-workflows` (`Lint workflows (actionlint, zizmor)`) | `actionlint` for correctness (with `shellcheck`), `zizmor` for safety. Both are pinned; `actionlint` is checksum-verified. |
| `secret-scan` (`Secret scan (gitleaks)`) | `gitleaks`, scoped to the commits the run introduces, checksum-verified |
