#!/usr/bin/env bash

# Brings the On-Demand host's own origin TLS state up to the S3 archive at boot.
#
# The On-Demand host keeps its certbot tree on disk between boots. In cold
# standby another host renews the certificate and writes the archive, so the
# tree this host kept goes stale, and od-readiness refuses a served certificate
# with less than 14 days left. sync-origin-tls.sh restore cannot help: it
# refuses to replace an existing tree, which is right for a Spot host that
# starts empty.
#
# This script replaces the tree only with a verified archive of the same
# lineage whose certificate expires strictly later, and only once Nginx accepts
# it. On any failure the previous tree is put back. It never runs certbot and
# never writes the archive: reading is the whole of its contact with S3.
#
# The archive download and every verification are not reimplemented here. The
# installed sync helper is sourced as a library -- its main() is guarded, the
# same way the test suite sources it -- so the checks that guard a Spot restore
# are the ones that guard this refresh, and sync-origin-tls.sh, which the Spot
# runtime bundle carries, does not change for an On-Demand-only feature.
#
# Certificate material never reaches stdout, stderr or any report.

set -euo pipefail

# The same override renew-origin-cert.sh and configure-acme.sh expose, so the
# suite can point it at the repository copy.
readonly SYNC_LIBRARY="${ORIGIN_TLS_SYNC_SCRIPT:-/usr/local/sbin/ec-portfolio-sync-origin-tls}"

if [[ ! -f "$SYNC_LIBRARY" ]]; then
    printf '[origin-tls] ERROR: %s\n' "The origin TLS helper is missing: $SYNC_LIBRARY" >&2
    exit 1
fi
# Root owned and root writable only, like this script; renew-origin-cert.sh
# executes the same file as root, so sourcing it extends no new trust.
# shellcheck source=sync-origin-tls.sh
source "$SYNC_LIBRARY"

# Everything below the helper's own contract that this script relies on. A
# helper too old to provide one of them fails here, before anything is read.
for required_function in log fail require_command run_with_timeout resolve_bucket \
    object_uri verify_archive unpack_archive verify_staged_tree_safety \
    verify_restored_tree restore; do
    declare -F "$required_function" >/dev/null ||
        fail "The origin TLS helper does not provide $required_function; install the reviewed helper first."
done

readonly NGINX_TIMEOUT_SECONDS="30s"

# Staged next to the live tree, under the same parent, so installing it is a
# rename on one filesystem rather than a copy that can stop halfway. The prefix
# is what refresh_cleanup() checks before it removes anything.
readonly REFRESH_STAGING_PREFIX=".ec-portfolio-origin-tls-refresh"
readonly PREVIOUS_TREE_NAME="previous"
readonly REJECTED_TREE_NAME="rejected"

# The swap flag is raised before the first rename and the commit flag only once
# Nginx has accepted the new tree, so any exit in between -- a failure, a
# signal, systemd's start timeout -- rolls back.
refresh_staging_directory=""
refresh_swap_started="false"
refresh_committed="false"

# Set by read_lineage_not_after.
lineage_not_after=""

warn() {
    printf '[origin-tls] WARNING: %s\n' "$*" >&2
}

# Replaces the helper's cleanup() as the EXIT trap: the refresh has to be
# finished, or undone, before the helper's scratch directory goes.
refresh_cleanup() {
    local exit_code=$?
    trap - EXIT
    if [[ -n "$refresh_staging_directory" ]]; then
        finish_refresh || exit_code=1
    fi
    if [[ -n "$work_directory" && "$work_directory" == /tmp/ec-portfolio-origin-tls.* ]]; then
        rm -rf -- "$work_directory"
    fi
    exit "$exit_code"
}

trap refresh_cleanup EXIT

# Reads the expiry of a tree's certificate into lineage_not_after as
# YYYYMMDDhhmmss, so two certificates compare as integers. Both trees must hold
# the origin lineage and a certificate naming the origin hostname and nothing
# else; otherwise they are not the same lineage and comparing them means
# nothing.
#
# The date is taken apart here rather than handed to date(1), whose parsing
# differs between GNU and BSD. openssl prints notAfter in one fixed form,
# "Mon DD hh:mm:ss YYYY GMT", with the day padded by a space.
read_lineage_not_after() {
    local root="$1"
    local label="$2"
    local certificate_file="$root/live/$ORIGIN_HOSTNAME/fullchain.pem"
    local san
    local end_date
    local month day clock year zone month_number

    lineage_not_after=""

    [[ -f "$root/renewal/$ORIGIN_HOSTNAME.conf" ]] ||
        fail "The $label state has no $ORIGIN_HOSTNAME renewal configuration."
    [[ -f "$certificate_file" ]] ||
        fail "The $label state has no $ORIGIN_HOSTNAME certificate."

    san="$(openssl x509 -in "$certificate_file" -noout -ext subjectAltName 2>/dev/null)" ||
        fail "The $label certificate is not readable."
    # The first line is the extension header. Without the extension there is
    # no second line, and the comparison below fails.
    san="${san#*$'\n'}"
    san="${san//[[:space:]]/}"
    [[ "$san" == "DNS:$ORIGIN_HOSTNAME" ]] ||
        fail "The $label certificate does not name $ORIGIN_HOSTNAME alone; it is not the origin lineage."

    end_date="$(openssl x509 -in "$certificate_file" -noout -enddate 2>/dev/null)" ||
        fail "The $label certificate expiry is not readable."
    read -r month day clock year zone <<<"${end_date#notAfter=}"
    [[ "$day" =~ ^[0-9]{1,2}$ && "$clock" =~ ^[0-9]{2}:[0-9]{2}:[0-9]{2}$ &&
        "$year" =~ ^[0-9]{4}$ && "$zone" == "GMT" ]] ||
        fail "The $label certificate expiry is not in the expected form."
    case "$month" in
    Jan) month_number=01 ;; Feb) month_number=02 ;; Mar) month_number=03 ;;
    Apr) month_number=04 ;; May) month_number=05 ;; Jun) month_number=06 ;;
    Jul) month_number=07 ;; Aug) month_number=08 ;; Sep) month_number=09 ;;
    Oct) month_number=10 ;; Nov) month_number=11 ;; Dec) month_number=12 ;;
    *) fail "The $label certificate expiry is not in the expected form." ;;
    esac

    lineage_not_after="$(printf '%s%s%02d%s' "$year" "$month_number" "$((10#$day))" "${clock//:/}")"
}

# A rename is atomic only within one filesystem. Across two, mv falls back to a
# copy and a delete, and a copy that stops halfway leaves neither tree whole.
device_of() {
    stat -c '%d' "$1" 2>/dev/null || stat -f '%d' "$1"
}

# A staging directory survives only an exit that could not run the EXIT trap,
# such as SIGKILL or power loss. It may hold the only copy of the previous
# state, so it is reported, never removed here.
warn_about_leftover_staging() {
    local leftover

    leftover="$(find "$LETSENCRYPT_PARENT" -maxdepth 1 -name "$REFRESH_STAGING_PREFIX.*" -print 2>/dev/null |
        head -n 1 || true)"
    [[ -z "$leftover" ]] ||
        warn "$leftover is left from a refresh that did not finish; inspect it before removing it."
}

# Two renames on one filesystem. Between them the live path is briefly absent,
# which nothing notices at boot -- Nginx and the renewal are ordered after the
# refresh unit -- and roll_back_refresh puts the previous tree back from either
# point.
swap_in_refreshed_tree() {
    local staging_directory="$1"

    refresh_swap_started="true"
    mv -- "$LETSENCRYPT_DIRECTORY" "$staging_directory/$PREVIOUS_TREE_NAME" ||
        fail "Unable to move the current state aside."
    [[ ! -e "$LETSENCRYPT_DIRECTORY" && ! -L "$LETSENCRYPT_DIRECTORY" ]] ||
        fail "$LETSENCRYPT_DIRECTORY reappeared during the swap."
    mv -- "$staging_directory/$LETSENCRYPT_DIRECTORY_NAME" "$LETSENCRYPT_DIRECTORY" ||
        fail "Unable to install the refreshed state."
}

# The only place this script runs Nginx or systemctl. `nginx -t` loads the
# certificate and key the configuration names, so it proves the refreshed tree
# is one Nginx can serve. At boot Nginx is ordered after the refresh unit and is
# not running yet: it reads the new tree when it starts, so there is nothing to
# reload.
check_and_reload_nginx() {
    if ! command -v nginx >/dev/null 2>&1; then
        log "Nginx is not installed; the refreshed state is installed without an Nginx check."
        return 0
    fi
    require_command systemctl

    log "Validating Nginx against the refreshed state."
    run_with_timeout "$NGINX_TIMEOUT_SECONDS" nginx -t >/dev/null ||
        fail "Nginx rejected the refreshed state or timed out."

    if ! run_with_timeout "$NGINX_TIMEOUT_SECONDS" systemctl is-active --quiet nginx; then
        log "Nginx is not running; it loads the refreshed certificate when it starts."
        return 0
    fi
    log "Reloading Nginx."
    run_with_timeout "$NGINX_TIMEOUT_SECONDS" systemctl reload nginx ||
        fail "Nginx reload failed or timed out."
}

# Works from what is on disk rather than from how far the swap got, so a signal
# that lands between a rename and the next line is still undone correctly.
# Runs inside refresh_cleanup(), so it reports through its status, not fail().
roll_back_refresh() {
    local previous="$refresh_staging_directory/$PREVIOUS_TREE_NAME"

    # The current state was never moved aside: the live path still holds it.
    [[ -e "$previous" || -L "$previous" ]] || return 0

    if [[ -e "$LETSENCRYPT_DIRECTORY" || -L "$LETSENCRYPT_DIRECTORY" ]]; then
        mv -- "$LETSENCRYPT_DIRECTORY" "$refresh_staging_directory/$REJECTED_TREE_NAME" ||
            return 1
    fi
    mv -- "$previous" "$LETSENCRYPT_DIRECTORY"
}

# Called by refresh_cleanup() on every exit. A swap that started and was not
# committed is undone first. The staging directory is removed only once the
# live path holds a complete tree again: until then it may hold the only copy
# of the previous state, so it is left for the operator.
finish_refresh() {
    if [[ "$refresh_swap_started" == "true" && "$refresh_committed" != "true" ]]; then
        if ! roll_back_refresh; then
            printf '[origin-tls] ERROR: %s\n' "Rollback failed. The previous state is in $refresh_staging_directory/$PREVIOUS_TREE_NAME; move it back to $LETSENCRYPT_DIRECTORY before Nginx restarts." >&2
            return 1
        fi
        printf '[origin-tls] %s\n' "The previous origin TLS state is back in place." >&2
    fi

    [[ "$refresh_staging_directory" == "$LETSENCRYPT_PARENT/$REFRESH_STAGING_PREFIX".* ]] ||
        return 1
    rm -rf -- "$refresh_staging_directory"
}

# Replaces the live tree only with a verified archive of the same lineage whose
# certificate expires strictly later, and only once Nginx accepts it; on any
# failure the previous tree is put back and the exit is non-zero. A local tree
# that is already the newest is left alone, exit 0.
#
# With no local tree at all there is nothing to protect and nothing for Nginx
# to serve, so this falls back to the helper's restore: the same read-only,
# verified path a Spot host takes at boot. That is also how a host recovers if
# a refresh was killed between its two renames.
#
# Separated from the privilege check in main() so the suite can drive it
# without root, the same split bootstrap-spot-host.sh uses.
refresh_origin_tls_state() {
    local archive_file="$work_directory/letsencrypt.tar.gz"
    local staging_directory
    local local_not_after
    local archive_not_after

    # Rollback is decided by the swap flags, not by the exit status: bash runs
    # the EXIT trap for an untrapped SIGTERM too, but reports status 0 inside
    # it. These traps make an interrupted refresh exit with an explicit,
    # non-zero status that refresh_cleanup() sees.
    trap 'exit 129' HUP
    trap 'exit 130' INT
    trap 'exit 143' TERM

    warn_about_leftover_staging

    if [[ ! -e "$LETSENCRYPT_DIRECTORY" && ! -L "$LETSENCRYPT_DIRECTORY" ]]; then
        log "There is no local certbot state; falling back to restore."
        restore
        return
    fi
    [[ -d "$LETSENCRYPT_DIRECTORY" && ! -L "$LETSENCRYPT_DIRECTORY" ]] ||
        fail "$LETSENCRYPT_DIRECTORY is not a plain directory; leaving it untouched."

    # The local side is read first: a certificate that cannot be compared
    # cannot be replaced, so there is no reason to download anything.
    read_lineage_not_after "$LETSENCRYPT_DIRECTORY" "local"
    local_not_after="$lineage_not_after"

    log "Downloading the origin TLS state."
    AWS_PAGER="" run_with_timeout "$AWS_TIMEOUT_SECONDS" \
        aws s3 cp "$(object_uri)" "$archive_file" --only-show-errors ||
        fail "Unable to download the origin TLS state; the local state is unchanged."

    log "Verifying the archive before unpacking."
    verify_archive "$archive_file"

    staging_directory="$(mktemp -d "$LETSENCRYPT_PARENT/$REFRESH_STAGING_PREFIX.XXXXXX")" ||
        fail "Unable to create the refresh staging directory."
    refresh_staging_directory="$staging_directory"
    [[ "$(device_of "$staging_directory")" == "$(device_of "$LETSENCRYPT_DIRECTORY")" ]] ||
        fail "$LETSENCRYPT_DIRECTORY is on another filesystem; refusing a swap that is not a rename."

    unpack_archive "$archive_file" "$staging_directory"
    verify_staged_tree_safety "$staging_directory"
    verify_restored_tree "$staging_directory/$LETSENCRYPT_DIRECTORY_NAME"
    read_lineage_not_after "$staging_directory/$LETSENCRYPT_DIRECTORY_NAME" "archive"
    archive_not_after="$lineage_not_after"

    if (( archive_not_after <= local_not_after )); then
        log "The local certificate is already the newest (notAfter local $local_not_after, archive $archive_not_after); nothing to refresh."
        return 0
    fi

    log "The archive certificate is newer (notAfter local $local_not_after, archive $archive_not_after); installing it."
    swap_in_refreshed_tree "$staging_directory"
    verify_restored_tree "$LETSENCRYPT_DIRECTORY"
    check_and_reload_nginx
    refresh_committed="true"

    log "Origin TLS state refreshed."
}

main() {
    local required

    (( $# == 0 )) || fail "Usage: refresh-origin-tls.sh (no arguments)"
    (( EUID == 0 )) || fail "Run as root: the certbot state is root owned."

    # The helper's own list, for the same reason it gives: every staged-tree
    # check fails open without these. mktemp and mv are this script's swap.
    for required in aws find grep head mktemp mv openssl readlink stat tar timeout; do
        require_command "$required"
    done

    resolve_bucket
    work_directory="$(mktemp -d /tmp/ec-portfolio-origin-tls.XXXXXX)"
    refresh_origin_tls_state
}

# Sourcing exposes the refresh steps to the test suite without running one.
if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
    main "$@"
fi
