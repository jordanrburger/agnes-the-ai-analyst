from __future__ import annotations

import argparse
import io
import json
import random
import re
import subprocess
import sys
import time
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

DPI = 200
PAGE = (1654, 2339)
MARGIN = 150
FONT_FILES = {
    "serif": "/usr/share/fonts/liberation/LiberationSerif-Regular.ttf",
    "sans": "/usr/share/fonts/liberation/LiberationSans-Regular.ttf",
    "noto": "/usr/share/fonts/noto/NotoSans-Regular.ttf",
    "nimbus": "/usr/share/fonts/gsfonts/NimbusRoman-Regular.otf",
}
DEGRADATIONS = ("clean", "dpi100", "skew", "noise", "jpeg", "fax", "lowres", "tiny", "heavy", "photo", "hatch")
KINDS = ("cs_prose", "cs_contract", "cs_invoice", "cs_table", "other_prose")
DIACRITICS = frozenset("ěščřžýáíéúůďťňĚŠČŘŽÝÁÍÉÚŮĎŤŇľĺŕôäąęłńóśźżćüöß")
IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg")
SAFE_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]*")
BATCH = 100
FINAL = ("indexed", "rejected", "needs_review")

CS_PARAGRAPHS = [
    "Smluvní strany se dohodly, že dodavatel poskytne objednateli služby uvedené v příloze č. 1 této smlouvy "
    "nejpozději do třiceti dnů ode dne nabytí její účinnosti. Cena za poskytnuté služby je splatná do čtrnácti "
    "dnů od doručení daňového dokladu.",
    "V případě prodlení s úhradou ceny je dodavatel oprávněn požadovat úrok z prodlení ve výši 0,05 % z dlužné "
    "částky za každý den prodlení. Odpovědnost za škodu se řídí příslušnými ustanoveními občanského zákoníku.",
    "Správce zajistí, aby osobní údaje byly zpracovávány pouze k účelům, pro které byly shromážděny, a aby byly "
    "chráněny před neoprávněným přístupem, ztrátou nebo zničením. Žádost o výmaz údajů vyřídí správce do třiceti dnů.",
    "Dne 14. března 2026 došlo v odpoledních hodinách k výpadku platební brány, který trval celkem čtyřicet pět "
    "minut. Příčinou byla chybná konfigurace databázového clusteru po plánované údržbě. Provozní tým obnovil "
    "službu ze zálohy.",
    "Na poradě vedení byl projednán rozpočet na příští čtvrtletí, schválena investice do nového skladu v Ostravě "
    "a uložen úkol připravit podklady pro výběrové řízení. Termín dalšího jednání byl stanoven na úterý 2. června.",
    "Zaměstnanec je povinen oznámit zaměstnavateli každou změnu, která má vliv na výkon práce, zejména změnu "
    "bydliště, příjmení nebo čísla bankovního účtu. Dovolenou na zotavenou čerpá zaměstnanec podle plánu "
    "schváleného vedoucím.",
]
CS_TITLES = ["Zápis z porady vedení", "Provozní zpráva k výpadku", "Příloha č. 2 – Zpracování osobních údajů"]
CS_CLAUSES = [
    (
        "Čl. I. Předmět smlouvy",
        "Dodavatel se zavazuje poskytovat objednateli konzultační a servisní služby v rozsahu "
        "stanoveném v příloze č. 1.",
    ),
    (
        "Čl. II. Cena a platební podmínky",
        "Cena služeb činí {amount} měsíčně bez DPH. Faktura je splatná do čtrnácti dnů od data vystavení.",
    ),
    (
        "Čl. III. Doba trvání smlouvy",
        "Smlouva se uzavírá na dobu určitou do {end}. Každá ze stran může smlouvu "
        "vypovědět s výpovědní dobou tří měsíců.",
    ),
    (
        "Čl. IV. Závěrečná ustanovení",
        "Tato smlouva nabývá platnosti dnem podpisu obou smluvních stran. Změny a "
        "doplňky smlouvy lze provádět pouze písemnými dodatky.",
    ),
]
OTHER = {
    "sk": (
        "Kúpna zmluva",
        [
            "Dodávateľ sa zaväzuje dodať tovar v dohodnutom množstve a kvalite do desiatich pracovných dní od "
            "doručenia objednávky. Kupujúci je povinný tovar prevziať a zaplatiť kúpnu cenu na základe faktúry "
            "splatnej do tridsiatich dní.",
            "Pri omeškaní s platbou je dodávateľ oprávnený požadovať úrok z omeškania. Spory vyplývajúce z tejto "
            "zmluvy budú riešené pred príslušným súdom Slovenskej republiky.",
        ],
    ),
    "en": (
        "Purchase agreement",
        [
            "The supplier shall deliver the goods in the agreed quantity and quality within ten business days of "
            "receiving the purchase order. The buyer shall accept the goods and pay the price under an invoice due "
            "within thirty days.",
            "In case of late payment, the supplier may charge interest on the overdue amount. Any dispute arising "
            "from this agreement shall be settled by the competent court.",
        ],
    ),
    "de": (
        "Liefervertrag",
        [
            "Der Lieferant verpflichtet sich, die Ware in der vereinbarten Menge und Qualität innerhalb von zehn "
            "Werktagen nach Eingang der Bestellung zu liefern. Die Rechnung ist innerhalb von dreißig Tagen ohne "
            "Abzug zu bezahlen.",
            "Bei Zahlungsverzug ist der Lieferant berechtigt, Verzugszinsen zu verlangen. Streitigkeiten aus diesem "
            "Vertrag werden vor dem zuständigen Gericht entschieden.",
        ],
    ),
    "pl": (
        "Umowa dostawy",
        [
            "Dostawca zobowiązuje się dostarczyć towar w uzgodnionej ilości i jakości w ciągu dziesięciu dni "
            "roboczych od otrzymania zamówienia. Kupujący jest obowiązany odebrać towar i zapłacić cenę na "
            "podstawie faktury płatnej w terminie trzydziestu dni.",
            "W razie opóźnienia w płatności dostawca może żądać odsetek za opóźnienie. Spory wynikające z "
            "niniejszej umowy rozstrzyga właściwy sąd.",
        ],
    ),
}
PARTIES = [
    "Příklad Obchod s.r.o.",
    "Vzorová Logistika a.s.",
    "Testovací Servis s.r.o.",
    "Ukázkové Řešení spol. s r.o.",
    "Zkušební Továrna a.s.",
    "Modelová Kancelář s.r.o.",
]
INVOICE_ITEMS = [
    ("Konzultační služby", "hod"),
    ("Licence software", "ks"),
    ("Doprava zboží", "km"),
    ("Servis serveru", "měs"),
    ("Školení zaměstnanců", "den"),
    ("Zpracování mezd", "měs"),
]
TABLE_HEADER = ["Položka", "Leden", "Únor", "Březen", "Celkem"]
TABLE_ROWS = ["Mzdové náklady", "Nájemné", "Energie", "Marketing", "Doprava", "Služby IT", "Cestovné", "Ostatní"]

LANG_PROSE = {
    "sk": (
        ["Kúpna zmluva", "Zápis z porady vedenia"],
        [
            "Dodávateľ sa zaväzuje dodať tovar v dohodnutom množstve a kvalite do desiatich pracovných dní od "
            "doručenia objednávky. Kupujúci je povinný tovar prevziať a zaplatiť kúpnu cenu na základe faktúry "
            "splatnej do tridsiatich dní.",
            "Pri omeškaní s platbou je dodávateľ oprávnený požadovať úrok z omeškania. Spory vyplývajúce z tejto "
            "zmluvy budú riešené pred príslušným súdom Slovenskej republiky.",
            "Zamestnávateľ je povinný vytvoriť podmienky na bezpečný výkon práce a oboznámiť zamestnancov s "
            "predpismi o ochrane zdravia pri práci. Zamestnanec nesmie počas pracovnej doby požívať alkoholické "
            "nápoje ani iné návykové látky.",
            "Dňa 3. apríla 2026 došlo v popoludňajších hodinách k výpadku skladového systému, ktorý trval "
            "približne dvadsať minút. Príčinou bola chybná aktualizácia databázy, ktorú tím prevádzky vrátil späť "
            "zo zálohy.",
        ],
    ),
    "de": (
        ["Liefervertrag", "Protokoll der Geschäftsleitung"],
        [
            "Der Lieferant verpflichtet sich, die Ware in der vereinbarten Menge und Qualität innerhalb von zehn "
            "Werktagen nach Eingang der Bestellung zu liefern. Die Rechnung ist innerhalb von dreißig Tagen ohne "
            "Abzug zu bezahlen.",
            "Bei Zahlungsverzug ist der Lieferant berechtigt, Verzugszinsen zu verlangen. Streitigkeiten aus diesem "
            "Vertrag werden vor dem zuständigen Gericht entschieden.",
            "Der Auftragnehmer haftet für Schäden, die durch vorsätzliches oder grob fahrlässiges Verhalten seiner "
            "Mitarbeiter entstehen. Die Haftung für leichte Fahrlässigkeit ist auf den vorhersehbaren, "
            "vertragstypischen Schaden begrenzt.",
            "Am 12. März 2026 fiel das Bestellsystem für etwa dreißig Minuten aus. Ursache war eine fehlerhafte "
            "Konfiguration nach der geplanten Wartung; das Team stellte den Dienst aus der Sicherung wieder her und "
            "informierte die betroffenen Kunden.",
        ],
    ),
    "pl": (
        ["Umowa dostawy", "Protokół z posiedzenia zarządu"],
        [
            "Dostawca zobowiązuje się dostarczyć towar w uzgodnionej ilości i jakości w ciągu dziesięciu dni "
            "roboczych od otrzymania zamówienia. Kupujący jest obowiązany odebrać towar i zapłacić cenę na "
            "podstawie faktury płatnej w terminie trzydziestu dni.",
            "W razie opóźnienia w płatności dostawca może żądać odsetek za opóźnienie. Spory wynikające z "
            "niniejszej umowy rozstrzyga właściwy sąd.",
            "Pracodawca jest obowiązany zapewnić pracownikom bezpieczne i higieniczne warunki pracy oraz zapoznać "
            "ich z przepisami dotyczącymi ochrony zdrowia. Pracownik nie może w czasie pracy spożywać alkoholu ani "
            "innych środków odurzających.",
            "W dniu 18 marca 2026 roku w godzinach popołudniowych nastąpiła awaria systemu płatności, która "
            "trwała czterdzieści pięć minut. Przyczyną był błąd konfiguracji po zaplanowanej konserwacji; zespół "
            "przywrócił usługę z kopii zapasowej.",
        ],
    ),
}
LANG_INVOICE = {
    "sk": {
        "title": "Faktúra – daňový doklad č. {no}",
        "labels": ["Dodávateľ", "Odberateľ", "IČO", "IČ DPH", "IBAN", "Dátum vystavenia", "Dátum splatnosti"],
        "cols": ["Popis", "Množstvo", "Cena za jednotku", "Spolu"],
        "sums": ["Základ dane", "DPH 20 %", "Celkom na úhradu"],
        "rate": 0.20,
        "parties": [
            "Príklad Obchod s.r.o.",
            "Vzorová Logistika a.s.",
            "Testovací Servis s.r.o.",
            "Ukážkové Riešenia s.r.o.",
        ],
        "items": [
            ("Konzultačné služby", "hod"),
            ("Softvérová licencia", "ks"),
            ("Doprava tovaru", "km"),
            ("Servis servera", "mes"),
            ("Školenie zamestnancov", "deň"),
            ("Spracovanie miezd", "mes"),
        ],
        "vat_prefix": "SK",
        "iban": "SK",
        "iban_digits": 22,
    },
    "de": {
        "title": "Rechnung Nr. {no}",
        "labels": ["Lieferant", "Kunde", "Steuernummer", "USt-IdNr.", "IBAN", "Rechnungsdatum", "Fälligkeitsdatum"],
        "cols": ["Beschreibung", "Menge", "Einzelpreis", "Gesamt"],
        "sums": ["Nettobetrag", "MwSt. 19 %", "Gesamtbetrag"],
        "rate": 0.19,
        "parties": ["Beispiel Handel GmbH", "Muster Logistik AG", "Testservice GmbH & Co. KG", "Probe Lösungen GmbH"],
        "items": [
            ("Beratungsleistungen", "Std"),
            ("Softwarelizenz", "Stk"),
            ("Lieferung der Ware", "km"),
            ("Wartung des Servers", "Mon"),
            ("Schulung der Mitarbeiter", "Tag"),
            ("Lohnabrechnung", "Mon"),
        ],
        "vat_prefix": "DE",
        "iban": "DE",
        "iban_digits": 20,
    },
    "pl": {
        "title": "Faktura VAT nr {no}",
        "labels": ["Sprzedawca", "Nabywca", "NIP", "REGON", "IBAN", "Data wystawienia", "Termin płatności"],
        "cols": ["Opis", "Ilość", "Cena jednostkowa", "Wartość"],
        "sums": ["Razem netto", "VAT 23 %", "Do zapłaty"],
        "rate": 0.23,
        "parties": [
            "Przykład Handel sp. z o.o.",
            "Wzorcowa Logistyka S.A.",
            "Testowy Serwis sp. z o.o.",
            "Próbne Rozwiązania S.A.",
        ],
        "items": [
            ("Usługi doradcze", "godz"),
            ("Licencja na oprogramowanie", "szt"),
            ("Transport towaru", "km"),
            ("Obsługa serwera", "mies"),
            ("Szkolenie pracowników", "dzień"),
            ("Obsługa płacowa", "mies"),
        ],
        "vat_prefix": "PL",
        "iban": "PL",
        "iban_digits": 26,
    },
}
LANG_KINDS = tuple(f"{lang}_{kind}" for lang in LANG_PROSE for kind in ("prose", "invoice"))
TESS_LANG = {"cs": "ces+eng", "sk": "slk+eng", "de": "deu+eng", "pl": "pol+eng", "en": "eng"}


def money(value: float) -> str:
    return f"{value:,.2f}".replace(",", " ").replace(".", ",") + " Kč"


def money_lang(value: float, lang: str) -> str:
    text = f"{value:,.2f}"
    if lang == "de":
        return text.replace(",", "X").replace(".", ",").replace("X", ".") + " €"
    suffix = " €" if lang == "sk" else " zł"
    return text.replace(",", " ").replace(".", ",") + suffix


def date_lang(rng: random.Random, lang: str) -> str:
    day, month, year = rng.randint(1, 28), rng.randint(1, 12), rng.choice((2025, 2026, 2027))
    return f"{day}. {month}. {year}" if lang == "sk" else f"{day:02d}.{month:02d}.{year}"


def thousands(value: int) -> str:
    return f"{value:,}".replace(",", " ")


def date_cs(rng: random.Random) -> str:
    return f"{rng.randint(1, 28)}. {rng.randint(1, 12)}. {rng.choice((2025, 2026, 2027))}"


def load_font(name: str, size: int) -> ImageFont.FreeTypeFont:
    path = FONT_FILES[name]
    if not Path(path).is_file():
        raise SystemExit(f"font not found: {path}. Edit FONT_FILES in this script.")
    return ImageFont.truetype(path, size)


class Page:
    def __init__(self, font_name: str, size: int = 31) -> None:
        self.image = Image.new("RGB", PAGE, "white")
        self.draw = ImageDraw.Draw(self.image)
        self.font = load_font(font_name, size)
        self.bold = load_font(font_name, size + 8)
        self.y = MARGIN
        self.lines: list[str] = []

    def title(self, text: str) -> None:
        self.draw.text((MARGIN, self.y), text, fill="black", font=self.bold)
        self.lines.append(text)
        self.y += 80

    def paragraph(self, text: str, gap: int = 46) -> None:
        words = text.split()
        line = ""
        limit = PAGE[0] - 2 * MARGIN
        for word in words:
            trial = f"{line} {word}".strip()
            if self.draw.textlength(trial, font=self.font) > limit:
                self.draw.text((MARGIN, self.y), line, fill="black", font=self.font)
                self.y += 46
                line = word
            else:
                line = trial
        if line:
            self.draw.text((MARGIN, self.y), line, fill="black", font=self.font)
            self.y += 46
        self.lines.append(text)
        self.y += gap

    def row(self, cells: list[str], widths: list[int], height: int = 62) -> None:
        x = MARGIN
        for cell, width in zip(cells, widths):
            self.draw.rectangle([x, self.y, x + width, self.y + height], outline="black", width=2)
            self.draw.text((x + 12, self.y + 14), cell, fill="black", font=self.font)
            x += width
        self.y += height
        self.lines.append(" ".join(cells))


def build_prose(rng: random.Random, font: str) -> tuple[str, str, dict]:
    page = Page(font)
    page.title(rng.choice(CS_TITLES))
    for text in rng.sample(CS_PARAGRAPHS, 3):
        page.paragraph(text)
    return "cs", "\n".join(page.lines), {"page": page}


def build_contract(rng: random.Random, font: str) -> tuple[str, str, dict]:
    page = Page(font)
    page.title("Smlouva o poskytování služeb")
    values = {"amount": money(rng.randint(20, 90) * 1000 + 500), "end": date_cs(rng)}
    for heading, text in CS_CLAUSES:
        page.paragraph(heading, gap=10)
        page.paragraph(text.format(**values))
    return "cs", "\n".join(page.lines), {"page": page, "fields": {"amount": values["amount"], "end": values["end"]}}


def build_other(rng: random.Random, font: str, index: int) -> tuple[str, str, dict]:
    lang = sorted(OTHER)[index % len(OTHER)]
    title, paragraphs = OTHER[lang]
    page = Page(font)
    page.title(title)
    for text in paragraphs:
        page.paragraph(text)
    return lang, "\n".join(page.lines), {"page": page}


def build_invoice(rng: random.Random, font: str) -> tuple[str, str, dict]:
    page = Page(font)
    number = f"{rng.randint(2025, 2026)}{rng.randint(1000, 9999)}"
    supplier, customer = rng.sample(PARTIES, 2)
    ico = f"{rng.randint(10_000_000, 99_999_999)}"
    iban = "CZ" + f"{rng.randint(10, 99)}" + "".join(str(rng.randint(0, 9)) for _ in range(20))
    iban_spaced = " ".join(iban[i : i + 4] for i in range(0, len(iban), 4))
    variable = f"{rng.randint(10_000_000, 99_999_999)}"
    issued, due = date_cs(rng), date_cs(rng)
    page.title(f"Faktura – daňový doklad č. {number}")
    for line in (
        f"Dodavatel: {supplier}",
        f"IČO: {ico}",
        f"DIČ: CZ{ico}",
        f"Odběratel: {customer}",
        f"Bankovní účet (IBAN): {iban_spaced}",
        f"Variabilní symbol: {variable}",
        f"Datum vystavení: {issued}",
        f"Datum splatnosti: {due}",
    ):
        page.paragraph(line, gap=4)
    page.y += 30
    widths = [540, 160, 330, 324]
    page.row(["Popis", "Množství", "Cena za jednotku", "Celkem"], widths)
    base = 0.0
    cells: list[str] = []
    for name, unit in rng.sample(INVOICE_ITEMS, 4):
        quantity = rng.randint(1, 40)
        price = rng.randint(2, 90) * 50 + rng.choice((0, 0.5))
        total = quantity * price
        base += total
        row = [name, f"{quantity} {unit}", money(price), money(total)]
        cells.extend(row)
        page.row(row, widths)
    vat = round(base * 0.21, 2)
    page.y += 30
    for label, value in (("Základ daně", base), ("DPH 21 %", vat), ("Celkem k úhradě", base + vat)):
        page.paragraph(f"{label}: {money(value)}", gap=4)
    fields = {
        "invoice_no": number,
        "ico": ico,
        "iban": iban,
        "variable_symbol": variable,
        "issued": issued,
        "due": due,
        "total": money(base + vat),
    }
    return "cs", "\n".join(page.lines), {"page": page, "fields": fields, "cells": cells}


def build_table(rng: random.Random, font: str) -> tuple[str, str, dict]:
    page = Page(font)
    page.title("Tabulka 1: Přehled provozních nákladů za první čtvrtletí")
    widths = [440, 230, 230, 230, 224]
    page.row(TABLE_HEADER, widths)
    cells = list(TABLE_HEADER)
    for label in TABLE_ROWS:
        months = [rng.randint(8, 400) * 100 for _ in range(3)]
        row = [label, *map(thousands, months), thousands(sum(months))]
        cells.extend(row)
        page.row(row, widths)
    return "cs", "\n".join(page.lines), {"page": page, "cells": cells}


def build_lang_prose(rng: random.Random, font: str, lang: str) -> tuple[str, str, dict]:
    titles, paragraphs = LANG_PROSE[lang]
    page = Page(font)
    page.title(rng.choice(titles))
    for text in rng.sample(paragraphs, 3):
        page.paragraph(text)
    return lang, "\n".join(page.lines), {"page": page}


def build_lang_invoice(rng: random.Random, font: str, lang: str) -> tuple[str, str, dict]:
    spec = LANG_INVOICE[lang]
    supplier_l, customer_l, tax_l, vat_l, iban_l, issued_l, due_l = spec["labels"]
    page = Page(font)
    number = f"{rng.randint(2025, 2026)}{rng.randint(1000, 9999)}"
    supplier, customer = rng.sample(spec["parties"], 2)
    tax_id = (
        f"{rng.randint(10_000_000, 99_999_999)}" if lang == "sk" else f"{rng.randint(1_000_000_000, 9_999_999_999)}"
    )
    vat_id = spec["vat_prefix"] + (
        f"{rng.randint(1_000_000_000, 9_999_999_999)}" if lang != "de" else f"{rng.randint(100_000_000, 999_999_999)}"
    )
    iban = spec["iban"] + f"{rng.randint(10, 99)}" + "".join(str(rng.randint(0, 9)) for _ in range(spec["iban_digits"]))
    iban_spaced = " ".join(iban[i : i + 4] for i in range(0, len(iban), 4))
    issued, due = date_lang(rng, lang), date_lang(rng, lang)
    page.title(spec["title"].format(no=number))
    for line in (
        f"{supplier_l}: {supplier}",
        f"{tax_l}: {tax_id}",
        f"{vat_l}: {vat_id}",
        f"{customer_l}: {customer}",
        f"{iban_l}: {iban_spaced}",
        f"{issued_l}: {issued}",
        f"{due_l}: {due}",
    ):
        page.paragraph(line, gap=4)
    page.y += 30
    widths = [540, 160, 330, 324]
    page.row(spec["cols"], widths)
    base = 0.0
    cells: list[str] = []
    for name, unit in rng.sample(spec["items"], 4):
        quantity = rng.randint(1, 40)
        price = rng.randint(2, 90) * 50 + rng.choice((0, 0.5))
        total = quantity * price
        base += total
        row = [name, f"{quantity} {unit}", money_lang(price, lang), money_lang(total, lang)]
        cells.extend(row)
        page.row(row, widths)
    vat = round(base * spec["rate"], 2)
    page.y += 30
    for label, value in zip(spec["sums"], (base, vat, base + vat)):
        page.paragraph(f"{label}: {money_lang(value, lang)}", gap=4)
    fields = {
        "invoice_no": number,
        "tax_id": tax_id,
        "vat_id": vat_id,
        "iban": iban,
        "issued": issued,
        "due": due,
        "total": money_lang(base + vat, lang),
    }
    return lang, "\n".join(page.lines), {"page": page, "fields": fields, "cells": cells}


def jpeg_roundtrip(image: Image.Image, quality: int) -> Image.Image:
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=quality)
    return Image.open(buffer).convert("RGB")


def degrade(image: Image.Image, name: str, rng: random.Random) -> tuple[Image.Image, int]:
    if name == "clean":
        return image, DPI
    if name == "dpi100":
        return image.resize((image.width // 2, image.height // 2), Image.LANCZOS), DPI // 2
    if name == "skew":
        return image.rotate(rng.choice((-2.0, 2.0)), resample=Image.BICUBIC, expand=True, fillcolor="white"), DPI
    if name == "noise":
        blurred = image.filter(ImageFilter.GaussianBlur(0.9))
        array = np.asarray(blurred, dtype=np.float32)
        noisy = array + np.random.default_rng(rng.randint(0, 2**31)).normal(0, 18, array.shape)
        return Image.fromarray(np.clip(noisy, 0, 255).astype(np.uint8)), DPI
    if name == "jpeg":
        return jpeg_roundtrip(image, 20), DPI
    if name == "lowres":
        return image.resize((image.width // 3, image.height // 3), Image.BILINEAR), DPI // 3
    if name == "tiny":
        small = image.resize((int(image.width * 0.45), int(image.height * 0.45)), Image.LANCZOS)
        return jpeg_roundtrip(small, 35), int(DPI * 0.45)
    if name == "heavy":
        generator = np.random.default_rng(rng.randint(0, 2**31))
        array = np.asarray(image.filter(ImageFilter.GaussianBlur(1.5)), dtype=np.float32)
        array = 255 - (255 - array) * 0.65
        shade = np.linspace(0.8, 1.0, array.shape[1], dtype=np.float32)[None, :, None]
        array = array * shade + generator.normal(0, 38, array.shape)
        return Image.fromarray(np.clip(array, 0, 255).astype(np.uint8)), DPI
    if name == "photo":
        width, height = image.size
        shift = int(width * 0.04)
        warped = image.transform(
            image.size,
            Image.QUAD,
            (shift, 0, 0, height, width, height, width - shift, 0),
            resample=Image.BICUBIC,
            fillcolor="white",
        ).filter(ImageFilter.GaussianBlur(1.0))
        array = np.asarray(warped, dtype=np.float32)
        yy, xx = np.mgrid[0:height, 0:width]
        light = 0.78 + 0.22 * (1 - np.hypot(xx / width - 0.5, yy / height - 0.5))
        array = array * light[:, :, None]
        return jpeg_roundtrip(Image.fromarray(np.clip(array, 0, 255).astype(np.uint8)), 40), DPI
    if name == "hatch":
        marked = image.copy()
        draw = ImageDraw.Draw(marked)
        for offset in range(-image.height, image.width, 46):
            draw.line([(offset, 0), (offset + image.height, image.height)], fill=(150, 150, 150), width=3)
        return Image.blend(image, marked, 0.55), DPI
    if name == "fax":
        gray = image.convert("L").filter(ImageFilter.GaussianBlur(1.1))
        return gray.point(lambda v: 255 if v > 150 else 0).convert("RGB"), DPI
    raise ValueError(name)


def generate(out: Path, seed: int, degradations: list[str], kinds: list[str], real: Path | None) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    items = []
    fonts = sorted(FONT_FILES)
    counter = 0
    for kind in kinds:
        for degradation in degradations:
            counter += 1
            rng = random.Random(f"{seed}-{kind}-{degradation}")
            font = fonts[counter % len(fonts)]
            if kind == "cs_prose":
                lang, text, extra = build_prose(rng, font)
            elif kind == "cs_contract":
                lang, text, extra = build_contract(rng, font)
            elif kind == "cs_invoice":
                lang, text, extra = build_invoice(rng, font)
            elif kind == "cs_table":
                lang, text, extra = build_table(rng, font)
            elif kind in LANG_KINDS:
                code, _, form = kind.partition("_")
                build = build_lang_prose if form == "prose" else build_lang_invoice
                lang, text, extra = build(rng, font, code)
            else:
                lang, text, extra = build_other(rng, font, counter)
            image, dpi = degrade(extra["page"].image, degradation, rng)
            item_id = f"{kind}-{degradation}"
            pdf, png = out / f"{item_id}.pdf", out / f"{item_id}.png"
            image.save(png, dpi=(dpi, dpi))
            image.save(pdf, "PDF", resolution=dpi, quality=92)
            items.append(
                {
                    "id": item_id,
                    "kind": kind,
                    "lang": lang,
                    "degradation": degradation,
                    "font": font,
                    "text": text,
                    "fields": extra.get("fields", {}),
                    "cells": extra.get("cells", []),
                }
            )
    if real is not None:
        taken = {item["id"] for item in items}
        for path in sorted(real.iterdir()):
            truth = path.with_suffix(".txt")
            if truth.is_file() and path.suffix.lower() not in (".pdf", *IMAGE_SUFFIXES, ".txt"):
                print(f"skipped {path.name}: only pdf, png and jpg scans are accepted", file=sys.stderr)
            if path.suffix.lower() in (".pdf", *IMAGE_SUFFIXES) and truth.is_file():
                item_id = "real-" + re.sub(r"[^A-Za-z0-9_-]", "_", path.name)
                while item_id in taken:
                    item_id += "_"
                taken.add(item_id)
                target = out / f"{item_id}{path.suffix.lower()}"
                target.write_bytes(path.read_bytes())
                items.append(
                    {
                        "id": item_id,
                        "kind": "real",
                        "lang": "?",
                        "degradation": "real",
                        "file": target.name,
                        "text": truth.read_text(encoding="utf-8"),
                        "fields": {},
                        "cells": [],
                    }
                )
    manifest = {"seed": seed, "items": items}
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    return manifest


def unwrap(value: str) -> str:
    fenced = re.search(
        r"<<<UNTRUSTED_ARTIFACT_CONTENT \w+>>>\n(.*?)\n?<<<END_UNTRUSTED_ARTIFACT_CONTENT \w+>>>", value, re.S
    )
    return fenced.group(1) if fenced else value


def clean_text(value: str) -> str:
    value = unicodedata.normalize("NFC", re.sub(r"<!--.*?-->", " ", value, flags=re.S))
    lines = []
    for line in value.splitlines():
        if re.fullmatch(r"[\s|:\-–]*", line):
            continue
        line = re.sub(r"^\s*#+\s*", "", line).replace("**", "").replace("|", " ")
        lines.append(line)
    return re.sub(r"\s+", " ", " ".join(lines)).strip()


def align(ref: str, hyp: str) -> tuple[int, Counter]:
    n, m = len(ref), len(hyp)
    previous = list(range(m + 1))
    steps = [bytearray(m + 1) for _ in range(n + 1)]
    for j in range(1, m + 1):
        steps[0][j] = 2
    for i in range(1, n + 1):
        current = [i] + [0] * m
        steps[i][0] = 1
        for j in range(1, m + 1):
            cost = 0 if ref[i - 1] == hyp[j - 1] else 1
            options = (previous[j - 1] + cost, previous[j] + 1, current[j - 1] + 1)
            best = min(options)
            current[j] = best
            steps[i][j] = options.index(best)
        previous = current
    errors: Counter = Counter()
    i, j = n, m
    while i > 0 or j > 0:
        step = steps[i][j]
        if i > 0 and j > 0 and step == 0:
            if ref[i - 1] != hyp[j - 1]:
                errors["sub"] += 1
                if ref[i - 1] in DIACRITICS:
                    errors["diacritic"] += 1
            i, j = i - 1, j - 1
        elif i > 0 and (j == 0 or step == 1):
            errors["del"] += 1
            if ref[i - 1] in DIACRITICS:
                errors["diacritic"] += 1
            i -= 1
        else:
            errors["ins"] += 1
            j -= 1
    return previous[m], errors


def word_distance(ref: list[str], hyp: list[str]) -> int:
    previous = list(range(len(hyp) + 1))
    for i, word in enumerate(ref, 1):
        current = [i]
        for j, other in enumerate(hyp, 1):
            current.append(min(previous[j - 1] + (word != other), previous[j] + 1, current[-1] + 1))
        previous = current
    return previous[-1]


def squash(value: str) -> str:
    return re.sub(r"\s", "", unicodedata.normalize("NFC", value))


def occurrences(value: str, text: str) -> int:
    pattern = r"(?<!\w)" + r"\s*".join(re.escape(c) for c in squash(value)) + r"(?!\w)"
    return len(re.findall(pattern, unicodedata.normalize("NFC", text)))


def score_item(item: dict, hypothesis: str) -> dict:
    hypothesis = unwrap(hypothesis)
    reference = clean_text(item["text"])
    hyp = clean_text(hypothesis)
    distance, errors = align(reference, hyp)
    diacritics = sum(1 for c in reference if c in DIACRITICS)
    words = reference.split()
    result = {
        "cer": distance / max(1, len(reference)),
        "wer": word_distance(words, hyp.split()) / max(1, len(words)),
        "diacritic_err": errors["diacritic"] / diacritics if diacritics else None,
        "empty": not hyp,
    }
    if item["fields"]:
        result["field_acc"] = sum(occurrences(v, hypothesis) > 0 for v in item["fields"].values()) / len(item["fields"])
    if item["cells"]:
        wanted = Counter(item["cells"])
        result["cell_acc"] = sum(min(n, occurrences(c, hypothesis)) for c, n in wanted.items()) / len(item["cells"])
    return result


def mean(values: list[float]) -> float | None:
    values = [v for v in values if v is not None]
    return sum(values) / len(values) if values else None


def summarise(scores: list[tuple[dict, dict]], by: str) -> dict:
    groups: dict[str, list[dict]] = defaultdict(list)
    for item, score in scores:
        groups[item[by]].append(score)
    return {
        key: {m: mean([s.get(m) for s in rows]) for m in ("cer", "wer", "diacritic_err", "field_acc", "cell_acc")}
        | {"pages": len(rows), "empty": sum(s["empty"] for s in rows)}
        for key, rows in sorted(groups.items())
    }


def show(title: str, table: dict) -> None:
    print(f"\n{title}")
    print(f"{'':16}{'pages':>6}{'CER':>8}{'WER':>8}{'diacr':>8}{'fields':>8}{'cells':>8}{'empty':>7}")
    for key, row in table.items():
        cells = [row[m] for m in ("cer", "wer", "diacritic_err", "field_acc", "cell_acc")]
        text = "".join(f"{'-':>8}" if c is None else f"{c * 100:>7.1f}%" for c in cells)
        print(f"{key:16}{row['pages']:>6}{text}{row['empty']:>7}")


def load_manifest(corpus: Path) -> dict:
    manifest = json.loads((corpus / "manifest.json").read_text(encoding="utf-8"))
    for item in manifest["items"]:
        if not SAFE_NAME.fullmatch(item["id"]) or not SAFE_NAME.fullmatch(item.get("file", "x")):
            raise SystemExit(f"unsafe name in the manifest: {item['id']!r}")
    return manifest


def score(corpus: Path, hyp_dir: Path, json_out: Path | None) -> int:
    manifest = load_manifest(corpus)
    scores = []
    skipped = 0
    for item in manifest["items"]:
        path = hyp_dir / f"{item['id']}.txt"
        if path.is_file():
            scores.append((item, score_item(item, path.read_text(encoding="utf-8"))))
        else:
            skipped += 1
    if skipped:
        print(f"{skipped} pages without an output file were not scored", file=sys.stderr)
    tables = {by: summarise(scores, by) for by in ("kind", "degradation", "lang")}
    overall = summarise([(dict(i, all="all"), s) for i, s in scores], "all")
    show("overall", overall)
    for by, table in tables.items():
        show(f"by {by}", table)
    if json_out:
        json_out.write_text(json.dumps({"overall": overall, **tables}, indent=1), encoding="utf-8")
    return 0


def engine_tesseract(corpus: Path, item: dict, lang: str) -> str:
    source = corpus / item.get("file", f"{item['id']}.png")
    if source.suffix == ".pdf":
        raise SystemExit("tesseract needs images; give real files as png")
    done = subprocess.run(["tesseract", str(source), "stdout", "-l", lang], capture_output=True, text=True)
    if done.returncode:
        raise SystemExit(done.stderr.strip())
    return done.stdout


class CliFailed(Exception):
    pass


def agnes_cli(*args: str, tries: int = 3) -> str:
    for attempt in range(1, tries + 1):
        done = subprocess.run(["agnes", *args], capture_output=True, text=True)
        if done.returncode == 0:
            return done.stdout
        if attempt == tries:
            raise CliFailed(f"agnes {' '.join(args[:2])} failed: {(done.stderr or done.stdout).strip()[-400:]}")
        time.sleep(5 * attempt)
    return ""


def engine_instance(corpus: Path, items: list[dict], batch: int) -> dict[str, str]:
    out: dict[str, str] = {}
    for start in range(0, len(items), batch):
        out.update(instance_batch(corpus, items[start : start + batch], start // batch))
    return out


def entry_name(entry: dict) -> str | None:
    return entry.get("filename") or entry.get("name") or entry.get("original_name")


def instance_batch(corpus: Path, items: list[dict], index: int, wait_s: int = 600) -> dict[str, str]:
    created = json.loads(agnes_cli("collections", "create", "--name", f"ocr-eval-{int(time.time())}-{index}", "--json"))
    collection = created["id"]
    names = {}
    for item in items:
        name = item.get("file") or f"{item['id']}.pdf"
        names[name] = item["id"]
    refused: set[str] = set()
    for name in names:
        if not (corpus / name).is_file():
            raise SystemExit(f"scan file not found: {corpus / name}")
        try:
            agnes_cli("collections", "upload", collection, str(corpus / name))
        except CliFailed as exc:
            print(f"{name}: {exc}", file=sys.stderr)
            refused.add(name)
    deadline = time.time() + wait_s
    files: list[dict] = []
    while time.time() < deadline:
        shown = json.loads(agnes_cli("collections", "show", collection, "--limit", "200", "--json"))
        files = shown["files"]
        finished = {entry_name(f) for f in files if f["processing_status"] in FINAL and entry_name(f) in names}
        if finished >= set(names) - refused:
            break
        time.sleep(10)
    out: dict[str, str] = {names[name]: "" for name in refused}
    for entry in sorted(files, key=lambda f: f["processing_status"] != "indexed"):
        item_id = names.get(entry_name(entry))
        if not item_id or entry["processing_status"] not in FINAL or item_id in out:
            continue
        indexed = entry["processing_status"] == "indexed"
        out[item_id] = (
            agnes_cli("collections", "cat", collection, entry.get("file_id") or entry["id"]) if indexed else ""
        )
    unfinished = len(names) - len(out)
    if unfinished:
        print(f"collection {collection}: {unfinished} pages not finished, left without output", file=sys.stderr)
    print(f"collection {collection}: {sum(bool(t) for t in out.values())} of {len(names)} transcribed", file=sys.stderr)
    return out


def paddle_reader(code: str):
    from paddleocr import PaddleOCR

    options = dict(
        use_doc_orientation_classify=False,
        use_doc_unwarping=False,
        use_textline_orientation=False,
        enable_mkldnn=False,
        text_detection_model_name="PP-OCRv5_mobile_det",
        text_det_limit_type="max",
        text_det_limit_side_len=1600,
    )
    try:
        return PaddleOCR(lang=code, **options)
    except Exception as exc:
        print(f"paddleocr: lang {code} unavailable ({type(exc).__name__}), using latin", file=sys.stderr)
        return PaddleOCR(lang="latin", **options)


def run(corpus: Path, engine: str, out: Path, lang: str, match: str, resume: bool, batch: int) -> int:
    manifest = load_manifest(corpus)
    manifest["items"] = [i for i in manifest["items"] if re.search(match, i["id"])]
    out.mkdir(parents=True, exist_ok=True)
    if engine == "instance":
        todo = [i for i in manifest["items"] if not (resume and (out / f"{i['id']}.txt").is_file())]
        for item in todo:
            scan = corpus / (item.get("file") or f"{item['id']}.pdf")
            if not scan.is_file():
                raise SystemExit(f"scan file not found: {scan}")
        results = engine_instance(corpus, todo, batch)
        for item in todo:
            target = out / f"{item['id']}.txt"
            target.unlink(missing_ok=True)
            if item["id"] in results:
                target.write_text(results[item["id"]], encoding="utf-8")
        return 0
    started = time.time()
    readers: dict[str, object] = {}
    cleared = resume
    for item in manifest["items"]:
        if resume and (out / f"{item['id']}.txt").is_file():
            continue
        if engine == "paddleocr":
            code = lang or (item["lang"] if item["lang"] != "?" else "cs")
            if code not in readers:
                readers[code] = paddle_reader(code)
            source = corpus / item.get("file", f"{item['id']}.png")
            text = "\n".join(t for page in readers[code].predict(str(source)) for t in page["rec_texts"])
        else:
            text = engine_tesseract(corpus, item, lang or TESS_LANG.get(item["lang"], "ces+eng"))
        (out / f"{item['id']}.txt").write_text(text, encoding="utf-8")
        if not cleared:
            for other in manifest["items"]:
                if other["id"] != item["id"]:
                    (out / f"{other['id']}.txt").unlink(missing_ok=True)
            cleared = True
    print(f"{engine}: {len(manifest['items'])} pages in {time.time() - started:.0f} s", file=sys.stderr)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Synthetic Czech scan corpus, OCR runner and scorer")
    sub = parser.add_subparsers(dest="cmd", required=True)
    make = sub.add_parser("corpus")
    make.add_argument("--out", type=Path, required=True)
    make.add_argument("--seed", type=int, default=1)
    make.add_argument("--degradations", default=",".join(DEGRADATIONS))
    make.add_argument("--kinds", default=",".join(KINDS))
    make.add_argument("--real", type=Path)
    runner = sub.add_parser("run")
    runner.add_argument("--corpus", type=Path, required=True)
    runner.add_argument("--engine", choices=("tesseract", "instance", "paddleocr"), required=True)
    runner.add_argument("--out", type=Path, required=True)
    runner.add_argument("--lang", default="")
    runner.add_argument("--match", default="")
    runner.add_argument("--resume", action="store_true")
    runner.add_argument("--batch", type=int, default=BATCH)
    scorer = sub.add_parser("score")
    scorer.add_argument("--corpus", type=Path, required=True)
    scorer.add_argument("--hyp", type=Path, required=True)
    scorer.add_argument("--json", type=Path)
    args = parser.parse_args()
    if args.cmd == "run" and not 1 <= args.batch <= 150:
        parser.error("--batch must be between 1 and 150")
    if args.cmd == "corpus":
        manifest = generate(args.out, args.seed, args.degradations.split(","), args.kinds.split(","), args.real)
        print(f"{len(manifest['items'])} pages in {args.out}")
        return 0
    if args.cmd == "run":
        try:
            return run(args.corpus, args.engine, args.out, args.lang, args.match, args.resume, args.batch)
        except CliFailed as exc:
            raise SystemExit(str(exc)) from exc
    return score(args.corpus, args.hyp, args.json)


if __name__ == "__main__":
    raise SystemExit(main())
