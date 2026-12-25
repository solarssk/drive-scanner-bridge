# Contributing to Drive Scanner Bridge

[Set up Python](docs/development.md#set-up) · [Run the checks](docs/development.md#run-the-checks) · [See the roadmap](docs/roadmap/README.md)

**In short:** choose an issue, run the checks and open a reviewable PR.

## Choose where to start

| Change | First step |
|---|---|
| Credentials, DSM login or SMB1 authentication | [Report privately](SECURITY.md#reporting-a-vulnerability). Keep sensitive details out of public issues and PRs. |
| Bug or feature | [Open an issue](https://github.com/solarssk/drive-scanner-bridge/issues/new/choose) with expected and observed behavior. |
| Documentation | Read the [writing guide](docs/AGENTS.md). Run `python3 scripts/check_docs.py` from the repository root. |
| Release | Follow the [release checklist](docs/releasing.md#prepare-a-release). |

## Prepare a pull request

1. Name the branch `<type>/<short-description>`. Use `fix`, `feature`, `maintenance`, `security`, `docs` or `release`.
2. Run the [local checks](docs/development.md#run-the-checks). Update the guide for any setting or behavior you change.
3. Fill in the [PR template](.github/pull_request_template.md). Select one documentation option.
4. Assign yourself, add a `type:` label and the current milestone. Add `security`, `ci` or `governance` where appropriate. Dependabot manages its own PRs.

## Review and merge

The owner merges after **Unit tests**, **Build uploader image** and
**Validate docker-compose.yml** pass. SonarCloud and Codecov report separately.
Check the candidate evidence before changing the version. This is a personal project maintained on a best-effort basis.

<details>
<summary>Why a fork or Dependabot run can skip reporting</summary>

`SONAR_TOKEN` and `CODECOV_TOKEN` live in Actions secrets. Forks and Dependabot
runs cannot read them. No additional Dependabot secrets are needed.

</details>

[Maintenance guide](docs/maintenance.md) · [Agent instructions](AGENTS.md)
