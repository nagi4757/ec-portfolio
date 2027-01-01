#!/usr/bin/env bash

# check-frontend-auth.sh against each accepted and refused setting, and the
# workflow contract: both production build steps set the five (store) or three
# (admin) values as literals and run the check before the build.

set -euo pipefail

readonly SCRIPT_DIRECTORY="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
readonly CHECK="$SCRIPT_DIRECTORY/check-frontend-auth.sh"
readonly WORKFLOW="$SCRIPT_DIRECTORY/../../../.github/workflows/ci.yml"
readonly COGNITO_FILE="$SCRIPT_DIRECTORY/../../terraform/demo/cognito.tf"
readonly SETTINGS_FILE="$SCRIPT_DIRECTORY/../../terraform/demo/cognito_settings.tf"

readonly LOGIN_URL="https://ec-portfolio-demo.auth.ap-northeast-1.amazoncognito.com"
readonly CLIENT_ID="mockstoreclient0000000000a"

fail() {
    printf '[check-frontend-auth-test] FAIL: %s\n' "$*" >&2
    exit 1
}

# run <frontend> <enabled> <url> <client> [<account settings>|unset [<sign-up>|unset]]
run() {
    local frontend="$1" enabled="$2" url="$3" client="$4" account="${5-unset}" sign_up="${6-default}"
    local -a settings=("VITE_AUTH_COGNITO_ENABLED=$enabled" "VITE_COGNITO_MANAGED_LOGIN_URL=$url" "VITE_COGNITO_CLIENT_ID=$client")

    [[ "$account" == "unset" ]] || settings+=("VITE_COGNITO_ACCOUNT_SETTINGS_ENABLED=$account")
    # The sign-up flag of a correct build, unless the case names another.
    if [[ "$sign_up" == "default" ]]; then
        sign_up="unset"
        [[ "$frontend" != "store" ]] || sign_up="false"
    fi
    [[ "$sign_up" == "unset" ]] || settings+=("VITE_COGNITO_SIGN_UP_ENABLED=$sign_up")
    env -u VITE_COGNITO_ACCOUNT_SETTINGS_ENABLED -u VITE_COGNITO_SIGN_UP_ENABLED "${settings[@]}" "$CHECK" "$frontend" 2>&1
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
    grep -Fq -- "$message" <<<"$output" || fail "Refused without '$message': $output"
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
refuses "VITE_COGNITO_ACCOUNT_SETTINGS_ENABLED is a store setting" admin false "" "" false
for sign_up in true "" unset; do
    refuses "VITE_COGNITO_SIGN_UP_ENABLED must stay false" store true "$LOGIN_URL" "$CLIENT_ID" false "$sign_up"
done
refuses "VITE_COGNITO_SIGN_UP_ENABLED is a store setting" admin true "$LOGIN_URL" "$CLIENT_ID" unset false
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
          VITE_COGNITO_SIGN_UP_ENABLED: "false"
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
    grep -Eq "^          $name: \"[^\"\$]*\"$" <<<"$store_step" || fail "The store build must set $name as a literal."
    grep -Eq "^          $name: \"[^\"\$]*\"$" <<<"$admin_step" || fail "The admin build must set $name as a literal."
done
# The literals themselves pass the check, so a value left out stops the pull
# request and not the build after its merge. Both builds are on or off together,
# with two clients, and on only while the API's reviewed stage accepts Cognito.
literal() { printf '%s\n' "$1" | sed -nE "s/^          $2: \"([^\"]*)\"\$/\1/p"; }
store_enabled="$(literal "$store_step" VITE_AUTH_COGNITO_ENABLED)"
store_client="$(literal "$store_step" VITE_COGNITO_CLIENT_ID)"
admin_client="$(literal "$admin_step" VITE_COGNITO_CLIENT_ID)"
accepts store "$store_enabled" "$(literal "$store_step" VITE_COGNITO_MANAGED_LOGIN_URL)" "$store_client" false
accepts admin "$(literal "$admin_step" VITE_AUTH_COGNITO_ENABLED)" "$(literal "$admin_step" VITE_COGNITO_MANAGED_LOGIN_URL)" "$admin_client"
[[ "$store_enabled" == "$(literal "$admin_step" VITE_AUTH_COGNITO_ENABLED)" ]] || fail "Cognito sign-in must be on in both builds or in neither."
if [[ "$store_enabled" == "true" ]]; then
    [[ "$(literal "$store_step" VITE_COGNITO_MANAGED_LOGIN_URL)$(literal "$admin_step" VITE_COGNITO_MANAGED_LOGIN_URL)" == "$LOGIN_URL$LOGIN_URL" ]] ||
        fail "Both builds must use the managed login of the Demo user pool."
    [[ "$store_client" != "$admin_client" ]] || fail "The two builds must use their own app clients."
    grep -Eq '^  cognito_stage  = "(on|legacy-[a-z-]+)"$' "$SETTINGS_FILE" || fail "The builds must not offer Cognito while the API's stage is off."
fi
grep -Eq '^          VITE_COGNITO_ACCOUNT_SETTINGS_ENABLED: "false"$' <<<"$store_step" ||
    fail "The store build must keep the account settings off."
# Managed login's sign-up and the pool's self sign-up are closed together
# (ADR-002): opening either is a reviewed change of both, and of this test.
grep -Eq '^          VITE_COGNITO_SIGN_UP_ENABLED: "false"$' <<<"$store_step" ||
    fail "The store build must keep managed login's sign-up off."
grep -Eq '^  cognito_self_sign_up_enabled = false$' "$COGNITO_FILE" ||
    fail "The user pool's self sign-up must stay closed while the store build keeps it off."
# Nowhere else: no job-level value, no repository variable, no secret.
[[ "$(grep -v '^[[:space:]]*#' "$WORKFLOW" | grep -c 'VITE_AUTH_COGNITO_ENABLED\|VITE_COGNITO_')" == 8 ]] ||
    fail "The Cognito build values must appear on the two production build steps only."


printf '[check-frontend-auth-test] PASS\n'
