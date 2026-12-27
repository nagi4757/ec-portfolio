#!/usr/bin/env bash

# Tests for the statements of README.md, "Standby bundle, API storage and API
# release permissions", and for the table of the administrator session that creates them.
#
# The README carries only the statements an administrator adds to two existing
# policies. This suite puts each policy together as it will be pasted, from the
# document the README has for it now and the new statements, and:
#   - pins the canonical SHA-256 of both and of the versions they replace, and
#     checks that the README records them;
#   - checks each new statement: exactly the reviewed actions, resources,
#     condition and effect;
#   - checks that the names are the ones the Demo root gives the resources. They
#     came in three later pull requests (#241, #244, #245); a group that is not
#     there is not compared;
#   - mutates the statements and requires the check to reject every mutant.
#
# `standby-storage-policy.test.sh render <apply|plan>` prints one whole document.
#
# No AWS call and no Terraform command. Runs under bash 3.2 and bash 5.

set -euo pipefail

readonly SCRIPT_DIRECTORY="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
readonly README="$SCRIPT_DIRECTORY/../README.md"
readonly GATE_SCRIPT="$SCRIPT_DIRECTORY/policy-gate.sh"
readonly STORAGE_FILE="$SCRIPT_DIRECTORY/../../demo/api_storage.tf"
readonly PARAMETERS_FILE="$SCRIPT_DIRECTORY/../../demo/runtime_parameters.tf"
readonly RELEASE_FILE="$SCRIPT_DIRECTORY/../../demo/api_release.tf"
readonly TASK_FILE="$SCRIPT_DIRECTORY/../../demo/ecs_application.tf"

readonly APPLY_NEW_SHA="3d33b947be803cff4a91f183437db10625957ce01a690bcb44835dca18417a6e"
readonly APPLY_PREVIOUS_SHA="b2089da66621d1693e6a4ea7b53d4fb2181e98f1ab15abc5811ee432edc056ce"
readonly PLAN_NEW_SHA="223b902fd1fa6a309a9b97c9fea6bfbf8c3f0447b278d4e9b34735058f126b86"
readonly PLAN_PREVIOUS_SHA="ecfe0636ed2f142841321d75d011bc47568a2e77302e7c55d7864335f0ec5be0"
# The same document without the statement of #125, which is what IAM had before the session of 2026-12-25.
readonly PLAN_LIVE_SHA="0cddfdab77886feef085f7382ab373ff4812ea2f7553cd37729dba482cfda8fd"

# Pinned by payjp-policy.test.sh; here only for the table of the session.
readonly PAYJP_NEW_SHA="fdf02b92849baa7dc14665632001d84d646055457e09c9678692dae915f5a4fb"
readonly PAYJP_PREVIOUS_SHA="2d14ee38270bba4f27292f17cffbdb773346e9b8c4429881c0c4eeda50465a59"

readonly APPLY_HEADING='### `ECPortfolioTerraformApplyEcsApplication`'
readonly PLAN_HEADING='### `ECPortfolioTerraformPlanRuntimeOrchestration`'
readonly APPLY_STATEMENTS_HEADING='### Standby and storage: Apply statements'
readonly PLAN_STATEMENTS_HEADING='### Standby and storage: Plan statements'

readonly TABLE_NAME="ec-portfolio-demo-cart"
readonly BUCKET_NAME="ec-portfolio-demo-receipts-e404b47e"
readonly ROLE_NAME="ec-portfolio-demo-api-task"

# Input: the statements. Argument: $kind. Output: one line per violation.
readonly SHAPE_GATE='
def as_list: if type == "array" then . else [.] end;
def table: ["arn:aws:dynamodb:ap-northeast-1:<ACCOUNT_ID>:table/ec-portfolio-demo-cart"];
def bucket: ["arn:aws:s3:::ec-portfolio-demo-receipts-e404b47e"];
def role: ["arn:aws:iam::<ACCOUNT_ID>:role/ec-portfolio-demo-api-task"];
def parameters: ["arn:aws:ssm:ap-northeast-1:<ACCOUNT_ID>:parameter/ec-portfolio/demo/runtime/origin-bundle"];
def release_workflow: ["arn:aws:states:ap-northeast-1:<ACCOUNT_ID>:stateMachine:ec-portfolio-demo-api-release"];
def release_executions: ["arn:aws:states:ap-northeast-1:<ACCOUNT_ID>:execution:ec-portfolio-demo-api-release:*"];
def workflow_role: ["arn:aws:iam::<ACCOUNT_ID>:role/ec-portfolio-demo-runtime-api-release"];
def release_roles: ["arn:aws:iam::<ACCOUNT_ID>:role/ec-portfolio-demo-github-api-publish"] + workflow_role;
def template_family: ["arn:aws:ecs:ap-northeast-1:<ACCOUNT_ID>:task-definition/ec-portfolio-demo-api-template:*"];
def prefixed($service; $names): [$names[] | "\($service):\(.)"] | sort;
def table_reads: ["DescribeTable", "DescribeContinuousBackups", "DescribeTimeToLive", "ListTagsOfResource"];
def role_writes: ["CreateRole", "GetRole", "UpdateRoleDescription", "UpdateAssumeRolePolicy", "TagRole", "UntagRole",
  "ListRolePolicies", "ListAttachedRolePolicies", "PutRolePolicy", "GetRolePolicy"];
def workflow_reads: ["DescribeStateMachine", "ListStateMachineVersions", "ListTagsForResource"];
def bucket_reads: ["GetAccelerateConfiguration", "GetBucketAcl", "GetBucketCORS", "GetBucketLogging", "GetBucketObjectLockConfiguration",
  "GetBucketOwnershipControls", "GetBucketPolicy", "GetBucketPublicAccessBlock", "GetBucketRequestPayment", "GetBucketTagging",
  "GetBucketVersioning", "GetBucketWebsite", "GetEncryptionConfiguration", "GetLifecycleConfiguration", "GetReplicationConfiguration", "ListBucket"];
def expected: {
  apply: {
    ManageExactCartTable: [prefixed("dynamodb"; table_reads + ["CreateTable", "UpdateTable", "UpdateTimeToLive", "TagResource", "UntagResource"]), table],
    ManageExactReceiptBucket: [prefixed("s3"; bucket_reads + ["CreateBucket", "TagResource", "PutBucketTagging", "PutBucketPolicy",
      "PutEncryptionConfiguration", "PutLifecycleConfiguration", "PutBucketPublicAccessBlock", "PutBucketOwnershipControls"]), bucket],
    ManageExactApiTaskRole: [prefixed("iam"; role_writes), role],
    PassApiTaskRoleToEcsTasks: [["iam:PassRole"], role],
    ManageStandbyRuntimeParameters: [prefixed("ssm"; ["PutParameter", "GetParameter", "AddTagsToResource", "ListTagsForResource"]), parameters],
    ManageExactApiReleaseWorkflow: [prefixed("states"; workflow_reads + ["CreateStateMachine", "UpdateStateMachine", "TagResource", "UntagResource"]), release_workflow],
    ManageExactApiReleaseRoles: [prefixed("iam"; role_writes), release_roles],
    PassApiReleaseRoleToStepFunctions: [["iam:PassRole"], workflow_role],
    ManageApiTemplateTaskDefinitionFamily: [prefixed("ecs"; ["RegisterTaskDefinition", "TagResource", "UntagResource"]), template_family],
    DenyApiReleaseRedrive: [["states:RedriveExecution"], release_executions]
  },
  plan: {
    ReadExactCartTable: [prefixed("dynamodb"; table_reads), table],
    ReadExactReceiptBucket: [prefixed("s3"; bucket_reads), bucket],
    ReadExactApiTaskRolePolicies: [["iam:ListAttachedRolePolicies", "iam:ListRolePolicies"], role],
    ReadStandbyRuntimeParameterTags: [["ssm:ListTagsForResource"], parameters],
    ReadExactApiReleaseWorkflow: [prefixed("states"; workflow_reads + ["ListExecutions"]), release_workflow],
    ReadExactApiReleaseExecutions: [prefixed("states"; ["DescribeExecution", "GetExecutionHistory"]), release_executions],
    ReadExactApiReleaseRolePolicies: [["iam:ListAttachedRolePolicies", "iam:ListRolePolicies"], release_roles],
    DenyApiReleaseRedrive: [["states:RedriveExecution"], release_executions]
  }
}[$kind];
def condition: {PassApiTaskRoleToEcsTasks: "ecs-tasks.amazonaws.com", PassApiReleaseRoleToStepFunctions: "states.amazonaws.com"}[.Sid]
  | if . == null then null else {StringEquals: {"iam:PassedToService": .}} end;

(if ([.[].Sid] | sort) != (expected | keys) then "statements \([.[].Sid] | join(","))" else empty end),
(.[] | .Sid as $sid | (expected[$sid] // [[], []]) as $want
  | (if .Effect != (if $sid == "DenyApiReleaseRedrive" then "Deny" else "Allow" end) then "\($sid): effect" else empty end),
    (if (.Action // [] | as_list | sort) != $want[0] then "\($sid): actions" else empty end),
    (if (.Resource // [] | as_list | sort) != $want[1] then "\($sid): resources" else empty end),
    (if .Condition != condition then "\($sid): condition" else empty end),
    ((keys - ["Action", "Condition", "Effect", "Resource", "Sid"])[] | "\($sid): field \(.)"))
'

work_directory=""

cleanup_tests() {
    local exit_code=$?
    trap - EXIT
    if [[ -n "$work_directory" && "$work_directory" == /tmp/ec-portfolio-standby-storage-policy-test.* ]]; then
        rm -rf -- "$work_directory"
    fi
    exit "$exit_code"
}

trap cleanup_tests EXIT

fail() {
    printf '[standby-storage-policy-test] FAIL: %s\n' "$*" >&2
    exit 1
}

canonical() { "$GATE_SCRIPT" canonical "$1"; }

# extract_block <heading> <output>: the first ```json block after the heading,
# which must appear exactly once.
extract_block() {
    local heading="$1" output="$2"
    [[ "$(grep -cxF -- "$heading" "$README")" == 1 ]] || fail "expected the heading exactly once: $heading"
    awk -v heading="$heading" '
        $0 == heading { found = 1; next }
        found && !inside && /^#/ { exit }
        found && !inside && $0 == "```json" { inside = 1; next }
        inside && $0 == "```" { exit }
        inside { print }
    ' "$README" >"$output"
    jq -e . "$output" >/dev/null || fail "no JSON under: $heading"
}

run_gate() {
    gate_output="$(jq -r --arg kind "$1" "$SHAPE_GATE" "$2")" || fail "the check could not evaluate $2"
}

work_directory="$(mktemp -d /tmp/ec-portfolio-standby-storage-policy-test.XXXXXX)"
extract_block "$APPLY_HEADING" "$work_directory/apply-previous.json"
extract_block "$PLAN_HEADING" "$work_directory/plan-previous.json"
extract_block "$APPLY_STATEMENTS_HEADING" "$work_directory/apply-statements.json"
extract_block "$PLAN_STATEMENTS_HEADING" "$work_directory/plan-statements.json"
jq --slurpfile new "$work_directory/apply-statements.json" '.Statement += $new[0]' \
    "$work_directory/apply-previous.json" >"$work_directory/apply.json"
jq --slurpfile new "$work_directory/plan-statements.json" '.Statement = .Statement[:-1] + $new[0] + .Statement[-1:]' \
    "$work_directory/plan-previous.json" >"$work_directory/plan.json"

if (($# > 0)); then
    [[ $# == 2 && "$1" == render && "$2" =~ ^(apply|plan)$ ]] || fail "Usage: standby-storage-policy.test.sh [render apply|plan]"
    cat "$work_directory/$2.json"
    exit 0
fi

# --- 1. the two documents as they will be pasted -------------------------------

check_digest() {
    local file="$1" expected="$2" actual
    actual="$(canonical "$work_directory/$file.json")"
    [[ "$actual" == "$expected" ]] || fail "$file: canonical SHA-256 $actual differs from the reviewed $expected"
    grep -qF -- "\`$expected\`" "$README" || fail "$file: the README does not record $expected"
}
check_digest apply-previous "$APPLY_PREVIOUS_SHA"
check_digest plan-previous "$PLAN_PREVIOUS_SHA"
jq '(.Statement[] | select(.Sid == "ReadExactRuntimeExecutions").Action) -= ["states:DescribeStateMachineForExecution"]' \
    "$work_directory/plan-previous.json" >"$work_directory/plan-live.json"
[[ "$(canonical "$work_directory/plan-live.json")" == "$PLAN_LIVE_SHA" ]] || fail "plan: the document without the statement of #125 is not the one IAM had before the session"
check_digest apply "$APPLY_NEW_SHA"
check_digest plan "$PLAN_NEW_SHA"
for kind in apply plan; do
    run_gate "$kind" "$work_directory/$kind-statements.json"
    [[ -z "$gate_output" ]] || fail "$kind: the reviewed statements are refused: $gate_output"
    size="$(jq -r 'tojson | gsub("<ACCOUNT_ID>"; "x" * 12) | gsub("\\s"; "") | length' "$work_directory/$kind.json")"
    ((size <= 6144)) || fail "$kind: $size non-whitespace characters, over 6,144"
    [[ "$(jq '[.Statement[].Sid] | length == (unique | length)' "$work_directory/$kind.json")" == true ]] || fail "$kind: a Sid appears twice"
done
# The redrive denial stays the last statement of the Plan policy.
[[ "$(jq -r '.Statement[-1].Sid' "$work_directory/plan.json")" == "DenyRuntimeExecutionRedrive" ]] || fail "plan: the redrive denial moved"

# The table of the administrator session names the same versions.
session_row() { printf '| `%s` | %s | `%s…` |' "$1" "$2" "${3:0:8}"; }
for row in \
    "$(session_row ECPortfolioTerraformApplyPhase5F2a "\`${PAYJP_PREVIOUS_SHA:0:8}…\`" "$PAYJP_NEW_SHA")" \
    "$(session_row ECPortfolioTerraformApplyEcsApplication "\`${APPLY_PREVIOUS_SHA:0:8}…\`" "$APPLY_NEW_SHA")" \
    "$(session_row ECPortfolioTerraformPlanRuntimeOrchestration "\`${PLAN_LIVE_SHA:0:8}…\`, or \`${PLAN_PREVIOUS_SHA:0:8}…\` if #125 was applied alone" "$PLAN_NEW_SHA")"; do
    [[ "$(grep -cF -- "$row" "$README")" == 1 ]] || fail "the administrator session does not have the row: $row"
done

# --- 2. the names of the Demo root ---------------------------------------------

compared="none of the names yet"
if [[ -e "$STORAGE_FILE" ]]; then
    terraform_name() {
        sed -n "s/^  $1 *= \"\${local\.name_prefix}\(.*\)\"$/ec-portfolio-demo\1/p" "$STORAGE_FILE"
    }
    [[ "$(terraform_name cart_table_name)" == "$TABLE_NAME" ]] || fail "the Demo root names another table"
    [[ "$(terraform_name receipt_bucket_name)" == "$BUCKET_NAME" ]] || fail "the Demo root names another bucket"
    [[ "$(terraform_name api_task_role_name)" == "$ROLE_NAME" ]] || fail "the Demo root names another role"
    # The standby reads its settings from the task definition, not from a parameter.
    ! grep -q 'aws_ssm_parameter' "$STORAGE_FILE" || fail "the Demo root has a storage parameter no policy names"
    compared="the storage names"
fi
if grep -q 'origin_bundle' "$PARAMETERS_FILE"; then
    grep -qxE '  runtime_origin_bundle_name *= "\$\{local\.runtime_parameter_prefix\}/origin-bundle"' "$PARAMETERS_FILE" ||
        fail "the Demo root names another bundle parameter"
    [[ "$compared" == none* ]] && compared="the bundle parameter" || compared="$compared and the bundle parameter"
fi

if [[ -e "$RELEASE_FILE" ]]; then
    release_names="$(sed -n 's/^  api_release[a-z_]*_name *= "${local\.name_prefix}\(.*\)"$/ec-portfolio-demo\1/p' "$RELEASE_FILE" "$SCRIPT_DIRECTORY/../../demo/runtime_orchestration.tf" | sort)"
    [[ "$release_names" == $'ec-portfolio-demo-api-release\nec-portfolio-demo-github-api-publish\nec-portfolio-demo-runtime-api-release' ]] ||
        fail "the Demo root names other release resources: $release_names"
    grep -qxE '  ecs_api_template_family *= "\$\{local\.ecs_api_family\}-template"' "$TASK_FILE" || fail "the Demo root names another template family"
    [[ "$compared" == none* ]] && compared="the release names" || compared="$compared and the release names"
fi

# --- 3. every mutant must be rejected --------------------------------------------

mutants=0

# expect_rejected <kind> <name> <jq filter applied to the statements>
expect_rejected() {
    jq "def st(\$sid): .[] | select(.Sid == \$sid); $3" "$work_directory/$1-statements.json" >"$work_directory/mutant.json" ||
        fail "mutant '$2' could not be built"
    if cmp -s "$work_directory/mutant.json" <(jq . "$work_directory/$1-statements.json"); then
        fail "mutant '$2' did not change the statements"
    fi
    run_gate "$1" "$work_directory/mutant.json"
    [[ -n "$gate_output" ]] || fail "mutant '$2' passed"
    mutants=$((mutants + 1))
}

expect_rejected apply "deleting the table" '(st("ManageExactCartTable").Action) += ["dynamodb:DeleteTable"]'
expect_rejected apply "reading carts" '(st("ManageExactCartTable").Action) += ["dynamodb:Scan"]'
expect_rejected apply "every table" '(st("ManageExactCartTable").Resource) = "arn:aws:dynamodb:ap-northeast-1:<ACCOUNT_ID>:table/*"'
expect_rejected apply "deleting the bucket" '(st("ManageExactReceiptBucket").Action) += ["s3:DeleteBucket"]'
expect_rejected apply "reading receipts" '(st("ManageExactReceiptBucket").Action) += ["s3:GetObject"]'
expect_rejected apply "the objects of the bucket" '(st("ManageExactReceiptBucket").Resource) = "arn:aws:s3:::ec-portfolio-demo-receipts-e404b47e/*"'
expect_rejected apply "every S3 action" '(st("ManageExactReceiptBucket").Action) = "s3:*"'
expect_rejected apply "a managed policy on the role" '(st("ManageExactApiTaskRole").Action) += ["iam:AttachRolePolicy"]'
expect_rejected apply "deleting the role" '(st("ManageExactApiTaskRole").Action) += ["iam:DeleteRole"]'
expect_rejected apply "another role" '(st("ManageExactApiTaskRole").Resource) = "arn:aws:iam::<ACCOUNT_ID>:role/ec-portfolio-demo-ec2"'
expect_rejected apply "passing to any service" 'del(st("PassApiTaskRoleToEcsTasks").Condition)'
expect_rejected apply "passing to EC2" '(st("PassApiTaskRoleToEcsTasks").Condition.StringEquals["iam:PassedToService"]) = "ec2.amazonaws.com"'
expect_rejected apply "passing every role" '(st("PassApiTaskRoleToEcsTasks").Resource) = "*"'
expect_rejected apply "every parameter" '(st("ManageStandbyRuntimeParameters").Resource) = "arn:aws:ssm:ap-northeast-1:<ACCOUNT_ID>:parameter/ec-portfolio/demo/*"'
expect_rejected apply "another parameter" '(st("ManageStandbyRuntimeParameters").Resource) = "arn:aws:ssm:ap-northeast-1:<ACCOUNT_ID>:parameter/ec-portfolio/demo/runtime/cart-store"'
expect_rejected apply "deleting a parameter" '(st("ManageStandbyRuntimeParameters").Action) += ["ssm:DeleteParameter"]'
expect_rejected apply "a missing statement" 'del(.[] | select(.Sid == "PassApiTaskRoleToEcsTasks"))'
expect_rejected apply "a new statement" '. += [{"Sid": "Extra", "Effect": "Allow", "Action": "kms:Decrypt", "Resource": "*"}]'
expect_rejected apply "starting a release" '(st("ManageExactApiReleaseWorkflow").Action) += ["states:StartExecution"]'
expect_rejected apply "deleting the workflow" '(st("ManageExactApiReleaseWorkflow").Action) += ["states:DeleteStateMachine"]'
expect_rejected apply "every workflow" '(st("ManageExactApiReleaseWorkflow").Resource) = "arn:aws:states:ap-northeast-1:<ACCOUNT_ID>:stateMachine:*"'
expect_rejected apply "the release role of GitHub" '(st("ManageExactApiReleaseRoles").Resource) += ["arn:aws:iam::<ACCOUNT_ID>:role/ec-portfolio-demo-github-backend-deploy"]'
expect_rejected apply "a managed policy on a release role" '(st("ManageExactApiReleaseRoles").Action) += ["iam:AttachRolePolicy"]'
expect_rejected apply "passing the release role to any service" 'del(st("PassApiReleaseRoleToStepFunctions").Condition)'
expect_rejected apply "passing the release role to ECS tasks" '(st("PassApiReleaseRoleToStepFunctions").Condition.StringEquals["iam:PassedToService"]) = "ecs-tasks.amazonaws.com"'
expect_rejected apply "passing the publish role" '(st("PassApiReleaseRoleToStepFunctions").Resource) = "arn:aws:iam::<ACCOUNT_ID>:role/ec-portfolio-demo-github-api-publish"'
expect_rejected apply "every task definition" '(st("ManageApiTemplateTaskDefinitionFamily").Resource) = "arn:aws:ecs:ap-northeast-1:<ACCOUNT_ID>:task-definition/*"'
expect_rejected apply "a service update" '(st("ManageApiTemplateTaskDefinitionFamily").Action) += ["ecs:UpdateService"]'
expect_rejected apply "a redrive allowed" '(st("DenyApiReleaseRedrive").Effect) = "Allow"'
expect_rejected apply "no redrive denial" 'del(.[] | select(.Sid == "DenyApiReleaseRedrive"))'
expect_rejected plan "starting a release" '(st("ReadExactApiReleaseWorkflow").Action) += ["states:StartExecution"]'
expect_rejected plan "every execution" '(st("ReadExactApiReleaseExecutions").Resource) = "arn:aws:states:ap-northeast-1:<ACCOUNT_ID>:execution:*"'
expect_rejected plan "stopping a release" '(st("ReadExactApiReleaseExecutions").Action) += ["states:StopExecution"]'
expect_rejected plan "one release role" '(st("ReadExactApiReleaseRolePolicies").Resource) |= .[1:]'
expect_rejected plan "a redrive allowed" '(st("DenyApiReleaseRedrive").Effect) = "Allow"'
expect_rejected plan "reading carts" '(st("ReadExactCartTable").Action) += ["dynamodb:GetItem"]'
expect_rejected plan "reading receipts" '(st("ReadExactReceiptBucket").Action) += ["s3:GetObject"]'
expect_rejected plan "a write" '(st("ReadExactReceiptBucket").Action) += ["s3:PutBucketPolicy"]'
expect_rejected plan "every bucket" '(st("ReadExactReceiptBucket").Resource) = "arn:aws:s3:::*"'
expect_rejected plan "a parameter more" '(st("ReadStandbyRuntimeParameterTags").Resource) |= [., "arn:aws:ssm:ap-northeast-1:<ACCOUNT_ID>:parameter/ec-portfolio/demo/runtime/cart-store"]'
expect_rejected plan "Deny" '(st("ReadExactApiTaskRolePolicies").Effect) = "Deny"'

printf '[standby-storage-policy-test] PASS: apply %s, plan %s, %d mutants rejected; compared with the Demo root: %s\n' "${APPLY_NEW_SHA:0:12}" "${PLAN_NEW_SHA:0:12}" "$mutants" "$compared"
