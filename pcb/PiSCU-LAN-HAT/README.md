# PiSCU-LAN HAT v1.1

Opsteekprint voor de Raspberry Pi (3B+, 4, 5 en Zero 2 W) voor het project [PiSCU-LAN](https://github.com/PA5DJ/PiSCU-LAN):

- **Mini-DIN-6 (J2)** voor de scope-kabel naar de 13-pins ACC-aansluiting van de FTDX10/FTDX101, met een **RFI-filter** per signaallijn
- **13,8 V DC-ingang (J3)** met een step-down naar 5,1 V (LMR33640, max. 4 A), die de Pi voedt via GPIO-pin 2/4
- **Koelvenster** boven de SoC, naast de header: ruimte en lucht voor een koeler of de Active Cooler
- Beide connectoren zitten **aan de onderkant van een uitstekend deel** en komen naast de USB/LAN-poorten van de Pi uit, met de voorkant ongeveer gelijk aan die poorten

Gemaakt en gecontroleerd met KiCad 10.

## Wat is er anders dan v1.0

- **Eén bedrading voor elke Pi**, zoals PiSCU-LAN sinds versie 0.2.0 werkt: CLOCK naar pin 12 (GPIO 18), DATA 2 naar pin 38 (GPIO 20). De soldeerjumpers JP1–JP3 en R3 (CS) zijn weg; CS (mini-DIN 4) wordt niet meer gebruikt.
- **RFI-filter** op CLOCK en DATA 2 (zie hieronder).
- **Koelvenster** van 49 × 37 mm boven de SoC. CLOCK en DATA lopen nu in de strook tussen de header en het venster; de tekst staat op de rand eronder.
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
| `scripts/` | Python-scripts waarmee alles gegenereerd is (`design.py` = onderdelen en netlijst, `placement.py` = plaatsing) |

Alles opnieuw maken en controleren, met KiCad 10 geïnstalleerd: `sh scripts/make.sh` (in Git Bash). Het script maakt schema en print, controleert de netlijst, draait ERC en DRC, en maakt daarna de gerbers, BOM, PDF en renders.

## Mini-DIN-6 aansluiting (J2) en kabel

| Mini-DIN | Signaal | ACC 13-pin (radio) |
|---|---|---|
| 1 | GND | 2 |
| 2 | DATA 2 | 4 |
| 3 | CLOCK | 5 |
| 4 | CS: niet gebruikt, op de print los | (6) |
| 5 | CNT TX (heartbeat van de radio) | 12 |
| 6 | CNT RX | 11 |
| behuizing | GND | – |

Een kabel van v1.0, met CS erin, past ook: pin 4 doet op deze print niets.

**ACC-pin 8 (13,8 V) nergens aansluiten.** Meet de kabel door voordat je hem aansluit. De 470 Ω-serieweerstanden zitten op de print.
De heartbeat-lus (ACC 11↔12) zit op de print via JP4 (standaard gesloten). Wil je de lus liever in de stekker maken, snijd JP4 dan door.

Op de Pi: CLOCK op pin 12 (GPIO 18), DATA 2 op pin 38 (GPIO 20), GND via de GND-pinnen van de header. Dat is op elke Pi hetzelfde: een Pi 3, 4 of Zero 2 W leest ze met zijn audiopoort, een Pi 5 met zijn PIO. Pi-pinnen 35 en 40 blijven vrij (audiopoort/PCM).

## RFI-filter

Per lijn (CLOCK en DATA 2), vanaf de connector:

| Onderdeel | CLOCK | DATA 2 | Waarom |
|---|---|---|---|
| ESD-diode naar GND (PESD3V3L1BA) | D5 | D6 | vangt ontladingen en pieken op, vóór ze de GPIO bereiken |
| 47 pF C0G naar GND | C12 | C13 | leidt HF direct bij de connector af naar de massa van de afscherming |
| ferrietkraal 0805 in serie | FB2 | FB3 | dempt vooral 6 m, 2 m en hoger |
| 470 Ω in serie | R2 | R1 | stroombegrenzing, en met de 33 pF een laagdoorlaat |
| 33 pF C0G naar GND | C14 | C15 | laagdoorlaat van ongeveer 10 MHz aan de kant van de Pi |

Het signaal van de radio is ongeveer 2 MHz. Het filter maakt de flanken iets trager, voor clock en data gelijk, zodat hun onderlinge timing blijft. De ingangen van de Pi hebben hysterese. Dit filter is nog **niet met een radio getest**. Komen er te weinig of geen frames binnen, plaats C14 en C15 dan eerst niet (of kleiner, bijvoorbeeld 15 pF). De mini-DIN-afscherming ligt aan GND; de beide GND-vlakken zijn met veel vias verbonden.

## Voeding

13,8 V → zekering F1 (3 A traag) → ompoolbeveiliging Q1 → TVS D2 (18 V) → ferriet FB1 → LMR33640 (400 kHz) → 5,1 V op GPIO-pin 2 en 4. EN zit vast aan VIN. Groene LED D4 = 5 V aanwezig.

- **Gebruik niet tegelijk de USB-C-voeding van de Pi:** via GPIO is er geen beveiliging tegen terugvoeden.
- Een Pi 5 die via de GPIO gevoed wordt, beperkt de USB-poorten tot 600 mA samen. Voor de USB-kabel naar de radio is dat genoeg. Met `usb_max_current_enable=1` in `config.txt` kan het hoger, maar de converter levert maximaal 4 A.
- De buck schakelt op 400 kHz. De harmonischen kunnen op HF hoorbaar zijn; de ingangsfilter en het compacte schakelgebied helpen, maar controleer het op je eigen ontvanger.

## Mechanica (controleer dit vóór je bestelt)

- De print steekt op de 40-pins header met een **2×20 female header van 8,5 mm** (onderkant), met **M2.5-afstandhouders van 11 mm** op de vier standaardgaten.
- **Koelvenster:** x 8–57 mm, y 10–47 mm vanaf de hoek van de Pi met pin 1 (de gaten-kant). Het ligt boven de SoC van de Pi 4 en 5. Een Active Cooler of heatsink krijgt daar vrij lucht en mag erin uitsteken. Controleer de hoogte met je eigen koeler.
- De mini-DIN en de DC-jack hangen aan de onderkant van het uitstekende deel. De voorkant zit op ongeveer 87,5 mm vanaf de gaten-kant van de Pi (Pi-print 85 mm + ongeveer 2 mm uitsteek van de poorten). De plaats staat in `scripts/placement.py`: J2 op x = 80,55, J3 op x = 73,3. Pas die aan als je poorten anders uitsteken.
- **Afstand tot de poorten:** het midden van de mini-DIN ligt 14,5 mm buiten de rand van de Pi, de rand van zijn behuizing ongeveer 7 mm. Controleer met je eigen stekkers dat de mini-DIN-stekker en een USB- of LAN-stekker naast elkaar passen.
- De onderkant van de mini-DIN komt ongeveer 1–2 mm onder de bovenkant van de Pi-print. Controleer de hoogte met de echte connector en je behuizing, bijvoorbeeld in de 3D-viewer van KiCad (*View → 3D Viewer*).
- De mini-DIN-footprint (Kycon KMDGX-6S-BS) is gebaseerd op een bestaande, geproduceerde print (ps2x2pico, MIT-licentie). De afschermingslipjes zijn hier gemetalliseerd en aan GND gelegd. **Leg de footprint naast de actuele datasheet** voordat je bestelt.

## Controle (KiCad 10.0.3)

- Netlijst schema ↔ ontwerp (`design.py`): 0 verschillen.
- ERC: 0 meldingen.
- DRC, met controle tegen het schema: 0 fouten, 0 niet-verbonden pads, schema en print gelijk. Over blijven 4 waarschuwingen: B.Silkscreen-lijnen van de connectoren die tot de bordrand lopen.
