"""Feste Anhänge für Mails (zum Beispiel AGB und Widerrufsbelehrung), abgelegt in einem Ordner in Home Assistant."""
from __future__ import annotations

import mimetypes
from collections.abc import Iterable, Sequence
from email.message import EmailMessage

MAX_TOTAL_BYTES = 20 * 1024 * 1024  # Gmail lehnt ab 25 MB ab, die Mail wächst durch die Kodierung noch einmal


class AttachmentError(Exception):
    """Ein gewählter Anhang fehlt, ist unlesbar oder die Mail würde zu groß."""


def names_of(value: object) -> tuple[str, ...]:
    """Dateinamen aus den Einstellungen (Liste oder ein Text), ohne Leeres und ohne Doppelte."""
    if isinstance(value, str):
        value = [value]
    out: list[str] = []
    for item in value if isinstance(value, Iterable) else ():
        name = str(item).strip()
        if name and name not in out:
            out.append(name)
    return tuple(out)


def is_plain_name(name: str) -> bool:
    """Nur ein Dateiname im Ordner, kein Pfad (nichts mit / oder .. aus den Einstellungen)."""
    return bool(name) and name not in (".", "..") and "/" not in name and "\\" not in name and "\x00" not in name


def check_size(parts: Sequence[bytes]) -> None:
    total = sum(len(part) for part in parts)
    if total > MAX_TOTAL_BYTES:
        raise AttachmentError(f"Die Anhänge sind zusammen {total / 1024 / 1024:.1f} MB groß, erlaubt sind {MAX_TOTAL_BYTES // 1024 // 1024} MB")


def attach(message: EmailMessage, files: Sequence[tuple[str, bytes]]) -> None:
    for name, data in files:
        kind, _ = mimetypes.guess_type(name)
        maintype, _, subtype = (kind or "application/octet-stream").partition("/")
        message.add_attachment(data, maintype=maintype, subtype=subtype or "octet-stream", filename=name)
