#!/bin/sh
# A throwaway stack for QA, next to the user's own, with the settings of qa.env.
# Arguments go to "docker compose".
# SIGNUP_ENABLED, MAX_USER_STORAGE_MIB and MAX_UPLOAD_MIB can be set for one run.
tools="$(cd -P "$(dirname "$0")" && pwd)"
repo="$(cd "$tools/../.." && pwd)"
export SERVER_PORT=3100 DB_PORT=55433 RABBITMQ_PORT=55673
export MAX_UPLOAD_MIB="${MAX_UPLOAD_MIB:-150}"
export MAX_USER_STORAGE_MIB="${MAX_USER_STORAGE_MIB:-1024}"
export SIGNUP_ENABLED="${SIGNUP_ENABLED:-true}"
docker="$(command -v docker || echo "$HOME/.rd/bin/docker")"
exec "$docker" compose -p translate-pdf-api-qa --env-file "$tools/qa.env" \
  -f "$repo/docker-compose.yml" -f "$tools/compose.yaml" "$@"
