# Onderzoek: volledige rig control en audio in de webinterface

Status: onderzoek van december 2026, inmiddels gebouwd (zie de statusteksten per stap). Wat op een echte radio getest
is, staat in de tabel in `README.md`. Dit verslag beschrijft hoe PiSCU-LAN naast het
scope-venster volledige bediening van de radio in de browser kan krijgen, zoals ShackAssistant die heeft, en hoe RX- en
TX-audio via de browser kunnen lopen.

## 1. Samenvatting

- **Het kan, en grotendeels met wat er al is.** CAT, RX-audio, TX-audio, de PTT-beveiliging en de scope lopen al door
  één asyncio-proces. Wat ontbreekt is een webkanaal dat lang open blijft (WebSocket), een laag die de radio met meer
  dan één gebruiker deelt (een CAT-makelaar met een toestandscache), en HTTPS.
- **HTTPS is een harde voorwaarde voor TX-audio.** Een browser geeft de microfoon (`getUserMedia`) en `AudioWorklet`
  alleen vrij op een *secure context*: HTTPS of `localhost`. De webinterface draait nu op gewoon HTTP, poort 80. Ook
  via WireGuard blijft dat zo: het gaat om de herkomst van de pagina, niet om de verbinding eronder.
- **Aanbevolen audio: WebSocket + AudioWorklet**, eerst met 16 kHz mono PCM of µ-law (geen extra pakketten nodig),
  later Opus via `libopus` als de bandbreedte over internet een probleem is. WebRTC levert de beste kwaliteit over een
  slechte verbinding, maar vraagt op de Pi een zware stapel (aiortc met PyAV/ffmpeg, of een apart programma) en
  ICE/DTLS. Dat is een latere optie, geen startpunt.
- **Aanbevolen CAT-indeling: één eigenaar tegelijk, en de anderen kijken mee.** Het web leest altijd mee door elk
  antwoord van de radio te ontleden, ook als de Yaesu-software de vragen stelt. Bedienen en zenden mag alleen wie de
  radio op dat moment "heeft": een SCU-LAN-client, Bluetooth, óf het web. Volledig gelijktijdig delen (een makelaar
  die elk antwoord naar de vrager terugstuurt) is mogelijk, maar komt later en is riskanter.
- **Veiligheid:** PTT via het web alleen met een dodemansknop (de browser stuurt elke ~250 ms een teken; zonder teken
  wordt binnen ~1 s ontsleuteld), de bestaande `PttGuard` (max. zendtijd, bevestiging met `TX;`), alleen vaste
  commando's (geen vrije CAT-doorgifte vanuit het web), een recht "mag zenden" per account, en een controle van de
  `Origin` bij het openen van de WebSocket.

## 2. De huidige architectuur

Alles draait in één asyncio-proces, `piscu-lan` (`src/piscu_lan/daemon.py`). De onderdelen die hier tellen:

| Onderdeel | Bestand | Hoe het nu loopt |
|---|---|---|
| UDP-server | `server/udp.py` | Vier sockets (CTRL 50000, CAT 50001, AUDIO 50002, SCOPE 50003). Eén `SessionManager`, één client tegelijk |
| Sessies | `server/session.py` | Pure toestandsmachine: pakket + tijd in, acties uit (`Send`, `CatToRadio`, `TxAudioToRadio`, `TxState` …). Een SCU-LAN-client óf een Bluetooth-programma, nooit beide |
| CAT naar de radio | `cat/transport.py` | `SerialTransport` op de "Enhanced"-poort van de CP2105, 38400 Bd. Eén schrijfwachtrij (`_radio_writes`) in `udp.py`, zodat client en polling elkaar niet storen |
| CAT van de radio | `cat/transport.py` `FrameSplitter` | Splitst op `;`, met vaste lengtes voor binaire antwoorden (`SPM`, `E8` …). **Elk frame gaat naar de ene client**: `SessionManager.cat_from_radio` |
| Meters | `udp.py` `_poller` | Alleen met een client: `cat.poll_commands` (standaard `RM0;`) elke 0,1 s |
| RX-audio | `audio/sources.py` `ArecordAudio` | `arecord` op `plughw`, 16 kHz stereo S16LE, 10 ms per brok (640 bytes). Loopt altijd; zonder client wordt het weggegooid |
| TX-audio | `audio/sinks.py` `AplayAudio` | Eén `aplay` die blijft lopen, ALSA-buffer 200 ms (`audio.tx_buffer_ms`) |
| PTT-beveiliging | `server/ptt.py` `PttGuard` | Volgt `TX1;`/`MX1;` van de client. Ontsleutelt na `max_tx_seconds` (180 s), na `link_timeout` (2,5 s) stilte, en aan het eind van de sessie. Herhaalt de stop met `TX;` tot de radio `TX0`/`TX2` zegt |
| Scope | `scope/*`, `udp.py` `_on_scope_frame` | 4096-byte frames, ~25/s, het laatste in `server.last_scope` |
| Webserver | `web/http.py` | Eigen HTTP/1.1 op asyncio, alleen de standaardbibliotheek. **Eén verzoek per verbinding** (`Connection: close`), geen WebSocket, geen TLS |
| Webapp | `web/app.py`, `web/static/*` | Login met cookie (`HttpOnly; SameSite=Strict`, 30 dagen, ook na een herstart), dezelfde accounts als voor de SCU-LAN-login. Het scope-venster **pollt** `GET /api/scope` ongeveer 10 keer per seconde en krijgt de 850 punten van de hoofdontvanger plus de VFO uit het frame |

Gevolgen voor dit plan:

1. **Antwoorden van de radio zijn niet gelabeld.** De radio beantwoordt vragen op volgorde, maar `cat_from_radio`
   weet niet wie iets vroeg; alles gaat naar de ene client. Wie er een tweede vrager bij zet, moet dat oplossen
   (hoofdstuk 5).
2. **RX-audio en scope lopen al altijd.** Een webclient kan er gewoon op aanhaken; dat stoort de SCU-LAN-client niet.
3. **TX-audio heeft één ingang** (`tx_audio.write`). Twee zenders tegelijk mag niet; er moet één eigenaar zijn.
4. **De webserver moet een langlopend kanaal krijgen.** Met polling over HTTP lukt rig control nog net, audio niet.

## 3. Wat ShackAssistant aan rig control biedt

Gelezen in de broncode in `Z:\PROJECT\SOFTWARE\ShackAssistant\src\ShackAssistant\Helpers\YaesuLan\` (`ScuRemote.cs`,
`YaesuPanels.cs`, `YaesuLanBridge.cs`, `ScuAudio.cs`) en `Helpers\IcomLan\IcomLanControl.cs`. ShackAssistant praat met
een SCU-LAN10 (of PiSCU-LAN) en zet de radio in één "Radio Control"-venster met scope. Frequentie, mode en PTT lopen er
via Hamlib (een eigen rigctld-brug over de CAT-tunnel); de rest stuurt `ScuRemote` zelf.

| Groep | Wat ShackAssistant bedient |
|---|---|
| VFO | Frequentie, VFO A/B kiezen (`VS`), A→B (`AB`), wisselen (`SV`; op de FTDX10 met de hand, zie hieronder), frequentie van de andere VFO tonen, MAIN/SUB en dual watch (`FR`) op de FTDX101 |
| Mode | LSB/USB/CW/CW-R/FM/AM/RTTY/RTTY-R/PSK en DATA aan/uit (`MD`), per model alleen wat bestaat |
| Filters | Breedte (`SH`, met de tabel uit de CAT-handleiding per model), IF-shift (`IS`), roofing (`RF`), NAR (`NA`), contour, handmatige notch aan/uit en plaats (`BP`), DNF (`BC`) |
| Ontvanger | AF-gain (`AG`), RF-gain (`RG`), squelch (`SQ`), ATT (`RA`), IPO/AMP1/AMP2 (`PA`), AGC (`GT`), NB (`NB`), DNR (`NR`), antenne (`AN`, alleen waar het bestaat) |
| Zender | Vermogen (`PC`), mic gain (`MG`), split (`ST`), RIT/XIT en offset (`RT`, `XT`, `RC`, `RU`, `RD`), tuner aan/uit (`AC000`/`AC001`), en apart de knop TUNE (`AC002`, op de FT-710 `AC003`): die start een tune en zendt een paar seconden; de radio stopt zelf, nog eens drukken stopt eerder, VOX, VOX-gain, anti-VOX, VOX-delay |
| TX-audio (FTDX10) | Processor (`PR0`) en niveau (`PL`), mic-EQ (`PR1`) en de drie banden van mic-EQ en processor-EQ (`EX0303xx`), TX BPF per mode, monitor (`ML`), AMC (`AO`, `EX030301`), modulatiebron (`EX010113`/`…414`) |
| FM | Repeater-shift (`OS`), toon/TSQL (`CT`), toonfrequentie (`CN`) |
| Meters | S (`SM0`, op de FTDX101 ook `SM1`), PO, ALC, SWR elke 250 ms; COMP, IDD, VDD om de drie rondes (`RM`) |
| Scope | Span (`SS05`), modus CENTER/CURSOR/FIX (`SS06`); het bereik uit het frame zelf (bytes `0x0BD6`–`0x0BE6`) |
| Banden | Bandtoetsen (via Hamlib) |
| PTT | Via Hamlib (`TX1;`/`TX0;`); de microfoon gaat alleen met PTT de lijn op |

Lessen uit die code die hier direct gelden:

- **Eerst vragen, dan tonen.** ShackAssistant leest bij het openen elke instelling één keer en toont alleen wat de
  radio beantwoordt. Een set-commando krijgt bij Yaesu geen antwoord als het goed gaat en `?;` als het fout gaat, dus
  na elke wijziging wordt de waarde na 250 ms teruggelezen.
- **Niet te veel tegelijk.** Na ~40 vragen in één keer viel de rest weg; ShackAssistant stuurt ze in groepjes van 12
  met een `ID;` erachter om te weten wanneer de lijn leeg is.
- **`MD0` is op de FTDX10 en FT-710 de mode van de gekozen VFO**, niet van VFO-A (net als bij flrig); op de FTDX101 is
  `MD0` MAIN en `MD1` SUB.
- **FTDX10-eigenaardigheden**, gemeten op PA5DJ's radio: `MG;` geeft `?;` in CW; `PR0`/`PR1` nemen 0/1, niet het 1/2
  uit de handleiding; `FR;` en `AN0;` geven altijd `?;`.
- **ALC**: de rand van de ALC-zone ligt op een ruwe `RM4`-waarde van ongeveer 28 (gemeten op de FTDX10).

Na dit onderzoek gemeten in ShackAssistant (v1.0.985–v1.0.1003, 17–19 december 2026, FTDX10 van PA5DJ op COM12):

- **`SV;` wisselt op de FTDX10 niet.** Het kiest alleen de andere VFO (`VS0` ↔ `VS1`); de frequenties blijven staan.
  Echt wisselen gaat met de hand: `IF;` is altijd VFO A en `OI;` altijd VFO B (frequentie en mode), `MD0` zet de mode
  van de gekozen VFO en `MD1` die van de andere. Eerst de modes zetten (een modewissel verschuift de dial, USB → CW
  +700 Hz), dan `FA`/`FB` kruiselings, zonder een VFO te kiezen. Andere modellen: niet gemeten.
- **Met `AI1` stuurt de FTDX10 na een VS-wissel uit zichzelf `MD`/`OI`/`VS`/`RF`/`SH`, honderden ms later.** Zo'n laat
  `MD0x` werd voor het antwoord op een `MD0;`-vraag aangezien. Een makelaar of cache moet ongevraagde frames dus
  verwachten, en een mode niet vlak na een VS-wissel lezen (raakt open vraag 1 in hoofdstuk 10).
- **Grijs per mode.** De FTDX10 weigert per mode bepaalde instellingen (teruglezen geeft de oude waarde of `?;`):
  CW: MIC, EQ, PROC (+niveau), MONI (+niveau), AMC. FM: DNF, DNR, notch (+plaats), IF-shift, MONI (+niveau), PROC,
  roofing, breedte. AM: IF-shift, PROC, roofing, breedte. RTTY: MIC, EQ, PROC. DATA-U/L: EQ, PROC. Het webpaneel moet
  die bedieningen in die mode uitgrijzen. DATA-FM, DATA-L en PSK zijn niet gemeten.
- **MONI houdt zijn niveau niet.** Uit leest `ML` 000, na weer aanzetten zet de radio zelf 050, en een niveau zetten
  met MONI uit zet MONI aan. Het paneel moet het gekozen niveau onthouden, het niet sturen zolang MONI uit is, en het
  meteen na aanzetten opnieuw sturen.
- **Schuiven die de gebruiker vasthoudt niet overschrijven.** Het teruglezen (na elke set en in de leesronde) zette een
  schuif terug op een waarde die een stap achterliep terwijl hij nog versleept werd. Regel: een schuif is "van de
  gebruiker" zolang hij vastgehouden wordt en tot ~1,2 s na de laatste beweging; daarna toont hij weer de waarde van de
  radio. In de browser geldt hetzelfde voor `input type=range`.
- **Alleen hertekenen wat veranderd is.** Elke melding van de radio tekende alle knoppen opnieuw en kostte 27–30 % van
  de UI-draad (de waterval schokte). In de browser: per bediening de laatste stand bewaren en de DOM alleen bij een
  nieuwe stand aanraken.

## 4. CAT-commando's per radio

Uit de CAT-handleidingen FTDX10 (2308-F), FT-710 (2306-C) en FTDX101D/MP (2308-L), samengevat in ShackAssistant's
`CAT-manuals/Yaesu/REFERENCE.md` en `YaesuPanels.cs`, en voor dit verslag nagelezen in de PDF's. "M/S" = P1 kiest de
ontvanger (0 MAIN, 1 SUB). "vast" = P1 altijd 0.

### Gelijk op alle drie

| Functie | Lezen | Zetten | Opmerking |
|---|---|---|---|
| Frequentie VFO-A / VFO-B | `FA;` `FB;` | `FA014074000;` | 9 cijfers, Hz |
| Info in één antwoord | `IF;` (en `OI;` voor de andere VFO) | | Frequentie, clarifier, mode, enz. |
| Band | | `BS05;` (14 MHz), `BU0;` `BD0;` | `BS`-codes uit de handleiding; zet geen antwoord terug |
| PTT | `TX;` | `TX1;` / `TX0;`, `MX1;` / `MX0;` | `TX2` = gezonden door de radio zelf |
| Aan/uit | `PS;` | `PS1;` / `PS0;` | `PS1;` werkt (bevestigd), `PS0;` nog niet bevestigd |
| Auto-informatie | `AI;` | `AI1;` / `AI0;` | Alleen via USB (de Pi is de USB-host, dus dat mag). Gaat uit bij uitzetten |
| Meters | `RM1;` … `RM8;`, `SM0;` | | 1 S, 3 COMP, 4 ALC, 5 PO, 6 SWR, 7 IDD, 8 VDD; waarde 000-255 |
| AF / RF / SQL | `AG0;` `RG0;` `SQ0;` | `AG0128;` | AG/RG 000-255, SQ 000-100 |
| Mic gain, processor | `MG;` `PR0;` `PL;` | | MG/PL 000-100 |
| AGC, NB, DNR, DNF, NAR | `GT0;` `NB0;` `NR0;` `BC0;` `NA0;` | | GT 0 uit, 1 fast, 2 mid, 3 slow, 4 auto |
| Notch | `BP00;` `BP01;` | `BP01nnn;` | Plaats 001-320 (×10 Hz) |
| IF-shift | `IS0;` | `IS00+0200;` | ±1200 Hz, stappen van 20 Hz |
| VOX | `VX;` `VG;` `AV;` | | |
| Toon/repeater | `CT0;` `CN00;` `OS0;` | | CN met drie cijfers en P2 0 |
| Keyer-snelheid | `KS;` | `KS020;` | 004-060 |
| Scope | `SS0x;` | | Span `SS05`, modus `SS06` |

### Waar ze verschillen

| Functie | FTDX10 | FTDX101D/MP | FT-710 |
|---|---|---|---|
| Ontvangers | Eén, VFO A/B | **Twee**: MAIN en SUB | Eén, VFO A/B |
| `VS` | 0 = A, 1 = B | 0 = MAIN, 1 = SUB | 0 = Main A/Sub B, 1 = omgewisseld |
| `MD` P1 | 0 = gekozen VFO, 1 = de andere | 0 = MAIN, 1 = SUB | als FTDX10 |
| `SM` | `SM0` | `SM0` MAIN, `SM1` SUB | `SM0` |
| `RM` | 1, 3-8 | 1 S MAIN, **2 S SUB**, 3-8, **9 TEMP** | 1, 3-8 |
| `PC` vermogen | 005-100 | 005-100 (D), **005-200 (MP)** | 005-100 |
| `RA` ATT | vast, 0-3 (uit/6/12/18 dB) | M/S, 0-3 | vast, 0-3 |
| `PA` IPO/AMP | vast, 0-2 | M/S, 0-2 | vast, 0-2 |
| AGC, NB, DNR, notch, gains | vast | M/S (P1 0/1) | vast |
| `SH` breedte | `SH00nn;`, 00-23 | `SH P1 0 nn;`, 00-21, andere tabel | `SH00nn;`, 00-23 |
| `RF` roofing | 1 12k, 2 3k, 4 500, 5 300 (antwoord 6-A) | 1 12k, 2 3k, 3 1,2k, 4 600, 5 300 | **geen** |
| Clarifier | `RT` `XT` `RC` `RU` `RD` en `CF` | `RT` `XT` `RC` `RU` `RD`, **geen** `CF` | **alleen `CF`**, geen `RT`/`RC`/`RU`/`RD` |
| Dual watch `FR` | geen (geeft `?;`) | `FR P1 P2` | geen |
| Antenne `AN` | geen | 3 aansluitingen | geen |
| Split `ST` | 0/1/2 (+5 kHz) | 0/1/2 | 0/1 |
| `FT` (zend-VFO) | 2/3 | 0-3 | 0/1 |
| Tuner start (zendt!) | `AC002` | `AC002` | **`AC003`** (ATAS `AC023`) |
| Scope-frame, VFO-velden | Bekend: `0x0BD6`-`0x0BE6` | Op een andere plek, nog te bepalen | Komt via de FT4222, niet getest |
| TX-audio-menu's (`EX0303xx` e.d.) | Bekend en deels gemeten | Andere menunummers | Andere menunummers |

De `EX`-menunummers verschillen per model en betekenen op een ander model iets anders. Een `EX`-commando mag dus
alleen naar het model waarvoor het nummer is opgezocht.

## 5. De radio delen: CAT met meer dan één gebruiker

Het web wil de toestand van de radio kennen (frequentie, mode, meters …) en wil soms iets zetten. Tegelijk kan de
Yaesu-software of ShackAssistant via UDP verbonden zijn, of een programma via Bluetooth. Drie mogelijkheden:

### A. Exclusief: het web is gewoon een derde soort client

Het web mag de radio bedienen als er geen SCU-LAN- of Bluetooth-client is, precies zoals Bluetooth en UDP elkaar nu
uitsluiten (`SessionManager.serial_open`). Is er wel een client, dan toont het web alleen de scope.

- Voor: past naadloos in de bestaande `SessionManager`; geen kans dat de Yaesu-software antwoorden krijgt die het niet
  verwacht.
- Tegen: wie de Yaesu-software open heeft, ziet in de browser niets van de radio.

### B. Eén eigenaar, de anderen kijken mee (aanbevolen)

Als A, maar het web **leest altijd mee**. Elk frame dat van de radio komt (`FA…;`, `MD0…;`, `SM0…;`, `RM5…;`, `IF…;`)
wordt, behalve doorgestuurd, ook ontleed in een toestandscache. De Yaesu-software pollt zelf voortdurend, dus met een
client verbonden blijft de cache vers zonder dat het web één vraag stelt. De VFO-frequentie staat daarnaast in elk
scope-frame (FTDX10). Is het web de eigenaar, dan pollt de Pi zelf.

- Voor: geen enkele extra vraag aan de radio zolang een ander de eigenaar is, dus niets dat de Yaesu-software in de war
  kan brengen. Het web toont dan frequentie, mode en meters "alleen lezen".
- Tegen: wat de andere client niet vraagt, weet het web niet. Bedienen vanuit het web kan pas als de andere client
  weg is, of na "overnemen" (dat beëindigt de andere sessie, met `TX0;` zoals nu bij een nieuwe login).

### C. Volledig delen met een CAT-makelaar

Een laag tussen clients en radio die bijhoudt welke vragen openstaan, op volgorde, en elk antwoord naar de vrager
terugstuurt (zoals rigctld en flrig dat doen). De radio beantwoordt vragen op volgorde, dus een wachtrij met per vraag
het verwachte voorvoegsel werkt in principe.

- Voor: Yaesu-software en web kunnen tegelijk bedienen.
- Tegen:
  - Een set-commando krijgt geen antwoord, en een fout geeft `?;` zonder voorvoegsel; dat moet de makelaar aan de goede
    vrager toewijzen.
  - De Yaesu-software gebruikt binaire antwoorden (`SPM`, `E8` van 10.573 bytes) en uploadt een `catcmd_table`.
  - Wat de ene client zet, verandert onder de andere zonder dat die het weet. Programma's die aannemen dat zij de enige
    zijn, raken in de war.
  - `AI1;` (de radio meldt zelf elke wijziging) zou de cache mooi bijhouden, maar stuurt ongevraagde frames die dan per
    client moeten worden weggefilterd.

**Aanbeveling:** bouw B. Ontwerp de cache en de pollende eigenaar zo dat C later kan, maar bouw C alleen als blijkt dat
gelijktijdig bedienen echt nodig is.

### Toestandscache en polling (voor B en C)

- Een module `rig/` met per model een tabel uit hoofdstuk 4: welke commando's bestaan, het bereik, en hoe een antwoord
  te ontleden is. ShackAssistant's `YaesuPanels.cs` is een goede bron van feiten (geen code overnemen: C# en een
  andere licentie-context; de feiten komen uit de Yaesu-handleidingen).
- Bij het eigenaarschap van het web: eenmalig alles lezen in groepjes (zoals ShackAssistant), daarna pollen: `FA`,
  `FB`, `MD0`, `TX` en `SM0` ~4×/s, de RM-meters ~4×/s alleen tijdens TX, de rest ~1×/s of alleen na een wijziging.
  Bij 38400 Bd (~3800 tekens/s) is dat ruim binnen de lijn.
- Of `AI1;` bruikbaar is, moet op de radio blijken: welke wijzigingen meldt hij, en hoe reageert de Yaesu-software als
  die het tegenkomt? Tot die tijd: pollen.
- Het web krijgt geen vrije CAT-doorgifte. De browser stuurt betekenis (`{"set": "freq", "hz": 14074000}`), de Pi maakt
  er het juiste commando voor dit model van. Dat houdt `TX1;`, `AC002;`, `PB`, `KY` en `EX`-menu's buiten bereik van
  een fout of kwaadwillig script.

## 6. Audio in de browser

### Wat de browser eist

| Eis | Gevolg |
|---|---|
| Microfoon (`getUserMedia`) alleen op een *secure context* | HTTPS of `localhost`. Ook via WireGuard: de pagina moet HTTPS zijn |
| `AudioWorklet` alleen op een *secure context* | Ook RX-afspelen met weinig vertraging vraagt HTTPS. Zonder HTTPS blijft alleen het oude `ScriptProcessorNode` of het plannen van losse `AudioBufferSourceNode`s over: werkt, maar met meer vertraging en haperingen |
| WebCodecs (`AudioDecoder`/`AudioEncoder`, voor Opus) alleen op een *secure context* | Idem. Chrome en Edge hebben het al lang, Firefox sinds 2024, Safari pas sinds kort. Anders een WASM-decoder |
| Geluid pas na een klik | `AudioContext.resume()` in de klik op "Luisteren". Op iOS stopt geluid als het tabblad op de achtergrond gaat |

**HTTPS is dus de eerste bouwsteen.** Opties voor het certificaat:

| Optie | Voor | Tegen |
|---|---|---|
| Zelfgetekend, aangemaakt door de installer (SAN = hostnaam + IP's) | Werkt meteen, niets extern | Waarschuwing in de browser; op iOS lastig |
| Eigen kleine CA (`mkcert`-achtig), CA-certificaat te downloaden in de wizard | Geen waarschuwing na eenmalig installeren | Gebruiker moet een CA vertrouwen; uitleg nodig |
| Eigen certificaat uploaden in de webinterface | Voor wie een domein heeft | Moet vernieuwd worden |
| Tailscale (`tailscale serve`) of een reverse proxy | Echt certificaat, ook goed voor toegang op afstand | Extra dienst, niet voor iedereen |

Aanbevolen: zelfgetekend als standaard, met de vingerafdruk in de wizard, plus uploaden van een eigen certificaat.
HTTP op poort 80 blijft voor de wizard en verwijst verder door naar 443 (de dienst heeft `CAP_NET_BIND_SERVICE` al).

### Transport: drie mogelijkheden

| | WebSocket + Web Audio (AudioWorklet) | WebRTC | WebTransport (HTTP/3-datagrammen) |
|---|---|---|---|
| Op de Pi | WebSocket in `web/http.py`: handshake (SHA-1 + base64) en framing, ~150 regels, alleen standaardbibliotheek | aiortc (trekt PyAV/ffmpeg, cryptography mee) of een apart programma (bv. GStreamer `webrtcbin`) | aioquic; veel werk, jonge techniek |
| In de browser | AudioWorklet: eigen jitterbuffer, eigen resampling | Alles ingebouwd: Opus, adaptieve jitterbuffer, FEC, echo-onderdrukking | Eigen jitterbuffer, als bij WebSocket |
| Transport | TCP: een verloren pakket houdt de rest op (vertragingspieken over internet) | UDP (SRTP): verlies wordt gemaskeerd, geen ophoping | UDP-datagrammen |
| Verbinden | Gewoon via de webpagina | ICE/STUN; achter NAT zonder VPN ook TURN | Via HTTP/3 (UDP 443) |
| Vertraging (LAN) | ~60–150 ms | ~80–150 ms | ~60–150 ms |
| Vertraging (internet, haperend) | Kan oplopen tot honderden ms | Blijft laag, kwaliteit zakt | Blijft laag |
| Werk | Klein | Groot | Groot |
| Ook voor CAT en scope | Ja, hetzelfde kanaal | Datakanaal, maar dan alles via WebRTC | Ja |

Bekende hamradio-projecten kiezen dezelfde weg als de eerste kolom: OpenWebRX en KiwiSDR sturen audio over een
WebSocket (met ADPCM), UHRR (Python, Raspberry Pi) ook, met een eigen certificaat voor de microfoon.

**Aanbevolen: WebSocket + AudioWorklet.** Eén WebSocket per browser draagt CAT-toestand (JSON), scope (binair, 25/s in
plaats van gepolld) en audio (binair). PiSCU-LAN wordt over het internet al alleen via een VPN aangeraden, en op die
verbindingen is TCP meestal goed genoeg. WebRTC is pas zinvol als blijkt dat het over echte internetverbindingen
hapert.

### Codec

| Codec | Bitrate (16 kHz mono) | Pi | Browser | Opmerking |
|---|---|---|---|---|
| PCM S16 | 256 kbit/s | Niets nodig (`mono_to_stereo` bestaat al, omgekeerd triviaal) | Triviaal | Begin hiermee; prima op LAN en VPN thuis |
| µ-law (G.711) | 128 kbit/s | Zit al in `audio/formats.py` | ~10 regels JS | Halve bandbreedte, telefoonkwaliteit, goed genoeg voor SSB |
| IMA ADPCM | 64 kbit/s | ~30 regels Python | ~30 regels JS | Wat OpenWebRX/KiwiSDR doen |
| Opus | 16–32 kbit/s | `libopus` (Debian `libopus0`) via `ctypes`, zoals `libft4222` al gebeurt | WebCodecs of WASM | Beste voor mobiel internet; extra afhankelijkheid |

Audio blijft 16 kHz (wat de Pi al levert). Het RX-signaal is stereo met de hoofdontvanger op kanaal 0; voor het web is
mono genoeg (op de FTDX101 eventueel SUB op kanaal 1, nog te meten).

### Klok en vertraging

- **RX:** de Pi stuurt elke 20 ms een pakket (twee brokken van 10 ms). De AudioWorklet houdt een buffer van 60–100 ms
  aan, rekent 16 kHz om naar de klok van de browser (meestal 48 kHz), en gooit een stukje weg of herhaalt er een als
  de buffer te ver van het doel afdrijft: de geluidsklokken van radio en pc lopen nooit precies gelijk.
- **TX:** microfoon 48 kHz → AudioWorklet → filter en omrekenen naar 16 kHz → pakketten van 20 ms over de WebSocket →
  `mono_to_stereo` → dezelfde `AplayAudio`. Die heeft nu 200 ms buffer; voor het web kan dat omlaag (bv. 80 ms), mits
  de Pi geen haperingen meldt.
- Microfoon openen met `echoCancellation`, `noiseSuppression` en `autoGainControl` **uit**: die zijn voor
  vergaderingen en verknoeien spraak over de radio. Een knop om ze aan te zetten voor wie via de laptopspeaker luistert.
- Verwachte totale vertraging op LAN: RX ~100 ms, TX ~120 ms. Daar komt de vertraging van de radio zelf bij.

### Samen met de SCU-LAN-audiostroom en de Yaesu-software

- **RX:** de bron (`ArecordAudio`) loopt al altijd. `ScuLanServer._on_audio_chunk` geeft elk brok nu aan
  `SessionManager.audio_chunk`; dat wordt een uitdeler naar de SCU-LAN-client **en** de webluisteraars. De Yaesu-software
  merkt er niets van. Meerdere browsers tegelijk luisteren is geen probleem (64 kB/s per stuk ongecomprimeerd).
- **TX:** er is één ingang naar de radio. Regel: **wie de PTT heeft, levert het geluid.**
  - Heeft het web de PTT, dan wordt TX-audio van de SCU-LAN-client weggegooid (en andersom).
  - De browser stuurt microfoongeluid alleen terwijl de PTT is ingedrukt (zoals ShackAssistant). Dat spaart
    bandbreedte en voorkomt dat de VOX van de radio op het geluid van een browser inslaat. Let op: de bestaande
    SCU-LAN-TX-audio loopt wél altijd (zoals bij de echte SCU-LAN10), dus daar blijft het VOX-risico bestaan.
  - Met optie B (hoofdstuk 5) heeft maar één partij tegelijk de PTT: de eigenaar. Dat maakt deze regel eenvoudig.
- **Bluetooth** heeft geen audio; daar verandert niets.

## 7. Veiligheid

### PTT op afstand

| Maatregel | Hoe |
|---|---|
| Dodemansknop | De PTT-knop werkt alleen zolang hij is ingedrukt (`pointerdown`/`pointerup`, spatiebalk `keydown`/`keyup`). De browser stuurt elke ~250 ms "nog steeds PTT". Komt er 1 s niets, dan ontsleutelt de Pi. Dat is korter dan de 2,5 s `link_timeout` van UDP, omdat TCP een verbinding lang "open" kan laten lijken |
| Ontsleutelen bij twijfel | Bij `pointercancel`, `blur`, `visibilitychange` (tabblad naar achtergrond), `pagehide`, sluiten van de WebSocket en uitloggen |
| Hergebruik van `PttGuard` | Dezelfde regels: `max_tx_seconds`, bevestigen met `TX;` tot `TX0`/`TX2`, na een gedwongen stop eerst loslaten. Het web wordt een client van dezelfde guard, niet een eigen pad |
| Geen PTT zonder geluid | Optioneel: ontsleutelen als er tijdens PTT meer dan ~1 s geen TX-audio binnenkomt (de microfoon is weg, of de verbinding hapert) |
| Andere manieren om te zenden | Tune (`AC002`/`AC003`), spraakgeheugen (`PB`), CW (`KY`) en `MX` worden door het web alleen als eigen knoppen aangeboden, met dezelfde guard en dezelfde rechten als PTT. Geen vrije CAT vanuit het web |
| Zendrecht | Per account een vinkje "mag zenden" (nu hebben alle accounts dezelfde rechten). Globaal: "zenden via het web" staat standaard **uit** |
| Logboek | Elke zendperiode in het log: wie, vanaf welk IP, hoe lang, hoe beëindigd |
| Als de Pi zelf stopt | Ongewijzigd: systemd-watchdog en hardware-watchdog, en de TX TIME OUT TIMER van de radio. De hardware-PTT-bewaking uit `DESIGN.md` §4 blijft een goede aanvulling |

### Authenticatie en de verbinding

- **TLS** (hoofdstuk 6): zonder HTTPS gaan wachtwoord en sessiecookie in leesbare tekst over het netwerk. Met de
  microfoon wordt dat sowieso nodig. Daarna het cookie `Secure` maken.
- **WebSocket openen alleen met een geldig sessiecookie én de juiste `Origin`.** `SameSite=Strict` helpt al tegen
  cross-site WebSocket-kaping, maar de `Origin`-controle is de eigenlijke afweer.
- **Login afremmen**: de UDP-login negeert een IP 1 s na een mislukte poging; de weblogin wacht al 1 s. Voeg een
  oplopende wachttijd per IP toe.
- **Het eigen protocol blijft onveilig** (XOR, geen echte versleuteling). Het advies blijft: van buitenaf alleen via
  WireGuard of een vergelijkbare VPN, nooit een open poort op internet. Ook voor de webinterface.
- **Rechten in de radio:** zendvergunning voor bediening op afstand is de verantwoordelijkheid van de gebruiker
  (`DESIGN.md` §8 punt 9).

## 8. Aanbevolen aanpak

1. **HTTPS en WebSocket** in de eigen webserver, zonder nieuwe pakketten: TLS uit `ssl` van Python, WebSocket zelf
   gebouwd. Het scope-venster als eerste gebruiker (push in plaats van polling).
2. **Rig-toestand, alleen lezen (optie B):** elk frame van de radio ontleden in een cache; tonen in de browser:
   frequentie, VFO, mode, S-meter, PO/ALC/SWR, TX-status. Werkt meteen, ook met de Yaesu-software verbonden.
3. **Eigenaarschap en bediening:** het web als derde soort client in `SessionManager`, met pollen, een commandotabel
   per model en semantische opdrachten. Eerst FTDX10 (testbaar), daarna FTDX101 en FT-710.
4. **RX-audio** over de WebSocket met PCM of µ-law en een AudioWorklet.
5. **PTT en TX-audio** met dodemansknop, `PttGuard`, zendrecht per account, standaard uit.
6. **Pas als het nodig blijkt:** Opus (minder bandbreedte), volledige CAT-makelaar (optie C), WebRTC.

## 9. Grove stappenplanning

Schattingen in werkdagen voor iemand die de code kent; de tests op de radio staan apart.

**Besloten 21 december 2026: HTTPS (stap 1) komt later.** Gebouwd wordt op de branch `rig-control`, en eerst op
localhost: `http://localhost` en `http://127.0.0.1` zijn voor de browser een *secure context*, dus microfoon,
`AudioWorklet` en WebCodecs werken daar zonder certificaat (gecontroleerd in Chromium: `isSecureContext` is `true`).
Lokaal draait de webinterface met een gesimuleerde radio; de echte Pi is via een SSH-tunnel ook localhost
(`ssh -N -L 8080:localhost:80 …`, zie de README onder Development). Gevolg voor stap 2: de `Origin`-controle van de
WebSocket vergelijkt met de `Host`-kop van het verzoek, niet met een vaste naam, anders werkt de tunnel niet. HTTPS
is pas nodig voor audio vanaf een ander apparaat zonder tunnel; dan komt stap 1 alsnog (zelfgetekend certificaat per
Pi, alles op poort 80 naar HTTPS).

**Stand 21 december 2026 (branch `rig-control`): stap 2 tot en met 6 staan, getest met de gesimuleerde radio.**
- Stap 2: `/api/ws/scope` duwt elk nieuw scopebeeld (header van 20 bytes + rij); de pagina valt terug op pollen als er
  geen WebSocket is.
- Stap 3: `piscu_lan/rig/` bevat `models.py` (FTDX10, FTDX101D/MP, FT-710: roofings, breedtetabellen, antennes,
  RIT, de EX-menu's van de FTDX10, het grijs maken per mode), `state.py` (elk CAT-antwoord van de radio wordt een
  benoemde waarde, ook de antwoorden op vragen van de Yaesu-software) en `control.py` (vaste commando's uit
  gecontroleerde waarden).
- Stap 4 en 5: `web/rig.py` hangt aan elk CAT-frame van de server (`ScuLanServer.cat_listeners`), dus een open paneel
  toont ook wat de Yaesu-software doet. Bedienen kan pas na een bewuste keuze, "Start control" (besloten door PA5DJ):
  dat beëindigt de netwerksessie of Bluetooth-verbinding die de radio heeft (`SessionManager.web_take`) en weigert
  nieuwe tot "Stop control" of tot het laatste paneel sluit. Alleen in control pollt het paneel; na een set leest het
  na 250 ms terug.
- Aan/uit: de knop POWER (alleen in control) stuurt `PS1;` twee keer met 1 s ertussen (de eerste wekt de CAT-poort)
  of `PS0;` na een bevestiging.
- Stap 7 en 8 (geluid): `/api/ws/audio` stuurt per 20 ms het hoofdkanaal als 16 kHz S16LE mono; de browser speelt
  dat af met aaneengesloten `AudioBufferSourceNode`s (werkt ook zonder HTTPS, ~160 ms buffer, herstart als de klokken
  meer dan 0,4 s uiteenlopen). Zenden: de microfoon (echo-onderdrukking, ruisonderdrukking en AGC uit) via
  `microphone.js` (AudioWorklet, naar 16 kHz) alleen terwijl PTT is ingedrukt (knop of spatiebalk). PTT gaat door
  dezelfde `PttGuard` (maximale zendtijd, bevestigen met `TX;`), met een dodemansknop: de browser herhaalt de PTT elke
  250 ms, na 1 s zonder laat de Pi los; ook bij loslaten, `blur`, tabblad naar de achtergrond, sluiten van de pagina en
  Stop control. PTT mag alleen in control en met "Allow transmit audio" aan. Wie de PTT heeft levert het geluid.
  De microfoon geeft de browser alleen op https:// of localhost. Getest met de simulator; nog niet op de radio.
- Stap 1 (HTTPS): `[web] https_port = 443` (in `deploy/piscu-lan.toml`). Bij de start maakt de Pi met `openssl`
  een zelfgetekend certificaat (EC P-256, tien jaar) in `/etc/piscu-lan/web.crt` en `web.key` (alleen voor de
  dienst leesbaar), voor de hostnaam, `.local`, `localhost` en de IPv4-adressen van dat moment. Poort 80 verwijst
  door (307), behalve voor verbindingen van de Pi zelf: een SSH-tunnel naar `localhost` blijft HTTP en werkt dus
  zoals voorheen. Het sessiecookie krijgt `Secure` als het via HTTPS gezet is. De statuspagina toont de SHA-256-
  vingerafdruk. Zonder `openssl` of als het mislukt: alleen HTTP, met een waarschuwing in het log. Geen HSTS: met een
  zelfgetekend certificaat zou dat de weg terug afsluiten. Een eigen certificaat uploaden komt later.
- Navigatie: een startpagina met knoppen (Radio control, Scope, Status, Configuration); alle instellingen staan onder
  Configuration met eigen tabbladen.
- Stap 6: de pagina "Radio" in de indeling van het Radio Control-venster van ShackAssistant: scope met span, mode en
  afstemstap (klikken om af te stemmen, scrollwiel voor stappen); daaronder Band, Mode, VFO en Meters, en daaronder
  RF, Receive, Transmit, Filter, RIT/XIT, Duplex/Tone en RX/TX.
- Tuner: TUNER zet de interne tuner aan en uit, TUNE (`AC002`, op de FT-710 `AC003`) laat de radio een tune doen.
  Aanzetten en TUNE vragen eerst een bevestiging, met een waarschuwing voor een externe tuner of eindversterker.
  Geen `MX` vanuit het paneel.

**FTDX101 en FT-710 (22 december 2026)**, uit de CAT-handleidingen en Hamlib, alleen met de gesimuleerde radio getest:

- TX-audio-menu's per model in `models.py` (`_MENUS10`, `_MENUS101`, `_MENUS710`). De FT-710 heeft één menu MOD
  SOURCE (MIC, USB, REAR, AUTO), de FTDX101 ook PROC TYPE (COMP of AMC).
- `PR0`/`PR1` nemen volgens Hamlib ook op deze radio's 0/1, niet het 1/2 uit de handleiding.
- FT-710: RIT, XIT en offset met `CF`; `AC003` start een tune, `AC000` stopt hem; ook de 4 m-band (`BS11`).
- FTDX101: scope (`SS1x`), antenne, toon en shift ook voor SUB; de scope toont MAIN, SUB of beide.
- `SH`: RTTY, PSK en DATA hebben op alle drie de kolom van CW (FTDX10 en FT-710 tot 4000 Hz, FTDX101 tot 3000 Hz).

Op een echte FTDX101 of FT-710 na te kijken: het scopebereik in CURSOR en FIX, de scope van de FT-710 als geheel,
welke functies de radio per mode weigert (nu alleen MIC, EQ en PROC grijs), de meterschalen (de VDD van de FTDX101MP
staat in procenten) en PROC/EQ aan en uit.

De meterschalen buiten de S-meter en ALC zijn schattingen: COMP, ID en VD
moeten op de FTDX10 nagemeten worden. De SWR-schaal komt uit de kalibratie van Hamlib (126 = SWR 3,0; de
SWR-bewaking gebruikt die grens) en komt op de FTDX10 overeen met de meter van de radio.

| Stap | Inhoud | Klaar als | Schatting |
|---|---|---|---|
| 1 | TLS: certificaat aanmaken in de installer, HTTPS op 443, 80 verwijst door, eigen certificaat uploaden | Webinterface via HTTPS, CI-installertest groen | 2 |
| 2 | WebSocket in `web/http.py` (upgrade, frames, ping/pong, `Origin`, cookie); scope via push | Scope 25/s zonder polling; tests in `test_web.py` | 2–3 |
| 3 | `rig/`-module: ontleden van antwoorden, toestandscache, modeltabellen FTDX10/FTDX101/FT-710 | Unit-tests met de gesimuleerde radio en opgenomen antwoorden | 3–4 |
| 4 | Rig-paneel in de browser (alleen lezen): frequentie, mode, meters, TX | Zichtbaar met de Yaesu-software ernaast | 2–3 |
| 5 | Eigenaarschap in `SessionManager`, pollen, semantische opdrachten, terugschrijven en teruglezen | Bediening vanuit het web op de FTDX10 | 4–5 |
| 6 | Volledig paneel: filters, ontvanger, zender, RIT/XIT, split, banden, klik-om-af-te-stemmen in de scope | Alle functies uit hoofdstuk 3 die het model heeft | 4–6 |
| 7 | RX-audio: uitdeler, WebSocket-pakketten, AudioWorklet met jitterbuffer en klokcorrectie | Geluid in Chrome, Firefox, Safari; haperingen gelogd | 3–4 |
| 8 | TX-audio + PTT: microfoon, omrekenen, dodemansknop, `PttGuard`, zendrecht, logboek | Zenden via de dummy load; alle afbreekgevallen getest | 4–5 |
| 9 | Testen op de radio: FTDX10, daarna FTDX101 en FT-710 | De tabel in `DESIGN.md` §7 aangevuld | doorlopend |
| 10 | Optioneel: Opus, makelaar (C), WebRTC | Alleen bij gebleken behoefte | n.t.b. |

Totaal voor stap 1–8: grofweg 25–30 werkdagen.

## 10. Open vragen, te meten op de radio

1. Wat doet `AI1;` precies op de FTDX10 (welke wijzigingen meldt hij), en hoe reageert de Yaesu-software op
   ongevraagde frames anders dan `RM0`? Deels bekend: na een VS-wissel meldt hij `MD`/`OI`/`VS`/`RF`/`SH` (hoofdstuk 3).
2. Zet de Yaesu-software zelf `AI` aan of uit?
3. Waar staan de VFO-velden in het scope-frame van de FTDX101, en heeft het FT4222-frame van de FT-710 ze?
   Deels beantwoord op 22 december 2026, zie `DESIGN.md` hoofdstuk 8, vraag 2.
4. Draagt het RX-audiokanaal op de FTDX101 de SUB-ontvanger op kanaal 1?
5. Hoe laag kan `audio.tx_buffer_ms` voor het web zonder haperingen, op een Pi 3 en een Pi 5?
6. Hoe lang duurt het voordat een verbroken WebSocket (wifi weg, laptop dicht) aan de Pi-kant gemerkt wordt, en is de
   dodemansknop daar echt sneller?
7. Op welke browsers werkt alles: Chrome/Edge, Firefox, Safari op macOS en iOS (vooral microfoon met een zelfgetekend
   certificaat op iOS).

## 11. Bronnen

- Deze repository: `docs/DESIGN.md`, `src/piscu_lan/server/`, `cat/`, `audio/`, `web/`.
- ShackAssistant (eigen project, lokaal): `src/ShackAssistant/Helpers/YaesuLan/ScuRemote.cs`, `YaesuPanels.cs`,
  `YaesuLanBridge.cs`, `ScuAudio.cs`; `Helpers/IcomLan/IcomLanControl.cs`; `CAT-manuals/Yaesu/REFERENCE.md`.
- Yaesu CAT-handleidingen: FTDX10 (FTDX10_CAT_OM_ENG_2308-F), FT-710 (FT-710_CAT_OM_ENG_2306-C), FTDX101D/MP
  (FTDX101MP_D_CAT_OM_ENG_2308-L), te vinden op yaesu.com en in ShackAssistant's `CAT-manuals/Yaesu/`.
- MDN Web Docs: *Secure contexts* (`getUserMedia`, `AudioWorklet`, WebCodecs), *Writing WebSocket servers*.
- RFC 6455 (WebSocket).
- OpenWebRX, KiwiSDR, UHRR: voorbeelden van audio in de browser via WebSocket.
