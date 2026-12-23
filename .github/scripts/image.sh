#!/usr/bin/env bash
# Image rules of the workflows: bash .github/scripts/image.sh COMMAND
#   plan     pull-request.yml, beta-release.yml, release.yml: pick the tags and labels,
#            and whether the image has to be built and pushed or only retagged
#   publish  beta-release.yml, release.yml: push the image built from the plan, or move
#            the floating tags of an image that is already in the registry
#
# Input, from the environment:
#   REPOSITORY  owner/name of the repository, in any case
#   CHANNEL     pr (build only), beta (develop) or stable (main)
#   VERSION     project.version, for beta and stable
#   SHA         commit the image is built from
#   MODE        publish only: the mode that plan chose
#   REGISTRY    ghcr.io unless set. Only the tests of this script set it, to try it on a
#               registry of their own
#
# Tags (a Docker tag cannot contain a plus sign):
#   pr      sha-<7>
#   beta    <version>, develop, sha-<7>
#   stable  <version>, latest, sha-<7>
# Only a stable version can be latest, and the version must fit its channel.
set -eo pipefail

fail() {
  echo "::error::$1"
  exit 1
}

output() {
  echo "$1=$2" >> "$GITHUB_OUTPUT"
}

# Multi-line values. The content is checked before it gets here and has no line that
# matches the delimiter.
output_lines() {
  {
    echo "$1<<IMAGE_SH_EOF"
    echo "$2"
    echo "IMAGE_SH_EOF"
  } >> "$GITHUB_OUTPUT"
}

validate() {
  [[ "$REPOSITORY" =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$ ]] \
    || fail "REPOSITORY must be owner/name."
  [[ "${REGISTRY:-ghcr.io}" =~ ^[a-z0-9.-]+(:[0-9]+)?$ ]] || fail "REGISTRY is not a host."
  [[ "$SHA" =~ ^[0-9a-f]{40}$ ]] || fail "SHA must be a full commit hash."
  case "$CHANNEL" in
    pr) ;;
    beta)
      [[ "$VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+(a|b|rc)[0-9]+$ ]] \
        || fail "A beta image needs a pre-release version, not '${VERSION}'."
      ;;
    stable)
      [[ "$VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] \
        || fail "A stable image needs a release version, not '${VERSION}'."
      ;;
    *) fail "CHANNEL must be pr, beta or stable." ;;
  esac
}

# GitHub accepts only a lower-case name in the registry, and an organization may have
# capitals.
image_name() {
  local repository="$REPOSITORY"
  echo "${REGISTRY:-ghcr.io}/${repository,,}"
}

# One tag per line, the version tag first.
tags() {
  local image floating
  image="$(image_name)"
  case "$CHANNEL" in
    pr) ;;
    beta) echo "${image}:${VERSION//+/-}"; floating=develop ;;
    stable) echo "${image}:${VERSION//+/-}"; floating=latest ;;
  esac
  if [[ -n "$floating" ]]; then
    echo "${image}:${floating}"
  fi
  echo "${image}:sha-${SHA:0:7}"
}

labels() {
  echo "org.opencontainers.image.title=${REPOSITORY#*/}"
  echo "org.opencontainers.image.source=${GITHUB_SERVER_URL:-https://github.com}/${REPOSITORY}"
  echo "org.opencontainers.image.revision=${SHA}"
  echo "org.opencontainers.image.licenses=AGPL-3.0-only"
  if [[ "$CHANNEL" != pr ]]; then
    echo "org.opencontainers.image.version=${VERSION}"
  fi
}

# The commit the image in the registry was built from. Nothing is printed when the
# reference does not exist: the registry says so, or it refuses to tell a package that
# has never been pushed from one that is not ours, and then the push is refused as
# well. Anything else, such as a network failure, stops the run.
registry_revision() {
  local config revisions status=0
  config="$(docker buildx imagetools inspect --format '{{json .Image}}' "$1" 2>&1)" || status=$?
  if [[ "$status" -ne 0 ]]; then
    if grep -qiE 'not found|manifest[ _]unknown|name[ _]unknown|denied|unauthorized|403 forbidden' <<<"$config"; then
      return
    fi
    # Not fail: the output of this function is a value, so the error goes to stderr.
    echo "$config" >&2
    echo "::error::Could not look up $1 in the registry." >&2
    exit 1
  fi
  # An image index lists one config for each platform. They all come from one build,
  # and any other revision among them counts as another commit. grep ends with 1 when
  # the image has no label, which is not the same as no image.
  revisions="$({ grep -o '"org\.opencontainers\.image\.revision": *"[^"]*"' <<<"$config" || true; } \
    | sed 's/.*: *"\(.*\)"/\1/' | sort -u)"
  echo "${revisions:-no revision label}"
}

plan() {
  local all_tags version_tag existing
  validate
  all_tags="$(tags)"
  version_tag="${all_tags%%$'\n'*}"
  output image "$(image_name)"
  output_lines tags "$all_tags"
  output_lines labels "$(labels)"
  output version-tag "$version_tag"

  if [[ "$CHANNEL" == pr ]]; then
    output mode build
    return
  fi

  existing="$(registry_revision "$version_tag")"
  if [[ -z "$existing" ]]; then
    output mode publish
  elif [[ "$existing" == "$SHA" ]]; then
    echo "${version_tag} is already in the registry for this commit: only its other tags move."
    output mode reuse
  else
    fail "${version_tag} is already in the registry for another commit (${existing//$'\n'/, }). Raise the version, or delete that package version if it was published by mistake."
  fi
}

publish() {
  local all_tags version_tag ref others=()
  validate
  all_tags="$(tags)"
  version_tag="${all_tags%%$'\n'*}"
  case "$MODE" in
    publish)
      for ref in $all_tags; do
        docker push "$ref"
      done
      ;;
    reuse)
      for ref in ${all_tags#*$'\n'}; do
        others+=(--tag "$ref")
      done
      docker buildx imagetools create "${others[@]}" "$version_tag"
      ;;
    *) fail "MODE must be publish or reuse." ;;
  esac
}

main() {
  case "$1" in
    plan) plan ;;
    publish) publish ;;
    *)
      echo "Unknown command: $1" >&2
      exit 2
      ;;
  esac
}

main "$@"; exit
