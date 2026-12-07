"""Konstanten der Wix-Lexware-Integration."""
DOMAIN = "wix_lexware"

CONF_API_KEY = "api_key"
CONF_MODE = "mode"
CONF_NOTIFY = "notify_service"
CONF_PAYMENT_DAYS = "payment_term_days"
CONF_VATFREE = "vatfree_when_zero"
CONF_START_DATE = "start_date"
CONF_WEBHOOK_ID = "webhook_id"
CONF_SECRET = "secret"

DEFAULT_PAYMENT_DAYS = 14
SECRET_HEADER = "X-Webhook-Secret"

STORAGE_KEY = f"{DOMAIN}.orders"
STORAGE_VERSION = 1
PDF_DIR = ("wix_lexware", "rechnungen")

SIGNAL_UPDATE = f"{DOMAIN}_update"
