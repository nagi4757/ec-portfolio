#!/usr/bin/env bash

# Brings this On-Demand host's Nginx origin configuration to the runtime bundle
# that Spot hosts are launched with (#187).
#
# A Spot host builds its configuration from the approved bundle at every launch.
# This host keeps the one an operator last installed, so after a bundle change a
# failover could serve with an older origin configuration. This script is the
# second command of ec-portfolio-api-converge.service: once the API has
# converged, it compares the host with the approved bundle and, only when they
# differ, runs that bundle's own configure-origin.sh.
#
#   converge-origin-runtime.sh          converge (the boot unit)
#   converge-origin-runtime.sh recover  undo a change that a crash left
#                                       unfinished (the TLS refresh unit, before
#                                       Nginx starts)
#
# What it guarantees:
#
#   - Being unable to converge never blocks a failover. Whatever goes wrong, the
#     host keeps its previous configuration, the reason is recorded, and the exit
#     status is 0: od-readiness refuses a host whose convergence unit failed, and
#     it checks for itself whether Nginx really serves. Only a signal keeps its
#     non-zero status.
#   - "Unable to read the approved bundle" is reported as exactly that, never
#     taken for "nothing to do" (#217).
#   - Nothing from the bundle runs before the whole archive matches the approved
#     SHA-256. The approved value comes from the same Terraform resource as the
#     launch template's.
#   - The previous configuration is saved before the change and stays until the
#     new one has passed its smoke check. The saved copy is itself the marker of
#     an unfinished change, so no crash can leave one without the other.
#   - All of it ends within 90 seconds: 50 of work, 10 of grace before SIGKILL,
#     and four restore steps of at most 5 + 2 each.
#
# The origin verification token is read by configure-origin.sh alone and is never
# printed. The saved copy holds the installed token map, so it is root only and
# removed as soon as the change is finished.

set -euo pipefail

readonly EXPECTED_REGION="ap-northeast-1"

# One line, "<bucket> <version id> <SHA-256>": Terraform generates the bucket
# name, so the host cannot know it on its own.
readonly BUNDLE_PARAMETER="/ec-portfolio/demo/runtime/origin-bundle"
readonly BUNDLE_VALUE_PATTERN='^(ec-portfolio-demo-runtime-artifacts-[0-9a-z]+) ([A-Za-z0-9._-]+) ([0-9a-f]{64})$'
readonly BUNDLE_OBJECT_KEY="runtime/spot-runtime.tar.gz"
readonly BUNDLE_MANIFEST_NAME="bundle.sha256"
readonly BUNDLE_FILE_NAME_PATTERN='^[A-Za-z0-9][A-Za-z0-9._-]*$'
readonly BUNDLE_MANIFEST_LINE_PATTERN='^[0-9a-f]{64}  ([A-Za-z0-9][A-Za-z0-9._-]*)$'
# What this script runs from the bundle. A bundle without the standalone smoke
# check was not made for this host, and is refused.
readonly CONFIGURE_SCRIPT_NAME="configure-origin.sh"
readonly SMOKE_SCRIPT_NAME="origin-smoke-check.sh"

readonly ORIGIN_HOSTNAME="origin-demo.yoonec.dev"

readonly PARAMETER_TIMEOUT_SECONDS=15
readonly DOWNLOAD_TIMEOUT_SECONDS=20
readonly LOCAL_STEP_TIMEOUT_SECONDS=10
readonly RESTORE_STEP_TIMEOUT_SECONDS=5
readonly RESTORE_KILL_AFTER_SECONDS=2

# Not readonly, so the test suite can shorten them after sourcing. There is no
# environment variable for them, nor for the paths below.
work_limit_seconds=50
# A change is not started with less time than this left.
change_minimum_seconds=25
kill_after_seconds=10

nginx_config=""
nginx_runtime_directory=""
certificate_directory=""
state_directory=""
pending_directory=""
installed_file=""
result_file=""
lock_file=""

mode="converge"
outcome="kept-previous"
reason="unexpected-error"
interrupted_status=0
lock_held="false"
change_started="false"

approved_bucket=""
approved_version_id=""
approved_sha256=""

log() {
    printf '[origin-converge] %s\n' "$*"
}

warn() {
    printf '[origin-converge] ERROR: %s\n' "$*" >&2
}

# Ends the run with a fixed reason word, which is what the result file keeps, and
# a sentence for the journal. finish() decides what is restored.
give_up() {
    reason="$1"
    warn "$2"
    exit 1
}

# Every path this script touches, under a root the test suite can replace.
use_root() {
    local root="$1"

    nginx_config="$root/etc/nginx/nginx.conf"
    nginx_runtime_directory="$root/etc/nginx/ec-portfolio-demo"
    certificate_directory="$root/etc/letsencrypt/live/$ORIGIN_HOSTNAME"
    state_directory="$root/var/lib/ec-portfolio/origin-runtime"
    pending_directory="$state_directory/pending"
    installed_file="$state_directory/installed"
    result_file="$state_directory/last-result"
    lock_file="$root/run/lock/ec-portfolio-origin-converge.lock"
}

use_root ""

remaining_seconds() {
    printf '%s' "$((work_limit_seconds - SECONDS))"
}

# Runs one step within its own limit and within what is left of the whole run.
run_bounded() {
    local limit="$1"
    local remaining
    shift

    remaining="$(remaining_seconds)"
    ((remaining >= limit)) || limit="$remaining"
    ((limit > 0)) || return 124
    timeout --signal=TERM --kill-after="${kill_after_seconds}s" "${limit}s" "$@"
}

# Restoring has its own time: it has to work after the run's time is used up.
run_restore_step() {
    timeout --signal=TERM --kill-after="${RESTORE_KILL_AFTER_SECONDS}s" \
        "${RESTORE_STEP_TIMEOUT_SECONDS}s" "$@"
}

sha256_of() {
    local digest

    digest="$(sha256sum -- "$1")" || return 1
    printf '%s' "${digest%% *}"
}

# A rename within the state directory, so a reader sees the old line or the new
# one.
write_state_file() {
    local target="$1"
    local content="$2"
    local staged

    staged="$(mktemp "$state_directory/.state.XXXXXX")" || return 1
    printf '%s\n' "$content" >"$staged" || return 1
    mv -f -- "$staged" "$target"
}

prepare_state() {
    umask 077
    mkdir -p -- "$state_directory" "${lock_file%/*}"
    chmod 0700 "$state_directory"
}

# The descriptor is held until the process ends, however it ends.
acquire_lock() {
    exec 8>"$lock_file"
    flock --nonblock 8 || return 1
    lock_held="true"
}

# Everything temporary, also what a crashed run left: only the holder of the
# lock writes here. A copy that never became "pending" belongs to a change that
# never started, and it holds the token map.
remove_temporary_files() {
    rm -rf -- "$state_directory"/.work.* "$state_directory"/.snapshot.* \
        "$state_directory"/.finished.* "$state_directory"/.state.*
}

# The digest of the configuration files this script is responsible for. The token
# map is left out on purpose: rotating the token changes it, has its own
# procedure, and must neither be undone nor repeated here.
configuration_digest() {
    local digest

    digest="$(cat -- "$nginx_config" "$nginx_runtime_directory/origin-server.conf" 2>/dev/null | sha256sum)" ||
        return 1
    printf '%s' "${digest%% *}"
}

read_approved_bundle() {
    local value

    value="$(AWS_PAGER="" run_bounded "$PARAMETER_TIMEOUT_SECONDS" aws ssm get-parameter \
        --region "$EXPECTED_REGION" \
        --name "$BUNDLE_PARAMETER" \
        --query 'Parameter.Value' \
        --output text \
        --cli-connect-timeout 5 \
        --cli-read-timeout 10)" ||
        give_up parameter-unreadable "Unable to read $BUNDLE_PARAMETER, so the approved bundle is unknown."
    [[ "$value" =~ $BUNDLE_VALUE_PATTERN ]] ||
        give_up parameter-malformed "$BUNDLE_PARAMETER does not hold a bucket, a version id and a SHA-256."
    approved_bucket="${BASH_REMATCH[1]}"
    approved_version_id="${BASH_REMATCH[2]}"
    approved_sha256="${BASH_REMATCH[3]}"
}

# True when the last bundle this script installed is the approved one and the
# configuration is still what it installed.
already_converged() {
    local installed=""
    local digest

    [[ -f "$installed_file" ]] || return 1
    IFS= read -r installed <"$installed_file" || return 1
    digest="$(configuration_digest)" || return 1
    [[ "$installed" == "$approved_version_id $approved_sha256 $digest" ]]
}

download_bundle() {
    local archive="$1"
    local actual_sha256

    # The "=" keeps a version id that starts with a hyphen from being read as an
    # option.
    AWS_PAGER="" run_bounded "$DOWNLOAD_TIMEOUT_SECONDS" aws s3api get-object \
        --region "$EXPECTED_REGION" \
        --bucket "$approved_bucket" \
        --key "$BUNDLE_OBJECT_KEY" \
        --version-id="$approved_version_id" \
        "$archive" >/dev/null ||
        give_up download-failed "Unable to download the approved bundle."
    actual_sha256="$(sha256_of "$archive")" ||
        give_up download-failed "Unable to checksum the downloaded bundle."
    [[ "$actual_sha256" == "$approved_sha256" ]] ||
        give_up checksum-mismatch "The downloaded bundle does not match the approved SHA-256; nothing was unpacked."
}

# The archive is already proven to be the approved one. These checks catch a
# bundle that was approved but is not usable here, before the host is changed.
unpack_bundle() {
    local archive="$1"
    local bundle="$2"
    local line name names odd_entries
    local listed_scripts=0

    names="$(run_bounded "$LOCAL_STEP_TIMEOUT_SECONDS" tar --list --gzip --file "$archive")" ||
        give_up bundle-invalid "The bundle is not a readable archive."
    while IFS= read -r name; do
        [[ "$name" =~ $BUNDLE_FILE_NAME_PATTERN ]] ||
            give_up bundle-invalid "The bundle holds an entry that is not a plain file name."
    done <<<"$names"

    mkdir -- "$bundle"
    run_bounded "$LOCAL_STEP_TIMEOUT_SECONDS" tar --extract --gzip --no-same-owner \
        --file "$archive" --directory "$bundle" ||
        give_up bundle-invalid "Unable to unpack the bundle."
    odd_entries="$(find "$bundle" -mindepth 1 \( ! -type f -o -links +1 \) -print)" ||
        give_up bundle-invalid "Unable to inspect the unpacked bundle."
    [[ -z "$odd_entries" ]] || give_up bundle-invalid "The bundle holds something other than regular files."
    # The entries arrive with mode 0000.
    chmod 0600 "$bundle"/*

    for name in "$BUNDLE_MANIFEST_NAME" "$CONFIGURE_SCRIPT_NAME" "$SMOKE_SCRIPT_NAME"; do
        [[ -f "$bundle/$name" ]] || give_up bundle-invalid "The bundle does not hold $name."
    done
    # sha256sum --check says nothing about a file the manifest leaves out.
    while IFS= read -r line; do
        [[ "$line" =~ $BUNDLE_MANIFEST_LINE_PATTERN ]] ||
            give_up bundle-invalid "The bundle manifest holds a line that is not a checksum of a plain file name."
        case "${BASH_REMATCH[1]}" in
            "$CONFIGURE_SCRIPT_NAME" | "$SMOKE_SCRIPT_NAME") listed_scripts=$((listed_scripts + 1)) ;;
        esac
    done <"$bundle/$BUNDLE_MANIFEST_NAME"
    ((listed_scripts == 2)) ||
        give_up bundle-invalid "The bundle manifest does not cover each script this host runs exactly once."
    (cd -- "$bundle" && run_bounded "$LOCAL_STEP_TIMEOUT_SECONDS" \
        sha256sum --check --strict --quiet "$BUNDLE_MANIFEST_NAME" >/dev/null) ||
        give_up bundle-invalid "The bundle does not match its own manifest."
    chmod 0700 "$bundle/$CONFIGURE_SCRIPT_NAME" "$bundle/$SMOKE_SCRIPT_NAME"
}

# The copy is complete and on disk before it becomes "pending", and it is
# "pending" on disk before configure-origin.sh changes anything.
save_current_configuration() {
    local snapshot

    snapshot="$(mktemp -d "$state_directory/.snapshot.XXXXXX")" ||
        give_up snapshot-failed "Unable to create the directory for the current configuration."
    cp -a -- "$nginx_config" "$snapshot/nginx.conf" &&
        cp -a -- "$nginx_runtime_directory" "$snapshot/runtime" &&
        run_bounded "$LOCAL_STEP_TIMEOUT_SECONDS" sync -f "$state_directory" ||
        give_up snapshot-failed "Unable to save the current configuration; nothing was changed."
    change_started="true"
    mv -- "$snapshot" "$pending_directory" &&
        run_bounded "$LOCAL_STEP_TIMEOUT_SECONDS" sync -f "$state_directory" ||
        give_up snapshot-failed "Unable to save the current configuration; nothing was changed."
}

# A saved copy that is no longer needed. The rename ends "pending" in one step;
# a removal alone could stop halfway and leave half a copy to restore from.
drop_saved_configuration() {
    local finished="$state_directory/.finished.$$"

    mv -- "$pending_directory" "$finished" || return 1
    rm -rf -- "$finished" || true
}

# Puts the saved configuration back. It decides by what is on disk, so it can be
# repeated from any point, and the saved copy stays until everything is done.
# Runs inside finish() too, so it reports through its status.
restore_saved_configuration() {
    [[ -d "$pending_directory" ]] || return 0

    log "Restoring the previous origin configuration."
    rm -rf -- "$nginx_config.restore" "$nginx_runtime_directory.restore" || return 1
    cp -a -- "$pending_directory/nginx.conf" "$nginx_config.restore" || return 1
    cp -a -- "$pending_directory/runtime" "$nginx_runtime_directory.restore" || return 1
    rm -rf -- "$nginx_runtime_directory" || return 1
    mv -- "$nginx_runtime_directory.restore" "$nginx_runtime_directory" || return 1
    mv -f -- "$nginx_config.restore" "$nginx_config" || return 1

    # Before Nginx starts at boot there is nothing to reload.
    if run_restore_step systemctl is-active --quiet nginx; then
        run_restore_step nginx -t >/dev/null 2>&1 || return 1
        run_restore_step systemctl reload nginx || return 1
    fi
    run_restore_step sync -f "$state_directory" || return 1
    drop_saved_configuration
}

# configure-origin.sh validates the configuration, reloads Nginx, runs the smoke
# check and undoes its own change when one of them fails. When it is stopped from
# outside it may not get to that, so finish() restores in every case.
apply_bundle() {
    local bundle="$1"
    local remaining status=0

    remaining="$(remaining_seconds)"
    log "Applying the approved bundle ${approved_sha256:0:12}."
    run_bounded "$remaining" env \
        ORIGIN_SMOKE_MODE=standalone \
        ORIGIN_SERVER_NAME="$ORIGIN_HOSTNAME" \
        ORIGIN_CERT_FILE="$certificate_directory/fullchain.pem" \
        ORIGIN_KEY_FILE="$certificate_directory/privkey.pem" \
        AWS_REGION="$EXPECTED_REGION" \
        "$bundle/$CONFIGURE_SCRIPT_NAME" || status=$?
    case "$status" in
        0) ;;
        124 | 137) give_up configure-timeout "$CONFIGURE_SCRIPT_NAME did not finish in time." ;;
        *) give_up configure-failed "$CONFIGURE_SCRIPT_NAME failed with status $status." ;;
    esac
}

# The change is final once the saved copy is gone. The record comes after: a
# crash in between costs one more run of the same bundle, never a skipped one.
commit_change() {
    local digest

    digest="$(configuration_digest)" ||
        give_up configure-failed "The new configuration is not readable."
    drop_saved_configuration ||
        give_up commit-failed "Unable to finish the change."
    change_started="false"
    outcome="converged"
    reason="ok"
    write_state_file "$installed_file" "$approved_version_id $approved_sha256 $digest" ||
        warn "Unable to record the installed bundle; the next boot applies it again."
}

converge() {
    local archive bundle command_name remaining work_directory

    for command_name in aws chmod cp env find flock mktemp mv nginx rm sha256sum sync systemctl tar timeout; do
        command -v "$command_name" >/dev/null 2>&1 ||
            give_up missing-command "Required command is not available: $command_name"
    done
    acquire_lock || give_up locked "Another run holds the lock."
    remove_temporary_files

    # Normally undone before Nginx started. Going on would overwrite the only copy
    # of the configuration that is known to work.
    restore_saved_configuration ||
        give_up restore-failed "An earlier change is unfinished and could not be undone; $pending_directory holds the previous configuration."

    # The first configuration of a host is an operator's step.
    [[ -f "$nginx_config" && -f "$nginx_runtime_directory/origin-server.conf" ]] ||
        give_up not-configured "This host has no origin configuration yet; run $CONFIGURE_SCRIPT_NAME first."

    read_approved_bundle
    if already_converged; then
        outcome="unchanged"
        reason="ok"
        return 0
    fi

    work_directory="$(mktemp -d "$state_directory/.work.XXXXXX")"
    archive="$work_directory/bundle.tar.gz"
    bundle="$work_directory/bundle"
    download_bundle "$archive"
    unpack_bundle "$archive" "$bundle"
    remaining="$(remaining_seconds)"
    ((remaining >= change_minimum_seconds)) ||
        give_up out-of-time "Too little time is left to change the configuration safely."
    save_current_configuration
    apply_bundle "$bundle"
    commit_change
}

recover() {
    acquire_lock || give_up locked "A convergence is running; it restores its own change."
    if [[ ! -d "$pending_directory" ]]; then
        outcome="nothing-to-recover"
        reason="ok"
        return 0
    fi
    log "The last change of the origin configuration did not finish."
    restore_saved_configuration ||
        give_up restore-failed "Unable to restore; $pending_directory holds the previous configuration."
    outcome="restored"
    reason="unfinished-change"
}

# The EXIT trap. An unfinished change is undone here on every way out. Further
# signals are ignored meanwhile, as in deploy-api.sh: a second SIGTERM must not
# stop the restore, and each of its steps is bounded by SIGKILL.
finish() {
    local status=$?

    trap - EXIT
    trap '' HUP INT TERM
    if [[ "$change_started" == "true" && -d "$pending_directory" ]]; then
        if restore_saved_configuration; then
            outcome="restored"
        else
            outcome="restore-failed"
            warn "Unable to restore; $pending_directory holds the previous configuration, and the next boot tries again."
        fi
    fi
    [[ "$lock_held" != "true" ]] || remove_temporary_files || true

    log "outcome=$outcome reason=$reason"
    if [[ "$outcome" != "nothing-to-recover" ]]; then
        write_state_file "$result_file" "$(date -u +%Y-%m-%dT%H:%M:%SZ) outcome=$outcome reason=$reason" ||
            warn "Unable to record the result."
    fi

    ((interrupted_status == 0)) || exit "$interrupted_status"
    [[ "$mode" == "converge" ]] || exit "$status"
    exit 0
}

run_mode() {
    mode="$1"

    trap finish EXIT
    # bash reports status 0 to the EXIT trap after an untrapped SIGTERM.
    trap 'interrupted_status=129; reason=interrupted; exit 129' HUP
    trap 'interrupted_status=130; reason=interrupted; exit 130' INT
    trap 'interrupted_status=143; reason=interrupted; exit 143' TERM
    prepare_state
    "$mode"
}

main() {
    if (($# > 1)) || { (($# == 1)) && [[ "$1" != "recover" ]]; }; then
        printf 'Usage: converge-origin-runtime.sh [recover]\n' >&2
        exit 2
    fi
    if ((EUID != 0)); then
        warn "Run as root: the Nginx configuration is root owned."
        exit 2
    fi
    run_mode "${1:-converge}"
}

# Sourcing defines the functions without running anything, for the test suite.
if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
    main "$@"
fi
