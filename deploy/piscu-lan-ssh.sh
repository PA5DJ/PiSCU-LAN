#!/bin/bash
# Switches SSH on or off when the PiSCU-LAN web interface asks for it (piscu-lan-ssh.path).
# Switching it on gives the user "pi" the password "pisculan" if it has no password yet (as in
# Raspberry Pi OS), or makes it if there is none. That password has to be changed at the first login.
set -eu
REQUEST=/run/piscu-lan/ssh
want=$(head -c 3 "$REQUEST" 2>/dev/null || true)
rm -f "$REQUEST" # first, so a failure does not repeat
case "$want" in
on)
    groups=
    for group in sudo adm dialout audio plugdev gpio netdev video input; do
        ! getent group "$group" >/dev/null || groups+="$group,"
    done
    if ! id pi >/dev/null 2>&1; then
        useradd --create-home --shell /bin/bash --groups "${groups%,}" pi
    fi
    # Raspberry Pi OS comes with a user pi without a password (status L or NP), to be set at the
    # first start. A pi with a password of its own (P) keeps it.
    if [ "$(passwd -S pi | awk '{print $2}')" != P ]; then
        usermod --append --groups "${groups%,}" pi
        echo "pi:pisculan" | chpasswd
        passwd --expire pi >/dev/null
        # pi is that user now: no more "SSH may not work until a valid user has been set up".
        rm -f /etc/ssh/sshd_config.d/rename_user.conf
        systemctl disable userconfig 2>/dev/null || true
    fi
    # Raspberry Pi OS's pi has no shell either ("This account is currently not available").
    case "$(getent passwd pi | cut -d: -f7)" in
    */nologin | */false | "") usermod --shell /bin/bash pi ;;
    esac
    home=$(getent passwd pi | cut -d: -f6)
    if [ -n "$home" ] && [ ! -d "$home" ]; then
        cp -rT /etc/skel "$home"
        chown -R pi: "$home"
    fi
    systemctl enable --now ssh
    systemctl reload ssh
    ;;
off)
    systemctl disable --now ssh
    ;;
*)
    echo "unknown request: $want" >&2
    exit 1
    ;;
esac
