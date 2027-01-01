#!/usr/bin/env bash

# Checks the Cognito sign-in settings of one frontend's production build
# (docs/cognito-rollout.md, section 3) before the build reads them. The
# workflow sets them as reviewed literals on the build step; this refuses a
# value of the wrong shape, or a half-set pair, before anything is built.
#
#   check-frontend-auth.sh store|admin
#
# VITE_AUTH_COGNITO_ENABLED is true or false. With false, the managed login URL
# and the client ID are empty; with true, both are set: the URL of a Demo user
# pool domain and an app client ID. The store keeps
# VITE_COGNITO_ACCOUNT_SETTINGS_ENABLED=false: it would request the
# aws.cognito.signin.user.admin scope, which the Store app client does not have
# (ADR-002, #145). It also keeps VITE_COGNITO_SIGN_UP_ENABLED=false while the
# pool's self sign-up is closed (cognito.tf): managed login would refuse the
# visitors sent there. The admin build uses neither. None of the values is a
# secret.

set -euo pipefail

readonly LOGIN_URL_PATTERN='^https://[a-z0-9-]+\.auth\.ap-northeast-1\.amazoncognito\.com$'
readonly CLIENT_ID_PATTERN='^[a-z0-9]{1,128}$'

fail() {
    printf '[check-frontend-auth] ERROR: %s\n' "$*" >&2
    exit 1
}

(( $# == 1 )) && [[ "$1" == "store" || "$1" == "admin" ]] ||
    fail "Usage: check-frontend-auth.sh store|admin"
frontend="$1"

enabled="${VITE_AUTH_COGNITO_ENABLED-}"
login_url="${VITE_COGNITO_MANAGED_LOGIN_URL-}"
client_id="${VITE_COGNITO_CLIENT_ID-}"

case "$enabled" in
    false)
        [[ -z "$login_url" && -z "$client_id" ]] ||
            fail "$frontend: with Cognito off, the managed login URL and the client ID stay empty."
        ;;
    true)
        [[ "$login_url" =~ $LOGIN_URL_PATTERN ]] ||
            fail "$frontend: VITE_COGNITO_MANAGED_LOGIN_URL must be the managed login URL of a Demo user pool domain."
        [[ "$client_id" =~ $CLIENT_ID_PATTERN ]] ||
            fail "$frontend: VITE_COGNITO_CLIENT_ID must be an app client ID."
        ;;
    *)
        fail "$frontend: VITE_AUTH_COGNITO_ENABLED must be true or false."
        ;;
esac

if [[ "$frontend" == "store" ]]; then
    [[ "${VITE_COGNITO_ACCOUNT_SETTINGS_ENABLED-}" == "false" ]] ||
        fail "store: VITE_COGNITO_ACCOUNT_SETTINGS_ENABLED must stay false (no account settings scope, #145)."
    [[ "${VITE_COGNITO_SIGN_UP_ENABLED-}" == "false" ]] ||
        fail "store: VITE_COGNITO_SIGN_UP_ENABLED must stay false (the user pool's self sign-up is closed)."
else
    [[ -z "${VITE_COGNITO_ACCOUNT_SETTINGS_ENABLED-}" ]] ||
        fail "admin: VITE_COGNITO_ACCOUNT_SETTINGS_ENABLED is a store setting."
    [[ -z "${VITE_COGNITO_SIGN_UP_ENABLED-}" ]] ||
        fail "admin: VITE_COGNITO_SIGN_UP_ENABLED is a store setting."
fi

printf '[check-frontend-auth] %s: Cognito sign-in %s.\n' "$frontend" "$([[ "$enabled" == "true" ]] && printf on || printf off)"
