# scripts

**In short:** helper scripts for the repository itself, not part of the service or the image.

## Local commands

| Task | Script |
|---|---|
| Check Markdown, anchors and documented settings | [check_docs.py](#check_docspy) |
| Preview a release from the changelog | [format_release_notes.py](#format_release_notespy) |
| Understand the PR documentation check | [check_pr_docs_impact.py](#check_pr_docs_impactpy) |

## Isolated CI checks

| Test | What it verifies |
|---|---|
| [Packaged receiver](check_packaged_receiver.sh) and [Python harness](check_packaged_receiver.py) | Both SMB ports and simulated Drive uploads in the non-root image |
| [Compose startup](check_compose_receiver.sh) | Fresh and upgraded volumes before and after restart. Checks scanner access, rejection of a second client and closed SMB ports on the Drive network. Drive stays offline. |
| [Connection check](check_packaged_connection.py) | Installed command with mocked Drive, including verified cleanup task and final listing |
| [SMB client](check_smbclient.py) | Binary uploads on loopback with a NetBIOS session adapter |

See the [workflow jobs](../.github/workflows/README.md#the-jobs-in-ciyml) for the execution order.

## format_release_notes.py

```bash
python3 scripts/format_release_notes.py 1.0.0 > release-notes.md
```

- Takes a plain `X.Y.Z` version. Anything else is rejected.
- Reads the `## [X.Y.Z] - YYYY-MM-DD` section of `CHANGELOG.md`, adds an icon to each
  subsection heading, and appends the image name and useful links.
- Fails if the CHANGELOG has no section for that version, so a release cannot be created
  from an empty entry.

Tests are in `uploader/tests/test_release_notes.py`, and they run against the real
CHANGELOG headings. Lint covers this folder: `ruff check . ../scripts` from `uploader/`.

## check_docs.py

```bash
python3 scripts/check_docs.py
```

Prints every problem and exits 1. It is also a test, so a documentation drift fails the required
`Unit tests` check. It does not render Mermaid; it only checks that each block starts with a
diagram type.

## check_pr_docs_impact.py

Follows the playbook's rule: the PR description selects exactly one of `Docs updated` or
`No doc update needed: <reason>`, and the choice must agree with the diff. Documentation paths
are `docs/`, `.env.example`, and any `README.md`, `AGENTS.md`, `CLAUDE.md`, `SECURITY.md` or
`CONTRIBUTING.md`. Dependabot PRs are exempt (matched by author, not by branch name). The
description reaches the script through the event file, never through a workflow expression.
