#!/usr/bin/env bash
set -euo pipefail
mkdir -p /run/sshd /run/user/1000
chown user:user /run/user/1000
chmod 700 /run/user/1000
exec /usr/bin/supervisord -n -c /etc/supervisor/rtc.conf
