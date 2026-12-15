# Test data

Excerpts of real captures from the
[Yaesu_ACC_Spectrum](https://github.com/mm5agm/Yaesu_ACC_Spectrum) project
(GPL-3.0, the same licence as this project). Thanks to its author and to
Eugene YO9VA, who took the FTDX10 captures.

| File | Source | What |
|---|---|---|
| `ftdx10-ton-1k-excerpt.bin` | `captures/ftdx10/ftdx10-ton-1k.bin`, the first 4 packets | The USB stream of the ESP32 board the capture was made with: frame, status text, frame, frame. FTDX10, an AM carrier on 864 kHz, VFO 863.000 USB, firmware 2.0.1, SPI mode 2 |
| `ftdx101-frame.bin` | `captures/acc-20261111-113822-mode2.bin`, the first 4096-byte frame, header removed | One FTdx101MP frame, SPI mode 2 |
