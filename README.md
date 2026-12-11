# Wix → Lexware

<p align="center"><img src="assets/logo.svg" alt="Logo: Home Assistant verbindet Wix und Lexware Office" width="160"></p>

Home-Assistant-Integration, die neue Bestellungen aus Wix (Booking, Shop, Events) als Rechnungen in **Lexware Office** anlegt.

Sie holt Ticket- und Shop-Bestellungen per Wix-API ab, legt die Rechnung an, verschickt sie auf Wunsch per Mail und meldet bezahlte Rechnungen an Wix zurück. Du behältst die Kontrolle: Freigabe, Mailversand und Zahlungsmeldung laufen auf Wunsch erst nach deiner Bestätigung in Home Assistant.

## So funktioniert es

1. Die Integration holt neue Bestellungen aus Wix ab, von Hand per Button oder automatisch im eingestellten Abstand (siehe [Abruf](#abruf-von-hand-oder-automatisch)). Dafür brauchst du einen Wix-API-Schlüssel.
2. Sie merkt sich jede Bestellung unter einem Schlüssel wie `shop:10001`. Dieselbe Bestellung wird nie zweimal verarbeitet.
3. Liegt die Bestellung **vor dem Startdatum**, wird sie ignoriert (siehe unten). Sonst geht es je nach Ablauf (Optionen) weiter:
   - **Automatisch:** Die Rechnung wird sofort in Lexware angelegt und fertiggestellt.
   - **Freigabe in Home Assistant:** Du bekommst eine Benachrichtigung und gibst mit `wix_lexware.approve_order` frei (oder lehnst mit `wix_lexware.reject_order` ab). Erst dann entsteht die Rechnung.
   - **Testmodus (Schalter, nach der Einrichtung an):** Es entstehen nur Entwürfe in Lexware, siehe [Testmodus](#testmodus-erst-probieren-dann-echt).
4. Nach dem Fertigstellen liest die Integration die Rechnungsnummer und lädt das PDF nach `config/wix_lexware/rechnungen/`. Die Kopie dient nur als Notlösung für den Mailversand und wird nach der Einstellung *PDF-Kopien aufbewahren (Tage)* (Vorgabe 3, 0 = nie löschen) aufgeräumt, sobald die Mail erledigt ist. Die PDFs der Angebote liegen getrennt in `config/wix_lexware/angebote/` und werden ebenso aufgeräumt.
5. Auf Wunsch geht die Rechnung per Mail an den Kunden, und eine in Lexware bezahlte Rechnung wird in Wix als bezahlt markiert (siehe unten).

Die Lexware-API kann einen Entwurf nicht nachträglich fertigstellen. Deshalb findet die Freigabe in Home Assistant *vor* dem Anlegen statt.

**Rechnungsdatum:** Es ist der Tag, an dem die Integration die Rechnung anlegt, nicht der Bestelltag. Das Zahlungsziel rechnet Lexware von diesem Tag aus. Das Leistungsdatum ist bei Tickets der erste Tag der Veranstaltung, sonst der Bestelltag.

**Meldungen aufs Handy:** Mit der Companion-App kannst du in den Einstellungen ein Handy für Meldungen wählen. Trägst du dort die Adresse deines Dashboards ein, öffnet das Antippen einer Meldung direkt dieses Dashboard.

## Wix-Anbindung

Trage in der Einrichtung (oder später in den Optionen) einen **Wix-API-Schlüssel** ein. Du legst ihn unter manage.wix.com/account/api-keys an, beschränkt auf deine Website und mit den Berechtigungen für Wix Stores, Wix eCommerce, Wix Bookings und Wix Events. Wix bietet dort nur Pakete mit *Verwalten* an. Die Integration liest damit ausschließlich, behandle den Schlüssel trotzdem wie ein Passwort. Hat dein Konto nur eine Website, findet die Integration die Website-ID selbst, sonst trägst du sie ein.

**Shop-Bestellungen** liest die Integration aus Wix eCommerce. Die Zahlart holt sie aus den Zahlungen der Bestellung (PayPal, Karte oder Offline). Eine offene Bestellung ohne Zahlung gilt als Vorkasse. Jede Variante eines Produkts (zum Beispiel Mitarbeiterzahl 1-5) wird ein eigener Produkt-Artikel in Lexware mit einer Nummer nach dem Schema Produktkürzel plus Größe, zum Beispiel `TODAAIO0150` (1-5 = 0150, 6-10 = 0610, 10-20 = 1020, 20+ = 2000). Die Kürzel stehen in `core/articles.py` (`PRODUCT_CODES`). Wählt der Kunde den Installationsservice, steht er als eigene Zeile mit dem Artikel `INSTALL` aus Lexware (Preis von dort) auf der Rechnung, das Produkt zum Grundpreis. Mit der Option *Artikelpreise an Wix anpassen* zieht die Integration abweichende Preise vorhandener Artikel nach (nur echte Rechnungen). Versandkosten über 0 € stehen als eigene Zeile, ein Gutschein als Rabattzeile. Vollständig erstattete Bestellungen bekommen keine Rechnung, teilweise erstattete nur einen Entwurf.

Der Dienst `wix_lexware.fetch_wix_orders` (Entwicklerwerkzeuge → Aktionen) zeigt Bestellungen eines Zeitraums unverändert an. Er legt nichts an und verändert nichts. Mit `source: events` liest er Ticketbestellungen aus Wix Events, mit `summary: true` zeigt er nur Nummer, Datum, Status, Zahlart, Betrag und Positionen ohne Namen und Adressen.

### Kunden in Lexware

Jede Rechnung gehört zu einem Kunden in Lexware Office. Die Integration sucht ihn zuerst: Privatpersonen über die E-Mail-Adresse, Firmen über den Namen, jeweils nur bei genauer Übereinstimmung. Ein gefundener Kunde wird verwendet, seine Adresse in Lexware bleibt unverändert. Weicht die Adresse aus der Bestellung (Straße, PLZ, Ort) von der Rechnungsadresse des Kunden in Lexware ab, entsteht nur ein Entwurf, den du prüfst. Das gilt auch, wenn der Kunde in seiner Anmerkung etwas zur Adresse schreibt (Wörter wie *Adresse*, *Anschrift*, *abweichend*); dann legt die Integration auch keinen neuen Kunden an. Gibt es noch keinen, wird er mit Rolle *Kunde* angelegt, im Testmodus aber nicht. Bei mehreren Treffern entsteht nur ein Entwurf, den du in Lexware dem richtigen Kunden zuordnest.

### Abruf: von Hand oder automatisch

Auf der Geräteseite *Wix → Lexware* gibt es:

- **Zwei Buttons**, *Ticket-Bestellungen abrufen* und *Shop-Bestellungen abrufen*. Ein Klick holt die Bestellungen sofort, auch wenn der automatische Abruf aus ist. Danach erscheint eine Meldung mit der Zahl der neuen Bestellungen.
- **Den Schalter *Rechnungsmails automatisch verschicken*.** An: Jede fertige Rechnung geht gleich per Mail an den Kunden. Aus: Die Mails warten auf den Button *Rechnungsmails verschicken*. Der Schalter wirkt sofort und bleibt nach einem Neustart erhalten. Ändert man die Einstellung *Rechnungsmail* in den Optionen, gilt wieder diese. Bei *keine Mail* lässt er sich nicht einschalten.
- **Den Schalter *Automatisch abrufen*** (nach der Einrichtung aus). Ist er an, holt die Integration Tickets und Shop im eingestellten Abstand selbst (Einstellung *Abstand des automatischen Abrufs*, Vorgabe 5 Stunden, mindestens 5 Minuten) und beim Einschalten sofort einmal. Der Schalter bleibt nach einem Neustart erhalten. Fällt ein Abruf aus, kommt eine Meldung, und der nächste läuft normal weiter.
- **Den Sensor *Letzter Abruf*** mit dem Zeitpunkt des letzten erfolgreichen Abrufs.

Den Zeitraum bestimmt die Integration selbst. Im Testmodus gilt der Testzeitraum, im Livebetrieb geht es ab dem letzten erfolgreichen Abruf drei Tage zurück (mindestens ab dem Startdatum). Bekannte Bestellungen werden nie doppelt verarbeitet.

### Ticketbestellungen aus Wix Events übernehmen

`wix_lexware.import_wix_orders` holt die Ticket- und Shop-Bestellungen eines Zeitraums (`source`: `all`, `events` oder `shop`) und verarbeitet sie wie beim normalen Abruf: Testmodus, Testzeitraum, Startdatum und Freigabe gelten unverändert. Bekannte Bestellungen werden nicht doppelt verarbeitet.

- **Übersprungen** werden stornierte, abgelehnte, nicht abgeschlossene und kostenlose Bestellungen.
- **Zahlart:** `payPal` wird zu PayPal, `offline` zu Vorkasse, jede andere bezahlte Art zu Stripe.
- **Leistungsdatum** ist der erste Tag der Veranstaltung. Die Position nennt Veranstaltung, Tickettyp und den ganzen Zeitraum.
- **Rechnungsadresse:** Eine eindeutig erkannte abweichende Adresse aus dem Freitextfeld (auch mit einer Überschriftenzeile wie „Rechnungsadresse“ oder „Rechnung bitte an“) ersetzt die Adresse aus dem Formular. Steht dort nur ein Hinweis ohne Postleitzahl, gilt die Adresse aus dem Formular und der Hinweis kommt in die Anmerkung. Ist die Angabe nicht eindeutig, entsteht nur ein Entwurf, den du in Lexware prüfst und selbst fertigstellst.
- **Was aus Entwürfen wird:** Stellst du einen Entwurf in Lexware fertig, übernimmt die Integration beim nächsten Abgleich (Abruf, Knopf *Zahlungen abgleichen*) Nummer und PDF, die Mail wartet dann immer auf deine Bestätigung. Löschst du ihn, steht die Bestellung auf *Entwurf gelöscht*, und es wird nichts neu angelegt; mit `retry_order` stößt du eine neue Rechnung an.
- **Weitere Gründe für einen Entwurf:** Termin der Veranstaltung nicht ermittelbar, Adresse im Formular fehlt, Wix weist Steuer aus, Zahlart und Status passen nicht zusammen.

## Zahlung von Lexware nach Wix

Bei Bestellungen mit Vorkasse (zum Beispiel von Hand gebucht) ist die Bestellung in Wix zunächst unbezahlt. Markierst du die Rechnung in Lexware als bezahlt, kann die Integration die Bestellung in Wix ebenfalls als bezahlt markieren.

- **Einstellung *Bezahlte Rechnungen an Wix melden*:** *Aus*, *Erst in Home Assistant bestätigen* (Vorgabe) oder *Automatisch*. Bei der Bestätigung bekommst du eine Meldung und bestätigst über die Auswahl *Wartende Zahlung* am Gerät *Wix → Lexware*: Rechnung wählen und *Gewählte Zahlung an Wix melden*, oder *Alle Zahlungen an Wix melden* für alle auf einmal. Für eine einzelne Bestellung gibt es auch den Dienst `wix_lexware.confirm_payment` (Bestellschlüssel). In der Spalte *Bezahlt* steht *Rechnung bezahlt*, wenn die Zahlung an Wix gemeldet ist, und *Bei Bestellung bezahlt* bei Rechnungen, die schon bei der Bestellung bezahlt waren (PayPal, Karte).
- **Auslöser:** Lexware meldet geänderte Zahlungen (`payment.changed`) an eine öffentliche https-Adresse von Home Assistant. Die Integration legt das Abonnement beim Start selbst an. Zusätzlich gleichen der Button *Zahlungen abgleichen*, der Dienst `wix_lexware.sync_payments` und der automatische Abruf ab.
- **Sicherheit:** Die Meldung von Lexware ist nur ein Anstoß. Der Zahlungsstand wird immer bei Lexware abgefragt (nur lesend), ein gefälschter Aufruf löst also nichts aus.
- **Wix:** Tickets werden über *Bestellung bestätigen* als bezahlt markiert, Shop-Bestellungen über den Zahlungsstatus. Der API-Schlüssel braucht die Berechtigung *Bestellungen verwalten*.

## Rechnung per Mail an den Kunden

Die Lexware-API kann keine Rechnung verschicken. Die Integration hängt deshalb das PDF der fertigen Rechnung selbst an eine Mail (frisch aus Lexware geladen, also inklusive deiner Änderungen von Hand) und schickt sie über dein Mailkonto (SMTP) an die Hauptadresse des Kunden in Lexware. Fehlt sie dort, gilt die Adresse aus der Wix-Bestellung.

- **Nur echte, fertige Rechnungen:** nie Entwürfe, nie Testbestellungen, nur mit gültiger Kundenadresse. Neu fertiggestellte Rechnungen werden einmal behandelt; ältere schickst du bei Bedarf mit dem Dienst.
- **Einstellung *Rechnung per Mail an den Kunden schicken*:** *Aus*, *Erst in Home Assistant bestätigen* (Vorgabe) oder *Automatisch*. Bei der Bestätigung bekommst du eine Meldung und schickst mit dem Button *Rechnungsmails verschicken* (am Gerät *Wix → Lexware*). Der Button versucht auch gescheiterte Mails noch einmal. Für eine einzelne Bestellung gibt es den Dienst `wix_lexware.send_invoice_mail` (Bestellschlüssel). Einzelne Rechnungen behandelst du über die Auswahl *Wartende Mail*: Wähle eine Rechnung, dann *Gewählte Mail als verschickt markieren* (du hast sie schon selbst aus Lexware verschickt, es geht nichts raus) oder *Gewählte Mail jetzt verschicken* (nur diese eine). Dasselbe ohne Auswahl macht der Dienst `wix_lexware.mark_mail_sent`.
- **E-Rechnung:** Bei Firmenkunden ist das Lexware-PDF eine ZUGFeRD-E-Rechnung. Sie geht unverändert als Anhang raus.
- **Feste Anhänge (AGB, Widerrufsbelehrung und Ähnliches):** Die Lexware-API liefert diese Texte nicht, deshalb legst du die Dateien selbst in den Ordner `config/wix_lexware/anhaenge` (legt die Integration an). In den Mail-Einstellungen wählst du dort getrennt, was an **Rechnungsmails zu Tickets** und was an **Rechnungsmails zu Shop-Bestellungen** geht, bei den Angebots-Einstellungen, was an die **Angebotsmail** geht. So können die AGB je Bereich verschieden sein. Die Auswahl listet, was im Ordner liegt, und ist mehrfach wählbar. **Fehlt eine gewählte Datei**, geht die Mail nicht raus: Sie steht als fehlgeschlagen da, du bekommst eine Meldung und kannst nach dem Ablegen der Datei erneut verschicken. Wird die Mail mit allen Anhängen größer als 20 MB (Gmail lehnt ab 25 MB ab), gilt das genauso.
- **Mailkonto:** Server, Port, Verschlüsselung, Benutzer, Passwort, Absender, Blindkopie, Betreff und Text stehen in den Einstellungen. Platzhalter (in geschweiften Klammern): *Rechnung:* `number`, `date`, `due_date`, `total`, `paid`, `item`, `items`, `quantity`, `service_date`, `participants`. *Bestellung:* `order_id`, `order_date`, `source`, `payment_method`, `note`, `today`. *Kunde:* `name`, `first_name`, `last_name`, `customer_email`, `customer_address`, `street`, `zip`, `city`, `country`. *Eigene Firma* (aus den Einstellungen): `company`, `owner`, `company_address`, `company_phone`, `company_email`, `company_web`, `company_tax_id`, `company_bank`, `signature`. Der Signaturblock darf selbst Platzhalter enthalten. Per SMTP landet keine Kopie in *Gesendet*, nutze dafür die Blindkopie.
- **Stand:** Zeitpunkt, Empfänger und Fehler stehen pro Bestellung in Home Assistant. Lexware erfährt den Versand nicht.

## Bestellübersicht

**Fertiges Dashboard:** Die Integration bringt ein eigenes Dashboard mit. Lege unter *Einstellungen → Dashboards* ein neues Dashboard an, öffne es, wähle *Bearbeiten → Rohkonfigurationseditor* und trage ein:

```yaml
strategy:
  type: custom:wix-lexware
```

Es zeigt Status, Aktionen (auch einzelne Mails und Zahlungen), die Tabellen *Zu prüfen* und *Alle Bestellungen* und eine Kurzbeschreibung. Es baut sich bei jedem Öffnen aus den Entitäten der Integration auf und braucht keine Pflege. Die Datei dazu lädt die Integration selbst.

Wer lieber eine einzelne Karte baut: Der Sensor *Bestellübersicht* kennt alle Bestellungen und ihren Stand. Als Tabelle auf einem Dashboard: neue Karte vom Typ *Markdown*, im Code-Editor einfügen und die Entität (`sensor.…`) durch deine ersetzen. Du findest sie unter Einstellungen → Geräte & Dienste → Wix → Lexware.

```yaml
type: markdown
title: Wix → Lexware
content: |
  {% set orders = state_attr('sensor.wix_lexware_bestellubersicht', 'orders') or [] %}
  | Eingang | Quelle | Kunde | Status | Rechnung | Bezahlt | Mail | Hinweis |
  |---|---|---|---|---|---|---|---|
  {% for o in orders -%}
  | {{ o.eingang }} | {{ o.quelle }} | {{ o.kunde }} | {{ o.status }}{{ ' (Test)' if o.test else '' }} | {{ o.rechnung }} | {{ o.bezahlt }} | {{ o.mail }} | {{ (o.fehler | default('')) | replace('|', '/') }} |
  {% endfor %}
```

Angezeigt werden die neuesten 100 Bestellungen. Der Bestellschlüssel (`key`) steht in den Attributen des Sensors, falls du ihn für einen Dienst brauchst.

## Angebote aus Formularanfragen (Wix Forms)

Anfragen aus einem Wix-Formular werden zu Angeboten in Lexware Office. Die Integration liest die Einsendungen mit dem Wix-Schlüssel (Berechtigung für Wix Forms nötig), sucht oder legt den Kunden in Lexware an, rechnet die Positionen und legt das Angebot an. Optional geht es per Mail mit eigenem Text und einem Terminlink (zum Beispiel Doodle) an den Kunden.

- **Positionen:** Jedes gewählte Thema des Formulars ist eine eigene Position mit **eigenem Lexware-Artikel** (Menge = UE). Dazu kommen Handout mal Teilnehmerzahl, Kilometer (Hin- und Rückfahrt) und Spesen je Übernachtung. Preis, Einheit, Positionsbeschreibung und Steuerhinweis kommen aus den Artikeln. Es gilt der Steuersatz des ersten Themas für alle Positionen; haben die Artikel der Themen verschiedene Steuersätze, entsteht nur ein Entwurf.
- **Themen, Buchungsservices und Artikel:** Zu jedem Thema (jeder Option des Themenfelds im Formular) gehören ein **Buchungsservice** in Wix und ein **Artikel** in Lexware. Die UE ergeben sich aus der Dauer des Buchungsservices (Minuten geteilt durch *Minuten pro UE*). Beispiel: Dauer 600 Minuten bei 10 UE im Formular heißt 60 Minuten pro UE, mit 45 kämen 13,3 UE heraus. Die Zuordnung steht unter *Einstellungen → Angebote: Themen, Buchungsservices und Artikel zuordnen*: eine Seite je Thema, so viele wie das Formular Optionen hat.
- **Empfohlen: Zuordnung über die Notiz (intern) der Artikel.** Trage im Feld *Notiz (intern)* des Lexware-Artikels ein, wozu er gehört. Beim Öffnen der Zuordnung liest die Integration die Notizen aller Artikel und schlägt Buchungsservice und Artikel vor. Du kannst jeden Vorschlag ändern oder leeren; was du gespeichert hast, wird nie überschrieben.

  ```
  Formular: Screening in Therapie und Training - 10 UE
  Buchungsservice: Inhouse - Screening
  ```

  *Formular:* ist der Text der Option im Wix-Formular, *Buchungsservice:* der Name des Buchungsservices in Wix, beides genau so geschrieben (Groß- und Kleinschreibung und Leerzeichen sind egal). Ein Artikel kann mehrere Zeilen haben. Gehört derselbe Text zu mehreren Artikeln, gibt es keinen Vorschlag.
  Für die festen Positionen gibt es die Zeile *Rolle:* mit *Handout*, *Kilometer* oder *Spesen*. Die Integration schlägt den Artikel dann unter *Angebote aus Formularanfragen (Formular, Texte)* vor.

  ```
  Rolle: Kilometer
  ```

  Ohne passende Notiz bleibt das Feld leer, und du wählst den Artikel von Hand. Eine Notiz ist also nie Pflicht. Wird ein Artikel später umbenannt, bleibt die Zuordnung bestehen, denn gespeichert wird seine ID.
- **Wenn ein Thema keinen Artikel hat:** Hat nur ein Thema der Anfrage keinen Artikel, entsteht ein Entwurf in Lexware mit dem Grund in der Meldung. Hat kein Thema einen, steht die Anfrage als Fehler in der Übersicht und kann nach der Zuordnung mit *Fehlgeschlagene Anfrage wiederholen* erneut verarbeitet werden.
- **Regeln (alles einstellbar):** UE pro Tag (mehr UE heißt mehrere Tage), Übernachtung ab einer Entfernung (eintägig und mehrtägig getrennt), zusätzlicher Spesentag ab einer Entfernung, Übernachtungen je Thema, Gültigkeit des Angebots. Ohne Übernachtung fährt man jeden Tag hin und zurück, mit Übernachtung einmal.
- **Entfernung:** über Google Travel Time oder Waze Travel Time (Aktion *get_travel_times*, kürzeste Route).
- **Abläufe:** *Angebot anlegen* und *Angebotsmail* jeweils aus, erst in Home Assistant freigeben oder automatisch.
- **Entwurf statt fertigem Angebot** gibt es bei Auffälligkeiten: Entfernung nicht berechenbar oder unplausibel, Thema nicht zugeordnet, Teilnehmerzahl fehlt, Kunde nicht eindeutig, Artikel fehlt in Lexware, Wünsche des Kunden im Freitextfeld. Die Gründe stehen in der Übersicht und in der Meldung.
- **Freitextfeld mit Wünschen:** Trägst du bei den Formularfeldern die Zeile `notes = Feldschlüssel` ein, entsteht bei jeder Anfrage mit Text in diesem Feld nur ein Entwurf (auch im Automatik-Modus), und du bekommst eine Meldung aufs Handy mit dem Text, gekürzt auf 300 Zeichen. Es geht keine Mail raus, bis du das Angebot geprüft und selbst fertiggestellt hast. Der Text kommt nicht ins Angebot, denn dessen Bemerkung sieht der Kunde. Ohne die Zeile wird nichts geprüft.
- **Eigener Testschalter:** *Testmodus Angebote* ist unabhängig vom Testmodus der Rechnungen. Im Testmodus entstehen nur Entwürfe, keine neuen Kunden und keine Mails. Der Testzeitraum der Einstellungen gilt auch hier. Beide Schalter sind nach der Einrichtung an.
- **Einrichten:** Einstellungen → *Angebote aus Formularanfragen*, danach *Themen, Buchungsservices und Artikel zuordnen* und *Regeln*. Die Aktion *Wix-Formular anzeigen* zeigt vorher, welche Feldschlüssel und Buchungsservices Wix liefert. Das Themenfeld des Formulars trägst du bei den Formularfeldern ein (Zeile `topics = Feldschlüssel`). Das Angebot bekommt keinen eigenen Einleitungstext, es gilt die Vorgabe deiner Lexware-Vorlage (zum Beispiel „Gerne bieten wir Ihnen an:“).
- **Abgleich mit Lexware:** Bei jedem Abruf und mit *Zahlungen abgleichen* prüft die Integration die Angebote. Ein in Lexware gelöschtes Angebot steht als *In Lexware gelöscht* da, ein von dir fertiggestellter Entwurf wird als fertiges Angebot übernommen.
- **Einzelne Anfrage:** Die Auswahl *Anfrage* (Gerät *Wix → Lexware*) listet Anfragen, die auf Freigabe warten, fehlgeschlagen oder in Lexware gelöscht sind. Die Knöpfe *Gewählte Anfrage freigeben*, *Gewählte Anfrage neu erstellen* und *Gewählte Anfrage ablehnen* wirken auf die gewählte Anfrage. Abgelehnte bleiben gespeichert (der Abruf nimmt sie nicht noch einmal an) und verschwinden nach 14 Tagen aus der Übersicht.

## Kalenderabgleich: Kurstage in Wix sperren

Die Integration kann die Tabelle **Kurstage** in Wix (Seite *Inhouse-Buchung*) mit deinen Home-Assistant-Kalendern abgleichen. Steht an einem Tag in einem der gewählten Kalender etwas, wird der Tag in Wix **gesperrt** und ist auf der Seite nicht mehr buchbar. Verschwindet der Eintrag, wird der Tag wieder **freigegeben**.

- **Kalender und Takt** wählst du in den Einstellungen unter *Kalenderabgleich*. Ohne gewählten Kalender ist der Abgleich aus. Der Takt ist auf 15 Minuten gestellt, die Kalender in Home Assistant aktualisieren sich selbst nur in diesem Rhythmus.
- **Jeder Eintrag sperrt den ganzen Tag**, ein mehrtägiger Eintrag alle seine Tage. Feiertage und Schulferien sperren für sich nichts.
- **Betrachtet werden nur Tage ab heute**, die es in der Tabelle schon gibt. Neue Tage legt der Abgleich nicht an, vergangene fasst er nicht an.
- **Gebuchte Tage (`belegt`) bleiben unberührt.** Der Abgleich wechselt nur zwischen `frei` und `gesperrt`. Er schreibt außerdem nur, wenn der Tag in Wix noch so aussieht wie bei der Prüfung; eine Buchung, die gerade eingeht, wird nie überschrieben.
- **Ist ein Kalender nicht lesbar**, bricht der Lauf ab und meldet das. Es wird dann nichts freigegeben, denn ein unvollständiger Stand würde belegte Tage öffnen.
- **Testmodus Kalenderabgleich** (Schalter, nach der Einrichtung **an**): Der Abgleich zeigt nur, was er sperren oder freigeben würde (Sensor *Kalenderabgleich: offene Änderungen*, Attribute `lock` und `unlock`). Geschrieben wird erst, wenn du *Kalender-Vorschau übernehmen* drückst. Ist der Testmodus aus, sperrt und gibt der Abgleich selbstständig frei.
- *Kalender abgleichen* prüft sofort, ohne auf den Takt zu warten.

Der Abgleich nutzt den Wix-Schlüssel der Integration; er braucht dafür die Berechtigung **Wix Data** (Lesen und Schreiben). Die Sammlung hat die ID `kurstage` mit den Feldern `tag` (Text, `JJJJ-MM-TT`) und `status` (`frei`, `belegt` oder `gesperrt`).

## Terminbuchung: Buchung von der Wix-Seite in deinen Kalender

Der Kunde bucht seine Tage nicht mehr über Doodle, sondern mit einem **persönlichen Link** direkt auf der Buchungsseite. Die Integration trägt die Buchung als Termin in deinen Kalender ein.

- **Zugangscode pro Angebot:** Sobald ein Angebot fertig ist, legt die Integration in der Wix-Sammlung `zugangscodes` einen Code mit Angebotsnummer, Praxis, Adresse, Thema, Tagezahl und Endpreis an. Die Angebotsmail enthält den Link zur Buchungsseite mit diesem Code (Platzhalter `{booking_link}` im Mailtext). Ist keine Adresse der Buchungsseite eingestellt, bleibt der Doodle-Link.
- **Code folgt dem Angebot:** Wird das Angebot in Lexware abgelehnt, ist der Code nicht mehr gültig. Ändert sich der Gesamtbetrag, wird er im Code nachgezogen.
- **Abruf der Buchungen:** Die Integration fragt im eingestellten Takt (vorgegeben 2 Minuten, 1 bis 60) die gebuchten Codes ab und legt im gewählten Kalender je **zusammenhängendem Block** einen ganztägigen Termin an: Titel *Inhouse Thema Ort*, Ort mit Praxisname und Adresse, Notiz mit Kundennummer, Angebotsnummer und einer Markierungszeile `wix-lexware:CODE`. Dazu kommt eine Meldung aufs Handy. *Buchungen abrufen* startet den Abruf sofort.
- **Fehler:** Klappt der Eintrag nicht, bleiben die Tage belegt, die Integration versucht es im nächsten Lauf erneut und meldet den Fehler einmal aufs Handy.
- **Stornieren** geht nur über dich: Löschst du den Termin im Kalender, werden die Tage freigegeben. Das passiert erst, wenn seit der Eintragung mindestens 60 Minuten vergangen sind und der Termin in zwei Läufen hintereinander fehlt (der Home-Assistant-Kalender hinkt bis etwa 15 Minuten nach). Steht am Tag noch ein anderer Eintrag, wird er gesperrt statt frei. Der Code ist danach nicht mehr gültig.
- **Getrennte Tage:** Ein Angebot deckt zusammenhängende Tage ab. Wählt der Kunde getrennte Tage, ergibt sich je zusätzlichem Block eine weitere Anreise. Die Seite zeigt den Hinweis mit dem Betrag (`zusatzKm` und `zusatzSpesen` im Code) und verlangt eine Bestätigung. Ohne Übernachtung entfällt der Aufschlag für die Anreise, weil man ohnehin jeden Tag fährt.
- **Rechnung bei der Buchung:** Unter *Terminbuchung* wählst du *Aus*, *Entwurf in Lexware anlegen* oder *Fertige Rechnung anlegen*. Die Rechnung entsteht aus dem Angebot (als Folgebeleg) und übernimmt dessen Positionen. In der Beschreibung des Stundensatzes stehen die gebuchten Tage zusammengefasst (*Termine: 09.–10.01. und 12.01.2027*), bei getrennten Tagen kommen je weiterer Anreise der Kilometer- und, bei hoher Anfahrt, der Spesen-Artikel des Angebots als eigene Positionen dazu. Leistungsdatum ist der erste Kurstag; die Rechnung ist **sechs Wochen vor dem ersten Kurstag** fällig (bei kürzerem Vorlauf sofort), das Angebot nennt den Zahlungshinweis ohne Datum. Sonst gilt, was du für Rechnungen eingestellt hast: Testmodus (nur Entwurf), Freigabe in Home Assistant, Mailversand. Ein Code ohne Angebot (von Hand angelegt) bekommt keine Rechnung.
- **Einstellen:** unter *Terminbuchung* die Adresse der Buchungsseite, der Kalender für die Termine und der Abruf-Takt. Der Buchungskalender muss zusätzlich beim *Kalenderabgleich* gewählt sein, sonst werden gelöschte Termine nicht erkannt und die Tage nie freigegeben.

Die Sammlung `zugangscodes` hat die Felder `code`, `angebotsnummer`, `lexwareId`, `kundennummer`, `praxis`, `adresse`, `ort`, `thema`, `status` (`aktiv`, `gebucht`, `eingetragen`, `storniert`, `abgelehnt`), `tage`, `endpreis`, `zusatzKm`, `zusatzSpesen`, `termine`, `name`, `email`, `erstelltAm`, `verbrauchtAm` und `eingetragenAm`.

## Testmodus: erst probieren, dann echt

Der Schalter **Testmodus** (Geräteseite *Wix → Lexware*) ist nach der Einrichtung **an**.

- **An:** Für jede Bestellung entsteht nur ein **Entwurf** in Lexware, ohne Rechnungsnummer und ohne PDF. Es gibt keine Freigabe. Das **Startdatum gilt nicht**; stattdessen legst du in den Optionen einen **Testzeitraum** (ab / bis, beide optional) fest, damit du gezielt mit Bestellungen der letzten Wochen testen kannst. Bestellungen außerhalb des Zeitraums werden ausgelassen. Entwürfe löschst du in Lexware einfach, eine Stornierung ist nicht nötig.
- **Aus:** Es entstehen echte, fertige Rechnungen (je nach Ablauf sofort oder nach Freigabe). Alle im Testmodus entstandenen Bestellungen werden dabei vergessen, damit dieselbe Bestellung danach echt verarbeitet werden kann. Die Entwürfe in Lexware bleiben bestehen und müssen von dir gelöscht werden.

Der Schalter behält seinen Zustand auch nach einem Neustart.

## Startdatum: nichts Altes anfassen

Beim Einrichten legst du ein **Startdatum** fest, damit nie versehentlich alte Bestellungen Rechnungen auslösen, zum Beispiel beim ersten Abruf oder wenn du eine alte Vorkasse-Bestellung heute als bezahlt markierst.

- Maßgeblich ist der Tag, an dem die Bestellung **aufgegeben** wurde (in der Zeitzone von Home Assistant), nicht der Zahlungstag. Der Starttag selbst zählt mit.
- Im **Testmodus** gilt das Startdatum nicht, sondern der Testzeitraum (siehe oben); das Startdatum wirkt erst, wenn du den Testmodus ausschaltest.
- Das Startdatum ist mit **heute** vorbelegt. Wähle den ersten Tag, den du noch nicht von Hand in Lexware erledigt hast.
- Eine ignorierte Bestellung bekommt keine Rechnung und keine Benachrichtigung. Gespeichert wird nur ihr Schlüssel, keine Kundendaten. Verschiebst du das Startdatum später nach vorn, werden solche Bestellungen beim nächsten Start wieder geprüft; der nächste Abruf holt sie nach.
- Ein späteres Ändern des Datums holt bereits ignorierte Bestellungen **nicht** nach.
- Die Integration vergleicht nicht mit bestehenden Rechnungen in Lexware. Das Startdatum ist die Grenze zwischen "von Hand" und "automatisch". Liegt am Starttag schon eine handgemachte Rechnung, beginne einen Tag später oder nutze zuerst die Freigabe.

## Einrichten

1. In Lexware Office unter *Weitere Apps → Öffentliche API* einen API-Schlüssel anlegen.
2. Den Ordner `custom_components/wix_lexware` nach `config/custom_components/` kopieren (oder per HACS als eigenes Repository der Kategorie *Integration* hinzufügen) und Home Assistant neu starten.
3. *Einstellungen → Geräte & Dienste → Integration hinzufügen → Wix → Lexware.* Der Assistent führt Seite für Seite durch die Einrichtung:
   1. **Verbindungen:** Lexware-Schlüssel, optional Wix-Schlüssel, Startdatum.
   2. **Ablauf:** Freigabe, Zahlung an Wix melden, Rechnungsmail, Abstand des Abrufs.
   3. **Rechnung:** Zahlungsziel, Steuer, Steuerhinweise, Dankestext.
   4. **Rechnungsmail:** Mailkonto, Betreff und Text. Diese Seite fehlt, wenn die Rechnungsmail auf *Aus* steht. Beim Speichern meldet sich die Integration einmal beim Mailserver an (ohne etwas zu verschicken) und zeigt, woran es hakt. Das lässt sich pro Speichern abschalten.
   5. **Firmendaten:** für Mailtext und Signatur, alles freiwillig.
   6. **Meldungen und Dashboard:** Handy für Meldungen und die Seite, die das Antippen öffnet (nur mit der Companion-App).
   Danach ist der Testmodus an, es entstehen also zunächst nur Entwürfe.

**Einstellungen später:** *Optionen* zeigt ein Menü mit Bereichen (Verbindungen, Abläufe, Rechnung, Rechnungsmail, Firmendaten, Meldungen und Dashboard, Testmodus, Aufräumen). Du öffnest einen Bereich, änderst etwas und kommst zurück ins Menü. **Gespeichert wird erst mit *Fertig – Einstellungen speichern*.**

Die Schlüssel legst du hier an: [Lexware Öffentliche API](https://app.lexware.de/addons/public-api) und [Wix API-Schlüssel](https://manage.wix.com/account/api-keys?referralInfo=sidebar). Einen geänderten Lexware-Schlüssel trägst du später in den Optionen unter *Verbindungen* ein.

Zahlungsmeldungen von Lexware kommen über eine Webhook-Adresse, die die Integration selbst bei Lexware einrichtet. Dafür muss Home Assistant von außen erreichbar sein, zum Beispiel über Home Assistant Cloud oder einen Tunnel. Ohne diese Erreichbarkeit funktioniert der Abgleich trotzdem, nur eben beim Abruf oder per Button *Zahlungen abgleichen* statt sofort.

## Steuerhinweise

Auf jeder Rechnung steht als Schlusstext ein Hinweis passend zum Bereich. Die Texte sind bei der Einrichtung leer, du trägst sie in den Optionen ein (Seite *Rechnung*). Ein leeres Feld bedeutet: kein Hinweis. Lass die Formulierung von deinem Steuerberater bestätigen. Haben alle Positionen 0 %, entsteht die Rechnung ohne Umsatzsteuer (Option *ohne Umsatzsteuer*, standardmäßig an).

## Dienste und Sensoren

| Dienst | Wirkung |
| --- | --- |
| `wix_lexware.approve_order` | gibt eine wartende Bestellung frei, die Rechnung entsteht |
| `wix_lexware.reject_order` | lehnt eine wartende Bestellung ab, es entsteht nichts |
| `wix_lexware.retry_order` | macht bei einer fehlgeschlagenen Bestellung (oder einem in Lexware gelöschten Entwurf) dort weiter, wo es gehakt hat; eine schon angelegte Rechnung wird nicht doppelt erstellt |
| `wix_lexware.import_wix_orders` | holt Ticket- und Shop-Bestellungen eines Zeitraums und verarbeitet sie |
| `wix_lexware.fetch_wix_orders` | zeigt Bestellungen eines Zeitraums aus Wix an (nur lesend) |
| `wix_lexware.send_invoice_mail` | schickt die fertige Rechnung als PDF per Mail an den Kunden (Bestätigung, Wiederholung nach Fehler, erneuter Versand) |
| `wix_lexware.mark_mail_sent` | merkt sich, dass die Rechnung von Hand verschickt wurde (es geht nichts raus) |
| `wix_lexware.confirm_payment` | meldet die Zahlung einer Bestellung an Wix |
| `wix_lexware.sync_payments` | gleicht den Zahlungsstand mit Lexware ab |
| `wix_lexware.show_lexware_invoice` | zeigt als Antwort, was Lexware zur Rechnung und zum Kunden der Bestellung liefert (nur lesend, zur Fehlersuche) |

Dienste, die eine einzelne Bestellung betreffen, erwarten den Bestellschlüssel (`order`), zum Beispiel `shop:10001`. Die Schlüssel stehen in den Attributen der Sensoren.

| Sensor | Inhalt |
| --- | --- |
| *Bestellungen zur Freigabe* | Bestellungen, die auf deine Freigabe warten |
| *Mails zur Bestätigung* | fertige Rechnungen, deren Mail noch aussteht |
| *Zahlungen zur Bestätigung* | in Lexware bezahlte Rechnungen, die noch nicht an Wix gemeldet sind |
| *Fehlgeschlagene Bestellungen* | Bestellungen, bei denen etwas gehakt hat |
| *Letzte Rechnung* | Nummer der zuletzt angelegten Rechnung |
| *Letzter Abruf* | Zeitpunkt des letzten erfolgreichen Abrufs |
| *Bestellübersicht* | alle Bestellungen und ihr Stand (Quelle für das Dashboard) |
| *Kalenderabgleich: offene Änderungen* | Tage, die der Kalenderabgleich sperren oder freigeben würde (Attribute `lock`, `unlock`, Ergebnis, Fehler) |

## Noch offen

- Wix-Buchungen (Bookings): Shop und Events sind fertig, Buchungen noch nicht.

## Datenschutz

Bestelldaten enthalten personenbezogene Daten. Die Integration schreibt sie nicht ins Protokoll (nur Fehlerarten und Bestellschlüssel). Sie liegen im Home-Assistant-Speicher und für kurze Zeit als PDF im Ordner `wix_lexware/rechnungen` (siehe *PDF-Kopien aufbewahren*).

## Entwicklung

```bash
python3 -m unittest discover -s tests
```

Der Kern (`custom_components/wix_lexware/core`) kommt ohne Home Assistant aus und ist vollständig getestet. Die Tests mit einer echten Home-Assistant-Instanz laufen mit `python3 -m pytest` (braucht `pytest-homeassistant-custom-component` und `home-assistant-frontend`).

### Neutraler Webhook für Tests

Neben dem Abruf nimmt die Integration Bestellungen im folgenden neutralen Format an, zum Beispiel für Tests. Wix selbst kann dieses Format nicht senden. Die Adresse ist `/api/webhook/<webhook_id>`, die Kennung und das Geheimnis stehen in den Daten des Konfigurationseintrags (`.storage/core.config_entries`).

```bash
curl -X POST "<Webhook-Adresse>" \
  -H "X-Webhook-Secret: <Geheimnis>" \
  -H "Content-Type: application/json" \
  -d '{
    "source": "shop",
    "order_id": "test-1",
    "created": "2026-12-07T08:15:00+01:00",
    "payment": {"method": "paypal"},
    "customer": {"name": "Erika Muster", "email": "erika@example.org",
                 "street": "Hauptstr. 1", "zip": "31860", "city": "Emmerthal", "country": "DE"},
    "items": [{"name": "Kursskript", "quantity": 2, "unit_gross": "11.90", "tax_rate": 19}]
  }'
```

Solange der Testmodus an ist, entsteht dabei nur ein Entwurf in Lexware. **Vorsicht:** Ist der Testmodus aus, entsteht eine echte, fertiggestellte Rechnung in deiner Buchhaltung.

#### Das neutrale Bestellformat

| Feld | Pflicht | Inhalt |
| --- | --- | --- |
| `source` | ja | `booking`, `shop` oder `events` |
| `order_id` | ja | Bestellnummer aus Wix; zusammen mit `source` der Schlüssel gegen Doppelungen |
| `created` | ja | Zeitpunkt (ISO 8601); ohne Zeitzone gilt die von Home Assistant |
| `payment.method` | ja | `paypal`, `stripe` (sofort bezahlt) oder `prepayment` (Vorkasse) |
| `payment.status` | nein | `paid` oder `unpaid`; Standard: bezahlt bei PayPal/Stripe, offen bei Vorkasse |
| `customer` | ja | `name` oder `company`, `email` (Pflicht); `street`, `zip`, `city`, `country` (Standard `DE`) |
| `items[]` | ja | je Position `name`, `unit_gross` (Brutto-Einzelpreis), `tax_rate` (Prozent), optional `quantity` (Standard 1) und `description` |
| `note` | nein | Text für die Rechnungsbemerkung |
| `service_from`, `service_to` | nein | Leistungsdatum, zum Beispiel der Kurstermin (ISO-Datum). `service_to` nur bei mehreren Tagen, es erscheint im Text der Position. Ohne Angabe gilt der Tag der Bestellung |
| `items[].article_number`, `items[].article_title` | nein | Artikelnummer und Bezeichnung des Artikels in Lexware. Die Integration sucht den Artikel über die Nummer und legt ihn sonst an (Dienstleistung für Events und Buchungen, Produkt für den Shop). Ohne Nummer bleibt die Position frei |
| `items[].service_from`, `items[].service_to` | nein | Termin einer einzelnen Position. Er steht in der Positionsbeschreibung als *Leistungsdatum: 01.06.2027* oder *Leistungszeitraum: 12.05.2027 – 14.05.2027*. Fehlt er, gilt der Termin der Bestellung. Das Leistungsdatum der Rechnung ist der früheste Beginn |

Bei Vorkasse bekommt die Rechnung das eingestellte Zahlungsziel, bei PayPal/Stripe den Hinweis, dass der Betrag bereits beglichen wurde. Die Zahlung selbst ordnest du in Lexware wie gewohnt über den Bankabgleich zu.

## Haftungsausschluss

**Keine Steuer-, Rechts- oder Buchhaltungsberatung.** Diese Integration ist ein Werkzeug zur Automatisierung. Sie ersetzt weder die Beratung durch einen Steuerberater oder Rechtsanwalt noch die eigene Prüfung deiner Buchhaltung.

- **Verantwortung:** Du allein bist für die Richtigkeit und Vollständigkeit deiner Rechnungen, Steuerangaben und Buchungen verantwortlich. Das gilt für Steuersätze, Steuerhinweise, Rechnungsdaten und Pflichtangaben, Aufbewahrungsfristen sowie die E-Rechnungspflicht.
- **Keine Vorgaben:** Die Integration enthält bewusst keine Steuerhinweise. Welche Hinweise, Steuersätze und Einstellungen für dich richtig sind, klärst du mit deinem Steuerberater. Beispiele in dieser Dokumentation sind keine Empfehlung.
- **Prüfen vor dem Livebetrieb:** Nutze zuerst den Testmodus und lass einige Rechnungen von deinem Steuerberater prüfen, bevor du ihn ausschaltest. Kontrolliere auch danach regelmäßig Stichproben.
- **Automatisierung:** Die Integration legt Rechnungen an, verschickt Mails und meldet Zahlungen an Wix, auf Wunsch ohne Rückfrage. Fehlerhafte Daten aus Wix, Lexware oder deiner Konfiguration können zu falschen Rechnungen oder Mails führen. Bestätigte oder automatisch verschickte Mails lassen sich nicht zurückholen.
- **Keine Gewähr:** Die Software wird ohne Mängelgewähr bereitgestellt, so wie sie ist (siehe Lizenz). Der Autor übernimmt keine Haftung für Schäden, die durch die Nutzung entstehen, insbesondere nicht für steuerliche oder finanzielle Nachteile, soweit gesetzlich zulässig.
- **Keine Verbindung zu den Anbietern:** Das Projekt ist ein unabhängiges Vorhaben und steht in keiner Verbindung zu Wix.com Ltd. oder zur Haufe-Lexware GmbH & Co. KG. Die Namen *Wix* und *Lexware* gehören ihren jeweiligen Inhabern.
- **Datenschutz:** Du bist selbst verantwortlich dafür, dass die Verarbeitung der Kundendaten (zum Beispiel der Mailversand) mit deinen Datenschutzpflichten vereinbar ist.
