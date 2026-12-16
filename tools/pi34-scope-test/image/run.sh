#!/bin/bash
# Started at every start of the test image: runs the scope test and keeps the
# results on the boot partition, which Windows and macOS can read too.
set -u
OUT=/boot/firmware/pi34-scope-test
HERE=/opt/pi34-scope-test

led=$(ls -d /sys/class/leds/ACT /sys/class/leds/led0 2>/dev/null | head -n 1)
set_led() { # heartbeat: busy, default-on: it works, timer: it does not
    [ -z "$led" ] || echo "$1" > "$led/trigger" 2>/dev/null || true
}

mkdir -p "$OUT"
n=1
while [ -e "$OUT/run-$n" ]; do n=$((n + 1)); done
run=$OUT/run-$n
mkdir "$run"

set_led heartbeat
sleep "${PI34_WAIT:-10}" # time to switch the radio on
python3 "$HERE/pi34_scope_test.py" --out "$run" > "$run/result.txt" 2>&1
code=$?
cp "$run/result.txt" "$OUT/LAST-RESULT.txt"
sync
if [ "$code" -eq 0 ]; then set_led default-on; else set_led timer; fi
exit 0
