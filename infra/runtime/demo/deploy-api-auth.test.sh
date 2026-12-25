#!/usr/bin/env bash

# The API's Cognito and legacy sign-in settings in deploy-api.sh: the pairs it
# accepts in APP_AUTH_SETTINGS, the ones it refuses before any change, and the
# env file lines it writes.
#
# deploy-api.sh is sourced (its guard runs no deployment) in a subshell per
# case, with its traps cleared. Every value is a MOCK with the shape of a Demo
# user pool's settings; nothing is called.

set -euo pipefail

readonly SCRIPT_DIRECTORY="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
readonly DEPLOY_API_SCRIPT="$SCRIPT_DIRECTORY/deploy-api.sh"

readonly ISSUER="APP_AUTH_COGNITO_ISSUER=https://cognito-idp.ap-northeast-1.amazonaws.com/ap-northeast-1_MOCK0000"
readonly LOGIN_URL="APP_AUTH_COGNITO_MANAGED_LOGIN_URL=https://ec-portfolio-demo.auth.ap-northeast-1.amazoncognito.com"
readonly STORE_CLIENT="APP_AUTH_COGNITO_STORE_CLIENT_ID=mockstoreclient0000000000a"
readonly ADMIN_CLIENT="APP_AUTH_COGNITO_ADMIN_CLIENT_ID=mockadminclient0000000000a"
readonly COGNITO_SETTINGS="$ADMIN_CLIENT APP_AUTH_COGNITO_ENABLED=false $ISSUER $LOGIN_URL $STORE_CLIENT"
readonly COGNITO_ON="${COGNITO_SETTINGS/APP_AUTH_COGNITO_ENABLED=false/APP_AUTH_COGNITO_ENABLED=true}"

fail() {
    printf '[deploy-api-auth-test] FAIL: %s\n' "$*" >&2
    exit 1
}

# Runs one case in a sourced subshell with APP_AUTH_SETTINGS set to $1 (unset
# when $1 is the word unset). Prints its output; the status is the subshell's.
run_case() {
    local settings="$1" body="$2"
    (
        if [[ "$settings" == "unset" ]]; then unset APP_AUTH_SETTINGS; else export APP_AUTH_SETTINGS="$settings"; fi
        # shellcheck source=deploy-api.sh
        source "$DEPLOY_API_SCRIPT"
        trap - EXIT INT TERM
        eval "$body"
    ) 2>&1
}

accepts() {
    local settings="$1" expected="$2" output
    output="$(run_case "$settings" 'validate_auth_settings; api_auth_runtime_environment')" ||
        fail "Refused valid settings: $output"
    [[ "$output" == "$expected" ]] || fail "Wrote other env file lines for: $settings"
}

refuses() {
    local description="$1" settings="$2" message="$3" output status=0
    output="$(run_case "$settings" 'validate_auth_settings')" || status=$?
    (( status != 0 )) || fail "$description: accepted."
    [[ "$output" == *"$message"* ]] || fail "$description: refused without '$message': $output"
}

# --- Nothing: the API's defaults, no line -----------------------------------
accepts unset ""
accepts "" ""

# --- Each stage: the pairs, one per line, as given --------------------------
accepts "$COGNITO_SETTINGS" "$(printf '%s\n' $COGNITO_SETTINGS)"
accepts "$COGNITO_ON APP_AUTH_LEGACY_ADMIN_ENABLED=false" "$(printf '%s\n' $COGNITO_ON APP_AUTH_LEGACY_ADMIN_ENABLED=false)"
accepts "$COGNITO_ON APP_AUTH_LEGACY_ADMIN_ENABLED=false APP_AUTH_LEGACY_SIGNUP_ENABLED=false" \
    "$(printf '%s\n' $COGNITO_ON APP_AUTH_LEGACY_ADMIN_ENABLED=false APP_AUTH_LEGACY_SIGNUP_ENABLED=false)"

# The non-secret lines carry them, so the env file and the settings digest (#196)
# both do: a stage change redeploys a standby that already runs the image.
readonly BASE_SETTINGS='DB_HOST=db.example.test DB_PORT=3306 DB_NAME=ecportfolio DB_USERNAME=ecadmin APP_CORS_ALLOWED_ORIGINS=https://demo.example.test'
without="$(run_case unset "$BASE_SETTINGS; public_runtime_environment")" || fail "The lines without auth settings: $without"
with="$(run_case "$COGNITO_SETTINGS" "$BASE_SETTINGS; public_runtime_environment")" || fail "The lines with auth settings: $with"
[[ "$with" == "$without"$'\n'"$(printf '%s\n' $COGNITO_SETTINGS)" ]] ||
    fail "The non-secret environment must end with the auth settings."

digest() {
    run_case "$1" "$BASE_SETTINGS; print_config_digest"
}
off_digest="$(digest unset)" || fail "No digest without auth settings: $off_digest"
settings_digest="$(digest "$COGNITO_SETTINGS")" || fail "No digest with auth settings: $settings_digest"
on_digest="$(digest "$COGNITO_ON")" || fail "No digest with Cognito on: $on_digest"
[[ "$(digest "")" == "$off_digest" ]] || fail "Empty auth settings must give the digest of none."
[[ "$off_digest" != "$settings_digest" && "$settings_digest" != "$on_digest" && "$off_digest" != "$on_digest" ]] ||
    fail "Each Cognito stage must change the settings digest."
output="$(digest "APP_AUTH_LEGACY_ADMIN_ENABLED=false")" && fail "The digest must refuse settings a deployment refuses."
[[ "$output" == *"only with APP_AUTH_COGNITO_ENABLED=true"* ]] || fail "The refused digest must name the setting: $output"

# --- Refused before any change ----------------------------------------------
refuses "Not pairs" "APP_AUTH_COGNITO_ENABLED" "must be space-separated APP_AUTH_ NAME=value pairs"
refuses "Another prefix" "DB_PASSWORD=x" "must be space-separated APP_AUTH_ NAME=value pairs"
refuses "Two spaces" "APP_AUTH_COGNITO_ENABLED=true  $ISSUER" "must be space-separated APP_AUTH_ NAME=value pairs"
refuses "A tab" "$(printf 'APP_AUTH_COGNITO_ENABLED=true\t%s' "$ISSUER")" "must be space-separated APP_AUTH_ NAME=value pairs"
refuses "An unknown setting" "$COGNITO_SETTINGS APP_AUTH_JWT_SECRET=x" "names an unknown setting: APP_AUTH_JWT_SECRET"
refuses "A setting twice" "$COGNITO_SETTINGS APP_AUTH_COGNITO_ENABLED=true" "names APP_AUTH_COGNITO_ENABLED twice"
refuses "A flag that is not a boolean" "${COGNITO_SETTINGS/ENABLED=false/ENABLED=yes}" "APP_AUTH_COGNITO_ENABLED must be true or false"
refuses "Another issuer" "${COGNITO_SETTINGS/cognito-idp.ap-northeast-1/cognito-idp.us-east-1}" "APP_AUTH_COGNITO_ISSUER must be the issuer"
refuses "An issuer over HTTP" "${COGNITO_SETTINGS/https:\/\/cognito-idp/http://cognito-idp}" "APP_AUTH_COGNITO_ISSUER must be the issuer"
refuses "Another login host" "${COGNITO_SETTINGS/amazoncognito.com/example.com}" "APP_AUTH_COGNITO_MANAGED_LOGIN_URL must be"
refuses "A login URL with a path" "${COGNITO_SETTINGS/amazoncognito.com/amazoncognito.com\/login}" "APP_AUTH_COGNITO_MANAGED_LOGIN_URL must be"
refuses "A client ID of another shape" "${COGNITO_SETTINGS/mockstoreclient/MOCK-store}" "APP_AUTH_COGNITO_STORE_CLIENT_ID must be an app client ID"
refuses "Part of the Cognito settings" "APP_AUTH_COGNITO_ENABLED=true $ISSUER" "must carry all five Cognito settings or none"
refuses "Legacy ADMIN off without Cognito" "APP_AUTH_LEGACY_ADMIN_ENABLED=false" "only with APP_AUTH_COGNITO_ENABLED=true"
refuses "Legacy sign-up off with Cognito off" "$COGNITO_SETTINGS APP_AUTH_LEGACY_SIGNUP_ENABLED=false" "only with APP_AUTH_COGNITO_ENABLED=true"
refuses "A legacy flag that is not a boolean" "$COGNITO_ON APP_AUTH_LEGACY_SIGNUP_ENABLED=0" "APP_AUTH_LEGACY_SIGNUP_ENABLED must be true or false"

printf '[deploy-api-auth-test] PASS\n'
