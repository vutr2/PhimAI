#!/usr/bin/env bash
# Run a command with the compose outbox relay paused, then restore it if it was running.
# Integration tests write outbox rows; a running relay would publish them to the real worker.
set -u

compose=(docker compose --project-directory . -f infra/compose.yaml --env-file .env)

was_running=""
if "${compose[@]}" ps --status running --services 2>/dev/null | grep -qx relay; then
  was_running="yes"
  "${compose[@]}" stop relay >/dev/null
fi

"$@"
status=$?

if [ -n "$was_running" ]; then
  "${compose[@]}" start relay >/dev/null
fi
exit "$status"
