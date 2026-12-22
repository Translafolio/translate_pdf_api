#!/bin/sh
# Run the whole QA collection against a throwaway stack, then remove the stack.
#
#   qa/run.sh            # exits 1 when any request failed or the server logged a traceback
#   QA_KEEP=1 qa/run.sh  # keeps the stack and the PDFs afterwards, to look into a failure
#
# The PDFs and pictures in qa/fixtures/ are built at the start and deleted at the end.
# Needs Docker, uv and the Bruno CLI (bru, or set BRU). Reports go to qa/results/.
set -u
qa="$(cd -P "$(dirname "$0")" && pwd)"
repo="$(cd "$qa/.." && pwd)"
stack="$qa/tools/stack.sh"
results="$qa/results"
bru="${BRU:-$(command -v bru || echo "$HOME/.bun/bin/bru")}"
docker="$(command -v docker || echo "$HOME/.rd/bin/docker")"
failed=0
# The folders and requests below are named from here.
cd "$qa" || exit 1

cleanup() {
    if [ "${QA_KEEP:-}" = 1 ]; then
        echo "The QA stack keeps running on http://localhost:3100/v1"
        return
    fi
    # Built for each run, and never kept in the repo.
    rm -f "$qa"/fixtures/*.pdf "$qa"/fixtures/*.png "$qa"/fixtures/*.jpg
    "$stack" down --volumes >/dev/null 2>&1
    "$docker" image rm translate-pdf-api:qa >/dev/null 2>&1
}

# A name for the report, then the folders or requests and any extra "bru" options.
run() {
    name="$1"
    shift
    echo "== $name"
    "$bru" run "$@" -r --env QA \
        --reporter-json "$results/$name.json" >"$results/$name.log" 2>&1
    if [ ! -f "$results/$name.json" ]; then
        echo "bru did not run: see qa/results/$name.log"
        failed=1
        return
    fi
    python3 "$qa/tools/summary.py" "$results/$name.json" || failed=1
}

# Restart the API with other settings, such as SIGNUP_ENABLED=false.
restart_api() {
    env "$@" "$stack" up -d --wait api >/dev/null 2>&1 || exit 1
}

trap cleanup EXIT
mkdir -p "$results"
rm -f "$results"/*

echo "== Starting the QA stack"
"$stack" up -d --build --wait >"$results/stack.log" 2>&1 || {
    cat "$results/stack.log"
    exit 1
}
# One MiB more than the stack's MAX_UPLOAD_MIB.
uv run --project "$repo" python "$qa/fixtures/make_fixtures.py" --oversize 151 || exit 1

# The sign-in lockout measures time, so it runs alone and first.
run sign-in "T0002 - Sign in"

edits="T0038 - Edit real blocks"
set --
for folder in T0*; do
    case "$folder" in
        "T0002 - Sign in" | "$edits") ;;
        *) set -- "$@" "$folder" ;;
    esac
done
run all "$@" --env-var oversize=true

# It uploads PDFs from a script, and the default sandbox can't send binary data.
run edits "$edits" --sandbox developer

restart_api MAX_USER_STORAGE_MIB=1
upload="T0012 - Upload file"
run small-quota "$upload"/T0012-00* "$upload"/T0012-6[7-9]* "$upload"/T0012-7* \
    "$upload"/T0012-99* "T0040 - Text extraction with full storage" \
    --env-var small_quota=true

restart_api SIGNUP_ENABLED=false
run signup-disabled "T0001 - Register"/T0001-74* --env-var signup_disabled=true

"$stack" logs api worker >"$results/server.log" 2>&1
if grep -q Traceback "$results/server.log"; then
    echo "The server logged a traceback: see qa/results/server.log"
    failed=1
fi
exit "$failed"
