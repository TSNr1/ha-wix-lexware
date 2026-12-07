# Changelog

Alle wichtigen Änderungen an dieser Integration. Format angelehnt an [Keep a Changelog](https://keepachangelog.com/de/1.1.0/).

## [0.1.0]
### Neu
- **Erstes Grundgerüst.** Die Integration nimmt Bestellungen aus Wix an einer Webhook-Adresse entgegen, legt dafür in Lexware Office eine Rechnung an und speichert das PDF unter `config/wix_lexware/rechnungen/`. Sie ist als Dienst-Integration über die Oberfläche einzurichten; dabei prüft sie den Lexware-API-Schlüssel und zeigt dir die Webhook-Adresse samt Geheimnis zum Eintragen in Wix.
- **Drei Abläufe zur Wahl** (jederzeit in den Optionen änderbar): *Automatisch* stellt die Rechnung sofort fertig. *Freigabe in Home Assistant* hält jede Bestellung an, benachrichtigt dich und legt die Rechnung erst an, wenn du sie mit `wix_lexware.approve_order` freigibst oder mit `wix_lexware.reject_order` ablehnst. *Nur Entwurf* legt einen Entwurf in Lexware an, den du dort selbst fertigstellst.
- **Keine doppelten Rechnungen.** Jede Bestellung hat einen Schlüssel aus Quelle und Bestellnummer, zum Beispiel `shop:10001`. Schickt Wix dieselbe Bestellung noch einmal, wird sie erkannt und nicht erneut verarbeitet. Schlägt ein späterer Schritt fehl, etwa das Laden des PDFs, macht `wix_lexware.retry_order` dort weiter und legt die Rechnung nicht noch einmal an.
- **Startdatum, damit nichts Altes angefasst wird.** Beim Einrichten legst du den ersten Tag fest, für den Rechnungen entstehen; vorbelegt ist der heutige Tag. Bestellungen, die vor diesem Tag aufgegeben wurden (in der Zeitzone von Home Assistant), werden ignoriert: keine Rechnung, keine Benachrichtigung, und Wix bekommt trotzdem die Antwort 200, damit es die Meldung nicht wiederholt. Von ignorierten Bestellungen bleibt nur der Schlüssel erhalten, keine Kundendaten. Das Datum lässt sich in den Optionen ändern; schon ignorierte Bestellungen werden dadurch nicht nachgeholt.
- **Zahlarten:** Bei PayPal und Stripe steht auf der Rechnung, dass der Betrag bereits beglichen wurde. Bei Vorkasse bekommt sie ein Zahlungsziel (Standard 14 Tage).
- **Sensoren** für Bestellungen zur Freigabe, fehlgeschlagene Bestellungen (mit Fehlertext) und die letzte Rechnungsnummer.
### Hinweise
- **Noch nicht enthalten:** die Abbildung der echten Wix-Bestelldaten (Booking, Shop, Events) auf das neutrale Format, das der Webhook erwartet, und der Versand der Rechnung per Mail. Beides folgt, sobald Beispielbestellungen vorliegen. Bis dahin lässt sich der Ablauf mit einer selbst gesendeten Testbestellung ausprobieren (siehe README).
- Die Integration holt nichts selbst aus Wix ab und vergleicht auch nicht mit bestehenden Rechnungen in Lexware. Das Startdatum ist die Grenze zwischen dem, was du von Hand erledigt hast, und dem, was automatisch läuft.
- Die Rechnung enthält die Anschrift direkt; Kontakte werden in Lexware noch nicht angelegt oder zugeordnet.
- Die Lexware-API kann einen Entwurf nicht nachträglich fertigstellen. Deshalb fällt die Freigabe vor das Anlegen der Rechnung und nicht dahinter.
- Steuersätze werden so übernommen, wie die Bestellung sie nennt. Ob eine Leistung steuerfrei ist, entscheidest du; die Option *ohne Umsatzsteuer* ist standardmäßig aus.
