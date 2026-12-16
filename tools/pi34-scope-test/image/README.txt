PiSCU-LAN: scope test for a Raspberry Pi 3 or 4
================================================

An experiment, not PiSCU-LAN itself. This SD card tests whether a Raspberry
Pi 3, 4 or Zero 2 W can read the spectrum scope of an FTDX10 or FTDX101.

1. Switch off the radio and the Pi. Wire the ACC socket as described on
   https://github.com/PA5DJ/PiSCU-LAN/tree/main/tools/pi34-scope-test
   (Pi pins 12, 38 and 39; ACC pins 11 and 12 joined). ACC pin 8 carries
   13.8 V and destroys the Pi.
2. Switch the radio on. No USB cable, network, screen or keyboard needed.
3. Put this card in the Pi and switch it on. The first start takes a little
   longer, and the Pi may restart once by itself.
4. The green ACT light:
     slow double blink   testing (about a minute)
     on                  IT WORKS
     blinking evenly     it did not work
5. Switch the Pi off, put the card in a computer and open the folder
   pi34-scope-test on it (the drive called "bootfs"). LAST-RESULT.txt says what was found. Every start
   makes a new run-N folder with the recording (scope-*.raw) and, if frames
   were found, the waterfall picture scope.png.

Please send the whole run-N folder back, whatever the result.

To test again, switch the Pi off and on.
