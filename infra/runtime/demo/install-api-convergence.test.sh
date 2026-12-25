#!/usr/bin/env bash

set -euo pipefail

readonly SCRIPT_DIRECTORY="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
readonly INSTALLER_SOURCE="$SCRIPT_DIRECTORY/install-api-convergence.sh"
readonly WRAPPER_SOURCE="$SCRIPT_DIRECTORY/deploy-api-from-ssm.sh"
readonly DEPLOY_SOURCE="$SCRIPT_DIRECTORY/deploy-api.sh"
readonly ORIGIN_CONVERGE_SOURCE="$SCRIPT_DIRECTORY/converge-origin-runtime.sh"
readonly UNIT_SOURCE="$SCRIPT_DIRECTORY/ec-portfolio-api-converge.service"
readonly TLS_REFRESH_UNIT_SOURCE="$SCRIPT_DIRECTORY/ec-portfolio-origin-tls-refresh.service"
readonly INSTALLER_FILE="install-api-convergence.sh"
readonly WRAPPER_FILE="deploy-api-from-ssm.sh"
readonly DEPLOY_FILE="deploy-api.sh"
readonly ORIGIN_CONVERGE_FILE="converge-origin-runtime.sh"
readonly UNIT_FILE="ec-portfolio-api-converge.service"
readonly TLS_REFRESH_UNIT_FILE="ec-portfolio-origin-tls-refresh.service"
readonly CREDENTIALS_FILE="refresh-api-credentials.sh"
readonly CREDENTIALS_UNIT_FILE="ec-portfolio-api-credentials.service"
readonly CREDENTIALS_TIMER_FILE="ec-portfolio-api-credentials.timer"
readonly CREDENTIALS_TMPFILES_FILE="ec-portfolio-api-credentials.conf"

work_directory=""

cleanup() {
    local exit_code=$?
    trap - EXIT
    if [[ -n "$work_directory" && "$work_directory" == /tmp/ec-portfolio-api-convergence-test.* ]]; then
        rm -rf -- "$work_directory"
    fi
    exit "$exit_code"
}

trap cleanup EXIT

fail() {
    printf '[api-convergence-install-test] FAIL: %s\n' "$*" >&2
    exit 1
}

assert_contains() {
    [[ "$1" == *"$2"* ]] || fail "$3 (expected to find: $2)"
}

assert_absent() {
    [[ "$1" == *"$2"* ]] && fail "$3 (unexpectedly found: $2)"
    return 0
}

assert_file_mode() {
    local actual expected="$2" file="$1"

    actual="$(stat -c '%a' "$file" 2>/dev/null || stat -f '%Lp' "$file")"
    [[ "$actual" == "$expected" ]] ||
        fail "$file must have mode $expected, found $actual."
}

write_os_release() {
    local sandbox="$1" id="$2" version_id="$3"

    mkdir -p "$sandbox/etc"
    printf 'ID=%s\nVERSION_ID=%s\n' "$id" "$version_id" >"$sandbox/etc/os-release"
}

install_command_mocks() {
    local sandbox="$1"

    mkdir -p "$sandbox/bin"

    cat >"$sandbox/bin/systemctl" <<'MOCK'
#!/usr/bin/env bash
set -euo pipefail
printf '%s\n' "$*" >>"$SYSTEMCTL_CALL_LOG"
if [[ -n "${MOCK_SYSTEMCTL_FAIL_ON:-}" && "$*" == "$MOCK_SYSTEMCTL_FAIL_ON" ]]; then
    exit 1
fi
MOCK

    cat >"$sandbox/bin/timeout" <<'MOCK'
#!/usr/bin/env bash
set -euo pipefail
while (($# > 0)); do
    case "$1" in
    --signal=* | --kill-after=*) shift ;;
    *s | *m) shift; break ;;
    *) break ;;
    esac
done
exec "$@"
MOCK

    chmod 755 "$sandbox/bin/systemctl" "$sandbox/bin/timeout"
}

# The production installer deliberately has fixed root-owned destinations and
# refuses non-root/non-AL2023 execution. For a behavioral test on both macOS and
# Linux CI, make a mechanically retargeted copy. Static assertions below keep
# the production root, platform, ownership and destination contracts covered.
prepare_test_bundle() {
    local sandbox="$1" bundle="$sandbox/bundle" name

    mkdir -p "$bundle"
    cp "$WRAPPER_SOURCE" "$bundle/$WRAPPER_FILE"
    cp "$DEPLOY_SOURCE" "$bundle/$DEPLOY_FILE"
    cp "$ORIGIN_CONVERGE_SOURCE" "$bundle/$ORIGIN_CONVERGE_FILE"
    cp "$UNIT_SOURCE" "$bundle/$UNIT_FILE"
    cp "$TLS_REFRESH_UNIT_SOURCE" "$bundle/$TLS_REFRESH_UNIT_FILE"
    for name in "$CREDENTIALS_FILE" "$CREDENTIALS_UNIT_FILE" "$CREDENTIALS_TIMER_FILE" "$CREDENTIALS_TMPFILES_FILE"; do
        cp "$SCRIPT_DIRECTORY/$name" "$bundle/$name"
    done
    sed \
        -e "s|readonly RUNTIME_DIRECTORY=\"/opt/ec-portfolio/runtime/demo\"|readonly RUNTIME_DIRECTORY=\"$sandbox/opt/ec-portfolio/runtime/demo\"|" \
        -e "s|readonly SYSTEMD_DIRECTORY=\"/etc/systemd/system\"|readonly SYSTEMD_DIRECTORY=\"$sandbox/etc/systemd/system\"|" \
        -e "s|readonly TMPFILES_DIRECTORY=\"/etc/tmpfiles.d\"|readonly TMPFILES_DIRECTORY=\"$sandbox/etc/tmpfiles.d\"|" \
        -e "s|/etc/os-release|$sandbox/etc/os-release|g" \
        -e 's/^    (( EUID == 0 )) || fail "Root privileges are required\."$/    : # Root validation is covered by the static contract./' \
        -e 's/install -d -o root -g root/install -d/' \
        -e 's/install -o root -g root/install/' \
        "$INSTALLER_SOURCE" >"$bundle/$INSTALLER_FILE"
    chmod 755 "$bundle/$INSTALLER_FILE"
}

run_installer() {
    local sandbox="$1"

    env \
        PATH="$sandbox/bin:$PATH" \
        SYSTEMCTL_CALL_LOG="$sandbox/systemctl-calls.log" \
        bash "$sandbox/bundle/$INSTALLER_FILE"
}

work_directory="$(mktemp -d /tmp/ec-portfolio-api-convergence-test.XXXXXX)"

# --- production installer static safety contract ---------------------------
installer_contents="$(cat "$INSTALLER_SOURCE")"
assert_contains "$installer_contents" '(( EUID == 0 ))' \
    "The installer must require root."
assert_contains "$installer_contents" '"$os_id" == "amzn"' \
    "The installer must require Amazon Linux."
assert_contains "$installer_contents" '"$os_version_id" == 2023*' \
    "The installer must require Amazon Linux 2023."
assert_contains "$installer_contents" 'install -o root -g root -m 0755' \
    "Executable artifacts must be installed as root:root 0755."
assert_contains "$installer_contents" 'install -o root -g root -m 0644' \
    "The unit must be installed as root:root 0644."
assert_contains "$installer_contents" 'run_systemctl daemon-reload' \
    "The installer must reload systemd."
assert_contains "$installer_contents" 'run_systemctl enable "$UNIT_FILE"' \
    "The installer must enable the unit."
assert_contains "$installer_contents" 'run_systemctl is-enabled --quiet "$UNIT_FILE"' \
    "The installer must verify the enabled state."
for forbidden in 'enable --now' 'run_systemctl start' 'run_systemctl restart' \
    'run_systemctl reset-failed' 'start-instances' 'run-instances' 'rds start'; do
    assert_absent "$installer_contents" "$forbidden" \
        "The installer must not contain forbidden activation or AWS start behavior."
done

if (( EUID != 0 )); then
    output="$(bash "$INSTALLER_SOURCE" 2>&1)" &&
        fail "The production installer must reject a non-root caller."
    assert_contains "$output" "Root privileges are required" \
        "The non-root failure must be reported."
fi

# --- systemd unit static contract -------------------------------------------
unit_contents="$(cat "$UNIT_SOURCE")"
for required in \
    'Wants=network-online.target ec-portfolio-api-credentials.service' \
    'After=network-online.target docker.service ec-portfolio-api-credentials.service' \
    'Requires=docker.service' \
    'Type=oneshot' \
    'User=root' \
    'Group=root' \
    'UMask=0077' \
    'ExecStart=/opt/ec-portfolio/runtime/demo/deploy-api-from-ssm.sh' \
    'TimeoutStartSec=20min' \
    'TimeoutStartFailureMode=terminate' \
    'TimeoutStopSec=2min' \
    'KillMode=control-group' \
    'KillSignal=SIGTERM' \
    'SendSIGKILL=yes' \
    'FinalKillSignal=SIGKILL' \
    'Restart=no' \
    'PrivateTmp=true' \
    'NoNewPrivileges=true' \
    'WantedBy=multi-user.target'; do
    assert_contains "$unit_contents" "$required" "The unit contract is incomplete $required."
done
assert_absent "$unit_contents" 'SuccessExitStatus=' \
    "Signal exits 130 and 143 must remain failures."
assert_absent "$unit_contents" 'StartLimit' \
    "The unit must not configure retry through StartLimit directives."

expected_unit="$(cat <<'UNIT'
[Unit]
# The credentials unit is ordered before and wanted, never required (#230).
Wants=network-online.target ec-portfolio-api-credentials.service
After=network-online.target docker.service ec-portfolio-api-credentials.service
Requires=docker.service

[Service]
Type=oneshot
User=root
Group=root
UMask=0077
Environment=CONVERGED_READINESS_ATTEMPTS=36
Environment=CONVERGED_READINESS_INTERVAL_SECONDS=5
ExecStart=/opt/ec-portfolio/runtime/demo/deploy-api-from-ssm.sh
# Runs only after the API converged. It exits 0 even when it keeps the previous
# origin configuration: a failed unit would make od-readiness refuse the host (#187).
ExecStart=/opt/ec-portfolio/runtime/demo/converge-origin-runtime.sh
TimeoutStartSec=20min
TimeoutStartFailureMode=terminate
TimeoutStopSec=2min
KillMode=control-group
KillSignal=SIGTERM
SendSIGKILL=yes
FinalKillSignal=SIGKILL
Restart=no
PrivateTmp=true
NoNewPrivileges=true

[Install]
WantedBy=multi-user.target
UNIT
)"
[[ "$unit_contents" == "$expected_unit" ]] ||
    fail "The unit must match the reviewed boot convergence contract exactly."

expected_environment=$'Environment=CONVERGED_READINESS_ATTEMPTS=36\nEnvironment=CONVERGED_READINESS_INTERVAL_SECONDS=5'
actual_environment="$(grep '^Environment=' "$UNIT_SOURCE")"
[[ "$actual_environment" == "$expected_environment" ]] ||
    fail "Only the boot unit may set the exact 36/5 readiness environment."

# --- the credentials unit, timer and directory (#230) -----------------------
expected_unit="$(cat <<'UNIT'
[Unit]
Description=Renew the credentials of the EC Portfolio Demo API (On-Demand host)
Wants=network-online.target
After=network-online.target
Before=ec-portfolio-api-converge.service
[Service]
Type=oneshot
User=root
Group=root
UMask=0077
ExecStart=/opt/ec-portfolio/runtime/demo/refresh-api-credentials.sh
TimeoutStartSec=45s
PrivateTmp=true
NoNewPrivileges=true
UNIT
)"
# No Restart= and no [Install]: the timer starts it, and a unit that restarts
# itself would hold the boot convergence back.
[[ "$(grep -Ev '^(#|$)' "$SCRIPT_DIRECTORY/$CREDENTIALS_UNIT_FILE")" == "$expected_unit" ]] ||
    fail "The credentials unit must match the reviewed contract exactly."
expected_unit="$(cat <<'UNIT'
[Unit]
Description=Keep the credentials of the EC Portfolio Demo API valid (On-Demand host)
[Timer]
OnCalendar=minutely
AccuracySec=5s
Unit=ec-portfolio-api-credentials.service
[Install]
WantedBy=timers.target
UNIT
)"
[[ "$(grep -Ev '^(#|$)' "$SCRIPT_DIRECTORY/$CREDENTIALS_TIMER_FILE")" == "$expected_unit" ]] ||
    fail "The credentials timer must match the reviewed contract exactly."
[[ "$(grep -Ev '^(#|$)' "$SCRIPT_DIRECTORY/$CREDENTIALS_TMPFILES_FILE")" == \
    $'d /run/ec-portfolio 0755 root root -\nd /run/ec-portfolio/api-credentials 0750 root 10001 -' ]] ||
    fail "The boot directories must be the reviewed ones."

wrapper_contents="$(cat "$WRAPPER_SOURCE")"
assert_contains "$wrapper_contents" 'readonly DEFAULT_CONVERGED_READINESS_ATTEMPTS=3' \
    "The wrapper readiness attempt default must remain 3."
assert_contains "$wrapper_contents" 'readonly DEFAULT_CONVERGED_READINESS_INTERVAL_SECONDS=2' \
    "The wrapper readiness interval default must remain 2 seconds."

# --- invalid platform fails before installation or systemd calls ------------
sandbox="$work_directory/invalid-platform"
prepare_test_bundle "$sandbox"
install_command_mocks "$sandbox"
write_os_release "$sandbox" ubuntu 24.04
: >"$sandbox/systemctl-calls.log"
output="$(run_installer "$sandbox" 2>&1)" &&
    fail "A non-AL2023 platform must be rejected."
assert_contains "$output" "Amazon Linux 2023 is required" \
    "The platform failure must be reported."
[[ ! -e "$sandbox/opt" ]] || fail "An invalid platform must not install runtime files."
[[ ! -s "$sandbox/systemctl-calls.log" ]] ||
    fail "An invalid platform must not invoke systemctl."

# --- a missing bundle artifact fails before installation --------------------
# The origin convergence script matters most: a boot unit without it fails, and
# od-readiness then refuses the host.
for missing_file in "$WRAPPER_FILE" "$DEPLOY_FILE" "$ORIGIN_CONVERGE_FILE" "$UNIT_FILE" "$TLS_REFRESH_UNIT_FILE" \
    "$CREDENTIALS_FILE" "$CREDENTIALS_UNIT_FILE" "$CREDENTIALS_TIMER_FILE" "$CREDENTIALS_TMPFILES_FILE"; do
    sandbox="$work_directory/missing-$missing_file"
    prepare_test_bundle "$sandbox"
    install_command_mocks "$sandbox"
    write_os_release "$sandbox" amzn 2023
    rm "$sandbox/bundle/$missing_file"
    : >"$sandbox/systemctl-calls.log"
    output="$(run_installer "$sandbox" 2>&1)" &&
        fail "A missing bundle artifact must be rejected."
    assert_contains "$output" "The bundled artifact is missing: $missing_file" \
        "The missing artifact must be reported."
    [[ ! -e "$sandbox/opt" ]] || fail "A missing artifact must not install runtime files."
    [[ ! -s "$sandbox/systemctl-calls.log" ]] ||
        fail "A missing artifact must not invoke systemctl."
done

# --- two successful runs are idempotent and preserve call order -------------
sandbox="$work_directory/idempotent"
prepare_test_bundle "$sandbox"
install_command_mocks "$sandbox"
write_os_release "$sandbox" amzn 2023.8.20250908
mkdir -p "$sandbox/etc/systemd/system"
: >"$sandbox/systemctl-calls.log"
run_installer "$sandbox" >/dev/null
run_installer "$sandbox" >/dev/null

runtime_directory="$sandbox/opt/ec-portfolio/runtime/demo"
systemd_directory="$sandbox/etc/systemd/system"
for executable_file in "$WRAPPER_FILE" "$DEPLOY_FILE" "$ORIGIN_CONVERGE_FILE" "$INSTALLER_FILE" "$CREDENTIALS_FILE"; do
    [[ -x "$runtime_directory/$executable_file" ]] ||
        fail "$executable_file must be installed and executable."
    cmp -s "$runtime_directory/$executable_file" "$sandbox/bundle/$executable_file" ||
        fail "$executable_file must be byte identical to the bundle source."
    assert_file_mode "$runtime_directory/$executable_file" 755
done
for unit_file in "$UNIT_FILE" "$TLS_REFRESH_UNIT_FILE" "$CREDENTIALS_UNIT_FILE" "$CREDENTIALS_TIMER_FILE"; do
    cmp -s "$systemd_directory/$unit_file" "$sandbox/bundle/$unit_file" ||
        fail "The installed $unit_file must be byte identical to the bundle source."
    assert_file_mode "$systemd_directory/$unit_file" 644
done
cmp -s "$sandbox/etc/tmpfiles.d/$CREDENTIALS_TMPFILES_FILE" "$sandbox/bundle/$CREDENTIALS_TMPFILES_FILE" ||
    fail "The installed $CREDENTIALS_TMPFILES_FILE must be byte identical to the bundle source."
assert_file_mode "$sandbox/etc/tmpfiles.d/$CREDENTIALS_TMPFILES_FILE" 644

# An install that stops halfway must not leave the new boot unit without the
# script it runs.
script_line="$(grep -n 'RUNTIME_DIRECTORY/$ORIGIN_CONVERGE_FILE' "$INSTALLER_SOURCE" | cut -d: -f1)"
unit_line="$(grep -n 'SYSTEMD_DIRECTORY/$UNIT_FILE' "$INSTALLER_SOURCE" | cut -d: -f1)"
[[ -n "$script_line" && -n "$unit_line" && "$script_line" -lt "$unit_line" ]] ||
    fail "The origin convergence script must be installed before the unit that runs it."
# Nor without the directory the new API container mounts, or the unit it wants.
for line in "TMPFILES_DIRECTORY/\$CREDENTIALS_TMPFILES_FILE" "RUNTIME_DIRECTORY/\$CREDENTIALS_FILE" \
    "SYSTEMD_DIRECTORY/\$CREDENTIALS_UNIT_FILE" "SYSTEMD_DIRECTORY/\$CREDENTIALS_TIMER_FILE"; do
    credentials_line="$(grep -nF "$line" "$INSTALLER_SOURCE" | cut -d: -f1)"
    [[ -n "$credentials_line" && "$credentials_line" -lt "$unit_line" ]] ||
        fail "$line must be installed before the boot unit."
done

expected_run=$'daemon-reload\nenable ec-portfolio-api-converge.service\nis-enabled --quiet ec-portfolio-api-converge.service\nenable ec-portfolio-api-credentials.timer\nis-enabled --quiet ec-portfolio-api-credentials.timer'
actual_calls="$(cat "$sandbox/systemctl-calls.log")"
[[ "$actual_calls" == "$expected_run"$'\n'"$expected_run" ]] ||
    fail "Each installer run must call daemon-reload, then enable and is-enabled for the unit and the timer."

printf '[api-convergence-install-test] PASS\n'
