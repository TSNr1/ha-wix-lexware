"""Artikel in Lexware: Veranstaltungen und Buchungen als Dienstleistung, Shop-Artikel als Produkt."""
from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal

from .models import Item, Order

SERVICE, PRODUCT = "SERVICE", "PRODUCT"
_DATE = re.compile(r"\b(\d{1,2})\s*/\s*(\d{4})\b")


def article_type(order: Order) -> str:
    return PRODUCT if order.source == "shop" else SERVICE


_TRANSLIT = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "Ä": "Ae", "Ö": "Oe", "Ü": "Ue", "ß": "ss"})
# Wörter, die in Titeln oft vorkommen und nichts zur Unterscheidung beitragen
_FILLER = {"in", "und", "der", "die", "das", "am", "im", "mal", "fuer", "zur", "zum", "de", "of", "the",
           "zertifikat", "zusatzkurs", "fachkonzept", "therapie", "training", "kurs", "anders", "als", "wiedenbrueck"}
MAX_LENGTH = 18  # Lexware nimmt Artikelnummern nur bis zu dieser Länge an


def _tokens(text: str) -> list[str]:
    return re.findall(r"[0-9A-Za-z]+", text.translate(_TRANSLIT))


def make_number(title: str, ticket: str = "") -> str:
    """Kurze Artikelnummer aus Thema, Ort, Termin und Ticketart, höchstens 18 Zeichen.

    "KGG Zertifikat Bensheim 01/2027" mit dem Ticket "Early Bird KGG" wird zu KGG-BENS-0127-EB. Der Termin am Ende
    des Titels (MM/JJJJ) wird zu MMJJ. Kürzel wie KGG bleiben ganz, andere Wörter werden auf vier Buchstaben gekürzt,
    Füllwörter fallen weg. Bei der Ticketart zählen die Anfangsbuchstaben der Wörter, die nicht schon im Titel stehen.
    Ist die Nummer zu lang, werden die Wörter weiter gekürzt.
    """
    match = _DATE.search(title)
    date_part = f"{int(match.group(1)):02d}{match.group(2)[2:]}" if match else ""
    title_tokens = _tokens(_DATE.sub(" ", title).replace("T-Rena", "TRena"))
    words = []  # (Text, kürzbar)
    for token in title_tokens:
        low = token.lower()
        if low == "webinar":
            words.append(("W", False))
        elif low not in _FILLER:
            words.append((token.upper(), not (token.isupper() or token.isdigit())))
    words = [(w[:4], True) if shrink else (w, False) for w, shrink in words]
    known = {t.lower() for t in title_tokens}
    own = [t for t in _tokens(ticket) if t.lower() not in _FILLER]
    new = [t for t in own if t.lower() not in known]
    ticket_part = "".join(t[0].upper() for t in (new or own))

    def build() -> str:
        return "-".join([*(w for w, _ in words), *([date_part] if date_part else []), *([ticket_part] if ticket_part else [])])

    while len(build()) > MAX_LENGTH and words:
        shrinkable = [i for i, (w, s) in enumerate(words) if s and len(w) > 2]
        if shrinkable:
            i = max(shrinkable, key=lambda k: len(words[k][0]))
            words[i] = (words[i][0][:-1], True)
        else:
            words.pop()
    return build()[:MAX_LENGTH]


_SHOP_FILLER = _FILLER | {"paket", "set"}
_YES, _NO = {"ja", "yes"}, {"nein", "no", "keine", "kein", "ohne"}

# Größen der Praxis (Option "Mitarbeiterzahl" in Wix) und ihr Kürzel in den Artikelnummern.
SIZE_CODES = {"1-5": "0150", "6-10": "0610", "10-20": "1020", "20+": "2000"}
# Kürzel der Shop-Produkte in den Artikelnummern in Lexware (Kürzel plus Größe, zum Beispiel TODAAIO0150).
PRODUCT_CODES = {
    "THEORG DokuAssistent All in One Paket": "TODAAIO", "THEORG DokuAssistent Basis Paket": "TODAB",
    "THEORG Klemmbrett - Set": "TOKLSet", "THEORG Klemmbrett - Behandlungsvertrag Heilpraktik": "TOKLBVH",
    "THEORG Klemmbrett - Behandlungsvertrag Physiotherapie": "TOKLBVP", "THEORG Klemmbrett - Datenschutzinfo": "TOKLDSI",
    "TheORG Erstkontaktbogen - Screening": "TODAEKF", "TheORG Fallanamnesebogen HWS-Nacken": "HWSTO",
    "TheORG Fallanamnesebogen untere Extremität": "UExTO", "TheORG Fallanamnesebogen unterer Rücken": "LWSTO",
    "TheORG Fallanamnesebogen Obere Extremität": "OExTO", "TheORG Fallanamnesebogen MLD": "MLDTO",
    "TheORG Fallanamnese-Set Gynäkologie": "GYNTO", "TheORG Patientenspezifische Funktionsskala": "PSFSTO",
    "Digitales Assessment - Patientenspezifische Funktionsskala": "DAPSFSTO",
    "TheORG Berg Balance Scale": "BBSTO", "TheORG Barthel Index": "BITO", "TheORG Back Performance Scale": "BPSTO",
    "TheORG Fear Avoidance Belief Questionare": "FABQTO", "TheORG Oswestry Disability Index": "ODITO",
    "TheORG STarT Back Tool": "SBTTO", "TheORG Pain Catastrophizing Scale": "PCSTO",
    "TheORG Clinical Test of Sensory Integration on Balance": "CTSIBTO", "TheORG Manual Dynamic Gait Index": "MDGITO",
    "TheORG NeuroAssessments Komplettset": "NRAssessTO", "TheORG KOOS-Knee Injury and Osteoarthisis Outcome Score": "KOOSTO",
    "TheORG PHQ-9 Patient Health Questionaire": "PHQTO", "TheORG Functional Ambulation Categories": "FACTO",
    "TheORG Modifizierter Gleichgewichts Test": "MGTTO", "TheORG Koma-Remissions-Scala": "KRSTO",
    "TheORG Modifizierte Ashworth-Scale": "MASTO", "TheORG Motor Function Assessment Score": "MFASTO",
    "TheORG Modified Myastenia Score": "MMSTO", "TheORG Rivermead Mobility Test": "RMTTO",
    "TheORG Motor Activity Log Set": "MALTO", "TheORG Wolf Motor Function Test": "WMFTTO", "TheORG Kreuzbandreha": "KBRTO",
}
_CODES = {" ".join(name.lower().split()): code for name, code in PRODUCT_CODES.items()}
INSTALL_OPTION = "installationsservice"


def is_install_option(name: str) -> bool:
    return name.strip().lower().startswith("installation")


def has_product_code(product: str) -> bool:
    """Ob für das Shop-Produkt ein Kürzel nach dem Schema hinterlegt ist."""
    return " ".join(product.lower().split()) in _CODES


def make_shop_number(product: str, options: list[tuple[str, str]]) -> str:
    """Artikelnummer für ein Shop-Produkt in einer Variante, höchstens 18 Zeichen.

    Bekannte Produkte folgen dem Schema in Lexware: Produktkürzel plus Größe, zum Beispiel TODAAIO0150 für das
    All in One Paket mit 1-5 Mitarbeitern. Für alles andere entsteht eine Kurzform aus dem Namen: Das erste Wort
    (die Marke) fällt weg, Wörter werden auf vier Buchstaben gekürzt, die Werte der Optionen kommen dahinter. Ein
    "Ja" wird zum Namen der Option, ein "Nein" entfällt. Ist die Nummer zu lang, werden zuerst die längsten Wörter
    gekürzt, zuletzt fallen Produktwörter weg. Die Option Installationsservice gehört nicht zur Nummer, sie steht
    als eigene Zeile auf der Rechnung.
    """
    options = [(n, v) for n, v in options if not is_install_option(n)]
    code = _CODES.get(" ".join(product.lower().split()))
    size = next((SIZE_CODES.get(v.strip()) for n, v in options if n.strip().lower().startswith("mitarbeiter")), None)
    if code and size:
        return code + size
    tokens = _tokens(product)
    if len(tokens) > 2:
        tokens = tokens[1:]
    words = [(t.upper(), not (t.isupper() or t.isdigit())) for t in tokens if t.lower() not in _SHOP_FILLER]
    words = [(w[:4], True) if shrink else (w, False) for w, shrink in words]
    for name, value in options:
        if value.strip().lower() in _NO:
            continue
        source = name if value.strip().lower() in _YES else value
        words.extend((t.upper()[:4], not t.isdigit()) for t in _tokens(source) if t.lower() not in _SHOP_FILLER)
    product_count = len([t for t in tokens if t.lower() not in _SHOP_FILLER])

    def build() -> str:
        return "-".join(w for w, _ in words)

    while len(build()) > MAX_LENGTH and words:
        shrinkable = [i for i, (w, s) in enumerate(words) if s and len(w) > 2]
        if shrinkable:
            i = max(shrinkable, key=lambda k: (len(words[k][0]), k))  # bei Gleichstand zuerst die Optionen
            words[i] = (words[i][0][:-1], True)
        elif product_count > 1:
            words.pop(product_count - 1)
            product_count -= 1
        else:
            words.pop()
    return build()[:MAX_LENGTH]


@dataclass(frozen=True)
class ArticleRef:
    """Ein Artikel in Lexware, wie ihn die Integration findet."""
    id: str
    type: str = ""            # SERVICE oder PRODUCT
    title: str = ""
    description: str = ""
    price: float | None = None  # Verkaufspreis (brutto, bei steuerfreien Artikeln gleich netto)
    net: float | None = None    # Nettopreis
    tax_rate: float | None = None  # Steuersatz in Prozent
    unit: str = ""              # Einheit, zum Beispiel UE
    number: str = ""            # Artikelnummer
    note: str = ""              # Notiz (intern), dort stehen die Zeilen für die Zuordnung der Angebote


def new_article(order: Order, item: Item, vatfree: bool, price: Decimal | None = None) -> dict:
    """Neuer Artikel. Der Preis ist der der ersten Bestellung, auf der Rechnung gilt immer der tatsächliche Preis."""
    amount = float(item.unit_gross if price is None else price)
    article_price: dict = {"leadingPrice": "NET" if vatfree else "GROSS", "taxRate": int(item.tax_rate)}
    article_price["netPrice" if vatfree else "grossPrice"] = amount
    return {"title": (item.article_title or item.name)[:255], "type": article_type(order),
            "articleNumber": item.article_number, "unitName": "Stück", "price": article_price}
