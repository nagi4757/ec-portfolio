#!/usr/bin/env bash

# Tests for ci-supersede-waiting-releases.sh (#119).
#
# A real Git repository with a bare origin gives the script real ancestry and a
# real remote main head. The gh stub answers the reads from JSON shaped like the
# GitHub API responses, applies the script's own --jq expression with jq, and
# records every cancellation. No network call. Runs under bash 3.2 and bash 5.

set -euo pipefail

readonly SCRIPT_DIRECTORY="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
readonly SUPERSEDE_SCRIPT="$SCRIPT_DIRECTORY/ci-supersede-waiting-releases.sh"
readonly WORKFLOW_FILE="$SCRIPT_DIRECTORY/../../../.github/workflows/ci.yml"
readonly TEST_REPOSITORY="example/ec-portfolio"

work_directory=""

cleanup() {
    local exit_code=$?
    trap - EXIT
    if [[ -n "$work_directory" && "$work_directory" == /tmp/ec-portfolio-supersede-test.* ]]; then
        rm -rf -- "$work_directory"
    fi
    exit "$exit_code"
}

trap cleanup EXIT

fail() {
    printf '[ci-supersede-waiting-releases-test] FAIL: %s\n' "$*" >&2
    exit 1
}

assert_contains() {
    [[ "$1" == *"$2"* ]] || fail "$3 (expected to find: $2)"
}

assert_absent() {
    if [[ "$1" == *"$2"* ]]; then
        fail "$3 (unexpectedly found: $2)"
    fi
}

work_directory="$(mktemp -d /tmp/ec-portfolio-supersede-test.XXXXXX)"
fixtures="$work_directory/fixtures"
mkdir -p "$fixtures" "$work_directory/bin"

cat >"$work_directory/bin/gh" <<'MOCK'
#!/usr/bin/env bash
set -euo pipefail
[[ "${1-}" == api ]] || { printf 'unexpected gh call: %s\n' "$*" >&2; exit 2; }
shift
if [[ "${1-}" == -X ]]; then
    [[ "${2-}" == POST && "${3-}" =~ /actions/runs/([0-9]+)/cancel$ ]] ||
        { printf 'unexpected gh write: %s\n' "$*" >&2; exit 2; }
    printf '%s\n' "${BASH_REMATCH[1]}" >>"$CANCEL_LOG"
    [[ ! -e "$FIXTURES/cancel-fails" ]]
    exit
fi
path="$1"
[[ "${2-}" == --jq ]] || { printf 'expected --jq: %s\n' "$*" >&2; exit 2; }
expression="$3"
case "$path" in
    repos/*/actions/workflows/ci.yml/runs\?branch=main\&per_page=30) file=runs.json ;;
    repos/*/actions/runs/*/pending_deployments) id="${path#*/runs/}"; file="pending-${id%%/*}.json" ;;
    repos/*/actions/runs/*/jobs\?per_page=100) id="${path#*/runs/}"; file="jobs-${id%%/*}.json" ;;
    *) printf 'unexpected gh read: %s\n' "$path" >&2; exit 2 ;;
esac
printf '%s\n' "$file" >>"$READ_LOG"
[[ -f "$FIXTURES/$file" ]] || { printf 'HTTP 502 for %s\n' "$path" >&2; exit 1; }
jq -r "$expression" "$FIXTURES/$file"
MOCK
chmod +x "$work_directory/bin/gh"

# Repository: origin main is A -> B -> C (head); D is a side commit off A.
git init -q --bare "$work_directory/origin.git"
git clone -q "$work_directory/origin.git" "$work_directory/clone" 2>/dev/null
cd "$work_directory/clone"
git config user.email test@example.invalid
git config user.name test
commit() { git commit -q --allow-empty -m "$1"; git rev-parse HEAD; }
sha_a="$(commit A)"
git checkout -q -b side
sha_d="$(commit D)"
git checkout -q -
sha_b="$(commit B)"
sha_c="$(commit C)"
git push -q origin HEAD:refs/heads/main
readonly unknown_sha="0123456789abcdef0123456789abcdef01234567"

# run_record <id> <sha> <status> [event]
run_record() {
    printf '{"id": %s, "head_sha": "%s", "status": "%s", "event": "%s"}' "$1" "$2" "$3" "${4-push}"
}
# job <name> <status> <step count>
job() {
    local steps="[]"
    (( $3 == 0 )) || steps='[{"name": "Checkout", "status": "completed"}]'
    printf '{"name": "%s", "status": "%s", "steps": %s}' "$1" "$2" "$steps"
}
pending() { printf '[%s]\n' "$2" >"$fixtures/pending-$1.json"; }
# jobs <run id> <job>...: a complete job list, as GitHub returns it (total_count included).
jobs() { local id="$1"; shift; local IFS=,; printf '{"total_count": %s, "jobs": [%s]}\n' "$#" "$*" >"$fixtures/jobs-$id.json"; }

readonly ENVIRONMENT_RECORD='{"environment": {"name": "demo-backend"}}'
readonly RELEASE="Release Demo API"
readonly DEPLOY="Deploy Store and Admin frontends"

run_script() {
    : >"$work_directory/cancel.log"
    : >"$work_directory/read.log"
    : >"$work_directory/summary.md"
    status=0
    output="$(PATH="$work_directory/bin:$PATH" FIXTURES="$fixtures" \
        CANCEL_LOG="$work_directory/cancel.log" READ_LOG="$work_directory/read.log" \
        GITHUB_REPOSITORY="$TEST_REPOSITORY" GITHUB_RUN_ID="${CURRENT_RUN_ID:-900}" \
        RELEASE_SHA="${CURRENT_SHA:-$sha_c}" GITHUB_STEP_SUMMARY="$work_directory/summary.md" \
        "$SUPERSEDE_SCRIPT" 2>&1)" || status=$?
    cancelled="$(tr '\n' ' ' <"$work_directory/cancel.log")"
}

# --- 1. the main case and every reason to keep a run -------------------------

{
    printf '{"workflow_runs": ['
    run_record 900 "$sha_c" in_progress; printf ','   # this run
    run_record 101 "$sha_b" waiting; printf ','       # release waiting, no step: cancel
    run_record 102 "$sha_b" in_progress; printf ','   # release approved and running: keep
    run_record 103 "$sha_d" waiting; printf ','       # not an ancestor: keep
    run_record 104 "$sha_a" in_progress; printf ','   # no pending approval: keep
    run_record 105 "$sha_a" waiting; printf ','       # release done, frontend waiting: cancel
    run_record 106 "$unknown_sha" waiting; printf ',' # commit not in the checkout: keep
    run_record 107 "$sha_b" waiting; printf ','       # waiting job with a started step: keep
    run_record 109 "$sha_b" waiting workflow_dispatch; printf ','  # a release by hand, waiting: cancel
    run_record 110 "$sha_c" waiting workflow_dispatch; printf ','  # by hand for this commit: never read
    run_record 111 "$sha_b" waiting schedule; printf ','           # neither pushed nor by hand: never read
    run_record 108 "$sha_a" completed                 # finished: never read
    printf ']}\n'
} >"$fixtures/runs.json"
pending 101 "$ENVIRONMENT_RECORD"
jobs 101 "$(job "$RELEASE" waiting 0)" "$(job "$DEPLOY" pending 0)" '{"name": "Backend", "status": "completed", "steps": [{}]}'
pending 102 "$ENVIRONMENT_RECORD"
jobs 102 "$(job "$RELEASE" in_progress 3)" "$(job "$DEPLOY" pending 0)"
pending 103 "$ENVIRONMENT_RECORD"
pending 104 ""
pending 105 '{"environment": {"name": "demo-frontend"}}'
jobs 105 "$(job "$RELEASE" completed 9)" "$(job "$DEPLOY" waiting 0)"
pending 109 "$ENVIRONMENT_RECORD"
jobs 109 "$(job "$RELEASE" waiting 0)"
pending 107 "$ENVIRONMENT_RECORD"
jobs 107 "$(job "$RELEASE" waiting 1)"

run_script
(( status == 0 )) || fail "the main case failed: $output"
[[ "$cancelled" == "101 105 109 " ]] || fail "expected runs 101, 105 and 109 cancelled, got: '$cancelled'
$output"
assert_contains "$output" "Keeping run 102" "a running release must be kept"
assert_contains "$output" "Keeping run 103 ($sha_d): not an ancestor" "a run of a non-ancestor must be kept"
assert_contains "$output" "Keeping run 104 ($sha_a): no pending Environment approval" "a run without a pending approval must be kept"
assert_contains "$output" "Keeping run 106 ($unknown_sha): not an ancestor" "a run of an unknown commit must be kept"
assert_contains "$output" "Keeping run 107 ($sha_b): a protected job is running or has started" "a started protected job must be kept"
assert_contains "$output" "Done: 3 cancelled, 5 kept." "the totals"
assert_absent "$(cat "$work_directory/read.log")" "jobs-103" "a non-ancestor run's jobs are not read"
assert_absent "$(cat "$work_directory/read.log")" "pending-108" "a completed run is not read"
assert_absent "$(cat "$work_directory/read.log")" "pending-110" "a run by hand for this commit is not read"
assert_absent "$(cat "$work_directory/read.log")" "pending-111" "a scheduled run is not read"
assert_absent "$(cat "$work_directory/read.log")" "pending-900" "this run is not read"
assert_contains "$(cat "$work_directory/summary.md")" "| 101 | \`${sha_b:0:7}\` | cancelled |" "the job summary records the cancellation"
assert_contains "$(cat "$work_directory/summary.md")" "| 102 | \`${sha_b:0:7}\` | kept |" "the job summary records a kept run"

# --- 2. a run that is not the main head changes nothing ----------------------

CURRENT_SHA="$sha_b" run_script
(( status == 0 )) || fail "a stale run must exit 0: $output"
[[ -z "$cancelled" ]] || fail "a stale run cancelled: $cancelled"
[[ ! -s "$work_directory/read.log" ]] || fail "a stale run made GitHub reads: $(cat "$work_directory/read.log")"
assert_contains "$output" "is not the main head" "a stale run explains why it does nothing"

# --- 3. failed and malformed reads stop before any cancellation -------------

cp "$fixtures/runs.json" "$work_directory/runs.json.saved"
rm "$fixtures/runs.json"
run_script
(( status != 0 )) || fail "a failed run listing must fail"
[[ -z "$cancelled" ]] || fail "a failed run listing cancelled: $cancelled"
assert_contains "$output" "Unable to list the main CI runs." "the listing failure is reported"

printf '{"workflow_runs": {"id": 1}}\n' >"$fixtures/runs.json"
run_script
(( status != 0 )) || fail "a malformed run listing must fail"
[[ -z "$cancelled" ]] || fail "a malformed run listing cancelled: $cancelled"

printf '{"workflow_runs": [%s]}\n' "$(run_record 101 "${sha_b:0:12}" waiting)" >"$fixtures/runs.json"
run_script
(( status != 0 )) || fail "a short head SHA must fail"
assert_contains "$output" "Unexpected run record" "the malformed record is reported"

printf '{"workflow_runs": [%s]}\n' "$(run_record 101 "$sha_b" waiting)" >"$fixtures/runs.json"
mv "$fixtures/pending-101.json" "$work_directory/pending-101.saved"
run_script
(( status != 0 )) || fail "a failed pending approval read must fail"
[[ -z "$cancelled" ]] || fail "a failed pending approval read cancelled: $cancelled"
mv "$work_directory/pending-101.saved" "$fixtures/pending-101.json"

printf '{"environment": {}}\n' >"$work_directory/pending-object.json"
cp "$fixtures/pending-101.json" "$work_directory/pending-101.saved"
cp "$work_directory/pending-object.json" "$fixtures/pending-101.json"
run_script
(( status != 0 )) || fail "a malformed pending approval read must fail"
[[ -z "$cancelled" ]] || fail "a malformed pending approval read cancelled: $cancelled"
mv "$work_directory/pending-101.saved" "$fixtures/pending-101.json"

mv "$fixtures/jobs-101.json" "$work_directory/jobs-101.saved"
run_script
(( status != 0 )) || fail "a failed job read must fail"
[[ -z "$cancelled" ]] || fail "a failed job read cancelled: $cancelled"
printf '{"jobs": {"name": "x"}}\n' >"$fixtures/jobs-101.json"
run_script
(( status != 0 )) || fail "a malformed job read must fail"
[[ -z "$cancelled" ]] || fail "a malformed job read cancelled: $cancelled"
mv "$work_directory/jobs-101.saved" "$fixtures/jobs-101.json"

# An unknown job status keeps the run.
jobs 101 "$(job "$RELEASE" frozen 0)"
run_script
(( status == 0 )) || fail "an unknown job status must not fail: $output"
[[ -z "$cancelled" ]] || fail "an unknown job status cancelled: $cancelled"
jobs 101 "$(job "$RELEASE" waiting 0)"

# A failed cancellation is reported as a failure.
touch "$fixtures/cancel-fails"
run_script
(( status != 0 )) || fail "a failed cancellation must fail"
assert_contains "$output" "Unable to cancel run 101." "the failed cancellation is reported"
rm "$fixtures/cancel-fails"

# Missing or malformed inputs.
CURRENT_SHA="${sha_c:0:12}" run_script
(( status != 0 )) || fail "a short RELEASE_SHA must fail"
CURRENT_RUN_ID="abc" run_script
(( status != 0 )) || fail "a non-numeric run ID must fail"

# --- 4. the pending approvals have to match waiting protected jobs ----------

# expect_kept <reason> <case>: run 101 is kept for that reason; nothing is cancelled.
expect_kept() {
    run_script
    (( status == 0 )) || fail "$2 must not fail: $output"
    [[ -z "$cancelled" ]] || fail "$2 cancelled: $cancelled"
    assert_contains "$output" "Keeping run 101 ($sha_b): $1" "$2"
}
# expect_stopped <message> <case>: the script stops on a malformed read; nothing is cancelled.
expect_stopped() {
    run_script
    (( status != 0 )) || fail "$2 must fail: $output"
    [[ -z "$cancelled" ]] || fail "$2 cancelled: $cancelled"
    assert_contains "$output" "$1" "$2"
}

printf '{"workflow_runs": [%s]}\n' "$(run_record 101 "$sha_b" waiting)" >"$fixtures/runs.json"
readonly FRONTEND_RECORD='{"environment": {"name": "demo-frontend"}}'

# The shape of a real waiting run (2026-12-16): every other job finished, the release
# waiting with an empty step list, the frontend deployment not created yet, and
# the pending approval with all of its fields. It is cancelled.
printf '[{"current_user_can_approve": true, "environment": {"html_url": "https://example.invalid/env", "id": 1, "name": "demo-backend", "node_id": "EN_1", "url": "https://example.invalid/api/env"}, "reviewers": [], "wait_timer": 0, "wait_timer_started_at": "2026-12-16T00:32:54Z"}]\n' \
    >"$fixtures/pending-101.json"
{
    printf '{"total_count": 4, "jobs": ['
    printf '{"name": "Release scope", "status": "completed", "steps": [{"name": "Checkout"}]},'
    printf '{"name": "Backend", "status": "completed", "steps": [{"name": "Checkout"}]},'
    printf '{"name": "Cold standby offline tests", "status": "completed", "steps": [{"name": "Checkout"}]},'
    printf '{"name": "%s", "status": "waiting", "steps": []}' "$RELEASE"
    printf ']}\n'
} >"$fixtures/jobs-101.json"
run_script
(( status == 0 )) || fail "the real waiting shape failed: $output"
[[ "$cancelled" == "101 " ]] || fail "the real waiting shape must be cancelled, got: '$cancelled'"
# A waiting job without a steps field counts as no step started.
printf '{"total_count": 1, "jobs": [{"name": "%s", "status": "waiting"}]}\n' "$RELEASE" >"$fixtures/jobs-101.json"
run_script
[[ "$cancelled" == "101 " ]] || fail "a waiting job without steps must be cancellable, got: '$cancelled' $output"

pending 101 "$ENVIRONMENT_RECORD"
printf '{"total_count": 0, "jobs": []}\n' >"$fixtures/jobs-101.json"
expect_kept "the job list is empty or incomplete (0 of 0)" "an empty job list"
jobs 101 '{"name": "Backend", "status": "completed", "steps": [{}]}'
expect_kept "no single waiting $RELEASE for the pending demo-backend approval" "a run without its protected job"
printf '{"total_count": 25, "jobs": [%s]}\n' "$(job "$RELEASE" waiting 0)" >"$fixtures/jobs-101.json"
expect_kept "the job list is empty or incomplete (1 of 25)" "a truncated job list"
jobs 101 "$(job "$RELEASE" waiting 0)" "$(job "$RELEASE" waiting 0)"
expect_kept "no single waiting $RELEASE for the pending demo-backend approval" "a protected job listed twice"
jobs 101 "$(job "$RELEASE" completed 9)" "$(job "$DEPLOY" waiting 0)"
expect_kept "no single waiting $RELEASE for the pending demo-backend approval" "a backend approval with only the frontend deployment waiting"
pending 101 "$FRONTEND_RECORD"
jobs 101 "$(job "$RELEASE" waiting 0)"
expect_kept "no single waiting $DEPLOY for the pending demo-frontend approval" "a frontend approval with no frontend deployment"
pending 101 '{"environment": {"name": "production"}}'
expect_kept "unknown Environment production" "an approval for an unknown Environment"
pending 101 "$ENVIRONMENT_RECORD,$FRONTEND_RECORD"
jobs 101 "$(job "$RELEASE" waiting 0)" "$(job "$DEPLOY" pending 0)"
expect_kept "no single waiting $DEPLOY for the pending demo-frontend approval" "two approvals with one waiting job"
jobs 101 "$(job "$RELEASE" waiting 0)" "$(job "$DEPLOY" waiting 0)"
run_script
[[ "$cancelled" == "101 " ]] || fail "two approvals with both jobs waiting must be cancelled, got: '$cancelled' $output"
pending 101 "$ENVIRONMENT_RECORD,$FRONTEND_RECORD"
jobs 101 "$(job "$RELEASE" waiting 0)" "$(job "$DEPLOY" in_progress 2)"
expect_kept "a protected job is running or has started" "a running frontend deployment beside a waiting release"

pending 101 "$ENVIRONMENT_RECORD"
printf '{"jobs": [%s]}\n' "$(job "$RELEASE" waiting 0)" >"$fixtures/jobs-101.json"
expect_stopped "Unable to read the jobs of run 101." "a job list without total_count"
jobs 101 "$(job "$RELEASE" waiting 0)"
pending 101 '{"environment": {}}'
expect_stopped "Unable to read the pending approvals of run 101." "an approval without an Environment name"
pending 101 '{"environment": {"name": "demo backend"}}'
expect_stopped "Unable to read the pending approvals of run 101." "an Environment name that is not a plain name"
pending 101 "$ENVIRONMENT_RECORD"

# --- 5. the workflow wiring --------------------------------------------------

job_block="$(awk '/^  supersede-waiting-releases:$/ { found = 1; print; next } found && /^  [a-z]/ { exit } found { print }' "$WORKFLOW_FILE")"
[[ -n "$job_block" ]] || fail "ci.yml has no supersede-waiting-releases job"
assert_contains "$job_block" "      !cancelled() && github.event_name == 'push' && github.ref == 'refs/heads/main'" "the job runs only for main pushes, also after a failed prerequisite"
assert_contains "$job_block" "actions: write" "the job can cancel runs"
assert_contains "$job_block" "contents: read" "the job reads the repository"
assert_contains "$job_block" "RELEASE_SHA: \${{ github.sha }}" "the job passes its own commit"
assert_contains "$job_block" "fetch-depth: 0" "the job needs the history for the ancestry check"
assert_contains "$job_block" "run: infra/runtime/demo/ci-supersede-waiting-releases.sh" "the job runs the reviewed script"
assert_absent "$job_block" "environment:" "the job uses no protected environment"
assert_absent "$job_block" "id-token" "the job requests no AWS credentials"
assert_absent "$job_block" "concurrency:" "the job takes no release slot"
# It runs when the protected jobs are about to queue, once the jobs they need are done.
needs_block="$(printf '%s\n' "$job_block" | awk '/^    needs:$/ { found = 1; next } found && /^      - / { print; next } found { exit }')"
[[ "$needs_block" == "$(printf '      - release-scope\n      - frontend\n      - publish-api')" ]] ||
    fail "the job needs exactly the jobs the protected jobs wait for: $needs_block"
for protected_job in deploy-api deploy-frontends; do
    protected_block="$(awk -v job="  $protected_job:" '$0 == job { found = 1; print; next } found && /^  [a-z]/ { exit } found { print }' "$WORKFLOW_FILE")"
    [[ -n "$protected_block" ]] || fail "ci.yml has no $protected_job job"
    assert_absent "$protected_block" "supersede-waiting-releases" "$protected_job does not wait for the supersede job"
done
assert_contains "$(cat "$WORKFLOW_FILE")" "          infra/runtime/demo/ci-supersede-waiting-releases.test.sh" "the test runs in CI"
[[ "$(grep -c 'actions: write' "$WORKFLOW_FILE")" == 1 ]] || fail "only the supersede job may hold actions: write"

printf '[ci-supersede-waiting-releases-test] PASS\n'
