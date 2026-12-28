from __future__ import annotations

import json
import os
import re
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from .classifier import describe_partnership
from .dates import compute_urgency_badge, parse_single_date
from .http_client import HttpClient, HttpClientError
from .models import (
    ADHERENCE_ALTA,
    ADHERENCE_BAIXA,
    ADHERENCE_MEDIA,
    CATEGORIES,
    ELIGIBILITY_INELEGIVEL,
    ELIGIBILITY_PARCEIRA,
    ELIGIBILITY_PESQUISADOR,
    ELIGIBILITY_PROPONENTE,
    ELIGIBILITY_REVISAO,
    STATUS_ABERTO,
    STATUS_DESCARTADO,
    STATUS_ENCERRADO,
    STATUS_INELEGIVEL,
    Edital,
    RawOpportunity,
    VALID_ELIGIBILITIES,
    clean_summary_text,
)
from .money import DEFAULT_FX_RATES, is_high_value

_ITEM_PROPERTIES: Dict[str, Any] = {
    "eh_edital_aberto": {
        "type": "BOOLEAN",
        "description": "true SOMENTE se for uma chamada/edital/oportunidade de financiamento com inscrições abertas ou previstas. false para notícias, prêmios recebidos, relatórios, resultados, webinars, eventos já realizados, artigos de opinião ou páginas genéricas.",
    },
    "motivo_descarte": {"type": "STRING"},
    "financiador": {"type": "STRING", "description": "Nome curto da agência financiadora principal (ex.: FINEP, CNPq, FAPEAM, Horizon Europe)."},
    "elegibilidade": {
        "type": "STRING",
        "enum": [
            ELIGIBILITY_PROPONENTE,
            ELIGIBILITY_PARCEIRA,
            ELIGIBILITY_PESQUISADOR,
            ELIGIBILITY_REVISAO,
            ELIGIBILITY_INELEGIVEL,
        ],
    },
    "justificativa_elegibilidade": {"type": "STRING"},
    "grau_aderencia": {"type": "STRING", "enum": [ADHERENCE_ALTA, ADHERENCE_MEDIA, ADHERENCE_BAIXA]},
    "categoria": {"type": "STRING", "enum": list(CATEGORIES)},
    "modalidade": {"type": "STRING"},
    "foco_tematico_resumo": {"type": "STRING", "description": "Resumo simples em português (2 a 3 frases) para uma pessoa leiga explicando o que o edital financia, valores e fases principais."},
    "titulo_pt": {"type": "STRING", "description": "Título claro e legível em português. Se o título original estiver em inglês ou outra língua, traduza para o português; se já estiver em português, mantenha-o limpo."},
    "parceria_necessaria": {"type": "STRING", "description": "Resposta curta e direta para leigos dizendo se a Embrapa/pesquisador pode enviar proposta sozinho ou se precisa de parceria externa (ex.: empresa, cooperativa, consórcio internacional, Unidade EMBRAPII, OSC ou empresa da ZFM)."},
    "valor_texto": {"type": "STRING"},
    "valor_global_brl_estimado": {"type": "NUMBER", "nullable": True},
    "valor_projeto_brl_estimado": {"type": "NUMBER", "nullable": True},
    "prazo_final_iso": {"type": "STRING", "nullable": True},
    "prazo_final_texto": {"type": "STRING"},
    "fluxo_continuo": {"type": "BOOLEAN"},
    "observacoes_erratas": {
        "type": "STRING",
        "description": "Deixe VAZIO ('') na maioria dos casos. Preencha SOMENTE se houver Errata/Retificação oficial, prorrogação de prazo ou aviso crítico de 2ª fase. NUNCA escreva frases genéricas sobre FAQ, anexos, termos de compromisso ou 'novo programa listado'.",
    },
    "eh_alto_valor_1m": {"type": "BOOLEAN"},
}

_ITEM_REQUIRED: List[str] = [
    "eh_edital_aberto",
    "financiador",
    "elegibilidade",
    "justificativa_elegibilidade",
    "grau_aderencia",
    "categoria",
    "modalidade",
    "foco_tematico_resumo",
    "titulo_pt",
    "parceria_necessaria",
    "valor_texto",
    "prazo_final_texto",
    "fluxo_continuo",
    "eh_alto_valor_1m",
]

# Schema para análise individual (mantido por compatibilidade)
_GEMINI_RESPONSE_SCHEMA: Dict[str, Any] = {
    "type": "OBJECT",
    "properties": dict(_ITEM_PROPERTIES),
    "required": list(_ITEM_REQUIRED),
}

# Schema para análise em lote (vários editais por chamada -> cobre todos dentro da cota gratuita)
_BATCH_ITEM_SCHEMA: Dict[str, Any] = {
    "type": "OBJECT",
    "properties": dict(_ITEM_PROPERTIES, id={"type": "STRING"}),
    "required": ["id"] + list(_ITEM_REQUIRED),
}
_GEMINI_BATCH_SCHEMA: Dict[str, Any] = {
    "type": "OBJECT",
    "properties": {"itens": {"type": "ARRAY", "items": _BATCH_ITEM_SCHEMA}},
    "required": ["itens"],
}

_DISCOVERY_QUERIES = [
    "Editais e chamadas públicas ABERTOS de pesquisa, inovação e bioeconomia com valor acima de R$ 1 milhão (FINEP, BNDES, Fundo Amazônia, EMBRAPII) elegíveis para ICTs públicas como Embrapa Amazônia Ocidental (Manaus/AM).",
    "Chamadas públicas ABERTAS CNPq, CAPES, MMA, MDA, MAPA e MCTI elegíveis para Embrapa e pesquisadores doutores na Amazônia (incluindo eventos científicos, bolsas PQ/DT e cooperação internacional).",
    "Editais e resoluções ABERTOS da FAPEAM (Amazonas), CONFAP, Iniciativa Amazônia+10 e CAPDA/SUFRAMA (PPBio, PPI, PPFP). NÃO incluir editais exclusivos de FAPERO, FAPESPA, FAPESP ou outras FAPs de fora do Amazonas.",
    "Chamadas internacionais ABERTAS de pesquisa florestal, agroflorestal, biodiversidade, clima e bioeconomia (Horizon Europe, GIZ/IKI, Belmont Forum, BID/IDB, GEF, FAO, Moore Foundation) abertas a parceiros do Brasil.",
]

_SYSTEM_RULES = (
    "Você é um analista sênior de captação de recursos científicos da **Embrapa Amazônia Ocidental (CPAA)**, "
    "sediada em **Manaus/AM** (ICT Pública Federal, Região Norte, Amazônia Ocidental, Amazônia Legal, ZFM/SUFRAMA).\n"
    "Data de referência de hoje: {today}. Câmbio para estimar BRL: EUR={eur}, USD={usd}.\n\n"
    "REGRAS OBRIGATÓRIAS:\n"
    "0. FILTRO DE RUÍDO: muitos itens vêm de sites de notícias/blogs. Marque eh_edital_aberto=false para notícias, "
    "prêmios conquistados, relatórios, resultados finais, webinars, documentários, artigos, páginas genéricas ('Ver detalhes', "
    "'Saiba mais') ou chamadas já encerradas. Só marque true quando houver uma oportunidade de financiamento/apoio à qual "
    "pesquisadores ou a Embrapa possam se candidatar.\n"
    "1. PÚBLICO E PARCERIAS (ATENÇÃO — NÃO DESCARTAR EDITAIS IMPORTANTES!):\n"
    "   a) EMPRESAS / COOPERATIVAS + ICT PARCEIRA (ELEGÍVEL!): chamadas de PD&I ou Subvenção Econômica voltadas a empresas ou cooperativas "
    "(ex.: Finep COOPERAMAIS Brasil Tecnologias – Empresas, Finep Mais Inovação, EMBRAPII, CAPDA/SUFRAMA) em agricultura, agricultura familiar, "
    "bioeconomia, floresta, aquicultura/pesca, alimentos, biomassa/biocarvão, carbono/clima ou biodiversidade SÃO ELEGÍVEIS "
    "(eh_edital_aberto=true, elegibilidade='Elegível - Parceira em Rede', grau_aderencia='Alta' ou 'Média'), porque a Embrapa atua como ICT parceira, "
    "coexecutora ou contratada de P&D! Só descarte programas empresariais quando forem seleção de gestores de fundos financeiros (FIP), crédito bancário puro, "
    "aceleração de startups sem P&D com ICT, ou temas totalmente fora do escopo da Embrapa.\n"
    "   b) PESQUISADORES INDIVIDUAIS / DOUTORES (ELEGÍVEL!): editais voltados a pesquisadores doutores ou cientistas vinculados a ICTs "
    "(ex.: Instituto Serrapilheira — apoio a jovens cientistas, Bolsas de Produtividade PQ/DT do CNPq, Auxílio a Eventos ARC, Cursos CFBBA) "
    "SÃO ELEGÍVEIS (eh_edital_aberto=true, elegibilidade='Elegível - Pesquisador Individual'). Só exclua quando restrito a alunos de graduação/ensino médio.\n"
    "   c) EXCLUIR ('Inelegível' e grau_aderencia='Baixa'): editais de intercâmbio/graduação estudantil, medicina clínica humana/SUS, fármacos humanos, "
    "cibersegurança, defesa militar, reciclagem urbana, fábricas inteligentes, linhas de crédito/empréstimo ou financiamento reembolsável "
    "(ex.: Fundo Clima BNDES, BNDES Crédito, Financiamento Automático, Máquinas e Equipamentos, Desenvolvimento Urbano, Mobilidade/Transporte Coletivo) "
    "— aceite apenas recursos não reembolsáveis, subvenção, bolsas, auxílios ou PD&I cooperativo sem empréstimo — "
    "ou programas domésticos dos EUA que não aceitam instituições estrangeiras.\n"
    "2. RECORTE GEOGRÁFICO (Manaus/AM): 'Inelegível' para editais exclusivos de FAPs de outros estados (FAPERO, FAPESPA, "
    "FAPEAC, FAPESP, FAPERJ etc.) ou chamadas locais de outros estados. Elegíveis: FAPEAM, chamadas nacionais, internacionais "
    "e em rede com adesão FAPEAM/CONFAP/Amazônia+10/SUFRAMA.\n"
    "3. NÃO PERDER EDITAIS ≥ R$ 1.000.000: se o valor global ou por projeto for ≥ R$ 1 milhão (ou equivalente), "
    "eh_alto_valor_1m=true. Na dúvida sobre elegibilidade de um edital aderente ≥ R$ 1M, use 'Revisão Manual' (nunca 'Inelegível').\n"
    "4. Escolha exatamente UMA categoria do schema.\n"
    "5. TEMAS PRIORITÁRIOS DA CPAA: sistemas agroflorestais, fruticultura amazônica (guaraná, cupuaçu, açaí, banana, citros), "
    "piscicultura/aquicultura, dendê, seringueira, mandioca, manejo florestal, bioeconomia/sociobioeconomia, biodiversidade, "
    "recuperação de áreas degradadas, carbono/clima, biotecnologia, sanidade vegetal, biomassa/biocarvão, agricultura familiar e ZFM/CAPDA.\n"
    "6. LINGUAGEM PARA LEIGOS (OBRIGATÓRIO EM PORTUGUÊS):\n"
    "   - titulo_pt: se o título original estiver em inglês (ex.: Horizon Europe, NSF), traduza para um português claro e natural. Se já estiver em português, deixe-o limpo.\n"
    "   - foco_tematico_resumo: 2 a 3 frases simples em português explicando o que o edital financia, citando fases, erratas e prorrogações quando houver (sem jargão técnico).\n"
    "   - parceria_necessaria: responda diretamente 'Precisa de parceria além da Embrapa?' (ex.: 'Não — submissão direta pela Embrapa', "
    "'Sim — exige empresa associada a cooperativa da agricultura familiar (Embrapa entra como ICT parceira)', "
    "'Sim — exige consórcio com universidades/centros estrangeiros', etc.).\n"
    "   - Não invente valores ou prazos: se não constarem no texto, use 'Não informado' e null.\n"
)


class GeminiAnalyzer:
    """Cliente REST gratuito do Gemini (Google AI Studio) com schema estruturado, lotes e controle de taxa."""

    def __init__(
        self,
        http_client: HttpClient,
        settings: Dict[str, Any],
        api_key: Optional[str] = None,
    ) -> None:
        gcfg = settings.get("gemini", {})
        self.http = http_client
        self.settings = settings
        self.api_key = (api_key or os.environ.get("GEMINI_API_KEY", "")).strip()
        self.model = (os.environ.get("GEMINI_MODEL", "") or str(gcfg.get("model", "gemini-3.5-flash-lite"))).strip()
        self.fallback_model = str(gcfg.get("fallback_model", "gemini-flash-lite-latest")).strip()
        self.api_base = str(gcfg.get("api_base", "https://generativelanguage.googleapis.com/v1beta")).rstrip("/")
        self.backend = (os.environ.get("GEMINI_BACKEND", "") or str(gcfg.get("backend", "aistudio"))).strip().lower()
        self.min_delay_seconds = float(gcfg.get("min_delay_seconds", 4.5))
        self.max_retries = int(gcfg.get("max_retries", 3))
        self.temperature = float(gcfg.get("temperature", 0.1))
        self.request_timeout = int(gcfg.get("request_timeout_seconds", 90))
        self._last_call_ts = 0.0
        self._dead_models: set = set()
        self.active_model: str = self.model
        self.last_error: str = ""

    # ------------------------------------------------------------------ infra
    @property
    def available(self) -> bool:
        return bool(self.api_key)

    @property
    def endpoint_mode(self) -> str:
        if not self.api_key:
            return "não configurado"
        if self.backend == "vertex":
            return "Vertex AI Express Mode"
        if self.api_key.startswith("AQ."):
            return "Google AI Studio (chave AQ.)"
        return "Google AI Studio"

    def _build_endpoint_url(self, model_name: str) -> str:
        if self.backend == "vertex":
            return "https://aiplatform.googleapis.com/v1/publishers/google/models/{}:generateContent".format(model_name)
        return "{}/models/{}:generateContent".format(self.api_base, model_name)

    def _model_chain(self) -> List[str]:
        chain: List[str] = []
        for m in (self.active_model, self.model, self.fallback_model, "gemini-flash-lite-latest"):
            if m and m not in chain and m not in self._dead_models:
                chain.append(m)
        return chain

    def _respect_rate_limit(self) -> None:
        elapsed = time.monotonic() - self._last_call_ts
        if elapsed < self.min_delay_seconds:
            time.sleep(self.min_delay_seconds - elapsed)
        self._last_call_ts = time.monotonic()

    def _call_generate_content(self, payload: Dict[str, Any], model_name: str) -> Dict[str, Any]:
        url = self._build_endpoint_url(model_name)
        headers = {"x-goog-api-key": self.api_key, "Content-Type": "application/json"}
        last_err: Optional[Exception] = None
        for attempt in range(self.max_retries + 1):
            self._respect_rate_limit()
            try:
                resp = self.http.post_json(
                    url,
                    payload,
                    headers=headers,
                    verify_ssl=True,
                    timeout_override=self.request_timeout,
                )
                return resp.json()
            except HttpClientError as exc:
                last_err = exc
                msg = str(exc)
                transient = ("HTTP 429" in msg or "HTTP 500" in msg or "HTTP 503" in msg
                             or "RESOURCE_EXHAUSTED" in msg or "timed out" in msg)
                if transient and attempt < self.max_retries:
                    time.sleep(min(40.0, 6.0 * (2 ** attempt)))
                    continue
                raise
        raise HttpClientError("Gemini falhou após tentativas: {}".format(last_err))

    def _generate(self, payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Tenta a cadeia de modelos; modelos inexistentes/descontinuados (404) são descartados."""
        for model_name in self._model_chain():
            try:
                resp = self._call_generate_content(payload, model_name)
                self.active_model = model_name
                self.last_error = ""
                return resp
            except HttpClientError as exc:
                msg = str(exc)
                self.last_error = _short_error(msg)
                if "HTTP 404" in msg or "no longer available" in msg or "not found" in msg.lower():
                    self._dead_models.add(model_name)
                    continue
                if "HTTP 400" in msg and "schema" in msg.lower():
                    continue
                if "HTTP 401" in msg or "HTTP 403" in msg:
                    # Chave inválida/sem permissão: não adianta tentar outros modelos
                    return None
                continue
        return None

    @staticmethod
    def _extract_text(response_json: Dict[str, Any]) -> str:
        candidates = response_json.get("candidates") or []
        if not candidates:
            return ""
        content = candidates[0].get("content") or {}
        parts = content.get("parts") or []
        texts = [str(p.get("text", "")) for p in parts if isinstance(p, dict) and p.get("text") and not p.get("thought")]
        return "\n".join(texts).strip()

    @staticmethod
    def _parse_json(raw_txt: str) -> Optional[Any]:
        if not raw_txt:
            return None
        try:
            return json.loads(raw_txt)
        except json.JSONDecodeError:
            m = re.search(r"[\{\[].*[\}\]]", raw_txt, re.DOTALL)
            if not m:
                return None
            try:
                return json.loads(m.group(0))
            except json.JSONDecodeError:
                return None

    def _rules_header(self) -> str:
        fx = self.settings.get("fx_rates", DEFAULT_FX_RATES)
        return _SYSTEM_RULES.format(
            today=time.strftime("%Y-%m-%d"),
            eur=fx.get("EUR", 6.2),
            usd=fx.get("USD", 5.8),
        )

    # ---------------------------------------------------------------- análise
    def _build_prompt(self, edital: Edital, raw_context: str) -> str:
        return (
            self._rules_header()
            + "\nDADOS DO ITEM:\n"
            + "Título: {}\nAgência/Fonte: {}\nURL: {}\nEscopo preliminar: {}\nTexto/PDF coletado:\n{}\n".format(
                edital.title,
                edital.agency,
                edital.canonical_url,
                edital.scope,
                (raw_context or edital.summary)[:9000],
            )
        )

    def _build_batch_prompt(self, batch: List[Tuple[Edital, str]], max_ctx_chars: int) -> str:
        blocks = []
        for idx, (e, ctx) in enumerate(batch):
            blocks.append(
                "### ITEM id=\"{id}\"\nTítulo: {t}\nAgência/Fonte: {a}\nURL: {u}\nEscopo preliminar: {s}\n"
                "Texto/PDF coletado:\n{c}\n".format(
                    id=idx,
                    t=e.title,
                    a=e.agency,
                    u=e.canonical_url,
                    s=e.scope,
                    c=(ctx or e.summary or "")[:max_ctx_chars],
                )
            )
        return (
            self._rules_header()
            + "\nAnalise CADA item abaixo de forma independente e devolva um objeto por item no array 'itens', "
            "usando exatamente o mesmo id.\n\n"
            + "\n".join(blocks)
        )

    def _apply_result(self, edital: Edital, parsed: Dict[str, Any]) -> Edital:
        threshold = float(self.settings.get("high_value_threshold_brl", 1_000_000.0))
        urgent_days = int(self.settings.get("urgent_days", 15))
        warning_days = int(self.settings.get("warning_days", 30))

        elig = str(parsed.get("elegibilidade", edital.eligibility))
        if elig in VALID_ELIGIBILITIES:
            edital.eligibility = elig
        edital.eligibility_reason = str(parsed.get("justificativa_elegibilidade", edital.eligibility_reason))[:400]

        adh = str(parsed.get("grau_aderencia", edital.adherence))
        if adh in (ADHERENCE_ALTA, ADHERENCE_MEDIA, ADHERENCE_BAIXA):
            edital.adherence = adh

        cat = str(parsed.get("categoria", edital.category))
        if cat in CATEGORIES:
            edital.category = cat

        fin = str(parsed.get("financiador") or "").strip()
        if fin and (not edital.agency or "atlas" in edital.agency.lower() or len(edital.agency) < 3):
            edital.agency = fin[:120]
        if fin:
            edital.notes = edital.notes  # mantém notas; financiador vai para agency apenas se genérica
            edital.funder_hint = fin[:80]

        if parsed.get("modalidade"):
            edital.modality = str(parsed["modalidade"])[:220]
        if parsed.get("foco_tematico_resumo"):
            edital.summary = clean_summary_text(str(parsed["foco_tematico_resumo"]), max_chars=700)
        if parsed.get("titulo_pt"):
            edital.title_pt = str(parsed["titulo_pt"]).strip()[:300]
        if parsed.get("parceria_necessaria"):
            edital.partnership_info = str(parsed["parceria_necessaria"]).strip()[:320]
        else:
            edital.partnership_info = edital.partnership_info or describe_partnership(
                eligibility=edital.eligibility,
                text_low=(edital.title + " " + edital.summary).lower(),
                agency_low=(edital.agency or "").lower(),
                scope=edital.scope,
                is_suframa_pp="programa prioritário capda/suframa" in edital.title.lower(),
            )
        if parsed.get("valor_texto") and str(parsed["valor_texto"]).strip().lower() not in ("não informado", "nao informado", ""):
            edital.value_text = str(parsed["valor_texto"])[:220]

        g_val = parsed.get("valor_global_brl_estimado")
        p_val = parsed.get("valor_projeto_brl_estimado")
        if isinstance(g_val, (int, float)) and g_val > 0:
            edital.global_value_brl = float(g_val)
        if isinstance(p_val, (int, float)) and p_val > 0:
            edital.project_value_brl = float(p_val)

        if bool(parsed.get("eh_alto_valor_1m")) or is_high_value(edital.best_value_brl, threshold):
            edital.is_high_value = True

        iso_str = parsed.get("prazo_final_iso")
        dl_txt_raw = str(parsed.get("prazo_final_texto") or "").strip()
        is_vague_year = bool(re.fullmatch(r"20\d{2}", dl_txt_raw))
        if iso_str and not (is_vague_year and edital.deadline_iso):
            norm_iso = parse_single_date(str(iso_str))
            if norm_iso and not (norm_iso.endswith("-12-31") and edital.deadline_iso and not edital.deadline_iso.endswith("-12-31")):
                edital.deadline_iso = norm_iso
        if dl_txt_raw and dl_txt_raw.lower() not in ("não informado", "nao informado") and not (is_vague_year and edital.deadline_iso):
            edital.deadline_text = dl_txt_raw[:160]
        if isinstance(parsed.get("fluxo_continuo"), bool):
            edital.is_rolling = parsed["fluxo_continuo"] or edital.is_rolling

        edital.notes = clean_errata_note(str(parsed.get("observacoes_erratas") or ""))

        days, badge = compute_urgency_badge(
            edital.deadline_iso,
            is_rolling=edital.is_rolling,
            urgent_days=urgent_days,
            warning_days=warning_days,
        )
        edital.days_remaining = days
        edital.urgency_badge = badge

        is_suframa_pp = "programa prioritário capda/suframa" in edital.title.lower()
        is_call = parsed.get("eh_edital_aberto")
        if is_suframa_pp:
            edital.status = STATUS_ABERTO
            edital.is_rolling = True
            edital.is_high_value = True
            edital.exclusion_reason = ""
            if edital.adherence == ADHERENCE_BAIXA:
                edital.adherence = ADHERENCE_MEDIA
            if "ppbio" in edital.title.lower() or "ppfrh" in edital.title.lower():
                edital.adherence = ADHERENCE_ALTA
        elif is_call is False:
            edital.status = STATUS_DESCARTADO
            edital.exclusion_reason = "Não é edital/chamada aberta (Gemini): {}".format(
                str(parsed.get("motivo_descarte") or "notícia, resultado ou página informativa")
            )[:300]
        elif edital.eligibility == ELIGIBILITY_INELEGIVEL:
            edital.status = STATUS_INELEGIVEL
            edital.exclusion_reason = str(parsed.get("motivo_descarte") or edital.eligibility_reason)[:300]
        elif edital.adherence == ADHERENCE_BAIXA:
            edital.status = STATUS_DESCARTADO
            edital.exclusion_reason = "Baixa aderência temática à Embrapa Amazônia Ocidental (Gemini)"
        elif days is not None and days < 0:
            edital.status = STATUS_ENCERRADO
        else:
            edital.status = STATUS_ABERTO

        # Revisão manual após IA: apenas alto valor aderente com elegibilidade incerta
        if edital.status == STATUS_ABERTO:
            edital.needs_manual_review = bool(
                edital.is_high_value
                and edital.eligibility == ELIGIBILITY_REVISAO
                and edital.adherence in (ADHERENCE_ALTA, ADHERENCE_MEDIA)
            )
        else:
            edital.needs_manual_review = False

        edital.analyzed_by = "regras+gemini"
        edital.analyzed_hash = edital.content_hash
        return edital

    def analyze_edital(self, edital: Edital, raw_context: str = "") -> Tuple[Edital, bool]:
        """Enriquece UM edital (compatibilidade). Para volume, prefira analyze_batch."""
        if not self.available:
            return edital, False
        payload = {
            "contents": [{"role": "user", "parts": [{"text": self._build_prompt(edital, raw_context)}]}],
            "generationConfig": {
                "temperature": self.temperature,
                "responseMimeType": "application/json",
                "responseSchema": _GEMINI_RESPONSE_SCHEMA,
            },
        }
        resp = self._generate(payload)
        if not resp:
            return edital, False
        parsed = self._parse_json(self._extract_text(resp))
        if isinstance(parsed, dict) and "itens" in parsed and isinstance(parsed["itens"], list) and parsed["itens"]:
            parsed = parsed["itens"][0]
        if not isinstance(parsed, dict):
            self.last_error = "Resposta do Gemini sem JSON válido."
            return edital, False
        return self._apply_result(edital, parsed), True

    def analyze_batch(
        self,
        batch: List[Tuple[Edital, str]],
        max_ctx_chars: int = 3500,
    ) -> List[Tuple[Edital, bool]]:
        """Analisa vários editais em uma única chamada (economiza cota gratuita)."""
        if not self.available or not batch:
            return [(e, False) for e, _ in batch]
        payload = {
            "contents": [{"role": "user", "parts": [{"text": self._build_batch_prompt(batch, max_ctx_chars)}]}],
            "generationConfig": {
                "temperature": self.temperature,
                "responseMimeType": "application/json",
                "responseSchema": _GEMINI_BATCH_SCHEMA,
            },
        }
        resp = self._generate(payload)
        if not resp:
            return [(e, False) for e, _ in batch]
        parsed = self._parse_json(self._extract_text(resp))
        items: List[Any] = []
        if isinstance(parsed, dict):
            items = parsed.get("itens") or []
        elif isinstance(parsed, list):
            items = parsed
        by_id: Dict[str, Dict[str, Any]] = {}
        for obj in items:
            if isinstance(obj, dict) and "id" in obj:
                by_id[str(obj["id"]).strip().strip('"')] = obj

        results: List[Tuple[Edital, bool]] = []
        for idx, (e, _ctx) in enumerate(batch):
            obj = by_id.get(str(idx))
            if obj is None:
                results.append((e, False))
            else:
                results.append((self._apply_result(e, obj), True))
        if not by_id:
            self.last_error = "Resposta do Gemini sem itens válidos."
        return results

    # -------------------------------------------------------------- descoberta
    def run_grounded_discovery(
        self,
        max_queries: int = 4,
        verify_urls: bool = True,
        progress: Optional[Callable[[str], None]] = None,
    ) -> List[RawOpportunity]:
        """Descoberta complementar opcional via Google Search Grounding do Gemini."""
        if not self.available:
            return []
        today_str = time.strftime("%d/%m/%Y")
        discovered: List[RawOpportunity] = []
        seen_urls = set()

        for q_idx, query in enumerate(_DISCOVERY_QUERIES[:max_queries], start=1):
            if progress:
                progress("   - Busca {}/{}...".format(q_idx, min(max_queries, len(_DISCOVERY_QUERIES))))
            prompt = (
                "Data de hoje: {}. Liste chamadas públicas e editais REAIS e VIGENTES com base na busca na web para:\n{}\n\n"
                "Responda SOMENTE com um array JSON válido (sem markdown), onde cada objeto tenha as chaves: "
                "title, agency, url, scope (nacional|internacional|regional_am), description, value_text, deadline_text."
            ).format(today_str, query)
            payload = {
                "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                "tools": [{"googleSearch": {}}],
                "generationConfig": {"temperature": 0.1},
            }
            resp = self._generate(payload)
            if not resp:
                continue
            entries = self._parse_json(self._extract_text(resp))
            if not isinstance(entries, list):
                continue
            for rec in entries:
                if not isinstance(rec, dict):
                    continue
                url = str(rec.get("url") or "").strip()
                title = str(rec.get("title") or "").strip()
                if not url or not title or url in seen_urls:
                    continue
                if verify_urls and not self.http.check_url_alive(url):
                    continue
                seen_urls.add(url)
                discovered.append(
                    RawOpportunity(
                        title=title[:320],
                        url=url,
                        source_id="gemini_discovery",
                        source_name="Gemini Discovery (URL verificada)",
                        agency=str(rec.get("agency") or "Agência identificada via busca").strip(),
                        scope=str(rec.get("scope") or "nacional").strip().lower(),
                        description=str(rec.get("description") or "")[:900],
                        raw_text="{} {} {}".format(title, rec.get("description", ""), rec.get("value_text", "")),
                        deadline_text=str(rec.get("deadline_text") or "Não informado"),
                        value_text=str(rec.get("value_text") or "Não informado"),
                        major_agency=True,
                        extra_meta={"require_call_signal": False},
                    )
                )
        return discovered


_REAL_ERRATA_RE = re.compile(
    r"(errata|retifica[çc][ãa]o|retificad|prorroga[çc][ãa]o|prorrogad|reaber|adiad|suspens|"
    r"1[ªa]\s*fase|2[ªa]\s*fase|fase\s*[12]|propostas\s+completas|cronograma\s+alterado|"
    r"altera[çc][ãa]o\s+(?:no|nos|de)\s+crit[ée]rio)",
    re.IGNORECASE,
)

_FILLER_NOTE_RE = re.compile(
    r"^\s*(?:faq\b|anexo\b|termo de compromisso|novo programa listado|iniciativa listada|"
    r"p[áa]gina indicando|inscri[çc][õo]es j[áa] est[ãa]o abertas|oportunidade do programa|"
    r"sem erratas|nenhuma|n[ãa]o informado|n/a)",
    re.IGNORECASE,
)


def clean_errata_note(raw_note: str) -> str:
    """Mantém somente avisos úteis de errata/retificação, prorrogação ou fases; descarta frases genéricas."""
    obs = (raw_note or "").strip()
    if not obs or len(obs) < 10:
        return ""
    if _FILLER_NOTE_RE.search(obs):
        return ""
    if not _REAL_ERRATA_RE.search(obs):
        return ""
    return obs[:360]


def _short_error(msg: str) -> str:
    m = re.search(r'"message"\s*:\s*"([^"]+)"', msg)
    if m:
        head = msg.split(":", 1)[0]
        return "{}: {}".format(head, m.group(1))[:300]
    return msg[:300]
