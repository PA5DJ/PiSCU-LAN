# Yaesu-Lan: ontwerp van een open SCU-LAN10-vervanger

Status: concept, december 2026.

## 1. Doel

Een Raspberry Pi die zich op het netwerk precies zo gedraagt als een Yaesu SCU-LAN10, zodat de
bestaande clients ongewijzigd werken:

- Yaesu **SCU-LAN10 Network Remote Control Software** (Windows)
- **FT-Control** en andere clients van het open SCU-LAN10-protocol (zie bronnen)

Ondersteunde radio's (doel): FTDX10, FTDX101D/MP, FT-710.

Daarbovenop, omdat het toch een Linux-computer is:

- een eigen webinterface (instellingen, status, eenvoudige scope in de browser)
- optioneel hamlib `rigctld` of een virtuele COM-poort voor logprogramma's, zodat de enige USB-poort
  van de radio niet "bezet" is door de SCU-LAN10

Niet-doelen voor versie 1: CW-keying op afstand (de echte SCU-LAN10 kan dat ook niet), IPv6,
de Yaesu Setting Tool nabootsen (instellingen gaan via de webinterface).

## 2. Hoe de echte SCU-LAN10 werkt

De SCU-LAN10 is in feite een kleine USB-host met een netwerkpoort:

```
 Radio (FTDX10 / FTDX101 / FT-710)                 SCU-LAN10                    PC
 ┌───────────────────────────────┐   USB A-B   ┌─────────────┐   UDP 50000-3  ┌──────────────┐
 │ CP2105 dual UART  → CAT       │────────────►│ USB-host    │◄──────────────►│ Yaesu remote │
 │ C-Media codec     → RX/TX-audio│            │ + protocol  │   (Ethernet)   │ software     │
 │ FT4222H (SPI)     → scope-data │            │             │                └──────────────┘
 │ ACC (13-p DIN)    ─────────────┼───────────►│ voeding/aan │
 └───────────────────────────────┘             └─────────────┘
```

Belangrijke feiten (bronnen onderaan):

| Onderdeel | Gegevens |
|---|---|
| CAT | CP2105, "Enhanced COM Port", 38400 Bd 8N1 (de handleiding noemt zowel 38400 als 115200: nameten) |
| Audio | USB-audiocodec in de radio. Menu: MOD SOURCE = REAR/USB, VOX SELECT = DATA/USB |
| Scope | FTDI **FT4222H** USB-naar-SPI in de radio, VID:PID `0403:601c`. Verschijnt alleen als menu **SCU-LAN10 = ON** (FT-710: EX030126) |
| Scope-frame (USB) | 4096 bytes per frame, ~30 fps, SPI-mode 3, ~375 kHz. Waarden geïnverteerd. Indeling nog niet eenduidig (850 bins per ontvanger volgens één bron) |
| ACC-kabel | 13-polige DIN. De SCU-LAN10 start zodra de radio hoofdspanning krijgt, dus waarschijnlijk 13,8 V via ACC. Bij de FT-710 is een externe voeding (E-DC-6) nodig. Functie van de overige pinnen: **onbekend** |
| Netwerk | Fabrieks-IP 192.168.49.1, gebruiker/wachtwoord `defaultuser`, UDP 50000–50003 (instelbaar 49990–50009) |
| Aanzetten op afstand | De software zet een uitgeschakelde radio automatisch aan. Of dat via CAT (`PS1;`) of via een ACC-pin gaat: **onbekend** |

### Conclusie voor de scope

De scope-data komt **digitaal via USB** (FT4222) uit de radio, niet als analoog signaal. Een
Raspberry Pi kan die als USB-host gewoon zelf uitlezen met FTDI's `libft4222` (er zijn ARM-builds).
Een ESP32 is daarvoor dus niet nodig; zie paragraaf 5 voor waar een ESP32 wél nuttig is.

## 3. Het netwerkprotocol (samenvatting)

Gebaseerd op de reverse-engineered specificatie `sculan10-protocol` (MIT-licentie, verenigbaar met
GPL-3.0 van deze repo). Alles via UDP, geen TCP.

| Poort | Kanaal | Kanaal-ID | Inhoud |
|---|---|---|---|
| 50000 | CTRL | 0xFC | inloggen, setup, keepalives |
| 50001 | CAT | 0xFD | Yaesu CAT-tekst (`FA;` → `FA007074000;`), plus ongevraagde meters `RM1…RM6` |
| 50002 | AUDIO | 0xFE | RX: 16 kHz, 16-bit, stereo PCM, 10 ms per pakket (~100/s). TX: formaat nog onbekend |
| 50003 | SCOPE | 0xFA | 4096 bytes per pakket, ~25/s, één sweep-lijn per pakket |

Framing: `5A 5A` + lengte (LE) + `00 01` + 8-byte header (XOR met een sleutel per pakket) + body
(XOR met sleutel en een vaste tabel). Dit is verhulling, geen versleuteling: geen echte beveiliging.

Sessie: 5 keepalives → auth (gebruiker/wachtwoord, 33 bytes elk) → antwoord met sessie-ID →
setup per kanaal → keepalives elke seconde. Stoppen de keepalives, dan is de sessie weg.

Wat de emulator als **server** moet doen, is het spiegelbeeld van wat de bestaande clients doen. De
lastige punten zijn de waarden die de spec nog niet verklaart (zie paragraaf 8).

## 4. Hardware

### Basisvariant (aanbevolen): alleen Raspberry Pi

| Onderdeel | Keuze | Opmerking |
|---|---|---|
| Computer | Raspberry Pi 4 (2 GB) of Pi 5 | Pi 3B+ kan waarschijnlijk ook; USB en Ethernet delen daar wel één bus |
| Netwerk | Ingebouwde Ethernet | Geen wifi voor de audio |
| Radio | USB A-B kabel naar de radio | Levert CAT, audio en scope |
| Voeding | 13,8 V → 5 V/3 A step-down (bijv. 5 V 5 A buck) | Liefst gezekerd, met ferriet. Pi 5: 5 V 5 A |
| Opslag | SD-kaart met read-only root (overlayfs) | Overleeft stroom eraf |
| Behuizing | Metaal, geaard | RF in de shack |

### Uitbreiding: aan/uit en veiligheid via ACC (fase 4)

Een klein printje op de GPIO-header:

- optocoupler of MOSFET naar de ACC-/power-on-lijn (pas nadat de pinout is gemeten)
- spanningsdeler (13,8 V → 3,3 V) om te zien of de radio spanning heeft
- hardware-watchdog op PTT: valt de Pi stil, dan gaat de zender na x seconden uit

### Variant met ESP32

Zie paragraaf 5. Alleen bouwen als fase 1 laat zien dat de Pi de FT4222 niet betrouwbaar kan
uitlezen, of als je de genoemde extra functies wilt.

## 5. De rol van een ESP32: eerlijke afweging

Je idee was een ESP32 voor het scope-signaal. Omdat de scope al digitaal over USB uit de radio komt,
zijn er drie opties:

| Optie | Wat de ESP32 doet | Voor | Tegen |
|---|---|---|---|
| A. Geen ESP32 | Pi leest FT4222 via `libft4222` | Eenvoudigst, één apparaat, één kabel naar de radio | `libft4222` is closed source (wel gratis, ook voor ARM) |
| B. ESP32-S3 als scope-lezer | USB-host naar de FT4222, stuurt frames via SPI/UART/UDP door naar de Pi | Ontlast de Pi, geen FTDI-bibliotheek op de Pi | Radio heeft maar één USB-poort met een interne hub: de Pi en de ESP32 kunnen niet allebei aan dezelfde USB-kabel. Je moet zelf een FT4222-driver voor ESP-IDF USB-host schrijven |
| C. ESP32 als helper | GPIO-werk: power-on via ACC, PTT-watchdog, statusleds, klein display met scope-preview (data van de Pi via UDP) | Nuttig, onafhankelijk van de Pi en blijft werken als Linux hangt | Extra firmware om te onderhouden |

**Advies:** begin met A. Ontwerp de scope-module met een vaste interface (`ScopeSource` die
4096-byte frames levert), zodat later een ESP32-bron (B) of een testbestand ingeplugd kan worden
zonder de rest te veranderen. C is een leuke uitbreiding voor fase 4.

## 6. Software-architectuur (op de Pi)

Taal: Python 3.11+ met `asyncio`. De datastromen zijn klein (audio ~64 kB/s, scope ~100 kB/s),
dat kan Python op een Pi 4 makkelijk aan. Mocht latency een probleem zijn, dan kan het audiopad
later naar Rust/C.

```mermaid
flowchart LR
  subgraph Radio
    CP[CP2105 CAT]
    AC[USB-audiocodec]
    FT[FT4222 scope]
  end
  subgraph Pi["Raspberry Pi: yaesulan-daemon"]
    CATB[cat_bridge<br/>seriële poort, queue, polling]
    AUD[audio_bridge<br/>ALSA 48k ↔ 16k, jitterbuffer]
    SCO[scope_source<br/>libft4222 → frames]
    PROT[sculan_server<br/>UDP 50000-50003, sessies]
    WEB[web UI + config]
    RIG[rigctld / virtuele COM<br/>optioneel]
    SAFE[safety<br/>PTT-timeout, sessie-verlies → RX]
  end
  CP <--> CATB
  AC <--> AUD
  FT --> SCO
  CATB <--> PROT
  AUD <--> PROT
  SCO --> PROT
  CATB <--> RIG
  PROT --> SAFE --> CATB
  WEB --- PROT
  PROT <-->|UDP| PC[Yaesu remote software / FT-Control]
```

Modules:

| Module | Taak |
|---|---|
| `protocol/` | Framing, XOR-header en body, encode/decode. Puur, zonder I/O, volledig met unittests op opgenomen pakketten |
| `sculan_server` | Vier UDP-sockets, handshake, sessiebeheer (één client tegelijk), keepalive-timeouts |
| `cat_bridge` | Seriële poort naar de radio. Eén wachtrij, zodat netwerk-client, polling en rigctld elkaar niet storen. Stuurt `RM`-meterwaarden periodiek door |
| `audio_bridge` | ALSA-capture van de radiocodec → resample naar 16 kHz → pakketten van 10 ms. TX: omgekeerd, met jitterbuffer |
| `scope_source` | FT4222 uitlezen, frames omzetten naar het netwerkformaat (4096 bytes, ~25/s) |
| `safety` | PTT uit bij sessieverlies, maximale zendtijd, PTT uit bij opstarten |
| `web` | Status, IP/poort/account-instellingen, logbestanden, live scope in de browser |
| `tools/` | Pakket-sniffer/decoder voor Wireshark-captures, scope-frame dumper |

Configuratie in één bestand (`/etc/yaesulan.toml`): radiotype, seriële poort, audio-apparaat,
UDP-basispoort, accounts (wachtwoord gehasht opslaan, ook al gaat het over de lijn bijna leesbaar).

## 7. Fasering

| Fase | Doel | Klaar wanneer |
|---|---|---|
| 0. Onderzoek | Radio aan de Pi, `lsusb`, menu SCU-LAN10 = ON. Zien de FTDX10/FTDX101 er een FT4222 bij? Captures maken van een echte SCU-LAN10 (als die er is of te lenen valt) | `0403:601c` gezien en ruwe scope-frames opgeslagen |
| 1. Protocolbibliotheek | `protocol/` met tests tegen voorbeeldpakketten uit de spec | Decode/encode klopt op alle voorbeelden |
| 2. CAT over LAN | Server met login + CAT-kanaal. FT-Control/Yaesu-software kan inloggen en frequentie/mode bedienen | Frequentie verandert vanaf de PC |
| 3. RX-audio en scope | Audio- en scopekanaal | Ontvangst hoorbaar, scope zichtbaar in de Yaesu-software |
| 4. TX-audio en veiligheid | TX-pakketformaat vaststellen, PTT-watchdog, ACC-power-on (eventueel ESP32 helper) | Veilig zenden op afstand, radio aan/uit op afstand |
| 5. Afwerking | Web UI, rigctld, read-only image, installatiescript, documentatie | Image flashen en het werkt |

## 8. Open vragen en risico's

1. **Ondersteunt de FTDX10/FTDX101 de USB-scope (FT4222) op dezelfde manier als de FT-710?**
   Waarschijnlijk wel (de SCU-LAN10 heeft geen ander kanaal voor scope-data), maar niet bevestigd.
   Dit is de eerste go/no-go-test.
2. **Omrekening USB-scopeframe → netwerk-scopeframe.** Beide zijn 4096 bytes en geïnverteerd,
   maar de indeling (850 bins, markers, metadata) verschilt per bron. Zonder capture van een echte
   SCU-LAN10 moet je dit puzzelen tot de Yaesu-software een kloppende scope toont.
3. **Onverklaarde bytes in de handshake** (`01 25 01 3F 51` in het auth-antwoord; FTDX10 gaf
   `…EA`; `51 C3 96` in de vervolgstap). Een server moet deze terugsturen; voorlopig de
   waargenomen waarden per radiotype hardcoden.
4. **TX-audio**: het formaat (668-byte body) is nog niet beschreven. Capture nodig met PTT actief.
5. **ACC-pinout en power-on**: doormeten met een multimeter terwijl een echte SCU-LAN10 is
   aangesloten, of de CAT-weg proberen (`PS1;` met een wake-byte ervoor).
6. **Latency**: de Yaesu-software gebruikt 200 ms send- en 100 ms receive-buffers. Jitter van de
   Pi-kant moet daarbinnen blijven: USB-audio en netwerk op een vaste CPU-core zetten.
7. **Beveiliging**: het protocol heeft geen echte versleuteling. Advies in de README: alleen via
   VPN (WireGuard op de Pi) naar buiten, niet als open poort op internet.
8. **Juridisch**: geen Yaesu-firmware of -software meeleveren; alleen interoperabiliteit.
   Merknamen alleen beschrijvend gebruiken.
9. **Wettelijk**: zenden op afstand valt onder de regels voor je vergunning (in NL: Agentschap
   Telecom/RDI-voorwaarden voor remote bediening). Dat is de verantwoordelijkheid van de gebruiker.

## 9. Benodigd voor de start

- Raspberry Pi 4 of 5, SD-kaart, 13,8 → 5 V converter
- USB A-B kabel
- De radio met de laatste firmware
- Een Windows-PC met de Yaesu SCU-LAN10-software (gratis te downloaden) als testclient
- Wireshark
- Liefst toegang tot een echte SCU-LAN10 voor captures (lenen bij een clubgenoot is genoeg)

## 10. Bronnen

- Protocolspecificatie (MIT): https://github.com/greenclock/sculan10-protocol
- Rust-client met scope-decoder: https://github.com/greenclock/ftdx-scu-client
- FT-710 scope via FT4222 over USB: https://www.vlsc.net/blog/ft710-usb-remote-control/
- FT-710 scope-datapad en menu EX030126: https://github.com/Reid-n0rc/n1mm-scope-bridge/issues/109
- FTDX10-testresultaten via LAN: https://github.com/Waffleslop/POTACAT/issues/143
- Yaesu SCU-LAN10 installatiehandleiding:
  https://www.yaesu.com/Files/4CB893D7-1018-01AF-FA97E9E9AD48B50C/SCU-LAN10_Installation_Manual_ENG_2503-E.pdf
- wfview (GPL, bevat FT4222-code voor de FT-710): https://github.com/m0vse/wfview
