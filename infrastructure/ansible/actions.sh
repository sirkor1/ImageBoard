#!/bin/bash
set -euo pipefail
# Токены передаются только через окружение одноразового контроллера.
report="$(mktemp)"
trap 'rm -f "$report"' EXIT
if ! docker run --rm --read-only --tmpfs /tmp:mode=1777 -e HOME=/tmp --cap-add NET_ADMIN \
    --mount "type=bind,source=$PWD,target=/work,readonly" -w /work/infrastructure/bootstrap \
    -e GITHUB_RUN_ID -e GITHUB_RUN_ATTEMPT -e GITHUB_SHA -e IB_WORKFLOW -e IB_SCOPE \
    -e IB_TARGET -e IB_CANDIDATE -e IB_APPROVED -e IB_CONNECTIONS \
    -e WIREGUARD_PRIVATE_KEY -e DEPLOY_SSH_PRIVATE_KEY \
    -e ACTIONS_ID_TOKEN_REQUEST_URL -e ACTIONS_ID_TOKEN_REQUEST_TOKEN \
    ib-ansible:157 python -B actions.py >"$report"; then
    jq -r '.reason // "controller_error"' "$report" >&2
    exit 1
fi
jq -e --arg expected "$IB_APPROVED" '
  (.fingerprint | test("^[a-f0-9]{64}$")) and (.changes | type == "array") and
  (if $expected == "" then .result == "planned" else .result == "verified" and .fingerprint == $expected end)
' "$report" >/dev/null
jq -r '"fingerprint=\(.fingerprint)\nchanged=\(.changes | length > 0)"' "$report" >>"$GITHUB_OUTPUT"
jq -r '"### demo · \(.result)\n\nПлан " + .fingerprint + "\n\nИзменений \(.changes|length)",
       (.changes[] | "- \(.node) · \(.service) · \(.action) · \(.before // "running") → \(.after // "stopped")")' "$report" | tee -a "$GITHUB_STEP_SUMMARY"
