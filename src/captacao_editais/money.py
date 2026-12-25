from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

DEFAULT_FX_RATES: Dict[str, float] = {
    "BRL": 1.0,
    "EUR": 6.20,
    "USD": 5.80,
    "GBP": 7.35,
    "CHF": 6.55,
}

_CURRENCY_MAP = {
    "r$": "BRL",
    "brl": "BRL",
    "reais": "BRL",
    "real": "BRL",
    "€": "EUR",
    "eur": "EUR",
    "euro": "EUR",
    "euros": "EUR",
    "us$": "USD",
    "u$": "USD",
    "usd": "USD",
    "$": "USD",
    "dólar": "USD",
    "dólares": "USD",
    "dolar": "USD",
    "dolares": "USD",
    "dollar": "USD",
    "dollars": "USD",
    "£": "GBP",
    "gbp": "GBP",
    "chf": "CHF",
}

_MONEY_REGEX = re.compile(
    r"(?P<currency>R\$|US\$|U\$|BRL|EUR|USD|GBP|CHF|€|£|\$)\s*"
    r"(?P<num>\d{1,3}(?:[.,]\d{3})*(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?)"
    r"(?:\s*(?:a|até|-|–|to)\s*(?:R\$|US\$|BRL|EUR|USD|€|\$)?\s*"
    r"(?P<num2>\d{1,3}(?:[.,]\d{3})*(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?))?"
    r"(?:\s*(?P<scale>bilh[õo]es|bilh[ãa]o|billion|bn|milh[õo]es|milh[ãa]o|million|mi|mil|thousand|k|m)\b)?",
    re.IGNORECASE,
)

# Também captura casos como "40 milhões de euros" ou "15 milhões de reais"
_SUFFIX_CURRENCY_REGEX = re.compile(
    r"\b(?P<num>\d+(?:[.,]\d{1,2})?)\s*"
    r"(?P<scale>bilh[õo]es|bilh[ãa]o|billion|milh[õo]es|milh[ãa]o|million|mil)\s+"
    r"(?:de\s+)?(?P<currency>reais|euros|dólares|dolares|dollars)\b",
    re.IGNORECASE,
)


@dataclass
class ExtractedMoney:
    raw_matches: List[str]
    currency: str
    global_value_brl: Optional[float]
    project_value_brl: Optional[float]
    max_value_brl: Optional[float]
    display_text: str


def _parse_number(raw: str, has_scale: bool) -> Optional[float]:
    s = raw.strip()
    if not s:
        return None
    if "." in s and "," in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        parts = s.split(",")
        if len(parts[-1]) == 3 and not has_scale:
            s = "".join(parts)
        else:
            s = s.replace(",", ".")
    elif "." in s:
        parts = s.split(".")
        if len(parts[-1]) == 3 and not has_scale and len(parts[0]) <= 3:
            s = "".join(parts)
        elif len(parts) > 2:
            s = "".join(parts)
    try:
        return float(s)
    except ValueError:
        return None


def _scale_multiplier(scale: Optional[str]) -> float:
    if not scale:
        return 1.0
    low = scale.lower().strip()
    if low in ("bilhão", "bilhao", "bilhões", "bilhoes", "billion", "bn"):
        return 1_000_000_000.0
    if low in ("milhão", "milhao", "milhões", "milhoes", "million", "mi", "m"):
        return 1_000_000.0
    if low in ("mil", "thousand", "k"):
        return 1_000.0
    return 1.0


def format_brl(value: Optional[float]) -> str:
    if value is None:
        return "Não informado"
    if value >= 1_000_000_000:
        return "R$ {:,.2f} bi".format(value / 1_000_000_000).replace(",", "X").replace(".", ",").replace("X", ".")
    if value >= 1_000_000:
        return "R$ {:,.2f} mi".format(value / 1_000_000).replace(",", "X").replace(".", ",").replace("X", ".")
    return "R$ {:,.2f}".format(value).replace(",", "X").replace(".", ",").replace("X", ".")


def is_high_value(amount_brl: Optional[float], threshold: float = 1_000_000.0) -> bool:
    if amount_brl is None:
        return False
    return amount_brl >= threshold


def _fmt_eur(value: float) -> str:
    if value >= 1_000_000_000:
        return "€ {:.2f} bi".format(value / 1_000_000_000).replace(".", ",")
    if value >= 1_000_000:
        return "€ {:.1f} mi".format(value / 1_000_000).replace(".", ",")
    if value >= 1_000:
        return "€ {:.0f} mil".format(value / 1_000)
    return "€ {:.0f}".format(value)


def parse_eu_budget_overview(
    raw_text: str,
    topic_id: str = "",
    fx_rates: Optional[Dict[str, float]] = None,
) -> Optional[Tuple[str, Optional[float], Optional[float], Optional[str]]]:
    """Converte o JSON bruto 'budgetOverview' do Horizon Europe/EU em texto legível e BRL."""
    if not raw_text or "budgetTopicActionMap" not in raw_text:
        return None
    start = raw_text.find("{")
    end = raw_text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(raw_text[start : end + 1])
    except (json.JSONDecodeError, ValueError):
        return None
    topic_map = data.get("budgetTopicActionMap")
    if not isinstance(topic_map, dict) or not topic_map:
        return None

    all_actions: List[Dict[str, object]] = []
    matched_actions: List[Dict[str, object]] = []
    tid_low = (topic_id or "").strip().lower()
    for entries in topic_map.values():
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            all_actions.append(entry)
            if tid_low and tid_low in str(entry.get("action") or "").lower():
                matched_actions.append(entry)

    selected = matched_actions if matched_actions else all_actions
    if not selected:
        return None

    global_eur = 0.0
    min_contribs: List[float] = []
    max_contribs: List[float] = []
    total_grants = 0
    deadlines: List[str] = []

    for act in selected:
        ymap = act.get("budgetYearMap")
        act_sum = 0.0
        if isinstance(ymap, dict):
            for v in ymap.values():
                try:
                    act_sum += float(str(v).replace(",", ""))
                except (ValueError, TypeError):
                    continue
        try:
            eg = int(act.get("expectedGrants") or 0)
        except (ValueError, TypeError):
            eg = 0
        total_grants += eg

        min_c = act.get("minContribution")
        max_c = act.get("maxContribution")
        try:
            if min_c is not None and float(min_c) > 0:
                min_contribs.append(float(min_c))
        except (ValueError, TypeError):
            pass
        try:
            if max_c is not None and float(max_c) > 0:
                max_contribs.append(float(max_c))
        except (ValueError, TypeError):
            pass

        if act_sum > 0:
            global_eur += act_sum
        elif max_c and eg:
            try:
                global_eur += float(max_c) * eg
            except (ValueError, TypeError):
                pass

        dlist = act.get("deadlineDates")
        if isinstance(dlist, list):
            for d in dlist:
                ds = str(d or "").strip()[:10]
                if re.match(r"^\d{4}-\d{2}-\d{2}$", ds):
                    deadlines.append(ds)

    eur_rate = float((fx_rates or DEFAULT_FX_RATES).get("EUR", 6.20))
    min_eur = min(min_contribs) if min_contribs else None
    max_eur = max(max_contribs) if max_contribs else None

    if global_eur <= 0 and max_eur is not None:
        global_eur = max_eur

    parts: List[str] = []
    if global_eur > 0:
        parts.append("{} globais".format(_fmt_eur(global_eur)))
    if min_eur is not None and max_eur is not None:
        if abs(max_eur - min_eur) >= 1000:
            proj_txt = "{} a {} / projeto".format(_fmt_eur(min_eur), _fmt_eur(max_eur))
        else:
            proj_txt = "{} / projeto".format(_fmt_eur(max_eur))
        if total_grants > 0:
            proj_txt += " — {} {}".format(total_grants, "projeto" if total_grants == 1 else "projetos")
        parts.append("({})".format(proj_txt))
    elif max_eur is not None:
        proj_txt = "até {} / projeto".format(_fmt_eur(max_eur))
        if total_grants > 0:
            proj_txt += " — {} {}".format(total_grants, "projeto" if total_grants == 1 else "projetos")
        parts.append("({})".format(proj_txt))

    display = " ".join(parts) if parts else "Ver orçamento no portal Horizon Europe"
    global_brl = (global_eur * eur_rate) if global_eur > 0 else None
    project_brl = (max_eur * eur_rate) if max_eur is not None else None
    deadline_iso = min(deadlines) if deadlines else None
    return display, global_brl, project_brl, deadline_iso


def extract_money_info(
    text: str,
    fx_rates: Optional[Dict[str, float]] = None,
) -> ExtractedMoney:
    """Extrai valores monetários (BRL, EUR, USD, GBP, CHF) e converte para BRL."""
    if not text:
        return ExtractedMoney([], "BRL", None, None, None, "Não informado")

    rates = fx_rates or DEFAULT_FX_RATES
    if "budgetTopicActionMap" in text:
        eu = parse_eu_budget_overview(text, fx_rates=rates)
        if eu is not None:
            disp, g_brl, p_brl, _dl = eu
            max_v = max([v for v in (g_brl, p_brl) if v is not None], default=None)
            return ExtractedMoney([disp], "EUR", g_brl, p_brl, max_v, disp)

    found: List[Tuple[str, str, float, str]] = []  # (raw, currency, value_brl, context)

    for m in _MONEY_REGEX.finditer(text):
        cur_raw = m.group("currency").lower()
        currency = _CURRENCY_MAP.get(cur_raw, "BRL")
        scale_str = m.group("scale")
        mult = _scale_multiplier(scale_str)
        has_scale = mult > 1.0
        n1 = _parse_number(m.group("num"), has_scale)
        n2 = _parse_number(m.group("num2"), has_scale) if m.group("num2") else None
        if n1 is None:
            continue
        chosen = max(n1, n2) if n2 is not None else n1
        # Evita falsos positivos como "R$ 1" sem escala em referências genéricas
        amount = chosen * mult
        if amount < 500:
            continue
        rate = float(rates.get(currency, 1.0))
        value_brl = amount * rate
        ctx_start = max(0, m.start() - 25)
        ctx_end = min(len(text), m.end() + 35)
        raw_ctx = text[ctx_start:ctx_end].lower()
        # Evita misturar cláusulas separadas por ponto e vírgula
        if ";" in raw_ctx:
            rel_pos = m.end() - ctx_start
            before = raw_ctx[:rel_pos].split(";")[-1]
            after = raw_ctx[rel_pos:].split(";")[0]
            context = before + after
        else:
            context = raw_ctx
        found.append((m.group(0).strip(), currency, value_brl, context))

    for m in _SUFFIX_CURRENCY_REGEX.finditer(text):
        cur_raw = m.group("currency").lower()
        currency = _CURRENCY_MAP.get(cur_raw, "BRL")
        mult = _scale_multiplier(m.group("scale"))
        n1 = _parse_number(m.group("num"), True)
        if n1 is None:
            continue
        amount = n1 * mult
        if amount < 500:
            continue
        rate = float(rates.get(currency, 1.0))
        value_brl = amount * rate
        ctx_start = max(0, m.start() - 25)
        ctx_end = min(len(text), m.end() + 35)
        raw_ctx = text[ctx_start:ctx_end].lower()
        if ";" in raw_ctx:
            rel_pos = m.end() - ctx_start
            before = raw_ctx[:rel_pos].split(";")[-1]
            after = raw_ctx[rel_pos:].split(";")[0]
            context = before + after
        else:
            context = raw_ctx
        found.append((m.group(0).strip(), currency, value_brl, context))

    if not found:
        return ExtractedMoney([], "BRL", None, None, None, "Não informado")

    global_vals: List[float] = []
    project_vals: List[float] = []
    all_vals: List[float] = []
    raw_matches: List[str] = []
    primary_currency = found[0][1]

    global_hints = ("global", "globais", "globals", "total", "orçamento", "budget", "disponibiliza", "disponíveis", "lotes", "overall")
    project_hints = ("por projeto", "per project", "por proposta", "por núcleo", "por nucleo", "teto", "máximo por", "até ")

    for raw, cur, val_brl, ctx in found:
        raw_matches.append(raw)
        all_vals.append(val_brl)
        if any(h in ctx for h in global_hints):
            global_vals.append(val_brl)
            primary_currency = cur
        elif any(h in ctx for h in project_hints):
            project_vals.append(val_brl)

    global_val = max(global_vals) if global_vals else None
    project_val = max(project_vals) if project_vals else None
    max_val = max(all_vals)

    if global_val is None and project_val is None:
        global_val = max_val

    # Constrói resumo legível
    unique_raw: List[str] = []
    for r in raw_matches:
        if r not in unique_raw:
            unique_raw.append(r)
    display_text = "; ".join(unique_raw[:3])
    return ExtractedMoney(
        raw_matches=unique_raw,
        currency=primary_currency,
        global_value_brl=global_val,
        project_value_brl=project_val,
        max_value_brl=max_val,
        display_text=display_text,
    )
