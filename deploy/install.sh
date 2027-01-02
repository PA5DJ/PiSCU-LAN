#!/bin/bash
# Installs or updates PiSCU-LAN on a Raspberry Pi 3, 4, 5 or Zero 2 W with Raspberry Pi OS (64-bit):
#
#   curl -fsSL https://raw.githubusercontent.com/PA5DJ/PiSCU-LAN/main/deploy/install.sh | sudo bash
#
# Then finish in the browser. From a checkout, "sudo bash deploy/install.sh"
# installs that checkout instead of the newest version on GitHub.
#
# A Pi follows a branch on GitHub, main unless PISCU_BRANCH names another; later
# updates stay on it (/opt/piscu-lan/BRANCH) until that branch is gone.
set -euo pipefail

REPO=PA5DJ/PiSCU-LAN
APP=/opt/piscu-lan
CONFIG_DIR=/etc/piscu-lan
CONFIG=$CONFIG_DIR/piscu-lan.toml
MODEL_FILE=${PISCU_MODEL_FILE:-/proc/device-tree/model} # another file only for tests
IMAGE=${PISCU_IMAGE:-} # set by image.sh: install into an SD card image that is not running
BOOT=${PISCU_BOOT:-/boot/firmware} # another folder only for tests
OVERLAY=piscu-scope
CARD=piscuscope # the sound card the overlay makes

fail() {
    echo "$*" >&2
    exit 1
}

# Shows a step, and tells the web interface how far an update is.
step() { # percent, text
    echo "== $2"
    [ -z "${PISCU_PROGRESS:-}" ] || echo "$1 $2" > "$PISCU_PROGRESS"
}

# Puts a part of our own at the end of config.txt, between its two marks. A Pi without a readable config.txt does not
# start, and the power can go at any moment: so it is only written when something changes, next to the old one, and the
# old one is replaced when the new one is on the SD card.
boot_part() { # first mark, last mark, lines
    local config=$BOOT/config.txt new=$WORK/config.txt
    [ -e "$config" ] || : > "$config"
    sed "/^$1\$/,/^$2\$/d" "$config" > "$new"
    [ -z "$(tail -c 1 "$new")" ] || echo >> "$new"
    printf '%s\n%s\n%s\n' "$1" "$3" "$2" >> "$new"
    # The same lines in another order is no change either: the parts change places at every installation.
    ! cmp -s <(sort "$new") <(sort "$config") || return 0
    cp "$new" "$config.new"
    sync
    mv -f "$config.new" "$config"
    sync
}

# The Pi 3, 4 and Zero 2 W read the scope with their audio port, set up by a
# device tree overlay at every start. The [pi3], [pi4] and [pi02] sections of
# config.txt leave the Pi 5 alone, so an image starts on any of them.
scope_overlay() { # source folder, pio|pcm|both
    [ "$2" != pio ] || return 0
    if [ ! -d "$BOOT/overlays" ]; then
        echo "No $BOOT/overlays: the scope of a Pi 3, 4 or Zero 2 W cannot be set up here."
        return 0
    fi
    dtc -q -@ -I dts -O dtb -o "$WORK/$OVERLAY.dtbo" "$1/deploy/$OVERLAY-overlay.dts"
    cmp -s "$WORK/$OVERLAY.dtbo" "$BOOT/overlays/$OVERLAY.dtbo" || install -m 644 "$WORK/$OVERLAY.dtbo" "$BOOT/overlays/"
    boot_part "# PiSCU-LAN: the scope through the audio port" "# PiSCU-LAN end" \
        "$(printf '[pi3]\ndtoverlay=%s\n[pi4]\ndtoverlay=%s\n[pi02]\ndtoverlay=%s\n[all]' "$OVERLAY" "$OVERLAY" "$OVERLAY")"
    # Now as well, so no restart is needed; a later start loads it from config.txt.
    if [ -z "$IMAGE" ] && [ "$2" = pcm ] && [ ! -e "/proc/asound/$CARD" ] && command -v dtoverlay >/dev/null; then
        dtoverlay -d "$BOOT/overlays" "$OVERLAY" 2>/dev/null || true
    fi
}

# The fan of the PiSCU-LAN HAT: hardware PWM at 25 kHz on GPIO 13 (pin 33). Known for the
# Pi 3, 4 and Zero 2 W; a Pi 5 switches the fan on and off until its PWM is tested.
fan_overlay() {
    [ -d "$BOOT/overlays" ] || return 0
    boot_part "# PiSCU-LAN: fan PWM on GPIO 13" "# PiSCU-LAN fan end" \
        "$(printf '[pi3]\n%s\n[pi4]\n%s\n[pi02]\n%s\n[all]' "dtoverlay=pwm,pin=13,func=4" "dtoverlay=pwm,pin=13,func=4" "dtoverlay=pwm,pin=13,func=4")"
}

# FT8 and FT4 (a trial), only on a Pi 4 or later: jt9 of WSJT-X and the libraries that Pi OS Lite lacks,
# unpacked in a folder of their own and not installed. To remove: rm -r /opt/piscu-lan/ft8
# An image is for any Pi, so it always has them; the program itself refuses FT8 on an older Pi.
ft8_decoder() { # model
    if [ -z "$IMAGE" ]; then
        [[ $1 =~ ^Raspberry\ Pi\ (Compute\ Module\ )?([0-9]+) ]] && [ "${BASH_REMATCH[2]}" -ge 4 ] || return 0
    fi
    [ ! -x "$APP/ft8/usr/bin/jt9" ] || return 0
    mkdir "$WORK/debs" "$WORK/ft8"
    if ! (cd "$WORK/debs" && apt-get download -q wsjtx libqt5core5t64 libgfortran5 libhamlib4t64); then
        echo "The FT8 decoder could not be downloaded; the rest works without it."
        return 0
    fi
    local deb
    for deb in "$WORK"/debs/*.deb; do dpkg-deb -x "$deb" "$WORK/ft8"; done
    if LD_LIBRARY_PATH=$(echo "$WORK"/ft8/usr/lib/*-linux-gnu) ldd "$WORK/ft8/usr/bin/jt9" | grep "not found"; then
        echo "The FT8 decoder lacks these libraries; the rest works without it."
        return 0
    fi
    rm -rf "$APP/ft8"
    cp -r "$WORK/ft8" "$APP/ft8"
}

# The names of the DXCC entities behind the decoded messages; without the list they are left out.
country_list() {
    [ ! -s "$APP/ft8/cty.dat" ] || [ ! -s "$APP/ft8/cty.csv" ] || return 0
    mkdir "$WORK/cty"
    if ! (cd "$WORK/cty" && apt-get download -q hamradio-files && dpkg-deb -x hamradio-files*.deb . &&
        install -d "$APP/ft8" && install -m 644 usr/share/hamradio-files/cty.{dat,csv} "$APP/ft8/"); then
        echo "The list of DXCC entities could not be downloaded; the rest works without it."
    fi
}

# The branch this Pi follows: PISCU_BRANCH, else the one it followed so far, else main.
follow_branch() {
    local b=${PISCU_BRANCH:-}
    [ -n "$b" ] || b=$(cat "$APP/BRANCH" 2>/dev/null || true)
    [[ $b =~ ^[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)*$ ]] || b=main
    echo "$b"
}

# The newest commit of a branch, from git's list of branches; empty if there is no such branch.
commit_of() { # list, branch
    local b=${2//./\\.}
    sed -nE "s|^[0-9a-f]{4}([0-9a-f]{40}) refs/heads/$b\$|\1|p" <<<"$1"
}

# Everything is in a function, so a download that breaks off runs nothing.
main() {
    [ "$(id -u)" -eq 0 ] || fail "Run as root (with sudo)"
    [ "$(dpkg --print-architecture)" = arm64 ] || fail "The 64-bit version of Raspberry Pi OS is needed"
    local model=unknown
    [ ! -r "$MODEL_FILE" ] || model=$(tr -d '\0' < "$MODEL_FILE")
    # How the Pi reads the scope: PIO on a Pi 5, the audio port on the others. An image is for any of them.
    local scope=both
    if [ -z "$IMAGE" ]; then
        case "$model" in
            "Raspberry Pi 5"* | "Raspberry Pi Compute Module 5"*) scope=pio ;;
            "Raspberry Pi 4"* | "Raspberry Pi 3"* | "Raspberry Pi Compute Module "[34]* | "Raspberry Pi Zero 2"*) scope=pcm ;;
            *) fail "PiSCU-LAN needs a Raspberry Pi 3, 4, 5 or Zero 2 W (this is: $model)" ;;
        esac
    fi

    step 5 "Packages"
    apt-get update -q
    DEBIAN_FRONTEND=noninteractive apt-get install -y -q \
        python3 python3-venv alsa-utils bluez rfkill iw nftables dnsmasq-base curl ca-certificates openssl gcc libc6-dev libpio-dev device-tree-compiler
    python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' ||
        fail "Python 3.11 or newer is needed (Raspberry Pi OS 12 or later)"

    WORK=$(mktemp -d)
    trap 'rm -rf "$WORK"' EXIT
    local src=$WORK/src commit=${PISCU_COMMIT:-checkout} branch refs
    branch=$(follow_branch)
    mkdir "$src"
    local here=${BASH_SOURCE[0]:-}
    if [ -n "$here" ] && [ -f "$(dirname "$here")/../pyproject.toml" ]; then
        # Build from a copy, so no root-owned build files end up in the checkout.
        here=$(cd "$(dirname "$here")/.." && pwd)
        cp -r "$here"/{pyproject.toml,README.md,LICENSE,src,native,deploy} "$src/"
    else
        step 35 "Download from GitHub"
        # As git asks it: GitHub's API only answers 60 times an hour for a whole home network.
        refs=$(curl -fsSL "https://github.com/$REPO/info/refs?service=git-upload-pack" | tr '\0' '\n')
        commit=$(commit_of "$refs" "$branch")
        if [ -z "$commit" ] && [ "$branch" != main ]; then
            echo "The branch $branch is no longer on GitHub: back to main"
            branch=main
            commit=$(commit_of "$refs" main)
        fi
        [[ $commit =~ ^[0-9a-f]{40}$ ]] || fail "GitHub gave no version"
        [ "$branch" = main ] || echo "Branch $branch, $commit"
        curl -fsSL "https://codeload.github.com/$REPO/tar.gz/$commit" |
            tar -xz -C "$src" --strip-components=1
    fi

    step 45 "Program"
    id -u piscu >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin piscu
    getent group bluetooth >/dev/null || groupadd --system bluetooth # the service needs it to exist
    [ -x "$APP/bin/python" ] || python3 -m venv "$APP"
    "$APP/bin/pip" install --quiet "$src"
    "$APP/bin/pip" install --quiet --force-reinstall --no-deps "$src"
    step 70 "Scope reader"
    gcc -O2 -Wall -I/usr/include/piolib -o "$WORK/piscu-acc-pio" "$src/native/piscu-acc-pio.c" -lpio
    install -m 755 "$WORK/piscu-acc-pio" "$APP/bin/"
    step 72 "Propagation"
    # Without fused sums: its numbers are those of VOACAP.
    gcc -O2 -ffp-contract=off -o "$WORK/piscu-voacap" "$src/native/piscu-voacap.c" -lm
    install -m 755 "$WORK/piscu-voacap" "$APP/bin/"
    install -m 644 "$src/native/piscu-voacap.bin" "$APP/bin/"
    scope_overlay "$src" "$scope"
    fan_overlay
    step 75 "FT8 decoder"
    ft8_decoder "$model"
    country_list
    install -m 755 "$src/deploy/install.sh" "$APP/install.sh"

    step 80 "Configuration"
    install -d -m 750 -o piscu -g piscu "$CONFIG_DIR"
    if [ ! -e "$CONFIG" ]; then
        local code
        code=$(python3 -c 'import secrets; print(f"{secrets.randbelow(10**6):06d}")')
        sed "s/@SETUP_CODE@/$code/" "$src/deploy/piscu-lan.toml" > "$WORK/config"
        # An image is the same for everybody, so it cannot have a secret code.
        [ -z "$IMAGE" ] || sed -i 's/^setup_code = .*/setup_minutes = 30/' "$WORK/config"
        install -m 600 -o piscu -g piscu "$WORK/config" "$CONFIG"
    elif ! grep -q '^https_port' "$CONFIG"; then
        # An update from before HTTPS: switch it on next to the web interface on port 80.
        sed -i '/^\[web\]/,/^\[/ s/^port = 80$/port = 80\nhttps_port = 443/' "$CONFIG"
    fi
    install -m 644 "$src/deploy/70-piscu-lan.rules" /etc/udev/rules.d/
    if [ -z "$IMAGE" ]; then
        udevadm control --reload
        udevadm trigger
        udevadm settle || true
    fi
    install -D -m 644 "$src/deploy/50-piscu-lan.rules" /etc/polkit-1/rules.d/50-piscu-lan.rules
    install -D -m 644 "$src/deploy/piscu-lan-wifi.conf" /etc/NetworkManager/conf.d/piscu-lan-wifi.conf
    # Not a link: NetworkManager only runs files that root owns.
    install -D -m 755 "$src/deploy/piscu-lan-hotspot.sh" /etc/NetworkManager/dispatcher.d/50-piscu-lan-hotspot
    install -D -m 755 "$src/deploy/piscu-lan-hotspot.sh" /etc/NetworkManager/dispatcher.d/pre-up.d/50-piscu-lan-hotspot
    if [ -z "$IMAGE" ]; then
        nmcli general reload conf 2>/dev/null || true
        # The setting counts from the next connection on; this does it now.
        local wifi
        for wifi in /sys/class/net/*/wireless; do
            [ ! -e "$wifi" ] || iw dev "$(basename "$(dirname "$wifi")")" set power_save off || true
        done
    fi
    install -m 644 "$src"/deploy/piscu-lan{.service,-update.service,-update.path,-country.service,-country.path} \
        "$src"/deploy/piscu-lan-{ssh,clock,bluetooth,hotspot,power}.{service,path} /etc/systemd/system/
    install -D -m 755 "$src/deploy/piscu-lan-ssh.sh" /usr/local/sbin/piscu-lan-ssh
    install -D -m 755 "$src/deploy/piscu-lan-clock.sh" /usr/local/sbin/piscu-lan-clock
    install -D -m 644 "$src/deploy/piscu-lan-watchdog.conf" /etc/systemd/system.conf.d/piscu-lan-watchdog.conf
    [ -n "$IMAGE" ] || systemctl daemon-reexec # reads the units and the watchdog setting
    systemctl enable --quiet piscu-lan piscu-lan-update.path piscu-lan-country.path piscu-lan-ssh.path \
        piscu-lan-clock.path piscu-lan-bluetooth.path piscu-lan-hotspot.path piscu-lan-power.path
    echo "$commit" > "$APP/COMMIT"
    echo "$branch" > "$APP/BRANCH"
    if [ -n "$IMAGE" ]; then
        echo "PiSCU-LAN is in the image."
        return
    fi
    step 90 "Restart"
    systemctl restart piscu-lan
    systemctl restart piscu-lan-update.path piscu-lan-country.path piscu-lan-ssh.path \
        piscu-lan-clock.path piscu-lan-bluetooth.path piscu-lan-hotspot.path piscu-lan-power.path

    echo
    if [ "$scope" = pio ] && [ ! -e /dev/pio0 ]; then
        echo "The scope cannot be read yet: /dev/pio0 is missing. Update the Pi and restart it:"
        echo "  sudo apt full-upgrade && sudo rpi-eeprom-update -a && sudo reboot"
        echo
    fi
    if [ "$scope" = pcm ] && [ ! -e "/proc/asound/$CARD" ]; then
        echo "The scope can be read after a restart of the Pi: sudo reboot"
        echo
    fi
    sleep 2
    systemctl is-active --quiet piscu-lan || fail "PiSCU-LAN does not start, see: journalctl -u piscu-lan"
    sync # all of it on the SD card, should the power go now
    step 100 "Finished"
    local code
    code=$(sed -n 's/^setup_code = "\(.*\)"$/\1/p' "$CONFIG")
    echo "PiSCU-LAN is installed. Open in a browser on your network:"
    echo
    echo "    http://$(hostname -I | cut -d' ' -f1)"
    [ -z "$code" ] || echo "    Setup code: $code"
    echo
}

main
