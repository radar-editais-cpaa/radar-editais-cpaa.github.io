from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional

_SENTENCE_END_RE = re.compile(r"[.!?](?=\s|$)")
_SENTENCE_END_SPACE_RE = re.compile(r"[.!?](?=\s)")
_ABBREV_TAIL_RE = re.compile(r"(?:\b(?:n[º°o]|nr|dr|dra|sr|sra|prof|art|inc|ex|etc|tel|vol|p[áa]g|[a-z]))\.$", re.IGNORECASE)


def _last_sentence_end(text: str, min_idx: int, require_following_space: bool = False) -> int:
    pat = _SENTENCE_END_SPACE_RE if require_following_space else _SENTENCE_END_RE
    last = -1
    for m in pat.finditer(text):
        idx = m.start()
        if idx < min_idx:
            continue
        prefix = text[: idx + 1]
        if _ABBREV_TAIL_RE.search(prefix):
            continue
        last = idx
    return last


def clean_summary_text(text: str, max_chars: int = 550) -> str:
    """Limpa e encurta resumos sem cortar palavras ou frases ao meio."""
    s = re.sub(r"\s+", " ", str(text or "")).strip()
    if not s:
        return ""
    s = re.sub(r"\(\s+", "(", s)
    s = re.sub(r"\s+([,.;:!?)])", r"\1", s)

    if len(s) > max_chars:
        min_sent = max(100, int(max_chars * 0.45))
        idx = _last_sentence_end(s[: max_chars + 1], min_idx=min_sent, require_following_space=False)
        if idx != -1:
            return s[: idx + 1].strip()

        min_semi = max(100, int(max_chars * 0.55))
        semi = s[:max_chars].rfind(";")
        if semi >= min_semi:
            return s[:semi].rstrip(" ,;:-–—(/") + "…"

        cut = s[: max_chars - 1].rfind(" ")
        if cut < 80:
            cut = max_chars - 1
        return s[:cut].rstrip(" ,;:-–—(/") + "…"

    if len(s) > 120 and s[-1] not in ".!?…)\"'”":
        min_sent = max(100, int(len(s) * 0.45))
        idx = _last_sentence_end(s, min_idx=min_sent, require_following_space=True)
        if idx != -1:
            return s[: idx + 1].strip()

        semi = s.rfind(";")
        if semi >= int(len(s) * 0.55):
            return s[:semi].rstrip(" ,;:-–—(/") + "…"

        cut = s.rfind(" ")
        if cut > 80:
            return s[:cut].rstrip(" ,;:-–—(/") + "…"

    return s

CATEGORIES: List[str] = [
    "1. Fomento à Pesquisa Científica e Tecnológica (Projetos)",
    "2. Cooperação Internacional Bilateral e Multilateral",
    "3. PD&I Cooperativo, Inovação Aberta e Parcerias com Empresas",
    "4. Infraestrutura de Pesquisa e Grandes Equipamentos",
    "5. Formação Avançada, Mobilidade de Pesquisadores e Eventos Científicos",
    "6. Bolsas de Produtividade, Atração de Talentos e Pós-Graduação/Extensão",
    "7. Difusão Científica, Publicação e Propriedade Intelectual",
]

CATEGORY_SHORT_LABELS: Dict[str, str] = {
    CATEGORIES[0]: "Pesquisa & Projetos",
    CATEGORIES[1]: "Cooperação Internacional",
    CATEGORIES[2]: "PD&I & Inovação Aberta",
    CATEGORIES[3]: "Infraestrutura & Equipamentos",
    CATEGORIES[4]: "Mobilidade & Eventos",
    CATEGORIES[5]: "Bolsas PQ/DT & Extensão",
    CATEGORIES[6]: "Difusão, Publicação & PI",
}

DEFAULT_CATEGORY = CATEGORIES[0]

ELIGIBILITY_PROPONENTE = "Elegível - Proponente Principal"
ELIGIBILITY_PARCEIRA = "Elegível - Parceira em Rede"
ELIGIBILITY_PESQUISADOR = "Elegível - Pesquisador Individual"
ELIGIBILITY_REVISAO = "Revisão Manual"
ELIGIBILITY_INELEGIVEL = "Inelegível"

VALID_ELIGIBILITIES = {
    ELIGIBILITY_PROPONENTE,
    ELIGIBILITY_PARCEIRA,
    ELIGIBILITY_PESQUISADOR,
    ELIGIBILITY_REVISAO,
    ELIGIBILITY_INELEGIVEL,
}

STATUS_ABERTO = "aberto"
STATUS_ENCERRADO = "encerrado"
STATUS_INELEGIVEL = "inelegivel"
STATUS_DESCARTADO = "descartado"  # não é edital (notícia, relatório, resultado) ou baixa aderência

ADHERENCE_ALTA = "Alta"
ADHERENCE_MEDIA = "Média"
ADHERENCE_BAIXA = "Baixa"


@dataclass
class SourceConfig:
    id: str
    name: str
    agency: str
    type: str
    tier: str
    scope: str
    url: str
    enabled: bool = True
    major_agency: bool = False
    verify_ssl: bool = True
    extra: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "SourceConfig":
        known = {
            "id", "name", "agency", "type", "tier", "scope", "url",
            "enabled", "major_agency", "verify_ssl",
        }
        extra = {k: v for k, v in data.items() if k not in known}
        return cls(
            id=str(data["id"]),
            name=str(data["name"]),
            agency=str(data.get("agency", data["name"])),
            type=str(data.get("type", "html_list")),
            tier=str(data.get("tier", "nacional")),
            scope=str(data.get("scope", "nacional")),
            url=str(data["url"]),
            enabled=bool(data.get("enabled", True)),
            major_agency=bool(data.get("major_agency", False)),
            verify_ssl=bool(data.get("verify_ssl", True)),
            extra=extra,
        )


@dataclass
class RawOpportunity:
    title: str
    url: str
    source_id: str
    source_name: str
    agency: str
    scope: str
    description: str = ""
    raw_text: str = ""
    call_code: str = ""
    deadline_text: str = ""
    deadline_iso: Optional[str] = None
    value_text: str = ""
    pdf_urls: List[str] = field(default_factory=list)
    major_agency: bool = False
    is_rolling: bool = False
    status_hint: str = "aberto"
    published_at: Optional[str] = None
    extra_meta: Dict[str, Any] = field(default_factory=dict)


@dataclass
class Edital:
    uid: str
    canonical_url: str
    call_code: str
    title: str
    agency: str
    sources: List[str] = field(default_factory=list)
    scope: str = "nacional"
    category: str = DEFAULT_CATEGORY
    modality: str = ""
    eligibility: str = ELIGIBILITY_REVISAO
    eligibility_reason: str = ""
    adherence: str = ADHERENCE_MEDIA
    score: int = 0
    matched_themes: List[str] = field(default_factory=list)
    summary: str = ""
    value_text: str = "Não informado"
    global_value_brl: Optional[float] = None
    project_value_brl: Optional[float] = None
    currency: str = "BRL"
    is_high_value: bool = False
    needs_manual_review: bool = False
    major_agency: bool = False
    deadline_text: str = "Não informado"
    deadline_iso: Optional[str] = None
    is_rolling: bool = False
    days_remaining: Optional[int] = None
    urgency_badge: str = "🟢 ABERTO"
    status: str = "aberto"  # aberto | encerrado | inelegivel | descartado
    exclusion_reason: str = ""
    notes: str = ""
    pdf_url: str = ""
    content_hash: str = ""
    analyzed_by: str = "regras"  # regras | gemini | regras+gemini
    analyzed_hash: str = ""
    first_seen_at: str = ""
    last_seen_at: str = ""
    previous_deadline_iso: Optional[str] = None
    change_type: str = "NOVO"  # NOVO | PRORROGADO | ATUALIZADO | ATIVO | ENCERRADO
    priority_rank: int = 0
    funder_hint: str = ""  # financiador identificado pelo Gemini
    title_pt: str = ""  # título traduzido/limpo em português
    partnership_info: str = ""  # resposta direta: precisa de parceria além da Embrapa?

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @property
    def best_value_brl(self) -> Optional[float]:
        values = [v for v in (self.global_value_brl, self.project_value_brl) if v is not None]
        return max(values) if values else None

    @property
    def priority_badge(self) -> str:
        if self.is_high_value:
            return "🚨 PRIORIDADE ≥ R$ 1M"
        if self.needs_manual_review:
            return "⚠️ REVISAR VALOR/ELEGIB."
        return "Padrão"


@dataclass
class SourceHealth:
    source_id: str
    source_name: str
    status: str  # ok | empty | error | skipped
    items_found: int = 0
    error_message: str = ""
    duration_ms: int = 0
    checked_at: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class RunStats:
    run_id: str
    started_at: str
    finished_at: str = ""
    mode: str = "live"
    sources_total: int = 0
    sources_ok: int = 0
    sources_error: int = 0
    raw_items_collected: int = 0
    deduped_items: int = 0
    new_items: int = 0
    extended_items: int = 0
    updated_items: int = 0
    expired_items: int = 0
    excluded_items: int = 0
    open_items: int = 0
    high_value_open: int = 0
    manual_review_items: int = 0
    gemini_analyzed: int = 0
    gemini_errors: int = 0
    sheets_synced: bool = False
    notes: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)
