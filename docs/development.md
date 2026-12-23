# Development

**In short:** set up Python 3.13, run three checks, and read the code layout.

## Contents

[Set up](#set-up) · [Checks](#run-the-checks) · [Code](#code-layout) · [Tests](#what-the-tests-cover) · [Dependencies](#dependencies) · [Build](#build-the-image-locally)

| Working on | Start with |
|---|---|
| Documentation | `python3 scripts/check_docs.py` at the repository root |
| Service code | [Python setup](#set-up) and [uploader rules](../uploader/AGENTS.md) |
| Automation | [Workflow map](../.github/workflows/README.md) and [release guide](releasing.md) |

## Set up

You need Python 3.13. Work from the `uploader/` directory:

```bash
cd uploader
python3 -m venv .venv
.venv/bin/pip install --require-hashes -r requirements-dev.txt
.venv/bin/pip install --no-deps -e .
```

This is what CI does: every tool comes from the hash-locked `requirements-dev.txt`. For a quick
local setup, `pip install -e ".[dev]"` also works but resolves unlocked versions.

## Run the checks

CI runs these three commands in `uploader/`. Run them before you open a pull request:

```bash
.venv/bin/ruff check . ../scripts
.venv/bin/mypy
.venv/bin/pytest -q
```

`ruff` also checks the [repository scripts](../scripts/README.md). CI collects coverage for Codecov and SonarCloud.

## Code layout

Use the [module map](../uploader/README.md#layout) to find the code for each stage.
The tests live in [uploader/tests](../uploader/tests). Release notes come from
[format_release_notes.py](../scripts/README.md#format_release_notespy).

## What the tests cover

Unit tests use a simulated Synology API. Separate CI checks exercise the scanner on an isolated network. Unit tests cover the following cases.

- file stabilization, including that the settle time is real elapsed time, independent of
  the polling rate
- conflict and duplicate handling
- retry backoff and the escalation to "permanent failure" logging
- the source file being kept after a failure and removed only after a confirmed upload,
  or kept and cleaned up after `LOCAL_RETENTION_HOURS` when `DELETE_AFTER_UPLOAD=false`
- crash and restart safety, including reconciliation against a remote listing
- parsing of several plausible API response shapes
- secret handling: never logged, redacted from network-error messages, `_FILE`-based
  secrets
- a broken or unreadable file never crashing the worker loop
- the release-notes script

## Dependencies

Runtime dependencies are hash-locked. How to change the lock, and how the dependency
checks work, is described in [maintenance.md](maintenance.md#python-dependencies).

## Build the image locally

```bash
docker build -t scanner-drive-bridge-uploader:local ./uploader
```

Run this from the repository root. Set the uploader image in a test copy of Compose
to `scanner-drive-bridge-uploader:local`. Keep the published tag for the release image.

---

[All guides](README.md) · [Back to top](#development)
