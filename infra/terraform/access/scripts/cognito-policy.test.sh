#!/usr/bin/env bash

# Tests for the Cognito user pool Apply policy, ECPortfolioTerraformApplyCognito.
#
# README.md carries the two documents an administrator pastes under "Cognito
# user pool permissions": the base document, the policy's only version outside
# the create window, and the statement TagDemoUserPoolOnCreate, which the create
# document adds to it for that window only. This suite reads both from the
# README, so what it checks is what gets pasted, and:
#   - pins the canonical SHA-256 of the base and the create documents
#     (policy-gate.sh canonical) and checks that the README table records them;
#   - runs a shape gate on each: every grant on a user pool needs both project
#     tags on the pool, except the create window statement, which only the
#     create document may hold, in exactly its reviewed form;
#   - mutates the documents and requires the gate to reject every mutant, so the
#     gate is shown to catch what it claims to.
#
# No AWS call and no Terraform command. Runs under bash 3.2 and bash 5.

set -euo pipefail

readonly SCRIPT_DIRECTORY="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
readonly README="$SCRIPT_DIRECTORY/../README.md"
readonly GATE_SCRIPT="$SCRIPT_DIRECTORY/policy-gate.sh"

# The reviewed digests. A change to a document changes its digest here and in
# the README table, in the same review.
readonly BASE_SHA="3733d846a3b3b7c9915956161bad0355dcc04f637779c5eb5491939a7838b46e"
readonly CREATE_SHA="fc9b1e93bfd8451a95ad9287eb31b8bbc55dfaab6772fa5549fb1edcd99c925b"

readonly BASE_HEADING='### `ECPortfolioTerraformApplyCognito`'
readonly STATEMENT_HEADING='#### Create window statement `TagDemoUserPoolOnCreate`'

# The shape gate. Input: one policy document. Argument: $kind (base or create).
# Output: one line per violation; none means the document passes.
readonly SHAPE_GATE='
def as_list: if type == "array" then . else [.] end;

def pool: "arn:aws:cognito-idp:ap-northeast-1:<ACCOUNT_ID>:userpool/*";
def region: {"aws:RequestedRegion": "ap-northeast-1"};
def request_tags: {"aws:RequestTag/Project": "ec-portfolio", "aws:RequestTag/Environment": "demo"};
def resource_tags: {"aws:ResourceTag/Project": "ec-portfolio", "aws:ResourceTag/Environment": "demo"};
def tag_keys: {"ForAllValues:StringEquals": {"aws:TagKeys": ["Environment", "Name", "Owner", "Project"]}};
def create_window_sid: "TagDemoUserPoolOnCreate";

def forbidden_actions: [
  "cognito-idp:DeleteUserPool", "cognito-idp:DeleteUserPoolDomain", "cognito-idp:DeleteUserPoolClient",
  "cognito-idp:DeleteGroup", "cognito-idp:DeleteManagedLoginBranding", "cognito-idp:UntagResource",
  "cognito-idp:AddCustomAttributes", "cognito-idp:SignUp", "cognito-idp:ListUsers",
  "cognito-idp:ListUsersInGroup", "cognito-idp:ListUserPools"
];

def statement_violations($kind):
  . as $s
  | (.Sid // "") as $sid
  | (.Action // [] | as_list) as $actions
  | (.Resource // [] | as_list) as $resources
  | (.Condition // {}) as $condition
  | [
      (if ($sid | test("^[A-Za-z0-9]+$")) | not then "a statement without a valid Sid" else empty end),
      (if $s.Effect != "Allow" then "\($sid): Effect \($s.Effect)" else empty end),
      ((($s | keys) - ["Sid", "Effect", "Action", "Resource", "Condition"])
        | if length > 0 then "\($sid): keys \(join(","))" else empty end),
      (if ($actions | length) == 0 or ($resources | length) == 0 then "\($sid): no Action or no Resource" else empty end),
      ($actions[] | select(test("^cognito-idp:[A-Za-z]+$") | not) | "\($sid): wildcard, malformed or non-Cognito action \(.)"),
      ($actions[] | . as $a | select(any(forbidden_actions[]; . == $a)) | "\($sid): forbidden action \(.)"),
      ($actions[] | select(startswith("cognito-idp:Admin")) | "\($sid): user administration action \(.)"),

      (if ($resources | index("*")) != null then
         (if $resources != ["*"] then "\($sid): \"*\" mixed with other resources"
          elif $actions == ["cognito-idp:CreateUserPool"] then
            (if $condition != {"StringEquals": (region + request_tags)}
             then "\($sid): CreateUserPool without exactly the region and project request tag conditions" else empty end)
          elif $actions == ["cognito-idp:DescribeUserPoolDomain"] then
            (if $condition != {"StringEquals": region}
             then "\($sid): DescribeUserPoolDomain without exactly the region condition" else empty end)
          else "\($sid): \"*\" resource for \($actions | join(","))" end)
       elif $resources != [pool] then "\($sid): resource \($resources | join(","))"
       elif ($condition.StringEquals // {}) == resource_tags then
         ((($condition | keys) - ["StringEquals", "ForAllValues:StringEquals"])
            | if length > 0 then "\($sid): condition operator \(join(","))" else empty end),
         (if ($actions | index("cognito-idp:TagResource")) != null
             and ($actions != ["cognito-idp:TagResource"] or ($condition | del(.StringEquals)) != tag_keys)
          then "\($sid): TagResource not alone or without exactly the project tag keys" else empty end),
         (if ($actions | index("cognito-idp:TagResource")) == null and ($condition | del(.StringEquals)) != {}
          then "\($sid): unexpected condition" else empty end)
       elif $kind == "create" and $sid == create_window_sid then
         (if $actions != ["cognito-idp:TagResource"] or $condition != ({"StringEquals": request_tags} + tag_keys)
          then "\($sid): the create window statement differs from its reviewed form" else empty end)
       else "\($sid): works on a user pool that does not carry both project tags" end)
    ]
  | .[];

def policy_violations($kind):
  (if .Version != "2012-10-17" then "Version \(.Version)" else empty end),
  ((.Statement // [] | as_list) as $statements
    | ($statements[] | statement_violations($kind)),
      ($statements | map(.Sid) | group_by(.) | map(select(length > 1) | .[0]) | .[] | "duplicate Sid \(.)"),
      ($statements | map(select(.Sid == create_window_sid)) | length) as $windows
    | if $kind == "base" and $windows != 0 then "the base document holds the create window statement"
      elif $kind == "create" and $windows != 1 then "the create document holds the create window statement \($windows) times"
      else empty end),
  (tojson | gsub("<ACCOUNT_ID>"; "xxxxxxxxxxxx") | gsub("\\s"; "") | length
    | if . > 6144 then "\(.) non-whitespace characters, over 6,144" else empty end);

policy_violations($kind)
'

work_directory=""

cleanup_tests() {
    local exit_code=$?
    trap - EXIT
    if [[ -n "$work_directory" && "$work_directory" == /tmp/ec-portfolio-cognito-policy-test.* ]]; then
        rm -rf -- "$work_directory"
    fi
    exit "$exit_code"
}

trap cleanup_tests EXIT

fail() {
    printf '[cognito-policy-test] FAIL: %s\n' "$*" >&2
    exit 1
}

# extract_block <heading> <output>: the first ```json block after the heading,
# which must appear exactly once. Fails rather than returning nothing.
extract_block() {
    local heading="$1" output="$2" count
    count="$(awk -v heading="$heading" '$0 == heading { n++ } END { print n + 0 }' "$README")"
    [[ "$count" == 1 ]] || fail "expected the heading exactly once, found $count: $heading"
    awk -v heading="$heading" '
        $0 == heading { found = 1; next }
        found && !inside && /^#/ { exit }
        found && !inside && $0 == "```json" { inside = 1; next }
        inside && $0 == "```" { exit }
        inside { print }
    ' "$README" >"$output"
    [[ -s "$output" ]] || fail "no JSON block under: $heading"
    jq -e 'type == "object"' "$output" >/dev/null || fail "the block under '$heading' is not a JSON object"
}

# run_gate <kind> <policy.json>: sets gate_output to the violations, one per line.
run_gate() {
    gate_output="$(jq -r --arg kind "$1" "$SHAPE_GATE" "$2")" ||
        fail "the shape gate could not evaluate $2"
}

work_directory="$(mktemp -d /tmp/ec-portfolio-cognito-policy-test.XXXXXX)"

# --- 1. the documents as written: pinned digests and a clean shape gate -------

extract_block "$BASE_HEADING" "$work_directory/base.json"
extract_block "$STATEMENT_HEADING" "$work_directory/statement.json"
jq -e '.Sid == "TagDemoUserPoolOnCreate"' "$work_directory/statement.json" >/dev/null ||
    fail "the block under the create window heading is not the statement TagDemoUserPoolOnCreate"
jq --slurpfile statement "$work_directory/statement.json" '.Statement += $statement' \
    "$work_directory/base.json" >"$work_directory/create.json"

for kind in base create; do
    if [[ "$kind" == base ]]; then expected="$BASE_SHA"; else expected="$CREATE_SHA"; fi
    actual="$("$GATE_SCRIPT" canonical "$work_directory/$kind.json")"
    [[ "$actual" == "$expected" ]] ||
        fail "$kind: canonical SHA-256 $actual differs from the reviewed $expected"
    awk -v prefix="| $kind | \`$expected\` |" 'index($0, prefix) == 1 { found = 1 } END { exit !found }' "$README" ||
        fail "$kind: the README table does not record the canonical SHA-256"

    run_gate "$kind" "$work_directory/$kind.json"
    [[ -z "$gate_output" ]] || fail "$kind: the reviewed document fails the shape gate:
$gate_output"
done

# The base document must not be usable as the create document, and the gate must
# see every statement: positive controls that are not empty.
run_gate base "$work_directory/create.json"
[[ "$gate_output" == *"the base document holds the create window statement"* ]] ||
    fail "the shape gate accepted the create window statement in the base document"
run_gate base <(jq '.Statement += [{"Sid": "Probe", "Effect": "Allow", "Action": "cognito-idp:DeleteUserPool", "Resource": "arn:aws:cognito-idp:ap-northeast-1:<ACCOUNT_ID>:userpool/*", "Condition": {"StringEquals": {"aws:ResourceTag/Project": "ec-portfolio", "aws:ResourceTag/Environment": "demo"}}}]' \
    "$work_directory/base.json")
[[ "$gate_output" == *"forbidden action cognito-idp:DeleteUserPool"* ]] || fail "the shape gate ignored an added statement"

# --- 2. every mutant must fail the shape gate ---------------------------------

mutants=0

# expect_rejected <kind> <name> <jq filter applied to the document>
expect_rejected() {
    local kind="$1" name="$2" filter="$3" mutated="$work_directory/mutant.json"
    jq "def st(\$sid): .Statement[] | select(.Sid == \$sid); def plus(\$a): (if type == \"array\" then . else [.] end) + [\$a]; $filter" "$work_directory/$kind.json" >"$mutated" ||
        fail "mutant '$name' could not be built"
    if cmp -s "$mutated" <(jq . "$work_directory/$kind.json"); then
        fail "mutant '$name' did not change the document"
    fi
    run_gate "$kind" "$mutated"
    [[ -n "$gate_output" ]] || fail "mutant '$name' passed the shape gate"
    mutants=$((mutants + 1))
}

window='(st("TagDemoUserPoolOnCreate"))'

expect_rejected base "create window statement in the base document" \
    '.Statement += [{"Sid": "TagDemoUserPoolOnCreate", "Effect": "Allow", "Action": "cognito-idp:TagResource", "Resource": "arn:aws:cognito-idp:ap-northeast-1:<ACCOUNT_ID>:userpool/*", "Condition": {"StringEquals": {"aws:RequestTag/Project": "ec-portfolio", "aws:RequestTag/Environment": "demo"}, "ForAllValues:StringEquals": {"aws:TagKeys": ["Environment", "Name", "Owner", "Project"]}}}]'
expect_rejected base "the same grant under another Sid" \
    '.Statement += [{"Sid": "TagOnCreate", "Effect": "Allow", "Action": "cognito-idp:TagResource", "Resource": "arn:aws:cognito-idp:ap-northeast-1:<ACCOUNT_ID>:userpool/*", "Condition": {"StringEquals": {"aws:RequestTag/Project": "ec-portfolio", "aws:RequestTag/Environment": "demo"}}}]'
expect_rejected base "pool grant without the Project resource tag" \
    '(st("ManageDemoUserPool").Condition.StringEquals) |= del(."aws:ResourceTag/Project")'
expect_rejected base "pool grant without any condition" \
    '(st("ReadDemoUserPool")) |= del(.Condition)'
expect_rejected base "pool grant on another environment" \
    '(st("ReadDemoUserPool").Condition.StringEquals."aws:ResourceTag/Environment") = "prod"'
expect_rejected base "DeleteUserPool" '(st("ManageDemoUserPool").Action) |= plus("cognito-idp:DeleteUserPool")'
expect_rejected base "UntagResource" '(st("TagDemoUserPool").Action) |= plus("cognito-idp:UntagResource")'
expect_rejected base "user administration" '(st("ManageDemoUserPool").Action) |= plus("cognito-idp:AdminCreateUser")'
expect_rejected base "ListUsers" '(st("ReadDemoUserPool").Action) |= plus("cognito-idp:ListUsers")'
expect_rejected base "action wildcard" '(st("ReadDemoUserPool").Action) |= plus("cognito-idp:Describe*")'
expect_rejected base "another service" '(st("ManageDemoUserPool").Action) |= plus("iam:PassRole")'
expect_rejected base "pool grant on every resource" '(st("ReadDemoUserPool").Resource) = "*"'
expect_rejected base "pool grant in another region" \
    '(st("ManageDemoUserPool").Resource) = "arn:aws:cognito-idp:us-east-1:<ACCOUNT_ID>:userpool/*"'
expect_rejected base "create without the Environment request tag" \
    '(st("CreateDemoUserPool").Condition.StringEquals) |= del(."aws:RequestTag/Environment")'
expect_rejected base "create without the region" \
    '(st("CreateDemoUserPool").Condition.StringEquals) |= del(."aws:RequestedRegion")'
expect_rejected base "domain read in every region" '(st("ReadDemoUserPoolDomain")) |= del(.Condition)'
expect_rejected base "tagging without the tag key condition" \
    '(st("TagDemoUserPool").Condition) |= del(."ForAllValues:StringEquals")'
expect_rejected base "tagging with any key" \
    '(st("TagDemoUserPool").Condition."ForAllValues:StringEquals"."aws:TagKeys") += ["Team"]'
expect_rejected base "a Deny statement" '(st("ReadDemoUserPool").Effect) = "Deny"'
expect_rejected base "NotAction" '(st("ReadDemoUserPool")) |= (.NotAction = .Action | del(.Action))'

expect_rejected create "create window statement twice" \
    ".Statement += [$window | .Sid = \"TagDemoUserPoolOnCreate\"]"
expect_rejected create "create window statement without the tag key condition" \
    "$window.Condition |= del(.\"ForAllValues:StringEquals\")"
expect_rejected create "create window statement without the Environment request tag" \
    "$window.Condition.StringEquals |= del(.\"aws:RequestTag/Environment\")"
expect_rejected create "create window statement with another action" \
    "$window.Action = [\"cognito-idp:TagResource\", \"cognito-idp:UpdateUserPool\"]"
expect_rejected create "create window statement on every resource" "$window.Resource = \"*\""
expect_rejected create "create window statement with UntagResource" \
    "$window.Action = \"cognito-idp:UntagResource\""

printf '[cognito-policy-test] PASS: base %s, create %s, %d mutants rejected\n' \
    "${BASE_SHA:0:12}" "${CREATE_SHA:0:12}" "$mutants"
