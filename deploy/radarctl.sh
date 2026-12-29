#!/bin/sh
# Run the CLI under the same restricted account and storage as the bundled systemd unit.
set -eu
if [ "$(id -u)" != 0 ]; then
  echo 'Run as the server administrator.' >&2
  exit 2
fi
case "${1:-}" in
  list|add|config|sync|import|history|events|evidence|export|attach|queue|--help|--version) ;;
  *) echo 'Use a CLI subcommand. Lifecycle and secret handling are separate.' >&2; exit 2 ;;
esac
exec systemd-run --quiet --wait --pipe --collect \
  -p DynamicUser=yes -p User=works-radar -p StateDirectory=works-radar \
  -p StateDirectoryMode=0700 -p UMask=0077 -p PrivateTmp=yes \
  -p NoNewPrivileges=yes -p ProtectHome=yes -p ProtectSystem=strict \
  -p ProtectKernelTunables=yes -p ProtectControlGroups=yes -p ProtectKernelModules=yes \
  -p MemoryMax=896M -p TasksMax=210 -p CPUQuota=170% -p LimitCORE=0 \
  -p WorkingDirectory=/opt/works-radar/current -p EnvironmentFile=-/etc/works-radar.conf \
  --setenv=RADAR_DATA=/var/lib/works-radar --setenv=HOME=/tmp \
  --setenv=XDG_CONFIG_HOME=/tmp/radar-config --setenv=XDG_CACHE_HOME=/tmp/radar-cache \
  --setenv=RADAR_CHROME=/opt/google/chrome/chrome \
  /usr/bin/python3 -B -X utf8 -m works_radar --data /var/lib/works-radar "$@"
