#!/bin/bash
# Makes an SD card image: Raspberry Pi OS Lite (64-bit) with PiSCU-LAN installed.
# Runs on a 64-bit ARM Linux computer, as root; see .github/workflows/image.yml.
#
#   sudo deploy/image.sh piscu-lan.img            make the image
#   sudo deploy/image.sh --test piscu-lan.img     start a copy of it in a container
set -euo pipefail

SOURCE=https://downloads.raspberrypi.com/raspios_lite_arm64_latest
EXTRA=1200M # room for the packages; the first start uses the whole SD card
HERE=$(cd "$(dirname "$0")/.." && pwd)
WORK=$(mktemp -d)
ROOT=$WORK/root
LOOP=

refuse() { # fails if the command succeeds ("! command" does not stop a script)
    if "$@"; then
        echo "should have failed: $*" >&2
        exit 1
    fi
}

cleanup() {
    [ -z "${MACHINE:-}" ] || machinectl terminate "$MACHINE" 2>/dev/null || true
    sleep 1
    umount -R "$ROOT" 2>/dev/null || true
    [ -z "$LOOP" ] || losetup -d "$LOOP" 2>/dev/null || true
    rm -rf "$WORK/download" "$WORK/copy.img"
}
trap cleanup EXIT

attach() { # image
    LOOP=$(losetup --find --show --partscan "$1")
    udevadm settle
    mkdir -p "$ROOT"
}

mount_all() {
    mount -o discard "${LOOP}p2" "$ROOT"
    mount "${LOOP}p1" "$ROOT/boot/firmware"
}

build() {
    local image=$1 url name
    mkdir "$WORK/download"
    url=$(curl -fsSIL -o /dev/null -w '%{url_effective}' "$SOURCE")
    name=$(basename "$url")
    echo "== $name"
    curl -fsSL -o "$WORK/download/$name" "$url"
    curl -fsSL -o "$WORK/download/$name.sha256" "$url.sha256"
    (cd "$WORK/download" && sha256sum -c "$name.sha256")
    xz -dc "$WORK/download/$name" > "$image"
    rm -r "$WORK/download"

    echo "== More room"
    truncate -s "+$EXTRA" "$image"
    parted -s "$image" resizepart 2 100%
    attach "$image"
    e2fsck -fp "${LOOP}p2" || [ $? -le 1 ]
    resize2fs "${LOOP}p2"
    mount_all

    echo "== Install"
    mount --bind /dev "$ROOT/dev"
    mount -t devpts devpts "$ROOT/dev/pts"
    mount -t proc proc "$ROOT/proc"
    mount -t sysfs -o ro sysfs "$ROOT/sys"
    mount -t tmpfs tmpfs "$ROOT/run"
    mount -t tmpfs tmpfs "$ROOT/tmp"
    # The network of this computer, only while installing.
    local resolv=$ROOT/etc/resolv.conf
    [ ! -e "$resolv" ] && [ ! -L "$resolv" ] || mv "$resolv" "$resolv.image"
    cp -L /etc/resolv.conf "$resolv"
    mkdir "$ROOT/tmp/src"
    cp -r "$HERE"/{pyproject.toml,README.md,LICENSE,src,native,deploy} "$ROOT/tmp/src/"
    chroot "$ROOT" /usr/bin/env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin HOME=/root LC_ALL=C.UTF-8 \
        PISCU_IMAGE=1 PISCU_COMMIT="${PISCU_COMMIT:-checkout}" PISCU_BRANCH="${PISCU_BRANCH:-main}" \
        bash /tmp/src/deploy/install.sh
    chroot "$ROOT" apt-get clean
    rm -rf "$ROOT"/var/lib/apt/lists/* "$resolv"
    [ ! -e "$resolv.image" ] && [ ! -L "$resolv.image" ] || mv "$resolv.image" "$resolv"

    echo "== Name on the network: piscu-lan.local"
    sed -i "s/\b$(cat "$ROOT/etc/hostname")\b/piscu-lan/g" "$ROOT/etc/hosts"
    echo piscu-lan > "$ROOT/etc/hostname"

    echo "== The kernel and fstab find the partitions"
    grep -o "root=PARTUUID=$(blkid -p -s PART_ENTRY_UUID -o value "${LOOP}p2") " "$ROOT/boot/firmware/cmdline.txt"
    local part
    for part in 1 2; do
        grep "^PARTUUID=$(blkid -p -s PART_ENTRY_UUID -o value "${LOOP}p$part") " "$ROOT/etc/fstab"
    done

    echo "== Nothing that must differ per Pi"
    [ -z "$(compgen -G "$ROOT/etc/ssh/ssh_host_*_key")" ]
    refuse grep -q setup_code "$ROOT/etc/piscu-lan/piscu-lan.toml"
    refuse grep -Eq '^[0-9a-f]{32}$' "$ROOT/etc/machine-id"
    df -h "$ROOT"
    fstrim "$ROOT" # so the image compresses well
    umount -R "$ROOT"
    losetup -d "$LOOP"
    LOOP=
}

# Starts the image's own systemd with everything but the kernel and the hardware.
try() {
    cp --sparse=always "$1" "$WORK/copy.img"
    attach "$WORK/copy.img"
    mount_all
    : > "$ROOT/etc/fstab" # the partitions are mounted already
    MACHINE=piscu-test
    # With a console where nobody types: questions at the first start must not stop PiSCU-LAN.
    sleep infinity | script -qfc "systemd-nspawn --quiet --boot --machine=$MACHINE --directory=$ROOT \
        --network-veth --console=interactive" "$WORK/console.log" > /dev/null &
    local i pid answer
    for i in $(seq 60); do
        sleep 2
        pid=$(machinectl show "$MACHINE" -p Leader --value 2>/dev/null) || continue
        [ -n "$pid" ] && pi curl -fsS http://127.0.0.1/api/state > /dev/null 2>&1 && break
    done

    echo "== Started"
    pi systemctl is-system-running || true
    pi systemctl --failed --no-pager || true
    pi systemctl list-jobs --no-pager
    pi journalctl -b -u systemd-firstboot -u userconfig --no-pager || true
    pi systemctl cat userconfig systemd-firstboot --no-pager || true
    cat "$ROOT/boot/firmware/cmdline.txt"
    echo "== PiSCU-LAN waits for"
    pi systemctl list-dependencies --after piscu-lan --no-pager --plain | sort -u
    echo "== Console"
    tail -n 20 "$WORK/console.log" | tr -d '\r'
    pi journalctl -u piscu-lan --no-pager | tail -20
    [ "$(pi hostname)" = piscu-lan ]
    for i in piscu-lan piscu-lan-update.path piscu-lan-country.path piscu-lan-hotspot.path avahi-daemon NetworkManager; do
        echo "$i: $(pi systemctl is-active "$i")"
        pi systemctl is-active --quiet "$i"
    done
    pi test -x /opt/piscu-lan/bin/piscu-acc-pio
    pi test -x /opt/piscu-lan/bin/piscu-voacap
    pi ldd /opt/piscu-lan/bin/piscu-acc-pio
    pi test -e /usr/share/zoneinfo/iso3166.tab
    echo "== FT8 decoder"
    pi test -x /opt/piscu-lan/ft8/usr/bin/jt9
    pi test -s /opt/piscu-lan/ft8/cty.dat
    pi test -s /opt/piscu-lan/ft8/cty.csv
    for i in jt9 ft8code ft4code; do
        refuse pi sh -c "LD_LIBRARY_PATH=\$(echo /opt/piscu-lan/ft8/usr/lib/*-linux-gnu) ldd /opt/piscu-lan/ft8/usr/bin/$i | grep 'not found'"
    done

    pi /opt/piscu-lan/bin/python -c 'from piscu_lan.bluetooth import BluetoothSerial; from dbus_fast.aio import MessageBus'
    pi test -x /usr/bin/bluetoothctl

    echo "== Wizard without a code"
    answer=$(pi curl -fsS http://127.0.0.1/api/state)
    echo "$answer"
    grep -q '"new": true' <<< "$answer"
    grep -q '"setup": "open"' <<< "$answer"
    post login '{}'
    post settings '{"model": "FTDX10", "port": "simulate", "username": "oper", "password": "only-a-test"}'
    pi /opt/piscu-lan/bin/piscu-client 127.0.0.1 "ID;" --user oper --password only-a-test | grep 'ID0761;'
    refuse pi grep -q setup_minutes /etc/piscu-lan/piscu-lan.toml
    post logout '{}'
    refuse post login '{}' # only until there is a login

    echo "== Wi-Fi settings with this system's NetworkManager"
    post login '{"username": "oper", "password": "only-a-test"}'
    post wifi/add '{"ssid": "Test: net", "password": "only-a-test", "method": "auto"}'
    post wifi/add '{"ssid": "Fixed", "password": "only-a-test", "method": "manual", "address": "192.168.0.100", "netmask": "255.255.255.0", "gateway": "192.168.0.1"}'
    pi curl -fsS -b /tmp/jar http://127.0.0.1/api/network > "$WORK/net.json"
    cat "$WORK/net.json"
    python3 - "$WORK/net.json" <<'EOF'
import json, sys
net = json.load(open(sys.argv[1]))
assert [(w["ssid"], w["method"], w["address"]) for w in net["wifi"]] == [
    ("Test: net", "auto", ""), ("Fixed", "manual", "192.168.0.100")]
assert net["hotspot"]["on"] and not net["hotspot"]["active"]  # no Wi-Fi in this container
assert net["hostname"] == "piscu-lan" and ["NL", "Netherlands"] in net["countries"]
EOF
    echo
    echo "The image works."
}

pi() { # a command inside the started image
    nsenter --target "$(machinectl show "$MACHINE" -p Leader --value)" --all -- "$@"
}

post() {
    pi curl -fsS -b /tmp/jar -c /tmp/jar -H 'Content-Type: application/json' -d "$2" "http://127.0.0.1/api/$1"
}

[ "$(id -u)" -eq 0 ] || { echo "Run as root" >&2; exit 1; }
case "$#:${1:-}" in
    2:--test) try "$2" ;;
    1:[!-]*) build "$1" ;;
    *) sed -n '2,6p' "$0" >&2; exit 2 ;;
esac
