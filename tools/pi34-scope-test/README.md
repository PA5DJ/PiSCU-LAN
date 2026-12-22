# Test: can a Raspberry Pi 3 or 4 read the scope?

An experiment, not part of PiSCU-LAN itself. Since it worked, PiSCU-LAN reads the scope of a Pi 3, 4 or
Zero 2 W in the same way (`src/piscu_lan/scope/acc_pcm.py`); this test stays to check a Pi and its wiring
without installing anything.

The Pi 3 and 4 lack the hardware with which the Pi 5 reads the scope of an FTDX10 or FTDX101. Their digital
audio port (PCM/I²S) may do it too: it can follow a clock from outside. This program tests that.

**Tested:** with an FTDX10, through the test image, it worked on the first try on both a Raspberry Pi 3
Model B Plus (Rev 1.3) and a Raspberry Pi 4 Model B (Rev 1.1). Both times: data on the falling clock edge,
499 good frames in 20 seconds at 25.0 frames per second, none lost, and the right frequency read from the
frames. The waterfall shows real signals. The Zero 2 W was not tried with this program;
PiSCU-LAN itself works on it.

## Wiring

**Switch off the radio and the Pi first.** ACC pin 8 carries 13.8 V and destroys the Pi.

| Radio, ACC pin | Pi pin | |
|---|---|---|
| 5 CLOCK | **12** (GPIO 18) | through 470 Ω |
| 4 DATA 2 | **38** (GPIO 20) | through 470 Ω |
| 2 GND | **14** (GND) | any GND pin works; 14 is beside the clock |
| 11 and 12 | not to the Pi | joined with a plain wire |

PiSCU-LAN uses these pins on every Pi, the Pi 5 too. Leave ACC pin 6 (CS) open. Connect nothing to Pi pins 35 and 40:
the audio port drives them during the test. Remove any audio HAT.

The USB cable to the radio is not needed for this test.

## With the test image

The easiest way. The image is Raspberry Pi OS Lite (64-bit) with only this test on it; it is made by the
workflow "Pi 3/4 scope test image" ([image/make.sh](image/make.sh)).

1. Flash `pi34-scope-test-….img.xz` to an SD card, for example with Raspberry Pi Imager, without its
   OS customisation.
2. Wire the radio as above and switch it on. No USB cable, network, screen or keyboard is needed.
3. Start the Pi. The green ACT light: a slow double blink while testing (about a minute), on when IT WORKS,
   blinking evenly when it did not.
4. Put the SD card in a computer. On the drive `bootfs`, the folder `pi34-scope-test` has
   `LAST-RESULT.txt` and a folder `run-N` for every start, with the recordings and `scope.png`.

Every start tests again. `PI34-SCOPE-TEST.txt` on the card says the same.

## Running it yourself

On a Raspberry Pi 3, 4 or Zero 2 W with Raspberry Pi OS (64-bit), with this folder on the Pi and the radio
switched on:

```sh
sudo python3 pi34_scope_test.py
```

It records for 20 seconds and says what it found. If needed it tries the other clock edge as well. Nothing
is installed, and the setting of the audio port is gone afterwards.

| Result | Meaning |
|---|---|
| IT WORKS | Compare the frequency with the radio, and look at `scope.png` |
| ALMOST | Frames come in, but too many are lost |
| NO CLOCK | Wiring, radio off, no link between ACC pins 11 and 12, or the method does not work |
| CLOCK, BUT NO DATA | The wire to Pi pin 38 |
| DATA, BUT NO FRAMES | Wiring, or the audio port cannot follow the radio's clock, which pauses after every 8 pulses |

Keep `scope-falling.raw` and `scope-rising.raw`: they show what went wrong, also on another computer:

```sh
python3 pi34_scope_test.py --file scope-falling.raw
```
