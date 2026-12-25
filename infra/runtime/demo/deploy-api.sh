#!/usr/bin/env bash

set -euo pipefail

readonly NETWORK_NAME="ec-portfolio-demo"
readonly API_CONTAINER="ec-portfolio-demo-api"
readonly API_CANDIDATE_CONTAINER="ec-portfolio-demo-api-candidate"
readonly API_ROLLBACK_CONTAINER="ec-portfolio-demo-api-rollback"
readonly VALKEY_CONTAINER="ec-portfolio-demo-valkey"
readonly VALKEY_IMAGE="valkey/valkey:8.1.9-alpine"
readonly DB_PASSWORD_PARAMETER="/ec-portfolio/demo/db/master-password"
readonly JWT_SECRET_PARAMETER="/ec-portfolio/demo/app/auth-jwt-secret"
# Read only when the caller passes PAYMENT_PROVIDER=payjp (PAY.JP test mode on the
# Demo, docs/payjp-demo-activation.md); the host role is granted them only then.
readonly PAYJP_SECRET_KEY_PARAMETER="/ec-portfolio/demo/payjp/secret-key"
readonly PAYJP_WEBHOOK_TOKEN_PARAMETER="/ec-portfolio/demo/payjp/webhook-token"
readonly PAYJP_MIN_WEBHOOK_TOKEN_LENGTH=16
# The table and the Region of api_storage.tf, for the carts (#230) and the
# receipts (#229). Whether they are used is the caller's CART_STORE and
# RECEIPT_STORAGE.
readonly CART_TABLE="ec-portfolio-demo-cart"
readonly STORAGE_REGION="ap-northeast-1"
# Where refresh-api-credentials.sh writes the credentials of the API's role. The
# directory is mounted, never the file: a mounted file keeps showing the one that
# was replaced. 10001 is the API container's group.
readonly API_CREDENTIALS_DIRECTORY="/run/ec-portfolio/api-credentials"
readonly API_GROUP_ID=10001
readonly READINESS_URL="http://127.0.0.1:8080/actuator/health/readiness"
readonly READINESS_ATTEMPTS=36
readonly READINESS_INTERVAL_SECONDS=5
readonly VALKEY_HEALTH_ATTEMPTS=30
readonly VALKEY_HEALTH_INTERVAL_SECONDS=2

# Both readiness loops spend this per attempt on top of their interval, so it is
# part of the configured wait budget rather than an implementation detail. It is
# named here so deploy-runtime.test.sh can read one source of truth instead of
# re-deriving the number from a literal buried in two curl invocations.
readonly READINESS_CURL_MAX_TIME_SECONDS=3

# SIGTERM grace given to the outgoing API container before SIGKILL. Every
# deployment after the first passes through this wait, so it counts towards the
# configured budget too.
readonly API_STOP_GRACE_SECONDS=30

# The label holding the SHA-256 of the container's non-secret settings
# (public_runtime_environment). deploy-api-from-ssm.sh compares it with the
# digest of the settings it is about to deploy, so a settings change at the
# same image SHA is deployed instead of being taken for converged (#196).
readonly CONFIG_DIGEST_LABEL="ec-portfolio.config-digest"
# Prints that digest for the settings in the environment and exits: no AWS or
# Docker call, no secret read, no root needed.
readonly PRINT_CONFIG_DIGEST_OPTION="--print-config-digest"

runtime_directory=""
runtime_environment_file=""
config_digest=""
db_password_value=""
jwt_secret_value=""
payjp_secret_key_value=""
payjp_webhook_token_value=""
ecr_registry=""
ecr_region=""
ecr_login_succeeded="false"
replacement_started="false"
rollback_pending="false"

log() {
    printf '[deploy] %s\n' "$*"
}

fail() {
    printf '[deploy] ERROR: %s\n' "$*" >&2
    exit 1
}

require_command() {
    command -v "$1" >/dev/null 2>&1 || fail "Required command is not available: $1"
}

container_exists() {
    docker container inspect "$1" >/dev/null 2>&1
}

container_role() {
    docker container inspect --format '{{ index .Config.Labels "ec-portfolio.role" }}' "$1" 2>/dev/null || true
}

cleanup() {
    local exit_code=$?
    # Order matters. The status has to be captured first, then the signals
    # ignored, and only then the EXIT trap cleared. Clearing EXIT first would
    # leave a window where a second TERM or INT still runs the signal handler:
    # it would call exit, find no EXIT trap left, and terminate without the
    # rollback below. A second signal must not cut the rollback in half either;
    # that would leave exactly the half-replaced state this cleanup exists to
    # undo. Only SIGKILL can interrupt from here on.
    trap '' TERM INT
    trap - EXIT

    if (( exit_code != 0 )) && [[ "$replacement_started" == "true" ]]; then
        log "Deployment failed after replacement started; removing the failed API container."
        docker rm -f "$API_CONTAINER" >/dev/null 2>&1 || true

        if [[ "$rollback_pending" == "true" ]] && container_exists "$API_ROLLBACK_CONTAINER"; then
            log "Restoring the previous API container."
            docker rename "$API_ROLLBACK_CONTAINER" "$API_CONTAINER" >/dev/null 2>&1 || true
            docker start "$API_CONTAINER" >/dev/null 2>&1 || true
        fi
    fi

    if command -v docker >/dev/null 2>&1 && container_exists "$API_CANDIDATE_CONTAINER"; then
        docker rm -f "$API_CANDIDATE_CONTAINER" >/dev/null 2>&1 || true
    fi

    if [[ -n "$runtime_directory" && "$runtime_directory" == /run/ec-portfolio-demo-deploy.* ]]; then
        rm -rf -- "$runtime_directory"
    fi

    if [[ "$ecr_login_succeeded" == "true" && -n "$ecr_registry" ]] &&
        command -v docker >/dev/null 2>&1; then
        docker logout "$ecr_registry" >/dev/null 2>&1 || true
    fi

    unset db_password_value jwt_secret_value
    exit "$exit_code"
}

# Bash does run the EXIT trap when an untrapped SIGTERM ends the shell, but the
# status cleanup() observes there is 0. That makes cleanup take the success path
# and skip the replacement rollback, which is the one case where skipping it
# leaves the host with the previous API container renamed aside and nothing
# serving. Exiting explicitly with the conventional 128+signal status makes the
# existing rollback condition evaluate correctly on a signal as well.
#
# SIGKILL cannot be trapped, so it still bypasses this entirely. Anything that
# terminates this script has to allow enough grace after SIGTERM for the
# rollback in cleanup() to finish.
trap 'exit 143' TERM
trap 'exit 130' INT
trap cleanup EXIT

require_environment() {
    local variable_name="$1"
    local variable_value="${!variable_name-}"
    [[ -n "$variable_value" ]] || fail "Required environment variable is missing: $variable_name"
}

validate_env_file_value() {
    local variable_name="$1"
    local variable_value="$2"

    case "$variable_value" in
        *$'\n'* | *$'\r'*)
            fail "$variable_name must not contain line breaks."
            ;;
    esac
}

# PAYMENT_PROVIDER is empty or unset (the mock provider, as before) or payjp, with
# a PAY.JP test public key and the new-checkout switch.
validate_payment_inputs() {
    case "${PAYMENT_PROVIDER-}" in
        "") return 0 ;;
        payjp) ;;
        *) fail "PAYMENT_PROVIDER must be empty or payjp." ;;
    esac
    [[ "${PAYJP_PUBLIC_KEY-}" =~ ^pk_test_[A-Za-z0-9]+$ ]] ||
        fail "PAYJP_PUBLIC_KEY must be a PAY.JP test public key."
    [[ "${PAYJP_NEW_CHECKOUTS_ENABLED-}" =~ ^(true|false)$ ]] ||
        fail "PAYJP_NEW_CHECKOUTS_ENABLED must be true or false."
}

# Where the API keeps the carts and the receipts: all three, or none of them for the
# settings of a revision from before api_storage.tf. One alone is a lost setting, and
# must not turn into an empty cart for every member.
validate_storage_inputs() {
    [[ -n "${CART_STORE-}${RECEIPT_STORAGE-}${RECEIPT_BUCKET-}" ]] || return 0
    [[ "${CART_STORE-}" =~ ^(valkey|dynamodb)$ ]] ||
        fail "CART_STORE must be valkey or dynamodb."
    [[ "${RECEIPT_STORAGE-}" =~ ^(none|s3)$ ]] ||
        fail "RECEIPT_STORAGE must be none or s3."
    [[ "${RECEIPT_BUCKET-}" =~ ^[a-z0-9][a-z0-9-]{1,61}[a-z0-9]$ ]] ||
        fail "RECEIPT_BUCKET must be a bucket name."
}

# The non-secret settings, shared by a deployment and the digest-only mode, so
# the digest is always taken over settings a deployment would accept.
validate_configuration_inputs() {
    local variable_name
    local db_port_number

    for variable_name in DB_HOST DB_PORT DB_NAME DB_USERNAME APP_CORS_ALLOWED_ORIGINS; do
        require_environment "$variable_name"
        validate_env_file_value "$variable_name" "${!variable_name}"
    done

    validate_payment_inputs
    validate_storage_inputs
    validate_auth_settings

    [[ "$DB_PORT" =~ ^[0-9]{1,5}$ ]] || fail "DB_PORT must be a numeric TCP port."
    db_port_number=$((10#$DB_PORT))
    (( db_port_number >= 1 && db_port_number <= 65535 )) || fail "DB_PORT must be between 1 and 65535."
}

validate_inputs() {
    local image_pattern

    (( $# == 0 )) || fail "Secrets and deployment values must be provided through the documented environment variables."
    (( EUID == 0 )) || fail "Run as root with sudo --preserve-env for the required non-secret inputs."

    require_environment IMAGE_REF
    validate_env_file_value IMAGE_REF "$IMAGE_REF"
    validate_configuration_inputs

    image_pattern='^([0-9]{12}[.]dkr[.]ecr[.]([a-z0-9-]+)[.]amazonaws[.]com)/ec-portfolio-demo-api:([0-9a-f]{40})$'
    [[ "$IMAGE_REF" != *:latest ]] || fail "IMAGE_REF must never use the latest tag."
    if [[ ! "$IMAGE_REF" =~ $image_pattern ]]; then
        fail "IMAGE_REF must be the full Demo ECR reference tagged with a 40-character lowercase Git SHA."
    fi

    ecr_registry="${BASH_REMATCH[1]}"
    ecr_region="${BASH_REMATCH[2]}"
}

# The API's Cognito and legacy sign-in settings (cognito_settings.tf), as
# space-separated NAME=value pairs in APP_AUTH_SETTINGS, or nothing for the
# API's defaults. Every name must be known and each value in its own shape;
# Cognito comes with all five of its settings or none, and a legacy flag may be
# off only with Cognito on. The values are public, but a refusal still names
# the setting, not its value.
validate_auth_settings() {
    local pair name value names=" " cognito_count=0 cognito_enabled=""
    local -a pairs=()

    [[ -n "${APP_AUTH_SETTINGS-}" ]] || return 0
    [[ "$APP_AUTH_SETTINGS" =~ ^APP_AUTH_[A-Z_]+=[^[:space:]]+(\ APP_AUTH_[A-Z_]+=[^[:space:]]+)*$ ]] ||
        fail "APP_AUTH_SETTINGS must be space-separated APP_AUTH_ NAME=value pairs."
    read -r -a pairs <<<"$APP_AUTH_SETTINGS"

    for pair in "${pairs[@]}"; do
        name="${pair%%=*}"
        value="${pair#*=}"
        [[ "$names" != *" $name "* ]] || fail "APP_AUTH_SETTINGS names $name twice."
        names+="$name "
        case "$name" in
            APP_AUTH_COGNITO_ENABLED)
                [[ "$value" =~ ^(true|false)$ ]] || fail "$name must be true or false."
                cognito_enabled="$value"
                cognito_count=$((cognito_count + 1))
                ;;
            APP_AUTH_COGNITO_ISSUER)
                [[ "$value" =~ ^https://cognito-idp\.ap-northeast-1\.amazonaws\.com/ap-northeast-1_[A-Za-z0-9]+$ ]] ||
                    fail "$name must be the issuer of a Demo user pool."
                cognito_count=$((cognito_count + 1))
                ;;
            APP_AUTH_COGNITO_MANAGED_LOGIN_URL)
                [[ "$value" =~ ^https://[a-z0-9-]+\.auth\.ap-northeast-1\.amazoncognito\.com$ ]] ||
                    fail "$name must be the managed login URL of a Demo user pool domain."
                cognito_count=$((cognito_count + 1))
                ;;
            APP_AUTH_COGNITO_STORE_CLIENT_ID | APP_AUTH_COGNITO_ADMIN_CLIENT_ID)
                [[ "$value" =~ ^[a-z0-9]{1,128}$ ]] || fail "$name must be an app client ID."
                cognito_count=$((cognito_count + 1))
                ;;
            APP_AUTH_LEGACY_ADMIN_ENABLED | APP_AUTH_LEGACY_SIGNUP_ENABLED)
                [[ "$value" =~ ^(true|false)$ ]] || fail "$name must be true or false."
                ;;
            *)
                fail "APP_AUTH_SETTINGS names an unknown setting: $name"
                ;;
        esac
    done

    (( cognito_count == 0 || cognito_count == 5 )) ||
        fail "APP_AUTH_SETTINGS must carry all five Cognito settings or none."
    if [[ "$names" == *" APP_AUTH_LEGACY_ADMIN_ENABLED "* || "$names" == *" APP_AUTH_LEGACY_SIGNUP_ENABLED "* ]]; then
        [[ "$cognito_enabled" == "true" ]] ||
            fail "A legacy sign-in flag may be set only with APP_AUTH_COGNITO_ENABLED=true."
    fi
}

# The env file lines of the auth settings, one pair per line, or nothing.
api_auth_runtime_environment() {
    local -a pairs=()

    [[ -n "${APP_AUTH_SETTINGS-}" ]] || return 0
    read -r -a pairs <<<"$APP_AUTH_SETTINGS"
    printf '%s\n' "${pairs[@]}"
}

validate_prerequisites() {
    local command_name
    local network_contract

    for command_name in aws curl docker grep install mktemp rm sha256sum; do
        require_command "$command_name"
    done

    docker info >/dev/null 2>&1 || fail "Docker daemon is not available."
    docker network inspect "$NETWORK_NAME" >/dev/null 2>&1 ||
        fail "Docker network $NETWORK_NAME is missing. Run bootstrap-host.sh first."
    network_contract="$(docker network inspect --format '{{.Driver}}|{{.Scope}}|{{.Internal}}' "$NETWORK_NAME")"
    [[ "$network_contract" == "bridge|local|false" ]] ||
        fail "Docker network $NETWORK_NAME does not match the required local bridge contract."

    if container_exists "$API_ROLLBACK_CONTAINER"; then
        fail "A rollback container already exists. Inspect it before another deployment."
    fi

    if container_exists "$API_CANDIDATE_CONTAINER" &&
        [[ "$(container_role "$API_CANDIDATE_CONTAINER")" != "api-candidate" ]]; then
        fail "The candidate container name is owned by an unmanaged container."
    fi

    if container_exists "$API_CONTAINER" && [[ "$(container_role "$API_CONTAINER")" != "api" ]]; then
        fail "The API container name is owned by an unmanaged container."
    fi
}

login_and_pull_api_image() {
    log "Authenticating the host Docker client to ECR."
    if ! AWS_PAGER="" aws ecr get-login-password --region "$ecr_region" |
        docker login --username AWS --password-stdin "$ecr_registry" >/dev/null; then
        fail "ECR login failed."
    fi
    ecr_login_succeeded="true"

    log "Pulling the immutable API image."
    docker pull "$IMAGE_REF" >/dev/null
}

valkey_container_matches_contract() {
    local image_name
    local network_mode
    local published_ports
    local restart_policy
    local role

    image_name="$(docker inspect --format '{{.Config.Image}}' "$VALKEY_CONTAINER")"
    network_mode="$(docker inspect --format '{{.HostConfig.NetworkMode}}' "$VALKEY_CONTAINER")"
    published_ports="$(docker port "$VALKEY_CONTAINER" 2>/dev/null || true)"
    restart_policy="$(docker inspect --format '{{.HostConfig.RestartPolicy.Name}}' "$VALKEY_CONTAINER")"
    role="$(container_role "$VALKEY_CONTAINER")"

    [[ "$image_name" == "$VALKEY_IMAGE" &&
        "$network_mode" == "$NETWORK_NAME" &&
        -z "$published_ports" &&
        "$restart_policy" == "unless-stopped" &&
        "$role" == "valkey" ]]
}

start_valkey_container() {
    docker run --detach \
        --name "$VALKEY_CONTAINER" \
        --network "$NETWORK_NAME" \
        --network-alias valkey \
        --restart unless-stopped \
        --security-opt no-new-privileges:true \
        --label ec-portfolio.runtime=demo \
        --label ec-portfolio.role=valkey \
        --health-cmd 'valkey-cli ping' \
        --health-interval 10s \
        --health-timeout 3s \
        --health-retries 5 \
        --health-start-period 5s \
        "$VALKEY_IMAGE" \
        valkey-server --save '' --appendonly no >/dev/null
}

wait_for_valkey() {
    local attempt
    local health_status

    for ((attempt = 1; attempt <= VALKEY_HEALTH_ATTEMPTS; attempt++)); do
        health_status="$(
            docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' \
                "$VALKEY_CONTAINER" 2>/dev/null || true
        )"
        if [[ "$health_status" == "healthy" ]]; then
            log "Valkey is healthy on the private Docker network."
            return 0
        fi
        sleep "$VALKEY_HEALTH_INTERVAL_SECONDS"
    done

    fail "Valkey did not become healthy within the bounded timeout."
}

ensure_valkey() {
    log "Pulling the pinned official Valkey image."
    docker pull "$VALKEY_IMAGE" >/dev/null

    if container_exists "$VALKEY_CONTAINER"; then
        if valkey_container_matches_contract; then
            if [[ "$(docker inspect --format '{{.State.Running}}' "$VALKEY_CONTAINER")" != "true" ]]; then
                log "Starting the existing managed Valkey container."
                docker start "$VALKEY_CONTAINER" >/dev/null
            fi
        else
            log "Replacing the Valkey container to restore the runtime contract."
            docker rm -f "$VALKEY_CONTAINER" >/dev/null
            start_valkey_container
        fi
    else
        log "Starting the managed Valkey container."
        start_valkey_container
    fi

    wait_for_valkey
}

read_secure_parameter() {
    local parameter_name="$1"

    AWS_PAGER="" aws ssm get-parameter \
        --region "$ecr_region" \
        --name "$parameter_name" \
        --with-decryption \
        --query 'Parameter.Value' \
        --output text
}

load_secrets() {
    log "Reading the approved SecureString parameters with the EC2 instance role."
    db_password_value="$(read_secure_parameter "$DB_PASSWORD_PARAMETER")"
    jwt_secret_value="$(read_secure_parameter "$JWT_SECRET_PARAMETER")"

    [[ -n "$db_password_value" && "$db_password_value" != "None" ]] ||
        fail "The database password parameter returned no value."
    [[ -n "$jwt_secret_value" && "$jwt_secret_value" != "None" ]] ||
        fail "The JWT secret parameter returned no value."

    validate_env_file_value DB_PASSWORD "$db_password_value"
    validate_env_file_value APP_AUTH_JWT_SECRET "$jwt_secret_value"

    load_payjp_secrets
}

# The two PAY.JP secrets, only for PAYMENT_PROVIDER=payjp. The messages never
# contain a value: a refused key or token is named, not printed.
load_payjp_secrets() {
    payjp_secret_key_value=""
    payjp_webhook_token_value=""
    [[ "${PAYMENT_PROVIDER-}" == "payjp" ]] || return 0

    log "Reading the PAY.JP test-mode secrets with the EC2 instance role."
    payjp_secret_key_value="$(read_secure_parameter "$PAYJP_SECRET_KEY_PARAMETER")" ||
        fail "Unable to read the PAY.JP secret key parameter."
    payjp_webhook_token_value="$(read_secure_parameter "$PAYJP_WEBHOOK_TOKEN_PARAMETER")" ||
        fail "Unable to read the PAY.JP webhook token parameter."

    [[ "$payjp_secret_key_value" =~ ^sk_test_[A-Za-z0-9]+$ ]] ||
        fail "The PAY.JP secret key parameter does not hold a PAY.JP test secret key."
    [[ ${#payjp_webhook_token_value} -ge $PAYJP_MIN_WEBHOOK_TOKEN_LENGTH &&
        "$payjp_webhook_token_value" != sk_* && "$payjp_webhook_token_value" != pk_* &&
        ! "$payjp_webhook_token_value" =~ [[:space:]] ]] ||
        fail "The PAY.JP webhook token parameter does not hold a usable webhook token."
}

# The non-secret env file lines of PAY.JP test mode, or nothing for the mock
# provider.
payjp_public_runtime_environment() {
    [[ "${PAYMENT_PROVIDER-}" == "payjp" ]] || return 0
    printf '%s\n' \
        'APP_PAYMENT_PROVIDER=payjp' \
        'APP_PAYMENT_PAYJP_MODE=test' \
        'APP_PAYMENT_PAYJP_DEMOTESTENABLED=true' \
        "APP_PAYMENT_PAYJP_PUBLICKEY=$PAYJP_PUBLIC_KEY" \
        "APP_PAYMENT_PAYJP_NEWCHECKOUTSENABLED=$PAYJP_NEW_CHECKOUTS_ENABLED"
}

# The two PAY.JP secrets as env file lines, or nothing for the mock provider.
payjp_secret_runtime_environment() {
    [[ "${PAYMENT_PROVIDER-}" == "payjp" ]] || return 0
    printf '%s\n' \
        "APP_PAYMENT_PAYJP_SECRETKEY=$payjp_secret_key_value" \
        "APP_PAYMENT_PAYJP_WEBHOOKTOKEN=$payjp_webhook_token_value"
}

# The env file lines of the carts and the receipts, all of them while both are
# off as well, as in the Spot task (api_storage.tf), or none when the service has
# none. The credentials themselves are in the mounted file only.
storage_runtime_environment() {
    [[ -n "${CART_STORE-}" ]] || return 0
    printf '%s\n' \
        'APP_AWS_CREDENTIALS=file' \
        "APP_CART_STORE=$CART_STORE" \
        "APP_CART_DYNAMODB_TABLE=$CART_TABLE" \
        "APP_CART_DYNAMODB_REGION=$STORAGE_REGION" \
        "APP_RECEIPT_STORAGE=$RECEIPT_STORAGE" \
        "APP_RECEIPT_S3_BUCKET=$RECEIPT_BUCKET" \
        "APP_RECEIPT_S3_REGION=$STORAGE_REGION"
}

# Every env file line that holds no secret. Their digest labels the container
# (CONFIG_DIGEST_LABEL), so a setting added here is one whose change redeploys
# the standby at the same image. A new setting that is not a secret belongs
# here, not in secret_runtime_environment.
public_runtime_environment() {
    printf '%s\n' \
        'SPRING_PROFILES_ACTIVE=demo' \
        "DB_HOST=$DB_HOST" \
        "DB_PORT=$DB_PORT" \
        "DB_NAME=$DB_NAME" \
        "DB_USERNAME=$DB_USERNAME" \
        'REDIS_HOST=valkey' \
        'REDIS_PORT=6379' \
        "APP_CORS_ALLOWED_ORIGINS=$APP_CORS_ALLOWED_ORIGINS" \
        'APP_OPENAPI_ENABLED=false'
    storage_runtime_environment
    payjp_public_runtime_environment
    api_auth_runtime_environment
}

# The env file lines that hold a secret. They are never part of the digest, so
# the label carries nothing derived from a secret, and a rotated secret alone
# does not redeploy the standby.
secret_runtime_environment() {
    printf '%s\n' \
        "DB_PASSWORD=$db_password_value" \
        "APP_AUTH_JWT_SECRET=$jwt_secret_value"
    payjp_secret_runtime_environment
}

# The SHA-256 of the non-secret settings, as 64 lowercase hex characters.
compute_config_digest() {
    local digest

    digest="$(public_runtime_environment | sha256sum)" ||
        fail "Unable to compute the configuration digest."
    digest="${digest%% *}"
    [[ "$digest" =~ ^[0-9a-f]{64}$ ]] || fail "The configuration digest is malformed."
    printf '%s' "$digest"
}

write_runtime_environment() {
    umask 077
    runtime_directory="$(mktemp -d /run/ec-portfolio-demo-deploy.XXXXXX)"
    runtime_environment_file="$runtime_directory/api-runtime.env"

    {
        public_runtime_environment
        secret_runtime_environment
    } >"$runtime_environment_file"
    config_digest="$(compute_config_digest)"
}

# Docker refuses to mount a directory that does not exist. At boot tmpfiles.d
# creates it (ec-portfolio-api-credentials.conf); this covers a host where that
# has not run since the installation. An empty directory is fine: the API reads
# the file when it calls AWS, not when it starts.
ensure_credentials_directory() {
    install -d -o root -g "$API_GROUP_ID" -m 0750 "$API_CREDENTIALS_DIRECTORY" ||
        fail "Unable to create $API_CREDENTIALS_DIRECTORY."
}

readiness_response_is_up() {
    grep -Eq '"status"[[:space:]]*:[[:space:]]*"UP"'
}

wait_for_candidate_readiness() {
    local attempt
    local response

    for ((attempt = 1; attempt <= READINESS_ATTEMPTS; attempt++)); do
        if response="$(
            docker exec "$API_CANDIDATE_CONTAINER" \
                curl --fail --silent --show-error \
                --max-time "$READINESS_CURL_MAX_TIME_SECONDS" \
                http://127.0.0.1:8080/actuator/health/readiness 2>/dev/null
        )" && printf '%s' "$response" | readiness_response_is_up; then
            log "Candidate API readiness is UP."
            return 0
        fi
        sleep "$READINESS_INTERVAL_SECONDS"
    done

    return 1
}

wait_for_host_readiness() {
    local attempt
    local response

    for ((attempt = 1; attempt <= READINESS_ATTEMPTS; attempt++)); do
        if response="$(curl --fail --silent --show-error \
            --max-time "$READINESS_CURL_MAX_TIME_SECONDS" "$READINESS_URL" 2>/dev/null)" &&
            printf '%s' "$response" | readiness_response_is_up; then
            log "Final API readiness is UP on 127.0.0.1:8080."
            return 0
        fi
        sleep "$READINESS_INTERVAL_SECONDS"
    done

    return 1
}

run_api_candidate() {
    if container_exists "$API_CANDIDATE_CONTAINER"; then
        docker rm -f "$API_CANDIDATE_CONTAINER" >/dev/null
    fi

    log "Starting an internal candidate API container without a host port."
    docker run --detach \
        --name "$API_CANDIDATE_CONTAINER" \
        --network "$NETWORK_NAME" \
        --restart no \
        --security-opt no-new-privileges:true \
        --env-file "$runtime_environment_file" \
        --mount "type=bind,src=$API_CREDENTIALS_DIRECTORY,dst=$API_CREDENTIALS_DIRECTORY,readonly" \
        --label ec-portfolio.runtime=demo \
        --label ec-portfolio.role=api-candidate \
        --label "$CONFIG_DIGEST_LABEL=$config_digest" \
        "$IMAGE_REF" >/dev/null

    if ! wait_for_candidate_readiness; then
        fail "Candidate API did not become ready within the bounded timeout."
    fi

    docker rm -f "$API_CANDIDATE_CONTAINER" >/dev/null
}

replace_api_container() {
    if container_exists "$API_CONTAINER"; then
        log "Stopping the current API container after candidate verification."
        docker stop --time "$API_STOP_GRACE_SECONDS" "$API_CONTAINER" >/dev/null
        docker rename "$API_CONTAINER" "$API_ROLLBACK_CONTAINER"
        rollback_pending="true"
    fi
    replacement_started="true"

    log "Starting the final API container on loopback only."
    docker run --detach \
        --name "$API_CONTAINER" \
        --network "$NETWORK_NAME" \
        --publish 127.0.0.1:8080:8080 \
        --restart unless-stopped \
        --security-opt no-new-privileges:true \
        --env-file "$runtime_environment_file" \
        --mount "type=bind,src=$API_CREDENTIALS_DIRECTORY,dst=$API_CREDENTIALS_DIRECTORY,readonly" \
        --label ec-portfolio.runtime=demo \
        --label ec-portfolio.role=api \
        --label "$CONFIG_DIGEST_LABEL=$config_digest" \
        "$IMAGE_REF" >/dev/null

    if ! wait_for_host_readiness; then
        fail "Final API did not become ready within the bounded timeout."
    fi

    if [[ "$rollback_pending" == "true" ]]; then
        docker rm "$API_ROLLBACK_CONTAINER" >/dev/null
        rollback_pending="false"
    fi
    replacement_started="false"
}

# The digest-only mode. The traps are cleared first: there is nothing to clean up,
# and cleanup() would otherwise call Docker on the way out.
print_config_digest() {
    trap - EXIT TERM INT
    require_command sha256sum
    validate_configuration_inputs
    compute_config_digest
    printf '\n'
}

main() {
    if (( $# == 1 )) && [[ "$1" == "$PRINT_CONFIG_DIGEST_OPTION" ]]; then
        print_config_digest
        return 0
    fi

    validate_inputs "$@"
    validate_prerequisites
    login_and_pull_api_image
    ensure_valkey
    load_secrets
    write_runtime_environment
    ensure_credentials_directory
    run_api_candidate
    replace_api_container
    log "Demo API deployment completed successfully."
}

# Sourcing installs the signal and exit traps without running a deployment,
# which is how deploy-api.test.sh drives the real cleanup() through the signal
# paths. Running the script normally is unchanged. The same guard is used by
# deploy-runtime.sh.
if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
    main "$@"
fi
