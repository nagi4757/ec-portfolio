#!/usr/bin/env bash

set -euo pipefail

# Decides whether this CI run mutates the cold standby plan gate, which is
# what makes its offline tests slow. One output goes to GITHUB_OUTPUT:
#
#   mutation  skip  every changed path is application or documentation source
#                   (app_only below); the gate's own suite still runs.
#             run   anything else.
#
# The gate and its suite read only infra/terraform/demo, so a change outside it
# cannot change what they check. The list below is still a short allowlist,
# not "everything but infra/": a path it does not name runs every mutant.
#
# The change is read exactly or not at all:
#   pull_request  the checked-out merge commit (refs/pull/N/merge) against its
#                 first parent, the base branch it was merged onto;
#   push          the pushed commit against github.event.before, which has to
#                 be a commit in the checkout and an ancestor of it (the zero
#                 SHA of a new branch is not);
#   anything else (schedule, workflow_dispatch, ...) runs every mutant.
# A rename counts as its old and its new path, a deletion as its path. No
# comparison, an empty change or a git failure runs every mutant.

log() {
    printf '[plan-gate-scope] %s\n' "$*"
}

fail() {
    printf '[plan-gate-scope] ERROR: %s\n' "$*" >&2
    exit 1
}

decide() {
    printf 'mutation=%s\n' "$1" >>"$GITHUB_OUTPUT"
    log "mutation=$1: $2"
    exit 0
}

# Application and documentation source, and the root files only the
# applications read. git quotes a path with special characters, so such a path
# never matches.
app_only() {
    case "$1" in
        apps/* | packages/* | docs/*) return 0 ;;
        README.md | package.json | package-lock.json | tsconfig.base.json) return 0 ;;
        docker-compose.yml | docker-compose.backend.yml) return 0 ;;
    esac
    return 1
}

# Prints the commit the change of this run is measured from, or nothing when it
# cannot be told exactly.
comparison_base() {
    local commit_and_parents
    local merged_onto

    case "${EVENT_NAME-}" in
        pull_request)
            commit_and_parents="$(git rev-list --parents -n 1 HEAD 2>/dev/null)" || return 0
            # Exactly two parents: the base branch tip, then the pull request head.
            [[ "$commit_and_parents" =~ ^[0-9a-f]{40}\ ([0-9a-f]{40})\ [0-9a-f]{40}$ ]] || return 0
            merged_onto="${BASH_REMATCH[1]}"
            printf '%s' "$merged_onto"
            ;;
        push)
            [[ "${PUSH_BEFORE-}" =~ ^[0-9a-f]{40}$ ]] || return 0
            git merge-base --is-ancestor "$PUSH_BEFORE" HEAD 2>/dev/null || return 0
            printf '%s' "$PUSH_BEFORE"
            ;;
    esac
}

main() {
    local base
    local changed
    local path
    local count=0

    (( $# == 0 )) || fail "Usage: cold-standby-plan-gate.scope.sh"
    [[ -n "${GITHUB_OUTPUT-}" && -f "$GITHUB_OUTPUT" && -w "$GITHUB_OUTPUT" ]] || fail "GITHUB_OUTPUT is not a writable file."

    base="$(comparison_base)"
    [[ -n "$base" ]] || decide run "no exact comparison for event '${EVENT_NAME-}'"
    changed="$(git -c core.quotePath=false diff --no-renames --name-only "$base" HEAD)" ||
        decide run "git diff $base HEAD failed"
    while IFS= read -r path; do
        [[ -n "$path" ]] || continue
        count=$((count + 1))
        app_only "$path" || decide run "$path is not application or documentation source"
    done <<<"$changed"
    (( count > 0 )) || decide run "no changed path against $base"
    decide skip "$count changed paths against $base, all application or documentation source"
}

main "$@"
