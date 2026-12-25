#!/usr/bin/env bash

set -euo pipefail

readonly SCRIPT_DIRECTORY="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
readonly WRAPPER_SCRIPT="$SCRIPT_DIRECTORY/deploy-api-from-ssm.sh"
# The real deploy-api.sh answers the wrapper's settings digest request, so the
# wrapper is tested against the digest a deployment labels its container with.
readonly REAL_DEPLOY_API_SCRIPT="$SCRIPT_DIRECTORY/deploy-api.sh"

readonly DESIRED_SHA="5482d650d8cdc22dadc8b3ac96c056d2c8713afb"
readonly PREVIOUS_SHA="799fddbfa5ed7f663182347f6291163fc4f57983"
readonly ACCOUNT_ID="000000000000"
readonly EXPECTED_REFERENCE="$ACCOUNT_ID.dkr.ecr.ap-northeast-1.amazonaws.com/ec-portfolio-demo-api:$DESIRED_SHA"
readonly EXPECTED_CORS="http://127.0.0.1:5174,http://127.0.0.1:5173,https://d39sletn97e89c.cloudfront.net,https://d1ap338mlg8v7d.cloudfront.net"
readonly LAST_KNOWN_GOOD_PARAMETER="/ec-portfolio/demo/deploy/last-known-good-image-sha"

work_directory=""

cleanup() {
    local exit_code=$?
    trap - EXIT
    if [[ -n "$work_directory" && "$work_directory" == /tmp/ec-portfolio-deploy-ssm-test.* ]]; then
        rm -rf -- "$work_directory"
    fi
    exit "$exit_code"
}

trap cleanup EXIT

fail() {
    printf '[deploy-from-ssm-test] FAIL: %s\n' "$*" >&2
    exit 1
}

assert_contains() {
    [[ "$1" == *"$2"* ]] || fail "$3 (expected to find: $2)"
}

assert_absent() {
    [[ "$1" == *"$2"* ]] && fail "$3 (unexpectedly found: $2)"
    return 0
}

assert_count() {
    local haystack="$1"
    local needle="$2"
    local expected="$3"
    local description="$4"
    local actual

    actual="$(printf '%s\n' "$haystack" | grep -Fc -- "$needle" || true)"
    [[ "$actual" -eq "$expected" ]] ||
        fail "$description (expected $expected occurrences of '$needle', found $actual)"
}

install_mocks() {
    local mock_directory="$work_directory/bin"

    mkdir -p "$mock_directory"

    cat >"$mock_directory/aws" <<'MOCK'
#!/usr/bin/env bash
set -euo pipefail
printf '%s\n' "aws $*" >>"$MOCK_CALL_LOG"

parameter_name=""
previous=""
for argument in "$@"; do
    [[ "$previous" != "--name" ]] || parameter_name="$argument"
    previous="$argument"
done

if [[ -n "${MOCK_MISSING_PARAMETER-}" && "$parameter_name" == "${MOCK_MISSING_PARAMETER}" ]]; then
    printf 'An error occurred (ParameterNotFound)\n' >&2
    exit 254
fi

case "${1-} ${2-}" in
    "sts get-caller-identity")
        printf '%s\n' "${MOCK_ACCOUNT:-000000000000}"
        ;;
    "ssm get-parameter")
        case "$parameter_name" in
            */deploy/desired-image-sha) printf '%s\n' "${MOCK_DESIRED-}" ;;
            */deploy/last-known-good-image-sha) printf '%s\n' "${MOCK_LKG-}" ;;
            */runtime/db-host) printf '%s\n' "${MOCK_DB_HOST-}" ;;
            */runtime/db-port) printf '%s\n' "${MOCK_DB_PORT-}" ;;
            */runtime/db-name) printf '%s\n' "${MOCK_DB_NAME-}" ;;
            */runtime/db-username) printf '%s\n' "${MOCK_DB_USERNAME-}" ;;
            */runtime/cors-allowed-origins) printf '%s\n' "${MOCK_CORS-}" ;;
            *)
                printf 'unexpected parameter: %s\n' "$parameter_name" >&2
                exit 64
                ;;
        esac
        ;;
    "ssm put-parameter")
        exit "${MOCK_PUT_PARAMETER_STATUS:-0}"
        ;;
    "ecs describe-services")
        case "${MOCK_SERVICE_READ-}" in
            "") printf 'arn:aws:ecs:ap-northeast-1:000000000000:task-definition/ec-portfolio-demo-api:7\n' ;;
            denied)
                printf 'An error occurred (AccessDeniedException) when calling the DescribeServices operation: not authorized\n' >&2
                exit 254
                ;;
            *) printf '%s\n' "$MOCK_SERVICE_READ" ;;
        esac
        ;;
    "ecs describe-task-definition")
        case "${MOCK_REVISION_READ-}" in
            "") ;;
            denied)
                printf 'An error occurred (AccessDeniedException) when calling the DescribeTaskDefinition operation: not authorized\n' >&2
                exit 254
                ;;
            throttled)
                printf 'An error occurred (ThrottlingException) when calling the DescribeTaskDefinition operation: Rate exceeded\n' >&2
                exit 254
                ;;
            *) printf '%s\n' "$MOCK_REVISION_READ"; exit 0 ;;
        esac
        # As --output text prints [name, value] pairs. An unset MOCK value is a setting the revision does not have.
        printf '%s\t%s\n' JAVA_TOOL_OPTIONS "-XX:MaxRAMPercentage=50 -XX:+UseSerialGC" SPRING_PROFILES_ACTIVE demo
        [[ -z "${MOCK_CART_STORE+set}" ]] || printf 'APP_CART_STORE\t%s\n' "$MOCK_CART_STORE"
        [[ -z "${MOCK_RECEIPT_STORAGE+set}" ]] || printf 'APP_RECEIPT_STORAGE\t%s\n' "$MOCK_RECEIPT_STORAGE"
        [[ -z "${MOCK_RECEIPT_BUCKET+set}" ]] || printf 'APP_RECEIPT_S3_BUCKET\t%s\n' "$MOCK_RECEIPT_BUCKET"
        if [[ -n "${MOCK_PAYMENT_PROVIDER+set}" ]]; then
            printf '%s\t%s\n' APP_PAYMENT_PROVIDER "$MOCK_PAYMENT_PROVIDER" \
                APP_PAYMENT_PAYJP_MODE "${MOCK_PAYJP_MODE-test}" APP_PAYMENT_PAYJP_DEMOTESTENABLED "${MOCK_PAYJP_DEMO-true}" \
                APP_PAYMENT_PAYJP_PUBLICKEY "${MOCK_PAYJP_PUBLIC_KEY-}" APP_PAYMENT_PAYJP_NEWCHECKOUTSENABLED "${MOCK_PAYJP_NEW_CHECKOUTS-}"
        fi
        # NAME=value pairs, separated by spaces.
        for pair in ${MOCK_AUTH_SETTINGS-}; do
            printf '%s\t%s\n' "${pair%%=*}" "${pair#*=}"
        done
        ;;
    *)
        printf 'unexpected aws invocation: %s\n' "$*" >&2
        exit 64
        ;;
esac
MOCK

    cat >"$mock_directory/docker" <<'MOCK'
#!/usr/bin/env bash
set -euo pipefail
printf '%s\n' "docker $*" >>"$MOCK_CALL_LOG"

case "${1-}" in
    container)
        [[ "${MOCK_CONTAINER_EXISTS:-true}" == "true" ]] || exit 1
        ;;
    inspect)
        case "${3-}" in
            *Config.Image*) printf '%s\n' "${MOCK_CONTAINER_IMAGE-}" ;;
            *State.Running*) printf '%s\n' "${MOCK_CONTAINER_RUNNING:-true}" ;;
            # Docker prints <no value> for a label the container does not have.
            *config-digest*) printf '%s\n' "${MOCK_CONTAINER_CONFIG_DIGEST-<no value>}" ;;
            *)
                printf 'unexpected inspect format: %s\n' "${3-}" >&2
                exit 64
                ;;
        esac
        ;;
    *)
        printf 'unexpected docker invocation: %s\n' "$*" >&2
        exit 64
        ;;
esac
MOCK

    cat >"$mock_directory/curl" <<'MOCK'
#!/usr/bin/env bash
set -euo pipefail
printf '%s\n' "curl $*" >>"$MOCK_CALL_LOG"
[[ "${MOCK_READINESS:-up}" == "up" ]] || exit 22
printf '{"status":"UP","groups":["readiness"]}\n'
MOCK

    # flock is Linux only, so the lock contract is exercised through a mock that
    # reports whether the non-blocking acquisition succeeded.
    cat >"$mock_directory/flock" <<'MOCK'
#!/usr/bin/env bash
set -euo pipefail
printf '%s\n' "flock $*" >>"$MOCK_CALL_LOG"
exit "${MOCK_FLOCK_STATUS:-0}"
MOCK

    # Records the requested interval instead of waiting, so the readiness budget
    # is asserted on real behaviour without the test having to sleep for it.
    cat >"$mock_directory/sleep" <<'MOCK'
#!/usr/bin/env bash
set -euo pipefail
printf '%s\n' "sleep $*" >>"$MOCK_CALL_LOG"
MOCK

    cat >"$mock_directory/deploy-api-stub.sh" <<'MOCK'
#!/usr/bin/env bash
set -euo pipefail
if [[ "${1-}" == "--print-config-digest" ]]; then
    printf '%s\n' "settings-digest-request" >>"$MOCK_CALL_LOG"
    case "${MOCK_DIGEST_MODE:-real}" in
        real) exec bash "$REAL_DEPLOY_API_SCRIPT" --print-config-digest ;;
        malformed) printf 'not-a-digest\n' ;;
        *) exit 1 ;;
    esac
    exit 0
fi
printf '%s\n' "deploy-api $*" >>"$MOCK_CALL_LOG"
{
    printf 'IMAGE_REF=%s\n' "${IMAGE_REF-}"
    printf 'DB_HOST=%s\n' "${DB_HOST-}"
    printf 'DB_PORT=%s\n' "${DB_PORT-}"
    printf 'DB_NAME=%s\n' "${DB_NAME-}"
    printf 'DB_USERNAME=%s\n' "${DB_USERNAME-}"
    printf 'APP_CORS_ALLOWED_ORIGINS=%s\n' "${APP_CORS_ALLOWED_ORIGINS-}"
    printf 'DB_PASSWORD_PRESENT=%s\n' "${DB_PASSWORD+yes}"
    printf 'APP_AUTH_JWT_SECRET_PRESENT=%s\n' "${APP_AUTH_JWT_SECRET+yes}"
    printf 'PAYMENT_PROVIDER=%s\n' "${PAYMENT_PROVIDER-unset}"
    printf 'PAYJP_PUBLIC_KEY=%s\n' "${PAYJP_PUBLIC_KEY-unset}"
    printf 'PAYJP_NEW_CHECKOUTS_ENABLED=%s\n' "${PAYJP_NEW_CHECKOUTS_ENABLED-unset}"
    printf 'CART_STORE=%s\n' "${CART_STORE-unset}"
    printf 'RECEIPT_STORAGE=%s\n' "${RECEIPT_STORAGE-unset}"
    printf 'RECEIPT_BUCKET=%s\n' "${RECEIPT_BUCKET-unset}"
    printf 'APP_AUTH_SETTINGS=%s\n' "${APP_AUTH_SETTINGS-unset}"
} >"$DEPLOY_ENV_LOG"
exit "${MOCK_DEPLOY_STATUS:-0}"
MOCK

    chmod 755 "$mock_directory"/aws "$mock_directory"/docker "$mock_directory"/curl \
        "$mock_directory"/flock "$mock_directory"/sleep "$mock_directory"/deploy-api-stub.sh
    PATH="$mock_directory:$PATH"
    export PATH
}

run_wrapper() {
    MOCK_CALL_LOG="$work_directory/calls.log"
    DEPLOY_ENV_LOG="$work_directory/deploy-env.log"
    : >"$MOCK_CALL_LOG"
    : >"$DEPLOY_ENV_LOG"
    export MOCK_CALL_LOG DEPLOY_ENV_LOG

    env \
        DEPLOY_API_SCRIPT="$work_directory/bin/deploy-api-stub.sh" \
        REAL_DEPLOY_API_SCRIPT="$REAL_DEPLOY_API_SCRIPT" \
        MOCK_CONTAINER_CONFIG_DIGEST="$DEFAULT_CONFIG_DIGEST" \
        DEPLOY_LOCK_FILE="$work_directory/deploy.lock" \
        MOCK_DESIRED="$DESIRED_SHA" \
        MOCK_ACCOUNT="$ACCOUNT_ID" \
        MOCK_DB_HOST="demo-db.ap-northeast-1.rds.amazonaws.com" \
        MOCK_DB_PORT="3306" \
        MOCK_DB_NAME="ecportfolio" \
        MOCK_DB_USERNAME="ecadmin" \
        MOCK_CORS="$EXPECTED_CORS" \
        MOCK_LKG="$PREVIOUS_SHA" \
        MOCK_CART_STORE="valkey" \
        MOCK_RECEIPT_STORAGE="none" \
        MOCK_RECEIPT_BUCKET="demo-receipts-0000" \
        MOCK_CONTAINER_IMAGE="$ACCOUNT_ID.dkr.ecr.ap-northeast-1.amazonaws.com/ec-portfolio-demo-api:$PREVIOUS_SHA" \
        "$@" \
        bash "$WRAPPER_SCRIPT"
}

# The settings digest the real deploy-api.sh prints for run_wrapper's default
# settings, with VAR=value overrides. No AWS or Docker call is expected.
config_digest_of() {
    env \
        DB_HOST="demo-db.ap-northeast-1.rds.amazonaws.com" \
        DB_PORT="3306" \
        DB_NAME="ecportfolio" \
        DB_USERNAME="ecadmin" \
        APP_CORS_ALLOWED_ORIGINS="$EXPECTED_CORS" \
        PAYMENT_PROVIDER="" \
        PAYJP_PUBLIC_KEY="" \
        PAYJP_NEW_CHECKOUTS_ENABLED="" \
        CART_STORE="valkey" \
        RECEIPT_STORAGE="none" \
        RECEIPT_BUCKET="demo-receipts-0000" \
        "$@" \
        bash "$REAL_DEPLOY_API_SCRIPT" --print-config-digest
}

work_directory="$(mktemp -d /tmp/ec-portfolio-deploy-ssm-test.XXXXXX)"
install_mocks

# A container labelled with this digest runs run_wrapper's default settings.
MOCK_CALL_LOG="$work_directory/calls.log"
: >"$MOCK_CALL_LOG"
export MOCK_CALL_LOG
DEFAULT_CONFIG_DIGEST="$(config_digest_of)" || fail "The default settings digest must be computable."
[[ "$DEFAULT_CONFIG_DIGEST" =~ ^[0-9a-f]{64}$ ]] || fail "The settings digest must be 64 lowercase hex characters."
readonly DEFAULT_CONFIG_DIGEST

# --- a new release is deployed and recorded ---------------------------------
output="$(run_wrapper 2>&1)" || fail "A new desired release must deploy."
assert_contains "$output" "Deploying $DESIRED_SHA" "The wrapper must deploy the desired release."
assert_contains "$output" "Recording $DESIRED_SHA" "The wrapper must record the last known good image."

deploy_env="$(cat "$work_directory/deploy-env.log")"
assert_contains "$deploy_env" "IMAGE_REF=$EXPECTED_REFERENCE" "The ECR reference must be exact."
assert_contains "$deploy_env" "DB_HOST=demo-db.ap-northeast-1.rds.amazonaws.com" "DB_HOST must be passed."
assert_contains "$deploy_env" "DB_PORT=3306" "DB_PORT must be passed."
assert_contains "$deploy_env" "DB_NAME=ecportfolio" "DB_NAME must be passed."
assert_contains "$deploy_env" "DB_USERNAME=ecadmin" "DB_USERNAME must be passed."
assert_contains "$deploy_env" "APP_CORS_ALLOWED_ORIGINS=$EXPECTED_CORS" \
    "The four origin Phase 5C allowlist must be passed verbatim."
assert_contains "$deploy_env" "DB_PASSWORD_PRESENT=" "The wrapper must not set DB_PASSWORD."
assert_contains "$deploy_env" "APP_AUTH_JWT_SECRET_PRESENT=" "The wrapper must not set APP_AUTH_JWT_SECRET."

calls="$(cat "$work_directory/calls.log")"
assert_contains "$calls" "put-parameter --region ap-northeast-1 --name $LAST_KNOWN_GOOD_PARAMETER --value $DESIRED_SHA --type String --overwrite" \
    "The last known good image SHA must be recorded exactly once."
assert_absent "$calls" "--with-decryption" "The wrapper must never decrypt a SecureString."
assert_absent "$calls" "master-password" "The wrapper must never read the database password."
assert_absent "$calls" "auth-jwt-secret" "The wrapper must never read the JWT secret."

# --- an already converged and recorded host is a no-op ----------------------
output="$(run_wrapper MOCK_CONTAINER_IMAGE="$EXPECTED_REFERENCE" MOCK_READINESS=up \
    MOCK_LKG="$DESIRED_SHA" 2>&1)" ||
    fail "A converged healthy host must succeed."
assert_contains "$output" "Nothing to deploy" "A converged host must report a no-op."
calls="$(cat "$work_directory/calls.log")"
assert_absent "$calls" "deploy-api" "A no-op must not run the deployment script."
assert_absent "$calls" "put-parameter" "A no-op must not rewrite deployment state."

# --- a converged host with a stale rollback reference heals itself -----------
output="$(run_wrapper MOCK_CONTAINER_IMAGE="$EXPECTED_REFERENCE" MOCK_READINESS=up \
    MOCK_LKG="$PREVIOUS_SHA" 2>&1)" ||
    fail "A converged host with a stale rollback reference must reconcile and succeed."
assert_contains "$output" "last known good image is still $PREVIOUS_SHA" \
    "The wrapper must report the stale rollback reference."
assert_contains "$output" "reconciled to $DESIRED_SHA" "The wrapper must report the reconciliation."
assert_absent "$output" "Nothing to deploy" "A reconciling run is not a plain no-op."
calls="$(cat "$work_directory/calls.log")"
assert_absent "$calls" "deploy-api" "Reconciliation must never redeploy."
assert_count "$calls" "put-parameter" 1 "Reconciliation must write the rollback reference exactly once."
assert_contains "$calls" "put-parameter --region ap-northeast-1 --name $LAST_KNOWN_GOOD_PARAMETER --value $DESIRED_SHA --type String --overwrite" \
    "Reconciliation must record the desired release."

# --- a failed reconciliation write fails closed without redeploying ----------
output="$(run_wrapper MOCK_CONTAINER_IMAGE="$EXPECTED_REFERENCE" MOCK_READINESS=up \
    MOCK_LKG="$PREVIOUS_SHA" MOCK_PUT_PARAMETER_STATUS=1 2>&1)" &&
    fail "A failed reconciliation write must fail the run."
assert_contains "$output" "could not be recorded" "The wrapper must report the failed write."
calls="$(cat "$work_directory/calls.log")"
assert_absent "$calls" "deploy-api" "A failed reconciliation must not redeploy."

# --- an unreadable rollback reference on the converged path fails closed -----
output="$(run_wrapper MOCK_CONTAINER_IMAGE="$EXPECTED_REFERENCE" MOCK_READINESS=up \
    MOCK_MISSING_PARAMETER="$LAST_KNOWN_GOOD_PARAMETER" 2>&1)" &&
    fail "An unreadable rollback reference must fail closed."
assert_contains "$output" "Unable to read" "The wrapper must report the unreadable parameter."
calls="$(cat "$work_directory/calls.log")"
assert_absent "$calls" "deploy-api" "An unreadable rollback reference must not redeploy."

# --- the desired release is present but unhealthy: fail closed ---------------
output="$(run_wrapper MOCK_CONTAINER_IMAGE="$EXPECTED_REFERENCE" MOCK_READINESS=down 2>&1)" &&
    fail "An unhealthy converged host must fail closed."
assert_contains "$output" "is not ready" "The wrapper must report the readiness failure."
calls="$(cat "$work_directory/calls.log")"
assert_absent "$calls" "deploy-api" "A readiness failure must not trigger a redeployment."
assert_absent "$calls" "put-parameter" "A readiness failure must not rewrite deployment state."
assert_absent "$calls" "last-known-good" "A readiness failure must not even reconcile the rollback reference."

output="$(run_wrapper MOCK_CONTAINER_IMAGE="$EXPECTED_REFERENCE" MOCK_CONTAINER_RUNNING=false 2>&1)" &&
    fail "A stopped container on the desired release must fail closed."
assert_contains "$output" "is not running" "The wrapper must report the stopped container."
calls="$(cat "$work_directory/calls.log")"
assert_absent "$calls" "deploy-api" "A stopped container must not trigger a redeployment."
assert_absent "$calls" "put-parameter" "A stopped container must not rewrite deployment state."

# --- a first deployment with no container present ---------------------------
output="$(run_wrapper MOCK_CONTAINER_EXISTS=false 2>&1)" ||
    fail "A missing container must not block the first deployment."
assert_contains "$output" "Deploying $DESIRED_SHA" "The first deployment must proceed."

# --- deployment failure must never advance the last known good image --------
output="$(run_wrapper MOCK_DEPLOY_STATUS=7 2>&1)" &&
    fail "A failed deployment must not succeed."
assert_contains "$output" "failed with exit code 7" "The wrapper must surface the deployment exit code."
assert_contains "$output" "last known good image SHA is left unchanged" \
    "The wrapper must state that the rollback reference is untouched."
calls="$(cat "$work_directory/calls.log")"
assert_absent "$calls" "put-parameter" "A failed deployment must not record a last known good image."

status=0
run_wrapper MOCK_DEPLOY_STATUS=7 >/dev/null 2>&1 || status=$?
[[ "$status" -eq 7 ]] || fail "The wrapper must preserve the deployment exit code (got $status)."

# --- desired image SHA validation -------------------------------------------
for invalid_sha in "latest" "5482D650D8CDC22DADC8B3AC96C056D2C8713AFB" "5482d65" ""; do
    run_wrapper MOCK_DESIRED="$invalid_sha" >/dev/null 2>&1 &&
        fail "The desired image SHA must be rejected: '$invalid_sha'"
    calls="$(cat "$work_directory/calls.log")"
    assert_absent "$calls" "deploy-api" "An invalid desired SHA must not deploy."
done

output="$(run_wrapper MOCK_MISSING_PARAMETER="/ec-portfolio/demo/deploy/desired-image-sha" 2>&1)" &&
    fail "An unreadable desired image SHA must fail closed."
assert_contains "$output" "Unable to read" "The wrapper must report the unreadable parameter."

output="$(run_wrapper MOCK_ACCOUNT="12345" 2>&1)" &&
    fail "A malformed account id must fail closed."
assert_contains "$output" "AWS account id" "The wrapper must reject a malformed account id."

# --- runtime parameter validation -------------------------------------------
runtime_rejects() {
    local description="$1"
    local expected="$2"
    shift 2
    local rejected_output

    rejected_output="$(run_wrapper "$@" 2>&1)" && fail "$description must fail closed."
    assert_contains "$rejected_output" "$expected" "$description must be reported."
    calls="$(cat "$work_directory/calls.log")"
    assert_absent "$calls" "deploy-api" "$description must not deploy."
    assert_absent "$calls" "put-parameter" "$description must not rewrite deployment state."
}

runtime_rejects "A non numeric database port" "database port" MOCK_DB_PORT="three-three-zero-six"
runtime_rejects "An out of range database port" "between 1 and 65535" MOCK_DB_PORT="70000"
runtime_rejects "A malformed database host" "database host" MOCK_DB_HOST="demo db;rm -rf /"
runtime_rejects "A malformed database name" "database name" MOCK_DB_NAME="ec portfolio"
runtime_rejects "A malformed database username" "database username" MOCK_DB_USERNAME="ec-admin!"
runtime_rejects "An empty CORS allowlist" "returned no value" MOCK_CORS=""
runtime_rejects "A CORS entry without a scheme" "CORS allowlist" \
    MOCK_CORS="http://127.0.0.1:5174,d39sletn97e89c.cloudfront.net"
runtime_rejects "A missing runtime parameter" "Unable to read" \
    MOCK_MISSING_PARAMETER="/ec-portfolio/demo/runtime/db-name"

# --- the converged readiness budget ------------------------------------------
# The budget is observed through the number of readiness probes actually made
# and the interval actually requested, not by reading the constants back.
readiness_probe_count() {
    printf '%s\n' "$1" | grep -Fc "curl " || true
}

readiness_sleep_count() {
    printf '%s\n' "$1" | grep -Fc "sleep " || true
}

# A converged but unready host exhausts the whole budget before failing closed,
# which makes the probe count the budget itself.
run_unready_converged() {
    run_wrapper MOCK_CONTAINER_IMAGE="$EXPECTED_REFERENCE" MOCK_READINESS=down "$@"
}

# --- default contract is unchanged: 3 attempts, 2 second interval ------------
output="$(run_unready_converged 2>&1)" &&
    fail "An unready converged host must still fail closed by default."
calls="$(cat "$work_directory/calls.log")"
[[ "$(readiness_probe_count "$calls")" -eq 3 ]] ||
    fail "The default budget must probe exactly 3 times (got $(readiness_probe_count "$calls"))."
[[ "$(readiness_sleep_count "$calls")" -eq 3 ]] ||
    fail "The default budget must sleep exactly 3 times (got $(readiness_sleep_count "$calls"))."
assert_count "$calls" "sleep 2" 3 "The default interval must remain 2 seconds."
assert_absent "$calls" "deploy-api" "A readiness failure must not redeploy."
assert_absent "$calls" "put-parameter" "A readiness failure must not advance the last known good image."

# --- attempts override changes the number of probes --------------------------
output="$(run_unready_converged CONVERGED_READINESS_ATTEMPTS=7 2>&1)" &&
    fail "An unready converged host must fail closed regardless of the budget."
calls="$(cat "$work_directory/calls.log")"
[[ "$(readiness_probe_count "$calls")" -eq 7 ]] ||
    fail "An attempts override must probe exactly 7 times (got $(readiness_probe_count "$calls"))."
assert_count "$calls" "sleep 2" 7 "An attempts override must keep the default interval."
assert_contains "$output" "is not ready" "The readiness failure must still be reported."
assert_absent "$calls" "deploy-api" "A larger budget must not turn a readiness failure into a redeploy."
assert_absent "$calls" "put-parameter" "A larger budget must not advance the last known good image."

# --- interval override changes the requested sleep ---------------------------
output="$(run_unready_converged CONVERGED_READINESS_INTERVAL_SECONDS=5 2>&1)" &&
    fail "An unready converged host must fail closed with an interval override."
calls="$(cat "$work_directory/calls.log")"
assert_count "$calls" "sleep 5" 3 "An interval override must be used for every wait."
assert_absent "$calls" "sleep 2" "An interval override must replace the default interval."

# --- the Phase 5F-3b boot budget is expressible ------------------------------
output="$(run_unready_converged CONVERGED_READINESS_ATTEMPTS=36 \
    CONVERGED_READINESS_INTERVAL_SECONDS=5 2>&1)" &&
    fail "An unready converged host must fail closed with the boot budget."
calls="$(cat "$work_directory/calls.log")"
[[ "$(readiness_probe_count "$calls")" -eq 36 ]] ||
    fail "The boot budget must probe exactly 36 times (got $(readiness_probe_count "$calls"))."
assert_count "$calls" "sleep 5" 36 "The boot budget must wait 5 seconds between probes."

# --- a widened budget still reconciles a healthy converged host --------------
output="$(run_wrapper MOCK_CONTAINER_IMAGE="$EXPECTED_REFERENCE" MOCK_READINESS=up \
    MOCK_LKG="$PREVIOUS_SHA" CONVERGED_READINESS_ATTEMPTS=36 \
    CONVERGED_READINESS_INTERVAL_SECONDS=5 2>&1)" ||
    fail "A healthy converged host must reconcile with a widened budget."
assert_contains "$output" "reconciled to $DESIRED_SHA" "Reconciliation must still happen."
calls="$(cat "$work_directory/calls.log")"
[[ "$(readiness_probe_count "$calls")" -eq 1 ]] ||
    fail "A healthy host must stop probing after the first success (got $(readiness_probe_count "$calls"))."
assert_absent "$calls" "sleep " "A healthy host must not wait between probes."
assert_count "$calls" "put-parameter" 1 "Reconciliation must record the rollback reference exactly once."
assert_absent "$calls" "deploy-api" "Reconciliation must never redeploy."

# --- a widened budget does not weaken the drift path -------------------------
output="$(run_wrapper CONVERGED_READINESS_ATTEMPTS=36 \
    CONVERGED_READINESS_INTERVAL_SECONDS=5 2>&1)" ||
    fail "A drifted host must still deploy with a widened budget."
assert_contains "$output" "Deploying $DESIRED_SHA" "The drift path must still deploy."
calls="$(cat "$work_directory/calls.log")"
assert_contains "$calls" "deploy-api" "The drift path must run the deployment script."

# --- malformed budgets fail closed before anything else happens --------------
# Validation runs before the lock and before the first AWS call, so a bad value
# can never leave the deployment lock held while it is discovered.
budget_rejects() {
    local description="$1"
    local expected="$2"
    shift 2
    local rejected_output

    rejected_output="$(run_wrapper "$@" 2>&1)" && fail "$description must fail closed."
    assert_contains "$rejected_output" "$expected" "$description must be reported."
    calls="$(cat "$work_directory/calls.log")"
    assert_absent "$calls" "curl " "$description must not probe readiness."
    assert_absent "$calls" "flock" "$description must not take the deployment lock."
    assert_absent "$calls" "aws " "$description must not reach AWS."
    assert_absent "$calls" "deploy-api" "$description must not deploy."
}

for invalid_attempts in "0" "-1" "abc" "1.5" "" "03" "3 " " 3" "+3" "1e3"; do
    budget_rejects "An invalid attempts value '$invalid_attempts'" \
        "CONVERGED_READINESS_ATTEMPTS must be a positive integer" \
        CONVERGED_READINESS_ATTEMPTS="$invalid_attempts"
done

for invalid_interval in "0" "-1" "abc" "1.5" "" "02" "+2"; do
    budget_rejects "An invalid interval value '$invalid_interval'" \
        "CONVERGED_READINESS_INTERVAL_SECONDS must be a positive integer" \
        CONVERGED_READINESS_INTERVAL_SECONDS="$invalid_interval"
done

# --- the host deployment lock is taken before any state change ---------------
output="$(run_wrapper 2>&1)" || fail "A deployment must succeed when the lock is free."
calls="$(cat "$work_directory/calls.log")"
assert_contains "$calls" "flock --nonblock" "The lock must be acquired without waiting."
lock_line="$(printf '%s\n' "$calls" | grep -n -F "flock --nonblock" | head -n 1 | cut -d: -f1)"
deploy_line="$(printf '%s\n' "$calls" | grep -n -F "deploy-api" | head -n 1 | cut -d: -f1)"
[[ -n "$lock_line" && -n "$deploy_line" && "$lock_line" -lt "$deploy_line" ]] ||
    fail "The lock must be acquired before the deployment script runs."

# --- a busy lock fails closed and changes nothing ----------------------------
output="$(run_wrapper MOCK_FLOCK_STATUS=1 2>&1)" &&
    fail "A deployment must fail closed when the host lock is already held."
assert_contains "$output" "Another deployment is already running on this host" \
    "The busy lock must be reported."
assert_contains "$output" "Refusing to run concurrently" "The refusal must be explicit."
calls="$(cat "$work_directory/calls.log")"
assert_absent "$calls" "deploy-api" "A busy lock must not deploy."
assert_absent "$calls" "put-parameter" "A busy lock must not rewrite deployment state."
assert_absent "$calls" "get-parameter" "A busy lock must not even read deployment state."

# A converged host still writes the rollback reference, so it must lock too.
output="$(run_wrapper MOCK_CONTAINER_IMAGE="$EXPECTED_REFERENCE" MOCK_READINESS=up \
    MOCK_LKG="$PREVIOUS_SHA" MOCK_FLOCK_STATUS=1 2>&1)" &&
    fail "The reconcile only path must also respect the host lock."
assert_contains "$output" "Another deployment is already running on this host" \
    "The reconcile path must report the busy lock."
calls="$(cat "$work_directory/calls.log")"
assert_absent "$calls" "put-parameter" "A busy lock must not reconcile the rollback reference."

# --- static contract: no forbidden runtime behaviour ------------------------
for forbidden in "--with-decryption" "master-password" "auth-jwt-secret" ":latest" \
    "send-command" "start-instances" "ec2 " "DB_PASSWORD=" "APP_AUTH_JWT_SECRET="; do
    grep -Fq -- "$forbidden" "$WRAPPER_SCRIPT" &&
        fail "The wrapper must not reference: $forbidden"
done

# --- contract: the EC2 IAM policy must match what the wrapper actually uses --
# A parameter the wrapper reads but the instance role cannot read is an
# AccessDenied that only shows up on the host, mid-deployment. Resolve both
# sides down to literal parameter paths and compare them as sets.
readonly TERRAFORM_DIRECTORY="$SCRIPT_DIRECTORY/../../terraform/demo"
readonly IAM_FILE="$TERRAFORM_DIRECTORY/iam.tf"

# Maps a terraform aws_ssm_parameter resource name to its literal path.
terraform_parameter_path() {
    local resource_name="$1"
    local name_expression

    name_expression="$(
        awk -v resource="$resource_name" '
            $0 ~ "^resource \"aws_ssm_parameter\" \"" resource "\" \\{" { inside = 1; next }
            inside && /^}/ { exit }
            inside && /^[[:space:]]*name[[:space:]]*=/ { print; exit }
        ' "$TERRAFORM_DIRECTORY"/*.tf
    )"
    [[ -n "$name_expression" ]] || fail "No aws_ssm_parameter resource named: $resource_name"

    printf '%s' "$name_expression" |
        sed -e 's/^[[:space:]]*name[[:space:]]*=[[:space:]]*"//' -e 's/"[[:space:]]*$//' \
            -e 's|${local.deploy_state_prefix}|/ec-portfolio/demo/deploy|' \
            -e 's|${local.runtime_parameter_prefix}|/ec-portfolio/demo/runtime|'
}

# Resolves a wrapper variable such as DESIRED_IMAGE_SHA_PARAMETER to its value.
wrapper_parameter_path() {
    local variable_name="$1"
    local value

    value="$(sed -n "s/^readonly ${variable_name}=\"\\(.*\\)\"$/\\1/p" "$WRAPPER_SCRIPT")"
    [[ -n "$value" ]] || fail "No readonly parameter path named: $variable_name"
    printf '%s' "$value"
}

# Every parameter the wrapper reads, resolved from its read_required_parameter
# calls.
wrapper_read_paths="$(
    grep -oE 'read_required_parameter "\$[A-Z_]+"' "$WRAPPER_SCRIPT" |
        sed -e 's/read_required_parameter "\$//' -e 's/"$//' | sort -u |
        while read -r variable_name; do
            wrapper_parameter_path "$variable_name"
            printf '\n'
        done | sort -u
)"

# Every parameter the wrapper writes, resolved from its put-parameter call.
wrapper_write_paths="$(
    grep -oE '\-\-name "\$[A-Z_]+"' "$WRAPPER_SCRIPT" |
        sed -e 's/--name "\$//' -e 's/"$//' | sort -u |
        while read -r variable_name; do
            wrapper_parameter_path "$variable_name"
            printf '\n'
        done | sort -u
)"

# The resource lists of the two statements in aws_iam_role_policy.ec2_deployment_state.
iam_statement_paths() {
    local statement_sid="$1"

    awk -v sid="$statement_sid" '
        /resource "aws_iam_role_policy" "ec2_deployment_state"/ { inside_policy = 1 }
        inside_policy && $0 ~ "Sid[[:space:]]*=[[:space:]]*\"" sid "\"" { inside_statement = 1; next }
        inside_statement && /^      \},/ { exit }
        inside_statement && /aws_ssm_parameter\./ { print }
    ' "$IAM_FILE" >"$work_directory/statement-$statement_sid.tf"

    {
        grep -oE 'aws_ssm_parameter\.[a-z_]+' "$work_directory/statement-$statement_sid.tf" |
            sed 's/aws_ssm_parameter\.//' | sort -u |
            while read -r resource_name; do
                terraform_parameter_path "$resource_name"
                printf '\n'
            done
    } | sort -u
}

iam_read_paths="$(iam_statement_paths "ReadDeploymentState")"
iam_write_paths="$(iam_statement_paths "RecordLastKnownGoodImage")"

[[ -n "$wrapper_read_paths" ]] || fail "Could not resolve the parameters the wrapper reads."
[[ -n "$iam_read_paths" ]] || fail "Could not resolve the ReadDeploymentState resources."

if [[ "$wrapper_read_paths" != "$iam_read_paths" ]]; then
    printf 'wrapper reads:\n%s\n\nIAM ReadDeploymentState allows:\n%s\n' \
        "$wrapper_read_paths" "$iam_read_paths" >&2
    fail "The parameters the wrapper reads and the EC2 IAM read grants must match exactly."
fi

if [[ "$wrapper_write_paths" != "$iam_write_paths" ]]; then
    printf 'wrapper writes:\n%s\n\nIAM RecordLastKnownGoodImage allows:\n%s\n' \
        "$wrapper_write_paths" "$iam_write_paths" >&2
    fail "The parameters the wrapper writes and the EC2 IAM write grants must match exactly."
fi

# The rollback reference is read on the converged path and written after a
# deployment, so it must appear on both sides. This is the B1 regression.
assert_contains "$wrapper_read_paths" "$LAST_KNOWN_GOOD_PARAMETER" \
    "The wrapper must read the last known good image."
assert_contains "$iam_read_paths" "$LAST_KNOWN_GOOD_PARAMETER" \
    "The EC2 role must be allowed to read the last known good image."
assert_contains "$iam_write_paths" "$LAST_KNOWN_GOOD_PARAMETER" \
    "The EC2 role must be allowed to write the last known good image."

# The two reads of the live revision, each with its grant: the service by name, and no other ECS call.
[[ "$(grep -oE 'aws ecs [a-z-]+' "$WRAPPER_SCRIPT" | sort | tr '\n' ',')" == "aws ecs describe-services,aws ecs describe-task-definition," ]] ||
    fail "The wrapper must make exactly the two reviewed ECS calls."
host_policy="$(awk '/resource "aws_iam_role_policy" "ec2_deployment_state"/ { inside = 1 } inside { print } inside && /^}/ { exit }' "$IAM_FILE")"
[[ "$(grep -oE '"ecs:[A-Za-z*]+"' <<<"$host_policy" | tr '\n' ',')" == '"ecs:DescribeServices","ecs:DescribeTaskDefinition",' ]] ||
    fail "The host role must be granted exactly the wrapper's two ECS calls."
assert_contains "$(grep -A1 '"ecs:DescribeServices"' <<<"$host_policy")" "Resource = local.ecs_api_service_arn" "The host role may read the API service alone."
for name_values in "ECS_CLUSTER|ecs_cluster_name|locals.tf|\${local.name_prefix}" "ECS_API_SERVICE|ecs_api_service_name|ecs_application.tf|\${local.name_prefix}-api"; do
    IFS='|' read -r script_name local_name terraform_file expression <<<"$name_values"
    configured="$(sed -n "s/^  ${local_name}[[:space:]]*= *//p" "$TERRAFORM_DIRECTORY/$terraform_file" | tr -d '"')"
    [[ "$configured" == "$expression" || "\${$configured}" == "$expression" ]] || fail "Another value of $local_name: $configured"
    [[ "$(sed -n "s/^readonly ${script_name}=\"\(.*\)\"$/\1/p" "$WRAPPER_SCRIPT")" == "${expression/\$\{local.name_prefix\}/ec-portfolio-demo}" ]] ||
        fail "$script_name must be the name Terraform gives."
done

# The GitHub deploy role must never gain access to the rollback reference.
readonly BACKEND_DEPLOY_FILE="$TERRAFORM_DIRECTORY/github_actions_backend_deploy.tf"
runtime_policy_document="$(
    awk '/data "aws_iam_policy_document" "github_backend_deploy_runtime"/ { inside = 1 }
         inside { print }
         inside && /^}/ { exit }' "$BACKEND_DEPLOY_FILE"
)"
for forbidden in "last_known_good" "last-known-good" "GetParameter" "PutParameter" \
    "StartInstances" "ListCommands" "CancelCommand" "GetDocument" "DescribeDocument"; do
    assert_absent "$runtime_policy_document" "$forbidden" \
        "The GitHub runtime deploy policy must not grant: $forbidden"
done

# --- PAY.JP test mode (docs/payjp-demo-activation.md) ------------------------
# The settings are the ones of the revision the service runs, read whole and once.
output="$(run_wrapper 2>&1)" || fail "A revision without a payment setting must deploy."
assert_contains "$output" "settings of revision 7 of the API service." "The revision must be reported."
assert_absent "$output" "$ACCOUNT_ID" "The revision's ARN must not be printed."
assert_contains "$output" "The Demo uses the mock payment provider." "A revision without a payment setting is the mock."
calls="$(cat "$work_directory/calls.log")"
assert_count "$calls" "ecs describe-services --region ap-northeast-1 --cluster ec-portfolio-demo --services ec-portfolio-demo-api --query services[0].taskDefinition" 1 "The service must be read once, by name."
assert_count "$calls" "ecs describe-task-definition --region ap-northeast-1 --task-definition arn:aws:ecs:ap-northeast-1:$ACCOUNT_ID:task-definition/ec-portfolio-demo-api:7 --query taskDefinition.containerDefinitions[?name=='api'].environment[].[name, value]" 1 \
    "The revision the service runs must be read once."
for retired in payment-provider payjp-public-key payjp-new-checkouts-enabled cart-store receipt-storage receipt-bucket; do
    assert_absent "$calls" "runtime/$retired" "No setting of the API may come from a parameter an apply changes: $retired"
done

# The mock: the deployment script gets empty PAY.JP values.
output="$(run_wrapper MOCK_PAYMENT_PROVIDER=mock 2>&1)" || fail "The provider mock must deploy."
assert_contains "$output" "The Demo uses the mock payment provider." "The provider mock must be reported."
deploy_env="$(cat "$work_directory/deploy-env.log")"
assert_contains "$deploy_env" "PAYMENT_PROVIDER=
" "The provider mock passes an empty provider."
assert_contains "$deploy_env" "PAYJP_PUBLIC_KEY=
" "The provider mock passes no public key."
calls="$(cat "$work_directory/calls.log")"
assert_count "$calls" "deploy-api" 1 "The provider mock must deploy once."
assert_count "$calls" "put-parameter" 1 "The provider mock must record the release once."

# On: the provider, the public key and the switch reach the deployment script.
output="$(run_wrapper MOCK_PAYMENT_PROVIDER=payjp MOCK_PAYJP_PUBLIC_KEY=pk_test_0123456789abcdef \
    MOCK_PAYJP_NEW_CHECKOUTS=false 2>&1)" || fail "PAY.JP on must deploy."
assert_contains "$output" "PAY.JP test mode is on for the Demo (new checkouts: false)" "PAY.JP on must be reported."
deploy_env="$(cat "$work_directory/deploy-env.log")"
assert_contains "$deploy_env" "PAYMENT_PROVIDER=payjp" "The provider must be passed."
assert_contains "$deploy_env" "PAYJP_PUBLIC_KEY=pk_test_0123456789abcdef" "The public key must be passed."
assert_contains "$deploy_env" "PAYJP_NEW_CHECKOUTS_ENABLED=false" "The new-checkout switch must be passed."
calls="$(cat "$work_directory/calls.log")"
assert_absent "$calls" "--with-decryption" "The wrapper must never decrypt a SecureString, PAY.JP on."
assert_absent "$calls" "payjp/secret-key" "The wrapper must never read the PAY.JP secret key."
assert_absent "$calls" "payjp/webhook-token" "The wrapper must never read the PAY.JP webhook token."

# Anything else stops before the deployment, and never prints a key.
for case_values in \
    "stripe|pk_test_0123456789abcdef|true|must be mock or payjp." \
    "MOCK|pk_test_0123456789abcdef|true|must be mock or payjp." \
    "mock payjp|pk_test_0123456789abcdef|true|must be mock or payjp." \
    "payjp|pk_live_0123456789abcdef|true|The PAY.JP public key does not match" \
    "payjp|sk_test_0123456789abcdef|true|The PAY.JP public key does not match" \
    "payjp||true|The PAY.JP public key does not match" \
    "payjp|pk_test_0123456789abcdef|yes|The PAY.JP new-checkout switch does not match" \
    "payjp|pk_test_0123456789abcdef||The PAY.JP new-checkout switch does not match"; do
    IFS='|' read -r provider public_key switch expected <<<"$case_values"
    output="$(run_wrapper MOCK_PAYMENT_PROVIDER="$provider" MOCK_PAYJP_PUBLIC_KEY="$public_key" \
        MOCK_PAYJP_NEW_CHECKOUTS="$switch" 2>&1)" && fail "PAY.JP $provider/$switch must stop the run."
    assert_contains "$output" "$expected" "PAY.JP $provider/$switch must name the problem."
    [[ -z "$public_key" ]] || assert_absent "$output" "$public_key" "A refused key must not be printed."
    calls="$(cat "$work_directory/calls.log")"
    assert_absent "$calls" "deploy-api" "A refused PAY.JP setting must not deploy."
    assert_absent "$calls" "put-parameter" "A refused PAY.JP setting must not record a release."
done

for mode_value in MOCK_PAYJP_MODE=live MOCK_PAYJP_MODE= MOCK_PAYJP_DEMO=false; do
    runtime_rejects "PAY.JP with $mode_value" "not in the Demo's test mode" MOCK_PAYMENT_PROVIDER=payjp \
        MOCK_PAYJP_PUBLIC_KEY=pk_test_0123456789abcdef MOCK_PAYJP_NEW_CHECKOUTS=true "$mode_value"
done

# A revision that cannot be read is never taken for the mock, or for empty carts.
runtime_rejects "A service that may not be read" "Unable to read which revision" MOCK_SERVICE_READ=denied
runtime_rejects "No service" "The revision of the API service does not match" MOCK_SERVICE_READ=None
runtime_rejects "A revision of another family" "The revision of the API service does not match" \
    MOCK_SERVICE_READ="arn:aws:ecs:ap-northeast-1:$ACCOUNT_ID:task-definition/ec-portfolio-demo-api-template:3"
runtime_rejects "A revision that may not be read" "Unable to read the settings of revision 7" MOCK_REVISION_READ=denied
runtime_rejects "A throttled read" "Unable to read the settings of revision 7" MOCK_REVISION_READ=throttled
runtime_rejects "A revision without an API container" "names no settings of the Demo API" MOCK_REVISION_READ=None
runtime_rejects "A revision of another profile" "names no settings of the Demo API" MOCK_REVISION_READ=$'SPRING_PROFILES_ACTIVE\tprod'

# --- where the carts (#230) and the receipts (#229) are ----------------------
output="$(run_wrapper 2>&1)" || fail "The default storage settings must deploy."
assert_contains "$output" "Carts are kept in valkey; receipt storage: none." "The storage settings must be reported."
deploy_env="$(cat "$work_directory/deploy-env.log")"
for line in "CART_STORE=valkey" "RECEIPT_STORAGE=none" "RECEIPT_BUCKET=demo-receipts-0000"; do
    assert_contains "$deploy_env" "$line" "The storage settings must reach the deployment."
done
output="$(run_wrapper MOCK_CART_STORE=dynamodb MOCK_RECEIPT_STORAGE=s3 2>&1)" || fail "Both features on must deploy."
deploy_env="$(cat "$work_directory/deploy-env.log")"
assert_contains "$deploy_env" "CART_STORE=dynamodb" "The cart store must reach the deployment."
assert_contains "$deploy_env" "RECEIPT_STORAGE=s3" "The receipt storage must reach the deployment."

runtime_rejects "An unknown cart store" "The cart store does not match" MOCK_CART_STORE="redis"
runtime_rejects "An empty cart store" "The cart store does not match" MOCK_CART_STORE=""
runtime_rejects "An unknown receipt storage" "The receipt storage does not match" MOCK_RECEIPT_STORAGE="S3"
runtime_rejects "A bucket name with a path" "The receipt bucket does not match" MOCK_RECEIPT_BUCKET="demo-receipts/other"
runtime_rejects "No receipt storage" "The receipt storage does not match" MOCK_RECEIPT_STORAGE=""
runtime_rejects "No receipt bucket" "The receipt bucket does not match" MOCK_RECEIPT_BUCKET=""

# A revision from before these settings: the API keeps its defaults on both hosts.
output="$(run_wrapper MOCK_CART_STORE= MOCK_RECEIPT_STORAGE= MOCK_RECEIPT_BUCKET= 2>&1)" || fail "A revision without storage settings must deploy."
assert_contains "$output" "The service has no cart or receipt settings" "A revision without storage settings must be reported."
assert_contains "$(cat "$work_directory/deploy-env.log")" "CART_STORE=
" "A revision without storage settings passes none."

# --- Cognito and the legacy sign-in (cognito_settings.tf) ----------------------
# Every value is a MOCK with the shape of a Demo user pool's settings.
readonly COGNITO_VALUES="APP_AUTH_COGNITO_ISSUER=https://cognito-idp.ap-northeast-1.amazonaws.com/ap-northeast-1_MOCK0000 \
APP_AUTH_COGNITO_MANAGED_LOGIN_URL=https://ec-portfolio-demo.auth.ap-northeast-1.amazoncognito.com \
APP_AUTH_COGNITO_STORE_CLIENT_ID=mockstoreclient0000000000a APP_AUTH_COGNITO_ADMIN_CLIENT_ID=mockadminclient0000000000a"
readonly COGNITO_ON="APP_AUTH_COGNITO_ENABLED=true $COGNITO_VALUES"
output="$(run_wrapper 2>&1)" || fail "A revision without Cognito settings must deploy."
assert_contains "$output" "The service has no Cognito settings" "A revision without Cognito settings must be reported."
# The last line of the log: $(cat) takes its line break away.
assert_contains "$(cat "$work_directory/deploy-env.log")"$'\n' "APP_AUTH_SETTINGS=
" "A revision without Cognito settings passes none."
for settings in "APP_AUTH_COGNITO_ENABLED=false $COGNITO_VALUES" "$COGNITO_ON" "$COGNITO_ON APP_AUTH_LEGACY_ADMIN_ENABLED=false"; do
    output="$(run_wrapper MOCK_AUTH_SETTINGS="$settings" 2>&1)" || fail "Cognito settings must deploy: $output"
    assert_contains "$output" "Cognito sign-in for the API: $(cut -d' ' -f1 <<<"$settings" | cut -d= -f2)." "The Cognito switch must be reported."
    assert_contains "$(cat "$work_directory/deploy-env.log")" "APP_AUTH_SETTINGS=$settings" "Every auth setting of the revision must reach the deployment."
done
# What deploy-api.sh does not know stops the run at the digest, before the container is looked at.
for settings in "$COGNITO_ON APP_AUTH_NEW_SETTING=x" "APP_AUTH_COGNITO_ENABLED=true" "APP_AUTH_LEGACY_ADMIN_ENABLED=false"; do
    output="$(run_wrapper MOCK_AUTH_SETTINGS="$settings" 2>&1)" && fail "These auth settings must stop the run: $settings"
    assert_contains "$output" "Unable to compute the digest of the runtime settings." "Refused auth settings must name the step."
    calls="$(cat "$work_directory/calls.log")"
    assert_absent "$calls" "docker " "Refused auth settings must not touch the container."
    assert_absent "$calls" "put-parameter" "Refused auth settings must not record a release."
done

# --- the settings digest at the same image (#196) ---------------------------
# The standby redeploys when its settings differ, not only when its image does.
# The container's label is MOCK_CONTAINER_CONFIG_DIGEST; run_wrapper labels it
# with the digest of its default settings.
run_converged() {
    run_wrapper MOCK_CONTAINER_IMAGE="$EXPECTED_REFERENCE" MOCK_READINESS=up MOCK_LKG="$DESIRED_SHA" "$@"
}

# The digest-only mode of deploy-api.sh: 64 hex characters, no AWS or Docker
# call, no root, and the same answer for the same settings.
: >"$MOCK_CALL_LOG"
digest_output="$(config_digest_of 2>&1)" || fail "The digest-only mode must succeed as non-root."
[[ "$digest_output" =~ ^[0-9a-f]{64}$ ]] || fail "The digest-only mode must print only the digest."
[[ "$digest_output" == "$DEFAULT_CONFIG_DIGEST" ]] || fail "The same settings must give the same digest."
[[ ! -s "$MOCK_CALL_LOG" ]] || fail "The digest-only mode must make no AWS, Docker or readiness call."
for case_values in \
    "PAYMENT_PROVIDER=stripe|PAYMENT_PROVIDER must be empty or payjp." \
    "DB_PORT=70000|DB_PORT must be between 1 and 65535." \
    "DB_NAME=|Required environment variable is missing: DB_NAME" \
    "CART_STORE=|CART_STORE must be valkey or dynamodb." \
    "RECEIPT_STORAGE=disk|RECEIPT_STORAGE must be none or s3." \
    "RECEIPT_BUCKET=|RECEIPT_BUCKET must be a bucket name."; do
    IFS='|' read -r override expected <<<"$case_values"
    output="$(config_digest_of "$override" 2>&1)" && fail "The digest-only mode must refuse $override."
    assert_contains "$output" "$expected" "The digest-only mode must name the refused setting ($override)."
done
[[ ! -s "$MOCK_CALL_LOG" ]] || fail "A refused digest request must make no AWS or Docker call."

# Same image, same settings: a no-op that asked for the digest once.
output="$(run_converged 2>&1)" || fail "Same image and settings must be a no-op."
assert_contains "$output" "Nothing to deploy" "Same image and settings must be a no-op."
calls="$(cat "$work_directory/calls.log")"
assert_count "$calls" "settings-digest-request" 1 "The settings digest must be computed once."
assert_absent "$calls" "deploy-api" "Same settings must not redeploy."
assert_absent "$calls" "put-parameter" "Same settings must not rewrite deployment state."

# Same image, other settings: redeployed through deploy-api.sh (candidate first,
# previous container restored on failure), without judging the old container.
readonly CHANGED_CORS="http://127.0.0.1:5174,https://demo.example.test"
[[ "$(config_digest_of APP_CORS_ALLOWED_ORIGINS="$CHANGED_CORS")" != "$DEFAULT_CONFIG_DIGEST" ]] ||
    fail "A CORS change must change the digest."
output="$(run_converged MOCK_CORS="$CHANGED_CORS" 2>&1)" || fail "A settings change must redeploy."
assert_contains "$output" "runs $DESIRED_SHA with other settings; redeploying" "The settings change must be reported."
assert_contains "$output" "Deploying $DESIRED_SHA" "The settings change must redeploy the same image."
deploy_env="$(cat "$work_directory/deploy-env.log")"
assert_contains "$deploy_env" "IMAGE_REF=$EXPECTED_REFERENCE" "The redeploy must keep the exact image."
assert_contains "$deploy_env" "APP_CORS_ALLOWED_ORIGINS=$CHANGED_CORS" "The redeploy must carry the new settings."
calls="$(cat "$work_directory/calls.log")"
assert_count "$calls" "put-parameter" 1 "The redeploy must record the release once."
assert_absent "$calls" "curl " "The old container's readiness must not decide a settings change."

# A container created before #196 has no label: redeployed once. A malformed or
# upper-case label counts as none.
upper_digest="$(printf '%s' "$DEFAULT_CONFIG_DIGEST" | tr 'a-f' 'A-F')"
for label in "<no value>" "" "not-a-digest" "$upper_digest"; do
    output="$(run_converged MOCK_CONTAINER_CONFIG_DIGEST="$label" 2>&1)" ||
        fail "A container without a settings digest ('$label') must be redeployed."
    assert_contains "$output" "has no settings digest; redeploying" "A missing digest ('$label') must be reported."
    calls="$(cat "$work_directory/calls.log")"
    assert_contains "$calls" "deploy-api" "A missing digest ('$label') must redeploy."
done

# PAY.JP: turning it on, the drain switch and turning it off each redeploy;
# unchanged settings with PAY.JP on stay a no-op.
readonly PAYJP_TEST_KEY="pk_test_0123456789abcdef"
payjp_on_digest="$(config_digest_of PAYMENT_PROVIDER=payjp PAYJP_PUBLIC_KEY="$PAYJP_TEST_KEY" PAYJP_NEW_CHECKOUTS_ENABLED=true)"
payjp_drained_digest="$(config_digest_of PAYMENT_PROVIDER=payjp PAYJP_PUBLIC_KEY="$PAYJP_TEST_KEY" PAYJP_NEW_CHECKOUTS_ENABLED=false)"
[[ "$payjp_on_digest" != "$DEFAULT_CONFIG_DIGEST" && "$payjp_on_digest" != "$payjp_drained_digest" ]] ||
    fail "The PAY.JP stage and the drain switch must change the digest."

output="$(run_converged MOCK_PAYMENT_PROVIDER=payjp MOCK_PAYJP_PUBLIC_KEY="$PAYJP_TEST_KEY" \
    MOCK_PAYJP_NEW_CHECKOUTS=true 2>&1)" || fail "Turning PAY.JP on must redeploy."
assert_contains "$output" "with other settings; redeploying" "Turning PAY.JP on must be a settings change."
assert_contains "$(cat "$work_directory/deploy-env.log")" "PAYMENT_PROVIDER=payjp" "PAY.JP on must reach the deployment."

output="$(run_converged MOCK_CONTAINER_CONFIG_DIGEST="$payjp_on_digest" MOCK_PAYMENT_PROVIDER=payjp \
    MOCK_PAYJP_PUBLIC_KEY="$PAYJP_TEST_KEY" MOCK_PAYJP_NEW_CHECKOUTS=true 2>&1)" ||
    fail "Unchanged PAY.JP settings must be a no-op."
assert_contains "$output" "Nothing to deploy" "Unchanged PAY.JP settings must be a no-op."

output="$(run_converged MOCK_CONTAINER_CONFIG_DIGEST="$payjp_on_digest" MOCK_PAYMENT_PROVIDER=payjp \
    MOCK_PAYJP_PUBLIC_KEY="$PAYJP_TEST_KEY" MOCK_PAYJP_NEW_CHECKOUTS=false 2>&1)" || fail "A drain must redeploy."
assert_contains "$output" "with other settings; redeploying" "A drain must be a settings change."
assert_contains "$(cat "$work_directory/deploy-env.log")" "PAYJP_NEW_CHECKOUTS_ENABLED=false" "The drain must reach the deployment."

output="$(run_converged MOCK_CONTAINER_CONFIG_DIGEST="$payjp_drained_digest" MOCK_PAYMENT_PROVIDER=mock 2>&1)" ||
    fail "Turning PAY.JP off must redeploy."
assert_contains "$output" "with other settings; redeploying" "Turning PAY.JP off must be a settings change."
assert_contains "$(cat "$work_directory/deploy-env.log")" "PAYMENT_PROVIDER=
" "PAY.JP off must reach the deployment."

# Each storage switch and the Cognito stage are settings changes as well, and an unchanged one is none.
for change in "CART_STORE=dynamodb" "RECEIPT_STORAGE=s3" "AUTH_SETTINGS=$COGNITO_ON"; do
    changed_digest="$(config_digest_of "${change/#AUTH_SETTINGS=/APP_AUTH_SETTINGS=}")"
    [[ "$changed_digest" != "$DEFAULT_CONFIG_DIGEST" ]] || fail "$change must change the digest."
    output="$(run_converged "MOCK_$change" 2>&1)" || fail "$change must redeploy."
    assert_contains "$output" "with other settings; redeploying" "$change must be a settings change."
    assert_contains "$(cat "$work_directory/deploy-env.log")" "$change" "$change must reach the deployment."
    output="$(run_converged "MOCK_$change" MOCK_CONTAINER_CONFIG_DIGEST="$changed_digest" 2>&1)" ||
        fail "An unchanged $change must be a no-op."
    assert_contains "$output" "Nothing to deploy" "An unchanged $change must be a no-op."
done

# Settings that cannot be read or digested stop the run before the container is
# even looked at, also on a host that would otherwise be converged (before #196
# that host passed as converged without reading them).
for case_values in \
    "MOCK_REVISION_READ=throttled|Unable to read the settings of revision 7" \
    "MOCK_MISSING_PARAMETER=/ec-portfolio/demo/runtime/cors-allowed-origins|Unable to read" \
    "MOCK_DIGEST_MODE=fail|Unable to compute the digest of the runtime settings." \
    "MOCK_DIGEST_MODE=malformed|The digest of the runtime settings does not match the expected format."; do
    IFS='|' read -r override expected <<<"$case_values"
    output="$(run_converged "$override" 2>&1)" && fail "$override must fail closed."
    assert_contains "$output" "$expected" "$override must name the problem."
    calls="$(cat "$work_directory/calls.log")"
    assert_absent "$calls" "docker " "$override must not touch the container."
    assert_absent "$calls" "deploy-api" "$override must not deploy."
    assert_absent "$calls" "put-parameter" "$override must not rewrite deployment state."
done

# Settings that cannot be read are never taken for the mock (#217): whatever
# the container runs, it is kept, and the run fails instead of reporting success.
for case_values in "MOCK_SERVICE_READ=denied|which revision" "MOCK_SERVICE_READ=None|The revision of the API service" "MOCK_REVISION_READ=denied|the settings of revision 7" \
    "MOCK_REVISION_READ=throttled|the settings of revision 7" "MOCK_REVISION_READ=None|names no settings" "MOCK_PAYMENT_PROVIDER=stripe|must be mock or payjp"; do
    IFS='|' read -r override expected <<<"$case_values"
    for container in \
        "MOCK_CONTAINER_CONFIG_DIGEST=$payjp_on_digest" \
        "MOCK_CONTAINER_CONFIG_DIGEST=$payjp_drained_digest" \
        "MOCK_CONTAINER_CONFIG_DIGEST=$DEFAULT_CONFIG_DIGEST" \
        "MOCK_CONTAINER_IMAGE=$ACCOUNT_ID.dkr.ecr.ap-northeast-1.amazonaws.com/ec-portfolio-demo-api:$PREVIOUS_SHA"; do
        output="$(run_converged "$override" "$container" 2>&1)" &&
            fail "$override must stop the run ($container)."
        assert_contains "$output" "$expected" "$override must be named."
        calls="$(cat "$work_directory/calls.log")"
        assert_absent "$calls" "docker " "$override must not touch the container."
        assert_absent "$calls" "deploy-api" "$override must not deploy."
        assert_absent "$calls" "put-parameter" "$override must not rewrite deployment state."
    done
done

# A failed settings redeploy leaves the rollback reference unchanged and keeps
# the deployment's exit status (deploy-api.sh restores the previous container,
# deploy-api.test.sh).
status=0
output="$(run_converged MOCK_CORS="$CHANGED_CORS" MOCK_DEPLOY_STATUS=7 2>&1)" || status=$?
[[ "$status" -eq 7 ]] || fail "A failed settings redeploy must keep the exit code (got $status)."
assert_contains "$output" "last known good image SHA is left unchanged" "A failed redeploy must leave the reference."
calls="$(cat "$work_directory/calls.log")"
assert_absent "$calls" "put-parameter" "A failed settings redeploy must not record a release."

# The lock still comes first: a busy host does not even read the settings.
output="$(run_converged MOCK_CORS="$CHANGED_CORS" MOCK_FLOCK_STATUS=1 2>&1)" && fail "A busy lock must fail closed."
calls="$(cat "$work_directory/calls.log")"
assert_absent "$calls" "settings-digest-request" "A busy lock must not compute the settings digest."

printf '[deploy-from-ssm-test] PASS\n'
