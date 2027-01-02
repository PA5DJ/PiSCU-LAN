# Plan: plugin voor de SPE Expert-eindtrap

Status: **het opnameprogramma (fase 1) en het protocol (fase 2) zijn er.** Een echte 1.3K-FA (firmware `22_10_24_A_V3`, derde serie) is op 2 januari 2027 uitgelezen in STANDBY;
de status, het hoofdscherm en alle menu's kloppen. Toetsen zijn nog niet verstuurd.
De plugin met het paneel **Bedienen** (fase 3) is er, getest met een nagemaakte versterker: `plugins/amplifier.py`. Gemaakt en bijgewerkt op 2 januari 2027.

Doel: de SPE Expert-eindtrappen, meerdere typen, bedienen en instellen vanuit de webpagina, zoals SPE's programma `Term_1.3K_USB`:
het hele scherm van de versterker, alle toetsen en de lampjes. Daarnaast een eigen, rustig paneel met de meters en de knoppen die je tijdens het werken gebruikt.

## Wat bekend is

Uit SPE's *Application Programmer's Guide* rev. 1.1 (1.3K en 2K):

- USB of RS-232, niet tegelijk. 8N1, tot 115200 baud; de versterker past zich aan.
- Pakket naar de versterker: `55 55 55`, aantal bytes, de bytes, som modulo 256. Terug: `AA AA AA`, met een bevestiging die de toets herhaalt.
- Toetsen `01` t/m `11`: INPUT, BAND-, BAND+, ANT, L-, L+, C-, C+, TUNE, OFF, POWER, DISPLAY, OPERATE, CAT, links, rechts, SET. Verlichting `82`/`83`.
- Status met `90`, meerdere keren per seconde: type, standby/operate, RX/TX, geheugenbank, ingang, band, antenne en tuner, RX-antenne, vermogensstand, vermogen, SWR voor en na de tuner,
  spanning, stroom, temperaturen, waarschuwing en alarm.
- Instellen via het menu staat er **niet** in: daarvoor verwijst SPE naar zijn eigen programma.

Uit twee open projecten, niet van SPE ([MacExpert](https://github.com/vu2cpl/macexpert-spe), MIT, en [AetherSDR](https://github.com/aethersdr/AetherSDR), GPL-3):

- Met `80` stuurt de versterker zijn scherm: 371 bytes, met 8 regels van 40 tekens en per kolom welke regels omgekeerd zijn. Daarmee werkt ook het menu.
- Inschakelen gaat niet met een opdracht maar met de lijnen DTR en RTS van de poort (RTS een seconde hoog).
- Ze spreken elkaar tegen over de tekens, de lampjes in het scherm en of `80` één scherm geeft of blijft sturen. De opname laat zien: één vraag geeft één scherm, en een teken is ASCII min 32.
  Per kolom zegt een byte welke regels omgekeerd zijn. De lijnen, pijlen en tekens van de menu's zijn overgenomen uit afbeeldingen van SPE's programma (`GLYPHS` in `plugins/spe.py`).
  Van de twee bytes vooraan is alleen het lampje SET bekend (`F8` uit, `D8` aan). Nog niet: TUNE en AL in die bytes, en de vormen van het logo en de onderste regels van het hoofdscherm.

## Typen

| Type | Meldt zich als | Verbinding | Verschillen |
|---|---|---|---|
| 1.3K-FA | `13K` | USB of RS-232, tot 115200 | geheugenbank A/B, 4 antennes, t/m 4 m |
| 1.5K-FA | `15K` | idem | als de 1.3K, meer vermogen. Staat niet in SPE's handleiding, wel gemeld door de open projecten |
| 2K-FA | `20K` | idem; RS-232 vanaf een bepaald serienummer | 6 antennes, t/m 6 m, geen geheugenbank, drie temperaturen |
| 1K-FA | meldt geen type | alleen RS-232, 9600 | **ander protocol**: 30 bytes status, twee vermogensstanden, inschakelen door DTR hoog te houden, geen schermkopie bekend |

- De eerste drie delen één protocol. De plugin leest het type uit de status en past zich aan: schaal van de meters, aantal antennes, banden, temperaturen en vermogensstanden. Er hoeft niets gekozen te worden.
- De **1K-FA** kies je zelf in de instellingen, want aan de lijn is hij niet veilig te herkennen: de reeks die een nieuwer type inschakelt, kan een 1K-FA juist uitschakelen. Hij krijgt een eigen fase.
- Een type dat de plugin niet kent, laat alleen de status en het scherm zien tot het is toegevoegd.

## Hoe het wordt

**Aansluiting.** Met een USB-kabel aan de Pi. De poort kies je in de instellingen, zoals bij de rotor; de poort van de radio staat er niet tussen. SPE's programma kan dan niet tegelijk verbonden zijn.
Een versterker aan een andere computer of seriële server (TCP) kan later.

**Pagina.** Drie delen, over de hele breedte:

1. **Bedienen**: groot vermogen, SWR, stroom en temperatuur; OPERATE/STANDBY, vermogensstand, antenne, ingang, band en TUNE; waarschuwingen en alarmen in gewone woorden.
2. **Scherm van de versterker**: precies wat op de versterker staat, met alle toetsen van het voorpaneel eronder. Hiermee stel je ook alles in. De toetsen van het toetsenbord werken mee als je dat aanzet.
3. **Log** van wat er verstuurd en gemeld is.

Later, als de basis goed is: vermogen en SWR van de eindtrap in **Rig control**, en een waarschuwing daar bij een alarm.

## Veiligheid

- **Nooit vanzelf**: PiSCU-LAN zet de versterker niet uit zichzelf aan, niet in OPERATE en begint geen TUNE, ook niet na een herstart of als de verbinding terugkomt.
- **OPERATE en TUNE** alleen na een druk op de knop. Na een opdracht wordt de status nagelezen; gaat de stand niet om, dan zegt de pagina dat en wordt er niet opnieuw gestuurd.
- **Tijdens zenden** geen andere antenne, band, ingang of vermogensstand, en geen TUNE. STANDBY mag altijd. De versterker heeft zijn eigen beveiligingen; die blijven gewoon werken en zijn de echte bescherming.
- **In een menu** van de versterker doen de toetsen iets anders; INPUT is bij DISPLAY SETTINGS zelfs **fabrieksinstellingen**. Het paneel vraagt daarom voor elke toets het scherm op, en weigert als het lampje SET brandt.
- **De poort blijft open**, ook als de versterker uit staat, zodat DTR en RTS niet steeds opnieuw bewegen.
- **Aan en uit** vragen om een bevestiging. Het openen of sluiten van de poort verandert DTR en RTS, en dat kan de versterker schakelen of "POWER SWITCH HELD BY REMOTE" geven. Gemeten met een 1.3K-FA
  aan een Windows-pc: twee keer openen en sluiten met beide lijnen laag deed niets, hij bleef aan en in STANDBY. Op de Pi, waar de lijnen bij het openen heel even hoog gaan, moet dat nog
  gemeten worden, voordat de plugin de poort zelf opent bij het starten.
- **Geen verbinding, geen stand**: oude waarden worden grijs en blijven niet staan alsof ze nog gelden.
- Het uploaden van firmware komt er niet in.

## Fasen

| Fase | Wat | Klaar als |
|---|---|---|
| 1 | **Opname** van de echte versterker: status, scherm en bevestiging, en de stand van DTR/RTS. Alleen lezen, in STANDBY, zonder zendvermogen | er een opname is van een paar schermen, met een foto ernaast |
| 2 | Protocol en een nagemaakte versterker voor de tests. Status en toetsen zijn er (`plugins/spe.py`); het scherm wacht op de opname | de tests kloppen met de opname |
| 3 | Plugin met de poort, de status en het paneel **Bedienen**. Gebouwd; nog te proberen met de echte, en op de Pi | meters en knoppen werken met de nagemaakte, daarna met de echte |
| 4 | **Scherm van de versterker** met alle toetsen | het menu kan helemaal vanaf de pagina |
| 5 | Aan- en uitschakelen | getest met de echte versterker, met iemand erbij |
| 6 | De oude **1K-FA**, met zijn eigen protocol (SPE's specificatie rev. 2.0) | getest met een nagemaakte, en met een echte als er iemand een heeft |
| 7 | Gegevens in Rig control, handleiding en schermafbeeldingen | |

Fase 1 leest alleen, maar het openen van de poort kan de versterker al beïnvloeden. Doe die dus met de versterker in STANDBY of uit, en zonder aangesloten zendvermogen.

### De opname maken

`tools/spe-record/record.py` vraagt alleen de status (`90`) en het scherm (`80`), drukt op geen enkele toets, en stopt als de versterker niet in STANDBY staat. Het draait op een Windows-pc met Python
en pyserial; dat is ook beter dan op de Pi, want Linux zet DTR en RTS bij het openen van een poort heel even hoog.

1. Zet de versterker in STANDBY, zorg dat niemand kan zenden, en sluit SPE's eigen programma.
2. `python tools/spe-record/record.py` laat de seriële poorten zien; `python tools/spe-record/record.py COM5` begint op die poort.
   Hebben twee poorten dezelfde naam (kan met Bluetooth), geef dan het serienummer van de USB-chip in plaats van de naam.
3. Kies op de versterker zelf steeds een ander scherm, maak er een foto van en typ er een naam voor. Een stuk of zes is genoeg: het hoofdscherm, SETUP, een paar menu's daaronder, en een met een lampje aan.
4. Schrijf op of de versterker bij het begin of het einde iets deed, en welke firmware erop staat.

## Keuzes

- Eigen code, op basis van SPE's handleiding en de opname. Wordt er toch iets overgenomen, dan alleen uit het MIT- of GPL-3-project en met vermelding; PiSCU-LAN is zelf GPL-3.
- Per type staat in de handleiding of het met een echte versterker getest is. Wat alleen met een nagemaakte is getest, heet ook zo.

## Nog te beantwoorden

1. Er is een 1.3K-FA om mee te testen, met firmware `22_10_24_A_V3`. Zijn er nog andere typen?
2. Wordt hij met USB aan de Pi aangesloten, of staat hij bij een andere computer? (Voor de opname maakt dat niet uit.)
3. Moet de plugin ook kunnen in- en uitschakelen, of is OPERATE/STANDBY genoeg?
