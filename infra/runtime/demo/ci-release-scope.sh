#!/usr/bin/env bash

set -euo pipefail

# Decide whether a protected job needs approval using GitHub deployment records.
# A successful backend job means its publication checks finished (possibly a
# no-op against the desired SHA). It does not establish which image is running.
readonly DEPLOYMENT_SCAN_LIMIT=30

case "${1-}" in
    backend)
        release_paths=(apps/api infra/runtime/demo/publish-api-image.sh
            ':(exclude)apps/api/README.md')
        ;;
    frontend)
        release_paths=(apps/store-web apps/admin-web packages package.json package-lock.json
            tsconfig.base.json infra/runtime/demo/deploy-frontends.sh
            ':(exclude)apps/store-web/README.md' ':(exclude)apps/admin-web/README.md')
        ;;
    *) printf 'Usage: ci-release-scope.sh backend|frontend\n' >&2; exit 1 ;;
esac
readonly component="$1"
readonly environment="demo-$component"
# Either release can depend on CI build settings or on the scope decision.
release_paths+=(.github/workflows/ci.yml infra/runtime/demo/ci-release-scope.sh)

log() {
    printf '[release-scope] %s\n' "$*"
}

fail() {
    printf '[release-scope] ERROR: %s\n' "$*" >&2
    exit 1
}

require_command() {
    command -v "$1" >/dev/null 2>&1 || fail "Required command is not available: $1"
}

require_environment() {
    local variable_name="$1"
    [[ -n "${!variable_name-}" ]] || fail "Required environment variable is missing: $variable_name"
}

# Prints the commit of the most recent deployment to the selected environment
# that has a success status, or nothing when none of the latest ones has. Only
# GitHub API reads are made.
last_deployed_commit() {
    local listing id sha status

    listing="$(gh api "repos/$GITHUB_REPOSITORY/deployments?environment=$environment&ref=main&per_page=$DEPLOYMENT_SCAN_LIMIT" \
        --jq 'if type != "array" then error("invalid deployments") else .[] end | "\(.id) \(.sha)"')" ||
        fail "Unable to list the $environment deployments."
    while read -r id sha; do
        [[ -n "$id" ]] || continue
        [[ "$id" =~ ^[0-9]+$ && "$sha" =~ ^[0-9a-f]{40}$ ]] ||
            fail "Unexpected $environment deployment record: $id $sha"
        status="$(gh api "repos/$GITHUB_REPOSITORY/deployments/$id/statuses?per_page=100" \
            --jq 'if type != "array" or any(.[]; .state as $state | ["success","inactive","in_progress","queued","pending","waiting","failure","error"] | index($state) == null) then error("invalid statuses")
                  elif .[0].state == "in_progress" then "running"
                  else any(.[]; .state == "success") end')" ||
            fail "Unable to read the statuses of deployment $id."
        case "$status" in
            true)
                printf '%s' "$sha"
                return 0
                ;;
            # An older main run may have passed its stale check and still be
            # writing. Do not skip based on the preceding successful release.
            running) return 0 ;;
            false) ;;
            *) fail "Unexpected statuses of deployment $id." ;;
        esac
    done <<<"$listing"
}

# changed_between <from> <to> <path>...: prints true when the paths differ
# between the two commits, false otherwise. A git failure stops the script.
changed_between() {
    local from="$1"
    local to="$2"
    local status=0
    shift 2

    git diff --quiet "$from" "$to" -- "$@" || status=$?
    case "$status" in
        0) printf 'false' ;;
        1) printf 'true' ;;
        *) fail "Unable to compare the release inputs between $from and $to." ;;
    esac
}

main() {
    local deployed changed variable_name
    local ancestor_status=0

    (( $# == 1 )) || fail "Usage: ci-release-scope.sh backend|frontend"
    require_command gh
    require_command git
    for variable_name in GITHUB_REPOSITORY RELEASE_SHA GITHUB_OUTPUT; do
        require_environment "$variable_name"
    done
    [[ "$GITHUB_REPOSITORY" =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$ ]] || fail "GITHUB_REPOSITORY is not owner/name."
    [[ "$RELEASE_SHA" =~ ^[0-9a-f]{40}$ ]] || fail "RELEASE_SHA must be a full lowercase Git SHA."
    [[ -f "$GITHUB_OUTPUT" && -w "$GITHUB_OUTPUT" ]] || fail "GITHUB_OUTPUT is not a writable file."
    git rev-parse --verify --quiet "${RELEASE_SHA}^{commit}" >/dev/null ||
        fail "The release commit $RELEASE_SHA is not present."

    deployed="$(last_deployed_commit)" || exit 1

    if [[ -z "$deployed" ]]; then
        changed="true"
        log "No settled success baseline for $environment among the latest $DEPLOYMENT_SCAN_LIMIT records; approval is required."
    elif ! git rev-parse --verify --quiet "${deployed}^{commit}" >/dev/null; then
        changed="true"
        log "The last deployed commit $deployed is not in this checkout: approval is required."
    else
        git merge-base --is-ancestor "$deployed" "$RELEASE_SHA" || ancestor_status=$?
        case "$ancestor_status" in
            0)
                changed="$(changed_between "$deployed" "$RELEASE_SHA" "${release_paths[@]}")" || exit 1
                ;;
            1)
                changed="true"
                log "The last deployed commit $deployed is not an ancestor of $RELEASE_SHA: approval is required."
                ;;
            *) fail "Unable to check whether $deployed is an ancestor of $RELEASE_SHA." ;;
        esac
    fi

    log "$environment baseline: ${deployed:-none}, release: $RELEASE_SHA, required: $changed."
    printf 'required=%s\n' "$changed" >>"$GITHUB_OUTPUT"
}

main "$@"
