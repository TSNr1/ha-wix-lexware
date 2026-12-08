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

SIGNAL_UPDATE = f"{DOMAIN}_update"
LEXWARE_PAYMENT_EVENT = "payment.changed"  # Ereignis, mit dem Lexware eine geänderte Zahlung meldet
