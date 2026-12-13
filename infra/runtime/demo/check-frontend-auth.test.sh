#!/usr/bin/env bash

# check-frontend-auth.sh against each accepted and refused setting, and the
# workflow contract: both production build steps set the four (store) or three
# (admin) values as literals and run the check before the build.

set -euo pipefail

readonly SCRIPT_DIRECTORY="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
readonly CHECK="$SCRIPT_DIRECTORY/check-frontend-auth.sh"
readonly WORKFLOW="$SCRIPT_DIRECTORY/../../../.github/workflows/ci.yml"

readonly LOGIN_URL="https://ec-portfolio-demo.auth.ap-northeast-1.amazoncognito.com"
readonly CLIENT_ID="mockstoreclient0000000000a"

fail() {
    printf '[check-frontend-auth-test] FAIL: %s\n' "$*" >&2
    exit 1
}

# run <frontend> <enabled> <url> <client> [<account settings>|unset]
run() {
    local frontend="$1" enabled="$2" url="$3" client="$4" account="${5-unset}"
    if [[ "$account" == "unset" ]]; then
        env -u VITE_COGNITO_ACCOUNT_SETTINGS_ENABLED VITE_AUTH_COGNITO_ENABLED="$enabled" \
            VITE_COGNITO_MANAGED_LOGIN_URL="$url" VITE_COGNITO_CLIENT_ID="$client" "$CHECK" "$frontend" 2>&1
    else
        env VITE_AUTH_COGNITO_ENABLED="$enabled" VITE_COGNITO_MANAGED_LOGIN_URL="$url" \
            VITE_COGNITO_CLIENT_ID="$client" VITE_COGNITO_ACCOUNT_SETTINGS_ENABLED="$account" "$CHECK" "$frontend" 2>&1
    fi
}

accepts() {
    local output
    output="$(run "$@")" || fail "Refused: $* ($output)"
}

refuses() {
    local message="$1" output status=0
    shift
    output="$(run "$@")" || status=$?
    (( status != 0 )) || fail "Accepted: $*"
    printf '%s' "$output" | grep -Fq -- "$message" || fail "Refused without '$message': $output"
}

# --- Accepted ---------------------------------------------------------------
accepts store false "" "" false
accepts admin false "" ""
accepts store true "$LOGIN_URL" "$CLIENT_ID" false
accepts admin true "$LOGIN_URL" "$CLIENT_ID"

# --- Refused ----------------------------------------------------------------
refuses "VITE_AUTH_COGNITO_ENABLED must be true or false" store "" "" "" false
refuses "VITE_AUTH_COGNITO_ENABLED must be true or false" admin TRUE "$LOGIN_URL" "$CLIENT_ID"
refuses "stay empty" store false "$LOGIN_URL" "" false
refuses "stay empty" admin false "" "$CLIENT_ID"
refuses "VITE_COGNITO_MANAGED_LOGIN_URL must be" store true "" "$CLIENT_ID" false
refuses "VITE_COGNITO_MANAGED_LOGIN_URL must be" admin true "https://ec-portfolio-demo.auth.us-east-1.amazoncognito.com" "$CLIENT_ID"
refuses "VITE_COGNITO_MANAGED_LOGIN_URL must be" admin true "http://ec-portfolio-demo.auth.ap-northeast-1.amazoncognito.com" "$CLIENT_ID"
refuses "VITE_COGNITO_MANAGED_LOGIN_URL must be" admin true "$LOGIN_URL/login" "$CLIENT_ID"
refuses "VITE_COGNITO_CLIENT_ID must be an app client ID" store true "$LOGIN_URL" "" false
refuses "VITE_COGNITO_CLIENT_ID must be an app client ID" admin true "$LOGIN_URL" "MOCK-client"
refuses "must stay false (no account settings scope, #145)" store false "" "" true
refuses "must stay false (no account settings scope, #145)" store false "" "" unset
refuses "is a store setting" admin false "" "" false
refuses "Usage" both false "" ""

# --- The workflow: literals on each build step, the check before the build ---
# step <name>: the step's text, up to the next step.
step() {
    awk -v name="      - name: $1" '
        $0 == name { inside = 1; print; next }
        inside && /^      - name: / { exit }
        inside { print }
    ' "$WORKFLOW"
}

store_step="$(step "Build Store for production")"
admin_step="$(step "Build Admin for production")"
[[ -n "$store_step" && -n "$admin_step" ]] || fail "The production build steps are missing."

expected_store='        env:
          VITE_AUTH_COGNITO_ENABLED: "false"
          VITE_COGNITO_MANAGED_LOGIN_URL: ""
          VITE_COGNITO_CLIENT_ID: ""
          VITE_COGNITO_ACCOUNT_SETTINGS_ENABLED: "false"
        run: |
          set -euo pipefail
          infra/runtime/demo/check-frontend-auth.sh store
          npm run build --workspace=store-web'
expected_admin='        env:
          VITE_AUTH_COGNITO_ENABLED: "false"
          VITE_COGNITO_MANAGED_LOGIN_URL: ""
          VITE_COGNITO_CLIENT_ID: ""
        run: |
          set -euo pipefail
          infra/runtime/demo/check-frontend-auth.sh admin
          npm run build --workspace=admin-web'

# The literals may change in a reviewed PR (the values once the pool exists, a
# flag turned on); the check before the build may not go away.
# (A substring match: grep -F would take each line of a multi-line pattern alone.)
[[ "$store_step" == *"$(printf '%s' "$expected_store" | tail -4)"* ]] ||
    fail "The store build must run the check before the build."
[[ "$admin_step" == *"$(printf '%s' "$expected_admin" | tail -4)"* ]] ||
    fail "The admin build must run the check before the build."
for name in VITE_AUTH_COGNITO_ENABLED VITE_COGNITO_MANAGED_LOGIN_URL VITE_COGNITO_CLIENT_ID; do
    printf '%s' "$store_step" | grep -Eq "^          $name: \"[^\"\$]*\"$" || fail "The store build must set $name as a literal."
    printf '%s' "$admin_step" | grep -Eq "^          $name: \"[^\"\$]*\"$" || fail "The admin build must set $name as a literal."
done
printf '%s' "$store_step" | grep -Eq '^          VITE_COGNITO_ACCOUNT_SETTINGS_ENABLED: "false"$' ||
    fail "The store build must keep the account settings off."
# Nowhere else: no job-level value, no repository variable, no secret.
[[ "$(grep -v '^[[:space:]]*#' "$WORKFLOW" | grep -c 'VITE_AUTH_COGNITO_ENABLED\|VITE_COGNITO_')" == 7 ]] ||
    fail "The Cognito build values must appear on the two production build steps only."


printf '[check-frontend-auth-test] PASS\n'
