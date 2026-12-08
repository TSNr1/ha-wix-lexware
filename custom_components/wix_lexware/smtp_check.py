"""Prüft ein Mailkonto, ohne etwas zu verschicken: verbinden, verschlüsseln, anmelden."""
from __future__ import annotations

import smtplib
import ssl

SECURITY_SSL = "ssl"


def check_smtp(host: str, port: int, security: str, user: str, password: str) -> tuple[str, str] | None:
    """Gibt None zurück, wenn alles klappt, sonst (Fehlerart, Einzelheit). Blockiert, im Hintergrund aufrufen."""
    context = ssl.create_default_context()
    try:
        if security == SECURITY_SSL:
            server: smtplib.SMTP = smtplib.SMTP_SSL(host, port, timeout=15, context=context)
        else:
            server = smtplib.SMTP(host, port, timeout=15)
        with server:
            if security != SECURITY_SSL:
                server.starttls(context=context)
            server.login(user, password)
    except smtplib.SMTPAuthenticationError as err:
        return "smtp_auth", f"Fehler {err.smtp_code}"
    except (smtplib.SMTPException, OSError) as err:
        return "smtp_connect", f"{type(err).__name__}: {err}"
    return None
