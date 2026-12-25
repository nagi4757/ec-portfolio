#!/usr/bin/env bash

set -euo pipefail

readonly RUNTIME_DIRECTORY="/opt/ec-portfolio/runtime/demo"
readonly SYSTEMD_DIRECTORY="/etc/systemd/system"
readonly TMPFILES_DIRECTORY="/etc/tmpfiles.d"
readonly WRAPPER_FILE="deploy-api-from-ssm.sh"
readonly DEPLOY_FILE="deploy-api.sh"
readonly ORIGIN_CONVERGE_FILE="converge-origin-runtime.sh"
readonly INSTALLER_FILE="install-api-convergence.sh"
readonly UNIT_FILE="ec-portfolio-api-converge.service"
# Only the unit file: configure-acme.sh installs the script it runs and enables it.
readonly TLS_REFRESH_UNIT_FILE="ec-portfolio-origin-tls-refresh.service"
# The credentials of the API's own role (#230): the script, its unit and timer, and
# the directory the API container mounts.
readonly CREDENTIALS_FILE="refresh-api-credentials.sh"
readonly CREDENTIALS_UNIT_FILE="ec-portfolio-api-credentials.service"
readonly CREDENTIALS_TIMER_FILE="ec-portfolio-api-credentials.timer"
readonly CREDENTIALS_TMPFILES_FILE="ec-portfolio-api-credentials.conf"
readonly SYSTEMCTL_TIMEOUT_SECONDS="30s"
readonly TIMEOUT_KILL_AFTER_SECONDS="5s"

script_directory=""

log() {
    printf '[api-convergence-install] %s\n' "$*"
}

fail() {
    printf '[api-convergence-install] ERROR: %s\n' "$*" >&2
    exit 1
}

require_command() {
    command -v "$1" >/dev/null 2>&1 || fail "Required command is not available: $1"
}

run_systemctl() {
    timeout --signal=TERM --kill-after="$TIMEOUT_KILL_AFTER_SECONDS" \
        "$SYSTEMCTL_TIMEOUT_SECONDS" systemctl "$@"
}

validate_platform() {
    local command_name os_id os_version_id

    (( EUID == 0 )) || fail "Root privileges are required."
    [[ -r /etc/os-release ]] || fail "Cannot identify the operating system."

    os_id="$(. /etc/os-release; printf '%s' "${ID:-}")"
    os_version_id="$(. /etc/os-release; printf '%s' "${VERSION_ID:-}")"
    [[ "$os_id" == "amzn" && "$os_version_id" == 2023* ]] ||
        fail "Amazon Linux 2023 is required."

    for command_name in dirname install systemctl timeout; do
        require_command "$command_name"
    done
}

resolve_bundle_paths() {
    local bundled_file source_directory

    source_directory="$(dirname -- "${BASH_SOURCE[0]}")"
    if ! script_directory="$(cd -- "$source_directory" && pwd -P)"; then
        fail "Cannot resolve the runtime bundle directory."
    fi

    for bundled_file in "$WRAPPER_FILE" "$DEPLOY_FILE" "$ORIGIN_CONVERGE_FILE" "$INSTALLER_FILE" \
        "$UNIT_FILE" "$TLS_REFRESH_UNIT_FILE" "$CREDENTIALS_FILE" "$CREDENTIALS_UNIT_FILE" \
        "$CREDENTIALS_TIMER_FILE" "$CREDENTIALS_TMPFILES_FILE"; do
        [[ -f "$script_directory/$bundled_file" ]] ||
            fail "The bundled artifact is missing: $bundled_file"
    done
}

install_convergence_service() {
    install -d -o root -g root -m 0755 "$RUNTIME_DIRECTORY"
    install -o root -g root -m 0755 \
        "$script_directory/$WRAPPER_FILE" "$RUNTIME_DIRECTORY/$WRAPPER_FILE"
    install -o root -g root -m 0755 \
        "$script_directory/$DEPLOY_FILE" "$RUNTIME_DIRECTORY/$DEPLOY_FILE"
    # Before the units that run it: a unit whose second command is missing fails,
    # and od-readiness then refuses the host.
    install -o root -g root -m 0755 \
        "$script_directory/$ORIGIN_CONVERGE_FILE" "$RUNTIME_DIRECTORY/$ORIGIN_CONVERGE_FILE"
    install -o root -g root -m 0755 \
        "$script_directory/$INSTALLER_FILE" "$RUNTIME_DIRECTORY/$INSTALLER_FILE"
    # Before the boot unit that wants it. The directory first: from the next
    # deployment on the API container mounts it at every start.
    install -d -o root -g root -m 0755 "$TMPFILES_DIRECTORY"
    install -o root -g root -m 0644 \
        "$script_directory/$CREDENTIALS_TMPFILES_FILE" "$TMPFILES_DIRECTORY/$CREDENTIALS_TMPFILES_FILE"
    install -o root -g root -m 0755 \
        "$script_directory/$CREDENTIALS_FILE" "$RUNTIME_DIRECTORY/$CREDENTIALS_FILE"
    install -o root -g root -m 0644 \
        "$script_directory/$CREDENTIALS_UNIT_FILE" "$SYSTEMD_DIRECTORY/$CREDENTIALS_UNIT_FILE"
    install -o root -g root -m 0644 \
        "$script_directory/$CREDENTIALS_TIMER_FILE" "$SYSTEMD_DIRECTORY/$CREDENTIALS_TIMER_FILE"
    install -o root -g root -m 0644 \
        "$script_directory/$UNIT_FILE" "$SYSTEMD_DIRECTORY/$UNIT_FILE"
    install -o root -g root -m 0644 \
        "$script_directory/$TLS_REFRESH_UNIT_FILE" "$SYSTEMD_DIRECTORY/$TLS_REFRESH_UNIT_FILE"

    run_systemctl daemon-reload || fail "systemd daemon-reload failed or timed out."
    run_systemctl enable "$UNIT_FILE" || fail "The convergence service could not be enabled."
    run_systemctl is-enabled --quiet "$UNIT_FILE" ||
        fail "The convergence service is not enabled."
    run_systemctl enable "$CREDENTIALS_TIMER_FILE" || fail "The credentials timer could not be enabled."
    run_systemctl is-enabled --quiet "$CREDENTIALS_TIMER_FILE" ||
        fail "The credentials timer is not enabled."
}

main() {
    (( $# == 0 )) || fail "This script does not accept arguments."

    validate_platform
    resolve_bundle_paths
    umask 077
    install_convergence_service

    log "Boot convergence service installed and enabled without starting it."
}

main "$@"
