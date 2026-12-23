#!/usr/bin/env bash
# Version rules of the release workflows: bash .github/scripts/version.sh COMMAND
#   stable             release.yml: drop the pre-release suffix and check the tag
#   beta               beta-release.yml: raise the version for the merged branch
#   differs-from-main  pull-request.yml: the version must change
#   release-branch     release.yml: keep a release/vX.Y.Z branch at the released commit
#   sync-develop       release.yml: merge main back into develop
#   push REF           push HEAD to origin as REF, such as HEAD:refs/heads/main
#
# The workflows check out without keeping credentials in .git/config. Steps that
# fetch or push set GIT_TOKEN, which is given to git here, for this script only.
# The job conditions of release.yml and beta-release.yml match the messages of the
# version commits made here.
set -eo pipefail

# Checkouts keep no credentials, so that code run by the checks cannot read them.
# Only the git commands of this script authenticate, through the environment, with
# GIT_TOKEN from the calling step. No credential is written to disk.
if [[ -n "${GIT_TOKEN:-}" ]]; then
  export GIT_CONFIG_COUNT=1
  export GIT_CONFIG_KEY_0="http.${GITHUB_SERVER_URL:-https://github.com}/.extraheader"
  GIT_CONFIG_VALUE_0="AUTHORIZATION: basic $(printf 'x-access-token:%s' "$GIT_TOKEN" | base64 -w0)"
  export GIT_CONFIG_VALUE_0
fi

# project.version of the pyproject.toml given on stdin.
read_version() {
  python -c 'import sys, tomllib; print(tomllib.load(sys.stdin.buffer)["project"]["version"])'
}

# Release part of a version without its pre-release suffix, as sortable text.
release_key() {
  local release="${1%%[a-zA-Z]*}" major minor patch
  IFS=. read -r major minor patch <<< "$release"
  printf '%05d%05d%05d' "$major" "$minor" "$patch"
}

# The release component a branch raises, from its Conventional Branch type.
branch_level() {
  case "$1" in
    feature/* | feat/*) echo minor ;;
    *) echo patch ;;
  esac
}

# The release that branch $1 leads to from the stable version $2.
branch_target() {
  local major minor patch
  IFS=. read -r major minor patch <<< "${2%%[a-zA-Z]*}"
  case "$(branch_level "$1")" in
    minor) echo "${major}.$((minor + 1)).0" ;;
    patch) echo "${major}.${minor}.$((patch + 1))" ;;
  esac
}

# --bump stable only succeeds when the version is a pre-release. --frozen keeps uv
# from locking, which could run a build backend from the checked-out code.
is_prerelease() {
  uv version --bump stable --dry-run --short --frozen >/dev/null 2>&1
}

output() {
  echo "$1=$2" >> "$GITHUB_OUTPUT"
}

set_identity() {
  git config user.name "github-actions[bot]"
  git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
}

commit_version() {
  set_identity
  git add pyproject.toml uv.lock
  git commit -m "$1"
}

# The commit is pushed to main by the workflow, after every check has passed.
stable() {
  local changed=false sha version tag existing commit

  if is_prerelease; then
    uv version --bump stable --no-sync
    commit_version "chore: set stable version $(uv version --short --frozen)"
    changed=true
  fi
  sha="$(git rev-parse HEAD)"
  version="$(uv version --short --no-sync)"
  tag="v${version}"

  # A tag on this same commit is left by an earlier attempt and is reused.
  git fetch --force --tags origin
  for existing in $(git tag --list "$tag" "${tag}-*" "${tag}+*"); do
    commit="$(git rev-list -n 1 "$existing")"
    if [[ "$commit" != "$sha" ]]; then
      echo "::error::${existing} already points to ${commit}; bump project.version before releasing another commit."
      exit 1
    fi
  done

  output changed "$changed"
  output sha "$sha"
  output version "$version"
  output tag "$tag"
}

# Each merged pull request into develop publishes the next beta. The release
# component to raise comes from the merged branch type, as named by Conventional Branch
# (https://conventional-branch.github.io):
#   feature/*, feat/*  -> minor
#   anything else      -> patch (bugfix/, fix/, hotfix/, chore/, dependabot/)
# A beta of an equal or higher release is already open, so then only the beta
# number moves: 1.2.1b1 -> 1.2.1b2. Otherwise the release is raised as well:
# 1.2.0 -> 1.2.1b1, 1.2.1b2 -> 1.3.0b1. A major release is not a branch type:
# set it by hand with 'uv version --bump major --bump beta' and it is kept.
# A beta number already released from another commit is skipped; one released
# from this same commit is left by an earlier attempt and is reused.
beta() {
  local changed=false branch main_version current_version target tag
  git fetch --force --tags origin
  git fetch --no-tags origin main

  branch="${PR_HEAD_REF:-}"
  main_version="$(git show FETCH_HEAD:pyproject.toml | read_version)"
  current_version="$(uv version --short --frozen)"
  target="$(branch_target "$branch" "$main_version")"
  echo "Merged branch: ${branch:-none}; develop ${current_version}; main ${main_version}."

  if ! is_prerelease \
    || [[ "$(release_key "$current_version")" < "$(release_key "$target")" ]]; then
    uv version --bump "$(branch_level "$branch")" --bump beta --no-sync
    changed=true
  fi
  while tag="v$(uv version --short --frozen)" \
    && git show-ref --verify --quiet "refs/tags/${tag}" \
    && [[ "$(git rev-list -n 1 "$tag")" != "$(git rev-parse HEAD)" ]]; do
    uv version --bump beta --no-sync
    changed=true
  done

  if [[ "$changed" == true ]]; then
    commit_version "chore: bump beta version $(uv version --short --frozen)"
  fi
  output changed "$changed"
  output version "$(uv version --short --frozen)"
  output sha "$(git rev-parse HEAD)"
}

# Every stable version keeps a branch, such as release/v1.5.0, at the commit that was
# released, next to its tag. A re-run finds the branch already on this commit and keeps
# it; one on another commit is never moved.
release_branch() {
  local branch sha existing
  branch="release/v$(uv version --short --no-sync)"
  sha="$(git rev-parse HEAD)"
  existing="$(git ls-remote --heads origin "refs/heads/${branch}" | cut -f1)"
  if [[ -z "$existing" ]]; then
    git push origin "HEAD:refs/heads/${branch}"
  elif [[ "$existing" != "$sha" ]]; then
    echo "::error::${branch} already points to ${existing}; bump project.version before releasing another commit."
    exit 1
  else
    echo "${branch} already points to ${sha}."
  fi
}

# Merges origin/main into the checked out develop. Only the version files can
# conflict, because main takes its code from develop: the stable version of main
# wins when develop has no newer release, such as 1.5.0 over 1.5.0b4, and develop's
# version stays when it already moved on to a newer one, such as 1.6.0b1.
merge_main() {
  local conflicts file main_version develop_version
  main_version="$(git show origin/main:pyproject.toml | read_version)"
  develop_version="$(read_version < pyproject.toml)"
  if git merge origin/main -m "chore: merge main ${main_version} into develop"; then
    return
  fi

  conflicts="$(git diff --name-only --diff-filter=U)"
  for file in $conflicts; do
    if [[ "$file" != "pyproject.toml" && "$file" != "uv.lock" ]]; then
      git merge --abort
      echo "::error::Merging main into develop conflicts in ${file}. Merge main into develop by hand."
      exit 1
    fi
  done
  for file in $conflicts; do
    git checkout --ours -- "$file"
  done
  if [[ ! "$(release_key "$main_version")" < "$(release_key "$develop_version")" ]]; then
    uv version "$main_version" --no-sync
  fi
  git add pyproject.toml uv.lock
  git commit --no-edit
}

# main gets a stable version commit and the merges of develop that develop does not
# have, so every release brings main back into develop. The next merge into develop then
# starts the next beta from the stable version. A push that loses a race with another
# push to develop starts again from the new develop.
sync_develop() {
  local attempt
  set_identity
  for attempt in 1 2 3; do
    git fetch --no-tags origin \
      "+refs/heads/main:refs/remotes/origin/main" \
      "+refs/heads/develop:refs/remotes/origin/develop"
    if git merge-base --is-ancestor origin/main origin/develop; then
      echo "develop already has main."
      return
    fi
    git checkout --force --detach origin/develop
    merge_main
    if git push origin HEAD:refs/heads/develop; then
      return
    fi
    echo "::warning::develop changed while main was merged into it (attempt ${attempt} of 3)."
  done
  echo "::error::Could not push main into develop. Merge main into develop by hand."
  exit 1
}

differs_from_main() {
  local main_version pr_version
  git fetch --no-tags origin main
  main_version="$(git show FETCH_HEAD:pyproject.toml | read_version)"
  pr_version="$(uv version --short --no-sync)"
  if [[ "$pr_version" == "$main_version" ]]; then
    echo "::error::Project version ${pr_version} matches main. Bump project.version in pyproject.toml."
    exit 1
  fi
}

push() {
  if [[ -z "$1" ]]; then
    echo "Usage: version.sh push REF" >&2
    exit 2
  fi
  git push origin "$1"
}

main() {
  case "$1" in
    stable) stable ;;
    beta) beta ;;
    differs-from-main) differs_from_main ;;
    release-branch) release_branch ;;
    sync-develop) sync_develop ;;
    push) push "$2" ;;
    *)
      echo "Unknown command: $1" >&2
      exit 2
      ;;
  esac
}

main "$@"; exit
