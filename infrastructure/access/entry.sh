#!/bin/sh
# ForceCommand. Ни команда пользователя, ни присланные строки не исполняются оболочкой.
set -eu
umask 077
cd /opt/imageboard/current
# Зафиксировать физический каталог и не следовать за заменой ссылки во время запуска.
cd -P .
exec /usr/bin/env -i HOME="$HOME" PATH=/usr/bin:/bin LANG=C.UTF-8 DOCKER_CONFIG=/etc/imageboard-release \
    SSH_ORIGINAL_COMMAND="${SSH_ORIGINAL_COMMAND:-}" \
    /usr/bin/timeout --kill-after=15s 44m /usr/bin/python3 -E -s -B scripts/release/remote.py "$1"
