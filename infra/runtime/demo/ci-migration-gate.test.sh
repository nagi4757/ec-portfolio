#!/usr/bin/env bash

set -euo pipefail

# Tests for ci-migration-gate.sh, in a throwaway repository with real merge
# commits and the real ci-migration-rule.py. The compatibility check is a stub
# that records how it was called: its own test and its first line say what it does.

readonly SCRIPT_DIRECTORY="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
readonly WORKFLOW_FILE="$SCRIPT_DIRECTORY/../../../.github/workflows/ci.yml"
readonly MIGRATIONS="apps/api/src/main/resources/db/migration"
readonly CHECKS="infra/runtime/demo"

work_directory="$(mktemp -d "${TMPDIR:-/tmp}/ec-portfolio-migration-gate-test.XXXXXX")"
trap 'rm -rf -- "$work_directory"' EXIT

fail() {
    printf '[ci-migration-gate-test] FAIL: %s\n' "$*" >&2
    exit 1
}

export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1
export GIT_AUTHOR_NAME=test GIT_AUTHOR_EMAIL=test@example.test
export GIT_COMMITTER_NAME=test GIT_COMMITTER_EMAIL=test@example.test
export GITHUB_REPOSITORY=example/shop GITHUB_ACTIONS=true
export GITHUB_STEP_SUMMARY="$work_directory/summary" CALLS="$work_directory/calls" RECORDS="$work_directory/records.json"

mkdir "$work_directory/bin"
cat >"$work_directory/bin/gh" <<'STUB'
#!/usr/bin/env bash
set -euo pipefail
echo gh >>"$CALLS"
[[ "$1 $2 $3 $4 $5 $6 $7 $9" == "api graphql -f owner=example -f name=shop -f --jq" ]] || { echo "unexpected gh call: $*" >&2; exit 99; }
[[ "$8" == query=*'environments: ["demo-backend"]'* ]] || { echo "unexpected query" >&2; exit 99; }
[[ -s "$RECORDS" ]] || { echo "HTTP 502" >&2; exit 1; }
jq -r "${10}" "$RECORDS"
STUB
chmod +x "$work_directory/bin/gh"
export PATH="$work_directory/bin:$PATH"

commit_all() {
    git add -A
    git commit -q --allow-empty -m "$1"
}

cd "$work_directory"
git init -q -b main repository
cd repository
mkdir -p "$MIGRATIONS" "$CHECKS" apps/api/src/main/kotlin
cp "$SCRIPT_DIRECTORY"/ci-migration-gate.sh "$SCRIPT_DIRECTORY"/ci-migration-rule.py "$CHECKS/"
cat >"$CHECKS/ci-migration-compat.py" <<'STUB'
#!/usr/bin/env bash
echo "compat $MIGRATION $*" >>"$CALLS"
exit "${COMPAT_EXIT:-0}"
STUB
chmod +x "$CHECKS/ci-migration-compat.py"
printf 'spring.flyway.enabled=true\n' >apps/api/src/main/resources/application.properties
printf 'plugins {}\n' >apps/api/build.gradle.kts
printf 'CREATE TABLE a (id INT);\n' >"$MIGRATIONS/V1__init.sql"
commit_all released
released="$(git rev-parse HEAD)"
git clone -q --bare . "$work_directory/origin"
git remote add origin "$work_directory/origin"

# records "<state,state,...> <commit> [<branch>]"...: newest first.
records() {
    local entry states commit branch
    for entry in "$@"; do
        read -r states commit branch <<<"$entry"
        jq -n --arg states "$states" --arg commit "$commit" --arg branch "${branch:-main}" \
            '{commitOid: $commit, ref: {name: $branch}, statuses: {nodes: ($states | split(",") | map({state: .}))}}'
    done | jq -s '{data: {repository: {deployments: {nodes: .}}}}' >"$RECORDS"
}

# judged <change of main since the release> <change of the pull request>
# runs the gate on the merge commit; leaves its exit code in $code.
judged() {
    git checkout -q -B main "$released"
    "$1"
    commit_all "main"
    git checkout -q -B change
    "$2"
    commit_all change
    git checkout -q main
    git merge -q --no-ff -m merge change
    : >"$CALLS"
    : >"$GITHUB_STEP_SUMMARY"
    code=0
    "$CHECKS/ci-migration-gate.sh" >"$work_directory/output" 2>&1 || code=$?
}

# expect <description> <exit code> <calls, one per line>
expect() {
    [[ "$code" == "$2" && "$(cat "$CALLS")" == "$3" ]] ||
        fail "$1: exit $code, calls: $(cat "$CALLS"), output: $(cat "$work_directory/output")"
}

nothing() { :; }
elsewhere() { printf 'changed\n' >README.md; }
code_only() { printf 'class App\n' >apps/api/src/main/kotlin/App.kt; }
adds() { printf 'CREATE TABLE b (id INT);\n' >"$MIGRATIONS/V2__add_b.sql"; }
adds_later() { printf 'CREATE TABLE c (id INT);\n' >"$MIGRATIONS/V3__add_c.sql"; }
drops() { printf 'DROP TABLE a;\n' >"$MIGRATIONS/V2__drop_a.sql"; }
rewrites() { printf 'CREATE TABLE a (id BIGINT);\n' >"$MIGRATIONS/V1__init.sql"; }
flyway_setting() { printf 'spring.flyway.out-of-order=true\n' >>apps/api/src/main/resources/application.properties; }
changes_a_check() { printf '# changed\n' >>"$CHECKS/ci-migration-compat.py"; }

records "ERROR,WAITING $(printf '%040d' 1)" "SUCCESS,IN_PROGRESS $(printf '%040d' 2) change" "SUCCESS,IN_PROGRESS,WAITING $released" "SUCCESS $(printf '%040d' 3)"

judged nothing elsewhere && expect "A change elsewhere" 0 ""
judged nothing code_only && expect "A change of the API without a migration" 0 ""
judged adds elsewhere && expect "A migration that only main has" 0 ""
judged nothing adds && expect "An automatic migration" 0 "gh
compat automatic $released HEAD"
grep -Fq '| `V2__add_b.sql` | automatic |' "$GITHUB_STEP_SUMMARY" || fail "The verdict has to be in the summary."
judged nothing drops && expect "A migration that stops" 0 "gh
compat stop $released HEAD"
grep -Fq "::warning file=$MIGRATIONS/V2__drop_a.sql,line=1," "$work_directory/output" || fail "The line that stops has to be marked."
judged drops adds_later && expect "An automatic migration after a merged one that stops" 0 "gh
compat stop $released HEAD"
judged nothing flyway_setting && expect "A Flyway setting" 0 "gh
compat stop $released HEAD"
judged nothing changes_a_check && expect "A change of the checks" 0 "gh
compat none $released HEAD"
judged nothing rewrites && expect "A changed migration" 1 ""
judged adds_later adds && expect "A migration numbered below one of main" 1 ""

export COMPAT_EXIT=1
judged nothing adds && expect "A released API that does not work on the new schema" 1 "gh
compat automatic $released HEAD"
unset COMPAT_EXIT

# Nothing to compare with is not a pass.
records "ERROR,WAITING $released"
judged nothing adds && expect "No successful deployment" 1 "gh"
: >"$RECORDS"
judged nothing adds && expect "GitHub does not answer" 1 "gh"
records "SUCCESS $(printf '%040d' 4)"
judged nothing adds && expect "A released commit that does not exist" 1 "gh"
records "SUCCESS $released"
git checkout -q change
: >"$CALLS"
! "$CHECKS/ci-migration-gate.sh" >"$work_directory/output" 2>&1 || fail "A commit that is not a merge has to fail."

# As in CI: only the merge commit and its parents are present.
judged drops adds_later
git push -q origin HEAD:refs/heads/merge "$released:refs/heads/main"
git clone -q --depth 2 --branch merge "file://$work_directory/origin" "$work_directory/shallow"
cd "$work_directory/shallow"
judged_commit="$(git rev-parse HEAD)"
git fetch -q --depth=1 origin "$released"
git rev-parse --verify --quiet "$judged_commit^2" >/dev/null || fail "The parents have to stay after the released commit is fetched."
: >"$CALLS"
"$CHECKS/ci-migration-gate.sh" >"$work_directory/output" 2>&1 || fail "A shallow checkout has to work: $(cat "$work_directory/output")"
[[ "$(tail -1 "$CALLS")" == "compat stop $released HEAD" ]] || fail "A shallow checkout has to be judged like a full one."

# The Backend job is a required check of main, so a failure there blocks the merge.
backend_job="$(awk '/^  backend:$/ { inside = 1; next } /^  [a-z-]+:$/ { inside = 0 } inside' "$WORKFLOW_FILE")"
step="$(awk '/^      - name: Judge new migrations$/ { inside = 1; print; next } /^      (- |#)/ || /^$/ { inside = 0 } inside' <<<"$backend_job")"
expected="      - name: Judge new migrations
        if: github.event_name == 'pull_request'
        working-directory: .
        env:
          GH_TOKEN: \${{ github.token }}
        run: infra/runtime/demo/ci-migration-gate.sh"
[[ "$step" == "$expected" ]] || fail "The Backend job has to judge the migrations of every pull request, and nothing may soften it."
permissions="$(awk '/^    permissions:$/ { inside = 1; next } /^    [a-z-]+:/ { inside = 0 } inside' <<<"$backend_job")"
[[ "$permissions" == "      contents: read
      deployments: read" ]] || fail "The Backend job needs to read the code and the deployment records, and nothing else."

printf '[ci-migration-gate-test] all checks passed\n'
