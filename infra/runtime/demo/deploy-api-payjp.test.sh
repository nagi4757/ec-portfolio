#!/usr/bin/env bash

# PAY.JP test mode in deploy-api.sh: the inputs it accepts, the two
# SecureString reads, the env file lines, and that no message carries a value.
#
# deploy-api.sh is sourced (its guard runs no deployment) in a subshell per
# case, with its traps cleared and a fake aws first on PATH. Every value here
# is a MOCK with the shape of a PAY.JP test value; nothing is sent anywhere.

set -euo pipefail

readonly SCRIPT_DIRECTORY="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
readonly DEPLOY_API_SCRIPT="$SCRIPT_DIRECTORY/deploy-api.sh"

readonly MOCK_SECRET_KEY="sk_test_MOCK0000000000000000"
readonly MOCK_WEBHOOK_TOKEN="MOCK-webhook-token-0000"
readonly MOCK_PUBLIC_KEY="pk_test_MOCK0000000000000000"

work_directory="$(mktemp -d /tmp/ec-portfolio-deploy-api-payjp-test.XXXXXX)"
trap 'rm -rf -- "$work_directory"' EXIT

fail() {
    printf '[deploy-api-payjp-test] FAIL: %s\n' "$*" >&2
    exit 1
}

mkdir -p "$work_directory/bin"
cat >"$work_directory/bin/aws" <<'MOCK'
#!/usr/bin/env bash
set -uo pipefail
printf '%s\n' "aws $*" >>"$AWS_CALL_LOG"
name=""
previous=""
for argument in "$@"; do
    [[ "$previous" == "--name" ]] && name="$argument"
    previous="$argument"
done
case "$name" in
/ec-portfolio/demo/payjp/secret-key) value="$MOCK_AWS_SECRET_KEY" ;;
/ec-portfolio/demo/payjp/webhook-token) value="$MOCK_AWS_WEBHOOK_TOKEN" ;;
*) printf 'unexpected parameter\n' >&2; exit 64 ;;
esac
if [[ "$value" == "fail" ]]; then
    printf 'An error occurred (ThrottlingException) when calling the GetParameter operation\n' >&2
    exit 254
fi
printf '%s\n' "$value"
MOCK
chmod +x "$work_directory/bin/aws"

# Runs one case in a sourced subshell. Prints the case's stdout and stderr; the
# status is the subshell's.
run_case() {
    local body="$1"
    : >"$work_directory/aws.log"
    (
        export PATH="$work_directory/bin:$PATH"
        export AWS_CALL_LOG="$work_directory/aws.log"
        export MOCK_AWS_SECRET_KEY="${MOCK_AWS_SECRET_KEY-$MOCK_SECRET_KEY}"
        export MOCK_AWS_WEBHOOK_TOKEN="${MOCK_AWS_WEBHOOK_TOKEN-$MOCK_WEBHOOK_TOKEN}"
        # shellcheck source=deploy-api.sh
        source "$DEPLOY_API_SCRIPT"
        trap - EXIT INT TERM
        ecr_region="ap-northeast-1"
        eval "$body"
    ) 2>&1
}

expect_refusal() {
    local description="$1" body="$2" message="$3" output status=0
    output="$(run_case "$body")" || status=$?
    (( status != 0 )) || fail "$description: accepted."
    printf '%s' "$output" | grep -Fq -- "$message" || fail "$description: refused without '$message': $output"
    for value in "$MOCK_SECRET_KEY" "$MOCK_WEBHOOK_TOKEN" "${MOCK_AWS_SECRET_KEY-}" "${MOCK_AWS_WEBHOOK_TOKEN-}"; do
        [[ -z "$value" || "$value" == "fail" ]] && continue
        printf '%s' "$output" | grep -Fq -- "$value" && fail "$description: the message printed a secret value."
    done
    return 0
}

# --- The mock provider: no PAY.JP read, no PAY.JP line ---------------------
output="$(run_case 'PAYMENT_PROVIDER=""; validate_payment_inputs; load_payjp_secrets; payjp_runtime_environment')"
[[ -z "$output" ]] || fail "The mock provider printed PAY.JP lines: $output"
[[ ! -s "$work_directory/aws.log" ]] || fail "The mock provider read a PAY.JP parameter."

output="$(run_case 'unset PAYMENT_PROVIDER; validate_payment_inputs; load_payjp_secrets; payjp_runtime_environment')"
[[ -z "$output" ]] || fail "An unset provider printed PAY.JP lines: $output"

# --- PAY.JP test mode: both secrets decrypted, the exact env file lines -----
output="$(run_case "PAYMENT_PROVIDER=payjp; PAYJP_PUBLIC_KEY=$MOCK_PUBLIC_KEY; PAYJP_NEW_CHECKOUTS_ENABLED=false
validate_payment_inputs; load_payjp_secrets >/dev/null; payjp_runtime_environment")"
expected="APP_PAYMENT_PROVIDER=payjp
APP_PAYMENT_PAYJP_MODE=test
APP_PAYMENT_PAYJP_DEMOTESTENABLED=true
APP_PAYMENT_PAYJP_PUBLICKEY=$MOCK_PUBLIC_KEY
APP_PAYMENT_PAYJP_NEWCHECKOUTSENABLED=false
APP_PAYMENT_PAYJP_SECRETKEY=$MOCK_SECRET_KEY
APP_PAYMENT_PAYJP_WEBHOOKTOKEN=$MOCK_WEBHOOK_TOKEN"
[[ "$output" == "$expected" ]] || fail "PAY.JP test mode wrote other env file lines."
[[ "$(grep -c -- '--with-decryption' "$work_directory/aws.log")" == 2 ]] ||
    fail "Both PAY.JP secrets must be read with --with-decryption."
grep -Fq -- '--name /ec-portfolio/demo/payjp/secret-key' "$work_directory/aws.log" ||
    fail "The secret key must come from its reviewed parameter."
grep -Fq -- '--name /ec-portfolio/demo/payjp/webhook-token' "$work_directory/aws.log" ||
    fail "The webhook token must come from its reviewed parameter."

output="$(run_case "PAYMENT_PROVIDER=payjp; PAYJP_PUBLIC_KEY=$MOCK_PUBLIC_KEY; PAYJP_NEW_CHECKOUTS_ENABLED=true
load_payjp_secrets")"
printf '%s' "$output" | grep -Fq -- "$MOCK_SECRET_KEY" && fail "Reading the secrets printed the secret key."
printf '%s' "$output" | grep -Fq -- "$MOCK_WEBHOOK_TOKEN" && fail "Reading the secrets printed the webhook token."

# The env file gets the PAY.JP lines from this one function.
grep -Eq '^    payjp_runtime_environment >>"\$runtime_environment_file"$' "$DEPLOY_API_SCRIPT" ||
    fail "write_runtime_environment must append payjp_runtime_environment to the env file."

# --- The inputs refused before any AWS call ---------------------------------
valid_inputs="PAYMENT_PROVIDER=payjp; PAYJP_PUBLIC_KEY=$MOCK_PUBLIC_KEY; PAYJP_NEW_CHECKOUTS_ENABLED=true"
expect_refusal "An unknown provider" "PAYMENT_PROVIDER=stripe; validate_payment_inputs" "PAYMENT_PROVIDER must be empty or payjp."
expect_refusal "A live public key" "$valid_inputs; PAYJP_PUBLIC_KEY=pk_live_MOCK0000; validate_payment_inputs" "PAYJP_PUBLIC_KEY must be a PAY.JP test public key."
expect_refusal "No public key" "$valid_inputs; PAYJP_PUBLIC_KEY=; validate_payment_inputs" "PAYJP_PUBLIC_KEY must be a PAY.JP test public key."
expect_refusal "No new-checkout switch" "$valid_inputs; unset PAYJP_NEW_CHECKOUTS_ENABLED; validate_payment_inputs" "PAYJP_NEW_CHECKOUTS_ENABLED must be true or false."
expect_refusal "Another switch value" "$valid_inputs; PAYJP_NEW_CHECKOUTS_ENABLED=yes; validate_payment_inputs" "PAYJP_NEW_CHECKOUTS_ENABLED must be true or false."

# --- The secrets refused, by name and never by value ------------------------
MOCK_AWS_SECRET_KEY="sk_live_MOCK0000000000000000" expect_refusal "A live secret key" \
    "$valid_inputs; load_payjp_secrets" "The PAY.JP secret key parameter does not hold a PAY.JP test secret key."
MOCK_AWS_SECRET_KEY="$MOCK_PUBLIC_KEY" expect_refusal "A public key stored as the secret key" \
    "$valid_inputs; load_payjp_secrets" "The PAY.JP secret key parameter does not hold a PAY.JP test secret key."
MOCK_AWS_WEBHOOK_TOKEN="MOCK-short" expect_refusal "A short webhook token" \
    "$valid_inputs; load_payjp_secrets" "The PAY.JP webhook token parameter does not hold a usable webhook token."
MOCK_AWS_WEBHOOK_TOKEN="$MOCK_SECRET_KEY" expect_refusal "The secret key stored as the webhook token" \
    "$valid_inputs; load_payjp_secrets" "The PAY.JP webhook token parameter does not hold a usable webhook token."
MOCK_AWS_WEBHOOK_TOKEN="MOCK-webhook token-0000" expect_refusal "A webhook token with a space" \
    "$valid_inputs; load_payjp_secrets" "The PAY.JP webhook token parameter does not hold a usable webhook token."
MOCK_AWS_SECRET_KEY="fail" expect_refusal "A failed secret key read" \
    "$valid_inputs; load_payjp_secrets" "Unable to read the PAY.JP secret key parameter."
MOCK_AWS_WEBHOOK_TOKEN="fail" expect_refusal "A failed webhook token read" \
    "$valid_inputs; load_payjp_secrets" "Unable to read the PAY.JP webhook token parameter."

printf '[deploy-api-payjp-test] PASS\n'
