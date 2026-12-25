from __future__ import annotations

import difflib
import hashlib
import re
import unicodedata
import urllib.parse
from typing import Dict, List, Optional, Tuple

from .models import Edital

_TRACKING_PARAMS = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "fbclid", "gclid", "mc_cid", "mc_eid", "ref",
}

_STOPWORDS = {
    "de", "da", "do", "das", "dos", "para", "por", "em", "no", "na", "nos", "nas",
    "e", "ou", "com", "sobre", "um", "uma", "os", "as", "o", "a", "of", "the", "and",
    "for", "in", "to", "chamada", "publica", "edital", "programa", "selecao", "no",
    "n", "numero", "apoio", "projetos", "projeto",
}

_CODE_PATTERNS = [
    re.compile(r"\b(HORIZON-[A-Z0-9-]+)\b", re.IGNORECASE),
    re.compile(r"\b(USDA-[A-Z0-9-]+|NSF-\d{2}-\d{3,4}|DE-FOA-\d+)\b", re.IGNORECASE),
    re.compile(r"\b(chamada(?:\s+p[uú]blica|\s+interna)?\s*(?:n[º°o.]*\s*)?(\d{1,3})\s*/\s*(20\d{2}))\b", re.IGNORECASE),
    re.compile(r"\b(edital(?:\s+de\s+chamamento\s+p[uú]blico)?\s*(?:n[º°o.]*\s*)?(\d{1,3})\s*/\s*(20\d{2}))\b", re.IGNORECASE),
    re.compile(r"\b(resolu[çc][ãa]o\s*(?:n[º°o.]*\s*)?(\d{1,3})\s*/\s*(20\d{2}))\b", re.IGNORECASE),
    re.compile(r"\b(FOREST\s+20\d{2})\b", re.IGNORECASE),
    re.compile(r"\b(PROSPERA\s+AMAZ[ÔO]NIA)\b", re.IGNORECASE),
    re.compile(r"\b(DESAFIOS\s+DA\s+AMAZ[ÔO]NIA)\b", re.IGNORECASE),
    re.compile(r"\b(COOPERAMAIS|COOPERA\s+MAIS\s+BRASIL)\b", re.IGNORECASE),
]


def strip_accents(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text or "")
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))


def normalize_text(text: str) -> str:
    clean = strip_accents(text).lower()
    clean = re.sub(r"[^a-z0-9\s]+", " ", clean)
    return re.sub(r"\s+", " ", clean).strip()


def canonicalize_url(url: str) -> str:
    """Normaliza URL removendo parâmetros de rastreamento, fragmentos e barra final."""
    if not url:
        return ""
    parsed = urllib.parse.urlparse(url.strip())
    scheme = parsed.scheme.lower()
    if scheme == "http" and parsed.netloc.lower() not in ("memoria2.cnpq.br",):
        scheme = "https"
    host = parsed.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    path = re.sub(r"/+", "/", parsed.path).rstrip("/")
    query_pairs = urllib.parse.parse_qsl(parsed.query, keep_blank_values=False)
    filtered = [(k, v) for k, v in query_pairs if k.lower() not in _TRACKING_PARAMS]
    filtered.sort()
    query = urllib.parse.urlencode(filtered)
    return urllib.parse.urlunparse((scheme, host, path, "", query, ""))


def extract_call_code(title: str, agency: str = "", url: str = "") -> str:
    """Extrai código normalizado do edital (ex.: cnpq_36_2026, horizon_cl6_2026)."""
    blob = "{} {}".format(title or "", url or "")
    for pat in _CODE_PATTERNS:
        m = pat.search(blob)
        if not m:
            continue
        if m.lastindex and m.lastindex >= 3:
            num = m.group(2).zfill(3)
            year = m.group(3)
            ag_norm = normalize_text(agency).split(" ")[0] if agency else "call"
            # Se for chamada CNPq/MMA/FAPEAM, prefixa com o órgão principal detectado
            blob_low = normalize_text(blob)
            for key in ("fapeam", "cnpq", "finep", "confap", "capes", "embrapii", "mma", "mda", "mapa", "bndes"):
                if key in blob_low:
                    ag_norm = key
                    break
            return "{}_{}_{}".format(ag_norm, num, year)
        token = normalize_text(m.group(1)).replace(" ", "_")
        if token:
            return token[:60]
    return ""


def make_uid(canonical_url: str, call_code: str, title: str) -> str:
    base = canonical_url or call_code or normalize_text(title)
    return hashlib.sha256(base.encode("utf-8")).hexdigest()[:16]


_TRAILING_INSCRICOES_RE = re.compile(r"\s*[—–-]+\s*inscri[cç][oõ]es\b.*$", re.IGNORECASE)


def _strip_title_suffix(title: str) -> str:
    return _TRAILING_INSCRICOES_RE.sub("", title or "").strip()


def title_tokens(title: str) -> set:
    norm = normalize_text(_strip_title_suffix(title))
    return {t for t in norm.split(" ") if len(t) > 2 and t not in _STOPWORDS}


def title_similarity(title_a: str, title_b: str) -> float:
    na = normalize_text(_strip_title_suffix(title_a))
    nb = normalize_text(_strip_title_suffix(title_b))
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    seq = difflib.SequenceMatcher(None, na, nb).ratio()
    ta = title_tokens(title_a)
    tb = title_tokens(title_b)
    jaccard = (len(ta & tb) / float(len(ta | tb))) if (ta and tb) else 0.0
    return max(seq, jaccard * 0.95)


def are_duplicates(a: Edital, b: Edital, title_threshold: float = 0.84) -> bool:
    """Deduplicação em 3 níveis: URL canônica, código oficial normalizado, título similar."""
    # Nível 1: URL canônica exata
    if a.canonical_url and b.canonical_url and a.canonical_url == b.canonical_url:
        return True

    # Nunca fundir Programas Prioritários SUFRAMA distintos (PPBio vs PPI 4.0 vs PPFRH vs PPED vs PPEI)
    pp_tags = ("ppbio", "ppi 4", "pp40", "ppfrh", "pprh", "pped", "ppei")
    ta_low = normalize_text(a.title)
    tb_low = normalize_text(b.title)
    if "programa prioritario" in ta_low and "programa prioritario" in tb_low:
        tags_a = {t for t in pp_tags if t in ta_low}
        tags_b = {t for t in pp_tags if t in tb_low}
        if tags_a and tags_b and not (tags_a & tags_b):
            return False

    # Nível 2: Código normalizado igual (e que seja suficientemente específico)
    if a.call_code and b.call_code and a.call_code == b.call_code:
        # Evita fundir dois editais distintos de fases diferentes se títulos divergem muito
        sim = title_similarity(a.title, b.title)
        if sim >= 0.45 or len(a.call_code) >= 12:
            return True

    # Nível 3: Similaridade alta de título (mesmo que em agências/portais agregadores diferentes)
    sim = title_similarity(a.title, b.title)
    if sim >= title_threshold:
        # Evita colidir dois editais de anos diferentes (ex.: 2025 vs 2026)
        years_a = set(re.findall(r"\b20\d{2}\b", a.title))
        years_b = set(re.findall(r"\b20\d{2}\b", b.title))
        if years_a and years_b and not (years_a & years_b):
            return False
        # Evita colidir editais numerados distintos (ex.: Nº 36/2026 vs Nº 37/2026)
        nums_a = set(re.findall(r"\b\d{1,3}/20\d{2}\b", a.title))
        nums_b = set(re.findall(r"\b\d{1,3}/20\d{2}\b", b.title))
        if nums_a and nums_b and not (nums_a & nums_b):
            return False
        return True

    return False


def _prefer_better_str(current: str, candidate: str) -> str:
    empty_vals = ("", "Não informado", "N/A", "Sem descrição")
    if current in empty_vals and candidate not in empty_vals:
        return candidate
    if candidate in empty_vals:
        return current
    return candidate if len(candidate) > len(current) else current


def merge_editais(primary: Edital, duplicate: Edital) -> Edital:
    """Funde duas entradas duplicadas preservando a informação mais completa."""
    # Fontes combinadas sem repetição
    merged_sources: List[str] = []
    for s in primary.sources + duplicate.sources:
        if s and s not in merged_sources:
            merged_sources.append(s)
    primary.sources = merged_sources

    # URL canônica preferindo portais oficiais em vez de agregadores
    if "atlasdofomento" in primary.canonical_url and "atlasdofomento" not in duplicate.canonical_url:
        primary.canonical_url = duplicate.canonical_url

    primary.call_code = primary.call_code or duplicate.call_code
    generic_titles = {"ver detalhes", "saiba mais", "leia mais", "veja mais", "continue reading"}
    if (primary.title or "").strip().lower() in generic_titles and (duplicate.title or "").strip().lower() not in generic_titles:
        primary.title = duplicate.title
    else:
        primary.title = _prefer_better_str(primary.title, duplicate.title)
    primary.summary = _prefer_better_str(primary.summary, duplicate.summary)
    primary.modality = _prefer_better_str(primary.modality, duplicate.modality)
    primary.pdf_url = primary.pdf_url or duplicate.pdf_url
    primary.notes = _prefer_better_str(primary.notes, duplicate.notes)
    primary.funder_hint = primary.funder_hint or duplicate.funder_hint
    primary.title_pt = _prefer_better_str(primary.title_pt, duplicate.title_pt)
    primary.partnership_info = _prefer_better_str(primary.partnership_info, duplicate.partnership_info)

    # Valores: mantém o maior e flag high_value
    if duplicate.global_value_brl is not None:
        if primary.global_value_brl is None or duplicate.global_value_brl > primary.global_value_brl:
            primary.global_value_brl = duplicate.global_value_brl
    if duplicate.project_value_brl is not None:
        if primary.project_value_brl is None or duplicate.project_value_brl > primary.project_value_brl:
            primary.project_value_brl = duplicate.project_value_brl
    primary.value_text = _prefer_better_str(primary.value_text, duplicate.value_text)
    primary.is_high_value = primary.is_high_value or duplicate.is_high_value
    primary.major_agency = primary.major_agency or duplicate.major_agency
    primary.needs_manual_review = primary.needs_manual_review or duplicate.needs_manual_review

    # Prazo: mantém a data mais recente (prorrogação) se ambas existirem
    if not primary.deadline_iso and duplicate.deadline_iso:
        primary.deadline_iso = duplicate.deadline_iso
        primary.deadline_text = duplicate.deadline_text
    elif primary.deadline_iso and duplicate.deadline_iso and duplicate.deadline_iso > primary.deadline_iso:
        primary.deadline_iso = duplicate.deadline_iso
        primary.deadline_text = duplicate.deadline_text
    primary.is_rolling = primary.is_rolling or duplicate.is_rolling

    # Temas e score
    merged_themes = list(primary.matched_themes)
    for t in duplicate.matched_themes:
        if t not in merged_themes:
            merged_themes.append(t)
    primary.matched_themes = merged_themes
    primary.score = max(primary.score, duplicate.score)

    # Agências combinadas quando agregador encontra FAPEAM+CONFAP
    if duplicate.agency and duplicate.agency not in primary.agency and "atlas" not in duplicate.agency.lower():
        if "atlas" in primary.agency.lower():
            primary.agency = duplicate.agency
        elif len(primary.agency) < 60:
            primary.agency = "{} / {}".format(primary.agency, duplicate.agency)

    return primary


def deduplicate_editais(items: List[Edital], title_threshold: float = 0.84) -> List[Edital]:
    """Deduplica lista de editais em 3 níveis mantendo o registro mais rico."""
    unique: List[Edital] = []
    # Ordena priorizando portais oficiais sobre agregadores e itens com mais texto
    ordered = sorted(
        items,
        key=lambda e: (
            1 if "atlasdofomento" in e.canonical_url else 0,
            -len(e.summary or ""),
            -e.score,
        ),
    )
    for item in ordered:
        matched_idx: Optional[int] = None
        for idx, existing in enumerate(unique):
            if are_duplicates(existing, item, title_threshold=title_threshold):
                matched_idx = idx
                break
        if matched_idx is not None:
            unique[matched_idx] = merge_editais(unique[matched_idx], item)
        else:
            unique.append(item)
    return unique


def content_signature(
    title: str,
    summary: str,
    deadline_iso: Optional[str],
    value_text: str,
    pdf_url: str,
) -> str:
    payload = "|".join([
        normalize_text(title),
        normalize_text(summary)[:500],
        deadline_iso or "",
        normalize_text(value_text),
        canonicalize_url(pdf_url),
    ])
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]
