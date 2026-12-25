#!/usr/bin/env bash

# PAY.JP test mode in deploy-api.sh: the inputs it accepts, the two
# SecureString reads, the env file lines, and that no message carries a value.
# Also the settings digest (#196): taken over the non-secret lines only, and
# put on both API containers as a label. And the settings and the mount of the
# carts and the receipts (#230, #229).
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
cat >"$work_directory/bin/docker" <<'MOCK'
#!/usr/bin/env bash
printf '%s\n' "docker $*" >>"$DOCKER_CALL_LOG"
# No container exists; every other call succeeds.
[[ "${1-} ${2-}" != "container inspect" ]]
MOCK
chmod +x "$work_directory/bin/docker"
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
    : >"$work_directory/docker.log"
    (
        export PATH="$work_directory/bin:$PATH"
        export AWS_CALL_LOG="$work_directory/aws.log"
        export DOCKER_CALL_LOG="$work_directory/docker.log"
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
output="$(run_case 'PAYMENT_PROVIDER=""; validate_payment_inputs; load_payjp_secrets
payjp_public_runtime_environment; payjp_secret_runtime_environment')"
[[ -z "$output" ]] || fail "The mock provider printed PAY.JP lines: $output"
[[ ! -s "$work_directory/aws.log" ]] || fail "The mock provider read a PAY.JP parameter."

output="$(run_case 'unset PAYMENT_PROVIDER; validate_payment_inputs; load_payjp_secrets
payjp_public_runtime_environment; payjp_secret_runtime_environment')"
[[ -z "$output" ]] || fail "An unset provider printed PAY.JP lines: $output"

# --- PAY.JP test mode: both secrets decrypted, the exact env file lines -----
output="$(run_case "PAYMENT_PROVIDER=payjp; PAYJP_PUBLIC_KEY=$MOCK_PUBLIC_KEY; PAYJP_NEW_CHECKOUTS_ENABLED=false
validate_payment_inputs; load_payjp_secrets >/dev/null
payjp_public_runtime_environment; printf '%s\n' --; payjp_secret_runtime_environment")"
expected="APP_PAYMENT_PROVIDER=payjp
APP_PAYMENT_PAYJP_MODE=test
APP_PAYMENT_PAYJP_DEMOTESTENABLED=true
APP_PAYMENT_PAYJP_PUBLICKEY=$MOCK_PUBLIC_KEY
APP_PAYMENT_PAYJP_NEWCHECKOUTSENABLED=false
--
APP_PAYMENT_PAYJP_SECRETKEY=$MOCK_SECRET_KEY
APP_PAYMENT_PAYJP_WEBHOOKTOKEN=$MOCK_WEBHOOK_TOKEN"
[[ "$output" == "$expected" ]] || fail "PAY.JP test mode wrote other env file lines, or a secret among the public ones."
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

# The env file is the public lines and then the secret lines, nothing else, so
# every line that is not a secret is part of the settings digest.
env_file_writer="$(awk '/^write_runtime_environment\(\) \{/ { inside = 1 } inside { print } inside && /^}/ { exit }' "$DEPLOY_API_SCRIPT")"
expected_writer='write_runtime_environment() {
    umask 077
    runtime_directory="$(mktemp -d /run/ec-portfolio-demo-deploy.XXXXXX)"
    runtime_environment_file="$runtime_directory/api-runtime.env"

    {
        public_runtime_environment
        secret_runtime_environment
    } >"$runtime_environment_file"
    config_digest="$(compute_config_digest)"
}'
[[ "$env_file_writer" == "$expected_writer" ]] ||
    fail "write_runtime_environment must write the public lines and the secret lines only."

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

# --- The settings digest (#196) -------------------------------------------
readonly MOCK_DB_PASSWORD="MOCK-db-password-0000"
readonly MOCK_JWT_SECRET="MOCK-jwt-secret-0000"
storage_inputs="CART_STORE=valkey; RECEIPT_STORAGE=none; RECEIPT_BUCKET=demo-receipts-0000"
settings="DB_HOST=demo-db.example.test; DB_PORT=3306; DB_NAME=ecportfolio; DB_USERNAME=ecadmin
APP_CORS_ALLOWED_ORIGINS=https://demo.example.test; $storage_inputs; $valid_inputs"
secrets="db_password_value=$MOCK_DB_PASSWORD; jwt_secret_value=$MOCK_JWT_SECRET
payjp_secret_key_value=$MOCK_SECRET_KEY; payjp_webhook_token_value=$MOCK_WEBHOOK_TOKEN"
other_secrets="db_password_value=MOCK-other-0000; jwt_secret_value=MOCK-other-0001
payjp_secret_key_value=sk_test_MOCKother; payjp_webhook_token_value=MOCK-other-webhook-0002"

# Only setting names on the public side, exactly the four secrets on the other.
public_keys="$(run_case "$settings; $secrets; public_runtime_environment" | cut -d= -f1 | tr '\n' ' ')"
[[ "$public_keys" == "SPRING_PROFILES_ACTIVE DB_HOST DB_PORT DB_NAME DB_USERNAME REDIS_HOST REDIS_PORT APP_CORS_ALLOWED_ORIGINS APP_OPENAPI_ENABLED APP_AWS_CREDENTIALS APP_CART_STORE APP_CART_DYNAMODB_TABLE APP_CART_DYNAMODB_REGION APP_RECEIPT_STORAGE APP_RECEIPT_S3_BUCKET APP_RECEIPT_S3_REGION APP_PAYMENT_PROVIDER APP_PAYMENT_PAYJP_MODE APP_PAYMENT_PAYJP_DEMOTESTENABLED APP_PAYMENT_PAYJP_PUBLICKEY APP_PAYMENT_PAYJP_NEWCHECKOUTSENABLED " ]] ||
    fail "The public lines must be exactly the non-secret settings: $public_keys"
secret_keys="$(run_case "$settings; $secrets; secret_runtime_environment" | cut -d= -f1 | tr '\n' ' ')"
[[ "$secret_keys" == "DB_PASSWORD APP_AUTH_JWT_SECRET APP_PAYMENT_PAYJP_SECRETKEY APP_PAYMENT_PAYJP_WEBHOOKTOKEN " ]] ||
    fail "The secret lines must be exactly the four secrets: $secret_keys"

output="$(run_case "$settings; $secrets; public_runtime_environment; compute_config_digest")"
for value in "$MOCK_DB_PASSWORD" "$MOCK_JWT_SECRET" "$MOCK_SECRET_KEY" "$MOCK_WEBHOOK_TOKEN"; do
    printf '%s' "$output" | grep -Fq -- "$value" && fail "A secret reached the digested lines."
done

# The digest is the SHA-256 of the public lines, the same whatever the secrets.
digest="$(run_case "$settings; $secrets; compute_config_digest")"
[[ "$digest" =~ ^[0-9a-f]{64}$ ]] || fail "The digest must be 64 lowercase hex characters."
expected_digest="$(run_case "$settings; public_runtime_environment" | sha256sum | cut -d' ' -f1)"
[[ "$digest" == "$expected_digest" ]] || fail "The digest must be the SHA-256 of the public lines."
[[ "$(run_case "$settings; $other_secrets; compute_config_digest")" == "$digest" ]] ||
    fail "The digest must not depend on a secret."
[[ "$(run_case "$settings; PAYJP_NEW_CHECKOUTS_ENABLED=false; compute_config_digest")" != "$digest" ]] ||
    fail "The drain switch must change the digest."
[[ "$(run_case "$settings; PAYMENT_PROVIDER=; compute_config_digest")" != "$digest" ]] ||
    fail "The provider must change the digest."
[[ "$(run_case "$settings; CART_STORE=dynamodb; compute_config_digest")" != "$digest" ]] ||
    fail "The cart store must change the digest."
[[ "$(run_case "$settings; RECEIPT_STORAGE=s3; compute_config_digest")" != "$digest" ]] ||
    fail "The receipt storage must change the digest."

# --- The carts and the receipts (#230, #229) --------------------------------
output="$(run_case "$storage_inputs; CART_STORE=dynamodb; validate_storage_inputs; storage_runtime_environment")"
[[ "$output" == "APP_AWS_CREDENTIALS=file
APP_CART_STORE=dynamodb
APP_CART_DYNAMODB_TABLE=ec-portfolio-demo-cart
APP_CART_DYNAMODB_REGION=ap-northeast-1
APP_RECEIPT_STORAGE=none
APP_RECEIPT_S3_BUCKET=demo-receipts-0000
APP_RECEIPT_S3_REGION=ap-northeast-1" ]] || fail "The storage lines are not the reviewed ones: $output"
# None at all: a revision from before these settings. The API uses its defaults.
output="$(run_case "validate_storage_inputs; storage_runtime_environment")" || fail "No storage setting at all must be accepted."
[[ -z "$output" ]] || fail "No storage setting must give no line: $output"
expect_refusal "No cart store" "$storage_inputs; unset CART_STORE; validate_storage_inputs" "CART_STORE must be valkey or dynamodb."
expect_refusal "Another cart store" "$storage_inputs; CART_STORE=redis; validate_storage_inputs" "CART_STORE must be valkey or dynamodb."
expect_refusal "No receipt storage" "$storage_inputs; unset RECEIPT_STORAGE; validate_storage_inputs" "RECEIPT_STORAGE must be none or s3."
expect_refusal "Another receipt storage" "$storage_inputs; RECEIPT_STORAGE=disk; validate_storage_inputs" "RECEIPT_STORAGE must be none or s3."
expect_refusal "No receipt bucket" "$storage_inputs; unset RECEIPT_BUCKET; validate_storage_inputs" "RECEIPT_BUCKET must be a bucket name."
expect_refusal "A bucket with a path" "$storage_inputs; RECEIPT_BUCKET=demo-receipts/other; validate_storage_inputs" "RECEIPT_BUCKET must be a bucket name."

# The Spot task gets the same names from Terraform, and the same values but for the
# way the credentials arrive.
readonly STORAGE_FILE="$SCRIPT_DIRECTORY/../../terraform/demo/api_storage.tf"
script_names="$(run_case "$storage_inputs; storage_runtime_environment" | cut -d= -f1 | sort)"
terraform_names="$(awk '/^  ecs_api_storage_environment = \{/ { inside = 1; next } inside && /^  \}/ { exit } inside { print $1 }' "$STORAGE_FILE" | sort)"
[[ -n "$terraform_names" && "$script_names" == "$terraform_names" ]] ||
    fail "deploy-api.sh and api_storage.tf must set the same storage variables."
grep -Fq 'cart_table_name    = "${local.name_prefix}-cart"' "$STORAGE_FILE" ||
    fail "The table's name must be the one deploy-api.sh sets."

# Both API containers carry the digest of the env file they are created with.
run_case "$settings; $secrets; IMAGE_REF=registry.example.test/ec-portfolio-demo-api:0000000000000000000000000000000000000000
runtime_environment_file=/dev/null; config_digest=$digest
wait_for_candidate_readiness() { return 0; }; wait_for_host_readiness() { return 0; }
run_api_candidate; replace_api_container" >/dev/null || fail "The containers must start with the digest label."
for role in api-candidate api; do
    grep -E -- "^docker run .*--label ec-portfolio\.role=$role --label ec-portfolio\.config-digest=$digest " \
        "$work_directory/docker.log" >/dev/null || fail "The $role container must carry the settings digest label."
    # The directory, not the file, and never writable: the file is replaced by a
    # rename, which a mounted file would not show.
    grep -E -- "^docker run .*--mount type=bind,src=/run/ec-portfolio/api-credentials,dst=/run/ec-portfolio/api-credentials,readonly .*--label ec-portfolio\.role=$role " \
        "$work_directory/docker.log" >/dev/null || fail "The $role container must get the credentials directory read-only."
done
[[ "$(grep -Ec -- '--mount|--volume| -v ' "$work_directory/docker.log")" == 2 ]] ||
    fail "The API containers must get no other mount."

# Docker refuses a bind mount whose source is missing, so the directory comes
# before the first container that has it.
main_body="$(awk '/^main\(\) \{/ { inside = 1 } inside { print } inside && /^}/ { exit }' "$DEPLOY_API_SCRIPT")"
directory_line="$(grep -n '^    ensure_credentials_directory$' <<<"$main_body" | cut -d: -f1)"
candidate_line="$(grep -n '^    run_api_candidate$' <<<"$main_body" | cut -d: -f1)"
[[ -n "$directory_line" && -n "$candidate_line" && "$directory_line" -lt "$candidate_line" ]] ||
    fail "The credentials directory must exist before the candidate container starts."

printf '[deploy-api-payjp-test] PASS\n'
