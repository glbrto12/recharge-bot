import re
from dataclasses import dataclass

@dataclass
class ParsedOrangeCash:
    amount: float
    payer_name: str
    transaction_id: str
    language: str

def _clean_name(name: str) -> str:
    name = (name or "").strip()
    name = re.sub(r"\s+", " ", name)
    return name.strip(" ،,.")

def parse_orange_cash_sms(text: str) -> ParsedOrangeCash | None:
    if not text:
        return None

    # English example:
    # You received money transfer with amount EGP 300.00 from Mohamed A Saleh
    # Your new balance is EGP 305.22. Transaction ID: 25000198142480.
    en = re.search(
        r"You\s+received\s+money\s+transfer\s+with\s+amount\s+EGP\s+"
        r"(?P<amount>\d+(?:\.\d{1,2})?)\s+from\s+"
        r"(?P<name>.+?)\s+Your\s+new\s+balance\s+is\s+EGP\s+"
        r"\d+(?:\.\d{1,2})?\.\s*Transaction\s+ID:\s*"
        r"(?P<tx>\d+)",
        text,
        flags=re.IGNORECASE | re.DOTALL
    )
    if en:
        return ParsedOrangeCash(
            amount=float(en.group("amount")),
            payer_name=_clean_name(en.group("name")),
            transaction_id=en.group("tx"),
            language="en",
        )

    # Arabic example:
    # تم استلام عملية تحويل أموال بمبلغ 300.00 جنيه من Mohamed S Ibrahim Bendary،
    # رصيدك الحالي 1162.80 جنيه. رقم المعاملة 25000144590829
    ar = re.search(
        r"تم\s+استلام\s+عملية\s+تحويل\s+أموال\s+بمبلغ\s+"
        r"(?P<amount>\d+(?:\.\d{1,2})?)\s+جنيه\s+من\s+"
        r"(?P<name>.+?)[،,]\s*رصيدك\s+الحالي\s+"
        r"\d+(?:\.\d{1,2})?\s+جنيه\.\s*رقم\s+المعاملة\s+"
        r"(?P<tx>\d+)",
        text,
        flags=re.DOTALL
    )
    if ar:
        return ParsedOrangeCash(
            amount=float(ar.group("amount")),
            payer_name=_clean_name(ar.group("name")),
            transaction_id=ar.group("tx"),
            language="ar",
        )

    return None
