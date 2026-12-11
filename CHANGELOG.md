# Changelog

Alle wichtigen Änderungen an dieser Integration. Format angelehnt an [Keep a Changelog](https://keepachangelog.com/de/1.1.0/).

## [0.20.0] - 2026-12-12

Rechnung zur Terminbuchung: Sobald ein Kunde seine Tage gebucht hat, legt die Integration aus dem Angebot die Rechnung an. Sie übernimmt die Positionen des Angebots, trägt die gebuchten Tage in die Beschreibung des Stundensatzes ein, rechnet bei getrennten Tagen die zusätzlichen Anreisen als eigene Positionen dazu und ist sechs Wochen vor dem ersten Kurstag fällig.

### Neu
- **Rechnung bei der Buchung:** Im Einstellungsbereich *Terminbuchung* wählst du, was bei einer Buchung geschieht: *Aus*, *Entwurf in Lexware anlegen* (vorgegeben) oder *Fertige Rechnung anlegen*. Die Rechnung entsteht als Folgebeleg des Angebots in Lexware und läuft danach wie jede andere Rechnung: Der Testmodus der Rechnungen gilt auch hier (dann nur ein löschbarer Entwurf), der Ablauf *Freigabe in Home Assistant* wird beachtet, die Rechnungsmail folgt den Einstellungen der Rechnungsmails, ein von Hand fertiggestellter Entwurf wird erkannt, und in der Übersicht steht sie als *Inhouse-Schulung*. Ein Code ohne Angebot (zum Beispiel von Hand in Wix angelegt) bekommt keine Rechnung; der Termin kommt trotzdem in den Kalender. Schlägt die Rechnung fehl, bleibt der Termin bestehen, du bekommst eine Meldung, und die Rechnung lässt sich mit *Bestellung erneut versuchen* neu anstoßen.
- **Gebuchte Tage auf der Rechnung:** In der Beschreibung der Themenposition (dem Stundensatz-Artikel) steht eine Zeile *Termine: …* mit den zusammengefassten Tagen, zum Beispiel *09.–10.01. und 12.01.2027*. Das Leistungsdatum der Rechnung ist der erste gebuchte Tag.
- **Zusatzkosten bei getrennten Tagen als eigene Positionen:** Bucht der Kunde getrennte Tage und enthält das Angebot eine Anreise mit Übernachtung, entsteht für jede weitere Anreise eine eigene Position mit dem Kilometer-Artikel (die Strecke des Angebots, mal Zahl der weiteren Anreisen) und, bei hoher Anfahrt, eine mit dem Spesen-Artikel. Beide nutzen die Artikel und Preise aus Lexware, es muss kein neuer Artikel angelegt werden. Der Gesamtbetrag der Zusatzpositionen entspricht dem Betrag, den der Kunde auf der Buchungsseite bestätigt hat.
- **Zahlungsziel sechs Wochen vor Kursbeginn:** Die Rechnung nennt das Datum (zum Beispiel *Zahlbar bis spätestens 18.01.2027, sechs Wochen vor Kursbeginn.*) und setzt das Zahlungsziel entsprechend. Beginnt der Kurs in weniger als sechs Wochen, ist sie sofort fällig, und der Text sagt das. Das Angebot trägt jetzt den Zahlungshinweis *Zahlbar bis spätestens sechs Wochen vor Kursbeginn.* ohne Datum, weil der erste Kurstag zu diesem Zeitpunkt noch nicht feststeht.

### Geändert
- Rechnungen zu Terminbuchungen werden nie an Wix als bezahlt gemeldet, denn dort gibt es keine Bestellung dazu. Bezahlt markierst du sie wie bisher in Lexware.
- Der Webhook nimmt die interne Quelle *inhouse* nicht an; solche Rechnungen entstehen nur aus einer Buchung.

### Noch nicht in der Praxis gesehen
- Ob Lexware den Zahlungshinweis im Angebot so auf dem PDF druckt und ob die Rechnung aus dem Angebot mit den ergänzten Positionen so angenommen wird, ist durch Tests mit nachgestelltem Lexware abgedeckt, aber noch nicht an der echten Schnittstelle gesehen.

## [0.19.0] - 2026-12-11

Terminbuchung: Der Kunde bucht seine Tage mit einem persönlichen Link auf der Buchungsseite, und die Integration trägt die Buchung als ganztägigen Termin in deinen Kalender ein. Der Doodle-Link in der Angebotsmail entfällt, sobald die Adresse der Buchungsseite eingestellt ist.

### Neu
- **Zugangscode pro Angebot:** Zu jedem fertigen Angebot legt die Integration in der Wix-Sammlung `zugangscodes` einen Code an, mit Angebotsnummer, Kundennummer, Praxis, Adresse, Ort, Thema, Tagezahl und Endpreis. Die Angebotsmail enthält den persönlichen Buchungslink, im Mailtext steht dafür der Platzhalter `{booking_link}`. Kann der Code nicht angelegt werden, geht keine Mail mit totem Link hinaus; die Mail steht dann als fehlgeschlagen da und lässt sich erneut versuchen, der Code bleibt derselbe.
- **Code folgt dem Angebot:** Lehnst du ein Angebot in Lexware ab, wird der Code geschlossen. Ändert sich der Gesamtbetrag, wird der Endpreis im Code nachgezogen. Testanfragen bekommen keinen Code.
- **Abruf der Buchungen:** Neuer Einstellungsbereich *Terminbuchung* mit der Adresse der Buchungsseite, dem Kalender für die Termine und dem Abruf-Takt (vorgegeben 2 Minuten, einstellbar von 1 bis 60). Gebuchte Codes werden als ganztägige Termine im gewählten Kalender eingetragen, ein Termin je zusammenhängendem Block: Titel *Inhouse Thema Ort*, Ort mit Praxisname und Adresse, Notiz mit Kundennummer, Angebotsnummer und der Markierungszeile `wix-lexware:CODE`. Eine Meldung aufs Handy sagt, wer wann gebucht hat. Der neue Knopf *Buchungen abrufen* startet den Abruf sofort und steht auch auf dem Dashboard.
- **Zusatzkosten bei getrennten Tagen:** Das Angebot deckt zusammenhängende Tage ab. Für jeden weiteren Block ergibt sich eine zusätzliche Anreise, im Code als `zusatzKm` und `zusatzSpesen` hinterlegt, damit die Buchungsseite den Betrag nennen und bestätigen lassen kann. Ohne Übernachtung fällt kein Aufschlag für die Anreise an, weil man ohnehin jeden Tag fährt.

### Geändert
- **Freigabe nach Löschen des Termins:** Der Kalenderabgleich gibt gebuchte Tage frei, wenn du den Buchungstermin im Kalender löschst. Damit ein Termin, der gerade erst angelegt wurde und im Home-Assistant-Kalender noch nicht auftaucht, nicht sofort wieder verschwindet, wartet er mindestens 60 Minuten nach der Eintragung und verlangt, dass der Termin in zwei Läufen hintereinander fehlt. Steht am Tag noch ein anderer Eintrag, wird er gesperrt statt frei; Name, E-Mail und Angebot werden geleert, der Code gilt danach nicht mehr. Das gilt nur, wenn der Buchungskalender auch beim Kalenderabgleich gewählt ist, sonst würden alle gebuchten Tage als gelöscht erscheinen.
- Die Angebotsmail verweist standardmäßig auf den persönlichen Link statt auf Doodle.

### Behoben
- Zugangscodes verwenden keine leicht zu verwechselnden Zeichen (0, O, 1, I, L).

### Sicherheit
- Schreibzugriffe auf die Kurstage und die Zugangscodes laufen mit Bedingung auf den bisherigen Status, eine gleichzeitige Änderung auf der Wix-Seite wird nie überschrieben. Gebucht bleibt gebucht, solange der Termin im Kalender steht. Schlägt das Eintragen fehl, bleiben die Tage belegt.

## [0.18.0] - 2026-12-11

Kalenderabgleich im Testmodus: Tage, an denen in deinen Kalendern etwas steht, werden in der Kurstage-Tabelle von Wix gesperrt und wieder freigegeben, wenn der Eintrag verschwindet. Zunächst zeigt der Abgleich nur, was er ändern würde.

### Neu
- **Kalenderabgleich:** In den Einstellungen gibt es den neuen Bereich *Kalenderabgleich*. Dort wählst du die Kalender (etwa den Fieom-Kalender und den Urlaubskalender) und den Takt, vorgegeben sind 15 Minuten. Jeder Eintrag in einem dieser Kalender sperrt den ganzen Tag, ein mehrtägiger Eintrag alle seine Tage. Feiertage und Schulferien sperren für sich nichts. Ohne gewählten Kalender ist der Abgleich aus.
- **Sperren und Freigeben:** Ein freier Tag, an dem ein Eintrag steht, wird in Wix auf `gesperrt` gesetzt. Ein gesperrter Tag, an dem kein Eintrag mehr steht, wird wieder `frei`. Betrachtet werden nur Tage ab heute, die es in der Tabelle schon gibt; der Abgleich legt keine neuen Tage an und fasst vergangene nicht an.
- **Gebuchte Tage bleiben unberührt:** Tage mit dem Status `belegt` ändert der Abgleich nie. Er schreibt außerdem nur, wenn der Tag in Wix noch so aussieht wie bei der Prüfung, eine gerade eingehende Buchung wird also nie überschrieben.
- **Testmodus Kalenderabgleich:** Ein neuer Schalter, nach der Einrichtung an. Im Testmodus prüft die Integration im Takt, zeigt aber nur an, was sie sperren oder freigeben würde: im neuen Sensor *Kalenderabgleich: offene Änderungen* (Attribute `lock` und `unlock` mit den Tagen, dazu Ergebnis, Prüfzeit und Fehler). Geschrieben wird erst, wenn du *Kalender-Vorschau übernehmen* drückst. Ist der Testmodus aus, sperrt und gibt der Abgleich selbstständig frei und meldet das auf dem Handy.
- **Neue Knöpfe und Dashboard:** *Kalender abgleichen* prüft sofort, ohne auf den Takt zu warten, *Kalender-Vorschau übernehmen* schreibt die angezeigten Änderungen. Beides sowie der Schalter und der Sensor stehen auf dem Dashboard, README und die Seite *Was die Integration kann* beschreiben den Abgleich.

### Geändert
- Der Wix-Zugriff kann jetzt auch Einträge einer CMS-Sammlung lesen und einzelne Felder setzen. Dafür braucht der Wix-Schlüssel die Berechtigung *Wix Data* (Lesen und Schreiben). Der Zugriff gilt nur dem Tagesstatus der Sammlung `kurstage`.

### Sicherheit
- Ist ein gewählter Kalender nicht lesbar oder liefert keine Termine, bricht der Lauf ab und meldet das einmal pro Störung. Es wird dann nichts freigegeben, denn ein unvollständiger Stand würde belegte Tage öffnen.

## [0.17.1] - 2026-12-09

Angebots-PDFs bekommen einen eigenen Ordner und werden wie die Rechnungen aufgeräumt.

### Geändert
- **Eigener Ordner für Angebote:** Neue PDF-Kopien von Angeboten liegen in `config/wix_lexware/angebote/` statt zwischen den Rechnungen. Bereits gespeicherte Kopien bleiben, wo sie sind, ihr Pfad ist hinterlegt und der Mailversand findet sie weiter.

### Behoben
- **Aufräumen auch für Angebote:** Die Einstellung *PDF-Kopien aufbewahren (Tage)* galt bisher nur für Rechnungen, Angebots-PDFs blieben für immer liegen. Jetzt werden auch sie gelöscht, sobald ihre Mail erledigt ist (verschickt, von Hand verschickt oder kein Mailversand). Kopien mit wartender oder gescheiterter Mail bleiben. Das Angebot selbst bleibt in Lexware, die PDF wird beim Versand frisch von dort geholt. Der Ordner für feste Anhänge wird nie aufgeräumt.

## [0.17.0] - 2026-12-09

Feste Anhänge für Mails: AGB, Widerrufsbelehrung und weitere Dokumente gehen automatisch mit, getrennt für Tickets, Shop und Angebote.

### Neu
- **Ordner für feste Anhänge:** Die Integration legt `config/wix_lexware/anhaenge` an. Dorthin kommen die Dokumente, die an Mails gehören sollen. Die Lexware-API liefert die in Lexware hinterlegten AGB nicht, deshalb liegen sie hier.
- **Drei getrennte Auswahlen:** In den Mail-Einstellungen gibt es *Feste Anhänge zu Ticket-Rechnungen* und *Feste Anhänge zu Shop-Rechnungen*, in den Angebots-Einstellungen *Feste Anhänge zur Angebotsmail*. Jede Auswahl listet die Dateien im Ordner und lässt mehrere zu. So können die AGB für Veranstaltungen, Shop und Angebote verschieden sein.
- **Sicher gegen Lücken:** Fehlt eine gewählte Datei, geht die Mail **nicht** raus. Sie steht als fehlgeschlagen da, du bekommst eine Meldung und kannst nach dem Ablegen der Datei erneut verschicken. Es geht nie eine Rechnung ohne die gewählten AGB hinaus. Dateinamen mit Pfadteilen werden abgelehnt.
- **Größenwarnung:** Sind Rechnung und Anhänge zusammen größer als 20 MB (Gmail lehnt ab 25 MB ab), wird die Mail nicht verschickt und du bekommst eine Meldung.
- Dashboard-Seite *Was die Integration kann* und README beschreiben die Anhänge.

## [0.16.6] - 2026-12-09

Die Auswahl *Anfrage* zeigt jede Anfrage einzeln, und der Abruf der Anfragen gleicht die Angebote mit Lexware ab.

### Behoben
- **Gleiche Einträge in der Auswahl *Anfrage*:** Zwei Anfragen mit demselben Kunden, Status und Tag hatten dieselbe Beschriftung, und die Auswahl zeigte nur eine davon. Jetzt steht in der Beschriftung auch die Uhrzeit (zum Beispiel *Mustermensch bewegt, In Lexware gelöscht (09.12.2026 08:24)*). Sind zwei Einträge trotzdem gleich, bekommt der zweite den Schlüssel der Anfrage angehängt. Keine Anfrage fällt mehr heraus.
- **Abgleich beim Abruf:** *Anfragen abrufen* und *Alle abrufen* (auch die Aktion *import_wix_orders*) gleichen die Angebote danach mit Lexware ab. Bisher geschah das nur mit dem Knopf *Zahlungen abgleichen* und beim automatischen Abruf, obwohl 0.16.5 *bei jedem Abruf* versprach. Der Abruf von Tickets oder Shop allein lässt die Angebote unberührt.

## [0.16.5] - 2026-12-09

Angebote werden mit Lexware abgeglichen, und einzelne Anfragen lassen sich im Dashboard bearbeiten.

### Neu
- **Abgleich der Angebote mit Lexware:** Bei jedem Abruf und mit dem Knopf *Zahlungen abgleichen* prüft die Integration, was aus den Angeboten geworden ist. Ein in Lexware **gelöschtes** Angebot steht in der Übersicht als *In Lexware gelöscht*, eine dazu wartende Mail entfällt. Ein **Entwurf, den du in Lexware von Hand fertigstellst**, wird als fertiges Angebot übernommen (Nummer, PDF), die Angebotsmail wartet dann auf deine Bestätigung. Nichts davon legt von selbst etwas neu an.
- **Auswahl *Anfrage*:** Sie listet die Anfragen, bei denen du etwas tun kannst: wartend auf Freigabe, fehlgeschlagen oder in Lexware gelöscht.
- **Drei Knöpfe zur Auswahl:** *Gewählte Anfrage freigeben* legt das Angebot an, *Gewählte Anfrage neu erstellen* legt es noch einmal an (nach einem Fehler oder einer Löschung in Lexware), *Gewählte Anfrage ablehnen* erledigt die Anfrage ohne Angebot. Alle drei stehen auch im Dashboard (*Einzelne Anfrage*), mit Rückfrage.

### Geändert
- **Ablehnen** geht jetzt auch bei fehlgeschlagenen und in Lexware gelöschten Anfragen, nicht nur bei wartenden. Abgelehnte Anfragen bleiben gespeichert, damit der Abruf sie nicht noch einmal annimmt.
- **Retry:** Die Aktion *retry_quote* legt auch ein in Lexware gelöschtes Angebot neu an.
- **Übersicht:** Abgelehnte, gelöschte und übersprungene Anfragen verschwinden nach 14 Tagen aus der Übersicht.
- Die Seite *Was die Integration kann* und das README beschreiben den Abgleich und die Auswahl.

## [0.16.4] - 2026-12-09

Das mitgelieferte Dashboard enthält jetzt auch die Angebote, und die Seite *Was die Integration kann* ist auf dem neuesten Stand.

### Neu
- **Angebote im Dashboard:** In der Übersicht gibt es die Kachel *Testmodus Angebote* und die Knöpfe *Anfragen abrufen* und *Angebotsmails verschicken* (mit Rückfrage). Die Angebote stehen in den Tabellen *Zu prüfen* und *Alle Bestellungen und Angebote*.
- **Abschnitt *Angebote aus Formularanfragen*** auf der Seite *Was die Integration kann*: Zuordnung der Themen, Entwurf bei Auffälligkeiten und bei Wünschen des Kunden, Testmodus, Mail.
- **Neue Abschnitte und Texte:** *Meldungen & Einstellungen*, Preisabgleich, Rechnungs- und Leistungsdatum, Teilnehmername, Dankestext, getrennte Testschalter. Die Tabelle der Dienste nennt jetzt auch `approve_quote`, `reject_quote`, `retry_quote`, `send_quote_mails` und `show_wix_form`.

### Geändert
- **Strich statt leerer Spalte:** Spalten, die es bei Angeboten nicht gibt (*Bezahlt*), zeigen in der Übersicht einen Strich. Die Spalte *Rechnung* heißt jetzt *Beleg* und zeigt bei Angeboten die Angebotsnummer.
- **Eingang in Ortszeit:** Der Eingang der Angebote steht wie bei den Rechnungen als TT.MM.JJJJ HH:MM in der Zeitzone von Home Assistant. Bisher stand dort die UTC-Zeit (eine Stunde zu früh im Winter).
- Der Schalter *Testmodus* heißt im Dashboard *Testmodus Rechnungen*.

## [0.16.3] - 2026-12-09

In den Auswahlfeldern der Zuordnung stehen Namen statt IDs, und das Angebot nutzt den Einleitungstext deiner Lexware-Vorlage.

### Behoben
- **Name statt ID in den Auswahlfeldern:** Bei Formular, Artikeln, Buchungsservices und Reisezeit-Integration zeigte das geschlossene Feld die ID (zum Beispiel *caf5a13c-1126-…*), den Namen sah man erst in der geöffneten Liste. Jetzt steht überall der Name, bei Artikeln mit Artikelnummer. Freie Eingabe gibt es nur noch, wenn die Liste nicht geladen werden konnte. Ein gespeicherter Wert, der nicht mehr in der Liste steht, bleibt als „nicht in der Liste“ erhalten.
- **Einleitung des Angebots:** Das Angebot schickte bisher einen eigenen Text („Angebot für: …“) als Einleitung. Jetzt entfällt er, und Lexware setzt den Text aus deiner Vorlage ein (zum Beispiel „Gerne bieten wir Ihnen an:“). Die Themen stehen ohnehin in den Positionen.
- **Hinweis zu Minuten pro UE:** Der Hilfetext erklärt die Rechnung mit einem Beispiel (600 Minuten bei 10 UE sind 60 Minuten pro UE). Mit 45 statt 60 werden die UE und damit der Preis um ein Drittel zu hoch.

### Geändert
- **Alte Felder aufgeräumt:** Die nicht mehr genutzten Einstellungen *Themen und Buchungsdienste* (0.16.0) und *Artikel Stundensatz* werden beim Speichern der Einstellungen entfernt.

## [0.16.2] - 2026-12-09

Jedes Thema eines Angebots bekommt seinen eigenen Lexware-Artikel, und die Zuordnung wird aus der Notiz der Artikel vorgeschlagen. „Inhouse“ heißt in der Oberfläche jetzt neutral *Angebote aus Formularanfragen*. Enthält auch die Straßen-Korrektur aus 0.16.1.

### Geändert
- **Ein Artikel je Thema statt eines Stundensatzes:** Jedes gewählte Thema des Formulars wird eine eigene Angebotsposition mit dem Titel, der Beschreibung, dem Preis, der Einheit (zum Beispiel UE) und dem Steuerhinweis seines Lexware-Artikels. Die Menge ist die Zahl der UE. Den Artikel *Stundensatz* gibt es nicht mehr, der Steuersatz des ersten Themas gilt für alle Positionen. Haben die Artikel der Themen verschiedene Steuersätze, entsteht nur ein Entwurf.
- **Neuer Einstellungspunkt „Themen, Buchungsservices und Artikel zuordnen“:** Eine Seite je Option des Themenfelds im Formular (so viele Seiten wie Optionen), jeweils mit Auswahl des Buchungsservices in Wix und des Artikels in Lexware. Die UE ergeben sich aus der Dauer des Buchungsservices. Doppelte Buchungsservices ohne Dauer erscheinen nicht in der Auswahl. Das bisherige Textfeld *Themen und Buchungsdienste* entfällt.
- **Name:** *Inhouse-Angebote* heißt in Einstellungen, Dokumentation und Texten jetzt *Angebote aus Formularanfragen*, *Buchungsdienst* heißt *Buchungsservice* wie in Wix. Die Betreffzeile der Angebotsmail ist vorbelegt mit *Ihr Angebot {number}* (ein bereits gespeicherter Betreff bleibt unverändert). Schlüssel und Entitäten bleiben gleich.

### Neu
- **Vorschläge aus der Notiz (intern) der Lexware-Artikel:** Die Zeilen `Formular: …` und `Buchungsservice: …` verbinden einen Artikel mit einer Option des Formulars und einem Buchungsservice in Wix. Beim Öffnen der Zuordnung liest die Integration die Notizen und schlägt beides vor. Jeder Vorschlag lässt sich ändern oder leeren, gespeicherte Werte werden nie überschrieben, ohne passende Notiz bleibt das Feld leer. Mehrdeutige Notizen ergeben keinen Vorschlag.
- **Rollen über die Notiz:** Mit `Rolle: Handout`, `Rolle: Kilometer` oder `Rolle: Spesen` wird der Artikel für diese festen Positionen vorgeschlagen.
- **Wünsche im Freitextfeld:** Mit der Zeile `notes = Feldschlüssel` bei den Formularfeldern (neutral wählbar) entsteht bei einer Anfrage mit Text in diesem Feld nur ein Entwurf, auch im Automatik-Modus. Du bekommst eine Meldung aufs Handy mit dem Text (gekürzt auf 300 Zeichen), der Grund steht auch in der Übersicht. Es geht keine Mail raus, bevor du das Angebot geprüft hast. Ohne die Zeile ändert sich nichts.
- **Verständliche Meldung statt Fehler bei fehlender Zuordnung:** Hat nur ein Thema keinen Artikel, entsteht ein Entwurf mit dem Grund. Hat keins einen, steht die Anfrage als Fehler in der Übersicht und lässt sich nach der Zuordnung wiederholen.

### Behoben
- **Straße aus dem Adressfeld** (aus 0.16.1): Wix liefert Straße und Hausnummer getrennt (*streetName*, *streetNumber*). Bisher kam nur die Hausnummer an, die Anfrage wurde deshalb als Adresse unvollständig zum Entwurf. Jetzt entsteht daraus zum Beispiel *Hinter den Höfen 17*.
- **Doppelte Buchungsservices** (aus 0.16.1): Liefert Wix einen Service zweimal, einmal ohne Dauer, gilt der mit Dauer.

## [0.16.1] - 2026-12-09

Die Anschrift aus dem Wix-Formular wird vollständig gelesen.

### Behoben
- **Straße aus dem Adressfeld:** Wix liefert Straße und Hausnummer getrennt (*streetName*, *streetNumber*). Bisher kam nur die Hausnummer an, die Anfrage wurde deshalb als Adresse unvollständig zum Entwurf. Jetzt entsteht daraus zum Beispiel *Hinter den Höfen 17*.
- **Doppelte Buchungsdienste:** Liefert Wix einen Dienst zweimal, einmal ohne Dauer, gilt der mit Dauer.

## [0.16.0] - 2026-12-09

Anfragen aus einem Wix-Formular werden zu Angeboten in Lexware Office.

### Neu
- **Angebote aus dem Anfrageformular:** Die Integration holt Einsendungen eines Wix-Formulars (Wix Forms), findet oder legt den Kunden in Lexware an und erstellt ein Angebot mit den Positionen Stundensatz mal UE, Handout mal Teilnehmerzahl, Kilometer und Spesen je Übernachtung. Preis, Einheit und Steuerhinweis kommen aus vier in den Einstellungen gewählten Lexware-Artikeln, der Steuersatz des Stundensatzes gilt für alle Positionen.
- **Themen und UE:** Die Themen des Formulars werden Buchungsdiensten in Wix zugeordnet, die UE ergeben sich aus deren Dauer. Alternativ steht die UE direkt in der Zeile.
- **Einstellbare Regeln:** UE pro Tag, Übernachtung ab einer Entfernung (eintägig und mehrtägig getrennt), zusätzlicher Spesentag ab einer Entfernung, Übernachtungen je Thema, Obergrenze für plausible Entfernungen und Gültigkeit des Angebots (Vorgabe 30 Tage).
- **Entfernung aus Google oder Waze Travel Time:** Die kürzeste Route zwischen deinem Startort und der Adresse der Anfrage.
- **Drei Abläufe je für Angebot und Angebotsmail:** aus, erst in Home Assistant freigeben oder automatisch. Die Angebotsmail hat einen eigenen Betreff und Text mit Terminlink. Neue Aktionen: *Anfrage freigeben*, *Anfrage ablehnen*, *Fehlgeschlagene Anfrage wiederholen*, *Angebotsmails verschicken* und *Wix-Formular anzeigen*. Neue Buttons: *Anfragen abrufen* und *Angebotsmails verschicken*.
- **Entwurf bei Auffälligkeiten:** Ist die Entfernung nicht berechenbar oder unplausibel, ein Thema nicht zugeordnet, die Teilnehmerzahl leer, der Kunde nicht eindeutig oder ein Artikel nicht auffindbar, entsteht nur ein Entwurf in Lexware, mit dem Grund in der Meldung.
- **Zwei getrennte Testschalter:** *Testmodus Rechnungen* (der bisherige Schalter, nur umbenannt) und *Testmodus Angebote*. Im Angebots-Testmodus entstehen nur Entwürfe, keine neuen Kunden und keine Mails. Beide sind nach der Einrichtung an. Der Testzeitraum gilt für beide.
- **Übersicht:** Angebote erscheinen in der Bestellübersicht mit der Quelle *Angebot*.

### Hinweis
Was Wix Forms für Feldschlüssel, Auswahltexte und Buchungsdauer liefert, ließ sich vorab nicht prüfen. Die Aktion *Wix-Formular anzeigen* zeigt es an, danach werden Feldzuordnung und Themen eingetragen.

## [0.15.2] - 2026-12-08

Die Spalte *Bezahlt* ist eindeutiger beschriftet, und das Datum in der Bestellübersicht steht im deutschen Format.

### Geändert
- **Datum als TT.MM.JJJJ:** Die Spalte *Eingang* in der Bestellübersicht und im Dashboard zeigt zum Beispiel *08.12.2026 09:03* statt *2026-12-08 09:03*.
- **„Rechnung bezahlt“ statt „In Wix bezahlt“:** Bei Bestellungen mit Vorkasse oder auf Rechnung, die in Lexware bezahlt und an Wix gemeldet wurden, stand bisher *In Wix bezahlt*. Das klang, als hätte der Kunde in Wix bezahlt. Jetzt steht dort *Rechnung bezahlt*. *Bei Bestellung bezahlt* (PayPal, Karte) und *Offen* bleiben unverändert.

## [0.15.1] - 2026-12-08

Die Steuerhinweise sind bei der Einrichtung nicht mehr vorbelegt.

### Geändert
- **Keine Textvorgaben für Steuerhinweise:** Die Felder *Steuerhinweis für Buchungen, Events und Shop-Käufe* sind bei der Einrichtung leer. Welcher Hinweis auf die Rechnung gehört, legst du mit deinem Steuerberater fest. Ein leeres Feld bedeutet: kein Hinweis auf der Rechnung, und der frühere Standardtext springt nicht wieder ein.
- **Bestehende Installationen:** Hier ändert sich nichts. Die bisher geltenden Texte stehen weiter in den Feldern und bleiben auf den Rechnungen, bis du sie selbst änderst oder leerst.

## [0.15.0] - 2026-12-09

Einrichtung und Einstellungen sind jetzt übersichtlich in Bereiche geteilt, statt einer Seite mit rund 40 Feldern.

### Neu
- **Assistent bei der Einrichtung:** Verbindungen, Ablauf, Rechnung, Rechnungsmail, Firmendaten, Meldungen und Dashboard. Die Mailseite erscheint nur, wenn die Rechnungsmail nicht auf *Aus* steht, die Seite für das Handy nur, wenn die Companion-App ein Handy meldet. Jede Seite hat Vorgaben und lässt sich einfach bestätigen.
- **Einstellungen als Menü:** *Optionen* zeigt eine Liste mit den Bereichen Verbindungen, Abläufe, Rechnung, Rechnungsmail, Firmendaten, Meldungen und Dashboard, Testmodus und Aufräumen. Du öffnest einen Bereich, änderst etwas und kommst zurück ins Menü. Gespeichert wird erst mit *Fertig – Einstellungen speichern*; wer den Dialog vorher schließt, verwirft die Änderungen. Die Seite *Rechnungsmail* fehlt im Menü, solange die Rechnungsmail auf *Aus* steht.
- **Webhook-Seite entfällt:** Wix schickt Bestellungen nicht im Format der Integration und kann den nötigen Header nicht setzen, die Seite war deshalb nicht nutzbar. Bestellungen kommen über den Abruf mit dem Wix-API-Schlüssel. Die Webhook-Adresse für Zahlungen aus Lexware richtet die Integration weiterhin selbst ein.
- **Mailkonto wird geprüft:** Beim Speichern der Seite *Rechnungsmail* meldet sich die Integration einmal beim Mailserver an, ohne etwas zu verschicken. Scheitert das, steht der Grund da (zum Beispiel *Anmeldung abgelehnt*, bei Google ein App-Passwort nötig). Mit dem Schalter *Mailkonto beim Speichern prüfen* lässt sich das abschalten.
- **Eingaben werden geprüft:** Für den Mailversand sind Server, Benutzer und Passwort nötig. Absender und Blindkopie müssen Mailadressen sein. Port 465 mit STARTTLS oder Port 587 mit SSL/TLS wird gemeldet, bevor es beim Versand scheitert.

- **Lexware-Schlüssel änderbar:** Im Bereich *Verbindungen* steht das Feld für den Lexware-Schlüssel. Ein geänderter Schlüssel wird beim Speichern der Seite bei Lexware geprüft und gilt mit *Fertig – Einstellungen speichern*. Bestellungen und Einstellungen bleiben erhalten.
- **Direkte Links:** Bei den Schlüsselfeldern führen Links zur Lexware-Seite *Öffentliche API* und zu den *API-Schlüsseln* von Wix.

### Geändert
- **Hilfetexte aufgeräumt:** Die lange Platzhalter-Liste steht einmal oben auf der Seite *Rechnungsmail* statt doppelt unter Betreff und Text. Bei den Firmendaten steht ein Hinweis statt sieben ähnlicher Zeilen.
- **Der Testzeitraum** liegt im eigenen Bereich *Testmodus*, der Aufbewahrungszeitraum der PDF-Kopien im Bereich *Aufräumen*.
- **Leere Felder bleiben leer:** Ein Feld, das du in den Einstellungen leerst (zum Beispiel den Wix-Schlüssel), ersetzt jetzt auch den Wert aus der Einrichtung. Bisher kam der alte Wert zurück.

### Hinweise
- Alle bisherigen Einstellungen bleiben unverändert erhalten, du musst nichts neu einrichten. Entitäten, Dashboard und Dienste ändern sich nicht.

## [0.14.2] - 2026-12-08

Rechnungen tragen jetzt das Datum, an dem sie entstehen, nicht mehr das Bestelldatum aus Wix.

### Geändert
- **Rechnungsdatum und Fälligkeit:** Das Belegdatum ist der Tag, an dem die Integration die Rechnung in Lexware anlegt (Zeitzone aus den Einstellungen). Die Fälligkeit folgt daraus mit dem eingestellten Zahlungsziel. Bisher stand das Bestelldatum aus Wix auf der Rechnung. Das fiel auf, wenn eine Bestellung erst später verarbeitet wird, etwa nach einer Freigabe, nach dem Knopf *Abrufen* oder beim Nachholen älterer Bestellungen. Die Rechnung war dann schon bei der Erstellung fällig.
- **Leistungsdatum unverändert:** Bei Tickets bleibt es der erste Tag der Veranstaltung, sonst der Tag der Bestellung.

## [0.14.1] - 2026-12-08

Im mitgelieferten Dashboard fehlte bei der Auswahl *Wartende Zahlung* das Symbol.

### Behoben
- **Symbol der Auswahl *Wartende Zahlung*:** Das gewählte Symbol gibt es bei Home Assistant nicht, die Kachel blieb ohne Bild. Jetzt steht dort eine Uhr mit Geldschein, wie es zu einer wartenden Zahlung passt.

## [0.14.0] - 2026-12-08

Die Integration bringt jetzt ihr eigenes Dashboard mit. Du musst keine Karten mehr von Hand bauen und pflegen.

### Neu
- **Dashboard-Strategie *Wix → Lexware*:** Die Integration stellt selbst eine Strategie bereit und lädt sie von allein in Home Assistant, ohne dass du eine Ressource einträgst. Ein neues Dashboard legst du so an: *Einstellungen → Dashboards → Dashboard hinzufügen*, dann im neuen Dashboard *Bearbeiten → Rohkonfigurationseditor* und die zwei Zeilen `strategy:` und darunter eingerückt `type: custom:wix-lexware` eintragen. Das Dashboard baut sich bei jedem Öffnen aus den Entitäten der Integration neu auf. Neue Knöpfe und Kacheln späterer Versionen erscheinen darin ohne Handarbeit.
- **Seite *Übersicht*:** Status mit Kacheln und Schaltern, alle Aktionen, *Einzelne Mail* und *Einzelne Zahlung* mit Auswahl und Knöpfen, die Tabelle *Zu prüfen* und die Tabelle *Alle Bestellungen*. Die Tabelle *Zu prüfen* enthält jetzt auch Zahlungen, die auf die Meldung an Wix warten.
- **Seite *Was die Integration kann*:** die Kurzbeschreibung der Funktionen, wie bisher als Text.
- **Handy-Meldung öffnet das Dashboard:** Neue Einstellung *Dashboard-Adresse für die Handy-Meldung*, zum Beispiel `/dashboard-wix/uebersicht`. Ist sie eingetragen, öffnet das Antippen einer Meldung der Integration in der Companion-App diese Dashboard-Seite. Eine volle Adresse mit `https://…` wird auf den Pfad gekürzt. Ohne Eintrag bleibt alles wie bisher. Die Meldung in Home Assistant selbst bekommt keinen Link.
- **Sensor *Zahlungen zur Bestätigung*:** zählt die Rechnungen, die in Lexware bezahlt sind und deren Zahlung noch nicht an Wix gemeldet ist.

### Hinweise
- Die Einträge werden über die Entitäten der Integration gefunden, nicht über feste Namen. Umbenannte Entitäten stören also nicht.
- Dein bisheriges Dashboard läuft unverändert weiter. Du kannst es durch die Strategie ersetzen, indem du seine Konfiguration im Rohkonfigurationseditor durch die zwei Zeilen oben ersetzt.

## [0.13.7] - 2026-12-08

Zahlungen lassen sich wie Mails einzeln oder alle auf einmal an Wix melden, und die Spalte *Bezahlt* zeigt mehr.

### Neu
- **Auswahl *Wartende Zahlung*** (Gerät *Wix → Lexware*): Sie listet jede Rechnung, die Lexware als bezahlt führt und die du noch nicht an Wix gemeldet hast, zum Beispiel „Markus Kuhn, RE2026000115“. Gescheiterte Meldungen stehen auch darin.
- **Knopf *Gewählte Zahlung an Wix melden*:** Markiert nur die gewählte Bestellung in Wix als bezahlt.
- **Knopf *Alle Zahlungen an Wix melden*:** Meldet alle wartenden und gescheiterten Zahlungen auf einmal. Scheitert eine, geht es mit den anderen weiter, und die Meldung nennt, wie viele es waren.
- Die Meldung „Rechnung bezahlt, in Wix bestätigen?“ nennt jetzt Auswahl und Knopf. Der Dienst `confirm_payment` bleibt.

### Geändert
- **Spalte *Bezahlt*:** Sie ist bei fertigen echten Rechnungen jetzt nie mehr leer. Zahlte der Kunde schon bei der Bestellung (PayPal, Karte), steht dort *Bei Bestellung bezahlt*, bei Vorkasse *Offen*, bis du die Zahlung an Wix gemeldet hast, danach *In Wix bezahlt*.

## [0.13.6] - 2026-12-08

Die gespeicherten PDF-Kopien der Rechnungen räumen sich jetzt von selbst auf.

### Neu
- **Einstellung *PDF-Kopien aufbewahren (Tage)*** (Vorgabe 3, 0 = nie löschen): Einmal am Tag und beim Start löscht die Integration PDF-Kopien im Ordner `wix_lexware/rechnungen`, die älter sind als eingestellt. Gelöscht wird nur, wenn die Mail zur Rechnung erledigt ist (verschickt, von Hand als verschickt markiert oder Mailversand aus). Kopien mit wartender oder gescheiterter Mail bleiben liegen. Die Rechnung selbst bleibt in Lexware.
- **Mailversand ohne Kopie:** Für die Mail holt die Integration die PDF ohnehin frisch aus Lexware. Eine aufgeräumte Kopie wird dabei nicht neu angelegt. Nur wenn Lexware beim Versand nicht erreichbar ist, wird die Kopie als Notlösung gebraucht, ist sie weg, schlägt die Mail dann fehl und läuft beim nächsten Versuch.

## [0.13.5] - 2026-12-08

Einzelne Rechnungsmails lassen sich jetzt gezielt behandeln: als schon verschickt markieren oder nur diese eine verschicken.

### Neu
- **Auswahl *Wartende Mail*** (Gerät *Wix → Lexware*): Sie listet jede Rechnung, deren Mail wartet oder gescheitert ist, zum Beispiel „Nico Maaßen, RE2026000113“.
- **Knopf *Gewählte Mail als verschickt markieren*:** Für Rechnungen, die du schon selbst aus Lexware an den Kunden geschickt hast. Es geht nichts raus, der Mailstatus springt auf *Verschickt* (Empfänger: „von Hand verschickt“), und die Rechnung fällt aus der Kachel *Mails zur Bestätigung* heraus.
- **Knopf *Gewählte Mail jetzt verschicken*:** Verschickt nur die gewählte Mail. Der bisherige Knopf *Rechnungsmails verschicken* schickt weiter alle wartenden auf einmal.
- **Dienst `wix_lexware.mark_mail_sent`** mit der Bestellung (`order`) für dasselbe ohne Auswahl, etwa aus einer Automation.

## [0.13.4] - 2026-12-08

Die Integration merkt jetzt, was in Lexware aus einem Entwurf geworden ist.

### Neu
- **Fertiggestellte Entwürfe:** Stellst du einen Entwurf in Lexware von Hand fertig, übernimmt die Integration beim nächsten Abgleich Rechnungsnummer und PDF. Der Eintrag springt von *Entwurf in Lexware* auf *Rechnung fertig* und verschwindet aus *Zu prüfen*. Die Mail dazu wartet immer auf die Bestätigung, auch wenn der Schalter *Rechnungsmails automatisch verschicken* an ist, denn du hast die Rechnung vielleicht schon selbst aus Lexware verschickt.
- **Gelöschte Entwürfe:** Löschst du einen Entwurf in Lexware, steht die Bestellung auf *Entwurf gelöscht* und taucht nicht mehr in *Zu prüfen* auf. Es wird nichts von selbst neu angelegt. Soll doch eine Rechnung entstehen, löst du den Dienst `wix_lexware.retry_order` für die Bestellung aus, der jetzt auch bei diesem Zustand funktioniert.
- Der Abgleich läuft bei jedem automatischen Abruf, beim Knopf *Zahlungen abgleichen* und beim Dienst `sync_payments`. Testentwürfe bleiben außen vor. Ist Lexware nicht erreichbar, ändert sich nichts.

## [0.13.3] - 2026-12-08

Neuer Schalter, mit dem du den automatischen Mailversand der Rechnungen an- und ausschaltest.

### Neu
- **Schalter *Rechnungsmails automatisch verschicken*** (Gerät *Wix → Lexware*): An, und jede fertige Rechnung geht gleich per Mail an den Kunden. Aus, und die Mails warten auf den Button *Rechnungsmails verschicken*. Der Schalter wirkt sofort und bleibt nach einem Neustart erhalten, ganz wie *Automatisch abrufen*. Mails, die schon warten, gehen beim Einschalten nicht von selbst raus, sondern erst auf Knopfdruck.
- **Sensor *Mails zur Bestätigung*:** zählt die Rechnungen, deren Mail auf die Bestätigung wartet. *Zur Freigabe* zählt weiter nur Bestellungen, bei denen die Rechnung selbst noch auf Freigabe wartet.
- Ändert man die Einstellung *Rechnungsmail* in den Optionen, gilt wieder diese Einstellung, und der Schalter richtet sich nach ihr. Steht sie auf *keine Mail*, lässt sich der Schalter nicht einschalten.

## [0.13.2] - 2026-12-08

Der Anhang der Rechnungsmail ist jetzt immer die aktuelle Rechnung aus Lexware.

### Behoben
- **Aktuelles PDF im Mailanhang:** Bisher hing an der Mail die PDF, die beim Anlegen der Rechnung gespeichert wurde. Hast du die Rechnung danach in Lexware von Hand geändert (Datum, Adresse, Text), zeigte der Anhang noch den alten Stand, während der Mailtext schon die neuen Werte nannte. Jetzt lädt die Integration die PDF unmittelbar vor dem Versand frisch aus Lexware und frischt die gespeicherte Kopie auf. Ist Lexware in dem Moment nicht erreichbar, wird die gespeicherte Kopie verwendet und eine Warnung ins Protokoll geschrieben.

## [0.13.1] - 2026-12-08

Eine Überschrift im Feld für die abweichende Rechnungsadresse wird jetzt nicht mehr als Empfänger gezählt.

### Behoben
- **Überschrift ohne Doppelpunkt:** Steht im Freitextfeld der Anmeldung in der ersten Zeile nur eine Überschrift wie „Rechnungsadresse“, „Rechnung bitte an“ oder „Bitte Rechnung an folgende Adresse“, gilt sie als Einleitung und nicht als zweiter Empfänger. Bisher stufte die Integration solche Angaben als unklar ein, und es entstand nur ein Entwurf, obwohl Firma, Straße, Postleitzahl und Ort eindeutig dastanden. Jetzt wird die Adresse übernommen, der Kunde bei Bedarf in Lexware angelegt und die Rechnung fertig erstellt.
- **Einleitung in derselben Zeile:** „Rechnung bitte an Firma A, Weg 1, 80331 München“ wird ebenfalls erkannt, auch ohne Doppelpunkt.
- Ein Firmenname, der wie eine Überschrift beginnt (zum Beispiel „Rechnungswesen Müller GmbH“), bleibt ein Empfänger.

## [0.13.0] - 2026-12-08

Bei einem vorhandenen Kunden prüft die Integration jetzt, ob die Adresse aus der Bestellung zu seiner Adresse in Lexware passt.

### Geändert
- **Abweichende Adresse:** Wird ein vorhandener Kunde gefunden und weichen Straße, Postleitzahl oder Ort der Bestellung von seiner Rechnungsadresse in Lexware ab, entsteht nur ein Entwurf statt einer fertigen Rechnung. Die Meldung aufs Handy nennt beide Adressen. Verglichen wird nur, was beide Seiten angeben, und Schreibweisen wie „Str.“ und „straße“ oder Groß- und Kleinschreibung zählen nicht als Unterschied. Bisher wurde die gespeicherte Adresse still übernommen.
- **Hinweis des Kunden zur Adresse:** Schreibt der Kunde in seiner Anmerkung etwas zur Adresse (Wörter wie *Adresse*, *Anschrift* oder *abweichend*), entsteht ebenfalls nur ein Entwurf, und die Meldung nennt den Wortlaut. Dabei wird auch kein neuer Kunde mit einer möglicherweise falschen Adresse angelegt.

## [0.12.0] - 2026-12-08

Die Rechnungsmail hat einen neuen Standardtext, und er steht schon im Einrichtungsdialog.

### Geändert
- **Neuer Standardtext.** Betreff: „Rechnung {number} zur Bestellung {order_id}“. Text: Begrüßung, Dank für die Bestellung, Hinweis auf die angehängte Rechnung samt Hauptleistung, Angebot, auf die Mail zu antworten, und am Ende `{signature}`.
- **Vorausgefüllt:** Betreff und Text der Mail sind im Einrichtungsdialog und in den Einstellungen mit dem Standard vorbelegt, sodass du ihn sofort siehst und anpassen kannst. Wer die Felder leer lässt, bekommt weiterhin den Standard.
- **Signatur:** Ist keine Signatur eingetragen, steht „Mit freundlichen Grüßen“ und darunter der Firmenname. Fehlt auch der Firmenname, steht nur die Grußformel.

## [0.11.0] - 2026-12-08

Die Rechnungsmail kennt jetzt Kunden- und Bestelldaten sowie deine eigenen Firmendaten als Platzhalter.

### Neu
- **Eigene Firmendaten** in den Einstellungen: Firmenname, Inhaber, Anschrift, Telefon, Mailadresse, Website, Steuernummer oder USt-IdNr., Bankverbindung und ein Signaturblock. Sie stehen als `{company}`, `{owner}`, `{company_address}`, `{company_phone}`, `{company_email}`, `{company_web}`, `{company_tax_id}`, `{company_bank}` und `{signature}` für Betreff und Text bereit. Sie ändern nichts an der Rechnung bei Lexware.
- **Signatur:** Der Signaturblock darf selbst Platzhalter enthalten, zum Beispiel `{company}` oder `{company_phone}`. Du schreibst ihn einmal und fügst ihn im Mailtext mit `{signature}` ein.
- **Kundendaten:** `{customer_email}`, `{customer_address}` (mehrzeilig), `{street}`, `{zip}`, `{city}` und `{country}`.
- **Bestelldaten:** `{items}` (alle Positionen, je eine Zeile), `{quantity}` (Gesamtzahl der Tickets oder Artikel), `{participants}`, `{payment_method}`, `{order_date}`, `{source}` (Ticket, Shop oder Buchung), `{note}` (Anmerkung des Kunden) und `{today}` (heutiges Datum).
- Die Hilfetexte der Mailfelder listen alle Platzhalter nach Rechnung, Bestellung, Kunde und eigener Firma gegliedert auf.

## [0.10.0] - 2026-12-08

Betreff und Text der Rechnungsmail kennen jetzt neun weitere Platzhalter.

### Neu
- **Neue Platzhalter** für Betreff und Text der Rechnungsmail, jeweils in geschweiften Klammern: `{total}` (Rechnungsbetrag), `{date}` (Rechnungsdatum), `{due_date}` (Fälligkeit), `{order_id}` (Bestellnummer in Wix), `{item}` (Hauptleistung, also die teuerste Position), `{service_date}` (Leistungsdatum oder Zeitraum, bei Tickets die Veranstaltungstage), `{paid}` (Zahlungshinweis), `{first_name}` und `{last_name}`. Dazu bleiben `{number}` und `{name}`.
- **Woher die Werte kommen:** Datum, Fälligkeit, Betrag und der Zahlungshinweis stammen aus der Rechnung bei Lexware, der Zahlungshinweis ist derselbe Satz wie auf der Rechnung (zum Beispiel „Der Rechnungsbetrag wurde bereits per PayPal beglichen.“). Vor- und Nachname kommen aus dem Lexware-Kunden, sonst aus dem Namen der Bestellung. Die übrigen Werte stammen aus der Bestellung.
- **Wenn Lexware nicht antwortet:** Der Betrag wird dann aus der Bestellung berechnet, `{date}` und `{due_date}` zeigen „siehe Rechnung“, und `{paid}` nutzt einen allgemeinen Satz für bezahlt oder offen.
- Die Hilfetexte in den Einstellungen listen alle Platzhalter auf.

## [0.9.3] - 2026-12-08

Wartende Rechnungsmails verschickst du jetzt mit einem Button, ohne das Aktionen-Werkzeug.

### Neu
- **Button *Rechnungsmails verschicken*** am Gerät *Wix → Lexware*: Er schickt alle Rechnungsmails, die auf deine Bestätigung warten, und versucht auch Mails noch einmal, die zuvor gescheitert sind. Nicht Verschickbares, zum Beispiel eine Bestellung ohne Kundenadresse, wird übersprungen. Das Ergebnis erscheint als Meldung in Home Assistant, Fehler wie bisher mit Grund.

### Geändert
- Die Meldungen *Rechnung versandbereit* und *Rechnung nicht per Mail verschickt* verweisen jetzt auf den Button. Der Dienst `wix_lexware.send_invoice_mail` bleibt für einzelne Bestellungen und für Automationen erhalten.

## [0.9.2] - 2026-12-08

Neuer Prüfdienst, mit dem du sehen kannst, was Lexware zu einer Rechnung liefert.

### Neu
- **Dienst `wix_lexware.show_lexware_invoice`:** Ruft zu einer Bestellung (Bestellschlüssel, zum Beispiel `events:3181-D3B5-K51`) die Rechnung und den Kunden bei Lexware ab und zeigt beides als Antwort im Aktionen-Werkzeug von Home Assistant. Der Dienst liest nur und ändert nichts. Er hilft bei der Fehlersuche und dabei, zu klären, ob die Lexware-API den Link zum Kundencenter mitliefert.

## [0.9.1] - 2026-12-08

Die Rechnungsmail geht jetzt an die Adresse des Kunden in Lexware, nicht mehr nur an die, die in der Wix-Bestellung stand.

### Geändert
- **Empfänger aus Lexware:** Vor dem Versand holt die Integration den Kunden der Rechnung bei Lexware frisch ab und nimmt dessen Hauptadresse (geschäftlich vor Büro vor privat vor sonstige). Änderungen an der Adresse in Lexware gelten damit auch für bereits eingegangene Bestellungen.
- **Rückfall auf Wix:** Ist der Kunde in Lexware nicht bekannt, hat er dort keine Adresse oder ist Lexware nicht erreichbar, nimmt die Integration die Adresse aus der Wix-Bestellung.
- **Meldung zur Bestätigung:** Im Modus *Erst in Home Assistant bestätigen* steht die Zieladresse in der Meldung, damit du siehst, wohin die Rechnung geht. Gespeichert wird die Adresse, an die tatsächlich verschickt wurde.

## [0.9.0] - 2026-12-07

Du siehst jetzt auf einen Blick, welche Bestellungen bei Home Assistant angekommen sind und wie weit sie sind.

### Neu
- **Sensor *Bestellübersicht*:** Der Zustand zeigt, wie viele Bestellungen die Integration kennt. In den Attributen stehen die neuesten 100 Bestellungen, die neueste zuerst: Bestellschlüssel, Quelle (Tickets, Shop), Eingang, Kunde, Status (zum Beispiel *Rechnung fertig*, *Entwurf in Lexware*, *Fehler*), Rechnungsnummer, ob die Bezahlung in Wix angekommen ist, ob die Mail verschickt wurde, Testbestellungen und eventuelle Fehlertexte. Die Liste wird nicht in der Datenbank von Home Assistant abgelegt.
- **Dashboard-Karte:** Im README steht eine fertige Markdown-Karte, die diese Liste als Tabelle zeigt.
## [0.8.1] - 2026-12-07

Wenn der Mailversand scheitert, sagt die Meldung jetzt, an welchem Schritt es hakt.

### Geändert
- **Genauere Fehlermeldung beim Mailversand:** Statt nur *Connection unexpectedly closed* steht jetzt dabei, ob die Verbindung, das Umschalten auf STARTTLS, die Anmeldung oder das Senden gescheitert ist, samt Server, Port und Verschlüsselung. Eine abgelehnte Anmeldung wird eigens erklärt und weist auf das App-Passwort hin.
- **Leerzeichen im Passwort:** Google zeigt App-Passwörter in Vierergruppen mit Leerzeichen an. Leerzeichen im Passwortfeld werden beim Anmelden ignoriert.

## [0.8.0] - 2026-12-07

Die fertige Rechnung kann jetzt direkt aus Home Assistant per Mail an den Kunden gehen. Die Lexware-API kann keine Rechnungen verschicken, deshalb hängt die Integration das PDF, das sie bei Lexware abgeholt hat, selbst an eine Mail.

### Neu
- **Rechnung per Mail an den Kunden:** Das PDF der fertigen Rechnung geht unverändert als Anhang an die E-Mail-Adresse aus der Bestellung. Bei Firmenkunden ist dieses PDF die E-Rechnung (ZUGFeRD mit eingebettetem XML), die Lexware erzeugt hat. Verschickt werden nur fertige, echte Rechnungen, nie Entwürfe und nie Testbestellungen, und nur mit gültiger Kundenadresse.
- **Neue Einstellung *Rechnung per Mail an den Kunden schicken*** mit *Aus*, *Erst in Home Assistant bestätigen* (Vorgabe) und *Automatisch verschicken, sobald die Rechnung fertig ist*. Bei der Bestätigung kommt eine Meldung aufs Handy, und du schickst mit dem Dienst `wix_lexware.send_invoice_mail` (Bestellschlüssel, zum Beispiel `events:3181-D3B5-K51`). Derselbe Dienst wiederholt den Versand nach einem Fehler oder schickt eine Rechnung noch einmal.
- **Eigene Mail-Einstellungen:** Mailserver (SMTP), Port, Verschlüsselung (STARTTLS oder SSL/TLS), Mailkonto, Passwort, Absenderadresse, Blindkopie, Betreff und Text. In Betreff und Text stehen die Platzhalter `{number}` (Rechnungsnummer) und `{name}` (Kunde). Vorgabe für den Betreff: *Rechnung {number}*. Eine Blindkopie an die eigene Adresse ersetzt den Eintrag im Ordner *Gesendet*, den ein Versand per SMTP nicht anlegt.
- **Stand pro Bestellung:** Die Integration merkt sich, ob, wann und an wen die Mail ging, und meldet Fehler aufs Handy. Lexware erfährt nicht, dass die Rechnung verschickt wurde, weil die API dafür nichts anbietet.

### Hinweise
- Schon vorhandene Rechnungen werden nicht von selbst verschickt, nur neu fertiggestellte. Ältere schickst du bei Bedarf mit dem Dienst.
- Das Passwort trägst du nur in den Einstellungen ein. Manche Anbieter verlangen dafür ein eigenes App-Passwort.
## [0.7.1] - 2026-12-07

Die Beschriftung der Einstellung zur Umsatzsteuerfreiheit passt jetzt zum tatsächlichen Verhalten.

### Behoben
- **Beschriftung *Rechnungen ohne Umsatzsteuer ausstellen*:** Dort stand noch "wenn alle Positionen 0 % haben". Seit Version 0.6.2 entscheidet aber die Hauptleistung, also der Steuersatz der teuersten Position. Die Einstellung heißt jetzt "wenn die Hauptleistung 0 % hat". Am Verhalten ändert sich nichts.

## [0.7.0] - 2026-12-07

Wer eine Rechnung in Lexware als bezahlt markiert, kann die Bestellung in Wix jetzt gleich mit als bezahlt markieren lassen. Das betrifft Bestellungen mit Vorkasse, zum Beispiel von Hand gebuchte Tickets.

### Neu
- **Zahlung von Lexware nach Wix:** Lexware meldet der Integration, wenn sich eine Zahlung ändert (Ereignis `payment.changed`). Die Integration fragt daraufhin bei Lexware den Zahlungsstand der Rechnung ab, nur lesend. Ist die Rechnung bezahlt, wird die Bestellung in Wix als bezahlt markiert: bei Tickets über *Bestellung bestätigen* in Wix Events, im Shop über den Zahlungsstatus der Bestellung in Wix eCommerce. Es werden nur echte, fertiggestellte Rechnungen zu Bestellungen geprüft, die bei der Bestellung noch unbezahlt waren.
- **Neue Einstellung *Bezahlte Rechnungen an Wix melden*** mit drei Möglichkeiten, wie beim Abruf aus Wix: *Aus*, *Erst in Home Assistant bestätigen* (Vorgabe) und *Automatisch in Wix als bezahlt markieren*. Bei der Bestätigung kommt eine Meldung aufs Handy, und du bestätigst mit dem Dienst `wix_lexware.confirm_payment` (Bestellschlüssel, zum Beispiel `events:3181-D3B5-K51`). Derselbe Dienst wiederholt den Versuch nach einem Fehler.
- **Button und Dienst *Zahlungen abgleichen*** (`wix_lexware.sync_payments`) prüfen alle offenen Rechnungen sofort, auch wenn Lexware nichts gemeldet hat. Der automatische Abruf gleicht ebenfalls mit ab.
- **Anmeldung bei Lexware:** Beim Start legt die Integration das Abonnement für `payment.changed` bei Lexware an, falls es fehlt. Dafür braucht Home Assistant eine öffentliche https-Adresse. Die Meldung von Lexware ist nur ein Anstoß; ein gefälschter Aufruf löst nichts aus, weil der Zahlungsstand immer bei Lexware selbst abgefragt wird.

### Geändert
- Neu abgerufene Bestellungen speichern die Wix-Kennungen (Veranstaltung und Bestellnummer bei Tickets, Bestellkennung im Shop). Fehlen sie bei älteren Einträgen, schlägt die Integration sie in Wix nach.

### Hinweise
- Wix schickt beim Bestätigen einer Ticketbestellung mit Vorkasse laut Dokumentation keine Ticketmail; die Mail ist dort nur für Bestellungen im Status *Initiated* oder *Pending* genannt. Prüfe es bei der ersten Bestellung.
- Die Wix-Berechtigung *Bestellungen verwalten* (Events und Stores) muss für den API-Schlüssel gesetzt sein.

## [0.6.5] - 2026-12-07

Ein früher gesetztes Startdatum wirkt jetzt auch dann, wenn dadurch keine Bestellung zuvor ausgelassen wurde.

### Behoben
- **Abruf reichte nicht bis zum neuen Startdatum zurück:** Version 0.6.4 setzte den letzten Abruf nur dann zurück, wenn vorher Bestellungen ausgelassen worden waren. Waren Bestellungen aus der Zeit zwischen neuem und altem Startdatum nie abgerufen worden, ging der Abruf weiter nur wenige Tage hinter den letzten Abruf zurück und fand sie nicht. Jetzt springt der letzte Abruf bei jedem nach vorn verschobenen Startdatum auf das neue Startdatum zurück, sodass der nächste Abruf (Button oder automatisch) alle Bestellungen ab diesem Tag holt.

## [0.6.4] - 2026-12-07

Wer das Startdatum nach vorn verschiebt, bekommt die dadurch frei gewordenen Bestellungen wieder angezeigt.

### Behoben
- **Startdatum nach vorn verschoben:** Bestellungen, die wegen des alten Startdatums ausgelassen wurden, blieben bisher für immer ausgelassen, auch wenn das Startdatum danach früher gesetzt wurde. Der Abruf meldete sie als „schon bekannt“, und es entstand weder ein Entwurf noch eine Rechnung noch eine Benachrichtigung. Jetzt vergisst die Integration beim Start solche ausgelassenen Bestellungen und setzt den letzten Abruf auf das neue Startdatum zurück. Der nächste Abruf (Button oder automatisch) reicht dann bis zum neuen Startdatum zurück und verarbeitet sie. Das gilt auch einmalig nach dem Update auf diese Version, weil das vorherige Startdatum bisher nicht gespeichert wurde. Bestellungen mit Rechnung oder Entwurf bleiben unberührt, und ein späteres Startdatum ändert nichts.

## [0.6.3] - 2026-12-07

Abweichende Rechnungsadressen werden sicherer erkannt, und eine angegebene E-Mail-Adresse landet beim neuen Kunden in Lexware.

### Neu
- **E-Mail-Adresse aus dem Rechnungsadress-Feld:** Steht im Text eine E-Mail-Adresse („Rechnung gerne an verwaltung@…“), wird sie als E-Mail-Adresse des neuen Kunden in Lexware angelegt, statt der Adresse des Käufers. Gibt es keine, bleibt es bei der E-Mail des Käufers. Einen bereits vorhandenen Kunden in Lexware ändert die Integration nicht.

### Verbessert
- **Überschrift im Feld:** Einleitungen wie „abweichende Rechnungsadresse an:“ werden übersprungen und nicht mehr als zweiter Empfänger gelesen.
- **Schlusssätze:** Freier Text in eigenen Zeilen hinter der Adresse („Lieben Dank für die weitere Bearbeitung!“) stört nicht mehr. Enthält eine solche Zeile Ziffern oder besteht sie nur aus ein bis zwei Wörtern (zum Beispiel ein anderes Land), bleibt die Bestellung unklar und es entsteht ein Entwurf. Text hinter dem Ort in derselben Zeile führt weiterhin zu einem Entwurf.

## [0.6.2] - 2026-12-07

Der Dankestext lässt sich jetzt in den Optionen hinterlegen, der Steuerhinweis steht ganz oben im Schlusstext, und der Steuersatz richtet sich nach der Hauptleistung.

### Neu
- **Dankestext am Ende der Rechnung:** Neue Einstellung, zum Beispiel „Vielen Dank für Ihre Bestellung und Ihr Vertrauen.“ Der Text steht ganz unten im Schlusstext, nach Bestellnummer und Steuerhinweis. Hintergrund: Setzt die Integration den Schlusstext (Bestellnummer, Steuerhinweis), übernimmt Lexware den Standardtext der Vorlage nicht mehr. Die Einstellung gilt für alle Quellen gleich; leer gelassen erscheint nichts, wie bisher.

### Geändert
- **Steuerhinweis ganz oben:** Der Schlusstext beginnt jetzt mit dem Steuerhinweis, dann folgt die Bestellnummer. So steht der Hinweis direkt unter dem Sternchen der Vorlage.
- **Steuersatz nach der Hauptleistung:** Der Steuersatz der ganzen Rechnung ist der Satz der teuersten Position, Rabattzeilen zählen nicht. Er gilt für alle Zeilen, auch für die Installationsleistung als eigene Zeile. Ob die Rechnung ohne Umsatzsteuer ausgestellt wird, hängt ebenfalls nur noch an dieser Position. Bei Rechnungen, in denen alle Positionen gleich besteuert sind, ändert sich nichts.

## [0.6.1] - 2026-12-07

Bei Ticket-Rechnungen steht jetzt der Name der Teilnehmer auf der Rechnung, und unklare Bestellungen legen keine neuen Kunden mehr in Lexware an.

### Neu
- **Teilnehmer auf der Rechnung:** Unter jeder Ticketposition steht eine Zeile „Teilnehmer: Vorname Nachname“. Gibt es mehrere Teilnehmer, stehen alle Namen durch Komma getrennt in dieser Zeile. Das gilt auch, wenn Käufer und Teilnehmer dieselbe Person sind. Rabattzeilen bekommen keine Teilnehmerzeile.

### Geändert
- **Keine neuen Kunden bei unklaren Bestellungen:** Ist die Rechnungsadresse oder etwas anderes unklar und es entsteht nur ein Entwurf, legt die Integration in Lexware keinen neuen Kontakt mehr an. Ein Kontakt mit möglicherweise falscher Anschrift würde sonst bei jeder späteren Bestellung derselben Person wiederverwendet. Einen bereits vorhandenen, eindeutig passenden Kunden verknüpft sie weiterhin. Den neuen Kontakt legst du beim Fertigstellen des Entwurfs selbst an. Klare Bestellungen laufen wie bisher.
- Bei abweichender Rechnungsadresse steht der Teilnehmer nicht mehr im Schlusstext der Rechnung, sondern in der Zeile unter der Position.

## [0.6.0] - 2026-12-07

Bestellungen aus Wix lassen sich jetzt auf Knopfdruck oder ganz von selbst abrufen.

### Neu
- **Schalter „Automatisch abrufen“:** Ist er an, holt die Integration Ticket- und Shop-Bestellungen im eingestellten Abstand aus Wix und verarbeitet sie wie Bestellungen aus dem Webhook. Beim Einschalten läuft sofort ein erster Abruf. Der Schalter ist nach der Einrichtung aus und bleibt nach einem Neustart erhalten. Schlägt ein Abruf fehl, kommt eine Meldung (dieselbe Störung nur einmal), und der nächste Abruf läuft normal weiter.
- **Zwei Buttons „Ticket-Bestellungen abrufen“ und „Shop-Bestellungen abrufen“:** Sie holen die Bestellungen sofort, auch wenn der automatische Abruf aus ist, und melden danach, wie viele neu übernommen wurden.
- **Sensor „Letzter Abruf“** mit dem Zeitpunkt des letzten erfolgreichen Abrufs.
- **Neue Einstellung „Abstand des automatischen Abrufs“** (Vorgabe 5 Stunden, mindestens 5 Minuten).
- **Zeitraum automatisch:** Im Testmodus gilt der Testzeitraum. Im Livebetrieb geht jeder Abruf vom letzten erfolgreichen Abruf drei Tage zurück, aber nie vor das Startdatum. Bekannte Bestellungen werden nicht doppelt verarbeitet.

### Verbessert
- **Artikel werden toleranter gefunden:** Die Integration ignoriert Leerzeichen am Rand der Artikelnummer und die Groß- und Kleinschreibung. Findet der Filter von Lexware (er vergleicht exakt) nichts, durchsucht sie die Artikelliste selbst. Vorher blieb die Position in so einem Fall eine freie Position ohne Bezeichnung und Text aus Lexware, ohne dass es auffiel.

## [0.5.0] - 2026-12-07

Bestellungen aus dem Wix-Shop werden jetzt wie die Event-Tickets in Lexware-Rechnungen verwandelt.

### Neu
- **Shop-Bestellungen übernehmen:** `wix_lexware.import_wix_orders` holt jetzt auch Bestellungen aus Wix Stores (Voreinstellung `source: all`, alternativ `events` oder `shop`). Bestellungen anderer Wix-Apps (Tickets, Buchungen) werden dabei übergangen, Tickets laufen weiter über den Event-Import.
- **Zahlart aus den Wix-Zahlungen:** Die Zahlart steht nicht in der Bestellung selbst. Die Integration liest sie aus den Zahlungen: PayPal, Karte (Stripe) oder Offline. Eine offene Bestellung ohne Zahlung gilt als Vorkasse. Kennt die Integration eine Zahlart nicht, entsteht nur ein Entwurf mit dem Rohwert im Hinweis.
- **Artikelnummern nach deinem Schema:** Jede Variante eines Shop-Produkts ist ein eigener Produkt-Artikel in Lexware. Die Nummer folgt deinem Schema aus Produktkürzel und Größe, zum Beispiel `TODAAIO0150` (All in One, 1-5 Mitarbeiter), `TODAEKF0610` (Erstkontaktbogen, 6-10) oder `TOKLSet1020`. Größen: 1-5 = 0150, 6-10 = 0610, 10-20 = 1020, 20+ = 2000. Die Kürzel aller 37 Wix-Produkte stehen im Code. Für ein neues Produkt ohne Kürzel entsteht eine Kurzform aus dem Namen (höchstens 18 Zeichen), bis das Kürzel nachgetragen ist. Bei bekannten Produkten gilt immer das Schema, die SKU in Wix (teils mit Endung I oder N) zählt nur bei Produkten ohne Kürzel. Neue Artikel heißen "Nummer - Produktname – Option".
- **Installationsservice als eigene Zeile:** Wählt ein Kunde "Installationsservice: Ja", steckt der Betrag im Wix-Preis. Die Rechnung zeigt dann das Produkt zum Grundpreis und darunter den Artikel `INSTALL` aus Lexware mit seinem Preis (derzeit 50 €). Der Preis kommt aus dem Lexware-Artikel, ändert er sich dort, gilt der neue Betrag. Gibt es `INSTALL` in Lexware nicht, hat keinen Preis oder ist der Wix-Preis nicht höher, entsteht nur ein Entwurf mit Hinweis, die Position bleibt eine Zeile mit "Installationsservice: Ja".
- **Bezeichnung und Beschreibung aus Lexware:** Findet die Integration den Artikel, übernimmt die Rechnung dessen Bezeichnung und Beschreibung. Das gilt auch für Veranstaltungen.
- **Artikelpreise an Wix anpassen (Option, standardmäßig aus):** Weicht der Preis aus Wix vom Preis eines vorhandenen Artikels ab, passt die Integration den Artikel in Lexware an. Das passiert nur bei echten Rechnungen, nie im Testmodus, und scheitert die Anpassung, entsteht die Rechnung trotzdem. Auf der Rechnung steht immer der Preis aus Wix.
- **Versand, Gutschein, Erstattung:** Versandkosten über 0 € stehen als eigene Zeile, ein Gutschein als Rabattzeile. Eine vollständig erstattete oder stornierte Bestellung bekommt keine Rechnung, eine teilweise erstattete nur einen Entwurf. Weicht die Summe der Positionen vom Bestellbetrag ab oder weist Wix Steuer aus, entsteht ebenfalls nur ein Entwurf.

### Noch offen
- Buchungen (Wix Bookings) folgen, sobald es echte Buchungen zum Prüfen gibt.

## [0.4.3] - 2026-12-07

Die Rabattzeile für einen Gutschein trägt keinen Leistungszeitraum mehr.

### Behoben
- **Rabattzeile mit Leistungszeitraum:** Löst jemand einen Gutscheincode ein, stand unter der Zeile "Rabatt (Gutscheincode …)" der Zusatz "Leistungszeitraum: …" des Tickets. Der Zeitraum gehört nur zu den Tickets, die Rabattzeile bleibt jetzt ohne Zusatz. Die Summe der Rechnung ändert sich dadurch nicht.

## [0.4.2] - 2026-12-07

Abweichende Rechnungsadressen werden auch erkannt, wenn der Text das Wort "Rechnung" nicht enthält, und der Käufer wird nicht mehr mit der Adresse eines Teilnehmers vermischt. Außerdem übernimmt die Rechnung Bezeichnung und Beschreibung eines verknüpften Artikels aus Lexware.

### Behoben
- **Rechnungsadresse nicht erkannt:** Die Integration suchte das Freitextfeld des Anmeldeformulars bisher nur an dem Wort "Rechnung" im eingetragenen Text. Hatte jemand einfach "Physiopraxis Münstermann, Poststr. 20, 22946 Trittau" eingetragen, wurde die Adresse ignoriert, und die Rechnung ging an den Käufer mit der privaten Adresse eines Teilnehmers. Jetzt wird das Feld auch an seiner Kennung erkannt (`custom-1681120fed3`), und als Notlösung jedes Freitextfeld mit einer fünfstelligen Postleitzahl.
- **Teilnehmer bei mehreren Tickets:** In der Anmerkung stehen jetzt alle Teilnehmer der Bestellung, bisher stand dort der Käufer.

### Neu
- **Bezeichnung und Beschreibung aus Lexware:** Findet die Integration den Artikel zur Position, übernimmt die Rechnung dessen Bezeichnung und Beschreibung (zum Beispiel den Termin) aus Lexware, statt den Veranstaltungstitel aus Wix und "Ticket: …" zu schreiben. Die Texte pflegst du damit nur noch in Lexware. Hat der Artikel keine Beschreibung, bleibt es bei "Ticket: …" und dem Leistungszeitraum. Ohne verknüpften Artikel ändert sich nichts.
- **Käufer weicht vom Teilnehmer ab:** Hat jemand Tickets für andere gekauft und keine eindeutige Rechnungsadresse eingetragen, entsteht nur ein Entwurf mit dem Hinweis, dass die Adresse im Formular dem Teilnehmer gehört. Die Rechnung geht dann nicht versehentlich an die falsche Anschrift.

## [0.4.1] - 2026-12-07

Die Artikelnummern sind kürzer (höchstens 18 Zeichen) und enthalten nur noch Buchstaben und Ziffern. Außerdem prüft die Integration jetzt den Typ vorhandener Artikel.

### Geändert
- **Typ prüfen:** Gibt es einen Artikel mit der Nummer schon, aber als Produkt statt als Service (oder umgekehrt), verwendet die Integration ihn nicht, sondern schreibt die Position als freie Zeile und vermerkt es im Protokoll. Veranstaltungen müssen in Lexware als Service angelegt sein, Shop-Artikel als Produkt.
- **Artikelnummern höchstens 18 Zeichen:** Lexware nimmt längere Nummern nicht an. Aus "KGG Zertifikat Bensheim 01/2027" mit dem Ticket "Early Bird KGG" wird jetzt `KGG-BENS-0127-EB`, aus "Webinar: Screening in Therapie und Training 02/2027" mit "Screening Webinar" wird `W-SCRE-0227-SW`. Der Termin (MM/JJJJ) wird zu MMJJ, Umlaute werden zu ae, oe, ue, Füllwörter wie "Zertifikat", "Therapie", "und" fallen weg, Webinare tragen ein W. Bei der Ticketart zählen die Anfangsbuchstaben der Wörter, die nicht schon im Titel stehen. Ist die Nummer trotzdem zu lang, werden die Wörter weiter gekürzt.

## [0.4.0] - 2026-12-07

Veranstaltungen und Produkte werden als Artikel in Lexware angelegt und auf den Rechnungen verknüpft. Außerdem zeigt das Leistungsdatum nur noch den ersten Tag.

### Neu
- **Artikel in Lexware:** Jede Veranstaltung wird je Tickettyp als Artikel vom Typ *Dienstleistung* angelegt, Shop-Produkte als *Produkt*. Die Position auf der Rechnung ist mit diesem Artikel verknüpft (Positionstyp *Dienstleistung* beziehungsweise *Material*). Der Preis auf der Rechnung bleibt der tatsächlich bezahlte Preis des Tickets.
- **Artikelnummern:** Sie setzen sich aus Thema, Ort, Termin und Ticketart zusammen, zum Beispiel wird "KGG Zertifikat Beispielstadt 01/2027" mit dem Ticket "Early Bird KGG" zu `KGG-ZERT-BEIS-0127-EB-KGG`. Der Termin am Ende des Titels (MM/JJJJ) wird zu MMJJ, Kürzel in Großbuchstaben bleiben ganz, andere Wörter werden auf vier Buchstaben gekürzt, bei der Ticketart zählen die Anfangsbuchstaben. Vor dem Anlegen sucht die Integration in Lexware nach dieser Nummer. Gibt es den Artikel schon, wird er verwendet, es entstehen keine Doppelungen.
- **Testmodus:** Hier entstehen keine Artikel, denn sie lassen sich in Lexware nicht per Schnittstelle löschen. Gibt es den Artikel schon, wird er verwendet, sonst bleibt es eine freie Position.
- **Webhook:** Positionen können optional die Felder `article_number` und `article_title` mitbringen. Ohne sie bleibt die Position frei, wie bisher.

- **Gutscheine:** Wix nennt den Ticketpreis vor dem Rabatt und den Rabatt getrennt. Bisher wäre deshalb der volle Preis auf der Rechnung gelandet, obwohl der Kunde weniger bezahlt hat (zum Beispiel 490 € statt 441 € bei einem Gutschein über 49 €). Jetzt steht der reguläre Preis in der Position und darunter eine eigene Zeile "Rabatt (Gutscheincode CARE)" mit negativem Betrag, sodass die Rechnung dem bezahlten Betrag entspricht.
- **Summenprüfung:** Stimmt die Summe der Rechnungspositionen nicht mit dem Betrag der Wix-Bestellung überein, entsteht nur ein Entwurf, und du wirst benachrichtigt.

### Geändert
- **Leistungsdatum:** Im Feld *Leistungsdatum* der Rechnung steht nur noch der erste Tag der Veranstaltung. Bei mehrtägigen Veranstaltungen erschien bisher der ganze Zeitraum dort. Den kompletten Zeitraum (von – bis) nennt weiterhin der Text der Position, zum Beispiel "Leistungszeitraum: 14.01.2027 – 17.01.2027".
- **Abweichende Rechnungsadresse:** Zusätze wie "Z.Hd. Max Beispiel" aus dem Freitextfeld werden erkannt, aber nicht mehr in die Anmerkung der Rechnung geschrieben. Der Teilnehmer steht weiterhin in der Anmerkung.

## [0.3.0] - 2026-12-07

Rechnungen hängen jetzt an Kunden in Lexware Office. Bestehende Kunden werden verwendet, fehlende angelegt.

### Neu
- **Bestehende Kunden werden erkannt:** Vor der Rechnung sucht die Integration den Kunden in Lexware. Privatpersonen erkennt sie an der E-Mail-Adresse, Firmen am Namen, jeweils nur bei genauer Übereinstimmung (Groß- und Kleinschreibung spielt keine Rolle). Lexware sucht selbst nach Teilstücken, deshalb prüft die Integration das Ergebnis noch einmal genau. Ein gefundener Kunde wird mit seiner ID an die Rechnung gehängt. Name und Adresse kommen dann aus Lexware und werden nicht überschrieben.
- **Neue Kunden werden angelegt:** Gibt es noch keinen Kunden, entsteht einer mit der Rolle *Kunde*, der Rechnungsadresse und der E-Mail-Adresse. Die Rechnung hängt an diesem neuen Kunden. Bei einem Fehler nach dem Anlegen legt ein erneuter Versuch den Kunden nicht noch einmal an.
- **Im Testmodus entstehen keine Kunden.** Kunden lassen sich in Lexware nicht so leicht löschen wie Entwürfe. Im Testmodus werden bestehende Kunden trotzdem gefunden und verwendet, damit du die Zuordnung prüfen kannst. Ohne Treffer steht die Adresse nur auf dem Entwurf.
- **Mehrere Treffer:** Passen mehrere Kunden in Lexware zur selben E-Mail-Adresse oder zum selben Firmennamen, entsteht nur ein Entwurf ohne Kundenverknüpfung und du bekommst eine Benachrichtigung. Du ordnest den Kunden in Lexware selbst zu und stellst die Rechnung fertig.

### Hinweis
- Die Kundensuche und das Anlegen nutzen die Kontakte-Schnittstelle von Lexware. Die Feldnamen stammen aus der Dokumentation und sind noch nicht an echten Daten bestätigt. Der Testmodus prüft das gefahrlos, denn er legt keine Kunden an.

## [0.2.1] - 2026-12-07

Korrigiert den Zahlungshinweis bei Vorkasse-Bestellungen, die bereits bezahlt sind.

### Behoben
- **Zahlungshinweis bei bezahlter Vorkasse:** Hat ein Kunde die Vorkasse-Rechnung schon überwiesen und ist die Bestellung in Wix als bezahlt markiert, stand auf der Rechnung "bereits per prepayment beglichen". Jetzt steht dort "Der Rechnungsbetrag wurde bereits per Überweisung beglichen." Das betrifft Bestellungen aus Wix Events, deren Status auf "bezahlt" steht, obwohl die Zahlart Vorkasse ist.

## [0.2.0] - 2026-12-07

Ticketbestellungen aus Wix Events werden zu Rechnungen in Lexware Office. Das ist die erste Bestellart, die Wix direkt mit Lexware verbindet.

### Neu
- **Dienst `import_wix_orders`:** Holt die Ticketbestellungen eines Zeitraums aus Wix Events und verarbeitet sie wie Bestellungen aus dem Webhook. Testmodus (nur Entwürfe), Testzeitraum, Startdatum, Freigabe und der Schutz vor doppelten Rechnungen gelten unverändert.
- **Zuordnung der Zahlart:** `payPal` wird zu PayPal, `offline` zu Vorkasse (Rechnung zum Überweisen, noch unbezahlt), jede andere bezahlte Art zu Stripe. Die Wix-Bezeichnung steht dann im Protokoll von Home Assistant.
- **Stornierte, abgelehnte, nicht abgeschlossene und kostenlose Bestellungen** werden übersprungen, es entsteht keine Rechnung.
- **Leistungsdatum aus der Veranstaltung:** Die Integration liest Titel, Beginn und Ende der Veranstaltung in Wix. Das Leistungsdatum der Rechnung ist der Termin, mehrtägige Veranstaltungen werden als Leistungszeitraum ausgewiesen. Die Position nennt die Veranstaltung, die Beschreibung den Tickettyp.
- **Abweichende Rechnungsadresse:** Das Freitextfeld der Anmeldung wird ausgewertet. Eine eindeutig erkannte Adresse mit Empfänger, Straße, Postleitzahl und Ort ersetzt die Adresse aus dem Formular. Der Teilnehmer steht dann in der Anmerkung der Rechnung. Steht nur ein Hinweis ohne Postleitzahl im Feld, gilt die Adresse aus dem Formular und der Hinweis kommt in die Anmerkung.
- **Unklare Fälle werden nur Entwurf:** Ist die Rechnungsadresse nicht eindeutig, fehlt die Adresse im Formular, ist der Termin der Veranstaltung unbekannt oder weist Wix Steuer aus, entsteht auch im echten Betrieb und im Automatikmodus nur ein Entwurf in Lexware. Du bekommst eine Benachrichtigung mit dem Grund, prüfst den Entwurf und stellst ihn selbst fertig. Ein Freigabeschritt entfällt dafür.
- **Kurzfassung beim Abruf:** `fetch_wix_orders` hat das Feld *Kurzfassung*. Es zeigt nur Nummer, Datum, Status, Zahlart, Betrag und Positionen, ohne Namen und Adressen.

### Logo
- Die Integration hat ein eigenes Logo. Es steht im Kopf der README und liegt als `assets/logo.svg` im Repository. Als PNG in `custom_components/wix_lexware/brand/` kann Home Assistant es als Symbol der Integration anzeigen.

### Hinweis
- Rechnungsnummern kommen ausschließlich aus Lexware. Die Integration liest keine Rechnungen von Wix und verschickt nichts über Wix.
- Der Abruf der Veranstaltung nutzt die Wix-Events-Schnittstelle in der Version 3. Ist sie nicht lesbar, wird die Bestellung zum Entwurf, statt mit falschem Datum fertig zu werden.

## [0.1.3] - 2026-12-07

Der Dienst `fetch_wix_orders` kann jetzt auch Ticketbestellungen aus Wix Events lesen.

### Neu
- **Quelle wählbar:** `fetch_wix_orders` hat ein neues Feld *Quelle*. `shop` (Standard) liest wie bisher Bestellungen über den Wix-Warenkorb. `events` liest die Ticketbestellungen aus Wix Events. Diese führt Wix in einer eigenen Schnittstelle und sie tauchten deshalb im bisherigen Abruf nicht auf.
- Die Event-Bestellungen kommen mit Zahlungsart, Rechnungspositionen, Steuer, Gesamtbetrag, Tickets und Formularangaben. Damit können wir als Nächstes die Zuordnung für Events bauen.
- Wix bietet für Events keinen Datumsfilter. Der Abruf liest daher die neuesten Bestellungen zuerst und hört auf, sobald sie älter sind als der gewünschte Zeitraum.

## [0.1.2] - 2026-12-07

Korrigiert den Abruf von Bestellungen ohne Enddatum.

### Behoben
- **Wix lehnte die Abfrage ohne Enddatum ab** ("Incorrect number of arguments for logical operator $and"). Wix erlaubt die Verknüpfung `$and` nur mit mindestens zwei Bedingungen. Ohne Enddatum, also bei der Prüfung des Schlüssels in der Einrichtung und beim Dienst `fetch_wix_orders` ohne *Bis*, bestand der Filter aber nur aus einer Bedingung. Jetzt steht eine einzelne Bedingung allein im Filter. Die Meldung zeigte außerdem, dass der Schlüssel selbst gültig ist und Bestellungen lesen darf.

## [0.1.1] - 2026-12-07

Korrigiert die Prüfung des Wix-Schlüssels in der Einrichtung.

### Behoben
- **Der Wix-Schlüssel wurde abgelehnt, obwohl er gültig war.** Die Einrichtung prüfte ihn mit einem Aufruf der Website-Eigenschaften. Dafür braucht der Schlüssel eine zusätzliche Berechtigung, die für die Integration gar nicht nötig ist und die man beim Anlegen des Schlüssels nicht ohne Weiteres auswählt. Jetzt wird mit genau dem Zugriff geprüft, den die Integration braucht, nämlich dem Lesen von Bestellungen. Damit reichen die Berechtigungen für Wix Stores, Wix eCommerce, Wix Bookings und Wix Events.
- Meldet Wix einen Fehler, steht die Meldung von Wix (zum Beispiel welche Berechtigung fehlt) jetzt im Protokoll von Home Assistant. Der Schlüssel selbst wird nie protokolliert.

## [0.1.0]
### Neu
- **Erstes Grundgerüst.** Die Integration nimmt Bestellungen aus Wix an einer Webhook-Adresse entgegen, legt dafür in Lexware Office eine Rechnung an und speichert das PDF unter `config/wix_lexware/rechnungen/`. Sie ist als Dienst-Integration über die Oberfläche einzurichten; dabei prüft sie den Lexware-API-Schlüssel und zeigt dir die Webhook-Adresse samt Geheimnis zum Eintragen in Wix.
- **Zwei Abläufe zur Wahl** (jederzeit in den Optionen änderbar): *Automatisch* stellt die Rechnung sofort fertig. *Freigabe in Home Assistant* hält jede Bestellung an, benachrichtigt dich und legt die Rechnung erst an, wenn du sie mit `wix_lexware.approve_order` freigibst oder mit `wix_lexware.reject_order` ablehnst.
- **Testmodus als Schalter.** Der Schalter *Testmodus* ist nach der Einrichtung **an**. Solange er an ist, entstehen für jede Bestellung nur **Entwürfe** in Lexware: keine Rechnungsnummer, kein PDF, keine Freigabe, und das Startdatum gilt nicht, damit du mit Bestellungen der letzten Wochen testen kannst. Statt des Startdatums legst du in den Optionen einen **Testzeitraum** (ab / bis, beide optional) fest. Bestellungen außerhalb davon werden im Testmodus ausgelassen. Die Entwürfe löschst du in Lexware einfach, eine Stornierung ist nicht nötig. Schaltest du den Testmodus aus, entstehen echte, fertige Rechnungen, und die Testbestellungen werden vergessen. So lässt sich dieselbe Bestellung danach echt verarbeiten, ohne dass sie als Doppelung abgewiesen wird. Dafür kommt eine Benachrichtigung, wie viele Testbestellungen vergessen wurden.
- **Wix-Anbindung (Grundlage).** In der Einrichtung und in den Optionen kann ein **Wix-API-Schlüssel** eingetragen werden (optional). Die Integration prüft ihn und findet die Website-ID selbst, wenn das Wix-Konto nur eine Website hat; sonst trägst du die ID ein. Der Schlüssel wird nur als Zugangsdaten an Wix gesendet und nur zum Lesen verwendet.
- **Neuer Dienst `wix_lexware.fetch_wix_orders`.** Liest Bestellungen aus Wix für einen Zeitraum (Kaufdatum) und zeigt sie unverändert an. Es wird nichts angelegt oder verändert. Damit lässt sich die Verbindung prüfen und sehen, wie deine echten Bestellungen aus Shop, Buchungen und Events aufgebaut sind, bevor sie zu Rechnungen werden. Die Antwort enthält Kundendaten und ist nur für dich bestimmt.
- **Steuerhinweise je Bereich.** Auf jeder Rechnung steht als Schlusstext ein Hinweis, der zum Bereich passt. Vorgabe für Buchungen und Events ist die Steuerbefreiung nach § 4 Nr. 21 a) bb) UStG, für Shop-Käufe der Hinweis nach § 19 UStG (Kleinunternehmer). Die Texte sind in den Optionen änderbar oder leer zu lassen. Rechnungen ohne Umsatzsteuer sind jetzt standardmäßig an, wenn alle Positionen 0 % haben.
- **Leistungsdatum aus dem Veranstaltungstermin.** Die Bestellung kann `service_from` und optional `service_to` mitbringen. Daraus wird das Leistungsdatum der Rechnung, bei mehreren Tagen ein Leistungszeitraum. Jede Position kann zusätzlich einen eigenen Termin mitbringen (`items[].service_from` / `service_to`). Er steht in der Positionsbeschreibung, zum Beispiel *Leistungszeitraum: 12.05.2027 – 14.05.2027*. Das Leistungsdatum der Rechnung ist der früheste Beginn und bei mehreren Terminen mit Ende am spätesten. Ohne Angabe gilt wie bisher der Tag der Bestellung.
- **Keine doppelten Rechnungen.** Jede Bestellung hat einen Schlüssel aus Quelle und Bestellnummer, zum Beispiel `shop:10001`. Schickt Wix dieselbe Bestellung noch einmal, wird sie erkannt und nicht erneut verarbeitet. Schlägt ein späterer Schritt fehl, etwa das Laden des PDFs, macht `wix_lexware.retry_order` dort weiter und legt die Rechnung nicht noch einmal an.
- **Startdatum, damit nichts Altes angefasst wird.** Beim Einrichten legst du den ersten Tag fest, für den Rechnungen entstehen; vorbelegt ist der heutige Tag. Bestellungen, die vor diesem Tag aufgegeben wurden (in der Zeitzone von Home Assistant), werden ignoriert: keine Rechnung, keine Benachrichtigung, und Wix bekommt trotzdem die Antwort 200, damit es die Meldung nicht wiederholt. Von ignorierten Bestellungen bleibt nur der Schlüssel erhalten, keine Kundendaten. Das Datum lässt sich in den Optionen ändern; schon ignorierte Bestellungen werden dadurch nicht nachgeholt.
- **Zahlarten:** Bei PayPal und Stripe steht auf der Rechnung, dass der Betrag bereits beglichen wurde. Bei Vorkasse bekommt sie ein Zahlungsziel (Standard 14 Tage).
- **Sensoren** für Bestellungen zur Freigabe, fehlgeschlagene Bestellungen (mit Fehlertext) und die letzte Rechnungsnummer.
### Hinweise
- **Noch nicht enthalten:** die Abbildung der echten Wix-Bestelldaten (Booking, Shop, Events) auf das neutrale Format, das der Webhook erwartet, und der Versand der Rechnung per Mail. Beides folgt, sobald Beispielbestellungen vorliegen. Bis dahin lässt sich der Ablauf mit einer selbst gesendeten Testbestellung ausprobieren (siehe README).
- Die Integration holt nichts selbst aus Wix ab und vergleicht auch nicht mit bestehenden Rechnungen in Lexware. Das Startdatum ist die Grenze zwischen dem, was du von Hand erledigt hast, und dem, was automatisch läuft.
- Die Rechnung enthält die Anschrift direkt; Kontakte werden in Lexware noch nicht angelegt oder zugeordnet.
- Die Lexware-API kann einen Entwurf nicht nachträglich fertigstellen. Deshalb fällt die Freigabe vor das Anlegen der Rechnung und nicht dahinter.
- Steuersätze werden so übernommen, wie die Bestellung sie nennt. Ob eine Leistung steuerfrei ist, entscheidest du. Die Hinweistexte sind Vorschläge; lass die Formulierung von deinem Steuerberater bestätigen.
- Ohne gespeicherten Zustand ist der Testmodus an. Auch nach einem Neustart bleibt er so, wie du ihn gesetzt hast. Nach einem Neustart macht die Integration bei Bestellungen weiter, die mittendrin stehen geblieben waren, auch bei bereits freigegebenen.
