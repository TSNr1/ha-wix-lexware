# Wix → Lexware

Home-Assistant-Integration, die neue Bestellungen aus Wix (Booking, Shop, Events) als Rechnungen in **Lexware Office** anlegt.

> **Stand 0.1.0 (Grundgerüst):** Webhook, Prüfung, Lexware-Rechnung, PDF-Ablage, Freigabe und Fehlerbehandlung sind da. Die Abbildung der echten Wix-Bestelldaten und der Mailversand an den Kunden folgen in eigenen Versionen (siehe [Noch offen](#noch-offen)).

## So funktioniert es

1. Wix schickt eine neue Bestellung per `POST` an die Webhook-Adresse deiner Home-Assistant-Instanz.
2. Die Integration prüft das Geheimnis und das Format und merkt sich die Bestellung unter einem Schlüssel wie `shop:10001`. Dieselbe Bestellung wird nie zweimal verarbeitet.
3. Liegt die Bestellung **vor dem Startdatum**, wird sie ignoriert (siehe unten). Sonst geht es je nach Ablauf (Optionen) weiter:
   - **Automatisch:** Die Rechnung wird sofort in Lexware angelegt und fertiggestellt.
   - **Freigabe in Home Assistant:** Du bekommst eine Benachrichtigung und gibst mit `wix_lexware.approve_order` frei (oder lehnst mit `wix_lexware.reject_order` ab). Erst dann entsteht die Rechnung.
   - **Nur Entwurf:** In Lexware entsteht ein Entwurf, den du dort selbst fertigstellst.
4. Nach dem Fertigstellen liest die Integration die Rechnungsnummer und lädt das PDF nach `config/wix_lexware/rechnungen/`.

Die Lexware-API kann einen Entwurf nicht nachträglich fertigstellen. Deshalb findet die Freigabe in Home Assistant *vor* dem Anlegen statt.

## Startdatum: nichts Altes anfassen

Die Integration holt **nichts selbst aus Wix ab**. Sie bearbeitet nur, was Wix ihr schickt. Trotzdem gibt es beim Einrichten ein **Startdatum**, damit nie versehentlich alte Bestellungen Rechnungen auslösen, zum Beispiel wenn Wix eine Meldung wiederholt oder du eine alte Vorkasse-Bestellung heute als bezahlt markierst.

- Maßgeblich ist der Tag, an dem die Bestellung **aufgegeben** wurde (in der Zeitzone von Home Assistant), nicht der Zahlungstag. Der Starttag selbst zählt mit.
- Das Startdatum ist mit **heute** vorbelegt. Wähle den ersten Tag, den du noch nicht von Hand in Lexware erledigt hast.
- Eine ignorierte Bestellung bekommt keine Rechnung und keine Benachrichtigung. Wix erhält trotzdem die Antwort 200 (`"status": "skipped"`), damit es die Meldung nicht wiederholt. Gespeichert wird nur ihr Schlüssel, keine Kundendaten.
- Ein späteres Ändern des Datums holt bereits ignorierte Bestellungen **nicht** nach.
- Die Integration vergleicht nicht mit bestehenden Rechnungen in Lexware. Das Startdatum ist die Grenze zwischen "von Hand" und "automatisch". Liegt am Starttag schon eine handgemachte Rechnung, beginne einen Tag später oder nutze zuerst die Freigabe.

## Einrichten

1. In Lexware Office unter *Weitere Apps → Öffentliche API* einen API-Schlüssel anlegen.
2. Den Ordner `custom_components/wix_lexware` nach `config/custom_components/` kopieren (oder per HACS als eigenes Repository hinzufügen, sobald das Repo öffentlich ist) und Home Assistant neu starten.
3. *Einstellungen → Geräte & Dienste → Integration hinzufügen → Wix → Lexware.* API-Schlüssel eintragen, Startdatum prüfen und den Ablauf wählen. Zum Einstieg empfiehlt sich *Freigabe in Home Assistant*.
4. Im letzten Schritt zeigt die Integration die **Webhook-Adresse** und das **Geheimnis**. Beide stehen später auch unter *Optionen*.

Damit Wix die Adresse erreicht, muss Home Assistant von außen erreichbar sein, zum Beispiel über Home Assistant Cloud oder einen Tunnel. Das Geheimnis wird im Header `X-Webhook-Secret` mitgeschickt; ohne es antwortet die Integration mit 401.

## Testbestellung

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

**Vorsicht:** Im Ablauf *Automatisch* entsteht dabei eine echte, fertiggestellte Rechnung in deiner Buchhaltung. Teste deshalb mit *Nur Entwurf* oder *Freigabe*.

## Das neutrale Bestellformat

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

Bei Vorkasse bekommt die Rechnung das eingestellte Zahlungsziel, bei PayPal/Stripe den Hinweis, dass der Betrag bereits beglichen wurde. Die Zahlung selbst ordnest du in Lexware wie gewohnt über den Bankabgleich zu.

## Dienste und Sensoren

| Dienst | Wirkung |
| --- | --- |
| `wix_lexware.approve_order` | gibt eine wartende Bestellung frei, die Rechnung entsteht |
| `wix_lexware.reject_order` | lehnt eine wartende Bestellung ab, es entsteht nichts |
| `wix_lexware.retry_order` | macht bei einer fehlgeschlagenen Bestellung dort weiter, wo es gehakt hat; eine schon angelegte Rechnung wird nicht doppelt erstellt |

Alle drei erwarten den Bestellschlüssel (`order`), zum Beispiel `shop:10001`. Die Schlüssel stehen in den Attributen der Sensoren *Bestellungen zur Freigabe* und *Fehlgeschlagene Bestellungen*. Dazu gibt es den Sensor *Letzte Rechnung* mit der Rechnungsnummer.

## Noch offen

- Abbildung der echten Wix-Daten (Booking und Shop über die eCommerce-Bestellung, Events über den eigenen Event-Webhook) auf das neutrale Format, inklusive Steuersätzen je Produkt.
- Versand der PDF-Rechnung per Mail an den Kunden (die Lexware-API kann keine Mails verschicken).
- Kontakte in Lexware anlegen und zuordnen.

## Datenschutz

Bestelldaten enthalten personenbezogene Daten. Die Integration schreibt sie nicht ins Protokoll (nur Fehlerarten und Bestellschlüssel). Sie liegen im Home-Assistant-Speicher und als PDF im Ordner `wix_lexware/rechnungen`.

## Entwicklung

```bash
python3 -m unittest discover -s tests
```

Der Kern (`custom_components/wix_lexware/core`) kommt ohne Home Assistant aus und ist vollständig getestet.
