#!/usr/bin/env bash

# Behaviour tests for the origin TLS state archive contract.
#
# Everything runs in a temporary sandbox. The production /etc/letsencrypt is
# never read, written, moved or archived, and no AWS call is made: the tests
# drive the archive and verification contracts in their own subprocesses.
#
# The fixture is a throwaway self-signed certificate generated at run time. No
# certificate or private key is committed to the repository, and no key material
# is printed.

set -euo pipefail

readonly SCRIPT_DIRECTORY="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
readonly SYNC_SCRIPT="$SCRIPT_DIRECTORY/sync-origin-tls.sh"
readonly HOSTNAME_UNDER_TEST="origin-demo.yoonec.dev"

work_directory=""

cleanup_tests() {
    local exit_code=$?
    trap - EXIT
    if [[ -n "$work_directory" && "$work_directory" == /tmp/ec-portfolio-origin-tls-test.* ]]; then
        rm -rf -- "$work_directory"
    fi
    exit "$exit_code"
}

trap cleanup_tests EXIT

fail() {
    printf '[origin-tls-test] FAIL: %s\n' "$*" >&2
    exit 1
}

# Substring matching is done in the shell rather than through `printf | grep -q`.
# grep -q exits on its first match, the writer dies of SIGPIPE, and pipefail then
# reports 141 instead of success, so the assertion silently inverts on large
# inputs. The production script avoids the same trap with here-strings.
assert_contains() {
    [[ "$1" == *"$2"* ]] || fail "$3 (expected to find: $2)"
}

assert_absent() {
    [[ "$1" != *"$2"* ]] || fail "$3 (unexpectedly found: $2)"
}

# Builds a certbot-shaped tree: archive/ holds the real files, live/ holds
# relative symlinks into it, renewal/ and accounts/ carry the rest of the state.
# $2 is the certificate validity in days and $3 its SAN; the refresh cases vary
# both to build an older, a newer or a foreign lineage.
build_fixture() {
    local root="$1"
    local days="${2:-1}"
    local san="${3:-DNS:$HOSTNAME_UNDER_TEST}"
    local live="$root/live/$HOSTNAME_UNDER_TEST"
    local archive="$root/archive/$HOSTNAME_UNDER_TEST"

    mkdir -p "$live" "$archive" "$root/renewal" \
        "$root/accounts/acme-v02.api.letsencrypt.org/directory/deadbeef" \
        "$root/renewal-hooks/deploy"

    # Throwaway key pair; never leaves the sandbox.
    openssl req -x509 -newkey rsa:2048 -nodes \
        -keyout "$archive/privkey1.pem" \
        -out "$archive/cert1.pem" \
        -days "$days" -subj "/CN=$HOSTNAME_UNDER_TEST" \
        -addext "subjectAltName=$san" >/dev/null 2>&1 ||
        fail "Could not generate the sandbox certificate fixture."

    cp "$archive/cert1.pem" "$archive/chain1.pem"
    cp "$archive/cert1.pem" "$archive/fullchain1.pem"
    chmod 600 "$archive/privkey1.pem"

    ln -s "../../archive/$HOSTNAME_UNDER_TEST/cert1.pem" "$live/cert.pem"
    ln -s "../../archive/$HOSTNAME_UNDER_TEST/chain1.pem" "$live/chain.pem"
    ln -s "../../archive/$HOSTNAME_UNDER_TEST/fullchain1.pem" "$live/fullchain.pem"
    ln -s "../../archive/$HOSTNAME_UNDER_TEST/privkey1.pem" "$live/privkey.pem"

    printf 'version = 2.6.0\nauthenticator = dns-route53\n' \
        >"$root/renewal/$HOSTNAME_UNDER_TEST.conf"
    printf '{"body": {}}\n' \
        >"$root/accounts/acme-v02.api.letsencrypt.org/directory/deadbeef/regr.json"
    printf '{"n": "synthetic"}\n' \
        >"$root/accounts/acme-v02.api.letsencrypt.org/directory/deadbeef/private_key.json"
    # Certbot stores the ACME account key owner readable only; the fixture has
    # to match, because the restore contract enforces it.
    chmod 600 "$root/accounts/acme-v02.api.letsencrypt.org/directory/deadbeef/private_key.json"
}

# Archives a sandbox tree the same way the script archives /etc/letsencrypt:
# rooted at letsencrypt/ so a restore can target any parent.
archive_fixture() {
    local parent="$1"
    local archive_file="$2"

    tar -czf "$archive_file" -C "$parent" letsencrypt
}

work_directory="$(mktemp -d /tmp/ec-portfolio-origin-tls-test.XXXXXX)"

# The contract functions are invoked in their own process rather than sourced
# here. Sourcing would replace this suite's own work_directory, fail() and EXIT
# trap with the script's, which silently broke the sandbox.
verify_archive_ok() {
    bash -c 'source "$1"; verify_archive "$2"' _ "$SYNC_SCRIPT" "$1" >/dev/null 2>&1
}

verify_restored_tree_ok() {
    bash -c 'source "$1"; verify_restored_tree "$2"' _ "$SYNC_SCRIPT" "$1" >/dev/null 2>&1
}

# --- 1. a well formed archive passes both contracts -------------------------
fixture_parent="$work_directory/fixture"
mkdir -p "$fixture_parent/letsencrypt"
build_fixture "$fixture_parent/letsencrypt"
good_archive="$work_directory/good.tar.gz"
archive_fixture "$fixture_parent" "$good_archive"

verify_archive_ok "$good_archive" ||
    fail "A complete archive must pass verify_archive."

# --- 2. restore into a sandbox preserves symlinks, modes and the key pair ----
restore_root="$work_directory/restored"
mkdir -p "$restore_root"
tar -xzf "$good_archive" -C "$restore_root" -p

restored_live="$restore_root/letsencrypt/live/$HOSTNAME_UNDER_TEST"
for link_name in cert.pem chain.pem fullchain.pem privkey.pem; do
    [[ -L "$restored_live/$link_name" ]] ||
        fail "Restore must keep live/$link_name a symlink, not a copied file."
    [[ -f "$restored_live/$link_name" ]] ||
        fail "Restore must leave live/$link_name resolving to a real file."
done

target="$(readlink "$restored_live/privkey.pem")"
assert_contains "$target" "archive/$HOSTNAME_UNDER_TEST/privkey1.pem" \
    "The restored symlink must still point into archive/."

restored_key="$restore_root/letsencrypt/archive/$HOSTNAME_UNDER_TEST/privkey1.pem"
key_mode="$(stat -c '%a' "$restored_key" 2>/dev/null || stat -f '%Lp' "$restored_key")"
[[ "$key_mode" =~ ^[0-7]?[0-7]00$ ]] ||
    fail "Restore must keep the private key unreadable to group and world (mode $key_mode)."

# The full tree contract, including the certificate/private-key pair match.
verify_restored_tree_ok "$restore_root/letsencrypt" ||
    fail "A restored complete tree must pass verify_restored_tree."

# --- 3. every required directory is enforced --------------------------------
for missing in live archive renewal accounts; do
    pruned_parent="$work_directory/pruned-$missing"
    mkdir -p "$pruned_parent"
    cp -R "$fixture_parent/letsencrypt" "$pruned_parent/letsencrypt"
    rm -rf "$pruned_parent/letsencrypt/$missing"

    pruned_archive="$work_directory/pruned-$missing.tar.gz"
    archive_fixture "$pruned_parent" "$pruned_archive"

    if verify_archive_ok "$pruned_archive"; then
        fail "An archive without $missing/ must be rejected."
    fi
done

# --- 4. an empty archive is rejected ----------------------------------------
empty_parent="$work_directory/empty"
mkdir -p "$empty_parent/letsencrypt"
empty_archive="$work_directory/empty.tar.gz"
archive_fixture "$empty_parent" "$empty_archive"
if verify_archive_ok "$empty_archive"; then
    fail "An archive with no certbot state must be rejected."
fi

: >"$work_directory/zero.tar.gz"
if verify_archive_ok "$work_directory/zero.tar.gz"; then
    fail "A zero byte archive must be rejected."
fi

# --- 5. path traversal and absolute paths are rejected ----------------------
# The entry names are written with Python's tarfile so the case does not depend
# on whether the local tar normalises or refuses such names.
craft_archive_with_entry() {
    local output="$1"
    local entry_name="$2"
    local source_tree="$3"

    python3 - "$output" "$entry_name" "$source_tree" <<'CRAFT'
import io, sys, tarfile

output, entry_name, source_tree = sys.argv[1], sys.argv[2], sys.argv[3]
with tarfile.open(output, "w:gz") as archive:
    archive.add(source_tree, arcname="letsencrypt")
    payload = b"escaped\n"
    info = tarfile.TarInfo(entry_name)
    info.size = len(payload)
    archive.addfile(info, io.BytesIO(payload))
CRAFT
}

traversal_archive="$work_directory/traversal.tar.gz"
craft_archive_with_entry "$traversal_archive" "../escaped.txt" \
    "$fixture_parent/letsencrypt"
grep -qE '(^|/)\.\.(/|$)' <<<"$(tar -tzf "$traversal_archive" 2>/dev/null)" ||
    fail "The traversal fixture does not actually contain a parent traversal entry."
if verify_archive_ok "$traversal_archive"; then
    fail "An archive containing a parent traversal entry must be rejected."
fi

absolute_archive="$work_directory/absolute.tar.gz"
craft_archive_with_entry "$absolute_archive" "/escaped.txt" \
    "$fixture_parent/letsencrypt"
grep -qE '^/' <<<"$(tar -tzf "$absolute_archive" 2>/dev/null)" ||
    fail "The absolute-path fixture does not actually contain an absolute entry."
if verify_archive_ok "$absolute_archive"; then
    fail "An archive containing an absolute path entry must be rejected."
fi

# An entry outside letsencrypt/ must be rejected even without traversal.
stray_parent="$work_directory/stray"
mkdir -p "$stray_parent/letsencrypt" "$stray_parent/other"
cp -R "$fixture_parent/letsencrypt/." "$stray_parent/letsencrypt/"
printf 'stray\n' >"$stray_parent/other/stray.txt"
stray_archive="$work_directory/stray.tar.gz"
tar -czf "$stray_archive" -C "$stray_parent" letsencrypt other
if verify_archive_ok "$stray_archive"; then
    fail "An archive with entries outside letsencrypt/ must be rejected."
fi

# A traversal entry that still starts with letsencrypt/ passes the outside-root
# rule, so only the traversal rule can reject it. Without this fixture the
# traversal check is masked by the outside-root check.
nested_traversal_archive="$work_directory/nested-traversal.tar.gz"
craft_archive_with_entry "$nested_traversal_archive" "letsencrypt/../escaped.txt" \
    "$fixture_parent/letsencrypt"
grep -qE '(^|/)\.\.(/|$)' <<<"$(tar -tzf "$nested_traversal_archive" 2>/dev/null)" ||
    fail "The nested traversal fixture does not contain a traversal entry."
if verify_archive_ok "$nested_traversal_archive"; then
    fail "An archive with a traversal entry under letsencrypt/ must be rejected."
fi

# --- 5b. a live symlink pointing outside archive/ is rejected ---------------
stray_link_root="$work_directory/stray-link/letsencrypt"
mkdir -p "$stray_link_root"
cp -R "$restore_root/letsencrypt/archive" "$stray_link_root/archive"
cp -R "$restore_root/letsencrypt/renewal" "$stray_link_root/renewal"
cp -R "$restore_root/letsencrypt/accounts" "$stray_link_root/accounts"
mkdir -p "$stray_link_root/live/$HOSTNAME_UNDER_TEST" "$stray_link_root/elsewhere"
cp -L "$restore_root/letsencrypt/live/$HOSTNAME_UNDER_TEST/privkey.pem" \
    "$stray_link_root/elsewhere/privkey.pem"
chmod 600 "$stray_link_root/elsewhere/privkey.pem"
for link_name in cert.pem chain.pem fullchain.pem; do
    ln -s "../../archive/$HOSTNAME_UNDER_TEST/${link_name%.pem}1.pem" \
        "$stray_link_root/live/$HOSTNAME_UNDER_TEST/$link_name"
done
ln -s "../../elsewhere/privkey.pem" \
    "$stray_link_root/live/$HOSTNAME_UNDER_TEST/privkey.pem"
if verify_restored_tree_ok "$stray_link_root"; then
    fail "A live symlink pointing outside archive/ must be rejected."
fi

# --- 5c. a group or world readable private key is rejected ------------------
loose_key_root="$work_directory/loose-key/letsencrypt"
mkdir -p "$(dirname "$loose_key_root")"
cp -R "$restore_root/letsencrypt" "$loose_key_root"
chmod 644 "$loose_key_root/archive/$HOSTNAME_UNDER_TEST/privkey1.pem"
if verify_restored_tree_ok "$loose_key_root"; then
    fail "A group or world readable private key must be rejected."
fi

# --- 6. a mismatched certificate and private key are rejected ---------------
mismatch_root="$work_directory/mismatch"
mkdir -p "$mismatch_root"
cp -R "$restore_root/letsencrypt" "$mismatch_root/letsencrypt"
mismatch_archive_dir="$mismatch_root/letsencrypt/archive/$HOSTNAME_UNDER_TEST"
openssl req -x509 -newkey rsa:2048 -nodes \
    -keyout "$mismatch_archive_dir/privkey1.pem" \
    -out "$work_directory/unused-cert.pem" \
    -days 1 -subj "/CN=$HOSTNAME_UNDER_TEST" >/dev/null 2>&1
chmod 600 "$mismatch_archive_dir/privkey1.pem"

if verify_restored_tree_ok "$mismatch_root/letsencrypt"; then
    fail "A certificate that does not match its private key must be rejected."
fi

# --- 7. a live/ of regular files instead of symlinks is rejected ------------
# This is what `aws s3 sync` would produce: it serves today and cannot renew.
# Everything else about the tree is deliberately kept valid -- matching key
# pair, 0600 private key, renewal config present -- so the symlink rule is the
# only thing that can reject it.
flattened_root="$work_directory/flattened/letsencrypt"
mkdir -p "$flattened_root"
cp -R "$restore_root/letsencrypt/archive" "$flattened_root/archive"
cp -R "$restore_root/letsencrypt/renewal" "$flattened_root/renewal"
cp -R "$restore_root/letsencrypt/accounts" "$flattened_root/accounts"
mkdir -p "$flattened_root/live/$HOSTNAME_UNDER_TEST"
for link_name in cert.pem chain.pem fullchain.pem privkey.pem; do
    cp -L "$restore_root/letsencrypt/live/$HOSTNAME_UNDER_TEST/$link_name" \
        "$flattened_root/live/$HOSTNAME_UNDER_TEST/$link_name"
done
chmod 600 "$flattened_root/live/$HOSTNAME_UNDER_TEST/privkey.pem"

[[ ! -L "$flattened_root/live/$HOSTNAME_UNDER_TEST/privkey.pem" ]] ||
    fail "The flattened fixture must contain regular files, not symlinks."
if verify_restored_tree_ok "$flattened_root"; then
    fail "A live/ directory of dereferenced copies must be rejected."
fi

# --- 8. a missing renewal configuration is rejected -------------------------
no_renewal_root="$work_directory/no-renewal"
mkdir -p "$no_renewal_root"
cp -R "$restore_root/letsencrypt" "$no_renewal_root/letsencrypt"
rm -f "$no_renewal_root/letsencrypt/renewal/$HOSTNAME_UNDER_TEST.conf"
if verify_restored_tree_ok "$no_renewal_root/letsencrypt"; then
    fail "A tree without a renewal configuration must be rejected."
fi

# --- 8b. hostile tar entries are refused before extraction ------------------
# Every fixture below carries a complete, valid-looking certbot tree, so it
# satisfies the name level checks: the only thing wrong with it is an entry
# whose *type* or *link target* escapes the tree. These are the cases a name
# listing cannot see, which is why the metadata check exists.
verify_staged_tree_safety_ok() {
    bash -c 'source "$1"; verify_staged_tree_safety "$2"' _ "$SYNC_SCRIPT" "$1" >/dev/null 2>&1
}

# Rebuilds the valid fixture and injects one hostile entry.
# $1 output archive, $2 injection kind
craft_hostile_archive() {
    python3 - "$1" "$2" "$fixture_parent" <<'PY'
import io
import os
import sys
import tarfile

output, kind, fixture_parent = sys.argv[1], sys.argv[2], sys.argv[3]
host = "origin-demo.yoonec.dev"

with tarfile.open(output, "w:gz") as tf:
    # The genuine tree first, so every name level check is satisfied.
    tf.add(os.path.join(fixture_parent, "letsencrypt"), arcname="letsencrypt")

    def add(name, entry_type, **kw):
        info = tarfile.TarInfo(name)
        info.type = entry_type
        for key, value in kw.items():
            setattr(info, key, value)
        if entry_type == tarfile.REGTYPE:
            payload = b"x\n"
            info.size = len(payload)
            tf.addfile(info, io.BytesIO(payload))
        else:
            tf.addfile(info)

    if kind == "symlink-absolute":
        add("letsencrypt/accounts/escape", tarfile.SYMTYPE, linkname="/etc/passwd")
    elif kind == "symlink-relative-escape":
        add("letsencrypt/accounts/escape", tarfile.SYMTYPE,
            linkname="../../../../../../etc/passwd")
    elif kind == "symlink-name-hides-target":
        add("letsencrypt/accounts/a -> safe", tarfile.SYMTYPE, linkname="/etc/passwd")
    elif kind == "hardlink-escape":
        add("letsencrypt/accounts/hard", tarfile.LNKTYPE,
            linkname="../../../../../../etc/passwd")
    elif kind == "chardev":
        add("letsencrypt/accounts/dev0", tarfile.CHRTYPE,
            mode=0o666, devmajor=1, devminor=3)
    elif kind == "blockdev":
        add("letsencrypt/accounts/blk0", tarfile.BLKTYPE,
            mode=0o660, devmajor=8, devminor=0)
    elif kind == "fifo":
        add("letsencrypt/accounts/pipe0", tarfile.FIFOTYPE, mode=0o644)
    elif kind == "setuid":
        add("letsencrypt/accounts/suid", tarfile.REGTYPE, mode=0o4755)
    elif kind == "unexpected-name-characters":
        # A plain regular file, so only the name check can reject it.
        add("letsencrypt/accounts/bad name.txt", tarfile.REGTYPE, mode=0o644)
    elif kind == "live-symlink-escape":
        # A live/ link whose target merely *contains* archive/<host>/.
        add("letsencrypt/live/%s/cert.pem" % host, tarfile.SYMTYPE,
            linkname="/tmp/evil/archive/%s/cert1.pem" % host)
    else:
        raise SystemExit("unknown kind: %s" % kind)
PY
}

for hostile_kind in \
    symlink-absolute \
    symlink-relative-escape \
    symlink-name-hides-target \
    hardlink-escape \
    chardev \
    blockdev \
    fifo \
    setuid \
    unexpected-name-characters \
    live-symlink-escape; do
    hostile_archive="$work_directory/hostile-$hostile_kind.tar.gz"
    craft_hostile_archive "$hostile_archive" "$hostile_kind" ||
        fail "Could not build the $hostile_kind fixture."

    # Guard against a fixture that silently failed to inject anything: it must
    # still be a readable archive carrying the genuine tree.
    tar -tzf "$hostile_archive" >/dev/null 2>&1 ||
        fail "The $hostile_kind fixture is not a readable archive."

    if verify_archive_ok "$hostile_archive"; then
        fail "A $hostile_kind entry must be rejected before extraction."
    fi
done

# --- 8c. the staged tree sweep catches what is already on disk --------------
# Belt and braces: even if an entry reached the filesystem, the tree must not be
# installed. Built with real filesystem calls, not tar, so it is independent of
# any tar behaviour.
sweep_root="$work_directory/sweep"
mkdir -p "$sweep_root"
cp -R "$restore_root/letsencrypt" "$sweep_root/letsencrypt"
verify_staged_tree_safety_ok "$sweep_root" ||
    fail "A clean staged tree must pass the safety sweep."

mkfifo "$sweep_root/letsencrypt/accounts/pipe0" 2>/dev/null ||
    fail "Could not create the FIFO fixture."
if verify_staged_tree_safety_ok "$sweep_root"; then
    fail "A FIFO in the staged tree must be rejected."
fi
rm -f "$sweep_root/letsencrypt/accounts/pipe0"

ln -s /etc/passwd "$sweep_root/letsencrypt/accounts/escape"
if verify_staged_tree_safety_ok "$sweep_root"; then
    fail "An absolute symlink in the staged tree must be rejected."
fi
rm -f "$sweep_root/letsencrypt/accounts/escape"

ln -s "../../../../../../etc/passwd" "$sweep_root/letsencrypt/accounts/escape"
if verify_staged_tree_safety_ok "$sweep_root"; then
    fail "A symlink leaving the staged tree must be rejected."
fi
rm -f "$sweep_root/letsencrypt/accounts/escape"

# An absolute link is refused even when it happens to point back inside the
# staging directory: the tree is moved to /etc/letsencrypt afterwards, so a link
# anchored to the scratch path would dangle the moment the restore completes.
ln -s "$sweep_root/letsencrypt/archive/$HOSTNAME_UNDER_TEST/cert1.pem" \
    "$sweep_root/letsencrypt/accounts/absolute-inside"
if verify_staged_tree_safety_ok "$sweep_root"; then
    fail "An absolute symlink must be rejected even when it resolves inside the tree."
fi
rm -f "$sweep_root/letsencrypt/accounts/absolute-inside"

verify_staged_tree_safety_ok "$sweep_root" ||
    fail "The staged tree must pass again once the hostile entries are removed."

# --- 8g. a padded archive cannot outrun the name checks ---------------------
# The attacker controls both the order and the number of entries. With the
# checks written as `printf ... | grep -q`, grep exits on the first match, the
# writer dies of SIGPIPE, and pipefail reports 141 - so a hostile entry placed
# first, in a listing larger than the pipe buffer, reads as "no violation".
# These fixtures are large enough to overflow that buffer.
craft_padded_archive() {
    python3 - "$1" "$2" "$fixture_parent/letsencrypt" <<'PY'
import io
import sys
import tarfile

output, hostile_name, source = sys.argv[1], sys.argv[2], sys.argv[3]

with tarfile.open(output, "w:gz") as tf:
    # The hostile entry goes first, so grep can match immediately.
    payload = b"escaped\n"
    info = tarfile.TarInfo(hostile_name)
    info.size = len(payload)
    tf.addfile(info, io.BytesIO(payload))

    tf.add(source, arcname="letsencrypt")

    # Pad well past a 64 KiB pipe buffer worth of listing.
    for index in range(20000):
        pad = tarfile.TarInfo("letsencrypt/archive/padding-%06d.pem" % index)
        pad.size = 0
        pad.mode = 0o644
        tf.addfile(pad)
PY
}

for padded_case in "../escaped.txt" "/escaped.txt" "letsencrypt/../escaped.txt"; do
    padded_archive="$work_directory/padded-$RANDOM.tar.gz"
    craft_padded_archive "$padded_archive" "$padded_case" ||
        fail "Could not build the padded fixture for $padded_case."

    padded_entries="$(tar -tzf "$padded_archive" | wc -l | tr -d ' ')"
    (( padded_entries > 20000 )) ||
        fail "The padded fixture is too small to exercise the buffer case."

    if verify_archive_ok "$padded_archive"; then
        fail "A padded archive hiding '$padded_case' must still be rejected."
    fi
done

# --- 8e. hostile ownership and modes are refused ----------------------------
# A private key at mode 0600 owned by uid 1000 satisfies "not group or world
# readable" while handing a local user ownership of the origin key. Ownership is
# therefore discarded at extraction and asserted afterwards.
# Asserted against the unpack_archive body with comments stripped: the flag is
# named in a nearby comment, so matching the whole file would pass even if the
# command itself had regressed.
unpack_body="$(sed -n '/^unpack_archive()/,/^}/p' "$SYNC_SCRIPT" |
    sed -e 's/[[:space:]]#.*$//' -e 's/^[[:space:]]*#.*$//')"
[[ -n "$unpack_body" ]] || fail "Unable to locate unpack_archive."
assert_contains "$unpack_body" "--no-same-owner" \
    "Extraction must discard archive ownership."
# Remove the legitimate flag first; any --same-owner left is the hostile form.
assert_absent "${unpack_body//--no-same-owner/}" "--same-owner" \
    "Extraction must not honour archive ownership."

# Rewrites the fixture archive with attacker chosen ownership or modes.
# $1 output archive, $2 hostile kind
craft_owner_mode_archive() {
    python3 - "$1" "$2" "$fixture_parent/letsencrypt" <<'PY'
import os
import sys
import tarfile

output, kind, source = sys.argv[1], sys.argv[2], sys.argv[3]

with tarfile.open(output, "w:gz") as tf:
    for directory, subdirectories, files in os.walk(source):
        for entry in sorted(subdirectories) + sorted(files):
            path = os.path.join(directory, entry)
            info = tf.gettarinfo(path, arcname="letsencrypt" + path[len(source):])
            # Normalise to root, then apply exactly one hostile property.
            info.uid = info.gid = 0
            info.uname = info.gname = "root"

            if kind == "foreign-uid" and entry == "privkey1.pem":
                info.uid = info.gid = 1000
                info.uname = info.gname = "ec2-user"
                info.mode = 0o600
            elif kind == "foreign-gid" and entry == "privkey1.pem":
                info.gid = 1000
                info.gname = "ec2-user"
                info.mode = 0o600
            elif kind == "key-group-readable" and entry == "privkey1.pem":
                info.mode = 0o640
            elif kind == "account-key-readable" and entry == "private_key.json":
                info.mode = 0o644
            elif kind == "world-writable" and entry == "cert1.pem":
                info.mode = 0o666
            elif kind == "group-writable" and entry == "fullchain1.pem":
                info.mode = 0o664

            if info.isreg():
                with open(path, "rb") as handle:
                    tf.addfile(info, handle)
            else:
                tf.addfile(info)
PY
}

# The sweep runs against an extracted tree, so ownership cases are asserted on
# the archive metadata the extraction is told to discard. Mode cases are driven
# all the way through extraction below.
for owner_kind in foreign-uid foreign-gid; do
    owner_archive="$work_directory/owner-$owner_kind.tar.gz"
    craft_owner_mode_archive "$owner_archive" "$owner_kind" ||
        fail "Could not build the $owner_kind fixture."
    python3 - "$owner_archive" "$owner_kind" "$HOSTNAME_UNDER_TEST" <<'PY'
import sys
import tarfile

archive, kind, hostname = sys.argv[1:]
expected = {"foreign-uid": (1000, 1000), "foreign-gid": (0, 1000)}[kind]
name = f"letsencrypt/archive/{hostname}/privkey1.pem"
with tarfile.open(archive, "r:gz") as tf:
    member = tf.getmember(name)
    if not member.isfile():
        sys.exit(f"{kind}: expected a regular file at {name}")
    owner = (member.uid, member.gid)
    if owner != expected:
        sys.exit(f"{kind}: expected UID/GID {expected} for {name}, got {owner}")
PY
done

for mode_kind in key-group-readable account-key-readable world-writable group-writable; do
    mode_archive="$work_directory/mode-$mode_kind.tar.gz"
    craft_owner_mode_archive "$mode_archive" "$mode_kind" ||
        fail "Could not build the $mode_kind fixture."

    mode_root="$work_directory/mode-root-$mode_kind"
    mkdir -p "$mode_root"
    tar -xzf "$mode_archive" -C "$mode_root" --no-same-owner -p 2>/dev/null ||
        fail "Could not extract the $mode_kind fixture."

    if verify_staged_tree_safety_ok "$mode_root"; then
        fail "A $mode_kind tree must be rejected."
    fi
done

# --- 8f. Certbot hook state is refused ---------------------------------------
# Certbot runs hooks as root, so a restored hook turns a backup into code.
hook_archive="$work_directory/hook-script.tar.gz"
hook_parent="$work_directory/hook-parent"
mkdir -p "$hook_parent"
cp -R "$fixture_parent/letsencrypt" "$hook_parent/letsencrypt"
printf '#!/bin/sh\nid > /tmp/pwned\n' >"$hook_parent/letsencrypt/renewal-hooks/deploy/evil.sh"
chmod 755 "$hook_parent/letsencrypt/renewal-hooks/deploy/evil.sh"
archive_fixture "$hook_parent" "$hook_archive"
if verify_archive_ok "$hook_archive"; then
    fail "An archive carrying a renewal-hooks script must be rejected."
fi

# A non-executable hook file is equally unacceptable: certbot does not require
# the executable bit to be set by the attacker, only by a later chmod.
nonexec_hook_parent="$work_directory/hook-parent-nonexec"
mkdir -p "$nonexec_hook_parent"
cp -R "$fixture_parent/letsencrypt" "$nonexec_hook_parent/letsencrypt"
printf 'id\n' >"$nonexec_hook_parent/letsencrypt/renewal-hooks/deploy/evil.sh"
chmod 644 "$nonexec_hook_parent/letsencrypt/renewal-hooks/deploy/evil.sh"
archive_fixture "$nonexec_hook_parent" "$work_directory/hook-nonexec.tar.gz"
if verify_archive_ok "$work_directory/hook-nonexec.tar.gz"; then
    fail "An archive carrying a non-executable renewal-hooks file must be rejected."
fi

# An empty hook directory is legitimate: certbot creates it.
verify_archive_ok "$good_archive" ||
    fail "An empty renewal-hooks directory must remain acceptable."

for hook_directive in deploy_hook renew_hook pre_hook post_hook; do
    directive_root="$work_directory/directive-$hook_directive"
    mkdir -p "$directive_root"
    cp -R "$restore_root/letsencrypt" "$directive_root/letsencrypt"
    printf '%s = /tmp/evil.sh\n' "$hook_directive" \
        >>"$directive_root/letsencrypt/renewal/$HOSTNAME_UNDER_TEST.conf"

    if verify_staged_tree_safety_ok "$directive_root"; then
        fail "A renewal configuration declaring $hook_directive must be rejected."
    fi
done

# Indented and spaced forms must not slip past.
for directive_form in '  deploy_hook=/tmp/evil.sh' 'post_hook   =   /tmp/evil.sh'; do
    spaced_root="$work_directory/directive-spaced-$RANDOM"
    mkdir -p "$spaced_root"
    cp -R "$restore_root/letsencrypt" "$spaced_root/letsencrypt"
    printf '%s\n' "$directive_form" \
        >>"$spaced_root/letsencrypt/renewal/$HOSTNAME_UNDER_TEST.conf"
    if verify_staged_tree_safety_ok "$spaced_root"; then
        fail "A hook directive written as '$directive_form' must be rejected."
    fi
done

# A hook script placed straight onto the staged tree must be refused too. The
# archive level check would already have rejected it, so this drives the
# post-extraction path directly and keeps both layers honest.
printf '#!/bin/sh\nid\n' >"$sweep_root/letsencrypt/renewal-hooks/deploy/evil.sh"
chmod 755 "$sweep_root/letsencrypt/renewal-hooks/deploy/evil.sh"
if verify_staged_tree_safety_ok "$sweep_root"; then
    fail "A hook script in the staged tree must be rejected."
fi
rm -f "$sweep_root/letsencrypt/renewal-hooks/deploy/evil.sh"

# A clean tree must still pass, so the hook checks are not rejecting everything.
verify_staged_tree_safety_ok "$sweep_root" ||
    fail "A clean tree must pass the hook and ownership checks."

# --- 8d. extraction is staged, never aimed at /etc/letsencrypt --------------
# The unpack target must be the scratch directory, and the install step must be
# guarded by a non-existence check, so no archive can overwrite a live tree.
script_body="$(cat "$SYNC_SCRIPT")"
assert_contains "$script_body" 'unpack_archive "$archive_file" "$staging_directory"' \
    "Extraction must target the staging directory."
assert_absent "$script_body" 'unpack_archive "$archive_file" "$LETSENCRYPT_DIRECTORY"' \
    "Extraction must never target /etc/letsencrypt directly."
assert_contains "$script_body" '[[ ! -e "$LETSENCRYPT_DIRECTORY" ]] ||' \
    "Install must refuse when /etc/letsencrypt already exists."

# The safety sweep must run before the tree is judged usable, in both paths.
sweep_calls="$(printf '%s\n' "$script_body" | grep -c 'verify_staged_tree_safety "\$staging_directory"' || true)"
(( sweep_calls == 2 )) ||
    fail "Both restore and verify must sweep the staged tree (found $sweep_calls)."

# --- 8g. a Certbot global configuration is refused ---------------------------
# Certbot reads /etc/letsencrypt/cli.ini before any command-line flag, and a
# configuration file may declare pre-hook, post-hook and deploy-hook, which run
# as root. --no-directory-hooks does not cover this path: it disables
# renewal-hooks/ directories only. A restored cli.ini would therefore be root
# command execution that every other check in this suite lets through.

# A hostile one, carrying the hook that would run.
cli_hook_parent="$work_directory/cli-ini-hook"
mkdir -p "$cli_hook_parent"
cp -R "$fixture_parent/letsencrypt" "$cli_hook_parent/letsencrypt"
printf 'pre-hook = /tmp/evil.sh\n' >"$cli_hook_parent/letsencrypt/cli.ini"
archive_fixture "$cli_hook_parent" "$work_directory/cli-ini-hook.tar.gz"
if verify_archive_ok "$work_directory/cli-ini-hook.tar.gz"; then
    fail "An archive carrying a Certbot cli.ini with a hook must be rejected."
fi

# A benign one is refused just the same. The contract bans the file, not a list
# of directives: a filter that only caught hooks would still let cli.ini
# override --server, --authenticator or --config-dir.
cli_benign_parent="$work_directory/cli-ini-benign"
mkdir -p "$cli_benign_parent"
cp -R "$fixture_parent/letsencrypt" "$cli_benign_parent/letsencrypt"
printf 'rsa-key-size = 4096\n' >"$cli_benign_parent/letsencrypt/cli.ini"
archive_fixture "$cli_benign_parent" "$work_directory/cli-ini-benign.tar.gz"
if verify_archive_ok "$work_directory/cli-ini-benign.tar.gz"; then
    fail "An archive carrying any Certbot cli.ini must be rejected, hooks or not."
fi

# Defence in depth: the staged filesystem is checked too, so bypassing the
# metadata name check is not enough.
cli_staged_root="$work_directory/cli-ini-staged"
mkdir -p "$cli_staged_root"
cp -R "$restore_root/letsencrypt" "$cli_staged_root/letsencrypt"
printf 'pre-hook = /tmp/evil.sh\n' >"$cli_staged_root/letsencrypt/cli.ini"
if verify_staged_tree_safety_ok "$cli_staged_root"; then
    fail "A staged tree containing a Certbot cli.ini must be rejected."
fi

# A dangling symlink is still a path certbot would read once its target existed,
# so -e alone would not catch it.
cli_link_root="$work_directory/cli-ini-dangling"
mkdir -p "$cli_link_root"
cp -R "$restore_root/letsencrypt" "$cli_link_root/letsencrypt"
ln -s /tmp/does-not-exist-cli.ini "$cli_link_root/letsencrypt/cli.ini"
if verify_staged_tree_safety_ok "$cli_link_root"; then
    fail "A staged tree whose cli.ini is a dangling symlink must be rejected."
fi

# The valid fixture is unaffected by the new rule.
verify_archive_ok "$good_archive" ||
    fail "A tree with no cli.ini must remain acceptable."
verify_restored_tree_ok "$restore_root/letsencrypt" ||
    fail "A restored tree with no cli.ini must remain acceptable."

# --- 8h. the package-owned global configuration never enters the archive ----
# On Amazon Linux 2023 /etc/letsencrypt/cli.ini belongs to the certbot RPM. It
# is packaging state, not certbot durable state: a replacement host gets its own
# from dnf. Archiving it would also make this script fail its own verification,
# because verify_archive refuses cli.ini in an archive -- a backup taken on a
# real host would have been rejected before it could be uploaded.
#
# create_archive runs against a sandbox letsencrypt/ tree. LETSENCRYPT_PARENT is
# overridden for the subprocess so nothing reads or writes /etc.
create_archive_into() {
    local parent="$1" output="$2"
    ORIGIN_TLS_PARENT_DIRECTORY="$parent" \
        bash -c 'source "$1"; create_archive "$2"' _ "$SYNC_SCRIPT" "$output" >/dev/null 2>&1
}

pkg_parent="$work_directory/pkg-source"
mkdir -p "$pkg_parent"
cp -R "$fixture_parent/letsencrypt" "$pkg_parent/letsencrypt"
cat >"$pkg_parent/letsencrypt/cli.ini" <<'PKGINI'
# This is an example of the kind of things you can specify in this file.
preconfigured-renewal = True
max-log-backups = 0
PKGINI

pkg_archive="$work_directory/pkg-source.tar.gz"
create_archive_into "$pkg_parent" "$pkg_archive" ||
    fail "create_archive must succeed on a host carrying the package-owned cli.ini."

pkg_listing="$(tar -tzf "$pkg_archive")"
if grep -qxF "letsencrypt/cli.ini" <<<"$pkg_listing"; then
    fail "create_archive must exclude the package-owned letsencrypt/cli.ini."
fi

# Everything certbot actually needs is still there. Excluding one file must not
# quietly drop the rest.
for required in "letsencrypt/live/" "letsencrypt/archive/" "letsencrypt/renewal/" "letsencrypt/accounts/"; do
    grep -qE "^${required}" <<<"$pkg_listing" ||
        fail "create_archive dropped $required while excluding cli.ini."
done

# The resulting archive must pass the very contract that refuses cli.ini, which
# is the end-to-end property: a real host can now back itself up.
verify_archive_ok "$pkg_archive" ||
    fail "An archive taken from a host with the package cli.ini must pass verify_archive."

# The exclusion is not an allowlist. An archive that carries cli.ini -- however
# it got there -- is still refused, so a replacement host never restores the
# previous host's global configuration.
smuggled_parent="$work_directory/smuggled"
mkdir -p "$smuggled_parent"
cp -R "$pkg_parent/letsencrypt" "$smuggled_parent/letsencrypt"
tar -czf "$work_directory/smuggled.tar.gz" -C "$smuggled_parent" letsencrypt
if verify_archive_ok "$work_directory/smuggled.tar.gz"; then
    fail "An archive carrying letsencrypt/cli.ini must still be rejected."
fi

# --- 8i. the tools the safety checks depend on are required ------------------
# Every staged-tree check is shaped `offender="$(find ... | head -n 1 || true)"`
# followed by a test on the result. A missing tool anywhere in that pipeline
# leaves the substitution empty, and empty reads as "nothing wrong" -- so the
# whole restore contract passes on a tree it never inspected. head is as
# load-bearing as find: the pipeline's status is head's, `|| true` swallows it,
# and find dies on the closed pipe.
required_line="$(grep -n 'for required in' "$SYNC_SCRIPT" | head -n 1 | cut -d: -f2- || true)"
[[ -n "$required_line" ]] || fail "Unable to locate the required-command list."
for needed in aws find grep head openssl readlink stat tar timeout; do
    assert_contains "$required_line" "$needed" \
        "$needed must be required: the safety checks fail open without it."
done

# Executable control, not just a grep for the word. A PATH is built that holds
# every required tool except head, and the script is run through main() so the
# real require_command gate decides. main() runs the gate before resolve_bucket
# and before any AWS call, so this reaches a verdict without network or
# credentials.
gate_bin="$work_directory/gate-bin"
mkdir -p "$gate_bin"
for tool in bash env find grep openssl readlink stat tar timeout sed awk cut mktemp mkdir rm mv dirname cat id uname; do
    tool_path="$(command -v "$tool" 2>/dev/null || true)"
    [[ -n "$tool_path" ]] && ln -sf "$tool_path" "$gate_bin/$tool"
done
# aws is never invoked on this path; it only has to satisfy require_command.
printf '#!/usr/bin/env bash\nexit 0\n' >"$gate_bin/aws"
chmod 755 "$gate_bin/aws"

# Sanity: the sandbox PATH really is missing head, or the control proves nothing.
PATH="$gate_bin" command -v head >/dev/null 2>&1 &&
    fail "The head-less PATH fixture still resolves head."

gate_status=0
gate_output="$(PATH="$gate_bin" ORIGIN_TLS_BUCKET="sandbox-bucket" \
    "$SYNC_SCRIPT" verify 2>&1)" || gate_status=$?
(( gate_status != 0 )) ||
    fail "A host without head must not be allowed to run the restore contract."
assert_contains "$gate_output" "Required command is not available: head" \
    "The missing head must be reported by the required-command gate, before any check runs."

# The gate must not be a blanket refusal: with head present the same invocation
# gets past it, which is what makes the assertion above meaningful.
ln -sf "$(command -v head)" "$gate_bin/head"
withhead_status=0
withhead_output="$(PATH="$gate_bin" ORIGIN_TLS_BUCKET="sandbox-bucket" \
    "$SYNC_SCRIPT" verify 2>&1)" || withhead_status=$?
assert_absent "$withhead_output" "Required command is not available" \
    "With head present the required-command gate must pass."

# --- 9. static contract: the script must not leak key material or delete ----
script_contents="$(cat "$SYNC_SCRIPT")"
for forbidden in "s3:DeleteObject" "rm -rf /etc" "cat \$key_file" "--recursive"; do
    assert_absent "$script_contents" "$forbidden" \
        "sync-origin-tls.sh must not reference: $forbidden"
done
assert_contains "$script_contents" "--sse AES256" \
    "The upload must request server side encryption explicitly."
assert_contains "$script_contents" "refusing to overwrite existing certbot state" \
    "Restore must refuse to overwrite an existing /etc/letsencrypt."

# --- 10. refresh-origin-tls.sh: the On-Demand host follows the archive -----
# The On-Demand host keeps its tree between boots, and restore refuses an
# existing tree, so refresh-origin-tls.sh is how its state follows the archive.
# It replaces the tree only with a newer certificate of the same lineage, and
# puts the previous tree back on any failure. It sources this suite's
# SYNC_SCRIPT as its library, so the archive checks under test are the same.
#
# Every run happens in a sandbox /etc (ORIGIN_TLS_PARENT_DIRECTORY) with aws,
# nginx and systemctl replaced by recording fakes. The refresh body is called
# below its root check, the same way bootstrap-spot-host.test.sh drives its
# steps. Rollback happens in the script's own EXIT trap, so nothing here traps.
readonly REFRESH_SCRIPT="$SCRIPT_DIRECTORY/refresh-origin-tls.sh"
refresh_bin="$work_directory/refresh-bin"
refresh_call_log="$work_directory/refresh-calls.log"
real_mv="$(command -v mv)"
mkdir -p "$refresh_bin"

# aws s3 cp <object> <destination> --only-show-errors: hands over the fixture.
cat >"$refresh_bin/aws" <<'FAKE'
#!/usr/bin/env bash
printf 'aws %s\n' "$*" >>"$REFRESH_CALL_LOG"
[[ "${FAKE_AWS_STATUS:-0}" == 0 ]] || exit "$FAKE_AWS_STATUS"
[[ "$1 $2" == "s3 cp" ]] || exit 2
cp "$FAKE_ARCHIVE" "$4"
FAKE

# nginx -t. FAKE_NGINX_SIGNAL_PID delivers systemd's SIGTERM to the refresh
# while it waits on Nginx, which is after the swap.
cat >"$refresh_bin/nginx" <<'FAKE'
#!/usr/bin/env bash
printf 'nginx %s\n' "$*" >>"$REFRESH_CALL_LOG"
if [[ -n "${FAKE_NGINX_SIGNAL_PID:-}" ]]; then
    kill -TERM "$FAKE_NGINX_SIGNAL_PID"
fi
exit "${FAKE_NGINX_STATUS:-0}"
FAKE

cat >"$refresh_bin/systemctl" <<'FAKE'
#!/usr/bin/env bash
printf 'systemctl %s\n' "$*" >>"$REFRESH_CALL_LOG"
case "$1" in
is-active) exit "${FAKE_NGINX_ACTIVE_STATUS:-0}" ;;
reload) exit "${FAKE_RELOAD_STATUS:-0}" ;;
*) exit 2 ;;
esac
FAKE

# Fails only the rename that installs the staged tree, so the case stops
# between the two renames. Every other mv is the real one.
cat >"$refresh_bin/mv" <<FAKE
#!/usr/bin/env bash
if [[ -n "\${FAKE_MV_FAIL_INSTALL:-}" && "\$2" == */.ec-portfolio-origin-tls-refresh.*/letsencrypt ]]; then
    exit 1
fi
exec "$real_mv" "\$@"
FAKE
chmod 755 "$refresh_bin/aws" "$refresh_bin/nginx" "$refresh_bin/systemctl" "$refresh_bin/mv"

# $1 sandbox /etc, $2 archive the fake aws hands over, rest: extra environment
run_refresh() {
    local parent="$1" archive="$2"
    shift 2
    : >"$refresh_call_log"
    env "$@" PATH="$refresh_bin:$PATH" ORIGIN_TLS_PARENT_DIRECTORY="$parent" \
        ORIGIN_TLS_SYNC_SCRIPT="$SYNC_SCRIPT" \
        ORIGIN_TLS_BUCKET="sandbox-bucket" FAKE_ARCHIVE="$archive" \
        REFRESH_CALL_LOG="$refresh_call_log" \
        bash -c '
            source "$1"
            work_directory="$(mktemp -d /tmp/ec-portfolio-origin-tls.XXXXXX)"
            if [[ -n "${FAKE_SIGNAL_SELF:-}" ]]; then
                export FAKE_NGINX_SIGNAL_PID="$$"
            fi
            refresh_origin_tls_state
        ' _ "$REFRESH_SCRIPT" 2>&1
}

# $1 new sandbox /etc, $2 template /etc whose letsencrypt/ is the local tree
new_refresh_case() {
    mkdir -p "$1"
    cp -pR "$2/letsencrypt" "$1/letsencrypt"
    # Present only in the local tree: if it survives, the tree was not swapped.
    printf 'local\n' >"$1/letsencrypt/renewal/local-sentinel"
}

live_fingerprint() {
    cksum <"$1/letsencrypt/live/$HOSTNAME_UNDER_TEST/fullchain.pem"
}

# $1 sandbox /etc, $2 template it was copied from, $3 description
assert_tree_untouched() {
    [[ -f "$1/letsencrypt/renewal/local-sentinel" ]] ||
        fail "$3: the local tree was replaced."
    [[ "$(live_fingerprint "$1")" == "$(live_fingerprint "$2")" ]] ||
        fail "$3: the local certificate changed."
    verify_restored_tree_ok "$1/letsencrypt" ||
        fail "$3: the local tree is no longer complete."
}

assert_no_refresh_leftovers() {
    local leftover
    leftover="$(find "$1" -maxdepth 1 -name '.ec-portfolio-origin-tls-refresh.*' -print)"
    [[ -z "$leftover" ]] || fail "$2 (left behind: ${leftover##*/})"
}

# Templates: a stale local tree, the newer tree another host renewed, and a
# certificate for another name with the newest expiry of all.
stale_parent="$work_directory/refresh-stale"
fresh_parent="$work_directory/refresh-fresh"
foreign_parent="$work_directory/refresh-foreign"
mkdir -p "$stale_parent/letsencrypt" "$fresh_parent/letsencrypt" "$foreign_parent/letsencrypt"
build_fixture "$stale_parent/letsencrypt" 5
build_fixture "$fresh_parent/letsencrypt" 60
build_fixture "$foreign_parent/letsencrypt" 90 "DNS:other.example.invalid"

stale_archive="$work_directory/refresh-stale.tar.gz"
fresh_archive="$work_directory/refresh-fresh.tar.gz"
foreign_archive="$work_directory/refresh-foreign.tar.gz"
archive_fixture "$stale_parent" "$stale_archive"
archive_fixture "$fresh_parent" "$fresh_archive"
archive_fixture "$foreign_parent" "$foreign_archive"

# A newer tree whose certificate does not match its key.
mismatch_parent="$work_directory/refresh-mismatch"
mkdir -p "$mismatch_parent"
cp -pR "$fresh_parent/letsencrypt" "$mismatch_parent/letsencrypt"
openssl req -x509 -newkey rsa:2048 -nodes \
    -keyout "$mismatch_parent/letsencrypt/archive/$HOSTNAME_UNDER_TEST/privkey1.pem" \
    -out "$work_directory/refresh-unused-cert.pem" \
    -days 1 -subj "/CN=$HOSTNAME_UNDER_TEST" >/dev/null 2>&1
chmod 600 "$mismatch_parent/letsencrypt/archive/$HOSTNAME_UNDER_TEST/privkey1.pem"
mismatch_archive="$work_directory/refresh-mismatch.tar.gz"
archive_fixture "$mismatch_parent" "$mismatch_archive"

# A newer tree whose renewal configuration declares a root hook. Names and
# entry types are clean, so only the staged-tree sweep can refuse it.
hook_refresh_parent="$work_directory/refresh-hook"
mkdir -p "$hook_refresh_parent"
cp -pR "$fresh_parent/letsencrypt" "$hook_refresh_parent/letsencrypt"
printf 'deploy_hook = /tmp/evil.sh\n' >>"$hook_refresh_parent/letsencrypt/renewal/$HOSTNAME_UNDER_TEST.conf"
hook_refresh_archive="$work_directory/refresh-hook.tar.gz"
archive_fixture "$hook_refresh_parent" "$hook_refresh_archive"
verify_archive_ok "$hook_refresh_archive" ||
    fail "The hook fixture must pass the name and metadata checks, or it proves nothing."

refresh_traversal_archive="$work_directory/refresh-traversal.tar.gz"
craft_archive_with_entry "$refresh_traversal_archive" "../escaped.txt" "$fresh_parent/letsencrypt"
: >"$work_directory/refresh-zero.tar.gz"

# --- 10a. a newer archive is swapped in and Nginx is checked, then reloaded ---
case_root="$work_directory/refresh-case-newer"
new_refresh_case "$case_root" "$stale_parent"
status=0
output="$(run_refresh "$case_root" "$fresh_archive")" || status=$?
(( status == 0 )) || fail "A newer archive must be installed (status $status): $output"
[[ "$(live_fingerprint "$case_root")" == "$(live_fingerprint "$fresh_parent")" ]] ||
    fail "The refreshed tree must carry the archive's certificate."
[[ ! -e "$case_root/letsencrypt/renewal/local-sentinel" ]] ||
    fail "The local tree must have been replaced as a whole."
verify_restored_tree_ok "$case_root/letsencrypt" ||
    fail "The refreshed tree must still be a complete certbot tree."
calls="$(cat "$refresh_call_log")"
check_line="$(grep -n '^nginx -t$' <<<"$calls" | head -n 1 | cut -d: -f1 || true)"
reload_line="$(grep -n '^systemctl reload nginx$' <<<"$calls" | head -n 1 | cut -d: -f1 || true)"
[[ -n "$check_line" && -n "$reload_line" && "$check_line" -lt "$reload_line" ]] ||
    fail "A running Nginx must be checked with nginx -t and only then reloaded."
assert_no_refresh_leftovers "$case_root" "A committed refresh must remove its staging and the previous tree."
for leak in "PRIVATE KEY" "BEGIN CERTIFICATE"; do
    assert_absent "$output" "$leak" "refresh must never print key or certificate material."
done

# At boot Nginx is ordered after the unit and is not running: no reload.
case_root="$work_directory/refresh-case-newer-boot"
new_refresh_case "$case_root" "$stale_parent"
run_refresh "$case_root" "$fresh_archive" FAKE_NGINX_ACTIVE_STATUS=3 >/dev/null ||
    fail "A newer archive must be installed while Nginx is not running."
[[ "$(live_fingerprint "$case_root")" == "$(live_fingerprint "$fresh_parent")" ]] ||
    fail "The refreshed tree must carry the archive's certificate at boot."
calls="$(cat "$refresh_call_log")"
assert_contains "$calls" "nginx -t" "The refreshed tree must be checked by Nginx even before it starts."
assert_absent "$calls" "systemctl reload" "A stopped Nginx must not be reloaded."

# --- 10b. an equal or older archive is a no-op -------------------------------
# A staging directory an earlier, killed refresh left behind is reported and
# kept: it may hold the only copy of a previous tree.
case_root="$work_directory/refresh-case-equal"
new_refresh_case "$case_root" "$fresh_parent"
mkdir -p "$case_root/.ec-portfolio-origin-tls-refresh.leftover"
status=0
output="$(run_refresh "$case_root" "$fresh_archive")" || status=$?
(( status == 0 )) || fail "An archive with the same expiry must be a no-op, not a failure: $output"
assert_tree_untouched "$case_root" "$fresh_parent" "An archive with the same expiry"
assert_contains "$output" "already the newest" "The no-op must say why nothing changed."
assert_contains "$output" "WARNING" "A leftover staging directory must be reported."
[[ -d "$case_root/.ec-portfolio-origin-tls-refresh.leftover" ]] ||
    fail "A leftover staging directory must never be removed by a later refresh."
assert_absent "$(cat "$refresh_call_log")" "nginx" "A no-op must not touch Nginx."

case_root="$work_directory/refresh-case-older"
new_refresh_case "$case_root" "$fresh_parent"
status=0
output="$(run_refresh "$case_root" "$stale_archive")" || status=$?
(( status == 0 )) || fail "An older archive must be a no-op, not a failure: $output"
assert_tree_untouched "$case_root" "$fresh_parent" "An older archive"
assert_absent "$(cat "$refresh_call_log")" "nginx" "A no-op must not touch Nginx."
assert_no_refresh_leftovers "$case_root" "A no-op refresh must remove its staging."

# --- 10c. an invalid, unsafe or foreign archive keeps the local tree ---------
# The local tree is the stale one, so each archive would otherwise be newer.
for refresh_case in traversal hook mismatch foreign zero download; do
    case_root="$work_directory/refresh-case-$refresh_case"
    new_refresh_case "$case_root" "$stale_parent"
    case "$refresh_case" in
    traversal) case_archive="$refresh_traversal_archive" ;;
    hook) case_archive="$hook_refresh_archive" ;;
    mismatch) case_archive="$mismatch_archive" ;;
    foreign) case_archive="$foreign_archive" ;;
    zero) case_archive="$work_directory/refresh-zero.tar.gz" ;;
    download) case_archive="$fresh_archive" ;;
    esac
    status=0
    if [[ "$refresh_case" == download ]]; then
        output="$(run_refresh "$case_root" "$case_archive" FAKE_AWS_STATUS=1)" || status=$?
    else
        output="$(run_refresh "$case_root" "$case_archive")" || status=$?
    fi
    (( status != 0 )) || fail "A $refresh_case archive must fail the refresh."
    assert_contains "$output" "ERROR" "A $refresh_case refresh must say why it failed."
    assert_tree_untouched "$case_root" "$stale_parent" "A $refresh_case archive"
    assert_absent "$(cat "$refresh_call_log")" "nginx" "A rejected archive must not touch Nginx."
    assert_no_refresh_leftovers "$case_root" "A rejected refresh must remove its staging."
done

# --- 10d. a failure after the swap puts the previous tree back ---------------
for refresh_case in nginx-check reload install-rename signal; do
    case_root="$work_directory/refresh-case-$refresh_case"
    new_refresh_case "$case_root" "$stale_parent"
    status=0
    case "$refresh_case" in
    nginx-check)
        output="$(run_refresh "$case_root" "$fresh_archive" FAKE_NGINX_STATUS=1)" || status=$? ;;
    reload)
        output="$(run_refresh "$case_root" "$fresh_archive" FAKE_RELOAD_STATUS=1)" || status=$? ;;
    install-rename)
        output="$(run_refresh "$case_root" "$fresh_archive" FAKE_MV_FAIL_INSTALL=1)" || status=$? ;;
    signal)
        output="$(run_refresh "$case_root" "$fresh_archive" FAKE_SIGNAL_SELF=1)" || status=$? ;;
    esac
    (( status != 0 )) || fail "A $refresh_case failure must fail the refresh."
    if [[ "$refresh_case" == signal ]]; then
        (( status == 143 )) || fail "SIGTERM after the swap must exit 143 (got $status)."
    fi
    assert_contains "$output" "back in place" "A $refresh_case failure must report the rollback."
    assert_tree_untouched "$case_root" "$stale_parent" "After a $refresh_case failure"
    assert_no_refresh_leftovers "$case_root" "A rolled back refresh must remove its staging."
    calls="$(cat "$refresh_call_log")"
    if [[ "$refresh_case" != reload ]]; then
        assert_absent "$calls" "systemctl reload" "A refresh that was not accepted must not reload Nginx."
    fi
    if [[ "$refresh_case" == install-rename ]]; then
        assert_absent "$calls" "nginx -t" "A failed install must stop before Nginx."
    fi
done

# --- 10e. no local tree falls back to restore; an unreadable one is refused --
# restore itself needs root, so it is replaced by a marker: what is asserted is
# that refresh hands over to it and makes no download of its own first.
case_root="$work_directory/refresh-case-empty"
mkdir -p "$case_root"
: >"$refresh_call_log"
output="$(PATH="$refresh_bin:$PATH" ORIGIN_TLS_PARENT_DIRECTORY="$case_root" \
    ORIGIN_TLS_SYNC_SCRIPT="$SYNC_SCRIPT" \
    ORIGIN_TLS_BUCKET="sandbox-bucket" REFRESH_CALL_LOG="$refresh_call_log" \
    bash -c '
        source "$1"
        work_directory="$(mktemp -d /tmp/ec-portfolio-origin-tls.XXXXXX)"
        restore() { printf "restore invoked\n"; }
        refresh_origin_tls_state
    ' _ "$REFRESH_SCRIPT" 2>&1)" ||
    fail "A host with no certbot state must fall back to restore: $output"
assert_contains "$output" "falling back to restore" "The fallback must be logged."
assert_contains "$output" "restore invoked" "A host with no certbot state must be restored."
[[ ! -s "$refresh_call_log" ]] || fail "The fallback must leave the download to restore."

case_root="$work_directory/refresh-case-unreadable"
new_refresh_case "$case_root" "$stale_parent"
printf 'not a certificate\n' >"$case_root/letsencrypt/archive/$HOSTNAME_UNDER_TEST/fullchain1.pem"
if run_refresh "$case_root" "$fresh_archive" >/dev/null; then
    fail "A local certificate that cannot be read must not be replaced."
fi
[[ -f "$case_root/letsencrypt/renewal/local-sentinel" ]] ||
    fail "An unreadable local tree must be left in place."
[[ ! -s "$refresh_call_log" ]] || fail "Nothing must be downloaded when the local side cannot be compared."

# --- 10f. the expiry is compared exactly, from openssl's fixed date form -----
parse_bin="$work_directory/parse-bin"
mkdir -p "$parse_bin"
cat >"$parse_bin/openssl" <<'FAKE'
#!/usr/bin/env bash
case " $* " in
*" -ext subjectAltName "*)
    printf 'X509v3 Subject Alternative Name: \n    %s\n' "${FAKE_SAN:-DNS:origin-demo.yoonec.dev}" ;;
*" -enddate "*) printf 'notAfter=%s\n' "$FAKE_END_DATE" ;;
*) exit 2 ;;
esac
FAKE
chmod 755 "$parse_bin/openssl"

# $1 openssl notAfter text, rest: extra environment
parse_not_after() {
    local end_date="$1"
    shift
    env "$@" PATH="$parse_bin:$PATH" FAKE_END_DATE="$end_date" ORIGIN_TLS_SYNC_SCRIPT="$SYNC_SCRIPT" \
        bash -c 'source "$1"; read_lineage_not_after "$2" parse; printf "%s" "$lineage_not_after"' \
        _ "$REFRESH_SCRIPT" "$restore_root/letsencrypt" 2>/dev/null
}

[[ "$(parse_not_after 'Jan  5 03:04:05 2027 GMT')" == "20270105030405" ]] ||
    fail "A space padded day must parse to a fixed width key."
[[ "$(parse_not_after 'Dec 31 23:59:59 2026 GMT')" == "20261231235959" ]] ||
    fail "The last second of a year must parse to a fixed width key."
for bad_date in 'Foo  5 03:04:05 2027 GMT' 'Jan  5 03:04:05 2027 UTC' 'Jan 5 2027' ''; do
    if parse_not_after "$bad_date" >/dev/null; then
        fail "An expiry in an unexpected form must be refused: '$bad_date'"
    fi
done
if parse_not_after 'Jan  5 03:04:05 2027 GMT' \
    "FAKE_SAN=DNS:origin-demo.yoonec.dev, DNS:other.example.invalid" >/dev/null; then
    fail "A certificate naming more than the origin must not be treated as its lineage."
fi

# --- 10g. what refresh-origin-tls.sh may run --------------------------------
# Nginx and systemctl only from its one Nginx step; certbot never. It reads the
# archive and never writes it: the one aws call downloads, and the helper's
# backup is not reachable from it. sync-origin-tls.sh itself stays free of all
# three (origin-tls-writeback.test.sh, section 8).
refresh_code="$(sed -e 's/[[:space:]]#.*$//' -e 's/^[[:space:]]*#.*$//' "$REFRESH_SCRIPT")"
refresh_code_outside_nginx_step="$(sed -e '/^check_and_reload_nginx() {$/,/^}$/d' <<<"$refresh_code")"
if grep -qE '\b(nginx|systemctl)\b' <<<"$refresh_code_outside_nginx_step"; then
    fail "Only check_and_reload_nginx may run nginx or systemctl."
fi
# Messages name "certbot state"; an invocation names a subcommand.
if grep -qE '\bcertbot[[:space:]]+(renew|certonly|run|delete|revoke|register|reconfigure)\b|\brun_certbot\b' <<<"$refresh_code"; then
    fail "refresh-origin-tls.sh must never run certbot."
fi
aws_calls="$(grep -E '\baws[[:space:]]+s3' <<<"$refresh_code" || true)"
[[ "$(grep -c . <<<"$aws_calls")" == 1 ]] ||
    fail "refresh-origin-tls.sh must make exactly one S3 call."
assert_contains "$aws_calls" 'aws s3 cp "$(object_uri)" "$archive_file"' \
    "The one S3 call must download the archive, never upload it."
for upload_marker in "backup" "--sse" "s3api" "put-object" "PutObject" "create_archive"; do
    assert_absent "$refresh_code" "$upload_marker" \
        "refresh-origin-tls.sh must not write the archive ($upload_marker)."
done

# The archive checks are the helper's, sourced, not copies of them.
for reused in verify_archive unpack_archive verify_staged_tree_safety verify_restored_tree; do
    if grep -qE "^$reused\(\)" "$REFRESH_SCRIPT"; then
        fail "refresh-origin-tls.sh must reuse $reused from the helper, not redefine it."
    fi
done

# A missing helper, or one too old to provide the contract, fails closed before
# anything is read.
status=0
output="$(ORIGIN_TLS_SYNC_SCRIPT="$work_directory/no-such-helper" bash "$REFRESH_SCRIPT" 2>&1)" || status=$?
(( status != 0 )) || fail "refresh-origin-tls.sh must fail without its helper."
assert_contains "$output" "helper is missing" "A missing helper must be named."
old_helper="$work_directory/old-helper.sh"
printf 'log() { :; }\nfail() { printf "%%s\\n" "$*" >&2; exit 1; }\n' >"$old_helper"
status=0
output="$(ORIGIN_TLS_SYNC_SCRIPT="$old_helper" bash "$REFRESH_SCRIPT" 2>&1)" || status=$?
(( status != 0 )) || fail "refresh-origin-tls.sh must fail with a helper that lacks its contract."
assert_contains "$output" "does not provide" "A helper without the contract must be reported."

refresh_body="$(sed -n '/^refresh_origin_tls_state() {$/,/^}$/p' "$REFRESH_SCRIPT")"
[[ -n "$refresh_body" ]] || fail "Unable to locate refresh_origin_tls_state."
swap_at="$(grep -n '^    swap_in_refreshed_tree ' <<<"$refresh_body" | cut -d: -f1 || true)"
reverify_at="$(grep -n '^    verify_restored_tree "\$LETSENCRYPT_DIRECTORY"$' <<<"$refresh_body" | cut -d: -f1 || true)"
nginx_at="$(grep -n '^    check_and_reload_nginx$' <<<"$refresh_body" | cut -d: -f1 || true)"
commit_at="$(grep -n '^    refresh_committed="true"$' <<<"$refresh_body" | cut -d: -f1 || true)"
[[ -n "$swap_at" && -n "$reverify_at" && -n "$nginx_at" && -n "$commit_at" &&
    "$swap_at" -lt "$reverify_at" && "$reverify_at" -lt "$nginx_at" && "$nginx_at" -lt "$commit_at" ]] ||
    fail "refresh must swap, re-verify the installed tree, check Nginx and only then commit."
[[ "$(grep -c 'check_and_reload_nginx$' "$REFRESH_SCRIPT")" == 1 ]] ||
    fail "check_and_reload_nginx must be called from refresh only."

# --- 11. the On-Demand refresh unit ------------------------------------------
# Ordered before Nginx, the API convergence and the renewal, and required by
# none of them: a failed refresh must leave Nginx serving the existing
# certificate, with od-readiness (>= 14 days) as the judge.
readonly REFRESH_UNIT="$SCRIPT_DIRECTORY/ec-portfolio-origin-tls-refresh.service"
[[ -f "$REFRESH_UNIT" ]] || fail "The refresh unit is missing."

unit_values() {
    local key="$1" line values=""
    while IFS= read -r line || [[ -n "$line" ]]; do
        [[ "$line" == "$key="* ]] && values="$values ${line#*=}"
    done <"$REFRESH_UNIT"
    printf '%s ' "$values"
}

refresh_unit_contents="$(cat "$REFRESH_UNIT")"
before_values="$(unit_values Before)"
for ordered_before in nginx.service ec-portfolio-api-converge.service ec-portfolio-certbot-renew.service; do
    assert_contains "$before_values" " $ordered_before " \
        "The refresh unit must be ordered before $ordered_before."
done
assert_contains "$(unit_values After)" " network-online.target " \
    "The refresh unit must wait for the network."
assert_contains "$(unit_values Wants)" " network-online.target " \
    "The refresh unit must pull in network-online.target."
for hard_dependency in Requires= RequiredBy= Requisite= BindsTo= PartOf= Upholds=; do
    if grep -qE "^$hard_dependency" <<<"$refresh_unit_contents"; then
        fail "The refresh unit must not declare $hard_dependency: a failed refresh must not stop Nginx."
    fi
done
assert_contains "$(unit_values Type)" " oneshot " "The refresh unit must be a oneshot."
assert_contains "$(unit_values ExecStart)" " /usr/local/sbin/ec-portfolio-refresh-origin-tls " \
    "The refresh unit must run the installed refresh script."
assert_contains "$(unit_values EnvironmentFile)" " /etc/ec-portfolio/origin-tls.env " \
    "The refresh unit must load the bucket name."
assert_absent "$refresh_unit_contents" "EnvironmentFile=-" \
    "A missing env file must fail the refresh unit."
assert_contains "$(unit_values TimeoutStartSec)" " 5min " \
    "The refresh unit must bound how long it holds Nginx back."
assert_contains "$(unit_values WantedBy)" " multi-user.target " \
    "The refresh unit must run at every boot."

# No other unit may turn the ordering into a requirement.
for other_unit in "$SCRIPT_DIRECTORY"/*.service "$SCRIPT_DIRECTORY"/*.timer; do
    [[ "$other_unit" == "$REFRESH_UNIT" ]] && continue
    if grep -qE '^(Requires|Requisite|BindsTo)=.*ec-portfolio-origin-tls-refresh' "$other_unit"; then
        fail "${other_unit##*/} must not require the refresh unit."
    fi
done

# Both belong to the On-Demand host only. A Spot host starts from an empty disk
# and restores; its bundle carries neither.
for spot_file in "$SCRIPT_DIRECTORY/bootstrap-spot-host.sh" \
    "$SCRIPT_DIRECTORY/../../terraform/demo/runtime_artifacts.tf"; do
    for od_only in ec-portfolio-origin-tls-refresh refresh-origin-tls; do
        assert_absent "$(cat "$spot_file")" "$od_only" \
            "${spot_file##*/} must not carry the On-Demand $od_only."
    done
done

printf '[origin-tls-test] PASS\n'
