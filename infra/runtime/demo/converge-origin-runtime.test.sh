#!/usr/bin/env bash

# Behaviour tests for converge-origin-runtime.sh, and the contract of the two
# units that run it.
#
# Every scenario runs the real script against a sandbox in place of /, with a
# real bundle archive. aws, nginx, systemctl, flock and sync are stubs, and the
# bundle's configure-origin.sh is a stand-in that writes the files the real one
# writes and then does what the scenario says. No request leaves the machine.
#
# Not covered here: the real systemd states, the real timing and the real
# permissions of the host.

set -euo pipefail

readonly SCRIPT_DIRECTORY="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
readonly CONVERGE_SCRIPT="$SCRIPT_DIRECTORY/converge-origin-runtime.sh"
readonly CONVERGE_UNIT="$SCRIPT_DIRECTORY/ec-portfolio-api-converge.service"
readonly REFRESH_UNIT="$SCRIPT_DIRECTORY/ec-portfolio-origin-tls-refresh.service"
readonly BUCKET="ec-portfolio-demo-runtime-artifacts-20260928000000000000000001"
readonly VERSION="-v1_Example.Version"
# Stands for the installed token. It must never appear in any output.
readonly TOKEN="tokentokentokentokentokentokentoken00"

work_directory=""

cleanup_tests() {
    local exit_code=$?
    trap - EXIT
    if [[ -n "$work_directory" && "$work_directory" == /tmp/ec-portfolio-origin-converge-test.* ]]; then
        rm -rf -- "$work_directory"
    fi
    exit "$exit_code"
}

trap cleanup_tests EXIT

fail() {
    printf '[origin-converge-test] FAIL: %s\n' "$*" >&2
    [[ -z "${output:-}" ]] || printf '%s\n' "--- output" "$output" >&2
    exit 1
}

assert_contains() {
    [[ "$1" == *"$2"* ]] || fail "$3 (expected to find: $2)"
}

assert_absent() {
    [[ "$1" != *"$2"* ]] || fail "$3 (unexpectedly found: $2)"
}

mode_of() {
    stat -c '%a' "$1" 2>/dev/null || stat -f '%Lp' "$1"
}

work_directory="$(mktemp -d /tmp/ec-portfolio-origin-converge-test.XXXXXX)"
readonly STUB_BIN="$work_directory/bin"
mkdir -p "$STUB_BIN"

# --- stubs --------------------------------------------------------------------
cat >"$STUB_BIN/aws" <<'STUB'
#!/usr/bin/env bash
printf 'aws %s\n' "$*" >>"$CALLS"
case "$*" in
    *"ssm get-parameter"*)
        case "$(cat "$SCENARIO/parameter-mode" 2>/dev/null)" in
            denied) echo "An error occurred (AccessDeniedException)" >&2; exit 254 ;;
            missing) echo "An error occurred (ParameterNotFound)" >&2; exit 254 ;;
            hang) exec sleep 30 ;;
        esac
        cat "$SCENARIO/parameter"
        ;;
    *"s3api get-object"*)
        case "$(cat "$SCENARIO/download-mode" 2>/dev/null)" in
            denied) echo "An error occurred (AccessDenied)" >&2; exit 254 ;;
        esac
        for target in "$@"; do :; done
        cp "$SCENARIO/bundle.tar.gz" "$target"
        ;;
    *) exit 64 ;;
esac
STUB
cat >"$STUB_BIN/nginx" <<'STUB'
#!/usr/bin/env bash
printf 'nginx %s\n' "$*" >>"$CALLS"
[[ ! -e "$SCENARIO/nginx-rejects" ]]
STUB
cat >"$STUB_BIN/systemctl" <<'STUB'
#!/usr/bin/env bash
printf 'systemctl %s\n' "$*" >>"$CALLS"
[[ "$1" != "is-active" || ! -e "$SCENARIO/nginx-inactive" ]]
STUB
cat >"$STUB_BIN/flock" <<'STUB'
#!/usr/bin/env bash
[[ ! -e "$SCENARIO/locked" ]]
STUB
cat >"$STUB_BIN/sync" <<'STUB'
#!/usr/bin/env bash
printf 'sync %s\n' "$*" >>"$CALLS"
[[ ! -e "$SCENARIO/sync-fails" ]]
STUB
if ! command -v sha256sum >/dev/null 2>&1; then
    cat >"$STUB_BIN/sha256sum" <<'STUB'
#!/usr/bin/env bash
exec shasum -a 256 "$@"
STUB
fi
# macOS has no timeout(1). This one covers what the script uses: a TERM to the
# command after the limit, SIGKILL after the grace, and the status 124.
if ! command -v timeout >/dev/null 2>&1; then
    cat >"$STUB_BIN/timeout" <<'STUB'
#!/usr/bin/env bash
grace=0
while (($# > 0)); do
    case "$1" in
        --kill-after=*) grace="${1#*=}"; grace="${grace%s}"; shift ;;
        --signal=TERM) shift ;;
        *) break ;;
    esac
done
limit="${1%s}"
shift
exec 3<&0
"$@" <&3 &
child=$!
trap 'kill -TERM "$child" 2>/dev/null' TERM
ticks=0
while kill -0 "$child" 2>/dev/null; do
    if ((ticks == limit * 20)); then
        kill -TERM "$child" 2>/dev/null
    elif ((ticks == (limit + grace) * 20)); then
        kill -KILL "$child" 2>/dev/null
    fi
    sleep 0.05
    ticks=$((ticks + 1))
done
status=0
wait "$child" 2>/dev/null || status=$?
((ticks <= limit * 20)) || status=124
exit "$status"
STUB
fi
chmod 755 "$STUB_BIN"/*

# --- bundles --------------------------------------------------------------------
# The stand-in for configure-origin.sh. It leaves the token map alone, as a run
# with an unchanged token does, and never restores anything itself: the caller
# must not depend on that.
write_configure_stand_in() {
    cat >"$1" <<'STUB'
#!/usr/bin/env bash
set -euo pipefail
here="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
printf 'configure mode=%s name=%s cert=%s key=%s region=%s smoke=%s\n' "$ORIGIN_SMOKE_MODE" "$ORIGIN_SERVER_NAME" \
    "${ORIGIN_CERT_FILE#"$SANDBOX"}" "${ORIGIN_KEY_FILE#"$SANDBOX"}" "$AWS_REGION" \
    "$([[ -x "$here/origin-smoke-check.sh" ]] && echo executable)" >>"$CALLS"
if [[ -d "$SANDBOX/var/lib/ec-portfolio/origin-runtime/pending" ]]; then echo "saved first" >>"$CALLS"; fi
step="$(cat "$SCENARIO/configure-mode" 2>/dev/null || true)"
[[ "$step" != "fail-early" ]] || exit 1
printf 'main of new\n' >"$SANDBOX/etc/nginx/nginx.conf"
[[ "$step" != "fail-midway" ]] || exit 1
printf 'server of new\n' >"$SANDBOX/etc/nginx/ec-portfolio-demo/origin-server.conf"
printf 'extra\n' >"$SANDBOX/etc/nginx/ec-portfolio-demo/extra.conf"
case "$step" in
    fail-smoke) exit 3 ;;
    hang) exec sleep 30 ;;
    hang-deaf) trap '' TERM; for ((i = 0; i < 300; i++)); do sleep 0.1; done ;;
    kill-parent) kill -TERM "$(cat "$SCENARIO/pid")"; sleep 0.3 ;;
    crash) kill -KILL "$(cat "$SCENARIO/pid")"; sleep 0.3 ;;
esac
STUB
}

# Packs the files of a directory with the mode Terraform's archive_file gives
# them: 0000.
pack() {
    local source="$1" target="$2"
    shift 2
    python3 - "$source" "$target" "$@" <<'PY'
import io, pathlib, sys, tarfile
source, target, extras = pathlib.Path(sys.argv[1]), sys.argv[2], sys.argv[3:]
with tarfile.open(target, "w:gz") as archive:
    def add(name, content=b"", kind=tarfile.REGTYPE, link=""):
        entry = tarfile.TarInfo(name)
        entry.mode, entry.type, entry.linkname, entry.size = 0, kind, link, len(content)
        archive.addfile(entry, io.BytesIO(content))
    for path in sorted(source.iterdir()):
        add(path.name, path.read_bytes())
    for extra in extras:
        kind, _, rest = extra.partition(":")
        name, _, link = rest.partition("=")
        if kind == "file":
            add(name, b"extra\n")
        elif kind == "symlink":
            add(name, kind=tarfile.SYMTYPE, link=link)
        elif kind == "hardlink":
            add(name, kind=tarfile.LNKTYPE, link=link)
        elif kind == "dir":
            add(name, kind=tarfile.DIRTYPE)
PY
}

write_manifest() {
    (cd "$1" && PATH="$STUB_BIN:$PATH" sha256sum configure-origin.sh origin-smoke-check.sh imds-guard.sh >bundle.sha256)
}

readonly BUNDLE_SOURCE="$work_directory/bundle-source"
mkdir -p "$BUNDLE_SOURCE"
write_configure_stand_in "$BUNDLE_SOURCE/configure-origin.sh"
printf '#!/usr/bin/env bash\necho smoke\n' >"$BUNDLE_SOURCE/origin-smoke-check.sh"
printf '#!/usr/bin/env bash\necho guard\n' >"$BUNDLE_SOURCE/imds-guard.sh"
printf '#!/usr/bin/env bash\necho bootstrap\n' >"$BUNDLE_SOURCE/bootstrap-spot-host.sh"
write_manifest "$BUNDLE_SOURCE"
pack "$BUNDLE_SOURCE" "$work_directory/good.tar.gz"

# --- a scenario: a host with a working configuration and an approved bundle -----
approve() {
    local digest
    cp "$1" "$SCENARIO/bundle.tar.gz"
    digest="$(PATH="$STUB_BIN:$PATH" sha256sum "$1")"
    printf '%s %s %s\n' "$BUCKET" "$VERSION" "${digest%% *}" >"$SCENARIO/parameter"
}

scenario_number=0
new_scenario() {
    scenario_number=$((scenario_number + 1))
    export SANDBOX="$work_directory/host-$scenario_number"
    export SCENARIO="$work_directory/scenario-$scenario_number"
    export CALLS="$SCENARIO/calls"
    mkdir -p "$SANDBOX/etc/nginx/ec-portfolio-demo" "$SCENARIO"
    : >"$CALLS"
    printf 'main of old\n' >"$SANDBOX/etc/nginx/nginx.conf"
    printf 'server of old\n' >"$SANDBOX/etc/nginx/ec-portfolio-demo/origin-server.conf"
    printf '    ~^%s$ 1;\n' "$TOKEN" >"$SANDBOX/etc/nginx/ec-portfolio-demo/origin-secret.conf"
    chmod 600 "$SANDBOX/etc/nginx/nginx.conf" "$SANDBOX/etc/nginx/ec-portfolio-demo"/*
    approve "$work_directory/good.tar.gz"
    state="$SANDBOX/var/lib/ec-portfolio/origin-runtime"
}

# Runs a mode of the real script. A snippet may shorten its limits.
run() {
    local mode="$1" snippet="${2:-}"
    status=0
    output="$(PATH="$STUB_BIN:$PATH" bash -c 'set -euo pipefail
        source "$1"; use_root "$SANDBOX"; echo "$$" >"$SCENARIO/pid"; eval "$3"; run_mode "$2"' \
        _ "$CONVERGE_SCRIPT" "$mode" "$snippet" 2>&1)" || status=$?
    assert_absent "$output" "$TOKEN" "The token must never be printed."
    result="$(cat "$state/last-result" 2>/dev/null || true)"
}

assert_old_configuration() {
    local where="$1"
    [[ "$(cat "$SANDBOX/etc/nginx/nginx.conf")" == "main of old" &&
        "$(cat "$SANDBOX/etc/nginx/ec-portfolio-demo/origin-server.conf")" == "server of old" &&
        "$(cat "$SANDBOX/etc/nginx/ec-portfolio-demo/origin-secret.conf")" == *"$TOKEN"* ]] ||
        fail "$where: the previous configuration must be in place."
    [[ ! -e "$SANDBOX/etc/nginx/ec-portfolio-demo/extra.conf" ]] || fail "$where: a new file must not remain."
    [[ "$(mode_of "$SANDBOX/etc/nginx/ec-portfolio-demo/origin-secret.conf")" == "600" ]] ||
        fail "$where: the token map must stay private."
    [[ "$(ls "$SANDBOX/etc/nginx")" == $'ec-portfolio-demo\nnginx.conf' ]] ||
        fail "$where: nothing else may be left next to the configuration."
}

# Nothing that a later run could take for state, and no copy of the token.
assert_clean_state() {
    [[ ! -e "$state/pending" ]] || fail "$1: no change may stay unfinished."
    [[ -z "$(find "$state" -name '.*' ! -path "$state" -print)" ]] || fail "$1: no temporary file may remain."
    if grep -rq "$TOKEN" "$state"; then fail "$1: no copy of the token may remain."; fi
}

# The common outcome of everything that goes wrong before the change.
assert_kept() {
    local expected_reason="$1" where="$2"
    ((status == 0)) || fail "$where: the unit must not fail (status $status)."
    assert_contains "$result" " outcome=kept-previous reason=$expected_reason" "$where: the reason must be recorded."
    assert_old_configuration "$where"
    assert_clean_state "$where"
    [[ ! -e "$state/installed" ]] || fail "$where: nothing may be recorded as installed."
    assert_absent "$(cat "$CALLS")" "configure mode" "$where: nothing from the bundle may run."
    assert_absent "$(cat "$CALLS")" "reload" "$where: Nginx must not be touched."
}

# --- 1. a host that differs takes the approved bundle ------------------------------
new_scenario
run converge
((status == 0)) || fail "A convergence must succeed."
assert_contains "$result" " outcome=converged reason=ok" "The result must be recorded."
[[ "$(cat "$SANDBOX/etc/nginx/nginx.conf")" == "main of new" ]] || fail "The new configuration must be in place."
digest="$(PATH="$STUB_BIN:$PATH" sha256sum "$work_directory/good.tar.gz")"
[[ "$(cat "$state/installed")" =~ ^"$VERSION ${digest%% *} "[0-9a-f]{64}$ ]] ||
    fail "The installed version, checksum and configuration digest must be recorded."
[[ "$(mode_of "$state")" == "700" ]] || fail "The state directory must be private to root."
calls="$(cat "$CALLS")"
assert_contains "$calls" "--name /ec-portfolio/demo/runtime/origin-bundle" "The approved bundle must be read."
assert_contains "$calls" "--bucket $BUCKET --key runtime/spot-runtime.tar.gz --version-id=$VERSION " \
    "The exact object version must be requested."
assert_contains "$calls" "configure mode=standalone name=origin-demo.yoonec.dev cert=/etc/letsencrypt/live/origin-demo.yoonec.dev/fullchain.pem key=/etc/letsencrypt/live/origin-demo.yoonec.dev/privkey.pem region=ap-northeast-1 smoke=executable" \
    "The bundle's configure-origin.sh must run for the standalone host."
assert_contains "$calls" "saved first" "The previous configuration must be saved before the change."
sync_line="$(grep -n '^sync' "$CALLS" | sed -n '2p' | cut -d: -f1)"
[[ -n "$sync_line" && "$sync_line" -lt "$(grep -n '^configure' "$CALLS" | cut -d: -f1)" ]] ||
    fail "The saved copy must be on disk before the change."
assert_clean_state "After a convergence"

# --- 2. the next boot finds nothing to do -------------------------------------------
: >"$CALLS"
run converge
((status == 0)) || fail "A converged host must succeed."
assert_contains "$result" " outcome=unchanged reason=ok" "An unchanged host must be reported as such."
[[ "$(cat "$CALLS")" == "aws ssm get-parameter "* && "$(wc -l <"$CALLS" | tr -d ' ')" == 1 ]] ||
    fail "An unchanged host must cost one parameter read and nothing else."

# A rotated token is not a difference; a changed configuration is.
printf 'rotated\n' >"$SANDBOX/etc/nginx/ec-portfolio-demo/origin-secret.conf"
run converge
assert_contains "$result" " outcome=unchanged" "A rotated token must not cause a convergence."
printf 'edited by hand\n' >"$SANDBOX/etc/nginx/ec-portfolio-demo/origin-server.conf"
run converge
assert_contains "$result" " outcome=converged" "A configuration that is not the bundle's must be converged again."
printf 'not a record\n' >"$state/installed"
run converge
assert_contains "$result" " outcome=converged" "An unreadable record must not pass for the approved bundle."

# --- 3. what cannot be read or verified changes nothing --------------------------------
for parameter_mode in denied missing; do
    new_scenario
    echo "$parameter_mode" >"$SCENARIO/parameter-mode"
    run converge
    assert_kept parameter-unreadable "A $parameter_mode parameter"
done
new_scenario
echo hang >"$SCENARIO/parameter-mode"
run converge 'work_limit_seconds=1; kill_after_seconds=1'
assert_kept parameter-unreadable "A parameter read that hangs"

good_line="$(cat "$SCENARIO/parameter")"
for value in "" "None" "$VERSION ${good_line##* }" "another-bucket $VERSION ${good_line##* }" \
    "$BUCKET $VERSION ${good_line##* } more" "$BUCKET $VERSION short" "$BUCKET a/b ${good_line##* }" \
    "$good_line"$'\n'"$good_line"; do
    new_scenario
    printf '%s\n' "$value" >"$SCENARIO/parameter"
    run converge
    assert_kept parameter-malformed "The parameter value '$value'"
done

new_scenario
echo denied >"$SCENARIO/download-mode"
run converge
assert_kept download-failed "A refused download"

new_scenario
printf 'x' >>"$SCENARIO/bundle.tar.gz"
run converge
assert_kept checksum-mismatch "An archive that is not the approved one"

# --- 4. an approved bundle that this host cannot use ------------------------------------
refuse_bundle() {
    local where="$1"
    approve "$work_directory/odd.tar.gz"
    run converge
    assert_kept bundle-invalid "$where"
}

for missing in origin-smoke-check.sh configure-origin.sh bundle.sha256; do
    new_scenario
    rm -rf "$work_directory/odd" && cp -R "$BUNDLE_SOURCE" "$work_directory/odd"
    rm "$work_directory/odd/$missing"
    pack "$work_directory/odd" "$work_directory/odd.tar.gz"
    refuse_bundle "A bundle without $missing"
done
for extra in "file:../escaped" "file:/escaped" "file:sub/file" "file:.hidden" "dir:sub" \
    "symlink:link=/etc/passwd" "hardlink:hard=configure-origin.sh"; do
    new_scenario
    pack "$BUNDLE_SOURCE" "$work_directory/odd.tar.gz" "$extra"
    refuse_bundle "A bundle with $extra"
    [[ ! -e "$state/escaped" && ! -e /escaped ]] || fail "$extra must not be written anywhere."
done
new_scenario
printf 'not an archive\n' >"$work_directory/odd.tar.gz"
refuse_bundle "A file that is not an archive"

for damage in changed unlisted path; do
    new_scenario
    rm -rf "$work_directory/odd" && cp -R "$BUNDLE_SOURCE" "$work_directory/odd"
    case "$damage" in
        changed) echo "# more" >>"$work_directory/odd/configure-origin.sh" ;;
        unlisted) sed -i.bak '/origin-smoke-check/d' "$work_directory/odd/bundle.sha256" && rm "$work_directory/odd/bundle.sha256.bak" ;;
        path) echo "${good_line##* }  ../../etc/passwd" >>"$work_directory/odd/bundle.sha256" ;;
    esac
    pack "$work_directory/odd" "$work_directory/odd.tar.gz"
    refuse_bundle "A bundle whose manifest is $damage"
done

# --- 5. conditions of the host ------------------------------------------------------------
new_scenario
touch "$SCENARIO/locked"
run converge
assert_kept locked "A second run"

new_scenario
run converge 'change_minimum_seconds=1000'
assert_kept out-of-time "A run with too little time left"

new_scenario
touch "$SCENARIO/sync-fails"
run converge
assert_kept snapshot-failed "A copy that cannot be made durable"

new_scenario
rm -r "$SANDBOX/etc/nginx/ec-portfolio-demo"
run converge
((status == 0)) || fail "A host without a configuration must not fail the unit."
assert_contains "$result" "reason=not-configured" "The first configuration must stay an operator's step."
assert_absent "$(cat "$CALLS")" "aws" "Such a host must not ask for the bundle."

# --- 6. a change that fails is undone, whatever configure-origin.sh left behind -----------
assert_restored() {
    local expected_reason="$1" where="$2"
    ((status == 0)) || fail "$where: the unit must not fail (status $status)."
    assert_contains "$result" " outcome=restored reason=$expected_reason" "$where: the reason must be recorded."
    assert_old_configuration "$where"
    assert_clean_state "$where"
    [[ ! -e "$state/installed" ]] || fail "$where: nothing may be recorded as installed."
    [[ "$(tail -n 3 "$CALLS")" == $'nginx -t\nsystemctl reload nginx\nsync '* ]] ||
        fail "$where: Nginx must be reloaded with the previous configuration."
}

for step in fail-early fail-midway fail-smoke; do
    new_scenario
    echo "$step" >"$SCENARIO/configure-mode"
    run converge
    assert_restored configure-failed "configure-origin.sh with $step"
done
for step in hang hang-deaf; do
    new_scenario
    echo "$step" >"$SCENARIO/configure-mode"
    run converge 'work_limit_seconds=3; change_minimum_seconds=1; kill_after_seconds=1'
    assert_restored configure-timeout "configure-origin.sh with $step"
done

# A failed attempt must leave the record of the last good one, and be repeated.
new_scenario
run converge
installed="$(cat "$state/installed")"
printf '# next\n' >>"$BUNDLE_SOURCE/origin-smoke-check.sh"
write_manifest "$BUNDLE_SOURCE"
pack "$BUNDLE_SOURCE" "$work_directory/next.tar.gz"
approve "$work_directory/next.tar.gz"
echo fail-smoke >"$SCENARIO/configure-mode"
run converge
[[ "$(cat "$SANDBOX/etc/nginx/nginx.conf")" == "main of new" && "$(cat "$state/installed")" == "$installed" ]] ||
    fail "A failed change must keep the configuration and the record of the last good one."
rm "$SCENARIO/configure-mode"
run converge
assert_contains "$result" " outcome=converged" "The next run must try the approved bundle again."
[[ "$(cat "$state/installed")" != "$installed" ]] || fail "The new bundle must be recorded."

# --- 7. SIGTERM during the change ------------------------------------------------------------
new_scenario
echo kill-parent >"$SCENARIO/configure-mode"
run converge
((status == 143)) || fail "A signal must keep its status (status $status)."
assert_contains "$result" " outcome=restored reason=interrupted" "The interruption must be recorded."
assert_old_configuration "SIGTERM during the change"
assert_clean_state "SIGTERM during the change"

# --- 8. a crash during the change is undone before Nginx starts ------------------------------
crash() {
    new_scenario
    echo crash >"$SCENARIO/configure-mode"
    run converge
    ((status == 137)) || fail "The crash must be a crash (status $status)."
    [[ -d "$state/pending" && "$(cat "$SANDBOX/etc/nginx/nginx.conf")" == "main of new" ]] ||
        fail "The crash must leave the change unfinished."
    rm "$SCENARIO/configure-mode"
    : >"$CALLS"
}

crash
touch "$SCENARIO/nginx-inactive"
run recover
((status == 0)) || fail "A recovery must succeed."
assert_contains "$result" " outcome=restored reason=unfinished-change" "The recovery must be recorded."
assert_old_configuration "After a crash"
assert_absent "$(cat "$CALLS")" "reload" "Nginx is not running yet and must not be reloaded."
assert_absent "$(cat "$CALLS")" "aws" "A recovery must not need AWS."
[[ ! -e "$state/pending" ]] || fail "The recovery must finish the change."

run converge
assert_contains "$result" " outcome=converged" "The boot must then converge as usual."
assert_clean_state "After the boot that follows a crash"

# A crash inside the recovery itself: the copies it made are ignored and made again.
crash
touch "$SCENARIO/nginx-inactive"
mkdir "$SANDBOX/etc/nginx/ec-portfolio-demo.restore"
printf 'half\n' >"$SANDBOX/etc/nginx/nginx.conf.restore"
rm -r "$SANDBOX/etc/nginx/ec-portfolio-demo"
run recover
assert_old_configuration "After a crash during the recovery"

# Without the recovery before Nginx, the convergence undoes the change itself first.
crash
run converge
assert_contains "$result" " outcome=converged" "The convergence must go on after undoing the change."
[[ "$(grep -n 'reload nginx' "$CALLS" | head -n 1 | cut -d: -f1)" -lt "$(grep -n 'get-parameter' "$CALLS" | cut -d: -f1)" ]] ||
    fail "The unfinished change must be undone before anything new is read."

# If it cannot be undone, the saved copy is kept and nothing new is tried.
crash
touch "$SCENARIO/nginx-rejects"
run converge
((status == 0)) || fail "A failed recovery must not fail the convergence unit."
assert_contains "$result" "reason=restore-failed" "The failed recovery must be recorded."
[[ -d "$state/pending" ]] || fail "The only copy of the previous configuration must be kept."
assert_absent "$(cat "$CALLS")" "aws" "Nothing new may be tried over an unfinished change."

new_scenario
run recover
((status == 0)) && [[ -z "$result" ]] || fail "A recovery with nothing to do must succeed and record nothing."
assert_old_configuration "A recovery with nothing to do"

# --- 9. the command line -----------------------------------------------------------------------
status=0
output="$(bash "$CONVERGE_SCRIPT" converge 2>&1)" || status=$?
((status == 2)) || fail "An unknown argument must be refused."
if ((EUID != 0)); then
    status=0
    output="$(bash "$CONVERGE_SCRIPT" 2>&1)" || status=$?
    ((status == 2)) || fail "A caller that is not root must be refused."
fi

# --- 10. the longest run ------------------------------------------------------------------------
# The limits in the script's header, computed from its own values.
total="$(bash -c 'source "$1"; restore_steps="$(declare -f restore_saved_configuration | grep -c run_restore_step)"
    echo $((work_limit_seconds + kill_after_seconds + restore_steps * (RESTORE_STEP_TIMEOUT_SECONDS + RESTORE_KILL_AFTER_SECONDS)))' _ "$CONVERGE_SCRIPT")"
((total <= 90)) || fail "The longest run must end within 90 seconds, not $total."

# --- 11. the units --------------------------------------------------------------------------------
[[ "$(grep '^Exec' "$CONVERGE_UNIT")" == $'ExecStart=/opt/ec-portfolio/runtime/demo/deploy-api-from-ssm.sh\nExecStart=/opt/ec-portfolio/runtime/demo/converge-origin-runtime.sh' ]] ||
    fail "The boot unit must run the API convergence, then the origin convergence, and nothing else: od-readiness reads any other systemd state as a failure."
[[ "$(grep '^Exec' "$REFRESH_UNIT")" == $'ExecStartPre=-/opt/ec-portfolio/runtime/demo/converge-origin-runtime.sh recover\nExecStart=/usr/local/sbin/ec-portfolio-refresh-origin-tls' ]] ||
    fail "The refresh unit must undo an unfinished change first, without depending on it."
grep '^Before=' "$REFRESH_UNIT" | grep -q 'nginx.service' || fail "The recovery must run before Nginx starts."

# --- 12. this host only ----------------------------------------------------------------------------
# The Spot bundle carries neither the script nor these units, so none of this
# changes the bundle, the launch template or the Auto Scaling group.
for spot_file in "$SCRIPT_DIRECTORY/bootstrap-spot-host.sh" "$SCRIPT_DIRECTORY/../../terraform/demo/runtime_artifacts.tf" \
    "$SCRIPT_DIRECTORY/../../terraform/demo/templates/ecs-spot-user-data.sh.tftpl"; do
    for od_only in converge-origin-runtime ec-portfolio-api-converge; do
        assert_absent "$(cat "$spot_file")" "$od_only" "${spot_file##*/} must not carry $od_only."
    done
done

# --- 13. the parameter Terraform writes -------------------------------------------------------------
# The name, the form and the order this script expects are those of the source,
# and the bundle carries the file it runs beside configure-origin.sh.
TERRAFORM_DIRECTORY="$SCRIPT_DIRECTORY/../../terraform/demo"
parameter_block="$(sed -n '/^resource "aws_ssm_parameter" "runtime_origin_bundle" {$/,/^}$/p' "$TERRAFORM_DIRECTORY/runtime_parameters.tf")"
parameter_name="$(sed -n 's/^readonly BUNDLE_PARAMETER="\(.*\)"$/\1/p' "$CONVERGE_SCRIPT")"
grep -qxF "  runtime_origin_bundle_name = \"\${local.runtime_parameter_prefix}/${parameter_name##*/}\"" "$TERRAFORM_DIRECTORY/runtime_parameters.tf" ||
    fail "Terraform must write the parameter this script reads."
[[ "$(sed -n 's/^    \(.*\),$/\1/p' <<<"$parameter_block")" == $'aws_s3_bucket.runtime_artifacts.bucket\naws_s3_object.spot_runtime_bundle.version_id\ndata.archive_file.spot_runtime_bundle.output_sha256' ]] ||
    fail "The parameter must hold the bucket, the version id and the SHA-256 the Spot template pins, in this order."
sample="ec-portfolio-demo-runtime-artifacts-000000000000 Abc.dEf_1-2 $(printf 'a%.0s' {1..64})"
terraform_pattern="$(sed -n 's/^  allowed_pattern = "\(.*\)"$/\1/p' <<<"$parameter_block")"
script_pattern="$(bash -c 'source "$1"; printf "%s" "$BUNDLE_VALUE_PATTERN"' _ "$CONVERGE_SCRIPT")"
for value in "$sample" "${sample% *}" "$sample extra" "other-bucket ${sample#* }" "${sample%a}A"; do
    [[ "$value" =~ $terraform_pattern ]] && by_terraform=yes || by_terraform=no
    [[ "$value" =~ $script_pattern ]] && by_script=yes || by_script=no
    [[ "$by_terraform" == "$by_script" && "$by_script" == "$([[ "$value" == "$sample" ]] && echo yes || echo no)" ]] ||
        fail "Terraform ($by_terraform) and this script ($by_script) must accept exactly the same value: $value"
done

printf '[origin-converge-test] PASS\n'
