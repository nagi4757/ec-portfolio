#!/usr/bin/env bash
# AST guard mutations; each must be killed by the unchanged fixture suite.
# With no argument every mutant runs here; with --shard I/N --report FILE only
# the shard's part runs and cold-standby-plan-gate.shards.py checks the reports.
set -euo pipefail
readonly SCRIPT_DIRECTORY="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
exec python3 -I -B "$SCRIPT_DIRECTORY/cold-standby-plan-test.py" --mutation "$@"
