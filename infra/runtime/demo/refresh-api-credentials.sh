#!/usr/bin/env bash

# Hands the API on the On-Demand host short-lived credentials of its own role
# (#230). The IMDS guard keeps every container away from the host's role, so this
# script, run as root by ec-portfolio-api-credentials.timer, assumes the API's
# role and writes the answer to a file the API container sees through a read-only
# mount. On a Spot host ECS gives the task the same role and nothing runs this.
#
# The timer starts it every minute, and a file younger than RENEW_AFTER_MINUTES
# is left alone. So the credentials, valid for an hour, are renewed every 15
# minutes, a failure is repeated a minute later, and only 45 minutes of failures
# in a row let them expire. Even then the API stays up: carts and receipts answer
# 503 until the next success.
#
# Nothing here prints a credential, or puts one into an argument or the
# environment.

set -euo pipefail
umask 077

readonly EXPECTED_REGION="ap-northeast-1"
readonly ROLE_NAME="ec-portfolio-demo-api-task"
readonly SESSION_NAME="on-demand-api"
# Also the most AWS allows for a role assumed with the credentials of a role.
readonly LIFETIME_SECONDS=3600
readonly RENEW_AFTER_MINUTES=15
# The API container runs as 10001:10001 (apps/api/Dockerfile).
readonly API_GROUP_ID=10001
# Mounted by deploy-api.sh, read by the API's AwsCredentialsFile.
readonly CREDENTIALS_DIRECTORY="/run/ec-portfolio/api-credentials"
readonly CREDENTIALS_FILE="$CREDENTIALS_DIRECTORY/credentials.json"
readonly ACCOUNT_PATTERN='^[0-9]{12}$'

new_file=""

log() {
    printf '[api-credentials] %s\n' "$*"
}

fail() {
    printf '[api-credentials] ERROR: %s\n' "$*" >&2
    exit 1
}

require_command() {
    command -v "$1" >/dev/null 2>&1 || fail "Required command is not available: $1"
}

cleanup() {
    [[ -z "$new_file" ]] || rm -f -- "$new_file"
}

trap 'exit 143' TERM
trap 'exit 130' INT
trap cleanup EXIT

is_recent() {
    [[ -n "$(find "$CREDENTIALS_FILE" -maxdepth 0 -type f -mmin "-$RENEW_AFTER_MINUTES" 2>/dev/null)" ]]
}

# Short limits, so that a call AWS never answers fails here with its reason. What
# a boot waits at the very most is the unit's own limit, 45 seconds.
sts() {
    AWS_PAGER="" AWS_MAX_ATTEMPTS=2 aws sts "$@" \
        --region "$EXPECTED_REGION" \
        --cli-connect-timeout 5 \
        --cli-read-timeout 10
}

# The four fields the API needs; it refuses a file without one of them.
is_complete() {
    local field

    for field in AccessKeyId SecretAccessKey SessionToken Expiration; do
        grep -Eq "\"$field\": \"[^\"]+\"" "$1" || return 1
    done
}

main() {
    local account_id command_name

    (( $# == 0 )) || fail "This script does not accept arguments."
    (( EUID == 0 )) || fail "Root privileges are required."
    for command_name in aws chmod chown find grep install mktemp mv rm; do
        require_command "$command_name"
    done

    is_recent && return 0

    account_id="$(sts get-caller-identity --query Account --output text)" ||
        fail "Unable to resolve the AWS account."
    [[ "$account_id" =~ $ACCOUNT_PATTERN ]] || fail "The resolved AWS account id does not match the expected format."

    # In the same directory, so the rename below replaces the file in one step:
    # the API sees the old credentials or the new ones, never a part.
    install -d -o root -g "$API_GROUP_ID" -m 0750 "$CREDENTIALS_DIRECTORY"
    new_file="$(mktemp "$CREDENTIALS_DIRECTORY/.credentials.XXXXXX")"
    sts assume-role \
        --role-arn "arn:aws:iam::$account_id:role/$ROLE_NAME" \
        --role-session-name "$SESSION_NAME" \
        --duration-seconds "$LIFETIME_SECONDS" \
        --query Credentials \
        --output json >"$new_file" ||
        fail "Unable to assume $ROLE_NAME; the previous credentials stay until they expire."
    is_complete "$new_file" || fail "The answer of AssumeRole is incomplete; the previous credentials stay until they expire."

    chown "root:$API_GROUP_ID" "$new_file"
    chmod 0440 "$new_file"
    mv -f -- "$new_file" "$CREDENTIALS_FILE"
    new_file=""
    log "The API's credentials were renewed."
}

main "$@"
