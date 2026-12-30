#!/bin/bash
# Changes the clock when the PiSCU-LAN web interface asks for it (piscu-lan-clock.path):
#   server NAME      use this time server, and the standard ones when it does not answer
#   server           only the standard ones
#   shift SECONDS    set the clock from a phone or computer, only when no time server did
set -eu
export LC_ALL=C
REQUEST=/run/piscu-lan/clock
SETTING=/etc/systemd/timesyncd.conf.d/piscu-lan.conf
what= value=
read -r what value < <(head -c 300 "$REQUEST") || true
rm -f "$REQUEST" # first, so a failure does not repeat
case "$what" in
server)
    if [ -z "$value" ]; then
        rm -f "$SETTING"
    elif [[ $value =~ ^[A-Za-z0-9:][A-Za-z0-9.:-]*$ ]]; then
        mkdir -p "$(dirname "$SETTING")"
        printf '# From the PiSCU-LAN web interface.\n[Time]\nNTP=%s %s\n' "$value" \
            "0.debian.pool.ntp.org 1.debian.pool.ntp.org 2.debian.pool.ntp.org" > "$SETTING"
        chmod 644 "$SETTING"
    else
        echo "not a time server" >&2
        exit 1
    fi
    systemctl restart systemd-timesyncd
    ;;
shift)
    [[ $value =~ ^-?[0-9]{1,10}(\.[0-9]{1,6})?$ ]] || { echo "not a number of seconds" >&2; exit 1; }
    [ ! -e /run/systemd/timesync/synchronized ] || { echo "a time server set the clock already" >&2; exit 1; }
    new=$(date +%s.%N | awk -v shift="$value" '{ printf "%.6f", $1 + shift }')
    # 2026 to 2100
    [ "${new%.*}" -gt 1767225600 ] && [ "${new%.*}" -lt 4102444800 ] || { echo "not a likely time" >&2; exit 1; }
    date --utc --set "@$new"
    touch /run/piscu-lan-clock
    ;;
*)
    echo "unknown request" >&2
    exit 1
    ;;
esac
