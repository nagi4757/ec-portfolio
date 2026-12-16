#!/usr/bin/env bash

# Tests for the Cognito user pool Apply policy, ECPortfolioTerraformApplyCognito.
#
# README.md carries the two documents an administrator pastes under "Cognito
# user pool permissions": the base document, the policy's only version outside
# the create window, and the create window statements CreateDemoUserPool and
# TagDemoUserPoolOnCreate, which the create document adds to it for that window
# only. This suite reads both from the README, so what it checks is what gets
# pasted, and:
#   - pins the canonical SHA-256 of the base and the create documents
#     (policy-gate.sh canonical) and checks that the README table records them;
#     a change the shape gate accepts still fails the pinned digest;
#   - runs a shape gate on each: no statement outside CreateDemoUserPool allows
#     CreateUserPool, every grant on a user pool needs both project tags on the
#     pool, and the create window statements are only in the create document,
#     each once and exactly in its reviewed form;
#   - mutates the documents and requires the gate to reject every mutant, so the
#     gate is shown to catch what it claims to;
#   - checks, with fixtures, a scan for any statement that allows
#     cognito-idp:CreateUserPool, wildcards and NotAction included.
#
# Usage: cognito-policy.test.sh [POLICY_DOCUMENT...]
#   With arguments, it then scans each document (a policy document or the output
#   of aws iam get-policy-version) and fails if any statement in it allows
#   cognito-idp:CreateUserPool. Step 5 of "Order after merge" in the README
#   passes the current documents of ECPortfolioTerraformApply this way.
#
# No AWS call and no Terraform command. Runs under bash 3.2 and bash 5.

set -euo pipefail

readonly SCRIPT_DIRECTORY="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
readonly README="$SCRIPT_DIRECTORY/../README.md"
readonly GATE_SCRIPT="$SCRIPT_DIRECTORY/policy-gate.sh"

# The reviewed digests. A change to a document changes its digest here and in
# the README table, in the same review.
readonly BASE_SHA="7d47c50b92bb2617c7a129fc9eb82cec4b53ac769c2e6cec0c10a3dbd22b58b8"
readonly CREATE_SHA="fc9b1e93bfd8451a95ad9287eb31b8bbc55dfaab6772fa5549fb1edcd99c925b"

readonly BASE_HEADING='### `ECPortfolioTerraformApplyCognito`'
readonly WINDOW_HEADING='#### Create window statements'

# The shape gate. Input: one policy document. Argument: $kind (base or create).
# Output: one line per violation; none means the document passes.
readonly SHAPE_GATE='
def as_list: if type == "array" then . else [.] end;

def pool: "arn:aws:cognito-idp:ap-northeast-1:<ACCOUNT_ID>:userpool/*";
def region: {"aws:RequestedRegion": "ap-northeast-1"};
def request_tags: {"aws:RequestTag/Project": "ec-portfolio", "aws:RequestTag/Environment": "demo"};
def resource_tags: {"aws:ResourceTag/Project": "ec-portfolio", "aws:ResourceTag/Environment": "demo"};
def tag_keys: {"ForAllValues:StringEquals": {"aws:TagKeys": ["Environment", "Name", "Owner", "Project"]}};

# The create window statements, exactly as reviewed, by Sid.
def create_window_statements: {
  "CreateDemoUserPool": {"Sid": "CreateDemoUserPool", "Effect": "Allow", "Action": "cognito-idp:CreateUserPool",
    "Resource": "*", "Condition": {"StringEquals": (region + request_tags)}},
  "TagDemoUserPoolOnCreate": {"Sid": "TagDemoUserPoolOnCreate", "Effect": "Allow", "Action": "cognito-idp:TagResource",
    "Resource": pool, "Condition": ({"StringEquals": request_tags} + tag_keys)}
};

# IAM compares action names without regard to letter case, so the gate compares
# them in lower case.
def forbidden_actions: [
  "cognito-idp:DeleteUserPool", "cognito-idp:DeleteUserPoolDomain", "cognito-idp:DeleteUserPoolClient",
  "cognito-idp:DeleteGroup", "cognito-idp:DeleteManagedLoginBranding", "cognito-idp:UntagResource",
  "cognito-idp:AddCustomAttributes", "cognito-idp:SignUp", "cognito-idp:ListUsers",
  "cognito-idp:ListUsersInGroup", "cognito-idp:ListUserPools"
] | map(ascii_downcase);

def statement_violations($kind):
  . as $s
  | (.Sid // "") as $sid
  | (.Action // [] | as_list) as $actions
  | ($actions | map(ascii_downcase)) as $lower
  | (.Resource // [] | as_list) as $resources
  | (.Condition // {}) as $condition
  | if create_window_statements | has($sid) then
      (if $kind != "create" then "\($sid): a create window statement in the base document"
       elif $s != create_window_statements[$sid] then "\($sid): the create window statement differs from its reviewed form"
       else empty end)
    else
      (if ($sid | test("^[A-Za-z0-9]+$")) | not then "a statement without a valid Sid" else empty end),
      (if $s.Effect != "Allow" then "\($sid): Effect \($s.Effect)" else empty end),
      ((($s | keys) - ["Sid", "Effect", "Action", "Resource", "Condition"])
        | if length > 0 then "\($sid): keys \(join(","))" else empty end),
      (if ($actions | length) == 0 or ($resources | length) == 0 then "\($sid): no Action or no Resource" else empty end),
      ($actions[] | select(test("^cognito-idp:[A-Za-z]+$") | not) | "\($sid): wildcard, malformed or non-Cognito action \(.)"),
      ($actions[] | select(ascii_downcase == "cognito-idp:createuserpool")
        | "\($sid): CreateUserPool outside the create window statement CreateDemoUserPool"),
      ($actions[] | (ascii_downcase) as $a | select(any(forbidden_actions[]; . == $a)) | "\($sid): forbidden action \(.)"),
      ($actions[] | select(ascii_downcase | startswith("cognito-idp:admin")) | "\($sid): user administration action \(.)"),

      (if ($resources | index("*")) != null then
         (if $resources != ["*"] then "\($sid): \"*\" mixed with other resources"
          elif $lower == ["cognito-idp:describeuserpooldomain"] then
            (if $condition != {"StringEquals": region}
             then "\($sid): DescribeUserPoolDomain without exactly the region condition" else empty end)
          else "\($sid): \"*\" resource for \($actions | join(","))" end)
       elif $resources != [pool] then "\($sid): resource \($resources | join(","))"
       elif ($condition.StringEquals // {}) == resource_tags then
         ((($condition | keys) - ["StringEquals", "ForAllValues:StringEquals"])
            | if length > 0 then "\($sid): condition operator \(join(","))" else empty end),
         (if ($lower | index("cognito-idp:tagresource")) != null
             and ($lower != ["cognito-idp:tagresource"] or ($condition | del(.StringEquals)) != tag_keys)
          then "\($sid): TagResource not alone or without exactly the project tag keys" else empty end),
         (if ($lower | index("cognito-idp:tagresource")) == null and ($condition | del(.StringEquals)) != {}
          then "\($sid): unexpected condition" else empty end)
       else "\($sid): works on a user pool that does not carry both project tags" end)
    end;

def policy_violations($kind):
  (if .Version != "2012-10-17" then "Version \(.Version)" else empty end),
  ((.Statement // [] | as_list) as $statements
    | ($statements[] | statement_violations($kind)),
      ($statements | map(.Sid) | group_by(.) | map(select(length > 1) | .[0]) | .[] | "duplicate Sid \(.)"),
      (if $kind == "create" then
         create_window_statements | keys[] as $sid
         | ($statements | map(select(.Sid == $sid)) | length)
         | if . != 1 then "the create document holds the create window statement \($sid) \(.) times" else empty end
       else empty end)),
  (tojson | gsub("<ACCOUNT_ID>"; "xxxxxxxxxxxx") | gsub("\\s"; "") | length
    | if . > 6144 then "\(.) non-whitespace characters, over 6,144" else empty end);

policy_violations($kind)
'

# The CreateUserPool scan. Input: a policy document, or the output of
# aws iam get-policy-version. Output: one line per statement that allows
# cognito-idp:CreateUserPool; none means no statement does. Conservative: an
# Allow statement counts when its Action matches, or its NotAction does not,
# whatever its Resource and Condition. Anything that is not a policy document
# (a URL-encoded document included) is an error, never an empty result.
readonly CREATE_GRANT_SCAN='
def as_list: if type == "array" then . else [.] end;

# An IAM action pattern: * and ? are wildcards, and letter case does not matter.
def action_pattern_matches($action):
  . as $pattern
  | $action | ascii_downcase
  | test("^" + ($pattern | ascii_downcase
                | gsub("(?<c>[.+^$()\\[\\]{}|\\\\])"; "\\\(.c)")
                | gsub("\\*"; ".*") | gsub("\\?"; ".")) + "$");

def allows($action):
  .Effect == "Allow"
  and (if has("Action") then any(.Action | as_list[]; action_pattern_matches($action))
       elif has("NotAction") then (any(.NotAction | as_list[]; action_pattern_matches($action)) | not)
       else false end);

(if type == "object" and has("PolicyVersion") then .PolicyVersion.Document else . end) as $document
| if ($document | type) != "object" or (($document.Statement | type) | IN("array", "object") | not)
  then error("not a policy document")
  else $document.Statement | as_list | to_entries[]
    | select(.value | allows("cognito-idp:CreateUserPool"))
    | "\(.value.Sid // "statement \(.key)") allows cognito-idp:CreateUserPool"
  end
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

# extract_block <heading> <output> <JSON type>: the first ```json block after
# the heading, which must appear exactly once. Fails rather than returning
# nothing.
extract_block() {
    local heading="$1" output="$2" json_type="$3" count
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
    jq -e --arg type "$json_type" 'type == $type' "$output" >/dev/null ||
        fail "the block under '$heading' is not a JSON $json_type"
}

# run_gate <kind> <policy.json>: sets gate_output to the violations, one per line.
run_gate() {
    gate_output="$(jq -r --arg kind "$1" "$SHAPE_GATE" "$2")" ||
        fail "the shape gate could not evaluate $2"
}

# run_scan <policy.json>: sets scan_output to the CreateUserPool findings.
run_scan() {
    scan_output="$(jq -r "$CREATE_GRANT_SCAN" "$1" 2>/dev/null)"
}

work_directory="$(mktemp -d /tmp/ec-portfolio-cognito-policy-test.XXXXXX)"

# --- 1. the documents as written: pinned digests and a clean shape gate -------

extract_block "$BASE_HEADING" "$work_directory/base.json" object
extract_block "$WINDOW_HEADING" "$work_directory/window.json" array
jq -e 'map(.Sid) == ["CreateDemoUserPool", "TagDemoUserPoolOnCreate"]' "$work_directory/window.json" >/dev/null ||
    fail "the block under the create window heading is not the statements CreateDemoUserPool and TagDemoUserPoolOnCreate"
jq --slurpfile window "$work_directory/window.json" '.Statement += $window[0]' \
    "$work_directory/base.json" >"$work_directory/create.json"

pinned_sha() {
    if [[ "$1" == base ]]; then printf '%s' "$BASE_SHA"; else printf '%s' "$CREATE_SHA"; fi
}

for kind in base create; do
    expected="$(pinned_sha "$kind")"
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
[[ "$gate_output" == *"CreateDemoUserPool: a create window statement in the base document"* &&
    "$gate_output" == *"TagDemoUserPoolOnCreate: a create window statement in the base document"* ]] ||
    fail "the shape gate accepted the create window statements in the base document"
run_gate create "$work_directory/base.json"
[[ "$gate_output" == *"the create document holds the create window statement CreateDemoUserPool 0 times"* ]] ||
    fail "the shape gate accepted a create document without the create window statements"
run_gate base <(jq '.Statement += [{"Sid": "Probe", "Effect": "Allow", "Action": "cognito-idp:DeleteUserPool", "Resource": "arn:aws:cognito-idp:ap-northeast-1:<ACCOUNT_ID>:userpool/*", "Condition": {"StringEquals": {"aws:ResourceTag/Project": "ec-portfolio", "aws:ResourceTag/Environment": "demo"}}}]' \
    "$work_directory/base.json")
[[ "$gate_output" == *"forbidden action cognito-idp:DeleteUserPool"* ]] || fail "the shape gate ignored an added statement"

# The canonical form does not depend on the order of the statements, so the
# appended window statements may sit anywhere in the create document.
jq '.Statement |= reverse' "$work_directory/create.json" >"$work_directory/create-reordered.json"
[[ "$("$GATE_SCRIPT" canonical "$work_directory/create-reordered.json")" == "$CREATE_SHA" ]] ||
    fail "the create document in another statement order does not keep its digest"

# --- 2. every mutant must fail the shape gate ---------------------------------

mutants=0

# build_mutant <kind> <name> <jq filter applied to the document>: writes
# $work_directory/mutant.json and fails unless the filter changed the document.
build_mutant() {
    local kind="$1" name="$2" filter="$3"
    jq "def st(\$sid): .Statement[] | select(.Sid == \$sid); def plus(\$a): (if type == \"array\" then . else [.] end) + [\$a]; $filter" \
        "$work_directory/$kind.json" >"$work_directory/mutant.json" ||
        fail "mutant '$name' could not be built"
    if cmp -s "$work_directory/mutant.json" <(jq . "$work_directory/$kind.json"); then
        fail "mutant '$name' did not change the document"
    fi
}

# expect_rejected <kind> <name> <jq filter applied to the document>
expect_rejected() {
    build_mutant "$@"
    run_gate "$1" "$work_directory/mutant.json"
    [[ -n "$gate_output" ]] || fail "mutant '$2' passed the shape gate"
    mutants=$((mutants + 1))
}

create_statement='(st("CreateDemoUserPool"))'
tag_statement='(st("TagDemoUserPoolOnCreate"))'
create_grant='{"Effect": "Allow", "Action": "cognito-idp:CreateUserPool", "Resource": "*", "Condition": {"StringEquals": {"aws:RequestedRegion": "ap-northeast-1", "aws:RequestTag/Project": "ec-portfolio", "aws:RequestTag/Environment": "demo"}}}'

expect_rejected base "CreateDemoUserPool in the base document" \
    ".Statement += [$create_grant + {\"Sid\": \"CreateDemoUserPool\"}]"
expect_rejected base "CreateUserPool under another Sid" \
    ".Statement += [$create_grant + {\"Sid\": \"CreatePool\"}]"
expect_rejected base "CreateUserPool added to a pool grant" \
    '(st("ManageDemoUserPool").Action) |= plus("cognito-idp:CreateUserPool")'
expect_rejected base "CreateUserPool in lower case" \
    '(st("ManageDemoUserPool").Action) |= plus("cognito-idp:createuserpool")'
expect_rejected base "create window statement TagDemoUserPoolOnCreate in the base document" \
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
expect_rejected base "DeleteUserPool in another letter case" \
    '(st("ManageDemoUserPool").Action) |= plus("cognito-idp:deleteUserPool")'
expect_rejected base "UntagResource" '(st("TagDemoUserPool").Action) |= plus("cognito-idp:UntagResource")'
expect_rejected base "user administration" '(st("ManageDemoUserPool").Action) |= plus("cognito-idp:AdminCreateUser")'
expect_rejected base "user administration in lower case" \
    '(st("ManageDemoUserPool").Action) |= plus("cognito-idp:admincreateuser")'
expect_rejected base "ListUsers" '(st("ReadDemoUserPool").Action) |= plus("cognito-idp:ListUsers")'
expect_rejected base "action wildcard" '(st("ReadDemoUserPool").Action) |= plus("cognito-idp:Describe*")'
expect_rejected base "another service" '(st("ManageDemoUserPool").Action) |= plus("iam:PassRole")'
expect_rejected base "pool grant on every resource" '(st("ReadDemoUserPool").Resource) = "*"'
expect_rejected base "pool grant in another region" \
    '(st("ManageDemoUserPool").Resource) = "arn:aws:cognito-idp:us-east-1:<ACCOUNT_ID>:userpool/*"'
expect_rejected base "domain read in every region" '(st("ReadDemoUserPoolDomain")) |= del(.Condition)'
expect_rejected base "tagging without the tag key condition" \
    '(st("TagDemoUserPool").Condition) |= del(."ForAllValues:StringEquals")'
expect_rejected base "tagging with any key" \
    '(st("TagDemoUserPool").Condition."ForAllValues:StringEquals"."aws:TagKeys") += ["Team"]'
expect_rejected base "a Deny statement" '(st("ReadDemoUserPool").Effect) = "Deny"'
expect_rejected base "NotAction" '(st("ReadDemoUserPool")) |= (.NotAction = .Action | del(.Action))'

expect_rejected create "CreateDemoUserPool missing" 'del(.Statement[] | select(.Sid == "CreateDemoUserPool"))'
expect_rejected create "TagDemoUserPoolOnCreate missing" 'del(.Statement[] | select(.Sid == "TagDemoUserPoolOnCreate"))'
expect_rejected create "CreateDemoUserPool twice" ".Statement += [$create_statement]"
expect_rejected create "TagDemoUserPoolOnCreate twice" ".Statement += [$tag_statement]"
expect_rejected create "CreateDemoUserPool without the region" \
    "$create_statement.Condition.StringEquals |= del(.\"aws:RequestedRegion\")"
expect_rejected create "CreateDemoUserPool in another region" \
    "$create_statement.Condition.StringEquals.\"aws:RequestedRegion\" = \"us-east-1\""
expect_rejected create "CreateDemoUserPool without the Project request tag" \
    "$create_statement.Condition.StringEquals |= del(.\"aws:RequestTag/Project\")"
expect_rejected create "CreateDemoUserPool without the Environment request tag" \
    "$create_statement.Condition.StringEquals |= del(.\"aws:RequestTag/Environment\")"
expect_rejected create "CreateDemoUserPool with another action" \
    "$create_statement.Action = [\"cognito-idp:CreateUserPool\", \"cognito-idp:DeleteUserPool\"]"
expect_rejected create "CreateUserPool under another Sid in the create document" \
    ".Statement += [$create_grant + {\"Sid\": \"CreatePool\"}]"
expect_rejected create "TagDemoUserPoolOnCreate without the tag key condition" \
    "$tag_statement.Condition |= del(.\"ForAllValues:StringEquals\")"
expect_rejected create "TagDemoUserPoolOnCreate without the Environment request tag" \
    "$tag_statement.Condition.StringEquals |= del(.\"aws:RequestTag/Environment\")"
expect_rejected create "TagDemoUserPoolOnCreate with another action" \
    "$tag_statement.Action = [\"cognito-idp:TagResource\", \"cognito-idp:UpdateUserPool\"]"
expect_rejected create "TagDemoUserPoolOnCreate on every resource" "$tag_statement.Resource = \"*\""
expect_rejected create "TagDemoUserPoolOnCreate with UntagResource" \
    "$tag_statement.Action = \"cognito-idp:UntagResource\""
expect_rejected create "pool grant without any condition in the create document" \
    '(st("ManageDemoUserPool")) |= del(.Condition)'

# --- 3. what only the pinned digests catch -------------------------------------

digest_checks=0

# expect_digest_rejected <kind> <name> <jq filter>: a change the shape gate
# accepts, which the pinned digest must still reject.
expect_digest_rejected() {
    build_mutant "$@"
    run_gate "$1" "$work_directory/mutant.json"
    [[ -z "$gate_output" ]] || fail "digest check '$2' is not a change the shape gate accepts:
$gate_output"
    [[ "$("$GATE_SCRIPT" canonical "$work_directory/mutant.json")" != "$(pinned_sha "$1")" ]] ||
        fail "digest check '$2' kept the pinned digest"
    digest_checks=$((digest_checks + 1))
}

expect_digest_rejected base "a read added to a pool grant" \
    '(st("ReadDemoUserPool").Action) |= plus("cognito-idp:ListGroups")'
expect_digest_rejected create "a write added to a pool grant" \
    '(st("ManageDemoUserPool").Action) |= plus("cognito-idp:CreateIdentityProvider")'

# --- 4. the CreateUserPool scan ------------------------------------------------

scan_fixtures=0

# expect_scan <findings> <name> <policy document>
expect_scan() {
    local expected="$1" name="$2" findings
    printf '%s\n' "$3" >"$work_directory/scan.json"
    run_scan "$work_directory/scan.json" || fail "scan fixture '$name' could not be scanned"
    findings="$(printf '%s' "$scan_output" | grep -c . || true)"
    [[ "$findings" == "$expected" ]] || fail "scan fixture '$name': $findings findings, expected $expected"
    scan_fixtures=$((scan_fixtures + 1))
}

# expect_scan_error <name> <input>: anything that is not a policy document.
expect_scan_error() {
    printf '%s\n' "$2" >"$work_directory/scan.json"
    if run_scan "$work_directory/scan.json"; then
        fail "scan fixture '$1' was scanned instead of refused"
    fi
    scan_fixtures=$((scan_fixtures + 1))
}

allow() { printf '{"Version": "2012-10-17", "Statement": [{"Effect": "Allow", %s, "Resource": "*"}]}' "$1"; }

expect_scan 1 "every action" "$(allow '"Action": "*"')"
expect_scan 1 "every Cognito action" "$(allow '"Action": "cognito-idp:*"')"
expect_scan 1 "a prefix wildcard" "$(allow '"Action": "cognito-idp:Create*"')"
expect_scan 1 "a trailing wildcard that matches nothing more" "$(allow '"Action": "cognito-idp:CreateUserPool*"')"
expect_scan 1 "a single-character wildcard" "$(allow '"Action": "cognito-idp:CreateUser?ool"')"
expect_scan 1 "another letter case" "$(allow '"Action": "Cognito-IDP:createuserpool"')"
expect_scan 1 "one action of a list" "$(allow '"Action": ["s3:GetObject", "cognito-idp:CreateUserPool"]')"
expect_scan 1 "NotAction of another service" "$(allow '"NotAction": "s3:*"')"
expect_scan 1 "NotAction of other Cognito actions" \
    "$(allow '"NotAction": ["cognito-idp:CreateUserPoolClient", "cognito-idp:Describe*"]')"
expect_scan 1 "a narrow resource and a condition still count" \
    '{"Version": "2012-10-17", "Statement": [{"Sid": "Narrow", "Effect": "Allow", "Action": "cognito-idp:CreateUserPool", "Resource": "arn:aws:cognito-idp:ap-northeast-1:<ACCOUNT_ID>:userpool/*", "Condition": {"StringEquals": {"aws:RequestTag/Project": "ec-portfolio"}}}]}'
expect_scan 1 "get-policy-version output with a single statement object" \
    '{"PolicyVersion": {"Document": {"Version": "2012-10-17", "Statement": {"Effect": "Allow", "Action": "*", "Resource": "*"}}, "VersionId": "v1", "IsDefaultVersion": true}}'
expect_scan 0 "a longer action" "$(allow '"Action": "cognito-idp:CreateUserPoolClient"')"
expect_scan 0 "a wildcard over other actions" "$(allow '"Action": "cognito-idp:Describe*"')"
expect_scan 0 "a single-character wildcard needs a character" "$(allow '"Action": "cognito-idp:CreateUserPool?"')"
expect_scan 0 "a dot is not a wildcard" "$(allow '"Action": "cognito-idp:Create.serPool"')"
expect_scan 0 "wildcards of other services" "$(allow '"Action": ["ec2:Describe*", "rds:Describe*"]')"
expect_scan 0 "NotAction of every Cognito action" "$(allow '"NotAction": "cognito-idp:*"')"
expect_scan 0 "NotAction of the create in another letter case" "$(allow '"NotAction": "cognito-idp:createuserpool"')"
expect_scan 0 "a Deny statement" \
    '{"Version": "2012-10-17", "Statement": [{"Effect": "Deny", "Action": "*", "Resource": "*"}]}'
expect_scan_error "no Statement" '{"Version": "2012-10-17"}'
expect_scan_error "a URL-encoded document" '{"PolicyVersion": {"Document": "%7B%22Version%22%3A%222012-10-17%22%7D"}}'
expect_scan_error "not JSON" 'Version: 2012-10-17'

run_scan "$work_directory/base.json" || fail "the base document could not be scanned"
[[ -z "$scan_output" ]] || fail "the scan finds CreateUserPool in the base document: $scan_output"
run_scan "$work_directory/create.json" || fail "the create document could not be scanned"
[[ "$scan_output" == "CreateDemoUserPool allows cognito-idp:CreateUserPool" ]] ||
    fail "the scan of the create document does not find exactly CreateDemoUserPool: $scan_output"

printf '[cognito-policy-test] PASS: base %s, create %s, %d mutants rejected, %d digest checks, %d scan fixtures\n' \
    "${BASE_SHA:0:12}" "${CREATE_SHA:0:12}" "$mutants" "$digest_checks" "$scan_fixtures"

# --- 5. the given documents, if any --------------------------------------------

for document in "$@"; do
    run_scan "$document" || fail "$document: not a policy document, or it could not be read"
    [[ -z "$scan_output" ]] || fail "$document allows cognito-idp:CreateUserPool:
$scan_output"
done
if (($# > 0)); then
    printf '[cognito-policy-test] PASS: %d documents scanned, none allows cognito-idp:CreateUserPool\n' "$#"
fi
