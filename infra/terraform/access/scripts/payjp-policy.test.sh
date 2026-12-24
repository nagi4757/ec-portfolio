#!/usr/bin/env bash

# Tests for the PAY.JP statements of ECPortfolioTerraformApplyPhase5F2a.
#
# README.md carries the document an administrator pastes as a new version of
# that policy, under "PAY.JP parameter permissions". This suite reads it from
# the README, so what it checks is what gets pasted, and:
#   - pins its canonical SHA-256 (policy-gate.sh canonical) and checks that the
#     README records the same digest;
#   - checks that the document without its PAY.JP statement is the previous
#     version, so nothing else changes;
#   - runs a shape gate on that statement: the two secrets, each by its exact
#     ARN, exactly the reviewed actions, no delete, no condition and no wildcard;
#   - checks that the Plan role's tag read (policy_plan.tf) and the Demo root's
#     plan gate name the same two parameters;
#   - mutates the document and requires the gate to reject every mutant.
#
# No AWS call and no Terraform command. Runs under bash 3.2 and bash 5.

set -euo pipefail

readonly SCRIPT_DIRECTORY="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
readonly README="$SCRIPT_DIRECTORY/../README.md"
readonly PLAN_POLICY="$SCRIPT_DIRECTORY/../policy_plan.tf"
readonly DEMO_GATE="$SCRIPT_DIRECTORY/../../demo/scripts/payjp-plan-gate.py"
readonly GATE_SCRIPT="$SCRIPT_DIRECTORY/policy-gate.sh"

# The reviewed digests: the document, and the version it replaces. A change to
# the document changes its digest here and in the README, in the same review.
readonly NEW_SHA="fdf02b92849baa7dc14665632001d84d646055457e09c9678692dae915f5a4fb"
readonly PREVIOUS_SHA="2d14ee38270bba4f27292f17cffbdb773346e9b8c4429881c0c4eeda50465a59"

readonly HEADING='### `ECPortfolioTerraformApplyPhase5F2a`'

readonly PARAMETERS='payjp/secret-key
payjp/webhook-token'

# Input: the policy document. Output: one line per violation; none means the
# document passes. The statements of the previous version are pinned by digest.
readonly SHAPE_GATE='
def as_list: if type == "array" then . else [.] end;
def arn($name): "arn:aws:ssm:ap-northeast-1:<ACCOUNT_ID>:parameter/ec-portfolio/demo/\($name)";
def expected: {
  "ManagePayjpDemoParameters": {
    actions: ["ssm:AddTagsToResource", "ssm:GetParameter", "ssm:ListTagsForResource", "ssm:PutParameter"],
    resources: ["payjp/secret-key", "payjp/webhook-token"]}
};
def previous: ["ManageDemoApiLifecyclePolicy", "ManagePhase5F2aRuntimeParameters"];

(if ([.Statement[].Sid] | sort) != ((expected | keys) + previous | sort) then "statements \([.Statement[].Sid] | join(","))" else empty end),
(.Statement[] | .Sid as $sid | select(expected | has($sid)) | expected[$sid] as $want
  | (if (keys | sort) != ["Action", "Effect", "Resource", "Sid"] then "\($sid): fields" else empty end),
    (if .Effect != "Allow" then "\($sid): effect" else empty end),
    (if (.Action // [] | as_list | sort) != $want.actions then "\($sid): actions" else empty end),
    (if (.Resource // [] | as_list | sort) != ($want.resources | map(arn(.)) | sort) then "\($sid): resources" else empty end)),
(tojson | gsub("<ACCOUNT_ID>"; "xxxxxxxxxxxx") | gsub("\\s"; "") | length
  | if . > 6144 then "\(.) non-whitespace characters, over 6,144" else empty end)
'

work_directory=""

cleanup_tests() {
    local exit_code=$?
    trap - EXIT
    if [[ -n "$work_directory" && "$work_directory" == /tmp/ec-portfolio-payjp-policy-test.* ]]; then
        rm -rf -- "$work_directory"
    fi
    exit "$exit_code"
}

trap cleanup_tests EXIT

fail() {
    printf '[payjp-policy-test] FAIL: %s\n' "$*" >&2
    exit 1
}

work_directory="$(mktemp -d /tmp/ec-portfolio-payjp-policy-test.XXXXXX)"
readonly DOCUMENT="$work_directory/document.json"

canonical() { "$GATE_SCRIPT" canonical "$1"; }

# run_gate <policy.json>: sets gate_output to the violations. A document the
# previous version is not the rest of is a violation too.
run_gate() {
    gate_output="$(jq -r "$SHAPE_GATE" "$1")" || fail "the shape gate could not evaluate $1"
    jq '.Statement |= map(select(.Sid != "ManagePayjpDemoParameters"))' "$1" \
        >"$work_directory/rest.json"
    [[ "$(canonical "$work_directory/rest.json")" == "$PREVIOUS_SHA" ]] || gate_output+="
the other statements are not the previous version"
}

# --- 1. the document as written -----------------------------------------------

[[ "$(grep -cxF -- "$HEADING" "$README")" == 1 ]] || fail "expected the heading exactly once: $HEADING"
awk -v heading="$HEADING" '
    $0 == heading { found = 1; next }
    found && !inside && /^#/ { exit }
    found && !inside && $0 == "```json" { inside = 1; next }
    inside && $0 == "```" { exit }
    inside { print }
' "$README" >"$DOCUMENT"
jq -e 'type == "object"' "$DOCUMENT" >/dev/null || fail "no JSON document under: $HEADING"

actual="$(canonical "$DOCUMENT")"
[[ "$actual" == "$NEW_SHA" ]] || fail "canonical SHA-256 $actual differs from the reviewed $NEW_SHA"
for digest in "$NEW_SHA" "$PREVIOUS_SHA"; do
    grep -qF -- "\`$digest\`" "$README" || fail "the README does not record $digest"
done
run_gate "$DOCUMENT"
[[ -z "$gate_output" ]] || fail "the reviewed document fails the shape gate: $gate_output"

# --- 2. the same two names in the two roots -----------------------------------

plan_names="$(awk '/sid += "ReadDemoParameterTags"/ { found = 1 } found && /^  }/ { exit } found' "$PLAN_POLICY" |
    sed -n 's|.*:parameter/ec-portfolio/demo/\([^"]*\)",$|\1|p')"
[[ "$plan_names" == "db/master-password
app/auth-jwt-secret
$PARAMETERS" ]] || fail "ReadDemoParameterTags does not name the two existing parameters and the two PAY.JP ones"

# The secrets the gate judges with, wherever it takes them from. The settings that
# are no secret leave the Demo root before its first PAY.JP apply
# (docs/payjp-demo-activation.md), so no policy names them.
gate_names="$(python3 -I -B -c '
import importlib.util, sys
spec = importlib.util.spec_from_file_location("payjp_plan_gate", sys.argv[1])
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)
for value in gate.PARAMETERS.values():
    name = (value if isinstance(value, str) else value[0]).removeprefix("/ec-portfolio/demo/")
    if name.startswith("payjp/"):
        print(name)
' "$DEMO_GATE")" || fail "the parameters of the Demo root's plan gate could not be read"
[[ "$gate_names" == "$PARAMETERS" ]] || fail "the Demo root's plan gate names other secrets"

# --- 3. every mutant must fail the gate ---------------------------------------

mutants=0

# expect_rejected <name> <jq filter applied to the document>
expect_rejected() {
    jq "def st(\$sid): .Statement[] | select(.Sid == \$sid);
        def arn(\$name): \"arn:aws:ssm:ap-northeast-1:<ACCOUNT_ID>:parameter/ec-portfolio/demo/\(\$name)\"; $2" \
        "$DOCUMENT" >"$work_directory/mutant.json" || fail "mutant '$1' could not be built"
    if cmp -s "$work_directory/mutant.json" <(jq . "$DOCUMENT"); then
        fail "mutant '$1' did not change the document"
    fi
    run_gate "$work_directory/mutant.json"
    [[ -n "$gate_output" ]] || fail "mutant '$1' passed the gate"
    mutants=$((mutants + 1))
}

manage='(st("ManagePayjpDemoParameters"))'

for action in DeleteParameter DeleteParameters RemoveTagsFromResource GetParametersByPath; do
    expect_rejected "the action $action" "$manage.Action += [\"ssm:$action\"]"
done
for name in payjp/secret-key runtime/db-host; do
    expect_rejected "a delete statement for $name" \
        ".Statement += [{Sid: \"DeletePayjpParameter\", Effect: \"Allow\", Action: \"ssm:DeleteParameter\", Resource: arn(\"$name\")}]"
done
expect_rejected "every SSM action" "$manage.Action = \"ssm:*\""
expect_rejected "an action wildcard" "$manage.Action += [\"ssm:Get*\"]"
expect_rejected "a parameter wildcard" "$manage.Resource += [arn(\"payjp/*\")]"
expect_rejected "every resource" "$manage.Resource = \"*\""
expect_rejected "another parameter" "$manage.Resource += [arn(\"app/auth-jwt-secret\")]"
expect_rejected "a setting that is in the task definition" "$manage.Resource += [arn(\"runtime/payment-provider\")]"
expect_rejected "a missing parameter" "$manage.Resource -= [arn(\"payjp/webhook-token\")]"
expect_rejected "another region" "$manage.Resource |= map(sub(\"ap-northeast-1\"; \"us-east-1\"))"
expect_rejected "a missing action" "$manage.Action -= [\"ssm:ListTagsForResource\"]"
expect_rejected "NotResource" "$manage |= (.NotResource = .Resource | del(.Resource))"
expect_rejected "a condition" "$manage.Condition = {\"StringEquals\": {\"aws:RequestedRegion\": \"ap-northeast-1\"}}"
expect_rejected "Deny" "$manage.Effect = \"Deny\""
expect_rejected "no PAY.JP statement" 'del(.Statement[] | select(.Sid == "ManagePayjpDemoParameters"))'
expect_rejected "a second PAY.JP statement" ".Statement += [$manage]"
expect_rejected "a new statement" '.Statement += [{"Sid": "Extra", "Effect": "Allow", "Action": "kms:Decrypt", "Resource": "*"}]'
expect_rejected "a change of an existing statement" '(st("ManagePhase5F2aRuntimeParameters").Action) += ["ssm:DeleteParameter"]'
expect_rejected "a removed existing statement" 'del(.Statement[] | select(.Sid == "ManageDemoApiLifecyclePolicy"))'

printf '[payjp-policy-test] PASS: document %s, previous version %s, %d mutants rejected\n' "${NEW_SHA:0:12}" "${PREVIOUS_SHA:0:12}" "$mutants"
