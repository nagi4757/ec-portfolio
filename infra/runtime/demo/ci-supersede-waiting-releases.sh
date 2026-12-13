#!/usr/bin/env bash

set -euo pipefail

# Cancel older main CI runs that only hold a protected release slot (#119).
#
# A job waiting for Environment approval keeps its concurrency slot
# (demo-backend-publish, demo-frontend-deploy) until it is approved, rejected,
# cancelled or times out after 30 days, and the protected jobs of newer runs
# queue behind it. Such an older run can no longer release anything:
#   - once main has moved, the first step of each protected job rejects the run
#     as stale, before any AWS credential is requested;
#   - the newer run's release scope covers its changes, because the baseline is
#     the last successful deployment, and a cancelled run does not move it.
#
# A run is cancelled only when all of the following hold:
#   - this run's commit is the current remote main head (a run that is itself
#     stale changes nothing);
#   - the other run is an unfinished push run on main for a strict ancestor of
#     this run's commit;
#   - it has a pending Environment approval;
#   - none of its protected jobs is running or has started a step. A running
#     Publish or frontend deployment is never cancelled. A completed one is
#     not affected by the cancellation.
# A read that fails stops the script before anything more is cancelled. A run
# that cannot be shown to meet every condition is kept and reported.
#
# A protected job approved between the reads and the cancellation fails its
# stale check first, so the cancellation can only stop a job that cannot
# release anything.
#
# The job runs when this run's protected jobs are about to queue, after the
# jobs they need. An older run that joined the queue before them is waiting by
# then, and is seen. One that joins the queue later queues behind this run's
# jobs and does not block them; the next main push judges it.

readonly RUN_SCAN_LIMIT=30
readonly WORKFLOW_FILE_NAME=ci.yml
readonly PUBLISH_JOB="Publish Demo API image"
readonly DEPLOY_JOB="Deploy Store and Admin frontends"

log() {
    printf '[supersede-waiting] %s\n' "$*"
}

fail() {
    printf '[supersede-waiting] ERROR: %s\n' "$*" >&2
    exit 1
}

require_environment() {
    local variable_name="$1"
    [[ -n "${!variable_name-}" ]] || fail "Required environment variable is missing: $variable_name"
}

summary() {
    [[ -n "${GITHUB_STEP_SUMMARY-}" ]] || return 0
    printf '%s\n' "$*" >>"$GITHUB_STEP_SUMMARY"
}

# keep <run id> <head sha> <reason>
keep() {
    log "Keeping run $1 ($2): $3"
    summary "| $1 | \`${2:0:7}\` | kept | $3 |"
}

# protected_jobs_idle <run id>: succeeds when no protected job of the run is
# running or has started a step. Exits on a failed or malformed read.
protected_jobs_idle() {
    local run_id="$1" listing status steps name

    listing="$(gh api "repos/$GITHUB_REPOSITORY/actions/runs/$run_id/jobs?per_page=100" \
        --jq '.jobs | if type != "array" then error("invalid jobs") else .[] end
              | select(.name == "'"$PUBLISH_JOB"'" or .name == "'"$DEPLOY_JOB"'")
              | "\(.status) \(.steps // [] | length) \(.name)"')" ||
        fail "Unable to read the jobs of run $run_id."
    while read -r status steps name; do
        [[ -n "$status" ]] || continue
        [[ "$steps" =~ ^[0-9]+$ ]] || fail "Unexpected job record in run $run_id: $status $steps $name"
        case "$status" in
            completed) ;;
            queued | waiting | pending | requested)
                (( steps == 0 )) || return 1
                ;;
            *) return 1 ;;
        esac
    done <<<"$listing"
    return 0
}

main() {
    local remote_head listing run_id head_sha status pending ancestor_status
    local cancelled=0 kept=0

    require_environment GITHUB_REPOSITORY
    require_environment GITHUB_RUN_ID
    require_environment RELEASE_SHA
    [[ "$RELEASE_SHA" =~ ^[0-9a-f]{40}$ ]] || fail "RELEASE_SHA is not a full commit SHA."
    [[ "$GITHUB_RUN_ID" =~ ^[0-9]+$ ]] || fail "GITHUB_RUN_ID is not a run ID."

    remote_head="$(git ls-remote origin refs/heads/main | awk '{ print $1 }')" ||
        fail "Unable to read the remote main head."
    [[ "$remote_head" =~ ^[0-9a-f]{40}$ ]] || fail "Unexpected remote main head: $remote_head"
    if [[ "$remote_head" != "$RELEASE_SHA" ]]; then
        log "This run ($RELEASE_SHA) is not the main head ($remote_head); nothing is cancelled."
        return 0
    fi

    listing="$(gh api "repos/$GITHUB_REPOSITORY/actions/workflows/$WORKFLOW_FILE_NAME/runs?branch=main&event=push&per_page=$RUN_SCAN_LIMIT" \
        --jq '.workflow_runs | if type != "array" then error("invalid runs") else .[] end
              | select(.status != "completed") | "\(.id) \(.head_sha) \(.status)"')" ||
        fail "Unable to list the main CI runs."

    summary "### Superseded release runs"
    summary ""
    summary "| Run | Commit | Result | Reason |"
    summary "| --- | --- | --- | --- |"

    while read -r run_id head_sha status; do
        [[ -n "$run_id" ]] || continue
        [[ "$run_id" =~ ^[0-9]+$ && "$head_sha" =~ ^[0-9a-f]{40}$ ]] ||
            fail "Unexpected run record: $run_id $head_sha $status"
        [[ "$run_id" != "$GITHUB_RUN_ID" && "$head_sha" != "$RELEASE_SHA" ]] || continue

        ancestor_status=0
        git merge-base --is-ancestor "$head_sha" "$RELEASE_SHA" 2>/dev/null || ancestor_status=$?
        if (( ancestor_status != 0 )); then
            keep "$run_id" "$head_sha" "not an ancestor of $RELEASE_SHA"
            kept=$((kept + 1))
            continue
        fi

        pending="$(gh api "repos/$GITHUB_REPOSITORY/actions/runs/$run_id/pending_deployments" \
            --jq 'if type != "array" then error("invalid pending deployments") else length end')" ||
            fail "Unable to read the pending approvals of run $run_id."
        [[ "$pending" =~ ^[0-9]+$ ]] || fail "Unexpected pending approval count for run $run_id: $pending"
        if (( pending == 0 )); then
            keep "$run_id" "$head_sha" "no pending Environment approval"
            kept=$((kept + 1))
            continue
        fi

        if ! protected_jobs_idle "$run_id"; then
            keep "$run_id" "$head_sha" "a protected job is running or has started"
            kept=$((kept + 1))
            continue
        fi

        gh api -X POST "repos/$GITHUB_REPOSITORY/actions/runs/$run_id/cancel" >/dev/null ||
            fail "Unable to cancel run $run_id."
        log "Cancelled run $run_id ($head_sha): superseded by $RELEASE_SHA while waiting for approval."
        summary "| $run_id | \`${head_sha:0:7}\` | cancelled | superseded while waiting for approval |"
        cancelled=$((cancelled + 1))
    done <<<"$listing"

    log "Done: $cancelled cancelled, $kept kept."
}

main "$@"
