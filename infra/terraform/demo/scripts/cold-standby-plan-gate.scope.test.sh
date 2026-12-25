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
    infra/terraform/demo/scheduler.tf infra/terraform/demo/network.tf \
    infra/terraform/demo/scripts/cold-standby-plan-gate.scope.sh .github/workflows/ci.yml
commit base
base="$(git rev-parse HEAD)"
# The base branch moves on with a gate change of its own: it is not part of any
# pull request below.
write infra/terraform/demo/ssm-documents/od-readiness.yaml
commit "base branch gate change"
base_tip="$(git rev-parse HEAD)"

# --- pull requests ---------------------------------------------------------------
pull_request skip "an API change" write apps/api/Api.java
pull_request skip "every application and documentation path" write apps/store-web/src/App.tsx \
    docs/adr/0002.md packages/contracts/index.ts README.md package.json package-lock.json \
    tsconfig.base.json docker-compose.yml docker-compose.backend.yml
pull_request skip "every independent infrastructure and documentation path" write \
    infra/terraform/access/main.tf infra/runtime/demo/deploy-api.sh infra/terraform/demo/network.tf \
    infra/terraform/demo/README.md infra/terraform/demo/scripts/runtime-asl.test.mjs \
    infra/terraform/demo/scripts/ssm/ssm_test.py infra/README.md apps.md docs-old/a.md
# gate: what the exporter, the gate and its suite read, and the workflow.
for gate_path in api_release.tf api_storage.tf runtime_orchestration.tf runtime_iam.tf runtime_documents.tf scheduler.tf alerts.tf \
    compute_spot.tf locals.tf ecs_application.tf templates/ecs-spot-user-data.sh.tftpl state-machines/day-open.asl.json \
    ssm-documents/spot-smoke.yaml scripts/cold-standby-plan-gate.py scripts/cold-standby-plan-addresses.json \
    scripts/cold-standby-plan-gate.shards.py scripts/fixtures/terraform116-measurement-drift.json \
    scripts/cognito.test.py state-machines/notes.md; do
    pull_request run "a gate path: $gate_path" write "infra/terraform/demo/$gate_path"
done
pull_request run "an API and a gate change" write apps/api/Api.java infra/terraform/demo/scheduler.tf
pull_request run "a workflow change" write .github/workflows/ci.yml
pull_request run "a change to this scope" write infra/terraform/demo/scripts/cold-standby-plan-gate.scope.sh
# unknown: anything not named either way.
for unknown_path in infra/terraform/demo/templates/user-data.sh.tftpl infra/terraform/demo/functions/a.js \
    infra/terraform/demo/.terraform.lock.hcl infra/terraform/demo/terraform.tfvars.example \
    infra/terraform/demo/nested/main.tf .github/workflows/other.yml .github/dependabot.yml infra/other/main.tf \
    infra/terraform/demo/new_feature.tf infra/terraform/demo/scripts/new-tool.sh \
    infra/terraform/demo/scripts/ssm/ssm_new.py infra/terraform/demo/scripts/vendor/other.min.js \
    infra/terraform/demo/scripts/nested/a.py; do
    pull_request run "an unknown path: $unknown_path" write "$unknown_path"
done
pull_request run "an independent and an unknown change" write infra/terraform/access/main.tf infra/terraform/demo/functions/a.js
pull_request run "a deleted gate Terraform file" git rm -q infra/terraform/demo/scheduler.tf
pull_request skip "a deleted independent Terraform file" git rm -q infra/terraform/demo/network.tf
pull_request run "an independent Terraform file renamed to a new name" move infra/terraform/demo/network.tf infra/terraform/demo/network_v2.tf
pull_request run "an application file renamed into a gate directory" move apps/api/Api.java infra/terraform/demo/state-machines/Api.java
pull_request run "a gate file renamed into apps" move infra/terraform/demo/scheduler.tf apps/api/scheduler.tf
pull_request run "an application file renamed to an unknown path" move apps/api/Api.java infra/other/Api.java
pull_request skip "an application file renamed into the host runtime" move apps/api/Api.java infra/runtime/Api.java
for lookalike in packages-old/a.ts README.md.orig infra/apps/a.java app/a.java docker-compose.override.yml \
    .env.example 'apps/quote"d.md' infra/terraform/demo-old/network.tf infra/terraform/access-old/main.tf \
    infra/runtime-old/a.sh .github/workflows/ci.yml.orig; do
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
expect run "push: an API change against an older commit with a gate change in between" push "$base"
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

# --- the gate list against the exporter, the gate and the suite -------------------
# Every Demo file or directory one of them names must be a gate path, the Demo
# Terraform files of the gate list must be exactly the ones the exporter and the
# gate name, and every call that reads a whole directory must be a reviewed one.
# A new read therefore fails here until the scope names it.
# The class of one path, from the scope script sourced in a subshell so that its
# functions do not replace this test's.
scope_class() {
    (
        # shellcheck source=cold-standby-plan-gate.scope.sh
        source "$SCOPE_SCRIPT"
        classify "$1"
    )
}
demo_directory="$(cd -- "$SCRIPT_DIRECTORY/.." && pwd)"
references="$(python3 -I -B "$SCRIPT_DIRECTORY/cold-standby-plan-gate.scope.references.py")" ||
    fail "the reference scan failed"
[[ -n "$references" ]] || fail "the reference scan found nothing"
if grep -q '^UNREVIEWED ' <<<"$references"; then
    fail "unreviewed directory reads: $(grep '^UNREVIEWED ' <<<"$references" | tr '\n' ';')"
fi
while IFS= read -r path; do
    [[ "$(scope_class "$path")" == gate ]] || fail "the gate tools read $path, which the scope does not class as gate"
done < <(sed -n 's/^PATH //p' <<<"$references" | sort -u)
named="$(sed -n 's/^TERRAFORM //p' <<<"$references" | sort -u)"
listed="$(cd "$demo_directory" && for file in *.tf; do
    [[ "$(scope_class "infra/terraform/demo/$file")" != gate ]] || printf '%s\n' "$file"
done | sort -u)"
[[ -n "$named" && "$named" == "$listed" ]] ||
    fail "gate Terraform files differ: named by the exporter and the gate [$(tr '\n' ' ' <<<"$named")], listed [$(tr '\n' ' ' <<<"$listed")]"

# --- the reference scan itself -----------------------------------------------------
# On a small Demo root of its own: a constant that cannot be a path (too long, or
# with a NUL) is no reference and hides none, on any Python version, and a path that
# cannot be read ends the scan. A symlink to itself is such a path, for root too.
scan_root="$work_directory/scan"
mkdir -p "$scan_root/scripts/fixtures" "$scan_root/state-machines"
cp "$SCRIPT_DIRECTORY/cold-standby-plan-gate.scope.references.py" "$scan_root/scripts/"
touch "$scan_root/kept.tf" "$scan_root/scripts/fixtures/kept.json"
printf 'X = 1\n' | tee "$scan_root/scripts/cold-standby-plan-export.py" >"$scan_root/scripts/cold-standby-plan-test.py"
scan_gate() {
    printf '%s\n' "$@" >"$scan_root/scripts/cold-standby-plan-gate.py"
    python3 -I -B "$scan_root/scripts/cold-standby-plan-gate.scope.references.py" 2>"$work_directory/scan-error"
}
long_name="$(printf 'x%.0s' {1..256})"
long_path="$(printf 'x/%.0s' {1..3000})"
scanned="$(scan_gate "A = '\$holder = $long_name'" "B = 'state-machines/$long_name'" "C = '$long_path'" "NUL = 'a\0b'" \
    "D = 'kept.tf'" "E = 'state-machines'" "F = 'fixtures/kept.json'" "G = 'absent.json'" "H = 'kept.tf/absent'")" ||
    fail "a constant that cannot be a path ended the reference scan: $(tail -n 1 "$work_directory/scan-error" | cut -c 1-200)"
[[ "$scanned" == "TERRAFORM kept.tf
PATH infra/terraform/demo/kept.tf
PATH infra/terraform/demo/state-machines/x
PATH infra/terraform/demo/scripts/fixtures/kept.json" ]] || fail "the references beside a long constant: $scanned"
ln -s loop.json "$scan_root/loop.json"
if scan_gate "A = 'loop.json'" "B = 'kept.tf'" >/dev/null; then
    fail "the reference scan passed over a path it cannot read"
fi
grep -q '^OSError: ' "$work_directory/scan-error" || fail "the reference scan failed for another reason"
# What terraform init and plan leave in a checkout is no reference (#211); the lock file, which git tracks, is one.
mkdir -p "$scan_root/.terraform/ec-portfolio"
touch "$scan_root/.terraform/ec-portfolio/spot-runtime.tar.gz" "$scan_root/.terraform.lock.hcl"
scanned="$(scan_gate "A = '.terraform'" "B = './.terraform/ec-portfolio/spot-runtime.tar.gz'" "C = '.terraform.lock.hcl'")" ||
    fail "a Terraform working directory ended the reference scan"
[[ "$scanned" == "PATH infra/terraform/demo/.terraform.lock.hcl" ]] || fail "the references beside a Terraform working directory: $scanned"
# In a checkout so deep that the path of a file is over the limit, while the scripts can still be opened, that file is
# still found (#211). It is made from inside its directory, because its whole path cannot be used.
deep_root="$(cd "$work_directory" && pwd -P)"
deep_length=$(($(getconf PATH_MAX /) - 120))
while ((${#deep_root} < deep_length)); do
    deep_part=$((deep_length - ${#deep_root}))
    deep_root+="/$(printf 'd%.0s' $(seq 1 $((deep_part > 200 ? 200 : deep_part))))"
done
mkdir -p "$deep_root/scripts/fixtures"
deep_name="$(printf 'f%.0s' {1..200})"
(
    cd "$scan_root/scripts" && cp cold-standby-plan-gate.scope.references.py cold-standby-plan-export.py cold-standby-plan-test.py "$deep_root/scripts/"
    cd "$deep_root/scripts" && touch "fixtures/$deep_name" && printf '%s\n' "A = 'fixtures/$deep_name'" >cold-standby-plan-gate.py
)
! (: <"$deep_root/scripts/fixtures/$deep_name") 2>/dev/null || fail "the deep checkout is not deep enough to test the path limit"
scanned="$(python3 -I -B "$deep_root/scripts/cold-standby-plan-gate.scope.references.py")" || fail "the reference scan failed in a deep checkout"
[[ "$scanned" == "PATH infra/terraform/demo/scripts/fixtures/$deep_name" ]] || fail "the reference scan lost a file in a deep checkout: $scanned"

printf '[plan-gate-scope-test] PASS\n'
