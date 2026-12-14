# Yaesu-Lan

Een open vervanger voor de Yaesu **SCU-LAN10** netwerkinterface, gebouwd op een Raspberry Pi.

De Pi wordt met één USB-kabel op de radio aangesloten (FTDX10, FTDX101D/MP of FT-710) en spreekt
op het netwerk hetzelfde UDP-protocol als de echte SCU-LAN10. Zo werken de bestaande Yaesu
remote-software en FT-Control zonder aanpassingen, met CAT, RX/TX-audio en de spectrumscope.

Status: ontwerpfase. Zie [docs/ONTWERP.md](docs/ONTWERP.md) voor de werking van de SCU-LAN10,
de hardware, de software-architectuur, de fasering en de open vragen.

## In het kort

- **Hardware:** Raspberry Pi 4/5, USB-kabel naar de radio, 13,8 → 5 V voeding. Optioneel een
  ESP32 als helper (power-on via ACC, PTT-watchdog, display).
- **Scope:** komt digitaal uit de radio via een FTDI FT4222 (USB-SPI), alleen zichtbaar als
  menu *SCU-LAN10 = ON*. De Pi leest die zelf uit.
- **Software:** Python/asyncio daemon met vier UDP-kanalen (CTRL, CAT, AUDIO, SCOPE), webinterface
  en optioneel `rigctld`.

## Veiligheid

Het SCU-LAN10-protocol heeft geen echte versleuteling. Zet het niet open op internet; gebruik een
VPN (bijvoorbeeld WireGuard op de Pi).

## Disclaimer

Niet verbonden aan Yaesu Musen. "Yaesu", "SCU-LAN10", "FTDX10", "FTDX101" en "FT-710" zijn merken
van hun eigenaars en worden alleen beschrijvend gebruikt. Dit project bevat geen Yaesu-firmware of
-software.

## Licentie

GPL-3.0, zie [LICENSE](LICENSE).
