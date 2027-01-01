#!/bin/bash
set -euo pipefail
# Токены передаются только через окружение одноразового контроллера.
report="$(mktemp)"
trap 'rm -f "$report"' EXIT
if ! docker run --rm --read-only --tmpfs /tmp:mode=1777 -e HOME=/tmp --cap-add NET_ADMIN \
    --mount "type=bind,source=$PWD,target=/work,readonly" -w /work/infrastructure/bootstrap \
    -e GITHUB_RUN_ID -e GITHUB_RUN_ATTEMPT -e GITHUB_SHA -e IB_WORKFLOW -e IB_SCOPE \
    -e IB_PERMIT -e IB_REVIEW -e IB_TARGET -e IB_CANDIDATE -e IB_APPROVED -e IB_CONNECTIONS -e IB_RELEASE -e IB_DECISION -e IB_SETTLEMENT \
    -e WIREGUARD_PRIVATE_KEY -e DEPLOY_SSH_PRIVATE_KEY \
    -e ACTIONS_ID_TOKEN_REQUEST_URL -e ACTIONS_ID_TOKEN_REQUEST_TOKEN \
    ib-ansible:157 python -B actions.py >"$report"; then
    reason=$(jq -r '.reason // "controller_error"' "$report")
    case "$reason" in
      invalid_*|controller_data) route='Проверить формат входов задания и версию команды' ;;
      *:oidc_request) route='Проверить выдачу GitHub OIDC и доступность сервиса удостоверений' ;;
      controller_timeout|controller_io) route='Сверить связь с узлами и состояние операции через Release Status' ;;
      *operator_backup*) route='Оператор MON · проверить роль backup/receiver и расписание, исключить повтор pg_dump' ;;
      *operator_network*) route='Оператор · сверить профиль доступа и роль network на доверенном ПК' ;;
      *operator_database*) route='Оператор DB · роль database с сохранением тома' ;;
      *operator_application*) route='Оператор APP · сверить комплект активного выпуска и совместимость Compose для отката' ;;
      *operator_baseline*|*separate_review*) route='Оператор · Start.ps1 Reconcile -Plan, сверить separate_review и регистрацию Actions' ;;
      *operator_*|*compose_review*|*image_review*) route='Оператор · Start.ps1 Reconcile -Plan, проверить роль monitoring указанного узла' ;;
      *checkpoint*|*settlement*|*pending_release*) route='Проверить Release Status и повторить завершение исходного запуска' ;;
      *) route='Сверить план и состояние узлов до повтора' ;;
    esac
    printf '%s · %s\n' "$reason" "$route" | tee -a "$GITHUB_STEP_SUMMARY" >&2
    exit 1
fi
jq -e --arg expected "$IB_APPROVED" '
  (.fingerprint | test("^[a-f0-9]{64}$")) and (.changes | type == "array") and
  (if $expected == "" then .result == "planned" else .result == "verified" and .fingerprint == $expected end)
' "$report" >/dev/null
jq -r '"fingerprint=\(.fingerprint)\nchanged=\(.changes | length > 0)\nheld=\(.settlement != null)"' "$report" >>"$GITHUB_OUTPUT"
if [[ "$IB_WORKFLOW" == create-release && "$IB_SCOPE" == infra-plan ]]; then
    combined=$(jq -er '.combined | select(test("^[a-f0-9]{64}$"))' "$report")
    echo "combined=$combined" >> "$GITHUB_OUTPUT"
    echo "Общий план staging · $combined" >> "$GITHUB_STEP_SUMMARY"
fi
jq -cr 'if .review then "review=" + (.review|tojson) else "review=" end' "$report" >>"$GITHUB_OUTPUT"
jq -r '"resolution=" + .resolution' "$report" >>"$GITHUB_OUTPUT"
jq -cr 'if .settlement then "settlement=" + (.settlement|tojson) else "settlement=" end' "$report" >>"$GITHUB_OUTPUT"
jq -r '"### demo · \(.result)\n\nКопирование PostgreSQL · \(.backup)\n\nПлан " + .fingerprint + "\nЦелевые входы " + .inputs + "\n\nИзменений \(.changes|length)",
       (.checked | to_entries[] | "- \(.key) · целевая ревизия · \(.value)"),
       (.changes[] | "- \(.node) · \(.service) · \(.action) · \(.before // "running") → \(.after // "stopped") · \(.dependency) · \(.recovery)")' "$report" | tee -a "$GITHUB_STEP_SUMMARY"
