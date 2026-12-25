#!/usr/bin/env bash

# Resolves the Demo API deployment contract from Systems Manager Parameter Store
# and hands it to the reviewed deploy-api.sh. It never reads an application
# secret: deploy-api.sh decrypts the database password and the JWT signing
# secret itself with the EC2 instance role.

set -euo pipefail

readonly SCRIPT_DIRECTORY="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"

readonly EXPECTED_REGION="ap-northeast-1"
readonly ECR_REPOSITORY_NAME="ec-portfolio-demo-api"
readonly API_CONTAINER="ec-portfolio-demo-api"
# deploy-api.sh labels the API container with the digest of its non-secret
# settings and prints the digest of the current ones on request (#196).
readonly CONFIG_DIGEST_LABEL="ec-portfolio.config-digest"
readonly CONFIG_DIGEST_PATTERN='^[0-9a-f]{64}$'
readonly READINESS_URL="http://127.0.0.1:8080/actuator/health/readiness"

# Readiness budget for the already converged path only: the host already runs
# the desired image and we are deciding whether it is healthy. The default is
# deliberately short because the caller that has always used it, the CI deploy,
# is looking at a container that has been serving for a while, so a slow answer
# there means something is wrong and failing fast is the point.
#
# A caller that knows better may raise the budget. The boot convergence path
# added in Phase 5F-3b looks at a container Docker has just restarted, where a
# few seconds of Spring Boot start-up is expected rather than suspicious, and
# will pass a longer budget. The budget belongs to the caller, not to this
# script, so the default stays exactly as the CI path has it today.
readonly DEFAULT_CONVERGED_READINESS_ATTEMPTS=3
readonly DEFAULT_CONVERGED_READINESS_INTERVAL_SECONDS=2

# Rejects 0, negatives, decimals, blanks and leading zeros. Leading zeros are
# refused rather than normalised so a value can never be read as octal later.
readonly POSITIVE_INTEGER_PATTERN='^[1-9][0-9]*$'

# SSM Run Command can deliver a second invocation while the first is still
# swapping containers, and two concurrent deploy-api.sh runs would race on the
# same container names and on the rollback reference. The lock is taken without
# waiting: a second deployment fails closed rather than queueing behind a run
# whose outcome it cannot observe.
readonly DEFAULT_DEPLOY_LOCK_FILE="/var/lock/ec-portfolio-demo-deploy.lock"
readonly DEPLOY_LOCK_FD=9

readonly DESIRED_IMAGE_SHA_PARAMETER="/ec-portfolio/demo/deploy/desired-image-sha"
readonly LAST_KNOWN_GOOD_IMAGE_SHA_PARAMETER="/ec-portfolio/demo/deploy/last-known-good-image-sha"
readonly RUNTIME_DB_HOST_PARAMETER="/ec-portfolio/demo/runtime/db-host"
readonly RUNTIME_DB_PORT_PARAMETER="/ec-portfolio/demo/runtime/db-port"
readonly RUNTIME_DB_NAME_PARAMETER="/ec-portfolio/demo/runtime/db-name"
readonly RUNTIME_DB_USERNAME_PARAMETER="/ec-portfolio/demo/runtime/db-username"
readonly RUNTIME_CORS_PARAMETER="/ec-portfolio/demo/runtime/cors-allowed-origins"
# The API service, and the family of the revisions api-release gives it. What the
# API does about payments, carts, receipts and sign-in comes from the revision the
# service runs, never from a parameter: a parameter changes with an apply, the
# service only with the release after it, and a failover in between would change the
# payment provider, the carts or who can sign in.
readonly ECS_CLUSTER="ec-portfolio-demo"
readonly ECS_API_SERVICE="ec-portfolio-demo-api"

readonly SHA_PATTERN='^[0-9a-f]{40}$'
readonly ACCOUNT_PATTERN='^[0-9]{12}$'
readonly DB_HOST_PATTERN='^[A-Za-z0-9.-]{1,255}$'
readonly DB_PORT_PATTERN='^[0-9]{1,5}$'
readonly DB_IDENTIFIER_PATTERN='^[A-Za-z0-9_]{1,64}$'
readonly CORS_PATTERN='^https?://[A-Za-z0-9.:-]+(,https?://[A-Za-z0-9.:-]+)*$'
readonly PAYJP_PUBLIC_KEY_PATTERN='^pk_test_[A-Za-z0-9]+$'
readonly BOOLEAN_PATTERN='^(true|false)$'
readonly CART_STORE_PATTERN='^(valkey|dynamodb)$'
readonly RECEIPT_STORAGE_PATTERN='^(none|s3)$'
readonly API_REVISION_PATTERN='^arn:aws:ecs:ap-northeast-1:[0-9]{12}:task-definition/ec-portfolio-demo-api:[1-9][0-9]*$'
readonly BUCKET_PATTERN='^[a-z0-9][a-z0-9-]{1,61}[a-z0-9]$'

converged_readiness_attempts=""
converged_readiness_interval_seconds=""
desired_image_sha=""
image_reference=""
account_id=""
db_host=""
db_port=""
db_name=""
db_username=""
cors_allowed_origins=""
service_settings=""
payment_provider=""
payjp_public_key=""
payjp_new_checkouts_enabled=""
cart_store=""
receipt_storage=""
receipt_bucket=""
auth_settings=""
desired_config_digest=""

log() {
    printf '[deploy-from-ssm] %s\n' "$*"
}

fail() {
    printf '[deploy-from-ssm] ERROR: %s\n' "$*" >&2
    exit 1
}

require_command() {
    command -v "$1" >/dev/null 2>&1 || fail "Required command is not available: $1"
}

# Serialises every state changing path on this host, including the reconcile
# only path: that one still writes the rollback reference, so it must not run
# beside a deployment that is about to advance it.
acquire_deployment_lock() {
    local lock_file="${DEPLOY_LOCK_FILE:-$DEFAULT_DEPLOY_LOCK_FILE}"

    # A fixed descriptor keeps this working on bash 3.2 as well. The descriptor
    # is held for the lifetime of the process, so the lock is released by the
    # kernel on exit however this script terminates.
    exec 9>"$lock_file" ||
        fail "Unable to open the deployment lock file: $lock_file"

    flock --nonblock "$DEPLOY_LOCK_FD" ||
        fail "Another deployment is already running on this host (lock: $lock_file). Refusing to run concurrently."
}

read_parameter() {
    local parameter_name="$1"

    AWS_PAGER="" aws ssm get-parameter \
        --region "$EXPECTED_REGION" \
        --name "$parameter_name" \
        --query 'Parameter.Value' \
        --output text
}

read_required_parameter() {
    local parameter_name="$1"
    local value

    value="$(read_parameter "$parameter_name")" ||
        fail "Unable to read $parameter_name."
    [[ -n "$value" && "$value" != "None" ]] ||
        fail "$parameter_name returned no value."
    printf '%s' "$value"
}

validate_value() {
    local description="$1"
    local pattern="$2"
    local value="$3"

    [[ "$value" =~ $pattern ]] ||
        fail "$description does not match the expected format."
}

# Resolved before the lock is taken and before any AWS call, so a misconfigured
# caller fails immediately instead of holding the deployment lock while it works
# that out. An explicitly empty value is rejected rather than silently falling
# back: a unit file that meant to widen the budget and set it to nothing would
# otherwise get the short default back and reintroduce the very failure the
# override exists to prevent.
resolve_readiness_budget() {
    converged_readiness_attempts="${CONVERGED_READINESS_ATTEMPTS-$DEFAULT_CONVERGED_READINESS_ATTEMPTS}"
    converged_readiness_interval_seconds="${CONVERGED_READINESS_INTERVAL_SECONDS-$DEFAULT_CONVERGED_READINESS_INTERVAL_SECONDS}"

    [[ "$converged_readiness_attempts" =~ $POSITIVE_INTEGER_PATTERN ]] ||
        fail "CONVERGED_READINESS_ATTEMPTS must be a positive integer."
    [[ "$converged_readiness_interval_seconds" =~ $POSITIVE_INTEGER_PATTERN ]] ||
        fail "CONVERGED_READINESS_INTERVAL_SECONDS must be a positive integer."
}

resolve_desired_image() {
    desired_image_sha="$(read_required_parameter "$DESIRED_IMAGE_SHA_PARAMETER")"
    validate_value "The desired image SHA" "$SHA_PATTERN" "$desired_image_sha"

    account_id="$(
        AWS_PAGER="" aws sts get-caller-identity \
            --region "$EXPECTED_REGION" \
            --query 'Account' \
            --output text
    )" || fail "Unable to resolve the AWS account for the ECR reference."
    validate_value "The resolved AWS account id" "$ACCOUNT_PATTERN" "$account_id"

    # The tag is a validated 40 character Git SHA, so a mutable tag such as the
    # rolling one this project forbids can never be built here.
    image_reference="${account_id}.dkr.ecr.${EXPECTED_REGION}.amazonaws.com/${ECR_REPOSITORY_NAME}:${desired_image_sha}"
    log "Desired image reference resolved for $desired_image_sha."
}

container_exists() {
    docker container inspect "$API_CONTAINER" >/dev/null 2>&1
}

container_is_running() {
    [[ "$(docker inspect --format '{{.State.Running}}' "$API_CONTAINER" 2>/dev/null || true)" == "true" ]]
}

running_config_digest() {
    docker inspect --format "{{ index .Config.Labels \"$CONFIG_DIGEST_LABEL\" }}" "$API_CONTAINER" 2>/dev/null || true
}

running_image_tag() {
    local running_reference

    running_reference="$(docker inspect --format '{{.Config.Image}}' "$API_CONTAINER" 2>/dev/null || true)"
    printf '%s' "${running_reference##*:}"
}

readiness_is_up() {
    local attempt
    local response

    for ((attempt = 1; attempt <= converged_readiness_attempts; attempt++)); do
        if response="$(curl --fail --silent --show-error --max-time 3 "$READINESS_URL" 2>/dev/null)" &&
            printf '%s' "$response" | grep -Eq '"status"[[:space:]]*:[[:space:]]*"UP"'; then
            return 0
        fi
        sleep "$converged_readiness_interval_seconds"
    done

    return 1
}

# Returns 0 when the host already runs the desired release with the desired
# settings and is healthy, so the deployment can be skipped. A container with
# other settings, or with no settings label (created before #196), is
# redeployed: the candidate is checked before the running container is
# replaced, and restored if the replacement fails. An unhealthy host on the
# desired release and settings is a fail-closed condition rather than an
# automatic redeployment.
converged_already() {
    local current_tag
    local current_digest

    container_exists || return 1

    current_tag="$(running_image_tag)"
    [[ "$current_tag" == "$desired_image_sha" ]] || return 1

    current_digest="$(running_config_digest)"
    if [[ ! "$current_digest" =~ $CONFIG_DIGEST_PATTERN ]]; then
        log "The API container runs $desired_image_sha but has no settings digest; redeploying it with the current settings."
        return 1
    fi
    if [[ "$current_digest" != "$desired_config_digest" ]]; then
        log "The API container runs $desired_image_sha with other settings; redeploying it with the current settings."
        return 1
    fi

    if ! container_is_running; then
        fail "The API container already uses $desired_image_sha but is not running. Investigate before redeploying."
    fi
    if ! readiness_is_up; then
        fail "The API container already uses $desired_image_sha but is not ready. Investigate before redeploying."
    fi

    return 0
}

load_runtime_configuration() {
    log "Reading the non-secret runtime configuration."

    db_host="$(read_required_parameter "$RUNTIME_DB_HOST_PARAMETER")"
    db_port="$(read_required_parameter "$RUNTIME_DB_PORT_PARAMETER")"
    db_name="$(read_required_parameter "$RUNTIME_DB_NAME_PARAMETER")"
    db_username="$(read_required_parameter "$RUNTIME_DB_USERNAME_PARAMETER")"
    cors_allowed_origins="$(read_required_parameter "$RUNTIME_CORS_PARAMETER")"

    validate_value "The database host" "$DB_HOST_PATTERN" "$db_host"
    validate_value "The database port" "$DB_PORT_PATTERN" "$db_port"
    validate_value "The database name" "$DB_IDENTIFIER_PATTERN" "$db_name"
    validate_value "The database username" "$DB_IDENTIFIER_PATTERN" "$db_username"
    validate_value "The CORS allowlist" "$CORS_PATTERN" "$cors_allowed_origins"

    (( 10#$db_port >= 1 && 10#$db_port <= 65535 )) ||
        fail "The database port must be between 1 and 65535."

    load_service_settings
    load_storage_configuration
    load_payment_configuration
    load_auth_configuration
}

# The settings of the API container in the revision the service runs, one
# "name<TAB>value" line each. A revision that cannot be read, for whatever reason,
# stops the run. Once it is read, a setting it does not name is one the service
# does not have either: the API uses its default on both hosts.
load_service_settings() {
    local revision

    revision="$(
        AWS_PAGER="" aws ecs describe-services \
            --region "$EXPECTED_REGION" \
            --cluster "$ECS_CLUSTER" \
            --services "$ECS_API_SERVICE" \
            --query 'services[0].taskDefinition' \
            --output text
    )" || fail "Unable to read which revision the API service runs."
    validate_value "The revision of the API service" "$API_REVISION_PATTERN" "$revision"

    service_settings="$(
        AWS_PAGER="" aws ecs describe-task-definition \
            --region "$EXPECTED_REGION" \
            --task-definition "$revision" \
            --query "taskDefinition.containerDefinitions[?name=='api'].environment[].[name, value]" \
            --output text
    )" || fail "Unable to read the settings of revision ${revision##*:} of the API service."
    # A setting every revision has, so an empty answer is never read as "all off".
    [[ "$(service_setting SPRING_PROFILES_ACTIVE)" == "demo" ]] ||
        fail "Revision ${revision##*:} of the API service names no settings of the Demo API."
    log "Taking the payment, cart, receipt and sign-in settings of revision ${revision##*:} of the API service."
}

# The value of one setting of that revision, or nothing.
service_setting() {
    local name value

    while IFS=$'\t' read -r name value; do
        if [[ "$name" == "$1" ]]; then
            printf '%s' "$value"
            return 0
        fi
    done <<<"$service_settings"
}

# Where the API keeps the carts and the receipts: all three, or none of them for a
# revision from before api_storage.tf.
load_storage_configuration() {
    cart_store="$(service_setting APP_CART_STORE)"
    receipt_storage="$(service_setting APP_RECEIPT_STORAGE)"
    receipt_bucket="$(service_setting APP_RECEIPT_S3_BUCKET)"
    if [[ -z "$cart_store$receipt_storage$receipt_bucket" ]]; then
        log "The service has no cart or receipt settings: carts in valkey, no receipts."
        return 0
    fi
    validate_value "The cart store" "$CART_STORE_PATTERN" "$cart_store"
    validate_value "The receipt storage" "$RECEIPT_STORAGE_PATTERN" "$receipt_storage"
    validate_value "The receipt bucket" "$BUCKET_PATTERN" "$receipt_bucket"
    log "Carts are kept in $cart_store; receipt storage: $receipt_storage."
}

# The payment provider: the mock (deploy-api.sh gets an empty value), or payjp in
# test mode with the public key and the new-checkout switch.
load_payment_configuration() {
    payjp_public_key=""
    payjp_new_checkouts_enabled=""

    payment_provider="$(service_setting APP_PAYMENT_PROVIDER)"
    case "$payment_provider" in
        payjp) ;;
        "" | mock)
            payment_provider=""
            log "The Demo uses the mock payment provider."
            return 0
            ;;
        *) fail "The payment provider of the API service must be mock or payjp." ;;
    esac
    # deploy-api.sh knows this one mode.
    [[ "$(service_setting APP_PAYMENT_PAYJP_MODE)" == "test" &&
        "$(service_setting APP_PAYMENT_PAYJP_DEMOTESTENABLED)" == "true" ]] ||
        fail "The API service runs PAY.JP, but not in the Demo's test mode."
    payjp_public_key="$(service_setting APP_PAYMENT_PAYJP_PUBLICKEY)"
    payjp_new_checkouts_enabled="$(service_setting APP_PAYMENT_PAYJP_NEWCHECKOUTSENABLED)"
    validate_value "The PAY.JP public key" "$PAYJP_PUBLIC_KEY_PATTERN" "$payjp_public_key"
    validate_value "The PAY.JP new-checkout switch" "$BOOLEAN_PATTERN" "$payjp_new_checkouts_enabled"
    log "PAY.JP test mode is on for the Demo (new checkouts: $payjp_new_checkouts_enabled)."
}

# The Cognito and legacy sign-in settings: every APP_AUTH_ setting of the revision,
# as the NAME=value pairs deploy-api.sh takes, or nothing for a revision without any.
# deploy-api.sh refuses a name or a value it does not know, so a new setting is never
# left out in silence.
load_auth_configuration() {
    local name value

    auth_settings=""
    while IFS=$'\t' read -r name value; do
        [[ "$name" == APP_AUTH_* ]] || continue
        auth_settings+="${auth_settings:+ }$name=$value"
    done <<<"$service_settings"
    if [[ -z "$auth_settings" ]]; then
        log "The service has no Cognito settings: the API keeps its own sign-in."
        return 0
    fi
    log "Cognito sign-in for the API: $(service_setting APP_AUTH_COGNITO_ENABLED)."
}

deploy_script_path() {
    local deploy_script="${DEPLOY_API_SCRIPT:-$SCRIPT_DIRECTORY/deploy-api.sh}"

    [[ -x "$deploy_script" ]] ||
        fail "The reviewed deployment script is missing or not executable: $deploy_script"
    printf '%s' "$deploy_script"
}

# Runs deploy-api.sh with the resolved release and settings. The digest and the
# deployment get the same environment, so the digest compared here is the one
# the deployment labels its container with.
with_deployment_environment() {
    IMAGE_REF="$image_reference" \
        DB_HOST="$db_host" \
        DB_PORT="$db_port" \
        DB_NAME="$db_name" \
        DB_USERNAME="$db_username" \
        APP_CORS_ALLOWED_ORIGINS="$cors_allowed_origins" \
        PAYMENT_PROVIDER="$payment_provider" \
        PAYJP_PUBLIC_KEY="$payjp_public_key" \
        PAYJP_NEW_CHECKOUTS_ENABLED="$payjp_new_checkouts_enabled" \
        CART_STORE="$cart_store" \
        RECEIPT_STORAGE="$receipt_storage" \
        RECEIPT_BUCKET="$receipt_bucket" \
        APP_AUTH_SETTINGS="$auth_settings" \
        "$@"
}

resolve_desired_config_digest() {
    local deploy_script

    deploy_script="$(deploy_script_path)" || exit 1
    desired_config_digest="$(with_deployment_environment "$deploy_script" --print-config-digest)" ||
        fail "Unable to compute the digest of the runtime settings."
    validate_value "The digest of the runtime settings" "$CONFIG_DIGEST_PATTERN" "$desired_config_digest"
}

run_deployment() {
    local deploy_script
    local status=0

    deploy_script="$(deploy_script_path)" || exit 1

    log "Deploying $desired_image_sha through $deploy_script."
    with_deployment_environment "$deploy_script" || status=$?

    if (( status != 0 )); then
        printf '[deploy-from-ssm] ERROR: %s\n' \
            "deploy-api.sh failed with exit code $status." >&2
        printf '[deploy-from-ssm] ERROR: %s\n' \
            "The last known good image SHA is left unchanged." >&2
        exit "$status"
    fi
}

record_last_known_good() {
    log "Recording $desired_image_sha as the last known good image."
    AWS_PAGER="" aws ssm put-parameter \
        --region "$EXPECTED_REGION" \
        --name "$LAST_KNOWN_GOOD_IMAGE_SHA_PARAMETER" \
        --value "$desired_image_sha" \
        --type String \
        --overwrite >/dev/null ||
        fail "The deployment succeeded but the last known good image SHA could not be recorded."
}

# A deployment can succeed on the host and still fail to record its result if
# the final PutParameter call does not land. That would leave the host running
# the desired release while the rollback reference still points at the previous
# one, permanently. When the host is already converged and healthy, reconcile
# the recorded value instead of assuming it is correct.
reconcile_last_known_good() {
    local recorded

    recorded="$(read_required_parameter "$LAST_KNOWN_GOOD_IMAGE_SHA_PARAMETER")"
    validate_value "The recorded last known good image SHA" "$SHA_PATTERN" "$recorded"

    if [[ "$recorded" == "$desired_image_sha" ]]; then
        log "The host already runs $desired_image_sha and is ready. Nothing to deploy."
        return 0
    fi

    log "The host already runs $desired_image_sha and passes readiness, but the last known good image is still $recorded."
    record_last_known_good
    log "Deployment state reconciled to $desired_image_sha without redeploying."
}

main() {
    local command_name

    (( $# == 0 )) || fail "Usage: deploy-api-from-ssm.sh"

    for command_name in aws curl docker flock grep; do
        require_command "$command_name"
    done

    resolve_readiness_budget

    acquire_deployment_lock

    resolve_desired_image

    # The settings are read before the convergence decision, so a settings
    # change at the same image is seen, and a host whose settings cannot be
    # read stops here instead of passing as converged.
    load_runtime_configuration
    resolve_desired_config_digest

    if converged_already; then
        reconcile_last_known_good
        return 0
    fi

    run_deployment
    record_last_known_good
    log "Deployment of $desired_image_sha completed and recorded."
}

main "$@"
