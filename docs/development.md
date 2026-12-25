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

| Test layer | What it proves |
|---|---|
| Unit tests | Wire validation, authentication, quotas, staging, recovery, deduplication and mocked Drive failures. No network. |
| Independent SMB client | NT1 transfers on both TCP ports. |
| Packaged receiver | Native authentication, non-root runtime, payload identity and graceful shutdown. Mock Drive. |
| Compose rehearsal | Fresh and restored volumes, IP handoff and listener isolation. |
| Physical acceptance | Real scanner, valid PDF, real Drive delivery and digest comparison. |

Run isolated packaged checks from the repository root on a Linux Docker host with `smbclient` installed:

```bash
docker build --target receiver -t scanner-drive-bridge-receiver:ci ./uploader
bash scripts/check_packaged_receiver.sh --authenticated
```

The [scripts index](../scripts/README.md) explains the remaining checks.
A simulated response is not a captured NAS fixture.

## Dependencies

Runtime dependencies are hash-locked. How to change the lock, and how the dependency
checks work, is described in [maintenance.md](maintenance.md#python-dependencies).

## Build the image locally

```bash
docker build -t scanner-drive-bridge-receiver:local ./uploader
```

Run this from the repository root. For a local Compose test, override the published image with this local tag and set `pull_policy: never`. Build `--target uploader` only for isolated uploader tests.

---

[All guides](README.md) · [Back to top](#development)
