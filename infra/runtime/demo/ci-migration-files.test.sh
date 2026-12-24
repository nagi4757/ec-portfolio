#!/usr/bin/env bash

set -euo pipefail

# Tests for ci-migration-files.sh, in throwaway repositories with real merge
# commits shaped like refs/pull/N/merge.

readonly SCRIPT_DIRECTORY="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
readonly CHECK="$SCRIPT_DIRECTORY/ci-migration-files.sh"
readonly WORKFLOW_FILE="$SCRIPT_DIRECTORY/../../../.github/workflows/ci.yml"
readonly MIGRATIONS="apps/api/src/main/resources/db/migration"

work_directory="$(mktemp -d "${TMPDIR:-/tmp}/ec-portfolio-migration-files-test.XXXXXX")"
trap 'rm -rf -- "$work_directory"' EXIT

fail() {
    printf '[ci-migration-files-test] FAIL: %s\n' "$*" >&2
    exit 1
}

# Nothing of the developer's Git settings, such as hooks, signing or rename
# detection, reaches the repositories below.
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1
export GIT_AUTHOR_NAME=test GIT_AUTHOR_EMAIL=test@example.test
export GIT_COMMITTER_NAME=test GIT_COMMITTER_EMAIL=test@example.test

commit_all() {
    git add -A
    git commit -q --allow-empty -m "$1"
}

# merged <change of the branch> [<change of main after the branch was cut>]
# leaves the merge commit of the pull request checked out.
merged() {
    repository="$(mktemp -d "$work_directory/XXXXXX")"
    cd "$repository"
    git init -q -b main
    mkdir -p "$MIGRATIONS"
    printf -- '-- version is temporary\nCREATE TABLE a (id INT);\n' >"$MIGRATIONS/V1__init.sql"
    printf 'CREATE TABLE b (id INT);\n' >"$MIGRATIONS/V2__add b.sql"
    printf 'readme\n' >README.md
    commit_all base
    git checkout -q -b change
    "$1"
    commit_all change
    git checkout -q main
    [[ -z "${2-}" ]] || { "$2"; commit_all "later main"; }
    git merge -q --no-ff -m merge change
}

passes() {
    local description="$1"
    shift
    merged "$@"
    "$CHECK" >"$work_directory/output" 2>&1 || fail "$description has to pass: $(cat "$work_directory/output")"
}

# stops <description> <file named in the message> <change> [<change of main>]
stops() {
    local description="$1" file="$2"
    shift 2
    merged "$@"
    ! "$CHECK" >"$work_directory/output" 2>&1 || fail "$description has to fail."
    grep -Fxq "[migration-files] changed, renamed or deleted: $MIGRATIONS/$file" "$work_directory/output" ||
        fail "$description has to name $file: $(cat "$work_directory/output")"
}

nothing_here() { printf 'changed\n' >README.md; }
new_file() { printf 'CREATE TABLE c (id INT);\n' >"$MIGRATIONS/V3__add_c.sql"; }
changed_sql() { printf 'ALTER TABLE a ADD b INT;\n' >>"$MIGRATIONS/V1__init.sql"; }
changed_comment() { printf -- '-- final\nCREATE TABLE a (id INT);\n' >"$MIGRATIONS/V1__init.sql"; }
deleted() { rm "$MIGRATIONS/V2__add b.sql"; }
renamed() { mv "$MIGRATIONS/V1__init.sql" "$MIGRATIONS/V1__start.sql"; }
renamed_longer() { mv "$MIGRATIONS/V1__init.sql" "$MIGRATIONS/V1__init.sql.old"; }
moved_away() { mkdir -p old && mv "$MIGRATIONS/V2__add b.sql" old/; }
changed_and_new() { changed_comment; new_file; }

passes "A change elsewhere" nothing_here
passes "A new migration" new_file
passes "A branch cut before main gained a migration" nothing_here new_file
stops "Changed SQL" V1__init.sql changed_sql
stops "A changed comment" V1__init.sql changed_comment
stops "A deleted file" "V2__add b.sql" deleted
stops "A renamed file" V1__init.sql renamed
stops "A file renamed to a longer name" V1__init.sql renamed_longer
stops "A file moved out of the directory" "V2__add b.sql" moved_away
stops "A change next to a new migration" V1__init.sql changed_and_new
stops "A change in a branch that is behind main" V1__init.sql changed_comment new_file

# Reading nothing is not a pass.
merged new_file
git checkout -q change
! "$CHECK" >"$work_directory/output" 2>&1 || fail "A commit that is not a merge has to fail."
merged new_file
git clone -q --depth 1 "file://$repository" "$work_directory/shallow"
cd "$work_directory/shallow"
! "$CHECK" >"$work_directory/output" 2>&1 || fail "A checkout without the parents has to fail."
all_moved() { mkdir -p elsewhere && mv "$MIGRATIONS"/* elsewhere/; }
merged nothing_here all_moved
! "$CHECK" >"$work_directory/output" 2>&1 || fail "A main without migrations at the known path has to fail."
grep -Fq "correct the path" "$work_directory/output" || fail "The moved directory has to be named as the cause."

# The path is the one Flyway reads.
cd "$SCRIPT_DIRECTORY/../../.."
grep -Fxq 'spring.flyway.locations=classpath:db/migration' apps/api/src/main/resources/application.properties ||
    fail "Flyway reads another location than $MIGRATIONS."
grep -Fq "MIGRATION_PATH=\"$MIGRATIONS\"" "$CHECK" || fail "The check reads another directory than this test."

# The Backend job is a required check of main, so a failure there blocks the merge.
backend_job="$(awk '/^  backend:$/ { inside = 1; next } /^  [a-z-]+:$/ { inside = 0 } inside' "$WORKFLOW_FILE")"
step="$(awk '/^      - name: Keep the migrations of main unchanged$/ { inside = 1; print; next } /^      (- |#)/ { inside = 0 } inside' <<<"$backend_job")"
expected="      - name: Keep the migrations of main unchanged
        if: github.event_name == 'pull_request'
        working-directory: .
        run: infra/runtime/demo/ci-migration-files.sh"
[[ "$step" == "$expected" ]] || fail "The Backend job has to run the check on every pull request, and nothing may soften it."
grep -Fq 'fetch-depth: 2' <<<"$backend_job" || fail "The Backend job has to fetch the parents of the merge commit."
! grep -Fq 'continue-on-error' <<<"$backend_job" || fail "A failed check has to fail the Backend job."

printf '[ci-migration-files-test] all checks passed\n'
