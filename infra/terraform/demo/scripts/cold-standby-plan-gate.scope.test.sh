#!/usr/bin/env bash

set -euo pipefail

readonly SCRIPT_DIRECTORY="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
readonly SCOPE_SCRIPT="$SCRIPT_DIRECTORY/cold-standby-plan-gate.scope.sh"
readonly ZERO_SHA="0000000000000000000000000000000000000000"

# The repositories below must not pick up the caller's Git configuration
# (hooks, signing, default branch).
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1

work_directory="$(mktemp -d /tmp/ec-portfolio-plan-gate-scope-test.XXXXXX)"

cleanup() {
    local exit_code=$?
    trap - EXIT
    if [[ "$work_directory" == /tmp/ec-portfolio-plan-gate-scope-test.* ]]; then
        rm -rf -- "$work_directory"
    fi
    exit "$exit_code"
}

trap cleanup EXIT

fail() {
    printf '[plan-gate-scope-test] FAIL: %s\n' "$*" >&2
    exit 1
}

# expect <mutation> <description> <event> [<push before>]: runs the scope on
# the checked-out commit of the current directory.
expect() {
    local expected="$1"
    local description="$2"
    local output="$work_directory/output"

    : >"$output"
    EVENT_NAME="$3" PUSH_BEFORE="${4-}" GITHUB_OUTPUT="$output" "$SCOPE_SCRIPT" >/dev/null ||
        fail "$description: the scope script failed"
    [[ "$(cat "$output")" == "mutation=$expected" ]] ||
        fail "$description: expected mutation=$expected, got '$(cat "$output")'"
}

commit() {
    git add -A
    git commit -q --allow-empty -m "$1"
}

write() {
    local path
    for path in "$@"; do
        mkdir -p "$(dirname -- "$path")"
        printf '%s\n' "$RANDOM $path" >>"$path"
    done
}

move() {
    mkdir -p "$(dirname -- "$2")"
    git mv "$1" "$2"
}

# pull_request <mutation> <description> <command...>: a branch from the base
# that runs the command, merged onto the moved base branch tip the way
# refs/pull/N/merge is, then checked out.
pull_request() {
    local expected="$1"
    local description="$2"
    shift 2

    git checkout -q -B feature "$base"
    "$@"
    commit "$description"
    git checkout -q --detach "$base_tip"
    git merge -q --no-ff --no-edit feature
    expect "$expected" "pull_request: $description" pull_request
}

repository="$work_directory/repository"
mkdir -p "$repository"
cd "$repository"
git init -q
git config user.name "plan gate scope test"
git config user.email "plan-gate-scope-test@example.invalid"
write apps/api/Api.java docs/adr/0001.md packages/contracts/index.ts README.md package.json \
    package-lock.json tsconfig.base.json docker-compose.yml docker-compose.backend.yml \
    infra/terraform/demo/main.tf infra/terraform/demo/scripts/cold-standby-plan-gate.scope.sh \
    .github/workflows/ci.yml
commit base
base="$(git rev-parse HEAD)"
# The base branch moves on with an infrastructure change of its own: it is not
# part of any pull request below.
write infra/terraform/access/main.tf
commit "base branch infrastructure change"
base_tip="$(git rev-parse HEAD)"

# --- pull requests ---------------------------------------------------------------
pull_request skip "an API change" write apps/api/Api.java
pull_request skip "every application and documentation path" write apps/store-web/src/App.tsx \
    docs/adr/0002.md packages/contracts/index.ts README.md package.json package-lock.json \
    tsconfig.base.json docker-compose.yml docker-compose.backend.yml
pull_request run "a Demo Terraform change" write infra/terraform/demo/main.tf
pull_request run "an API and a Demo Terraform change" write apps/api/Api.java infra/terraform/demo/main.tf
pull_request run "a workflow change" write .github/workflows/ci.yml
pull_request run "a change to this scope" write infra/terraform/demo/scripts/cold-standby-plan-gate.scope.sh
pull_request run "a deleted Demo Terraform file" git rm -q infra/terraform/demo/main.tf
pull_request run "an application file renamed into infra" move apps/api/Api.java infra/runtime/Api.java
pull_request run "an infra file renamed into apps" move infra/terraform/demo/main.tf apps/api/main.tf
for lookalike in apps.md docs-old/a.md packages-old/a.ts README.md.orig infra/README.md \
    infra/apps/a.java app/a.java docker-compose.override.yml .env.example 'apps/quote"d.md'; do
    pull_request run "a path only resembling an allowed one: $lookalike" write "$lookalike"
done
pull_request run "no changed path" true

git checkout -q --detach feature
write apps/api/Api.java
commit "an API change, not merged"
expect run "pull_request: a commit that is not a merge" pull_request

# --- pushes ----------------------------------------------------------------------
# A commit beside the pushed one, which differs from it only in apps/.
git checkout -q --detach "$base_tip"
write apps/api/Side.java
commit "a side API change"
side="$(git rev-parse HEAD)"
git checkout -q --detach "$base_tip"
write apps/api/Api.java
commit "push of an API change"
expect skip "push: an API change against its parent" push "$base_tip"
expect run "push: an API change against an older commit with infra changes in between" push "$base"
expect run "push: a new branch (zero before)" push "$ZERO_SHA"
expect run "push: no before" push ""
expect run "push: a malformed before" push "HEAD~1"
expect run "push: an abbreviated before" push "${base_tip:0:12}"
expect run "push: a before missing from the checkout" push "0123456789abcdef0123456789abcdef01234567"
expect run "push: a before that is not an ancestor" push "$side"
expect run "push: no changed path" push "$(git rev-parse HEAD)"

# A git stub that fails every diff and passes everything else to git.
mkdir -p "$work_directory/failing-git"
cat >"$work_directory/failing-git/git" <<STUB
#!/usr/bin/env bash
for argument in "\$@"; do [[ "\$argument" != diff ]] || exit 128; done
exec "$(command -v git)" "\$@"
STUB
chmod +x "$work_directory/failing-git/git"
PATH="$work_directory/failing-git:$PATH" expect run "push: a git diff failure" push "$base_tip"

# --- every other event runs every mutant, whatever changed -----------------------
for event in schedule workflow_dispatch pull_request_target merge_group ""; do
    expect run "event '$event'" "$event" "$base_tip"
done

# --- no repository: no comparison --------------------------------------------------
mkdir -p "$work_directory/no-repository"
(cd "$work_directory/no-repository" && expect run "pull_request outside a repository" pull_request)

# --- usage and output ----------------------------------------------------------------
: >"$work_directory/output"
if EVENT_NAME=push PUSH_BEFORE="$base_tip" GITHUB_OUTPUT="$work_directory/output" "$SCOPE_SCRIPT" extra >/dev/null 2>&1; then
    fail "an argument must be refused"
fi
[[ ! -s "$work_directory/output" ]] || fail "a refused call must not write an output"
if EVENT_NAME=push PUSH_BEFORE="$base_tip" GITHUB_OUTPUT="$work_directory/missing" "$SCOPE_SCRIPT" >/dev/null 2>&1; then
    fail "a missing GITHUB_OUTPUT must be refused"
fi

printf '[plan-gate-scope-test] PASS\n'
