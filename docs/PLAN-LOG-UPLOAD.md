# Plan: QSO's uit het logboek op de Pi rechtstreeks uploaden

Status: plan van 30 december 2026, op 31 december gebouwd (`web/upload.py`, `web/services.py`). Alleen getest met nagemaakte diensten: er is nergens
echt ingelogd en geen QSO verstuurd. Wat anders is geworden dan hieronder staat:

- **Club Log doet toch mee** (PA5DJ, 31 december). De oude API met App Password en API-sleutel is volgens Club Log
  [niet beschikbaar voor nieuwe projecten](https://clublog.org/support/knowledgebase/legacy-api/uploads-and-adif/how-to-upload-qsos-in-real-time/). PiSCU-LAN gebruikt de
  [nieuwe API](https://clublog.org/support/knowledgebase/rest-api/uploads-and-adif/how-to-upload-qsos-in-real-time/) met een token dat de gebruiker zelf maakt:
  Club Log, Settings, API, Create token. Een programmasleutel is dan niet nodig.
- **De gegevens komen bij een SQL-logboek uit de Station Setup van ShackAssistant** op de server. Alleen het Club Log-token staat op de Pi.
  Bij een logboek op de Pi staat alles in `/var/lib/piscu-lan/uploads.json` (0600), met de knop **Uploads…** op de logboekpagina in plaats van een eigen tabblad.
- **Het SQL-logboek is geen bestemming in deze wachtrij:** de Pi werkt er rechtstreeks in (`web/shackassistant.py`).
- **Geen twee minuten wachten:** een QSO gaat meteen weg na het loggen, zoals bij ShackAssistant (PA5DJ, 31 december).
- Nog niet gemaakt: **Check** zonder QSO, oudere QSO's uploaden, verbeteren en verwijderen bij de dienst, en de uploadstatus in de ADIF-export.

Het gaat om QRZ.com, HRDLog.net en eQSL.cc, en later om het SQL-logboek van ShackAssistant als vierde bestemming. Uploaden is een optie bovenop het QSO-log op de Pi, dat een aparte sessie
op `ft8-test` maakt. Alles staat standaard uit.

Dit plan gaat uit van `src/piscu_lan/web/logbook.py` zoals dat er op 30 december stond, nog niet gecommit: SQLite in
`/var/lib/piscu-lan/logbook.db`, meerdere logboeken met elk een eigen call, een vaste `uid` per QSO, en QSO's in elke mode, met de hand gelogd of via FT8/FT4. FT8 vraagt een
Pi 4 of later; het uploaden zelf niet.

## 1. Samenvatting

- **Het kan bij alle drie, één QSO tegelijk, zonder iets van ons ertussen.** De Pi maakt zelf een uitgaande
  HTTPS-verbinding: geen port forwarding, geen eigen server, en voor deze drie geen extra Python-pakketten.
- **QRZ kost de gebruiker geld:** toevoegen via de API vraagt een abonnement op XML-niveau of hoger.
- **Dubbele uploads zijn het grootste risico.** De diensten herkennen een dubbel QSO vooral aan de tijd, en
  ShackAssistant neemt bij het inlezen `TIME_OFF` als tijd van het QSO. Hetzelfde QSO krijgt daardoor twee tijden en kan
  dubbel in een logboek komen (hoofdstuk 6).
- **Advies:** wie het QSO logt, uploadt het. De Pi uploadt wat op de Pi gelogd is, ShackAssistant wat daar gelogd is.
- **Het SQL-logboek van ShackAssistant** past in dezelfde wachtrij en is de veiligste koppeling: beide gebruiken een `uid` van 32 tekens, de Pi schrijft
  zelf de begintijd, en ShackAssistant uploadt niet wat het van de server ophaalt (hoofdstuk 6).

## 2. De drie diensten

| | QRZ.com | HRDLog.net | eQSL.cc |
|---|---|---|---|
| Adres | `https://logbook.qrz.com/api` | `https://robot.hrdlog.net/NewEntry.aspx` | `https://www.eQSL.cc/qslcard/ImportADIF.cfm` |
| Eén QSO direct | ja | ja, alleen zo | ja |
| Nodig van de gebruiker | API-sleutel van het logboek | call en uploadcode | call en wachtwoord, soms QTH-nickname |
| Waar te krijgen | QRZ, bij de API-pagina van het logboek | per e-mail na registratie | het gewone eQSL-account |
| Abonnement | **ja**, XML of hoger | niet genoemd | niet genoemd |
| Programmasleutel | nee | nee | nee |
| Verwijderen via de API | ja | ja | niet beschreven |

Bij alle drie vraagt de **gebruiker** de gegevens zelf aan. PA5DJ hoeft namens PiSCU-LAN niets aan te vragen.

### 2.1 QRZ.com

Bron: de [QRZ Logbook API Developer Guide](https://www.qrz.com/docs/logbook/QRZLogbookAPI.html) (maart 2025) en de
[API-pagina voor gebruikers](https://www.qrz.com/docs/logbook30/api) (14 december 2026).

- **Verzoek:** POST met `KEY`, `ACTION=INSERT` en `ADIF` (één record). Onbekende velden worden geweigerd.
- **Sleutel:** hoort bij één logboek, en een logboek bij precies één call: `PA5DJ` en `PA5DJ/P` zijn er twee. De sleutel
  geeft volledige lees- en schrijfrechten. De eigenaar van het logboek moet het abonnement hebben.
- **Regels:** een herkenbare User-Agent van hoogstens 128 tekens is verplicht, bijvoorbeeld `PiSCU-LAN/0.2.2`. Een algemene
  naam kan tot beperkingen leiden. Er staan geen aantallen in, en ook niets over blokkeren na mislukte pogingen.

| Antwoord | Betekenis |
|---|---|
| `RESULT=OK` met `LOGID` of `LOGIDS` | toegevoegd; de tekst noemt het ene veld, het voorbeeld het andere, dus beide lezen |
| `RESULT=REPLACE` | een bestaand QSO is overschreven (alleen met `OPTION=REPLACE`) |
| `RESULT=FAIL` met `REASON` | geweigerd |
| `RESULT=AUTH` | te weinig rechten: sleutel of abonnement |

- **Dubbel** heeft geen eigen code. In de praktijk komt `FAIL` met "Unable to add QSO to database: duplicate"
  ([Log4OM-forum](https://forum.log4om.com/viewtopic.php?p=26420)); dat staat niet in de officiële tekst.
- **Verbeteren:** `OPTION=REPLACE`. Let op: dat overschrijft ook een bevestigd QSO, dat dan weer onbevestigd is tot QRZ opnieuw
  een match vindt.
- **Verwijderen:** `ACTION=DELETE` met het `LOGID`, zonder weg terug. Volgens de
  [FAQ](https://www.qrz.com/docs/logbook30/faq) kan een bevestigd QSO dat voor een award telt niet weg.
- **Controleren zonder QSO:** `ACTION=STATUS`.

### 2.2 HRDLog.net

Bron: de [HRDLOG.NET Preliminary Specification, revisie 3](http://www.iw1qlh.net/projects/hrdlog/HRDLognet_3.pdf) van de
maker, IW1QLH. Die is van **31 mei 2011**; iets nieuwers is niet gevonden.

- **Verzoek:** POST met `Callsign`, `Code`, `ADIFData` en eventueel `App` (programmanaam). Verplicht in het record:
  `QSO_DATE`, `TIME_ON`, `CALL`, `BAND`, `MODE`. Tijden in UTC.
- **Code:** de uploadcode uit de e-mail, [niet het wachtwoord](http://www.hrdlog.net/docs/Autoupload.aspx).
- **HTTPS:** de specificatie noemt alleen `http://`. ShackAssistant gebruikt met succes `https://`. PiSCU-LAN doet alleen
  HTTPS, zonder terugval, anders gaat de code leesbaar over de lijn.
- **Regels:** geen aantallen, blokkade of aanmelding van programma's beschreven. Wel het advies om bij geen antwoord nog een
  paar keer te proberen.

| Antwoord (XML) | Betekenis |
|---|---|
| `<insert>1</insert><id>...</id>` | toegevoegd |
| `<insert>0</insert>` | dubbel |
| `<error>Unknown user</error>` | call of uploadcode fout |
| `<error>Unable to find QSO</error>` | bij verbeteren of verwijderen: niet gevonden |

- **Dubbel** = zelfde eigenaar, `CALL`, `QSO_DATE` en `TIME_ON`. Eén seconde verschil is dus volgens de tekst een nieuw QSO.
- **Verbeteren en verwijderen:** `Cmd=UPDATE` of `Cmd=DELETE`, met in `ADIFKey` het oude QSO (`CALL`, `QSO_DATE`, `TIME_ON`).
- FT8 mag als mode, maar staat niet in de lijst van modes die HRDLog in zijn statistiek meetelt.

### 2.3 eQSL.cc

Bron: [ImportADIF.txt](https://www.eqsl.cc/qslcard/ImportADIF.txt) (1 maart 2026) en de
[ADIF Content Specs](https://www.eqsl.cc/qslcard/ADIFContentSpecs.cfm).

- **Verzoek:** POST met een ADIF-bestand in `Filename` en de velden `EQSL_USER` en `EQSL_PSWD`. Het kan ook in de URL, maar
  dan staat het wachtwoord daarin. PiSCU-LAN gebruikt dus alleen de POST.
- **Er is geen API-sleutel of apart wachtwoord voor programma's.** De Pi moet het echte eQSL-wachtwoord bewaren.
- **Verplicht:** `QSO_DATE`, `TIME_ON` (alleen uren en minuten tellen), `CALL`, `MODE`, `BAND` of `FREQ`, en `<EOR>`. Zonder
  `<EOR>` stopt de verwerking zonder melding. FT4 gaat als `MODE=MFSK`, `SUBMODE=FT4`.
- **`MY_GRIDSQUARE` niet meesturen:** die moet precies gelijk zijn aan het eQSL-profiel.
- **Meer accounts met dezelfde call:** `APP_EQSL_QTH_NICKNAME` kiest het juiste.
- **Regels:** geen aantallen of blokkade beschreven. Bij onderhoud komt HTTP 500 of 503, of `Error:` met het woord "down".

| Antwoord (HTML) | Betekenis |
|---|---|
| `Result: 1 out of 1 records added` | toegevoegd |
| `Bad record: Duplicate` | dubbel |
| `Warning: ... Bad Callsign`, `Bad Mode`, `Bad Band/Freq` | geweigerd |
| `Error: No match on eQSL_User/eQSL_Pswd` | login fout |

- **Verbeteren of verwijderen via de API is niet beschreven.** Dat moet de gebruiker op de website doen, en het tegenstation
  kan de eQSL dan al gezien hebben.
- **Controleren zonder QSO:** eQSL biedt een pagina met de datum van de laatste upload (`DisplayLastUploadDate.cfm`), met call en
  wachtwoord. Hoe die precies antwoordt is nog niet bekeken, en gegevens in de URL willen we niet. Uitzoeken in stap 5.

### 2.4 Modes

Het logboek bewaart modes zoals ADIF: SSB met `USB` of `LSB` als submode, CW, FT8, en FT4 als submode van MFSK. Zo gaan ze ook weg.

| Dienst | Let op |
|---|---|
| eQSL | neemt al deze combinaties aan; een onbekende mode geeft `Bad Mode` en het QSO is geweigerd |
| HRDLog | neemt elke waarde aan; de statistiek kent SSB, USB, LSB, CW, RTTY en andere, maar niet FT8 |
| QRZ | geen lijst in de API-beschrijving |

Rapporten zijn bij SSB en CW `59` en `599`, bij FT8 en FT4 een getal in dB. Ze gaan ongewijzigd mee.

## 3. Wat ShackAssistant doet, en wat we overnemen

Alleen gelezen, niets veranderd.

| | ShackAssistant | PiSCU-LAN |
|---|---|---|
| Moment | direct na het loggen | uit een wachtrij, die een herstart overleeft |
| Geen verbinding | HRDLog probeert drie keer, de andere niet; het QSO blijft daarna liggen | later vanzelf opnieuw |
| Login geweigerd | upload van eQSL en HRDLog gaat uit | overnemen, voor alle drie |
| Antwoord lezen | bij HRDLog en eQSL een aparte functie | overnemen: zo is het zonder netwerk te testen |
| Dubbel bij QRZ | telt als fout | telt als klaar |
| eQSL | GET met het wachtwoord in de URL | POST |
| Uploadstatus per QSO | alleen eQSL | alle drie |

## 4. Instellingen en geheimen

### 4.1 In het webpaneel

Een nieuw tabblad **Log upload** onder Configuration, zichtbaar als er een logboek is. Bovenaan kies je het logboek; elk logboek heeft zijn
eigen gegevens. Dat past bij de diensten: een QRZ-sleutel hoort bij één call, en een logboek op de Pi ook. Per dienst één kader:

- *Upload to ...* (standaard uit), met de call van het logboek erbij. Bij eQSL ook de QTH-nickname, bij HRDLog en eQSL een andere
  gebruikersnaam als die niet gelijk is aan de call;
- het geheim, als leeg veld met ernaast **Saved** of **Not set**. Leeg laten bij het opslaan houdt het oude;
- **Check** (test zonder een QSO te sturen, waar dat kan) en **Remove** (wist de gegevens van de dienst);
- één regel met uitleg en een link naar de plek waar je de sleutel krijgt. Bij QRZ ook: abonnement nodig.

Bovenaan staat de waarschuwing over ShackAssistant (hoofdstuk 6). De gegevens gelden voor iedereen die op de Pi mag inloggen.

De teksten in het paneel zijn Engels, zoals de rest van de webinterface.

### 4.2 Bewaren op de Pi

- **Eigen bestand:** `/etc/piscu-lan/uploads.json`, eigenaar `piscu`, rechten `0600`, in één keer vervangen zoals `logins.json`. Niet in
  `piscu-lan.toml`: dat bestand stuurt iemand eerder op als hij om hulp vraagt.
- **Geen versleuteling, en dat eerlijk zeggen.** De Pi moet de gegevens zonder hulp kunnen lezen, dus een sleutel zou ernaast staan. Wie de
  SD-kaart heeft of root is, kan ze lezen. Een QRZ-sleutel geeft toegang tot één logboek. Bij eQSL is het het echte wachtwoord. Advies in het paneel: gebruik dat nergens anders.
- **Nooit terug naar de browser.** De API geeft alleen `"saved": true`, ook geen deel van het geheim.
- **Alleen via HTTPS op te slaan** (of op de Pi zelf). De webinterface stuurt HTTP al door; de server weigert het hier ook.
- **Nooit in het logboek.** Het paneel laat de laatste 300 logregels zien. Er komt dus alleen in te staan: dienst, call van het
  tegenstation, uitslag. Nooit een verzoek of URL. Elk antwoord gaat eerst door een functie die de geheimen weghaalt, ook als ze
  URL-gecodeerd zijn, en wordt ingekort.
- **Doorverwijzingen niet volgen**, zodat gegevens nooit naar een ander adres gaan. Certificaten altijd controleren.
- **Reset to defaults** en het verwijderen van een logboek wissen ook de gegevens en de wachtrij die erbij horen.

## 5. Wachtrij

### 5.1 Opslag

Het QSO-log blijft de bron. De uploadstatus komt als extra tabel in dezelfde database, met één regel per QSO en dienst. Zo gaan het QSO en
zijn plek in de wachtrij in één keer op schijf, en kan een stroomstoring er niet een van de twee kwijtraken:

`uid, service, state, tries, next_try, message, remote_id, sent, updated`

- `uid`: het vaste nummer dat het log elk QSO al geeft.
- `remote_id`: `LOGID` of het HRDLog-nummer, nodig om later te kunnen verbeteren of verwijderen.
- `sent`: de waarde van `changed` op het moment van versturen. Is `changed` later, dan is het QSO daarna veranderd.

De geheimen komen **niet** in deze database, want die kan iemand als back-up kopiëren of doorsturen.

De service mag nu alleen in `/etc/piscu-lan` schrijven. Voor `/var/lib/piscu-lan` is `StateDirectory=piscu-lan` in de systemd-unit nodig. Dat
heeft het QSO-log zelf ook nodig en stond er op 30 december nog niet in.

### 5.2 Verloop

1. Het QSO wordt eerst in het log opgeslagen en komt daarna in de wachtrij van elke dienst die aan staat. Uploaden kan het
   loggen dus nooit ophouden of laten mislukken. Een ADIF-import gaat **niet** vanzelf de wachtrij in.
2. Het wacht **twee minuten**. In die tijd kan de gebruiker een verkeerde call of rapport nog verbeteren of het QSO weghalen. Vooral bij eQSL telt
   dat, want daar is er geen weg terug via de API.
3. Er is één taak per dienst, met één verzoek tegelijk en minstens 5 seconden ertussen. Een trage dienst houdt de andere niet op.
4. Het verzoek draait in een aparte thread met een time-out van 15 seconden, zodat PTT-bewaking, audio en scope doorlopen.
5. Alleen versturen als de klok van de Pi gelijk is gezet. Zonder juiste tijd klopt het QSO niet, en HTTPS vaak ook niet.
6. `station` in het QSO moet gelijk zijn aan de call van het logboek. Anders wordt het niet verstuurd, met uitleg.

### 5.3 Uitslagen en opnieuw proberen

| Uitslag | Status | Daarna |
|---|---|---|
| toegevoegd of bijgewerkt | `done` | klaar |
| dubbel | `duplicate` | klaar |
| geen verbinding, time-out, 5xx, "down" | `waiting` | na 1, 5, 15 en 60 minuten, daarna elk uur |
| 429 | `waiting` | na `Retry-After` |
| QSO geweigerd | `refused` | niet vanzelf; na verbeteren of met een knop |
| login geweigerd | QSO blijft `waiting` | **hele dienst op pauze** tot de gegevens veranderd zijn |
| onbekend antwoord | `refused` | na drie op een rij gaat de dienst op pauze |

- **De pauze staat op schijf.** Een herstart of update mag niet opnieuw met een foute login beginnen, want een dienst kan dat als misbruik zien.
- **Na nieuwe gegevens** gaat eerst één QSO. Lukt dat, dan volgt de rest.
- **Een time-out is onzeker:** het QSO kan al binnen zijn. Opnieuw sturen met precies hetzelfde record hoort dan "dubbel" te geven, en dat is goed.
- **Na zeven dagen zonder succes** stopt het proberen; het QSO krijgt een knop **Try again**.
- **Dienst aanzetten** geldt alleen voor QSO's vanaf dat moment. Oudere gaan pas mee na **Upload older QSOs**, met het aantal erbij en een
  bevestiging.

### 5.4 Wat er verstuurd wordt

Eén functie maakt het record: `STATION_CALLSIGN`, `CALL`, `QSO_DATE`, `TIME_ON` (met seconden), `BAND`, `FREQ`, `MODE`/`SUBMODE`, `RST_SENT`,
`RST_RCVD`, `GRIDSQUARE`. De modes staan in 2.4. Dit is een eigen functie: `to_adif` in het log schrijft ook `TIME_OFF` en `MY_GRIDSQUARE`. eQSL krijgt alleen de velden die het gebruikt.

## 6. Dubbele uploads met ShackAssistant

### 6.1 Het probleem

In de code van ShackAssistant:

- Uploaden gebeurt bij het **zelf loggen** en bij QSO's die **live via UDP** binnenkomen (WSJT-X, N1MM).
- Een **ADIF-import** in het logboekvenster start geen upload. Een latere bulk-upload neemt die QSO's wel mee.
- De UDP-ingang luistert alleen op de pc zelf (`127.0.0.1`). De Pi kan daar dus niet rechtstreeks heen.
- **Uit een SQL-logboek op de server** haalt ShackAssistant nieuwe QSO's vanzelf op. Dat start **geen** upload.
- **Bij het inlezen van ADIF wint `TIME_OFF` van `TIME_ON`**, zowel via UDP als uit een bestand. De upload stuurt die eindtijd daarna als `TIME_ON`. De datum
  blijft die van het begin, dus rond middernacht UTC klopt ook die niet.

Een QSO duurt vaak een minuut of langer, in elke mode. Sturen beide programma's het, dan verschilt de tijd en herkennen de diensten het niet:

| Dienst | Ziet als dubbel | Zelfde tijd | Begin- en eindtijd |
|---|---|---|---|
| HRDLog | exact dezelfde `TIME_ON` | herkend | **dubbel in het logboek** |
| QRZ | tijd op de [minuut](https://www.arrl.org/news/qrz-logbook-now-offering-reciprocal-confirmation-credit-and-lotw-download) (volgens ARRL) | herkend | dubbel bij een andere minuut |
| eQSL | niet precies beschreven; bewaart uren en minuten | herkend | waarschijnlijk dubbel bij een andere minuut |

### 6.2 De oplossing

1. **Wie logt, uploadt.** Alles staat uit, en bovenaan de pagina staat: *"Does another program also upload the QSOs you log here? Then leave the
   service off."*
2. **Zelfde tijd in elk record.** De ADIF voor ShackAssistant laat `TIME_OFF` en `QSO_DATE_OFF` weg zolang ShackAssistant de eindtijd voorrang geeft.
   **De export schrijft ze nu wel.** Komt er toch een dubbele upload, dan is de tijd gelijk en hoort de dienst hem te herkennen.
3. **Uploadstatus meegeven.** ADIF heeft er velden voor: `QRZCOM_QSO_UPLOAD_STATUS` en `HRDLOG_QSO_UPLOAD_STATUS` met hun
   datums, en `EQSL_QSL_SENT`. PiSCU-LAN zet `Y` na `done` of `duplicate`.
4. **ShackAssistant slaat bij een bulk-upload over wat al `Y` is.** Dat is een aparte wijziging daar: nu kent het alleen de eQSL-status.

**Welke combinaties veilig zijn:**

| Gebruik | Uploads op de Pi | Uploads in ShackAssistant |
|---|---|---|
| Alleen PiSCU-LAN | aan | niet van toepassing |
| QSO's van de Pi gaan naar het SQL-logboek | aan | aan, voor wat daar gelogd wordt |
| QSO's van de Pi gaan als ADIF-bestand over | aan | aan, voor wat daar gelogd wordt |
| Doorgeven via een weg die ShackAssistant als nieuw QSO logt (UDP) | **uit** | aan |

Bij het tweede en derde geval geldt: geen bulk-upload van deze QSO's in ShackAssistant tot punt 4 klaar is. HRDLog en QRZ horen dubbelen bij een gelijke tijd
wel te herkennen, maar daar willen we niet op leunen.

### 6.3 Het SQL-logboek van ShackAssistant als bestemming

Het netwerklogboek van ShackAssistant is een MariaDB-server met één database per logboek. In de wachtrij is het een gewone extra `service`, met een eigen
taak, status en pauze. Alleen het versturen is anders: geen HTTPS, maar een rij in de tabel `qso`.

- **Zelfde `uid`.** Beide programma's gebruiken 32 hexadecimale tekens, en `uid` is daar uniek. Een tweede poging na een time-out kan dus nooit een
  dubbele rij geven. De tijd speelt hier geen rol.
- **Schrijven zoals ShackAssistant het doet:** in één transactie eerst de teller in `seq` ophogen, dan de rij met dat nummer in `change_seq`. Zonder die
  teller zien de andere machines het QSO niet. `origin` wordt de naam van de Pi.
- **Alleen toevoegen.** Staat de `uid` er al, dan is het klaar, ook als het QSO daar gewist is (`deleted=1`). Een verbetering in ShackAssistant mag nooit
  door de Pi overschreven worden. Verbeteringen op de Pi doorsturen is een latere stap.
- **Omzetten:** `start` wordt `date` en `time`, de frequentie van Hz naar MHz, `callsign`, `band` en rapporten blijven gelijk. Hoe ShackAssistant SSB en FT4
  in `mode` en `submode` bewaart, moet bij het bouwen gelijk worden getrokken.
- **De Pi verandert nooit de tabellen.** Klopt `schema` in `meta` niet met wat we kennen (nu 1), of ontbreekt een kolom, dan gaat de bestemming op pauze.
- **Geen contestlogboeken:** daar deelt ShackAssistant serienummers uit.
- **Land, DXCC en zones** vult ShackAssistant bij een ADIF-import zelf in. Bij een rechtstreekse rij gebeurt dat **niet**: ophalen van de server vult niets aan. Dat vraagt een
  kleine wijziging in ShackAssistant, of een landenlijst op de Pi.
- **Inloggen:** server, database, gebruiker en wachtwoord, in hetzelfde afgeschermde bestand. Advies: een eigen databasegebruiker voor de Pi die in die ene
  database alleen mag lezen, toevoegen en bijwerken.
- **Extra pakket nodig:** Python kan zelf geen MariaDB aan. PyMySQL is klein, zuiver Python en heeft een MIT-licentie. Het enige extra pakket in dit plan.
- **Alleen binnen het eigen netwerk.** De verbinding is niet vanzelf versleuteld.

## 7. Wat de pagina laat zien

- **Per QSO** in de loglijst kleine labels: `QRZ`, `HRD`, `eQSL`, en later `SA` voor het SQL-logboek. Alleen diensten die aan staan, of waar het QSO al heen is.

| Label | Betekenis |
|---|---|
| grijs, klokje | wacht, met het tijdstip van de volgende poging |
| groen, vinkje | toegevoegd |
| groen, `=` | stond er al |
| rood, `!` | geweigerd; aanklikken geeft de reden, **Try again** en **Skip** |
| streepje | overgeslagen of veranderd na verzenden |

Er staat altijd een teken bij, zodat het niet alleen van kleur afhangt.

- **Per dienst** bovenaan het log één regel: *HRDLog: 3 waiting*, *QRZ: paused, key refused*, met een link naar de instellingen.
- Een fout geeft geen venster over de bediening heen. Tijdens een QSO mag niets in de weg zitten.
- De labels horen bij de loglijst, dus ook bij SSB en CW. Ze gaan mee met de verbinding waarover de pagina het logboek toch al ververst; geen extra websocket.

**Veranderen na het uploaden:** in de eerste versie wordt het label een streepje met *Changed after upload*, en de gebruiker verbetert het bij de dienst zelf.
Verbeteren en verwijderen via de API komt later (stap 9).

## 8. Opbouw van de code

| Bestand | Inhoud |
|---|---|
| `src/piscu_lan/web/upload.py` | wachtrij, taken, pauze en pogingen |
| `src/piscu_lan/web/services.py` | drie diensten: een verzoek maken en een antwoord lezen, beide zonder netwerk te testen |
| `src/piscu_lan/web/shackassistant.py` | later: het SQL-logboek als bestemming (PyMySQL) |
| `src/piscu_lan/web/app.py` | paden `/api/uploads` (lezen, opslaan), `/check`, `/retry`, `/skip`, allemaal na inloggen |
| `src/piscu_lan/web/static/` | tabblad en labels |
| `src/piscu_lan/web/logbook.py` | de tabel met de uploadstatus |
| `deploy/piscu-lan.service` | `StateDirectory=piscu-lan` |

Alle drie de diensten geven dezelfde uitkomst: `added`, `duplicate`, `refused`, `login`, `later`, met een korte tekst, een nummer en een wachttijd.
Uploaden gebruikt `urllib` uit Python zelf, zoals de controle op updates.

## 9. Testen

Alles tegen **nagemaakte servers op `127.0.0.1`**. Een test die een ander adres probeert te bereiken, moet mislukken.

- **Antwoorden lezen:** elk antwoord uit hoofdstuk 2 letterlijk, plus leeg, afgekapt, HTML in plaats van JSON, en onzin.
- **Verzoek:** juiste velden, herkenbare User-Agent bij QRZ, niets geheims in de URL, `&`, `#`, `+`, `<` en `é` in een wachtwoord.
- **Wachtrij:** herstart midden in een verzoek, geen verbinding en weer terug, time-out nadat de server het QSO al had, `Retry-After`, wachttijden met een
  nagemaakte klok, volgorde.
- **Foute login:** precies één verzoek, daarna geen enkel meer, ook niet na een herstart.
- **Logboeken:** een QSO gaat alleen met de gegevens van zijn eigen logboek weg; een import stuurt niets.
- **Geheimen:** opslaan en daarna elk API-antwoord, elke websocketmelding, elke logregel en elke foutmelding doorzoeken op het geheim. Bestandsrechten `0600`.
- **Doorverwijzing** naar een andere server: niet gevolgd, niets verstuurd.
- **Modes:** SSB (USB en LSB), CW, FT8 en FT4 bij elke dienst.
- **SQL-logboek:** twee keer dezelfde `uid`, een daar gewist QSO, een ander schema en een server die wegvalt. Tegen een nagemaakte verbinding, daarna tegen
  een losse testdatabase, nooit tegen een echt logboek.
- **Dubbel:** hetzelfde QSO twee keer aan de nagemaakte server, en het record dat naar ShackAssistant gaat heeft dezelfde tijd.
- **Radio:** PTT-bewaking en audio lopen door terwijl alle drie de servers niet antwoorden.

**Daarna echt, pas na toestemming van PA5DJ:**

| Dienst | Testen zonder het eigen log |
|---|---|
| HRDLog | call `TEST`, code uit de specificatie |
| eQSL | testaccount `TEST-SWL`, gegevens in `ImportADIF.txt` |
| QRZ | geen testaccount gevonden; met een echt QSO in het eigen logboek |

## 10. Volgorde van werken

Elke stap is los te bouwen, te testen en te bekijken.

0. **Klaar op 2026-12-30** (`Logbook.changed`, `to_adif(end=False)`, `StateDirectory`). **Eerst nodig van de logboek-sessie:** het logboek afgemaakt en gecommit, `StateDirectory`, en een seintje bij toevoegen, veranderen en verwijderen
   dat een import kan onderscheiden van een gelogd QSO.
1. **Antwoorden en verzoeken** van de drie diensten, zonder netwerk. Hier is nog niets van te zien.
2. **Wachtrij** met een nagemaakte dienst: herstart, pogingen, pauze.
3. **Geheimen en instellingen:** bestand, API, tabblad.
4. **HRDLog** als eerste dienst, met het testaccount: eenvoudig, en verbeteren en verwijderen kan. Labels in het log.
5. **eQSL**, met het testaccount.
6. **QRZ**, met een echt QSO. Heeft PA5DJ geen abonnement, dan blijft dit "niet op echt getest" in de README.
7. **ShackAssistant-SQL** als bestemming, na het logboek zelf en na de keuze over DXCC. Staat los van stap 4 tot 6 en mag ook eerder.
8. **ShackAssistant aanpassen**, in dat project: uploadstatus lezen en bij ADIF `TIME_ON` gebruiken.
9. **Later, als er vraag naar is:** oudere QSO's uploaden, en verbeteren of verwijderen via de API bij QRZ en HRDLog.

Handleiding en README gaan per stap mee.

## 11. Beslissingen voor PA5DJ

| # | Vraag | Advies |
|---|---|---|
| 1 | Wie uploadt als je ook ShackAssistant gebruikt? | **Wie het QSO logt.** ShackAssistant uploadt niet wat het uit het SQL-logboek ophaalt, dus de Pi moet zijn eigen QSO's uploaden. |
| 2 | Alle drie de diensten in de eerste uitgave? | **Nee: HRDLog eerst**, daarna eQSL en QRZ. |
| 3 | eQSL aanbieden, terwijl de Pi het echte wachtwoord moet bewaren? | **Ja**, standaard uit en met een duidelijke waarschuwing. |
| 4 | Wachten voor het uploaden? | **Twee minuten**, vast. Geen extra instelling. |
| 5 | Gegevens per Pi, per logboek of per gebruiker? | **Per logboek**: elk logboek heeft een eigen call, en een QRZ-sleutel ook. |
| 6 | Oudere QSO's vanzelf meesturen bij het aanzetten? | **Nee**, alleen later met een eigen knop. |
| 7 | Verbeteren en verwijderen via de API in de eerste versie? | **Nee.** Wel vanaf het begin de nummers bewaren, zodat het later kan. |
| 8 | Mag ShackAssistant worden aangepast (status lezen, `TIME_ON` gebruiken)? | **Ja, als aparte opdracht.** Tot dan laat de export naar ShackAssistant `TIME_OFF` weg. |
| 9 | Testen met de testaccounts van HRDLog en eQSL? | **Ja, na stap 3.** |
| 10 | Rechtstreeks in het SQL-logboek van ShackAssistant schrijven? | **Ja, alleen toevoegen**, als aparte stap na het logboek. |
| 11 | Wie vult land, DXCC en zones in bij die QSO's? | **ShackAssistant**, want dat heeft de landenlijst al. |

## 12. Wat niet zeker is

- De limieten van QRZ, HRDLog en eQSL: niets over gevonden. De 5 seconden tussen verzoeken is een eigen keuze.
- De tekst bij een dubbel QSO op QRZ en de tekst bij een foute sleutel: pas zeker bij een echte test.
- De specificatie van HRDLog is van 2011. ShackAssistant werkt er in de praktijk mee, dus de basis klopt nog.
- Hoe eQSL precies bepaalt dat een QSO dubbel is.
- Hoe ShackAssistant zich gedraagt bij een SQL-rij zonder land en DXCC: alleen in de code bekeken, niet geprobeerd.

## 13. Los hiervan: ShackAssistant

- `AppCredentials.cs`, met de Club Log-sleutel, wordt door Git bijgehouden. Wordt die repository openbaar, dan [verwijdert Club Log de sleutel](https://clublog.org/support/knowledgebase/legacy-api/access-and-limits/api-keys/) en
  werkt de Club Log-upload in ShackAssistant niet meer.
- De oude Club Log-API werkt nog voor bestaande programma's, en een einddatum is niet gevonden. Overstappen op tokens haalt ook de sleutel uit het programma.
