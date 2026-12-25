from __future__ import annotations

import datetime as dt
import re
from typing import Optional, Tuple

PT_MONTHS = {
    "janeiro": 1, "jan": 1,
    "fevereiro": 2, "fev": 2,
    "março": 3, "marco": 3, "mar": 3,
    "abril": 4, "abr": 4,
    "maio": 5, "mai": 5,
    "junho": 6, "jun": 6,
    "julho": 7, "jul": 7,
    "agosto": 8, "ago": 8,
    "setembro": 9, "set": 9,
    "outubro": 10, "out": 10,
    "novembro": 11, "nov": 11,
    "dezembro": 12, "dez": 12,
}

EN_MONTHS = {
    "january": 1, "jan": 1,
    "february": 2, "feb": 2,
    "march": 3, "mar": 3,
    "april": 4, "apr": 4,
    "may": 5,
    "june": 6, "jun": 6,
    "july": 7, "jul": 7,
    "august": 8, "aug": 8,
    "september": 9, "sep": 9, "sept": 9,
    "october": 10, "oct": 10,
    "november": 11, "nov": 11,
    "december": 12, "dec": 12,
}

_ALL_MONTHS = {}
_ALL_MONTHS.update(PT_MONTHS)
_ALL_MONTHS.update(EN_MONTHS)

_ROLLING_TERMS = (
    "fluxo contínuo", "fluxo continuo", "rolling basis", "open-ended",
    "continuous submission", "submissão contínua", "submissao continua",
    "inscrições contínuas", "demanda contínua",
)

_DATE_TOKEN_PAT = (
    r"(?:\d{4}-\d{2}-\d{2}|\d{1,2}\s*/\s*\d{1,2}\s*/\s*\d{4}|\d{1,2}\s+de\s+[a-zçãé]+\s+de\s+\d{4}|"
    r"[a-z]+\s+\d{1,2},?\s+\d{4}|\d{1,2}\s+[a-z]+\s+\d{4})"
)

_DATE_RANGE_RE = re.compile(
    r"(?:de\s+|from\s+|between\s+)?(" + _DATE_TOKEN_PAT + r")\s*(?:a|à|às|at[ée]|to|until|and|[-–—])\s*(" + _DATE_TOKEN_PAT + r")",
    re.IGNORECASE,
)

_DATE_RANGE_CONTEXT_RE = re.compile(
    r"(?:inscri[çc][õo]es|submiss[ãa]o|submiss[õo]es|prazo|per[íi]odo|abertas?|vig[êe]ncia|applications?|open|submissions?)"
    r"[^\n;]{0,60}?"
    r"(?:de\s+|from\s+|between\s+)?(" + _DATE_TOKEN_PAT + r")\s*(?:a|à|às|at[ée]|to|until|and|[-–—])\s*(" + _DATE_TOKEN_PAT + r")",
    re.IGNORECASE,
)

_DEADLINE_CONTEXT = re.compile(
    r"(?:prazo(?:\s+final)?|submiss[ãa]o|inscri[çc][õo]es|encerramento|at[ée]|deadline|closes?|closing\s+date|due\s+date)"
    r"([^\n;]{0,110})",
    re.IGNORECASE,
)

_ANY_DATE_RE = re.compile(_DATE_TOKEN_PAT, re.IGNORECASE)
_FAR_FUTURE_YEAR_RE = re.compile(r"\b(20(?:3[6-9]|[4-9]\d))\b")

_ISO_RE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})(?=$|\D)")
_DMY_RE = re.compile(r"\b(\d{1,2})\s*/\s*(\d{1,2})\s*/\s*(\d{4})\b")
_MDY_US_HINT = re.compile(r"\b(0?[1-9]|1[0-2])\s*/\s*(0?[1-9]|[12]\d|3[01])\s*/\s*(\d{4})\b")
_PT_TEXT_RE = re.compile(r"\b(\d{1,2})\s+de\s+([a-zçãé]+)\s+de\s+(\d{4})\b", re.IGNORECASE)
_EN_MDY_RE = re.compile(r"\b([a-z]+)\s+(\d{1,2}),?\s+(\d{4})\b", re.IGNORECASE)
_EN_DMY_RE = re.compile(r"\b(\d{1,2})\s+([a-z]+)\s+(\d{4})\b", re.IGNORECASE)


def has_far_future_sentinel(text: str) -> bool:
    """Detecta anos sentinela (ex.: 2076, 2099) usados em editais de fluxo contínuo."""
    if not text:
        return False
    return bool(_FAR_FUTURE_YEAR_RE.search(text))


def _safe_date(year: int, month: int, day: int) -> Optional[dt.date]:
    if not (2000 <= year <= 2035):
        return None
    try:
        return dt.date(year, month, day)
    except ValueError:
        return None


def parse_single_date(raw: str, prefer_mdy: bool = False) -> Optional[str]:
    """Converte string de data (PT-BR, EN ou ISO) para YYYY-MM-DD."""
    if not raw:
        return None
    s = raw.strip()

    m = _ISO_RE.search(s)
    if m:
        d = _safe_date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        return d.isoformat() if d else None

    m = _PT_TEXT_RE.search(s)
    if m:
        month = _ALL_MONTHS.get(m.group(2).lower())
        if month:
            d = _safe_date(int(m.group(3)), month, int(m.group(1)))
            return d.isoformat() if d else None

    m = _EN_MDY_RE.search(s)
    if m:
        month = _ALL_MONTHS.get(m.group(1).lower())
        if month:
            d = _safe_date(int(m.group(3)), month, int(m.group(2)))
            return d.isoformat() if d else None

    m = _EN_DMY_RE.search(s)
    if m:
        month = _ALL_MONTHS.get(m.group(2).lower())
        if month:
            d = _safe_date(int(m.group(3)), month, int(m.group(1)))
            return d.isoformat() if d else None

    if prefer_mdy:
        m = _MDY_US_HINT.search(s)
        if m:
            d = _safe_date(int(m.group(3)), int(m.group(1)), int(m.group(2)))
            return d.isoformat() if d else None

    m = _DMY_RE.search(s)
    if m:
        a, b, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if b > 12 and a <= 12:
            d = _safe_date(y, a, b)
        else:
            d = _safe_date(y, b, a)
        return d.isoformat() if d else None

    return None


def is_rolling_text(text: str) -> bool:
    if not text:
        return False
    low = text.lower()
    return any(term in low for term in _ROLLING_TERMS)


def extract_deadline(
    text: str,
    prefer_mdy: bool = False,
) -> Tuple[Optional[str], str, bool]:
    """Extrai (deadline_iso, deadline_text, is_rolling) de um texto livre."""
    if not text:
        return None, "Não informado", False

    rolling = is_rolling_text(text)

    # 1. Intervalos explícitos (ex.: "Inscrições: 26/11/2026 a 02/03/2027") -> SEMPRE usa a data final!
    range_matches = list(_DATE_RANGE_CONTEXT_RE.finditer(text))
    if not range_matches and len(text) <= 450:
        range_matches = list(_DATE_RANGE_RE.finditer(text))
    if range_matches:
        end_candidates = []
        for rm in range_matches:
            end_raw = rm.group(2).strip()
            end_iso = parse_single_date(end_raw, prefer_mdy=prefer_mdy)
            if end_iso:
                end_candidates.append((end_iso, end_raw))
        if end_candidates:
            today_iso = dt.date.today().isoformat()
            future_ends = [c for c in end_candidates if c[0] >= today_iso]
            chosen_iso, chosen_raw = max(future_ends, key=lambda x: x[0]) if future_ends else end_candidates[-1]
            # Formata ISO cru para DD/MM/YYYY
            disp = format_date_br(chosen_iso) if re.fullmatch(r"\d{4}-\d{2}-\d{2}", chosen_raw) else chosen_raw
            label = ("Fluxo contínuo até " + disp) if rolling else disp
            return chosen_iso, label, rolling

    # 2. Datas após termos de prazo/submissão (janela de até 110 chars; se houver 2+ datas, pega a final)
    ctx_matches = list(_DEADLINE_CONTEXT.finditer(text))
    candidates: list = []
    for m in ctx_matches:
        clause = m.group(1)
        dates_in_clause = []
        for dm in _ANY_DATE_RE.finditer(clause):
            raw_tok = dm.group(0).strip()
            iso = parse_single_date(raw_tok, prefer_mdy=prefer_mdy)
            if iso:
                dates_in_clause.append((iso, raw_tok))
        if dates_in_clause:
            # Se houver mais de uma data na mesma cláusula ("abertura ... a ... encerramento"), prefere a maior/final
            dates_in_clause.sort(key=lambda x: x[0])
            candidates.append(dates_in_clause[-1])

    if candidates:
        # Se houver mais de uma cláusula (ex.: 1ª fase e fase completa), usa a mais próxima futura
        today_iso = dt.date.today().isoformat()
        future = [c for c in candidates if c[0] >= today_iso]
        chosen_iso, chosen_raw = min(future, key=lambda x: x[0]) if future else candidates[-1]
        disp = format_date_br(chosen_iso) if re.fullmatch(r"\d{4}-\d{2}-\d{2}", chosen_raw) else chosen_raw
        label = ("Fluxo contínuo até " + disp) if rolling else disp
        return chosen_iso, label, rolling

    # 3. Fallback: procura qualquer data no texto (se for curto)
    if len(text) <= 220:
        iso = parse_single_date(text, prefer_mdy=prefer_mdy)
        if iso:
            label = ("Fluxo contínuo até " + format_date_br(iso)) if rolling else format_date_br(iso)
            return iso, label, rolling

    # 4. Data sentinela muito distante (ex.: 10/05/2076 no Grants.gov) -> Fluxo contínuo
    if rolling or has_far_future_sentinel(text):
        return None, "Fluxo contínuo", True

    return None, "Não informado", False


def format_date_br(iso_date: Optional[str]) -> str:
    if not iso_date:
        return "Não informado"
    try:
        d = dt.date.fromisoformat(iso_date[:10])
        return d.strftime("%d/%m/%Y")
    except ValueError:
        return iso_date


def days_remaining(
    deadline_iso: Optional[str],
    today: Optional[dt.date] = None,
) -> Optional[int]:
    if not deadline_iso:
        return None
    ref = today or dt.date.today()
    try:
        d = dt.date.fromisoformat(deadline_iso[:10])
    except ValueError:
        return None
    return (d - ref).days


def compute_urgency_badge(
    deadline_iso: Optional[str],
    is_rolling: bool = False,
    urgent_days: int = 15,
    warning_days: int = 30,
    today: Optional[dt.date] = None,
) -> Tuple[Optional[int], str]:
    days = days_remaining(deadline_iso, today=today)
    if days is not None:
        if days < 0:
            return days, "⚫ ENCERRADO"
        if days <= urgent_days:
            return days, "🔴 URGENTE ({}d)".format(days)
        if days <= warning_days:
            return days, "🟡 ATENÇÃO ({}d)".format(days)
        if is_rolling:
            return days, "♾️ FLUXO CONTÍNUO ({}d)".format(days)
        return days, "🟢 ABERTO ({}d)".format(days)
    if is_rolling:
        return None, "♾️ FLUXO CONTÍNUO"
    return None, "🟢 ABERTO"


def now_iso() -> str:
    return dt.datetime.now().replace(microsecond=0).isoformat()
