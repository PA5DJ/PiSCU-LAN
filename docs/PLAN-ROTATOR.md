# Plan: plugin Rotator control, met VOACAP-kaart

Status: plan van 2 januari 2027. **Fase 1, 2, 3, 4 en 6 zijn gebouwd**, met daarbij een volledige platte kaart naast het kompas. De rotor en PathFinder via TCP zijn alleen getest met nagemaakte tegenhangers, nog niet met echte. Van fase 4 en 5 staan "Best direction", de koppeling met logboek en FT8 en het ophalen van de zonnevlekken nog open. Gelezen: PathFinder (firmware 1.4, Linux-server, Windows- en Android-app) en ShackAssistant (`PLAN-VOACAP.md`
en `Helpers/Voacap`). Er is niets uitgevoerd en geen rotor aangestuurd. Wat een schatting is, staat erbij.

## 1. Kort

- **Nieuwe plugin "Rotator"**, uit tot je hem aanzet, met een eigen pagina. Begint met **Yaesu GS-232A en GS-232B** op een USB-poort van de Pi. Dat is ook het
  protocol van de PathFinder-interface, dus die werkt meteen mee.
- **De pagina is een kompas met de wereldkaart eronder**, met je eigen station in het midden. Klik op een plek en de antenne draait erheen.
- **VOACAP komt als kleurlaag op diezelfde kaart**: waar maak je nu kans, op de band van de radio en in de richting waarin de antenne staat.
- **De VOACAP-server draait op de Pi zelf** (besluit van PA5DJ, 2 januari: *"voacap server moet op de pi zelf"*). De rekenkern van ShackAssistant wordt omgezet naar C
  en draait als apart proces met lage voorrang, los van geluid en PTT. De browser tekent alleen.
- Zes fasen. Na fase 2 is de rotor bruikbaar, na fase 4 staat VOACAP op de kaart.

## 2. Aansturing (GS-232)

9600 baud 8N1 als standaard, instelbaar, want een echte Yaesu-interface kan anders staan. Elk commando eindigt op CR.

| Doel | Commando | Opmerking |
|---|---|---|
| Stand vragen | `C` of `C2` | A antwoordt `+0123` of `+0123+0045`, B `AZ=123` of `AZ=123 EL=045`. Beide vormen altijd herkennen. |
| Naar een azimut | `M123` | Ook bij B. PathFinder's Linux-server stuurt bij B altijd `W`; bij een rotor zonder elevatie is `M` zuiverder. |
| Azimut en elevatie | `W123 045` | Alleen met elevatie aan. |
| Links, rechts, op, neer | `L` `R` `U` `D` | Draait door tot er een stop komt. |
| Stop | `S` (alles), `A` (azimut), `E` (elevatie) | |

Uit de firmware van PathFinder, belangrijk voor de bouw:

- **Een tweede `L` of `R` in dezelfde richting stopt de motor.** Een ingehouden toets mag het commando dus nooit herhalen.
- **Handmatig draaien kent daar geen tijdslimiet.** Valt de browser weg, dan moet de Pi zelf stoppen.
- Het bereik is 0-359 of 0-450 graden, afhankelijk van de instelling in de interface. Dat wordt een instelling van de plugin.
- Foutmeldingen beginnen met `>>ERROR<<`; die komen op de pagina en in het log.

**Geen antwoord is geen 0 graden.** PathFinder's Linux-server meldt bij een leesfout azimut 0. De plugin toont dan "no answer", houdt de laatste stand grijs en
stuurt geen nieuw draaicommando.

## 3. Veiligheid

- **STOP werkt altijd**, gaat voor alles en wacht nergens op, ook niet op de radio.
- **Dodemansknop** bij links/rechts/op/neer: draait zolang je de toets vasthoudt. Loslaten, een verborgen pagina of een weggevallen verbinding geeft een stop, zoals bij PTT.
- "Ga naar" mag doorlopen als je de pagina sluit; de interface stopt zelf op de ingestelde stand.
- **Bewaking:** verandert de stand een aantal seconden niet terwijl hij hoort te draaien, dan stop en een melding (rem, kabel of potmeter).
- Instelbaar: een sector waar hij niet in of doorheen draait (bijvoorbeeld een mast in de weg).
- De poort van de radio wordt nooit aangeboden of geopend. Dat regelt `plugins/bcd.py` al; dezelfde keuzelijst wordt gebruikt.
- De rotor draait niet vanzelf mee. Alleen jij laat hem draaien. Draaien tijdens zenden mag, want dat is bij een rotor gewoon; een vinkje kan het verbieden.

## 4. De pagina

- **Kompas** met de huidige stand (naald), het doel (stippellijn) en de openingshoek van de antenne. Bij 450 graden ook zichtbaar in welke slag hij staat.
- **Kaart** onder het kompas: azimutaal rond je eigen locator, met greyline. De kaart van PathFinder (Natural Earth, publiek domein, 365 kB) kan zo mee.
- **Bediening:** klikken op de kaart, graden intypen, een call of locator intypen, korte of lange weg, voorkeuzes, links/rechts en een grote STOP.
- **Elevatie** als tweede meter, alleen als die aan staat.
- **Vanuit de rest van PiSCU-LAN:** "Turn antenna" bij een station in het logboek en in FT8, met de locator die er al is. Een kleine stand met STOP in Rig control.
- Op de telefoon: kompas boven, toetsen eronder, STOP altijd in beeld.

De eigen plek komt uit het gekozen logboek (locator), of uit een veld in de plugin als er geen logboek is.

## 5. VOACAP

ShackAssistant heeft sinds 29 december een rekenkern in C#, getoetst tegen de uitvoer van de Fortran: 3600 van 3600 en 9724 van 9724 waarden goed.
Die hoeft dus niet opnieuw uitgezocht te worden, alleen omgezet.

- **Een eigen programma in C**, `piscu-voacap`, dat de installer op de Pi bouwt. `gcc` staat er al voor de scope. Geen Fortran nodig, niets van buiten te installeren.
- **Apart proces, laagste voorrang**, op hooguit de helft van de kernen, en er draait er nooit meer dan een. Geluid, scope en PTT gaan altijd voor.
- **Eerst een grove kaart (10 graden), dan de fijne (2 graden).** Een nieuwe vraag van dezelfde pagina breekt de oude af; die van een andere pagina wacht op zijn beurt. Antwoorden blijven bewaard, dus terug naar een vorige band is direct.
- **Snelheid op een Pi is nog niet gemeten.** Op de pc kost de fijne kaart in C ongeveer 2 s op een kern. Schatting voor de Pi 5: enkele seconden; voor een Pi 3 of
  Zero 2 W: tientallen seconden. Blijkt dat te traag, dan krijgen die een grovere kaart.
- **Server:** de webpagina vraagt de kaart op bij de Pi. Andere programma's op het netwerk (zoals HamClock) kunnen later ook, maar dat staat dan standaard uit en
  het formaat moet eerst uitgezocht worden.

- **Wat je ziet:** de hele wereld in Good, Fair, Small en None, met dezelfde grenzen als in ShackAssistant (75, 40 en 10%). Geen percentages als belofte:
  VOACAP geeft een maandgemiddelde, niet "de band is nu open".
- **Volgt vanzelf** de band en mode van de radio, en de echte stand van de rotor. Andere band, mode of uur kiezen kan met de hand. 80 tot en met 10 m; op 160 en 6 m
  blijft de kaart leeg, met de reden erbij.
- **Antenne opgeven:** setups met dezelfde velden als in ShackAssistant (dipool, beam met gain en F/B, vertical, loops, hoogte, vermogen, kabelverlies, ruis).
  Bij een beam op de rotor komt de richting uit de rotor.
- **"Best direction":** de plugin kan laten zien in welke richting nu de meeste kans ligt. Hij draait daar niet vanzelf heen.
- **Zonnevlekken:** de NOAA-lijst tot eind 2030 gaat mee, dus het werkt zonder internet. Ophalen (hooguit eens per week) is een vinkje, standaard uit.
- **VOACAP werkt ook zonder rotor.** De kaart kan met een vaste antenne gebruikt worden.

**Licentie.** PiSCU-LAN is openbaar en GPL-3. De Swift-versie waar de C#-kern uit komt is CC0, dus dat past. De C# zelf is van jou en niet openbaar. Het
omgezette deel komt wel openbaar te staan; de eigen toevoegingen van ShackAssistant (beam-patroon en loops) dus ook. De tekst van NTIA gaat mee.

## 6. Hoe het in de plugins past

De huidige pluginlaag is gemaakt voor antenneschakelaars: poort A/B, banden, "niets schakelen tijdens zenden". Een rotor past daar niet in.

- De rotor staat daarom los van `plugins/manager.py`, met een eigen instellingenbestand. Aan de code van de Genius en Meister is niets veranderd. Alleen de lijst
  onder Configuration, Plugins is gedeeld.
- Nieuw: `plugins/gs232.py` (protocol, kent geen web), `plugins/rotator.py` (grenzen, bewaking, dodemansknop), `static/rotator.js`, en later `native/piscu-voacap.c`.
- Protocol en besturing los van elkaar, zodat er later andere typen bij kunnen.

## 7. Fasen

1. **Protocol en plugin, zonder kaart.** Splitsen van de pluginlaag, GS-232A/B, instellingen, stand, draaien, STOP, bewaking. Getest met een nagemaakte interface
   die zich als PathFinder gedraagt, ook met storing, geen antwoord en een weggevallen browser.
   *Daarna jij: met een echte rotor of je GS232-simulator op de Pi.*
2. **Kompas en kaart.** Klikken om te draaien, korte/lange weg, greyline, telefoon.
3. **VOACAP-kern in C, als server op de Pi.** Zelfde toetsgevallen als in ShackAssistant (4279 waarden) en dezelfde eis: binnen 1 van het laatste cijfer. Snelheid meten op een echte Pi, ook
   terwijl het geluid loopt: er mag geen hapering bij komen.
4. **Kleurlaag en antennesetups** op de kaart, gekoppeld aan radio en rotor. Met, op verzoek van PA5DJ (2 januari):
   - een eigen schuif voor de doorzichtigheid van de VOACAP-kleuren, naast die van de greyline (die er al is);
   - een bandkeuze: "Volgt de radio" (standaard), of met de hand 80, 60, 40, 30, 20, 17, 15, 12 of 10 m. Kiezen verandert niets aan de radio.
5. **Koppelingen:** "Turn antenna" in logboek en FT8, stand en STOP in Rig control, zonnevlekken ophalen.
6. **Verbinden met een PathFinder-server op het netwerk** (verzoek van PA5DJ, 2 januari), als keuze naast de USB-poort. TCP 7373, met wachtwoord; de server zegt zelf of er
   elevatie is en wat de locator is. Dezelfde beveiligingen, maar:
   - bij een leesfout meldt de Linux-server 0 graden. Een sprong naar precies 0 wordt daarom pas geloofd als de volgende stand hem bevestigt;
   - valt het netwerk weg, dan kan de Pi niet meer stoppen: de pagina zegt dat, en de server stopt een vastgehouden toets niet zelf;
   - het wachtwoord gaat onversleuteld over het netwerk en blijft op de Pi, zoals bij de antenneschakelaars.
7. **Later, alleen als je het wilt:** de PathFinder-apps via de Pi laten werken, andere rotorprotocollen.

Elke fase krijgt zijn eigen tests, handleiding en commit.

## 8. Uitgangspunten (akkoord van PA5DJ, 2 januari)

1. De rotorinterface zit met USB **aan de Pi**.
2. Een rotor tegelijk.
3. Elevatie wordt meegebouwd maar staat standaard uit.
4. De VOACAP-server draait op de Pi zelf.
5. De omgezette VOACAP-code mag openbaar op GitHub staan, met het beam-patroon en de loops van ShackAssistant.

## 9. Nog niet zeker

- Een echte Yaesu GS-232A/B is niet getest. `C2`, `M`, `W`, `A`, `E`, `S` en de antwoorden van de **A** kloppen met de
  [handleiding van de GS-232A](https://www.qsl.net/on7eq/pdf/GS232A.pdf). De vorm van de **B** komt uit PathFinder; de handleiding daarvan was niet te openen.
- De rekentijden op de Pi zijn schattingen: fase 3 is gebouwd, maar daar nog niet gemeten, ook niet terwijl het geluid loopt.
- Sommige interfaces op basis van een Arduino herstarten als de poort opengaat. De plugin wacht daarop en houdt de poort open.
