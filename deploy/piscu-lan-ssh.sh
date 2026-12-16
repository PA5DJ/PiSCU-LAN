#!/bin/bash
# Switches SSH on or off when the PiSCU-LAN web interface asks for it (piscu-lan-ssh.path).
# Switching it on makes the user "pi" if there is none, with the password "pisculan",
# which has to be changed at the first login.
set -eu
REQUEST=/run/piscu-lan/ssh
want=$(head -c 3 "$REQUEST" 2>/dev/null || true)
rm -f "$REQUEST" # first, so a failure does not repeat
case "$want" in
on)
    if ! id pi >/dev/null 2>&1; then
        groups=
        for group in sudo adm dialout audio plugdev gpio netdev video input; do
            ! getent group "$group" >/dev/null || groups+="$group,"
        done
        useradd --create-home --shell /bin/bash --groups "${groups%,}" pi
        echo "pi:pisculan" | chpasswd
        passwd --expire pi >/dev/null
    fi
    systemctl enable --now ssh
    ;;
off)
    systemctl disable --now ssh
    ;;
*)
    echo "unknown request: $want" >&2
    exit 1
    ;;
esac
