"""Convert a Mercado Pago credit-card PDF statement into ContaPy's CSV format.

The statement's **Movimientos** section lists ``DD/MM`` dates, a description
that may end in an installment label such as ``8 de 9``, and a signed amount.
The opening **Saldo al corte** balance is not a transaction and is skipped.
"""

from __future__ import annotations

import csv
import json
import re
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

COLUMNS = [
    "Fecha",
    "Pago",
    "Número",
    "Beneficiario",
    "Memo",
    "Importe",
    "Categoría",
    "Etiquetas",
    "Status",
]

CSV_EXPORT_COLUMNS = ("TRANSACTION_DATE", "TRANSACTION_AMOUNT")
TAGS_BY_STORE = {"Antillas": "antillas", "Six Contoy": "six"}
PAYMENT = "MercadoPago"

FULL_MONTHS = {
    "enero": 1,
    "febrero": 2,
    "marzo": 3,
    "abril": 4,
    "mayo": 5,
    "junio": 6,
    "julio": 7,
    "agosto": 8,
    "septiembre": 9,
    "setiembre": 9,
    "octubre": 10,
    "noviembre": 11,
    "diciembre": 12,
}

TRANSACTION = re.compile(
    r"^\s*(\d{1,2})/(\d{1,2})\s+(.+?)\s+(-?\s*\$)\s*([\d,]+\.\d{2})\s*$"
)

SHORT_MONTHS = {
    "ene": 1,
    "feb": 2,
    "mar": 3,
    "abr": 4,
    "may": 5,
    "jun": 6,
    "jul": 7,
    "ago": 8,
    "sep": 9,
    "set": 9,
    "oct": 10,
    "nov": 11,
    "dic": 12,
}


def _is_pdf(path: Path) -> bool:
    if path.suffix.lower() == ".pdf":
        return True
    try:
        with path.open("rb") as handle:
            return handle.read(5) == b"%PDF-"
    except OSError:
        return False


def _read_pdf_statement(path: Path) -> str:
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise ValueError(
            "Mercado Pago PDF statements require the pypdf package. "
            "Install it with: python -m pip install pypdf"
        ) from exc
    try:
        reader = PdfReader(str(path))
        text = "\n".join(
            page.extract_text(extraction_mode="layout") or ""
            for page in reader.pages
        )
    except Exception as exc:
        raise ValueError(f"Could not read the PDF statement: {exc}") from exc
    if not text.strip():
        raise ValueError(
            "The Mercado Pago PDF has no readable text. If it is a scanned "
            "image, export a text-based statement first."
        )
    return text


def _statement_year(text: str, path: str | Path) -> tuple[int, int | None]:
    """Return (year, reference month) from the statement header or filename."""
    match = re.search(
        r"Fecha[^\n]*?(\d{1,2})\s+([A-Za-zÁÉÍÓÚáéíóú]+)\s+(20\d{2})",
        text,
    )
    if match:
        month = FULL_MONTHS.get(match.group(2).lower())
        return int(match.group(3)), month
    for source in (Path(path).stem, text):
        years = [int(year) for year in re.findall(r"\b20\d{2}\b", source)]
        if years:
            return max(set(years), key=years.count), None
    return date.today().year, None


def _parse_amount(value: str) -> float | None:
    sign = -1.0 if "-" in value else 1.0
    digits = re.sub(r"[^\d.]", "", value)
    if not digits:
        return None
    try:
        return sign * float(digits)
    except ValueError:
        return None


def _memo(description: str) -> str:
    text = re.sub(r"\s+", " ", description).strip()
    installment = re.search(r"\b(\d{1,2}\s+de\s+\d{1,2})\s*$", text)
    if installment:
        base = text[: installment.start()].strip()
        return f"{base} · {installment.group(1)}"
    return text


def _transactions(
    text: str, year: int, reference_month: int | None
) -> tuple[list[dict[str, str]], int]:
    output: list[dict[str, str]] = []
    skipped = 0
    in_movements = False
    for line in text.splitlines():
        stripped = line.strip()
        if not in_movements:
            if stripped.casefold() == "movimientos":
                in_movements = True
            continue
        if stripped.casefold().startswith("subtotal"):
            break
        match = TRANSACTION.match(line)
        if match is None:
            continue
        day_text, month_text, description = (
            match.group(1),
            match.group(2),
            match.group(3),
        )
        amount_text = f"{match.group(4)} {match.group(5)}"
        if "saldo al corte" in description.casefold():
            continue
        day, month = int(day_text), int(month_text)
        if not 1 <= day <= 31 or not 1 <= month <= 12:
            skipped += 1
            continue
        row_year = year
        if reference_month is not None and month > reference_month:
            row_year -= 1
        amount = _parse_amount(amount_text)
        if amount is None:
            skipped += 1
            continue
        pending = "en proceso" in description.casefold()
        output.append(
            {
                "Fecha": f"{row_year}-{month:02d}-{day:02d}",
                "Pago": "",
                "Número": "",
                "Beneficiario": "",
                "Memo": _memo(description),
                "Importe": f"{amount:.2f}",
                "Categoría": "",
                "Etiquetas": "",
                "Status": "En proceso" if pending else "",
            }
        )
    return output, skipped


def _write_output(output: list[dict[str, str]], dst: str | Path) -> None:
    with Path(dst).open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle, fieldnames=COLUMNS, quoting=csv.QUOTE_MINIMAL
        )
        writer.writeheader()
        writer.writerows(output)


def _clean(value: object) -> str:
    return str(value or "").strip().strip('"')


def _decimal(value: object) -> Decimal:
    text = _clean(value)
    if not text:
        return Decimal("0")
    return Decimal(text)


def _find_activity_list_data(node):
    """Recursively locate the Mercado Pago ``listData`` object."""
    if isinstance(node, dict):
        list_data = node.get("listData")
        if isinstance(list_data, dict) and isinstance(
            list_data.get("groups"), list
        ):
            return list_data
        for value in node.values():
            found = _find_activity_list_data(value)
            if found is not None:
                return found
    elif isinstance(node, list):
        for value in node:
            found = _find_activity_list_data(value)
            if found is not None:
                return found
    return None


def activity_html_items(text: str) -> list[dict]:
    """Extract transaction items from a saved Mercado Pago Actividad page."""
    decoder = json.JSONDecoder()
    for match in re.finditer(
        r"<script\b[^>]*>(.*?)</script>", text, re.S | re.I
    ):
        body = match.group(1)
        if "listData" not in body and "grouperDate" not in body:
            continue
        start = body.find("{")
        while start >= 0:
            try:
                data, _end = decoder.raw_decode(body[start:])
            except (ValueError, json.JSONDecodeError):
                start = body.find("{", start + 1)
                continue
            list_data = _find_activity_list_data(data)
            if list_data is not None:
                items: list[dict] = []
                for group in list_data.get("groups", []):
                    if not isinstance(group, dict):
                        continue
                    for item in group.get("items", []):
                        if isinstance(item, dict):
                            items.append(item)
                return items
            start = body.find("{", start + 1)
    raise ValueError(
        "This does not look like a Mercado Pago Actividad HTML export "
        "(the embedded activity list was not found)."
    )


def is_activity_html(src: str | Path) -> bool:
    """Whether ``src`` is a saved Mercado Pago Actividad HTML page."""
    try:
        raw = Path(src).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    if "listData" not in raw and "grouperDate" not in raw:
        return False
    try:
        activity_html_items(raw)
    except ValueError:
        return False
    return True


def _html_creation_local(item: dict) -> datetime | None:
    raw = str(item.get("creationDate") or "").strip()
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed
    # Mercado Pago's Actividad page groups rows using Mexico local time
    # (the grouperDate times are UTC-6 in the saved page).
    return parsed.astimezone(timezone(timedelta(hours=-6)))


def _html_item_date(item: dict) -> str | None:
    local = _html_creation_local(item)
    day: int | None = None
    month: int | None = None
    grouper = item.get("grouperDate")
    grouper_key = (
        str(grouper.get("key") or "") if isinstance(grouper, dict) else ""
    )
    match = re.search(
        r"(\d{1,2})\s+de\s+([A-Za-zÁÉÍÓÚáéíóú]+)", grouper_key
    )
    if match:
        day = int(match.group(1))
        month = FULL_MONTHS.get(match.group(2).lower())
    if day is None or month is None:
        short = str(item.get("date") or "")
        short_match = re.match(
            r"\s*(\d{1,2})\s*/\s*([A-Za-zÁÉÍÓÚáéíóú]{3})", short
        )
        if short_match:
            day = int(short_match.group(1))
            month = SHORT_MONTHS.get(short_match.group(2).lower()[:3])
    if day is None or month is None:
        return local.date().isoformat() if local is not None else None
    year = local.year if local is not None else date.today().year
    try:
        candidate = date(year, month, day)
    except ValueError:
        return local.date().isoformat() if local is not None else None
    if local is not None and abs((candidate - local.date()).days) > 180:
        year += -1 if candidate > local.date() else 1
        try:
            candidate = date(year, month, day)
        except ValueError:
            return local.date().isoformat()
    return candidate.isoformat()


def _html_item_amount(item: dict) -> Decimal | None:
    amount = item.get("amount")
    if not isinstance(amount, dict):
        return None
    fraction = str(amount.get("fraction") or "").strip()
    cents = str(amount.get("cents") or "").strip()
    if not fraction and not cents:
        return None
    fraction_clean = fraction.replace(",", "").replace(" ", "")
    sign = "-" if fraction_clean.startswith("-") else ""
    if "." in fraction_clean:
        text = fraction_clean
    else:
        digits = re.sub(r"\D", "", fraction_clean) or "0"
        cents_digits = re.sub(r"\D", "", cents)
        if len(cents_digits) < 2:
            cents_digits = cents_digits.ljust(2, "0")
        elif len(cents_digits) > 2:
            cents_digits = cents_digits[:2]
        text = f"{sign}{digits}.{cents_digits or '00'}"
    try:
        value = Decimal(text)
    except InvalidOperation:
        return None
    return -abs(value) if sign == "-" else abs(value)


def _html_item_status(item: dict) -> str:
    status = item.get("status")
    if not isinstance(status, dict):
        return ""
    code = str(status.get("code") or "").strip().casefold()
    text = str(status.get("text") or "").strip().casefold()
    if code in {"rejected", "cancelled", "canceled"} or "rechaz" in text:
        return "Voided"
    if code in {"pending", "in_process", "in_process_payment"} or (
        "proceso" in text or "pending" in text
    ):
        return "En proceso"
    return ""


def _html_item_memo(item: dict) -> str:
    payment = item.get("paymentMethod")
    payment_text = (
        _clean(payment.get("text")) if isinstance(payment, dict) else ""
    )
    parts: list[str] = []
    for value in (
        _clean(item.get("title")),
        _clean(item.get("description")),
        _clean(item.get("additionalInfo")),
        payment_text,
    ):
        if value and value not in parts:
            parts.append(value)
    if not parts:
        fallback = _clean(item.get("id")) or "Mercado Pago"
        parts.append(fallback)
    return " - ".join(parts)


def _html_items_to_rows(
    items: list[dict],
) -> tuple[list[dict[str, str]], int, set[int]]:
    output: list[dict[str, str]] = []
    skipped = 0
    years: set[int] = set()
    for item in items:
        fecha = _html_item_date(item)
        amount = _html_item_amount(item)
        if fecha is None or amount is None:
            skipped += 1
            continue
        years.add(int(fecha[:4]))
        title = _clean(item.get("title")) or _clean(
            item.get("description")
        )
        tag = TAGS_BY_STORE.get(title, "")
        output.append(
            {
                "Fecha": fecha,
                "Pago": PAYMENT,
                "Número": "",
                "Beneficiario": title,
                "Memo": _html_item_memo(item),
                "Importe": f"{amount:.2f}",
                "Categoría": "",
                "Etiquetas": tag,
                "Status": _html_item_status(item),
            }
        )
    return output, skipped, years


def transform_html(
    src: str | Path, dst: str | Path
) -> tuple[int, int, int]:
    """Convert a saved Mercado Pago Actividad HTML page to standard CSV.

    Returns ``(rows_written, rows_skipped, reference_year)``.
    """
    source = Path(src)
    try:
        text = source.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        text = source.read_text(encoding="utf-8", errors="replace")
    items = activity_html_items(text)
    output, skipped, years = _html_items_to_rows(items)
    if not output:
        raise ValueError(
            "No transactions were found in this Mercado Pago Actividad page."
        )
    _write_output(output, dst)
    year = max(years) if years else date.today().year
    return len(output), skipped, year


def is_csv_export(src: str | Path) -> bool:
    """Whether ``src`` looks like the raw Mercado Pago CSV export."""
    try:
        with Path(src).open(newline="", encoding="utf-8-sig") as handle:
            header = next(csv.reader(handle), [])
    except OSError:
        return False
    return all(column in header for column in CSV_EXPORT_COLUMNS)


def transform_csv(
    src: str | Path, dst: str | Path
) -> tuple[int, int, Decimal, Decimal]:
    """Convert a Mercado Pago CSV export into the standard import CSV.

    Each transaction produces an amount row, plus a separate fee row when
    ``FEE_AMOUNT`` is not zero. Returns ``(rows, skipped, net, settlement)``.
    """
    source = Path(src)
    output: list[dict[str, str]] = []
    skipped = 0
    output_total = Decimal("0")
    settled_total = Decimal("0")

    with source.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        headers = reader.fieldnames or []
        missing = [
            column for column in CSV_EXPORT_COLUMNS if column not in headers
        ]
        if missing:
            raise ValueError(
                "This is not a Mercado Pago CSV export (missing "
                + ", ".join(missing)
                + ")."
            )
        for row in reader:
            date_text = _clean(row.get("TRANSACTION_DATE"))[:10]
            source_id = _clean(row.get("SOURCE_ID"))
            sale_detail = _clean(row.get("SALE_DETAIL"))
            poi_id = _clean(row.get("POI_ID"))
            external_ref = _clean(row.get("EXTERNAL_REFERENCE"))
            if (
                not sale_detail
                and _clean(row.get("TRANSACTION_TYPE")) == "PAYOUTS"
            ):
                sale_detail = "Retiro"
            base = [
                part
                for part in (source_id, sale_detail, poi_id, external_ref)
                if part
            ]
            fee_parts = [
                part
                for part in (
                    source_id,
                    "Comisión",
                    sale_detail,
                    poi_id,
                    external_ref,
                )
                if part
            ]
            tag = TAGS_BY_STORE.get(_clean(row.get("STORE_NAME")), "")
            try:
                amount = _decimal(row.get("TRANSACTION_AMOUNT"))
                fee = _decimal(row.get("FEE_AMOUNT"))
                settled = _decimal(row.get("SETTLEMENT_NET_AMOUNT"))
            except (InvalidOperation, ValueError):
                skipped += 1
                continue
            if not date_text or not base:
                skipped += 1
                continue

            output.append(
                {
                    "Fecha": date_text,
                    "Pago": PAYMENT,
                    "Número": "",
                    "Beneficiario": "",
                    "Memo": " - ".join(base),
                    "Importe": f"{amount:.2f}",
                    "Categoría": "",
                    "Etiquetas": tag,
                    "Status": "",
                }
            )
            output_total += amount
            if fee != 0:
                output.append(
                    {
                        "Fecha": date_text,
                        "Pago": PAYMENT,
                        "Número": "",
                        "Beneficiario": "",
                        "Memo": " - ".join(fee_parts),
                        "Importe": f"{fee:.2f}",
                        "Categoría": "",
                        "Etiquetas": tag,
                        "Status": "",
                    }
                )
                output_total += fee
            settled_total += settled

    if not output:
        raise ValueError(
            "No transactions were found in this Mercado Pago CSV export."
        )
    _write_output(output, dst)
    return len(output), skipped, output_total, settled_total


def transform(src: str | Path, dst: str | Path) -> tuple[int, int, int]:
    """Write the Mercado Pago statement at ``src`` as a CSV at ``dst``.

    Returns ``(rows_written, rows_skipped, statement_year)``.
    """
    source = Path(src)
    if not _is_pdf(source):
        raise ValueError("Mercado Pago import expects a PDF statement.")
    text = _read_pdf_statement(source)
    year, reference_month = _statement_year(text, source)
    output, skipped = _transactions(text, year, reference_month)
    if not output:
        raise ValueError(
            "No transactions were found in this Mercado Pago statement."
        )
    _write_output(output, dst)
    return len(output), skipped, year
