# PiSCU-LAN HAT v1.2

Opsteekprint voor de Raspberry Pi (3B+, 4, 5 en Zero 2 W) voor het project [PiSCU-LAN](https://github.com/PA5DJ/PiSCU-LAN):

- **Mini-DIN-6 (J2)** voor de scope-kabel naar de 13-pins ACC-aansluiting van de FTDX10/FTDX101, met een **RFI-filter** per signaallijn
- **13,8 V DC-ingang (J3)** met een step-down naar 5,1 V (TPS54340, max. 3,5 A), die de Pi voedt via GPIO-pin 2/4
- **Alle onderdelen op de onderkant**, net als de connectoren; de bovenkant heeft alleen tekst en de soldeerjumpers JP5–JP7
- **De print zelf loopt tot aan de 2×20-header.** Daarachter loopt de print direct door als **afbreekdeel** met een 40 mm-fan boven de SoC. Een rij muizenbeten over de hele breedte is de breeklijn. Zonder fan breek je dat deel eraf.
- Beide connectoren zitten **aan de onderkant van een uitstekend deel** en komen naast de USB/LAN-poorten van de Pi uit, met de voorkant ongeveer gelijk aan die poorten

v1.2 is gemaakt met scripts en daarna met de hand verder bewerkt in KiCad 10. Het schema opent alleen nog in KiCad 10 of nieuwer.

**Het schema (`PiSCU-LAN-HAT.kicad_sch`) is leidend.** De onderdelenlijst, de PDF van het schema, de gerbers en `scripts/design.py` zijn nog van vóór 2 januari 2027: daarin staan de oude weerstanden en kleuren van de leds.

## Wat is er anders dan v1.1

- **Voeding met de TPS54340** (HSOP-8 met PowerPAD) in plaats van de LMR33640, opgebouwd zoals het bekende voedingsbordje: 4,7 µH, Schottky-diode B34 (MBRS340, SMC), vijf 22 µF-condensatoren aan de uitgang. **Alle weerstanden en condensatoren zijn 0805.** Zie *Voeding*.
- **Alle onderdelen op de onderkant**, de kant van de connectoren. Alleen de soldeerjumpers JP5–JP7 zitten op de bovenkant.
- **De print stopt bij de header**. Wat boven de Pi ligt, is een afbreekdeel met de fan (zie *Fan*). Alle zes montagegaten zijn M3 (3,2 mm): H1 en H2 naast de header, H5 en H6 op het afbreekdeel boven de verre gaten van de Pi, en H3 en H4 aan de verre kant, voor een behuizing.
- Sporen zonder haakse bochten: elke bocht van 90° is twee bochten van 45°.
- **Alleen GND is een kopervlak.** VIN, SW en +5V lopen als brede sporen (+5V naar de Pi: 2 mm). Rond elk montagegat is een kopervrije cirkel op beide lagen, ook zonder GND: Ø8 mm bij de M3-gaten H3/H4 (afstandsbussen van 7 mm), Ø6,4 mm bij de Pi-gaten H1/H2. Een afstandsbus aan het chassis raakt dus geen koper.
- **Ingangsfilter FB1** is een Fair-Rite 2744555577: een smoorspoel van 2½ winding, 11,0 × 5,0 × 5,0 mm. De draadeinden liggen onder het lijf, 2,5 ± 0,5 mm per kant (volgens de catalogustekening van Fair-Rite). Fair-Rite geeft geen landpatroon. De draad loopt in de gleuf in het midden en is alleen bij de uiteinden blank, waar hij om het lijf buigt. De pads zijn daarom 3,8 × 3,0 mm, 8,2 mm hart op hart: van 2,2 mm uit het midden tot 0,5 mm voorbij de draadbochten, zodat ook de bochten gesoldeerd worden. Dat is gecontroleerd met het echte onderdeel op een 1:1-afdruk. **L1** is een afgeschermde PISM-spoel van 12,7 × 10 mm met een metalen lipje van ongeveer 2,3 × 2 mm aan elke korte zijde. De pads zijn 3,0 × 2,8 mm, 10,8 mm hart op hart, en lopen 0,55 mm voorbij het lijf. De maten van L1 heb ik van een foto afgelezen: leg de spoel op een 1:1-afdruk van de footprint (`PiSCU.pretty`) voordat je bestelt.
- **Vier status-LED's** onder een MENTOR 1296.1004-lichtleider (4 koppen van Ø2 mm boven elkaar, liggend), **aan de achterkant, de kant van de SD-kaart van de Pi**. Een micro-SD-kaart steekt ongeveer 3 mm buiten de Pi uit (tot x = −3), dus een behuizing moet daar ruimte voor hebben. Aan deze kant loopt de print 2 mm voorbij de Pi (tot x = −2; het afbreekdeel blijft binnen de Pi, zodat de breeklijn over de hele breedte loopt). De lichtleider is met de rand meegeschoven: de koppen steken 4 mm voorbij de print (tot x = −6), 3 mm verder dan de kaart, zodat ze door de wand van zo'n behuizing komen. Meet de kaart in je eigen Pi na en pas zo nodig `LP1` in `scripts/placement.py` aan. De LED het verst van de rand hoort bij de kop het verst van de print. De koppen staan, van ver van de print naar dichtbij, in deze volgorde:

  | | LED | Kleur | Aangesloten op | Weerstand |
  |---|---|---|---|---|
  | 1 | D4 PWR | groen | +5V | R9, 220 Ω |
  | 2 | D8 SCOPE | oranje | GPIO22 (pin 15) | R12, 470 Ω |
  | 3 | D9 LAN/WIFI | groen | GPIO27 (pin 13) | R13, 150 Ω |
  | 4 | D10 BT | blauw | GPIO17 (pin 11) | R14, 68 Ω |

  De drie GPIO-LED's branden als de pin hoog is; R12–R14 zitten vlak bij de header. R9 zit naast de lichtleider. **De 68 Ω van R14 is alleen voor een blauwe LED van ongeveer 3 V.** Een LED van ongeveer 2 V trekt daarmee te veel stroom uit de GPIO (rond 19 mA): neem dan minstens 150 Ω. Kies een blauwe LED die bij een paar mA hooguit ongeveer 3,0 V nodig heeft, anders brandt hij zwak op de 3,3 V van de GPIO. LED's: 0805, maximaal 1,25 mm hoog. De gaten voor de pennen (Ø1,5 mm) komen uit de layout-tekening van de datasheet: controleer met een echte lichtleider dat ze niet gespiegeld zitten.
- **Keuze voor de oude Pi 5-bedrading met CS.** Tot december 2026 las een Pi 5 de scope op GPIO 23, 24 en 25, met CS. Die pinnen zijn met soldeerjumpers bovenop de print te kiezen, mocht dat ooit weer nodig zijn:
  - CS (ACC pin 6) krijgt nu hetzelfde RF-filter als CLOCK en DATA (D11, C19, FB4, R15, C20).
  - **JP5 (CLK) en JP6 (DATA) zijn 3-polig: óf de ene pin, óf de andere.** Op 1-2 (zoals geleverd) gaan ze naar pin 12 en 38. Op 2-3 gaan ze naar pin 22 (GPIO 25) en pin 16 (GPIO 23).
  - **JP7 (CS)** is standaard open. Dicht gaat CS naar pin 18 (GPIO 24).
  - Voor de Pi 5-bedrading met CS: snijd JP5 en JP6 los tussen 1 en 2, soldeer ze op 2-3 en soldeer JP7 dicht.
  - De drie jumpers staan naast elkaar boven de header (CLK, CS, DATA), met de pinnummers ernaast.
  - De huidige software gebruikt CS niet. Voor die bedrading moet de oude PIO-modus (`-g 23`) terugkomen.
- **Tekst op de print** is Engels.
- **DC-bus J3** is nu een DC-005 met platte pinnen en sleufgaten, in plaats van de CUI PJ-102AH met ronde gaten.

## Wat was er anders in v1.1 (ten opzichte van v1.0)

- **Eén bedrading voor elke Pi**, zoals PiSCU-LAN sinds versie 0.2.0 werkt: CLOCK naar pin 12 (GPIO 18), DATA 2 naar pin 38 (GPIO 20). De soldeerjumpers JP1–JP3 en R3 (CS) zijn weg; CS (mini-DIN pin 3) wordt niet meer gebruikt.
- **RFI-filter** op CLOCK en DATA 2 (zie hieronder).
- **De mini-DIN zit 6 mm verder van de USB/LAN-poorten**, zodat de stekkers elkaar niet raken. De DC-ingang en de ingangsschakeling schuiven mee; het uitstekende deel is daardoor 6 mm langer (35,5 mm vanaf de rand van de Pi).
- Ferrietkralen in 0805.

## Bestanden

| Bestand | Inhoud |
|---|---|
| `PiSCU-LAN-HAT.kicad_pro / .kicad_sch / .kicad_pcb` | KiCad-project |
| `PiSCU.kicad_sym`, `PiSCU.pretty/` | eigen symbool en footprint (Mini-DIN-6 Kycon KMDGX-6S-BS) |
| `PiSCU-LAN-HAT-schema.pdf` | schema als PDF |
| `PiSCU-LAN-HAT-BOM.csv` | onderdelenlijst |
| `PiSCU-LAN-HAT-gerbers.zip`, `fabricage/` | gerbers, boorbestand en plaatsingsbestand (2 lagen, 1,6 mm) |
| `render-boven.png`, `render-onder.png` | 3D-weergave van boven en onder |
| `render-exploded.png` | exploded view: fan, HAT en een blokmodel van de Pi (`scripts/exploded.py`, op een kopie van de print in `scripts/build/`) |
| `render-voor.png`, `render-schuin.png`, `render-fan.png` | vooraanzicht (connectoren), schuin van onder, schuin van boven met de fan |
| `PiSCU-LAN-HAT-print.step` | kale print om te 3D-printen, als dummy voor een behuizing: alle gaten 0,6 mm groter (een printer maakt gaten kleiner), zonder vias en muizenbeten. Gemaakt door `scripts/print_step.py`; een andere vergroting geef je mee, bv. `print_step.py 0.8` |
| `render-met-pi-voor.png`, `-zij.png`, `-achter.png` | op een Raspberry Pi (blokmodel, met SD-kaart); `achter` toont de lichtleider naast de SD-kaart. Gemaakt door `scripts/render_pi.py` |
| `3d/` | eigen modellen, gemaakt door `scripts/mk_3d.py`. **Mini-DIN J2 en lichtleider LP1 op maat volgens de datasheets** (Kycon-tekening KMDGX-xS-BS rev C6, Mentor-catalogus blz. 30): buitenmaten, opening, koppen en pennen kloppen; kleine details (sleufjes, afrondingen) zijn vereenvoudigd. FB1, L1, LED, fan en Raspberry Pi zijn ruwe blokken |
| `PiSCU-LAN-HAT-3d.wrl` | de print met alle onderdelen als mesh (VRML, mm), om een behuizing omheen te tekenen; leest in Rhino en de meeste CAD-pakketten. De STEP-export van KiCad laat de eigen modellen weg, daarom VRML |
| `PiSCU-LAN-HAT-3d.step` | de print met alle onderdelen als STEP (vaste lichamen, mm), voor de behuizing. Nulpunt: de hoek van de Pi bij gat H1, x langs de header. Onze eigen modellen gaan mee als STEP-versies uit `scripts/mk_step.py` (heeft Python met `cadquery-ocp` nodig: `make.sh` doet het als `OCP_PYTHON` naar zo'n Python wijst). Voor J2 gebruikt die het fabrieksmodel van TE 5749265-1 (`3d/5749265-1, TE mini DIN 6p.stp`): zelfde buitenmaten en pinpatroon als de Kycon, de pinrijen 0,16 mm verder naar voren |
| `scripts/` | Python-scripts waarmee v1.2 oorspronkelijk gegenereerd is (`design.py` = onderdelen en netlijst, `placement.py` = plaatsing) |

**Draai `scripts/make.sh` niet zomaar: het maakt schema en print opnieuw uit `design.py` en overschrijft wat met de hand in KiCad is gewijzigd.** Het werkt met KiCad 10, in Git Bash. Het script maakt schema en print, controleert de netlijst, draait ERC en DRC, en maakt daarna de gerbers, BOM, PDF en renders.

## Mini-DIN-6 aansluiting (J2) en kabel

Pinnummers van de mini-DIN zelf, zoals op de stekker en in het datablad (vooraanzicht van de bus met de sleuf boven: 1 rechtsonder, 2 linksonder):

| Mini-DIN | Signaal | ACC 13-pin (radio) |
|---|---|---|
| 1 | DATA 2 | 4 |
| 2 | GND | 2 |
| 3 | CS: via het RF-filter naar JP7, standaard open | (6) |
| 4 | CLOCK | 5 |
| 5 | niet aangesloten | – |
| 6 | niet aangesloten | – |
| behuizing | GND | – |

**Let op: de nummers in het schema én in de opdruk op de print zijn padnummers, en die zijn gespiegeld** ten opzichte van de echte pinnen. De footprint komt zo uit ps2x2pico. Aan de verbindingen verandert niets: alleen de nummers verschillen. **Soldeer de kabel volgens de tabel hierboven, niet volgens de nummers in de opdruk.**

| Opdruk op de print | Echte pin van de mini-DIN |
|---|---|
| 1 - GND | 2 |
| 2 - DATA2 | 1 |
| 3 - CLK | 4 |
| 4 - CS | 3 |

Een kabel van v1.0, met CS erin, past ook. Pin 3 komt alleen bij de Pi als JP7 dicht is.

**ACC-pin 8 (13,8 V) nergens aansluiten.** Meet de kabel door voordat je hem aansluit. De 470 Ω-serieweerstanden zitten op de print.

**Verbind pin 11 en 12 van de ACC-stekker met elkaar**, met een kort draadje in de stekker zelf (de heartbeat-lus). De print heeft er geen jumper voor. **Zonder dit draadje stuurt de radio geen scopebeelden**, ook als de rest klopt: de SCOPE-LED blijft dan knipperen.

De kabel doormeten, met de Pi uit en de ACC-stekker uit de radio:

| ACC-stekker | Naar | Goed is |
|---|---|---|
| 5 (CLOCK) | pin 12 van de header | ongeveer 470 Ω |
| 4 (DATA 2) | pin 38 van de header | ongeveer 470 Ω |
| 2 (GND) | pin 14 van de header | bijna 0 Ω |
| 11 | ACC-pin 12 | bijna 0 Ω |
| 8 (13,8 V) | alle andere pinnen | geen verbinding |

Op de Pi, met JP5 en JP6 op 1-2 (zoals geleverd): CLOCK op pin 12 (GPIO 18), DATA 2 op pin 38 (GPIO 20), GND via de GND-pinnen van de header. Dat is op elke Pi hetzelfde: een Pi 3, 4 of Zero 2 W leest ze met zijn audiopoort, een Pi 5 met zijn PIO. Pi-pinnen 35 en 40 blijven vrij (audiopoort/PCM).

## RFI-filter

Per lijn (CLOCK en DATA 2), vanaf de connector:

| Onderdeel | CLOCK | DATA 2 | Waarom |
|---|---|---|---|
| ESD-diode naar GND (PESD3V3L1BA) | D5 | D6 | vangt ontladingen en pieken op, vóór ze de GPIO bereiken |
| 47 pF C0G naar GND | C12 | C13 | leidt HF direct bij de connector af naar de massa van de afscherming |
| ferrietkraal 0805 in serie | FB2 | FB3 | dempt vooral 6 m, 2 m en hoger |
| 470 Ω in serie | R2 | R1 | stroombegrenzing, en met de 33 pF een laagdoorlaat |
| 33 pF C0G naar GND | C14 | C15 | laagdoorlaat van ongeveer 10 MHz aan de kant van de Pi |

Het signaal van de radio is ongeveer 2 MHz. Het filter maakt de flanken iets trager, voor clock en data gelijk, zodat hun onderlinge timing blijft. De ingangen van de Pi hebben hysterese. **Getest op 2 januari 2027 met een radio en een Pi 5:** de scope komt goed binnen, met alle onderdelen van het filter geplaatst. Nog niet getest tijdens zenden en op een Pi 3, 4 of Zero 2 W. Komt er geen scope binnen, controleer dan eerst de lus tussen ACC-pin 11 en 12 en de kabel; het filter is de laatste verdachte. Dan kun je C14 en C15 weglaten of kleiner nemen, bijvoorbeeld 15 pF. De mini-DIN-afscherming ligt aan GND; de beide GND-vlakken zijn met veel vias verbonden.

## Voeding

13,8 V → zekering F1 (3 A traag) → ompoolbeveiliging Q1 (DMP3099L of AO3407A) → TVS D2 (18 V) → ferriet FB1 → C1 47 µF → TPS54340 → 5,16 V op GPIO-pin 2 en 4. Groene LED D4 = 5 V aanwezig.

| Onderdeel | Waarde | Waarom |
|---|---|---|
| U1 | TPS54340DDA (HSOP-8, PowerPAD) | 42 V, 3,5 A; PowerPAD met thermische vias naar het GND-vlak boven (het enige kopervlak) |
| R10 (RT) | 150k (E12) | schakelfrequentie ongeveer 640 kHz |
| R5 / R6 (EN) | 220k / 33k (E12, 1 %) | start boven ongeveer 9 V (8,9 V), stopt onder ongeveer 8 V (8,0 V); de EN-drempel van 1,1–1,3 V spreidt dat tot 8,0–9,9 V en 7,1–8,9 V |
| R7 / R8 (FB) | 120k / 22k (E12, 1 %) | 0,8 V × (1 + 120/22) = 5,16 V; met de spreiding van de referentie (0,792–0,808 V) 5,03–5,30 V |
| R11 / C16 / C17 | 12k / 6n8 / 47p | compensatie, kantelfrequentie ongeveer 25 kHz |
| C5 | 100 nF | bootstrap |
| L1 | 4,7 µH, PISM afgeschermd, 12,7 × 10 mm | rimpelstroom ongeveer 1,1 A bij 13,8 V; kies een spoel met minstens 4,5 A verzadigingsstroom |
| D7 | MBRS340 (B34), SMC | vrijloopdiode, 40 V 3 A |
| C2, C3, C4 | 2× 2,2 µF/50 V + 100 nF, 0805 | ingang, direct bij VIN en GND |
| C7–C10, C18 | 5× 22 µF/10 V X5R, 0805 | uitgang |

De waarden zijn berekend volgens de datasheet, niet afgelezen van het voorbeeldbordje. C11 (Cff) blijft leeg.

- **Gebruik niet tegelijk de USB-C-voeding van de Pi:** via GPIO is er geen beveiliging tegen terugvoeden.
- De converter levert maximaal ongeveer 3,5 A (v1.1: 4 A). Een Pi 5 die via de GPIO gevoed wordt, beperkt de USB-poorten tot 600 mA samen; voor de USB-kabel naar de radio is dat genoeg.
- De buck schakelt op ongeveer 640 kHz. De harmonischen kunnen op HF hoorbaar zijn; de ingangsfilter en het compacte schakelgebied helpen, maar controleer het op je eigen ontvanger.

## Fan (afbreekdeel)

- **Afbreekdeel:** geen sleuf. Het deel zit direct vast aan de print. De breeklijn is één rij muizenbeten over de hele breedte (65 mm): 80 gaatjes van 0,5 mm op 0,8 mm, met een lijn op de silkscreen aan beide kanten. Zonder fan breek je het deel eraf en vijl je de rand glad. Het afbreekdeel heeft geen koper. Op het vaste deel blijft het GND-vlak 0,6 mm van de breeklijn af. De sporen onder de header naar pin 31 en 33 liggen 0,9 mm van de lijn.
- **Fan:** 40 × 40 mm, 5 V, 4-draads PWM, op de bovenkant. Luchtgat Ø37 mm, vier gaten van 3,4 mm op 32 mm voor de fan-schroeven. H5 en H6 (M3, 3,2 mm) vallen op de twee verre gaten van de Pi.
- **J4 (JST-XH, 4-polig, B4B-XH-A)** zit op de bovenkant van het vaste deel, links naast de header. De pinnen, vanaf de header gerekend:

| J4 | Fan | Naar |
|---|---|---|
| 1 | GND | GND |
| 2 | +5 V | de 5,1 V-voeding |
| 3 | tacho | 1k (R18) naar pin 31 (GPIO 6); zet in software de interne pull-up aan |
| 4 | PWM | Q2 (2N7002) als open-drain, gate via R16 (100 Ω) aan pin 33 (GPIO 13, PWM1) |

- **De PWM is omgekeerd:** GPIO 13 hoog trekt de PWM-lijn laag. R17 (100k) houdt de gate laag zolang de Pi uit staat of opstart, en dan draait de fan op vol toeren. De 5 V-pull-up in de fan komt zo nooit op de GPIO.
- **De software regelt de fan** op de CPU-temperatuur: uit tot 55 °C, dan 30 % en oplopend tot vol toeren bij 70 °C, met 3 °C hysterese. Op een Pi 3, 4 en Zero 2 W gaat dat met hardware-PWM op 25 kHz: de installer zet `dtoverlay=pwm,pin=13,func=4` in `config.txt`. Een Pi 5 schakelt de fan voorlopig alleen aan en uit, tot de PWM daar getest is. Het toerental (tacho) en de temperatuur staan in `/api/status` onder `hat`. Instellen kan in `[hat]` in `piscu-lan.toml`.
- **Status-LED's:**
  - SCOPE (GPIO 22): aan met een goed scopesignaal, knippert zonder signaal of bij slechte data, uit als de scope is uitgeschakeld.
  - LAN/WIFI (GPIO 27): aan met een kabel, elke twee seconden twee korte pulsen met alleen Wi-Fi, uit zonder netwerk.
  - BT (GPIO 17): aan zolang er een apparaat via Bluetooth verbonden is.
  - PWR zit direct op de 5 V.

## Mechanica (controleer dit vóór je bestelt)

- De print steekt op de 40-pins header met een **2×20 female header van 8,5 mm** (onderkant), met **afstandhouders van 11 mm** op de twee gaten naast de header (H1, H2). Die gaten zijn 3,2 mm (M3), maar de gaten in de Pi zelf zijn 2,75 mm: door de Pi past alleen M2.5. Een M2.5-afstandhouder met schroef past ook in de 3,2 mm-gaten van de HAT, met wat speling.
- **De print loopt tot aan de header**: de rand ligt 7 mm vanaf de rand van de Pi, net achter de header. Op die lijn begint direct het afbreekdeel, dat tot de verre rand van de Pi loopt (y = 7 tot 56 mm).
- **Fan-positie:** het midden van de fan staat op 29,5 mm vanaf de kant van H1 en 32 mm vanaf de headerkant, ongeveer boven de SoC van een Pi 3, 4 en 5. Controleer dat op je eigen Pi. Onder het afbreekdeel liggen de camera- en display-connectoren: een lintkabel daar kan in de weg zitten.
- **Twee M3-gaten (H3, H4) aan de rand aan de verre kant**, om de print op afstandsbussen in een behuizing vast te zetten. H3 zit achter op x = 4,0, y = −31,5; H4 voor op x = 66,5, y = −31,5, naast de DC-bus (mm, in het assenstelsel van `scripts/placement.py`). Het gat is 3,2 mm. Binnen 4 mm van het midden zit geen onderdeel en op geen van beide lagen koper, ook geen GND. Een afstandsbus van 7 mm ligt dus op kaal epoxy en kan geen kortsluiting maken met het chassis.
- Het uitstekende deel met de connectoren is 35,5 mm lang. Met H3 en H4 hangt het niet meer alleen aan de header.
- **Alle onderdelen zitten op de onderkant**, naast de Pi (niet erboven). De hoogste zijn C1 (7,7 mm) en L1 (6,0 mm); dat past onder de 11 mm.
- De mini-DIN en de DC-jack hangen aan de onderkant van het uitstekende deel. De voorkant zit op ongeveer 87,5 mm vanaf de gaten-kant van de Pi (Pi-print 85 mm + ongeveer 2 mm uitsteek van de poorten). De plaats staat in `scripts/placement.py`: J2 op x = 80,55, J3 op x = 73,7. Pas die aan als je poorten anders uitsteken.
- **DC-bus J3 is een DC-005** (5,5/2,1 mm, drie platte pinnen) met sleufgaten (KiCad-footprint `BarrelJack_Horizontal`). De voorkant ligt 13,8 mm voor de middenpin, gelijk met de voorkant van de mini-DIN. Leg de footprint naast je eigen bus: niet elke DC-005 heeft precies dezelfde pinafstanden.
- **Afstand tot de poorten:** het midden van de mini-DIN ligt 14,5 mm buiten de rand van de Pi, de rand van zijn behuizing ongeveer 7 mm. Controleer met je eigen stekkers dat de mini-DIN-stekker en een USB- of LAN-stekker naast elkaar passen.
- De mini-DIN-footprint (Kycon KMDGX-6S-BS) is gebaseerd op een bestaande, geproduceerde print (ps2x2pico, MIT-licentie). De afschermingslipjes zijn hier gemetalliseerd en aan GND gelegd. De gaten kloppen met de Kycon-tekening KMDGX-xS-BS (rev C6); de padnummers zijn gespiegeld, zie de tabellen bij J2.

## Controle (KiCad 10.0.3, 2 januari 2027)

- Verbindingen: gelijk aan het eerder gegenereerde ontwerp; alleen waarden en teksten zijn veranderd.
- ERC: 0 fouten, 1 waarschuwing (het symbool van J2 wijkt af van dat in de bibliotheek).
- DRC: 0 fouten, 0 niet-verbonden pads. Over blijven 7 waarschuwingen over de opdruk: 4 lijnen van de connectoren die tot de bordrand lopen, en de namen van R12, R13 en R14, die deels over een soldeervlak vallen.
- De vergelijking van print en schema geeft 23 meldingen over pinnen die nergens op aangesloten zijn (20 van J1, 2 van J2, 1 van J3). Die hebben geen gevolgen.
- Getest op een gebouwde print met een Pi 5: de vier LED's en het ontvangen van de scope.
- **De nieuwe voeding is nog niet gebouwd of gemeten.**
