#!/bin/sh
# Запускать на независимом наблюдателе. Потеря heartbeat проверяется по его времени.
set -eu
: "${LOGIN_URL:?}" "${MON_LAST_SEEN:?}"
case "$LOGIN_URL" in https://*/login) ;; *) exit 2 ;; esac
case "$MON_LAST_SEEN" in *[!0-9]*) exit 2 ;; esac
age=$(($(date +%s) - MON_LAST_SEEN))
if [ "$age" -gt 300 ] || [ "$age" -lt 0 ]; then
  echo "Нет сигнала MON-01" >&2
  result=1
else
  result=0
fi
tmp=$(mktemp)
trap 'rm -f "$tmp"' EXIT
code=$(curl -s --max-time 10 -o "$tmp" -w '%{http_code}' "$LOGIN_URL") || code=0
if [ "$code" != 200 ] || ! grep -qi '<html' "$tmp"; then
  echo "Недоступен вход" >&2
  result=1
fi
exit "$result"
