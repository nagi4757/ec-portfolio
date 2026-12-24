#!/usr/bin/env bash

set -euo pipefail

# Fails a pull request that changes, renames or deletes a Flyway migration file
# main already has. New files pass.
#
# Flyway records the checksum of every migration it has applied, comments
# included, and compares it at each start: one changed comment, and the API stops
# at startup on every host whose database ran the old file. The integration tests
# cannot see that, because they migrate an empty database. A correction is a new
# migration.
#
# The checked-out commit is the pull request's merge commit
# (refs/pull/N/merge). Its first parent is the main it was merged onto, so what
# main gained since the branch was cut is not taken for a change of the branch.
# Every file of main has to be in the merge commit with the same path, mode and
# content. Anything that cannot be read fails the check.

readonly MIGRATION_PATH="apps/api/src/main/resources/db/migration"

fail() {
    printf '[migration-files] ERROR: %s\n' "$*" >&2
    exit 1
}

cd -- "$(git rev-parse --show-toplevel)"

git rev-parse --quiet --verify 'HEAD^2^{commit}' >/dev/null ||
    fail "The checked-out commit is not a pull request's merge commit with its parents."

main_files="$(git ls-tree -r 'HEAD^1' -- "$MIGRATION_PATH")" || fail "The migrations of main cannot be read."
merged_files="$(git ls-tree -r HEAD -- "$MIGRATION_PATH")" || fail "The migrations of the pull request cannot be read."
[[ -n "$main_files" ]] || fail "main has no file under $MIGRATION_PATH; correct the path in this script."

broken=0
while IFS= read -r file; do
    if ! grep -Fxq -- "$file" <<<"$merged_files"; then
        printf '[migration-files] changed, renamed or deleted: %s\n' "${file#*$'\t'}" >&2
        broken=$((broken + 1))
    fi
done <<<"$main_files"

((broken == 0)) ||
    fail "$broken migration file(s) of main differ. The API would not start on a database that has run them: restore the files and put the change in a new migration."
printf '[migration-files] all %d migration files of main are unchanged\n' "$(grep -c '' <<<"$main_files")"
