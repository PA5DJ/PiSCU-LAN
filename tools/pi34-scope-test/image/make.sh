#!/bin/bash
# Makes the SD card image for the Pi 3/4 scope test: Raspberry Pi OS Lite
# (64-bit) that runs pi34_scope_test.py at every start. Not PiSCU-LAN itself.
# Runs on a 64-bit ARM Linux computer, as root; see .github/workflows/pi34-test-image.yml.
#
#   sudo tools/pi34-scope-test/image/make.sh pi34-test.img          make the image
#   sudo tools/pi34-scope-test/image/make.sh --test pi34-test.img   start a copy in a container
set -euo pipefail

SOURCE=https://downloads.raspberrypi.com/raspios_lite_arm64_latest
EXTRA=300M # room for the packages
HERE=$(cd "$(dirname "$0")" && pwd)
WORK=$(mktemp -d)
ROOT=$WORK/root
LOOP=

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
    local resolv=$ROOT/etc/resolv.conf
    [ ! -e "$resolv" ] && [ ! -L "$resolv" ] || mv "$resolv" "$resolv.image"
    cp -L /etc/resolv.conf "$resolv"
    chroot "$ROOT" /usr/bin/env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin HOME=/root LC_ALL=C.UTF-8 \
        DEBIAN_FRONTEND=noninteractive sh -c \
        'apt-get update -q && apt-get install -y -q --no-install-recommends device-tree-compiler alsa-utils raspi-utils python3 && apt-get clean'
    rm -rf "$ROOT"/var/lib/apt/lists/* "$resolv"
    [ ! -e "$resolv.image" ] && [ ! -L "$resolv.image" ] || mv "$resolv.image" "$resolv"
    for tool in dtc dtoverlay arecord python3; do
        chroot "$ROOT" sh -c "command -v $tool"
    done

    install -D -m 755 "$HERE/../pi34_scope_test.py" "$ROOT/opt/pi34-scope-test/pi34_scope_test.py"
    install -m 755 "$HERE/run.sh" "$ROOT/opt/pi34-scope-test/run.sh"
    install -m 644 "$HERE/pi34-scope-test.service" "$ROOT/etc/systemd/system/"
    chroot "$ROOT" systemctl enable pi34-scope-test.service
    sed 's/$/\r/' "$HERE/README.txt" > "$ROOT/boot/firmware/PI34-SCOPE-TEST.txt" # Windows line ends

    echo "== Name on the network: pi34-test.local"
    sed -i "s/\b$(cat "$ROOT/etc/hostname")\b/pi34-test/g" "$ROOT/etc/hosts"
    echo pi34-test > "$ROOT/etc/hostname"

    df -h "$ROOT"
    fstrim "$ROOT" # so the image compresses well
    umount -R "$ROOT"
    losetup -d "$LOOP"
    LOOP=
}

# Starts the image's own systemd in a container: no Raspberry Pi there, so the
# test must stop at once and still leave its result on the boot partition.
try() {
    cp --sparse=always "$1" "$WORK/copy.img"
    attach "$WORK/copy.img"
    mount_all
    : > "$ROOT/etc/fstab" # the partitions are mounted already
    mkdir -p "$ROOT/etc/systemd/system/pi34-scope-test.service.d"
    printf '[Service]\nEnvironment=PI34_WAIT=1\n' > "$ROOT/etc/systemd/system/pi34-scope-test.service.d/test.conf"
    MACHINE=pi34-test
    sleep infinity | script -qfc "systemd-nspawn --quiet --boot --machine=$MACHINE --directory=$ROOT \
        --console=interactive" "$WORK/console.log" > /dev/null &
    local i result=$ROOT/boot/firmware/pi34-scope-test/LAST-RESULT.txt
    for i in $(seq 60); do
        sleep 2
        [ -e "$result" ] && break
    done
    echo "== Result"
    cat "$result"
    grep -q "^Stopped: this " "$result" # not a Raspberry Pi 3 or 4
    [ -d "$ROOT/boot/firmware/pi34-scope-test/run-1" ]
    [ -e "$ROOT/boot/firmware/PI34-SCOPE-TEST.txt" ]
    echo
    echo "The image works."
}

[ "$(id -u)" -eq 0 ] || { echo "Run as root" >&2; exit 1; }
case "$#:${1:-}" in
    2:--test) try "$2" ;;
    1:[!-]*) build "$1" ;;
    *) sed -n '2,8p' "$0" >&2; exit 2 ;;
esac
