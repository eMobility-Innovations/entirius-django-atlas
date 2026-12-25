#!/usr/bin/env bash
# The suite gate: the command REPO-CONTRACT.toml [tests] names and the gate runner executes.
# The suite owns its datastore: each run gets its own database name, so two concurrent runs
# on one runner never share (pytest-django creates test_<name> and drops it at the end).
set -euo pipefail
cd "$(dirname "$0")"
role="entirius_atlas_test"
db="eda_atlas_$(date +%s)_$$"
: "${DATABASE_URL:=postgresql://${role}:${role}@127.0.0.1:5432/${db}}"
export DATABASE_URL
# Explicit extras, never --all-extras: django-lookup must stay ABSENT, because the suite
# covers atlas's lookup-less configuration (test_import_service, test_link_to_realproduct).
uv sync --frozen --quiet --extra dev --extra test --extra qms
echo '== ruff check'
uv run --no-sync ruff check .
echo '== ruff format --check'
uv run --no-sync ruff format --check .
echo '== insert-license'
uv run --no-sync pre-commit run insert-license --all-files --show-diff-on-failure
echo '== pytest'
uv run --no-sync pytest -q
