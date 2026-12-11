"""Konstanten der Wix-Lexware-Integration."""
DOMAIN = "wix_lexware"

CONF_API_KEY = "api_key"
CONF_MODE = "mode"
CONF_NOTIFY = "notify_service"
CONF_DASHBOARD_URL = "dashboard_url"
CONF_PAYMENT_DAYS = "payment_term_days"
CONF_VATFREE = "vatfree_when_zero"
CONF_SYNC_PRICES = "sync_prices"
CONF_POLL_MINUTES = "poll_minutes"
CONF_PDF_KEEP_DAYS = "pdf_keep_days"
CONF_START_DATE = "start_date"
CONF_WIX_API_KEY = "wix_api_key"
CONF_WIX_SITE_ID = "wix_site_id"
CONF_TEST_FROM = "test_from"
CONF_TEST_TO = "test_to"
CONF_TAX_NOTE_BOOKING = "tax_note_booking"
CONF_TAX_NOTE_EVENTS = "tax_note_events"
CONF_TAX_NOTE_SHOP = "tax_note_shop"
# Steuerhinweis je Quelle: Konfigurationsschlüssel und Vorgabetext. Die Texte sind in den Optionen änderbar.
TAX_NOTES = {
    "booking": (CONF_TAX_NOTE_BOOKING, "Umsatzsteuerfreie Leistung nach § 4 Nr. 21 a) bb) UStG."),
    "events": (CONF_TAX_NOTE_EVENTS, "Umsatzsteuerfreie Leistung nach § 4 Nr. 21 a) bb) UStG."),
    "shop": (CONF_TAX_NOTE_SHOP, "Gemäß § 19 UStG wird keine Umsatzsteuer berechnet."),
}
CONF_PAID_SYNC = "paid_sync"  # Zahlung in Lexware → Bestellung in Wix als bezahlt markieren: off, approve, auto
CONF_MAIL_MODE = "mail_mode"  # Rechnung per Mail an den Kunden: off, approve, auto
CONF_SMTP_HOST = "smtp_host"
CONF_SMTP_PORT = "smtp_port"
CONF_SMTP_SECURITY = "smtp_security"  # ssl oder starttls
CONF_SMTP_USER = "smtp_user"
CONF_SMTP_PASSWORD = "smtp_password"
CONF_MAIL_FROM = "mail_from"
CONF_MAIL_BCC = "mail_bcc"
CONF_MAIL_SUBJECT = "mail_subject"
CONF_MAIL_BODY = "mail_body"
CONF_COMPANY_NAME = "company_name"
CONF_COMPANY_OWNER = "company_owner"
CONF_COMPANY_ADDRESS = "company_address"
CONF_COMPANY_PHONE = "company_phone"
CONF_COMPANY_EMAIL = "company_email"
CONF_COMPANY_WEB = "company_web"
CONF_COMPANY_TAX_ID = "company_tax_id"
CONF_COMPANY_BANK = "company_bank"
CONF_COMPANY_SIGNATURE = "company_signature"
SMTP_SSL = "ssl"
SMTP_STARTTLS = "starttls"
SMTP_SECURITIES = (SMTP_STARTTLS, SMTP_SSL)
CONF_CLOSING_TEXT = "closing_text"  # Dankessatz am Ende des Schlusstextes, für alle Quellen gleich
# Angebote aus Formularanfragen
CONF_ATTACH_EVENTS = "attach_events"   # Dateinamen im Ordner ATTACH_DIR, die an Rechnungsmails zu Tickets gehen
CONF_ATTACH_SHOP = "attach_shop"
CONF_ATTACH_QUOTES = "attach_quotes"
CONF_QUOTE_MODE = "quote_mode"              # Angebot anlegen: off, approve, auto
CONF_QUOTE_MAIL_MODE = "quote_mail_mode"    # Angebotsmail: off, approve, auto
CONF_QUOTE_START = "quote_start_date"
CONF_QUOTE_FORM = "quote_form_id"
CONF_QUOTE_FIELDS = "quote_fields"          # Zeilen: rolle = Schlüssel des Formularfelds
CONF_QUOTE_MAP = "quote_topic_map"          # Liste: Thema im Formular, Buchungsservice in Wix, Artikel in Lexware (ID)
CONF_QUOTE_NIGHTS = "quote_nights"          # Zeilen: Formulartext = Übernachtungen
CONF_QUOTE_ART_HANDOUT = "quote_article_handout"
CONF_QUOTE_ART_KM = "quote_article_km"
CONF_QUOTE_ART_NIGHT = "quote_article_overnight"
CONF_QUOTE_UE_DAY = "quote_ue_per_day"
CONF_QUOTE_MINUTES_UE = "quote_minutes_per_ue"
CONF_QUOTE_KM_A = "quote_overnight_single_km"
CONF_QUOTE_KM_B = "quote_overnight_multi_km"
CONF_QUOTE_KM_C = "quote_extra_day_km"
CONF_QUOTE_KM_MAX = "quote_max_km"
CONF_QUOTE_VALID_DAYS = "quote_validity_days"
CONF_QUOTE_TRAVEL = "quote_travel_entry"    # Config-Eintrag von google_travel_time oder waze_travel_time
CONF_QUOTE_ORIGIN = "quote_origin"
CONF_QUOTE_SUBJECT = "quote_mail_subject"
CONF_QUOTE_BODY = "quote_mail_body"
CONF_QUOTE_DOODLE = "quote_doodle_url"
QUOTE_ARTICLE_KEYS = {"handout": CONF_QUOTE_ART_HANDOUT, "km": CONF_QUOTE_ART_KM, "overnight": CONF_QUOTE_ART_NIGHT}
# Kalenderabgleich (Kurstage in Wix sperren, wenn im Kalender etwas steht)
CONF_CAL_ENTITIES = "calendar_entities"     # Kalender, deren Einträge einen Tag sperren
CONF_CAL_MINUTES = "calendar_sync_minutes"
DEFAULT_CAL_MINUTES = 15
# Terminbuchung über die Wix-Seite (Zugangscode pro Angebot, Eintrag der Buchung in den Kalender)
CONF_BOOKING_URL = "booking_url"            # Adresse der Buchungsseite; gesetzt: Angebotsmail mit persönlichem Link statt Doodle
CONF_BOOKING_CALENDAR = "booking_calendar"  # Kalender, in den Kundenbuchungen eingetragen werden
CONF_BOOKING_MINUTES = "booking_minutes"
DEFAULT_BOOKING_MINUTES = 2
CONF_BOOKING_INVOICE = "booking_invoice"    # Rechnung zur Buchung: off, draft (Entwurf), final (fertig)
BOOKING_INVOICE_MODES = ("off", "draft", "final")
DEFAULT_BOOKING_INVOICE = "draft"
BOOKING_COLLECTION = "zugangscodes"         # ID der CMS-Sammlung in Wix mit den Zugangscodes und Buchungen
CALENDAR_COLLECTION = "kurstage"            # ID der CMS-Sammlung in Wix: Felder tag (JJJJ-MM-TT) und status (frei, belegt, gesperrt)
CONF_WEBHOOK_ID = "webhook_id"
CONF_SECRET = "secret"

DEFAULT_PAYMENT_DAYS = 14
DEFAULT_PDF_KEEP_DAYS = 3  # PDF-Kopien der Rechnungen werden nach so vielen Tagen gelöscht (0 = nie)
DEFAULT_POLL_MINUTES = 300  # alle 5 Stunden; wer will, stellt es öfter ein
FETCH_OVERLAP_DAYS = 3  # beim Abruf im Livebetrieb einige Tage zurück: bekannte Bestellungen werden ohnehin nicht doppelt verarbeitet
SECRET_HEADER = "X-Webhook-Secret"

STORAGE_KEY = f"{DOMAIN}.orders"
STORAGE_VERSION = 1
PDF_DIR = ("wix_lexware", "rechnungen")
QUOTE_PDF_DIR = ("wix_lexware", "angebote")  # PDF-Kopien der Angebote, getrennt von den Rechnungen
ATTACH_DIR = ("wix_lexware", "anhaenge")  # feste Anhänge für Mails (AGB, Widerrufsbelehrung, ...)

SIGNAL_UPDATE = f"{DOMAIN}_update"
LEXWARE_PAYMENT_EVENT = "payment.changed"  # Ereignis, mit dem Lexware eine geänderte Zahlung meldet
