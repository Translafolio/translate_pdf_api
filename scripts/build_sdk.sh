#!/usr/bin/env bash
# Build the SDK from a local checkout and refresh everything the API takes from it:
# the wheel in vendor/ and the read-only SQL copies in database/sdk/.
#   bash scripts/build_sdk.sh [SDK_DIRECTORY]   (default: ../translate_pdf)
#
# The checkout is copied first, so its version and files are never changed. The
# development version keeps this build apart from the published 1.2.5.
set -euo pipefail

readonly SDK_VERSION="1.3.0.dev0"
api_directory="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
sdk_directory="$(cd "${1:-$api_directory/../translate_pdf}" && pwd)"
build_directory="$(mktemp -d)"
trap 'rm -rf "$build_directory"' EXIT

# Tracked and new files, without ignored ones such as .env and data/.
git -C "$sdk_directory" ls-files -z --cached --others --exclude-standard \
  | tar -C "$sdk_directory" --null --files-from=- --ignore-failed-read -cf - \
  | tar -C "$build_directory" -xf -

cd "$build_directory"
uv version --frozen "$SDK_VERSION"
uv build --wheel --out-dir "$api_directory/vendor"
cp database/00_init.sql database/01_schema.sql database/03_data.sql "$api_directory/database/sdk/"

cd "$api_directory"
uv lock --upgrade-package translate-pdf
uv sync --reinstall-package translate-pdf
