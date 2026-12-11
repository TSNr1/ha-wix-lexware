/* Dashboard-Strategie "Wix → Lexware" (Teil der Integration wix_lexware).
 *
 * Einrichten: neues Dashboard anlegen, oben rechts "Dashboard bearbeiten" -> "Rohkonfigurationseditor" und eintragen:
 *
 *   strategy:
 *     type: custom:wix-lexware
 *
 * Das Dashboard baut sich bei jedem Öffnen aus den Entitäten der Integration neu auf. Es braucht keine Pflege.
 */

const DOMAIN = "wix_lexware";

const entityFinder = (hass) => {
  const ours = Object.values(hass.entities || {}).filter((e) => e.platform === DOMAIN);
  return (domain, key) => {
    const found = ours.find((e) => e.entity_id.startsWith(`${domain}.`) && e.translation_key === key);
    return found ? found.entity_id : undefined;
  };
};

const tile = (entity, extra = {}) => (entity ? [{ type: "tile", entity, grid_options: { columns: 6 }, ...extra }] : []);

const pressTile = (entity, name, icon, confirmation) =>
  tile(entity, {
    name,
    icon,
    tap_action: {
      action: "perform-action",
      perform_action: "button.press",
      target: { entity_id: entity },
      ...(confirmation ? { confirmation: { text: confirmation } } : {}),
    },
  });

const selectTile = (entity, name, icon) =>
  tile(entity, { name, icon, features: [{ type: "select-options" }], grid_options: { columns: 12 } });

const heading = (text, icon, subtitle = false) => ({
  type: "heading",
  heading: text,
  icon,
  ...(subtitle ? { heading_style: "subtitle" } : {}),
});

const markdown = (content) => ({ type: "markdown", content, grid_options: { columns: "full" } });

const ordersTemplate = (sensor) => `{% set orders = state_attr('${sensor}', 'orders') or [] %}`;

const toCheck = (sensor) => `${ordersTemplate(sensor)}
{% set todo = orders | selectattr('status', 'in', ['Entwurf in Lexware', 'Fehler', 'Wartet auf Freigabe']) | list + orders | selectattr('mail', 'in', ['Wartet auf Bestätigung', 'Fehler']) | list + orders | selectattr('bezahlt', 'in', ['Wartet auf Bestätigung', 'Fehler']) | list %}
{% if todo | length == 0 %}
Nichts offen. 🎉
{% else %}
| Eingang | Kunde | Status | Bezahlt | Mail | Hinweis |
|---|---|---|---|---|---|
{% for o in todo | unique(attribute='key') -%}
| {{ o.eingang }} | {{ o.kunde }} | {{ o.status }} | {{ o.bezahlt }} | {{ o.mail }} | {{ (o.fehler | default('')) | replace('|', '/') }} |
{% endfor %}
{% endif %}`;

const allOrders = (sensor) => `${ordersTemplate(sensor)}
| Eingang | Quelle | Kunde | Status | Beleg | Bezahlt | Mail | Hinweis |
|---|---|---|---|---|---|---|---|
{% for o in orders -%}
| {{ o.eingang }} | {{ o.quelle }} | {{ o.kunde }} | {{ o.status }}{{ ' (Test)' if (o.test | default(false)) else '' }} | {{ o.rechnung | default('-') }} | {{ o.bezahlt }} | {{ o.mail }} | {{ (o.fehler | default('')) | replace('|', '/') }} |
{% endfor %}

Angezeigt werden die neuesten 100 Bestellungen und die neuesten 50 Angebote.`;

const FUNCTIONS = [
  ["Ablauf", "mdi:swap-horizontal", `**Wix → Lexware Office**

- Holt **Ticket-** und **Shop-Bestellungen** aus Wix (automatisch im festen Abstand oder per Knopf). Buchungen sind noch nicht angebunden.
- Legt je Bestellung eine **Rechnung** in Lexware an: fertig oder nur als **Entwurf**, wenn etwas geprüft werden muss.
- Findet vorhandene **Kunden** (E-Mail, bei Firmen der Name) oder legt neue an.
- Erzeugt fehlende **Artikel** (Tickets als Dienstleistung, Shop-Varianten), Gutscheine stehen als Rabattzeile. Bei Tickets steht der **Teilnehmername** auf der Rechnung.
- **Datum:** Das Rechnungsdatum ist der Tag, an dem die Rechnung entsteht. Das Leistungsdatum ist bei Tickets der erste Tag der Veranstaltung, sonst der Tag der Bestellung.
- **Steuerhinweis** und Schlusstext je Quelle einstellbar, dazu ein gemeinsamer Dankestext; steuerfrei, wenn die Hauptleistung 0 % hat.
- **Preisabgleich** (Option): Weicht der Preis eines Artikels in Lexware von Wix ab, wird er in Wix angepasst.
- **Testmodus:** nur Entwürfe, keine Rechnungsnummer, kein PDF. Rechnungen und Angebote haben je einen **eigenen Schalter**. Der Testzeitraum lässt sich in den Einstellungen festlegen.
- **Startdatum:** Ältere Bestellungen werden ignoriert, nichts Altes wird angefasst.`],
  ["Wann nur ein Entwurf entsteht", "mdi:file-document-edit-outline", `- Mehrere Kunden in Lexware passen zur Bestellung.
- **Adresse aus Wix weicht** von der Rechnungsadresse des Kunden in Lexware **ab**.
- Der Kunde schreibt etwas zur **Adresse** (z. B. abweichende Rechnungsadresse).
- Termin der Veranstaltung nicht ermittelbar, Adresse im Formular fehlt.
- Wix weist Steuer aus, Zahlart und Status passen nicht zusammen.
- Bestellung teilweise erstattet (vollständig erstattete bekommen keine Rechnung).
- Artikel in Lexware hat den falschen Typ.

In allen Fällen kommt eine Meldung aufs Handy. Den Entwurf prüfst du in Lexware und stellst ihn selbst fertig.`],
  ["Angebote aus Formularanfragen", "mdi:file-document-plus-outline", `- Holt Anfragen aus einem **Formular in Wix Forms** (Knopf *Anfragen abrufen* oder automatisch) und legt in Lexware ein **Angebot** an.
- **Eine Zeile je Thema:** Jedes Thema im Formular ist einem **Buchungsservice** aus Wix und einem **Lexware-Artikel** zugeordnet. Die Menge (UE) kommt aus der Dauer des Dienstes. Dazu kommen Handout, Kilometer und Spesen je Übernachtung, jeweils als eigener Lexware-Artikel.
- **Zuordnung:** Die Einstellungen schlagen sie aus dem Feld *Notiz (intern)* der Lexware-Artikel vor (Zeilen *Formular:*, *Buchungsservice:*, *Rolle:*). Du kannst alles von Hand ändern.
- **Kilometer** kommen aus einer Reisezeit-Integration in Home Assistant. Übernachtung und Spesen folgen den eingestellten Regeln (UE pro Tag, Entfernungsschwellen).
- **Ablauf und Mail** haben je drei Stufen: *Aus*, *Erst in Home Assistant freigeben* und *Automatisch*. Die Mail enthält einen eigenen Text mit dem Terminlink und geht nur für fertige Angebote raus. Knopf *Angebotsmails verschicken* schickt alle wartenden.
- **Nur ein Entwurf** entsteht bei Auffälligkeiten: keine Entfernung, unbekanntes Thema, keine Teilnehmerzahl, unterschiedliche Steuersätze oder wenn der Kunde im **Freitextfeld** (Wünsche) etwas einträgt. Bei Wünschen kommt zusätzlich eine Meldung aufs Handy mit dem Anfang des Textes, und es geht keine Mail raus.
- **Testmodus Angebote:** nur Entwürfe und keine Mail an Kunden, unabhängig vom Testmodus der Rechnungen.
- Angebote stehen in den Listen der Übersicht. Spalten, die es bei Angeboten nicht gibt (*Bezahlt*), zeigen einen Strich.
- **Abgleich mit Lexware:** Bei jedem Abruf und mit dem Knopf *Zahlungen abgleichen* prüft die Integration die Angebote. Ein in Lexware **gelöschtes** Angebot steht als *In Lexware gelöscht* da, eine wartende Mail dazu entfällt. Ein **Entwurf, den du von Hand fertigstellst**, wird als fertiges Angebot übernommen, die Mail wartet dann auf dich.
- **Einzelne Anfrage:** In der Auswahl *Anfrage* stehen Anfragen, die auf Freigabe warten, fehlgeschlagen oder in Lexware gelöscht sind. *Freigeben* legt das Angebot an, *Angebot neu erstellen* legt es noch einmal an (nach einem Fehler oder einer Löschung), *Ablehnen* erledigt die Anfrage ohne Angebot. Abgelehnte Anfragen bleiben gespeichert, damit der Abruf sie nicht noch einmal annimmt, und verschwinden nach 14 Tagen aus der Übersicht.`],
  ["Freigabe & Zahlung", "mdi:cash-check", `- **Ablauf:** automatisch oder mit **Freigabe** in Home Assistant, bevor die Rechnung entsteht.
- **Zahlungen:** Wird eine Rechnung in Lexware als bezahlt geführt, kann die Bestellung in Wix als bezahlt markiert werden (automatisch oder nach Rückfrage). Knopf *Zahlungen abgleichen* holt den Stand aus Lexware.
- **Einzelne Zahlung:** In der Auswahl *Wartende Zahlung* eine Rechnung wählen, dann *Gewählte Zahlung an Wix melden*. *Alle Zahlungen an Wix melden* erledigt alle wartenden auf einmal.
- **Startdatum:** ältere Bestellungen werden ignoriert, nichts Altes wird angefasst.
- **QR-Codes** für PayPal und Überweisung erzeugt Lexware selbst im PDF.`],
  ["Rechnung per Mail", "mdi:email-outline", `- Hängt das **PDF** der fertigen Rechnung (bei Firmen die E-Rechnung) an eine Mail an den Kunden. Das PDF kommt beim Versand **frisch aus Lexware**, Änderungen von Hand sind also enthalten.
- **Adresse** wird beim Versand frisch aus dem Lexware-Kunden geholt (geschäftlich, Büro, privat, sonstige), sonst die Adresse aus Wix.
- **Modus:** Schalter *Mails automatisch verschicken* (an: gleich nach der Rechnung, aus: wartet auf Bestätigung). Knopf *Rechnungsmails verschicken* schickt **alle** wartenden, die Kachel *Mails zur Bestätigung* zeigt, wie viele es sind.
- **Einzelne Mail:** In der Auswahl *Wartende Mail* eine Rechnung wählen, dann *Als verschickt markieren* (du hast sie schon selbst aus Lexware verschickt, es geht nichts raus) oder *Diese Mail verschicken* (nur diese eine).
- Versand über dein **Mailkonto (SMTP)**, jede Mail geht zusätzlich als **Blindkopie** an dich.
- Nur fertige Rechnungen, nie Entwürfe. Lexware erfährt nicht, dass verschickt wurde.
- **Feste Anhänge** (AGB, Widerrufsbelehrung): Dateien in den Ordner \`wix_lexware/anhaenge\` legen und in den Mail-Einstellungen getrennt für Tickets und Shop wählen, für Angebote bei den Angebots-Einstellungen. Fehlt eine gewählte Datei, geht die Mail nicht raus, und du bekommst eine Meldung.
- **PDF-Kopien** im Ordner \`wix_lexware/rechnungen\` (Angebote: \`wix_lexware/angebote\`) räumen sich nach der eingestellten Zahl Tage von selbst auf (Vorgabe 3), sobald die Mail erledigt ist.`],
  ["Platzhalter für die Mail", "mdi:code-braces", `In Betreff und Text, jeweils in geschweiften Klammern:

**Rechnung:** \`number\`, \`date\`, \`due_date\`, \`total\`, \`paid\`, \`item\`, \`items\`, \`quantity\`, \`service_date\`, \`participants\`

**Bestellung:** \`order_id\`, \`order_date\`, \`source\`, \`payment_method\`, \`note\`, \`today\`

**Kunde:** \`name\`, \`first_name\`, \`last_name\`, \`customer_email\`, \`customer_address\`, \`street\`, \`zip\`, \`city\`, \`country\`

**Eigene Firma:** \`company\`, \`owner\`, \`company_address\`, \`company_phone\`, \`company_email\`, \`company_web\`, \`company_tax_id\`, \`company_bank\`, \`signature\`

Die Signatur darf selbst Platzhalter enthalten.`],
  ["Meldungen & Einstellungen", "mdi:cog-outline", `- **Handy-Meldungen** kommen nur, wenn du eingreifen musst (Freigabe, Entwurf, Fehler, Testmodus an oder aus). Neue Bestellungen meldet schon die Wix-App.
- Ist die **Dashboard-Adresse** eingetragen, öffnet das Antippen der Meldung in der Companion-App diese Seite.
- Die **Einstellungen** sind ein Menü mit Bereichen: Verbindungen, Abläufe, Rechnung, Rechnungsmail, Firmendaten, Meldungen und Dashboard, Kalenderabgleich, Testmodus, Aufräumen und drei Bereiche für Angebote (Formular und Texte, Themen und Artikel, Regeln). Gespeichert wird erst mit *Fertig – Einstellungen speichern*.
- Der **Kalenderabgleich** sperrt Tage der Kurstage-Tabelle in Wix, an denen in einem gewählten Kalender etwas steht. Im Testmodus zeigt er nur, was er ändern würde; geschrieben wird erst mit *Kalender-Vorschau übernehmen*. Gebuchte Tage bleiben unberührt.
- Beim Speichern der Mailseite meldet sich die Integration einmal am Mailserver an, ohne etwas zu verschicken.`],
  ["Dienste (Entwicklerwerkzeuge → Aktionen)", "mdi:tools", `| Dienst | Zweck |
|---|---|
| \`approve_order\` | wartende Bestellung freigeben |
| \`reject_order\` | wartende Bestellung ablehnen |
| \`retry_order\` | fehlgeschlagene Bestellung wiederholen |
| \`fetch_wix_orders\` | Bestellungen oder Formularanfragen aus Wix nur anzeigen |
| \`import_wix_orders\` | Bestellungen oder Formularanfragen aus Wix übernehmen |
| \`confirm_payment\` | Zahlung an Wix melden |
| \`sync_payments\` | Zahlungen mit Lexware abgleichen |
| \`send_invoice_mail\` | Rechnung per Mail verschicken |
| \`mark_mail_sent\` | Rechnung als von Hand verschickt markieren |
| \`show_lexware_invoice\` | Rechnung und Kunde aus Lexware anzeigen (nur lesend) |
| \`approve_quote\` | wartende Anfrage freigeben, das Angebot entsteht |
| \`reject_quote\` | wartende, fehlgeschlagene oder in Lexware gelöschte Anfrage ablehnen |
| \`retry_quote\` | fehlgeschlagene oder in Lexware gelöschte Anfrage neu erstellen |
| \`send_quote_mails\` | wartende Angebotsmails verschicken |
| \`show_wix_form\` | Formular aus Wix anzeigen (Felder und Auswahlwerte, nur lesend) |`],
];

export const buildViews = (hass) => {
  const find = entityFinder(hass);
  const overview = find("sensor", "orders_overview");
  const update = hass.states && hass.states["update.wix_lexware"] ? "update.wix_lexware" : undefined;

  const status = [
    heading("Status", "mdi:heart-pulse"),
    ...tile(find("sensor", "pending_orders"), { name: "Rechnungen zur Freigabe", icon: "mdi:clipboard-check-outline" }),
    ...tile(find("sensor", "waiting_mails"), { name: "Mails zur Bestätigung", icon: "mdi:email-check-outline", color: "orange" }),
    ...tile(find("sensor", "waiting_payments"), { name: "Zahlungen zur Bestätigung", icon: "mdi:cash-check", color: "orange" }),
    ...tile(find("sensor", "error_orders"), { name: "Fehlgeschlagen", icon: "mdi:alert-circle-outline", color: "red" }),
    ...tile(find("sensor", "last_invoice"), { name: "Letzte Rechnung", icon: "mdi:receipt-text-check" }),
    ...tile(find("sensor", "last_fetch"), { name: "Letzter Abruf", icon: "mdi:cloud-download-outline" }),
    ...tile(find("switch", "test_mode"), { name: "Testmodus Rechnungen", icon: "mdi:flask-outline" }),
    ...tile(find("switch", "quote_test_mode"), { name: "Testmodus Angebote", icon: "mdi:flask-outline" }),
    ...tile(find("sensor", "calendar_changes"), { name: "Kalender: offene Änderungen", icon: "mdi:calendar-sync-outline" }),
    ...tile(find("switch", "calendar_test_mode"), { name: "Testmodus Kalenderabgleich", icon: "mdi:flask-outline" }),
    ...tile(find("switch", "auto_fetch"), { name: "Automatisch abrufen", icon: "mdi:sync" }),
    ...tile(find("switch", "auto_mail"), { name: "Mails automatisch verschicken", icon: "mdi:email-fast-outline" }),
    ...(update ? [{ type: "tile", entity: update, name: "Integration", grid_options: { columns: 12 } }] : []),
  ];

  const actions = [
    heading("Aktionen", "mdi:gesture-tap-button"),
    ...pressTile(find("button", "fetch_events"), "Tickets abrufen", "mdi:ticket-confirmation-outline"),
    ...pressTile(find("button", "fetch_shop"), "Shop abrufen", "mdi:cart-outline"),
    ...pressTile(find("button", "fetch_quotes"), "Anfragen abrufen", "mdi:form-select"),
    ...pressTile(find("button", "sync_payments"), "Zahlungen abgleichen", "mdi:cash-check"),
    ...pressTile(find("button", "sync_calendar"), "Kalender abgleichen", "mdi:calendar-sync"),
    ...pressTile(find("button", "fetch_bookings"), "Buchungen abrufen", "mdi:calendar-plus"),
    ...pressTile(find("button", "apply_calendar"), "Kalender-Vorschau übernehmen", "mdi:calendar-check",
      "Die angezeigten Tage jetzt in Wix sperren beziehungsweise freigeben?"),
    ...pressTile(find("button", "send_mails"), "Rechnungsmails verschicken", "mdi:email-fast-outline",
      "Alle wartenden Rechnungsmails jetzt an die Kunden verschicken?"),
    ...pressTile(find("button", "send_quote_mails"), "Angebotsmails verschicken", "mdi:email-arrow-right-outline",
      "Alle wartenden Angebotsmails jetzt an die Kunden verschicken?"),
    heading("Einzelne Mail", "mdi:email-edit-outline", true),
    ...selectTile(find("select", "waiting_mail"), "Wartende Mail", "mdi:email-search-outline"),
    ...pressTile(find("button", "mark_selected_mail"), "Als verschickt markieren", "mdi:email-check-outline",
      "Die gewählte Rechnung als von Hand verschickt markieren? Es geht keine Mail raus."),
    ...pressTile(find("button", "send_selected_mail"), "Diese Mail verschicken", "mdi:email-fast",
      "Nur die gewählte Rechnungsmail jetzt an den Kunden verschicken?"),
    heading("Einzelne Anfrage", "mdi:form-select", true),
    ...selectTile(find("select", "quote_request"), "Anfrage", "mdi:form-select"),
    ...pressTile(find("button", "approve_selected_quote"), "Anfrage freigeben", "mdi:check-circle-outline",
      "Die gewählte Anfrage freigeben? Das Angebot wird jetzt angelegt."),
    ...pressTile(find("button", "retry_selected_quote"), "Angebot neu erstellen", "mdi:refresh",
      "Für die gewählte Anfrage jetzt ein neues Angebot anlegen?"),
    ...pressTile(find("button", "reject_selected_quote"), "Anfrage ablehnen", "mdi:close-circle-outline",
      "Die gewählte Anfrage als erledigt ablehnen? Es entsteht kein Angebot."),
    heading("Einzelne Zahlung", "mdi:cash-fast", true),
    ...selectTile(find("select", "waiting_payment"), "Wartende Zahlung", "mdi:cash-clock"),
    ...pressTile(find("button", "confirm_selected_payment"), "Diese Zahlung an Wix melden", "mdi:cash-check",
      "Die gewählte Bestellung in Wix als bezahlt markieren?"),
    ...pressTile(find("button", "confirm_all_payments"), "Alle Zahlungen an Wix melden", "mdi:cash-multiple",
      "Alle wartenden Zahlungen in Wix als bezahlt markieren?"),
  ];

  const sections = [
    { type: "grid", cards: status },
    { type: "grid", cards: actions },
  ];
  if (overview) {
    sections.push(
      { type: "grid", column_span: 3, cards: [heading("Zu prüfen", "mdi:eye-check-outline"), markdown(toCheck(overview))] },
      { type: "grid", column_span: 3, cards: [heading("Alle Bestellungen und Angebote", "mdi:format-list-bulleted"), markdown(allOrders(overview))] },
    );
  }

  return [
    { title: "Übersicht", path: "uebersicht", icon: "mdi:view-dashboard", type: "sections", max_columns: 3, sections },
    {
      title: "Was die Integration kann",
      path: "funktionen",
      icon: "mdi:information-outline",
      type: "sections",
      max_columns: 3,
      sections: FUNCTIONS.map(([title, icon, content]) => ({
        type: "grid",
        cards: [heading(title, icon), { type: "markdown", content }],
      })),
    },
  ];
};

class WixLexwareDashboardStrategy extends HTMLElement {
  static async generate(config, hass) {
    const found = Object.values(hass.entities || {}).some((e) => e.platform === DOMAIN);
    if (!found) {
      return {
        title: "Wix → Lexware",
        views: [{
          title: "Wix → Lexware",
          cards: [{ type: "markdown", content: "Die Integration **Wix → Lexware** ist nicht eingerichtet oder hat noch keine Entitäten." }],
        }],
      };
    }
    return { title: "Wix → Lexware", views: buildViews(hass) };
  }
}

// Benutzerdefinierte Strategien heißen je nach Home-Assistant-Version ll-strategy-<name> oder ll-strategy-dashboard-<name>.
for (const tag of ["ll-strategy-wix-lexware", "ll-strategy-dashboard-wix-lexware"]) {
  if (!customElements.get(tag)) {
    customElements.define(tag, class extends WixLexwareDashboardStrategy {});
  }
}
