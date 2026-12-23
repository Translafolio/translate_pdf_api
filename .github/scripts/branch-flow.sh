#!/usr/bin/env bash
# Branch flow of the repository: work branch > develop > main.
#   - A pull request into main must come from develop of this same repository.
#   - A pull request into develop must not carry commits that only main has. A branch
#     made from main has them, and merging it would pull a stable release into develop.
#
# GitHub cannot stop a branch from being created from main, so this stops it from
# being merged instead. The pull request workflow runs it on every pull request.
#
# Input, from the environment: BASE_REF, HEAD_REF, HEAD_REPO, REPO and HEAD_SHA.
set -eo pipefail

fail() {
  echo "::error::$1"
  exit 1
}

main_only_commits_in_head() {
  local commit
  # main commits that develop does not have yet, such as a stable version commit.
  for commit in $(git rev-list origin/main ^origin/develop); do
    if git merge-base --is-ancestor "$commit" "$HEAD_SHA"; then
      git log -1 --format='%h %s' "$commit"
    fi
  done
}

case "$BASE_REF" in
  main)
    if [[ "$HEAD_REPO" != "$REPO" || "$HEAD_REF" != "develop" ]]; then
      fail "Only develop can be merged into main. Open this pull request into develop instead."
    fi
    ;;
  develop)
    inherited="$(main_only_commits_in_head)"
    if [[ -n "$inherited" ]]; then
      echo "$inherited"
      fail "This branch has commits that only main has, so it was not made from develop. Create the branch from develop, or rebase it onto develop."
    fi
    ;;
  *)
    fail "Pull requests go into develop or main, not ${BASE_REF}."
    ;;
esac
echo "Branch flow is fine: ${HEAD_REF} into ${BASE_REF}."
