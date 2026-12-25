#!/usr/bin/env bash

set -euo pipefail

# Decides whether this CI run mutates the cold standby plan gate, which is
# what makes its offline tests slow. One output goes to GITHUB_OUTPUT:
#
#   mutation  skip  every changed path is known not to be read by the gate
#                   or its suite (independent below); the suite still runs.
#             run   anything else.
#
# Every changed path falls in one of three classes, checked in this order:
#
#   gate         a file the gate, its exporter or its suite reads, or the
#                workflow that runs them: runs every mutant.
#   independent  a path none of them reads: application and documentation
#                source, the Access root, the host runtime, and the Demo
#                Terraform files and scripts reviewed one by one below.
#   unknown      anything else, a new Demo file or a new kind of path
#                included: runs every mutant.
#
# The gate list is the exporter's and the gate's reads; the scope test fails
# when either of them names a Demo file this list does not hold.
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

readonly DEMO_DIRECTORY="infra/terraform/demo"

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

# The Demo root files the exporter renders or the gate reads.
gate_terraform_file() {
    case "$1" in
        api_release.tf | api_storage.tf | runtime_orchestration.tf | runtime_iam.tf | runtime_documents.tf) return 0 ;;
        scheduler.tf | alerts.tf | compute_spot.tf | locals.tf | ecs_application.tf) return 0 ;;
        ecs_measurement.tf) return 0 ;;
    esac
    return 1
}

# The Demo files, relative to the Demo directory, that the gate, its exporter
# and its suite do not read, reviewed one by one. A Demo file named neither here
# nor in the gate lists, a new one included, is unknown.
independent_demo_file() {
    case "$1" in
        cloudfront.tf | compute.tf | database.tf | deployment_state.tf | ecr.tf | ecs.tf) return 0 ;;
        frontend.tf | github_actions_backend_deploy.tf) return 0 ;;
        github_actions_frontend_deploy.tf | iam.tf | iam_ecs_measurement.tf | iam_ecs_spot.tf) return 0 ;;
        network.tf | origin.tf | origin_tls_backup.tf | outputs.tf | parameters.tf | providers.tf) return 0 ;;
        runtime_artifacts.tf | runtime_parameters.tf | security.tf | variables.tf | versions.tf) return 0 ;;
        scripts/measurement-plan-gate.sh | scripts/measurement-plan-gate.test.sh) return 0 ;;
        scripts/api-release.mutation.mjs | scripts/api-release.test.mjs) return 0 ;;
        scripts/runtime-asl-build.py | scripts/runtime-asl.mutation.mjs | scripts/runtime-asl.test.mjs) return 0 ;;
        scripts/runtime-iam.test.py | scripts/runtime-schedule.test.py) return 0 ;;
        scripts/ssm/ssm_documents.py | scripts/ssm/ssm_runtime.py | scripts/ssm/ssm_test.py) return 0 ;;
        scripts/vendor/JSONATA-LICENSE | scripts/vendor/JSONATA-SOURCE.json | scripts/vendor/jsonata.min.js) return 0 ;;
    esac
    return 1
}

# Prints gate, independent or unknown for one repository path. git quotes a
# path with special characters, so such a path is unknown.
classify() {
    local path="$1"
    local demo_path

    if [[ "$path" == "$DEMO_DIRECTORY"/* ]]; then
        demo_path="${path#"$DEMO_DIRECTORY"/}"
        case "$demo_path" in
            state-machines/* | ssm-documents/* | scripts/cold-standby-plan-* | scripts/fixtures/*)
                printf 'gate'
                return 0
                ;;
            # The Spot loader: origin-bundle-rollback compares it with the approved one.
            templates/ecs-spot-user-data.sh.tftpl)
                printf 'gate'
                return 0
                ;;
            # The Cognito source contract the gate's cognito mode imports. It
            # reads cognito.tf, wherever it names it, and every .tf file of the
            # root; those reads decide only whether the real source passes,
            # which the suite checks on every run, never what a mutant does.
            scripts/cognito.test.py)
                printf 'gate'
                return 0
                ;;
        esac
        if [[ "$demo_path" != */* ]] && gate_terraform_file "$demo_path"; then
            printf 'gate'
            return 0
        fi
        if independent_demo_file "$demo_path"; then
            printf 'independent'
            return 0
        fi
    fi
    if [[ "$path" == .github/workflows/ci.yml ]]; then
        printf 'gate'
        return 0
    fi

    case "$path" in
        apps/* | packages/* | docs/* | README.md | package.json | package-lock.json | tsconfig.base.json | \
            docker-compose.yml | docker-compose.backend.yml | infra/terraform/access/* | infra/runtime/* | *.md)
            printf 'independent'
            return 0
            ;;
    esac
    printf 'unknown'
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
    local class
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
        class="$(classify "$path")"
        [[ "$class" == independent ]] || decide run "$path is a $class path"
    done <<<"$changed"
    (( count > 0 )) || decide run "no changed path against $base"
    decide skip "$count changed paths against $base, none read by the plan gate"
}

# The scope test sources this file for classify; CI runs it.
if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
    main "$@"
fi
