# Test: can a Raspberry Pi 3 or 4 read the scope?

An experiment, not part of PiSCU-LAN. PiSCU-LAN itself needs a Raspberry Pi 5.

The Pi 3 and 4 lack the hardware with which the Pi 5 reads the scope of an FTDX10 or FTDX101. Their digital
audio port (PCM/I²S) may do it too: it can follow a clock from outside. This program tests that. It has not
been tried on a real Pi yet.

## Wiring

**Switch off the radio and the Pi first.** ACC pin 8 carries 13.8 V and destroys the Pi.

| Radio, ACC pin | Pi pin | |
|---|---|---|
| 5 CLOCK | **12** (GPIO 18) | through 470 Ω |
| 4 DATA 2 | **38** (GPIO 20) | through 470 Ω |
| 2 GND | **39** (GND) | |
| 11 and 12 | not to the Pi | joined with a plain wire |

These are **not** the pins that the Pi 5 uses. Leave ACC pin 6 (CS) open. Connect nothing to Pi pins 35 and 40:
the audio port drives them during the test. Remove any audio HAT.

The USB cable to the radio is not needed for this test.

## Running it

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
