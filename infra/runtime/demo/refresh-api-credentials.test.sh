#!/usr/bin/env bash

# refresh-api-credentials.sh: when it renews the credentials, exactly what it
# asks AWS for, how the file is replaced, and that no failure loses the previous
# file or prints a credential.
#
# The script needs root and fixed paths. As in install-api-convergence.test.sh a
# mechanically retargeted copy runs here, and static assertions cover the values
# that were replaced. Every credential below is a MOCK; nothing is sent anywhere.

set -euo pipefail

readonly SCRIPT_DIRECTORY="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
readonly SOURCE="$SCRIPT_DIRECTORY/refresh-api-credentials.sh"
readonly DEPLOY_API_SCRIPT="$SCRIPT_DIRECTORY/deploy-api.sh"
readonly STORAGE_FILE="$SCRIPT_DIRECTORY/../../terraform/demo/api_storage.tf"

readonly MOCK_ACCESS_KEY="MOCK-access-key-0000"
readonly MOCK_SECRET_KEY="MOCK-secret-key-0000"
readonly MOCK_SESSION_TOKEN="MOCK-session-token-0000"

work_directory="$(mktemp -d /tmp/ec-portfolio-api-credentials-test.XXXXXX)"
trap 'rm -rf -- "$work_directory"' EXIT

fail() {
    printf '[api-credentials-test] FAIL: %s\n' "$*" >&2
    exit 1
}

assert_contains() {
    # No pipe: grep -q stops reading at the first match, and pipefail would then report the writer's SIGPIPE.
    [[ "$1" == *"$2"* ]] || fail "$3 (expected to find: $2)"
}

file_mode() {
    stat -c '%a' "$1" 2>/dev/null || stat -f '%Lp' "$1"
}

readonly CREDENTIALS_DIRECTORY="$work_directory/run/api-credentials"
readonly CREDENTIALS_FILE="$CREDENTIALS_DIRECTORY/credentials.json"
readonly TEST_COPY="$work_directory/refresh-api-credentials.sh"
sed \
    -e "s|readonly CREDENTIALS_DIRECTORY=\"/run/ec-portfolio/api-credentials\"|readonly CREDENTIALS_DIRECTORY=\"$CREDENTIALS_DIRECTORY\"|" \
    -e 's/^    (( EUID == 0 )) || fail "Root privileges are required\."$/    : # Root is covered by the static contract./' \
    -e 's/install -d -o root -g "$API_GROUP_ID"/install -d/' \
    -e 's/^    chown "root:$API_GROUP_ID" "$new_file"$/    : # The owner is covered by the static contract./' \
    "$SOURCE" >"$TEST_COPY"
[[ "$(diff "$SOURCE" "$TEST_COPY" | grep -c '^>')" == 4 ]] || fail "The test copy must differ in exactly four lines."

mkdir -p "$work_directory/bin"
cat >"$work_directory/bin/aws" <<'MOCK'
#!/usr/bin/env bash
set -uo pipefail
printf '%s\n' "aws $*" >>"$AWS_CALL_LOG"
case "$1 $2" in
"sts get-caller-identity")
    [[ "${MOCK_IDENTITY-000000000000}" != "fail" ]] || exit 254
    printf '%s\n' "${MOCK_IDENTITY-000000000000}"
    ;;
"sts assume-role")
    case "${MOCK_ASSUME_ROLE-ok}" in
    ok) printf '%s\n' "$MOCK_ANSWER" ;;
    denied)
        printf 'An error occurred (AccessDenied) when calling the AssumeRole operation\n' >&2
        exit 254
        ;;
    # Half an answer, then an error: what a lost connection leaves behind.
    cut)
        printf '%s' "${MOCK_ANSWER:0:60}"
        exit 255
        ;;
    esac
    ;;
*) exit 64 ;;
esac
MOCK
chmod 755 "$work_directory/bin/aws"

# What `aws sts assume-role --query Credentials --output json` prints.
answer() {
    printf '{\n    "AccessKeyId": "%s",\n    "SecretAccessKey": "%s",\n    "SessionToken": "%s",\n    "Expiration": "%s"\n}' \
        "${1-$MOCK_ACCESS_KEY}" "$MOCK_SECRET_KEY" "$MOCK_SESSION_TOKEN" "2030-01-01T00:00:00+00:00"
}

run_status=0
run_output=""
run_refresh() {
    : >"$work_directory/aws.log"
    run_status=0
    run_output="$(env PATH="$work_directory/bin:$PATH" AWS_CALL_LOG="$work_directory/aws.log" \
        MOCK_ANSWER="$(answer)" "$@" bash "$TEST_COPY" 2>&1)" || run_status=$?
    for value in "$MOCK_ACCESS_KEY" "$MOCK_SECRET_KEY" "$MOCK_SESSION_TOKEN"; do
        printf '%s\n%s' "$run_output" "$(cat "$work_directory/aws.log")" | grep -Fq -- "$value" &&
            fail "A credential was printed or passed as an argument."
    done
    [[ -z "$(find "$work_directory/run" -name '.credentials.*' 2>/dev/null)" ]] ||
        fail "A temporary credentials file was left behind."
}

make_old() {
    touch -t 202001010000 "$CREDENTIALS_FILE"
}

# --- the first run after a boot: no directory yet ---------------------------
run_refresh
((run_status == 0)) || fail "The first run must succeed: $run_output"
[[ "$(cat "$CREDENTIALS_FILE")" == "$(answer)" ]] || fail "The file must be the answer of AssumeRole."
[[ "$(file_mode "$CREDENTIALS_FILE")" == 440 ]] || fail "The file must be readable by the API's group only."
[[ "$(file_mode "$CREDENTIALS_DIRECTORY")" == 750 ]] || fail "The directory must be closed to others."
expected_calls="aws sts get-caller-identity --query Account --output text --region ap-northeast-1 --cli-connect-timeout 5 --cli-read-timeout 10
aws sts assume-role --role-arn arn:aws:iam::000000000000:role/ec-portfolio-demo-api-task --role-session-name on-demand-api --duration-seconds 3600 --query Credentials --output json --region ap-northeast-1 --cli-connect-timeout 5 --cli-read-timeout 10"
[[ "$(cat "$work_directory/aws.log")" == "$expected_calls" ]] || fail "The calls must be exactly the reviewed ones."

# --- a recent file: no call at all ------------------------------------------
run_refresh MOCK_ASSUME_ROLE=denied
((run_status == 0)) || fail "A recent file must need nothing."
[[ ! -s "$work_directory/aws.log" ]] || fail "A recent file must cost no AWS call: the timer runs every minute."

# --- an old file is replaced, by a new file -----------------------------------
make_old
inode_before="$(ls -i "$CREDENTIALS_FILE" | awk '{print $1}')"
run_refresh MOCK_ANSWER="$(answer MOCK-second-key)"
((run_status == 0)) || fail "An old file must be renewed: $run_output"
grep -Fq 'MOCK-second-key' "$CREDENTIALS_FILE" || fail "The new credentials must be in the file."
[[ "$(ls -i "$CREDENTIALS_FILE" | awk '{print $1}')" != "$inode_before" ]] ||
    fail "The file must be replaced by a rename, not rewritten while the API may read it."

# --- every failure keeps the previous file, and stays due for the next minute ---
before="$(cat "$CREDENTIALS_FILE")"
for case_values in \
    "MOCK_IDENTITY=fail|Unable to resolve the AWS account." \
    "MOCK_IDENTITY=None|The resolved AWS account id does not match" \
    "MOCK_ASSUME_ROLE=denied|Unable to assume ec-portfolio-demo-api-task" \
    "MOCK_ASSUME_ROLE=cut|Unable to assume ec-portfolio-demo-api-task" \
    "MOCK_ANSWER=null|The answer of AssumeRole is incomplete" \
    "MOCK_ANSWER=|The answer of AssumeRole is incomplete"; do
    IFS='|' read -r override expected <<<"$case_values"
    make_old
    run_refresh "$override"
    ((run_status != 0)) || fail "$override must fail."
    assert_contains "$run_output" "$expected" "$override must name the problem."
    [[ "$(cat "$CREDENTIALS_FILE")" == "$before" ]] || fail "$override must keep the previous file."
    run_refresh
    [[ -s "$work_directory/aws.log" ]] || fail "$override: the next run must try again."
    before="$(cat "$CREDENTIALS_FILE")"
done

# One missing or empty field is enough: the API refuses such a file.
for field in AccessKeyId SecretAccessKey SessionToken Expiration; do
    for broken in "$(answer | sed "s/\"$field\"/\"Other\"/")" "$(answer | sed "s/\"$field\": \"[^\"]*\"/\"$field\": \"\"/")"; do
        make_old
        run_refresh MOCK_ANSWER="$broken"
        ((run_status != 0)) || fail "An answer without $field must be refused."
        [[ "$(cat "$CREDENTIALS_FILE")" == "$before" ]] || fail "An answer without $field must keep the previous file."
    done
done

# --- an argument is refused, and so is another user --------------------------
output="$(env PATH="$work_directory/bin:$PATH" AWS_CALL_LOG="$work_directory/aws.log" bash "$TEST_COPY" now 2>&1)" &&
    fail "An argument must be refused."
assert_contains "$output" "does not accept arguments" "The refusal must say why."
if ((EUID != 0)); then
    output="$(bash "$SOURCE" 2>&1)" && fail "Another user than root must be refused."
    assert_contains "$output" "Root privileges are required" "The refusal must say why."
fi

# --- the values the test copy replaced ----------------------------------------
contents="$(cat "$SOURCE")"
for required in '(( EUID == 0 ))' 'umask 077' 'install -d -o root -g "$API_GROUP_ID" -m 0750 "$CREDENTIALS_DIRECTORY"' \
    'chown "root:$API_GROUP_ID" "$new_file"' 'chmod 0440 "$new_file"' \
    'readonly CREDENTIALS_DIRECTORY="/run/ec-portfolio/api-credentials"' 'readonly API_GROUP_ID=10001'; do
    assert_contains "$contents" "$required" "The script must keep its contract."
done
assert_contains "$(cat "$DEPLOY_API_SCRIPT")" 'readonly API_CREDENTIALS_DIRECTORY="/run/ec-portfolio/api-credentials"' \
    "deploy-api.sh must mount the directory this script writes to."
assert_contains "$(cat "$DEPLOY_API_SCRIPT")" 'readonly API_GROUP_ID=10001' "Both scripts must use the API's group."
grep -Eq '^USER 10001(:10001)?$' "$SCRIPT_DIRECTORY/../../../apps/api/Dockerfile" ||
    fail "The API's image must still run as 10001."
grep -Fq 'api_task_role_name = "${local.name_prefix}-api-task"' "$STORAGE_FILE" ||
    fail "The role's name must be the one Terraform creates."

printf '[api-credentials-test] PASS\n'
