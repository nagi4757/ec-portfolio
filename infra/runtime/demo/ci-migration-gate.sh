#!/usr/bin/env bash

set -euo pipefail

# Judge the Flyway migrations of a pull request before it is merged.
#
#   ci-migration-rule.py    would the release run by itself, or stop for a person?
#                           A stop is shown, and does not block the merge.
#   ci-migration-compat.py  does the API in service keep working on the new
#                           schema? If not, no rollback is possible, and the
#                           check fails.
#
# Both compare with the commit of the last release, not with main: main can hold
# migrations that were merged and not released yet. A pull request reads that
# commit from GitHub's deployment records, without any access to AWS. The
# release itself compares with what is really in service.
#
# A pull request that brings no migration, no Flyway setting and no change of
# these checks ends here within a second.

readonly SCRIPT_DIRECTORY="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
readonly RULE="$SCRIPT_DIRECTORY/ci-migration-rule.py"
readonly COMPAT="$SCRIPT_DIRECTORY/ci-migration-compat.py"
readonly DEPLOYMENTS='
  query($owner: String!, $name: String!) {
    repository(owner: $owner, name: $name) {
      deployments(environments: ["demo-backend"], first: 100, orderBy: {field: CREATED_AT, direction: DESC}) {
        nodes { commitOid ref { name } statuses(first: 30) { nodes { state } } }
      }
    }
  }'

fail() {
    printf '[migration-gate] ERROR: %s\n' "$*" >&2
    exit 1
}

# The commit of the last demo-backend deployment from main that succeeded.
released_commit() {
    gh api graphql -f owner="${GITHUB_REPOSITORY%%/*}" -f name="${GITHUB_REPOSITORY#*/}" -f query="$DEPLOYMENTS" --jq '
        [.data.repository.deployments.nodes[]
         | select(.ref.name == "main" and any(.statuses.nodes[]; .state == "SUCCESS")) | .commitOid][0] // ""'
}

# The verdict between two commits: none, automatic or stop.
verdict() {
    sed -n 's/^migration=//p' "$1"
}

work_directory="$(mktemp -d)"
trap 'rm -rf -- "$work_directory"' EXIT

cd "$(git rev-parse --show-toplevel)"
git rev-parse --verify --quiet 'HEAD^2^{commit}' >/dev/null ||
    fail "HEAD is not a pull request's merge commit with its parents."

: >"$work_directory/own"
GITHUB_ACTIONS=false GITHUB_STEP_SUMMARY='' GITHUB_OUTPUT="$work_directory/own" "$RULE" HEAD^1 HEAD >"$work_directory/log" ||
    fail "The migrations could not be judged."
if [[ "$(verdict "$work_directory/own")" == "none" ]] &&
    git diff --quiet HEAD^1 HEAD -- "$SCRIPT_DIRECTORY"/ci-migration-{gate.sh,rule.py,compat.py}; then
    printf '[migration-gate] No migration, Flyway setting or migration check changed.\n'
    exit 0
fi

[[ "${GITHUB_REPOSITORY-}" =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$ ]] || fail "GITHUB_REPOSITORY is not owner/name."
released="$(released_commit)" || fail "Unable to read the demo-backend deployments."
[[ "$released" =~ ^[0-9a-f]{40}$ ]] || fail "None of the last 100 demo-backend deployments succeeded: no released commit to compare with."
git cat-file -e "${released}^{commit}" 2>/dev/null || git fetch --quiet --depth=1 origin "$released" ||
    fail "Unable to fetch the released commit $released."
printf '[migration-gate] released: %s\n' "$released"

: >"$work_directory/release"
GITHUB_OUTPUT="$work_directory/release" "$RULE" "$released" HEAD
MIGRATION="$(verdict "$work_directory/release")" "$COMPAT" "$released" HEAD
