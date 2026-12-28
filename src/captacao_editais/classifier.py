from __future__ import annotations

import datetime as dt
import re
from typing import Any, Dict, List, Optional, Tuple

from .dates import compute_urgency_badge, extract_deadline, format_date_br
from .dedup import canonicalize_url, content_signature, extract_call_code, make_uid
from .funders import primary_funder
from .models import (
    ADHERENCE_ALTA,
    ADHERENCE_BAIXA,
    ADHERENCE_MEDIA,
    CATEGORIES,
    DEFAULT_CATEGORY,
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
    clean_summary_text,
)
from .money import DEFAULT_FX_RATES, extract_money_info, is_high_value, parse_eu_budget_overview
from .relevance import detect_non_call


def _match_excluded_state_fap(text_low: str, profile: Dict[str, Any]) -> Optional[str]:
    """Retorna sigla de FAP estadual não-AM se for exclusiva de outro estado."""
    exceptions = [t.lower() for t in profile.get("state_fap_exception_terms", [])]
    if any(exc in text_low for exc in exceptions):
        return None
    for fap in profile.get("excluded_state_faps", []):
        for pat in fap.get("patterns", []):
            if re.search(pat, text_low, re.IGNORECASE):
                return "{} ({})".format(fap.get("acronym", "FAP"), fap.get("state", "??"))
    return None


def _match_student_only(text_low: str, profile: Dict[str, Any]) -> Optional[str]:
    """Detecta editais voltados exclusivamente a alunos/intercâmbio de graduação."""
    overrides = [t.lower() for t in profile.get("researcher_override_terms", [])]
    has_researcher_scope = any(ov in text_low for ov in overrides)
    for term in profile.get("excluded_student_only_terms", []):
        tlow = term.lower()
        if tlow in text_low:
            # Permite exceção apenas se for explicitamente voltado a pesquisadores/ICTs/extensão institucional
            if not has_researcher_scope or "intercâmbio de graduação" in tlow or "intercambio de graduacao" in tlow or "bolsa de graduação" in tlow:
                return term
    return None


def _is_major_agency(agency: str, title: str, profile: Dict[str, Any], source_major: bool) -> bool:
    if source_major:
        return True
    blob = "{} {}".format(agency, title).lower()
    return any(ag.lower() in blob for ag in profile.get("high_value_agencies", []))


def _score_themes(text_low: str, profile: Dict[str, Any]) -> Tuple[int, List[str]]:
    pillars = profile.get("thematic_pillars", {})
    total = 0
    matched: List[str] = []
    for pillar_name, info in pillars.items():
        weight = int(info.get("weight", 5))
        hits = []
        for kw in info.get("keywords", []):
            if kw.lower() in text_low:
                hits.append(kw)
        if hits:
            # Peso base + bônus suave por múltiplos termos encontrados
            total += weight + min(len(hits) - 1, 3) * 3
            matched.extend(hits[:3])
    unique_hits: List[str] = []
    for h in matched:
        if h not in unique_hits:
            unique_hits.append(h)
    return min(total, 100), unique_hits[:10]


def _classify_category(text_low: str, scope: str, agency_low: str) -> str:
    """Classifica nas 7 categorias especializadas para pesquisadores da Embrapa."""
    # 4. Infraestrutura e Grandes Equipamentos
    if any(k in text_low for k in (
        "multiusuário", "multiusuario", "grandes equipamentos", "infraestrutura laboratorial",
        "reforma de laboratório", "reforma de laboratorio", "adequação de laboratório",
        "aquisição de equipamentos", "aquisicao de equipamentos", "equipamento de grande porte",
        "research infrastructure",
    )):
        return CATEGORIES[3]

    # 7. Difusão Científica, Publicação e Propriedade Intelectual
    if any(k in text_low for k in (
        "taxa de publicação", "article processing charge", "apc", "tradução de artigo",
        "propriedade intelectual", "depósito de patente", "deposito de patente", "patentes",
        "registro de software", "popularização da ciência", "popularizacao da ciencia",
        "divulgação científica", "divulgacao cientifica", "museu", "olimpíada", "podcast",
    )):
        return CATEGORIES[6]

    # 5. Formação Avançada, Mobilidade e Eventos Científicos
    if any(k in text_low for k in (
        "promoção de eventos", "promocao de eventos", "organização de eventos",
        "congressos", "simpósios", "simposios", "cursos de curta duração", "cursos de curta duracao",
        "oficinas", "treinamento", "capacitação", "capacitacao", "visita técnica", "visita tecnica",
        "missão técnica", "missao tecnica", "professor visitante", "estágio curto",
        "doutorado-sanduíche", "doutorado sanduiche", "pós-doutorado no exterior",
        "arc", "mobilidade acadêmica", "mobilidade de pesquisadores",
    )):
        # Se for chamada bilateral com cursos de curta duração / bolsas no exterior
        if any(k in text_low for k in ("brasil-frança", "brasil–frança", "brasil-suécia", "brasil-suecia", "bilateral", "cfbba")):
            return CATEGORIES[1]
        return CATEGORIES[4]

    # 6. Bolsas de Produtividade, Atração de Talentos e Pós-Graduação/Extensão
    if any(k in text_low for k in (
        "produtividade em pesquisa", "produtividade em desenvolvimento", "pq-sr",
        "bolsa pq", "bolsas pq", "bolsa dt", "mai/dai", "fixação de doutores",
        "apoio técnico em extensão", "atp-b", "bolsas de pós-graduação", "mestrado e doutorado",
        "pós-doutorado empresarial", "atracao de talentos", "atração de talentos",
    )):
        return CATEGORIES[5]

    # 2. Cooperação Internacional Bilateral e Multilateral
    if (
        scope == "internacional"
        or any(k in text_low for k in (
            "horizon europe", "transnacional", "multilateral", "bilateral",
            "cooperação internacional", "cooperacao internacional", "consórcio transnacional",
            "international climate initiative", "belmont forum", "anr", "cisb",
            "grants.gov", "global europe", "life programme", "eranet", "cofund",
        ))
        or any(k in agency_low for k in ("confap", "comissão europeia", "horizon", "grants.gov", "giz", "iki", "belmont", "bid", "idb", "gef", "fao", "moore"))
    ):
        return CATEGORIES[1]

    # 3. PD&I Cooperativo, Inovação Aberta e Parcerias com Empresas
    if any(k in text_low for k in (
        "subvenção econômica", "subvencao economica", "encomenda tecnológica", "etec",
        "inovação aberta", "inovacao aberta", "hackathon", "ideathon", "desafio de inovação",
        "desafio tecnologico", "desafio tecnológico", "startups", "aceleração", "incubação",
        "tecnova", "centelha", "empresa + ict", "empresas + cooperativas", "unidade embrapii",
        "descarbonização", "capda", "ppbio", "lei de informática", "parceria com empresas",
        "cooperamais", "coopera mais", "prestadora de serviços tecnológicos",
    )) or any(k in agency_low for k in ("finep", "embrapii", "capda", "suframa")):
        return CATEGORIES[2]

    # 1. Fomento à Pesquisa Científica e Tecnológica (Projetos)
    return DEFAULT_CATEGORY


def describe_partnership(
    eligibility: str,
    text_low: str,
    agency_low: str = "",
    scope: str = "nacional",
    is_suframa_pp: bool = False,
) -> str:
    """Resposta direta e legível para leigos: 'Precisa de parceria além da Embrapa?'."""
    if is_suframa_pp or "programa prioritário capda/suframa" in text_low:
        return (
            "Sim — articulação com a coordenadora do programa (IDESAM, Fundação Matias Machline ou CITS) "
            "e empresas incentivadas da Lei de Informática da ZFM."
        )
    if eligibility == ELIGIBILITY_PESQUISADOR:
        if any(k in text_low for k in ("brasil-frança", "brasil–frança", "cfbba", "brasil-suécia", "brasil-suecia", "cisb", "bilateral", "no exterior")):
            return "Sim — submissão por pesquisador(a) doutor(a) da Embrapa em parceria com pesquisador ou instituição estrangeira."
        return "Não — candidatura direta por pesquisador(a) doutor(a) vinculado(a) à Embrapa."

    if eligibility == ELIGIBILITY_PARCEIRA or ("cooperamais" in text_low and "empresa" in text_low):
        if "cooperativa" in text_low and "empresa" in text_low:
            return "Sim — empresa proponente associada a cooperativa da agricultura familiar (a Embrapa entra como ICT parceira ou contratada de P&D)."
        if "embrapii" in agency_low or "unidade embrapii" in text_low:
            return "Sim — via Unidade EMBRAPII credenciada na Embrapa em parceria com empresa(s) do setor produtivo."
        if any(k in text_low for k in ("subvenção", "subvencao")) or ("finep" in agency_low and "empresa" in text_low):
            return "Sim — parceria com empresa proponente (a Embrapa entra como ICT parceira/coexecutora de P&D)."
        if scope == "internacional" or any(k in text_low + " " + agency_low for k in ("horizon", "confap", "belmont", "transnacional", "consórcio", "consorcio")):
            return "Sim — exige consórcio internacional (parceria com universidades ou centros de pesquisa estrangeiros)."
        if any(k in text_low + " " + agency_low for k in ("fundo amazônia", "fundo amazonia", "prospera", "osc", "oscip")):
            return "Sim — rede multi-institucional liderada por fundação de apoio, cooperativa ou OSC (Embrapa atua como ICT parceira)."
        return "Sim — projeto cooperativo em rede interinstitucional (Embrapa atua como ICT parceira/coexecutora)."

    if eligibility == ELIGIBILITY_PROPONENTE:
        if "cooperativa" in text_low:
            return "Sim — Embrapa submete como ICT proponente em parceria com cooperativa(s)."
        if any(k in text_low for k in ("anr", "bilateral", "brasil-frança", "brasil–frança")):
            return "Sim — Embrapa submete pelo lado brasileiro em parceria com equipe estrangeira."
        return "Não — submissão direta pela Embrapa como instituição proponente (ou via fundação de apoio)."

    if scope == "internacional":
        return "Sim — verificar regras de consórcio internacional e elegibilidade de ICTs brasileiras no edital oficial."
    return "Verificar exigência de parceria no edital oficial."


def _determine_eligibility_and_modality(
    text_low: str,
    agency_low: str,
    scope: str,
    category: str,
) -> Tuple[str, str, str]:
    if any(k in text_low for k in ("cooperamais", "coopera mais")) and "empresa" in text_low:
        return (
            ELIGIBILITY_PARCEIRA,
            "Empresas associadas a cooperativas da agricultura familiar, com possibilidade de parceria/contratação de ICTs como a Embrapa.",
            "Subvenção econômica em fluxo contínuo (Empresas + Cooperativas + ICT parceira)",
        )
    if any(k in text_low for k in ("serrapilheira", "jovens cientistas")) and any(k in text_low for k in ("edital", "apoio", "chamada", "milhões", "milhoes")):
        return (
            ELIGIBILITY_PESQUISADOR,
            "Submissão individual por pesquisadores(as) doutores(as) / jovens cientistas com vínculo à Embrapa.",
            "Apoio a projetos de pesquisadores individuais (grants de ciência)",
        )
    if any(k in text_low for k in ("subvenção econômica", "subvencao economica")) and not any(k in text_low for k in ("ict pública obrigatória", "proponente principal obrigatória")):
        return (
            ELIGIBILITY_PARCEIRA,
            "Subvenção econômica para empresas com ICT (Embrapa) como parceira/coexecutora.",
            "Subvenção econômica e P&D cooperativo (Empresa + ICT)",
        )
    if any(k in text_low for k in ("rede", "multi-institucion", "consórcio", "consorcio", "desafios da amazônia", "prospera amazônia")):
        if "horizon" in text_low or "transnacional" in text_low or "bilateral" in text_low:
            return (
                ELIGIBILITY_PROPONENTE,
                "Consórcio internacional com elegibilidade de ICT do Amazonas (verificar diretrizes FAPEAM/CNPq).",
                "Cooperação internacional em P&D&I (consórcio/rede)",
            )
        return (
            ELIGIBILITY_PARCEIRA,
            "Atuação da Embrapa como ICT executora ou parceira estratégica em rede multi-institucional.",
            "P&D e inovação em rede multi-institucional",
        )
    if any(k in text_low for k in ("produtividade em pesquisa", "pq-sr", "bolsa pq", "bolsa dt", "pesquisador doutor", "cursos de curta duração", "promoção de eventos")):
        return (
            ELIGIBILITY_PESQUISADOR,
            "Submissão individual por pesquisador doutor com vínculo formal à Embrapa.",
            "Apoio individual a pesquisador / evento / formação avançada",
        )
    if "unidade embrapii" in text_low or "embrapii" in agency_low:
        return (
            ELIGIBILITY_PARCEIRA,
            "Elegível via aliança com Unidades EMBRAPII credenciadas na Embrapa (ex.: Agroenergia/Instrumentação).",
            "P&D cooperativo e inovação industrial (Unidades EMBRAPII + empresas)",
        )
    if any(k in text_low for k in ("cooperativas da agricultura familiar", "cooperamais")) and "empresas" not in text_low:
        return (
            ELIGIBILITY_PROPONENTE,
            "Embrapa elegível como ICT pública proponente principal em parceria com cooperativas.",
            "P&D, inovação e transferência de tecnologia (ICT + cooperativas)",
        )
    if scope == "internacional":
        return (
            ELIGIBILITY_REVISAO,
            "Chamada internacional: confirmar elegibilidade de ICTs brasileiras e eventual contrapartida FAPEAM/CNPq.",
            "Cooperação internacional / Grant",
        )
    if "fapeam" in agency_low or "capda" in agency_low or "suframa" in agency_low:
        return (
            ELIGIBILITY_PROPONENTE,
            "Aplicável diretamente a ICTs sediadas no Amazonas (Manaus/ZFM).",
            "Fomento regional (AM / Amazônia Ocidental)",
        )
    return (
        ELIGIBILITY_PROPONENTE,
        "Chamada nacional/temática compatível com ICT pública federal de pesquisa.",
        "Fomento a projetos de P&D&I",
    )


def classify_opportunity(
    raw: RawOpportunity,
    profile: Dict[str, Any],
    settings: Dict[str, Any],
    today: Optional[dt.date] = None,
) -> Edital:
    """Classifica deterministicamente uma oportunidade para a Embrapa Amazônia Ocidental."""
    ref_today = today or dt.date.today()
    fx_rates = settings.get("fx_rates", DEFAULT_FX_RATES)
    threshold = float(settings.get("high_value_threshold_brl", 1_000_000.0))
    urgent_days = int(settings.get("urgent_days", 15))
    warning_days = int(settings.get("warning_days", 30))

    canonical = canonicalize_url(raw.url)
    call_code = raw.call_code or extract_call_code(raw.title, raw.agency, raw.url)
    uid = make_uid(canonical, call_code, raw.title)

    combined_text = " ".join([
        raw.title,
        raw.agency,
        raw.description,
        raw.raw_text,
        raw.value_text,
        raw.deadline_text,
    ]).strip()
    text_low = combined_text.lower()
    agency_low = raw.agency.lower()

    # Datas
    deadline_iso = raw.deadline_iso
    deadline_text = raw.deadline_text or "Não informado"
    is_rolling = raw.is_rolling
    if not deadline_iso:
        ext_iso, ext_txt, ext_roll = extract_deadline(combined_text)
        if ext_iso:
            deadline_iso = ext_iso
            deadline_text = ext_txt
        elif ext_txt != "Não informado" and deadline_text == "Não informado":
            deadline_text = ext_txt
        is_rolling = is_rolling or ext_roll
    elif deadline_text in ("", "Não informado"):
        deadline_text = format_date_br(deadline_iso)

    days, urgency_badge = compute_urgency_badge(
        deadline_iso=deadline_iso,
        is_rolling=is_rolling,
        urgent_days=urgent_days,
        warning_days=warning_days,
        today=ref_today,
    )

    # Valores monetários
    money = extract_money_info("{} {}".format(raw.value_text, combined_text), fx_rates=fx_rates)
    major = _is_major_agency(raw.agency, raw.title, profile, raw.major_agency)
    high_val = is_high_value(money.max_value_brl, threshold=threshold)
    if raw.value_text and raw.value_text != "Não informado" and len(raw.value_text) > 5:
        value_display = raw.value_text
    else:
        value_display = money.display_text

    # Regras de exclusão (FAPs de outros estados & graduação/estudantil)
    excluded_fap = _match_excluded_state_fap(text_low, profile)
    excluded_student = _match_student_only(text_low, profile)

    status = STATUS_ABERTO
    exclusion_reason = ""
    needs_manual_review = False

    if raw.status_hint == "encerrado" or (days is not None and days < 0):
        status = STATUS_ENCERRADO

    if excluded_fap:
        status = STATUS_INELEGIVEL
        exclusion_reason = "FAP de outro estado não aplicável a Manaus/AM: {}".format(excluded_fap)
    elif excluded_student:
        status = STATUS_INELEGIVEL
        exclusion_reason = "Voltado exclusivamente a estudantes/graduação: {}".format(excluded_student)

    # Pontuação temática
    score, matched_themes = _score_themes(text_low, profile)
    if major:
        score = min(100, score + 10)
    if high_val:
        score = min(100, score + 15)
    if any(k in text_low for k in ("amazônia", "amazonia", "amazon", "manaus", "fapeam", "amazonas", "zfm", "suframa")):
        score = min(100, score + 15)

    # Filtro determinístico de ruído (notícias, prêmios, relatórios, links genéricos, etc.)
    if status == STATUS_ABERTO:
        non_call_reason = detect_non_call(raw, score)
        if non_call_reason:
            status = STATUS_DESCARTADO
            exclusion_reason = non_call_reason

    # Aderência
    if status in (STATUS_INELEGIVEL, STATUS_DESCARTADO):
        adherence = ADHERENCE_BAIXA
    elif score >= 45:
        adherence = ADHERENCE_ALTA
    elif score >= 20 or major:
        adherence = ADHERENCE_MEDIA
    else:
        adherence = ADHERENCE_BAIXA

    category = _classify_category(text_low, raw.scope, agency_low)
    eligibility, eligibility_reason, modality = _determine_eligibility_and_modality(
        text_low, agency_low, raw.scope, category
    )

    if status == STATUS_INELEGIVEL:
        eligibility = ELIGIBILITY_INELEGIVEL
        eligibility_reason = exclusion_reason
    elif status == STATUS_DESCARTADO:
        eligibility_reason = exclusion_reason

    # Programas Prioritários ativos da SUFRAMA/CAPDA (Lei de Informática da ZFM — fluxo contínuo de alto volume)
    is_suframa_pp = bool(raw.extra_meta.get("suframa_pp_active")) or "programa prioritário capda/suframa" in raw.title.lower()
    if is_suframa_pp and status == STATUS_ABERTO:
        is_rolling = True
        high_val = True
        eligibility = ELIGIBILITY_PROPONENTE
        if "ppbio" in text_low or "ppfrh" in text_low or "pprh" in text_low or "bioeconomia" in text_low:
            adherence = ADHERENCE_ALTA
            score = max(score, 80)
        else:
            adherence = ADHERENCE_MEDIA
            score = max(score, 55)
        days, urgency_badge = compute_urgency_badge(
            deadline_iso=None,
            is_rolling=True,
            urgent_days=urgent_days,
            warning_days=warning_days,
            today=ref_today,
        )
        needs_manual_review = False

    # REGRA ANTI-PERDA (ZERO-LOSS) PARA EDITAIS >= R$ 1 MILHÃO (sem reter itens de baixa aderência/ruído)
    if status == STATUS_ABERTO and not is_suframa_pp:
        if high_val and eligibility == ELIGIBILITY_REVISAO and adherence in (ADHERENCE_ALTA, ADHERENCE_MEDIA):
            needs_manual_review = True
        elif major and money.max_value_brl is None and score >= 15 and raw.source_id not in ("grants_gov", "atlas_do_fomento"):
            needs_manual_review = True

    # Prioridade numérica para ordenação
    priority_rank = score
    if high_val:
        priority_rank += 200
    elif needs_manual_review:
        priority_rank += 100
    if days is not None and 0 <= days <= urgent_days:
        priority_rank += 50
    elif days is not None and 0 <= days <= warning_days:
        priority_rank += 25

    summary = clean_summary_text(raw.description or "", max_chars=550) or "Verificar detalhes completos no link oficial."
    sig = content_signature(raw.title, summary, deadline_iso, value_display, raw.pdf_urls[0] if raw.pdf_urls else "")
    funder = primary_funder(raw.agency, raw.title)
    partnership_info = describe_partnership(
        eligibility=eligibility,
        text_low=text_low,
        agency_low=agency_low,
        scope=raw.scope,
        is_suframa_pp=is_suframa_pp,
    )

    return Edital(
        uid=uid,
        canonical_url=canonical,
        call_code=call_code,
        title=raw.title.strip(),
        agency=raw.agency.strip(),
        sources=[raw.source_name],
        scope=raw.scope,
        category=category,
        modality=modality,
        eligibility=eligibility,
        eligibility_reason=eligibility_reason,
        adherence=adherence,
        score=score,
        matched_themes=matched_themes,
        summary=summary,
        value_text=value_display,
        global_value_brl=money.global_value_brl,
        project_value_brl=money.project_value_brl,
        currency=money.currency,
        is_high_value=high_val,
        needs_manual_review=needs_manual_review,
        major_agency=major,
        deadline_text=deadline_text,
        deadline_iso=deadline_iso,
        is_rolling=is_rolling,
        days_remaining=days,
        urgency_badge=urgency_badge,
        status=status,
        exclusion_reason=exclusion_reason,
        pdf_url=raw.pdf_urls[0] if raw.pdf_urls else "",
        content_hash=sig,
        analyzed_by="regras",
        priority_rank=priority_rank,
        funder_hint=funder,
        partnership_info=partnership_info,
    )


def _infer_source_id(edital: Edital) -> str:
    joined = " ".join(edital.sources + [edital.agency, edital.canonical_url]).lower()
    if "grants.gov" in joined:
        return "grants_gov"
    if "eu funding" in joined or "ec.europa.eu" in joined or "horizon" in joined:
        return "eu_funding_tenders"
    if "atlas" in joined:
        return "atlas_do_fomento"
    if "idesam" in joined:
        return "idesam_ppbio"
    if "belmont" in joined:
        return "belmont_forum"
    if "serrapilheira" in joined:
        return "serrapilheira"
    if "fapeam" in joined:
        return "fapeam_editais"
    return "stored"


def reclassify_existing_edital(
    edital: Edital,
    profile: Dict[str, Any],
    settings: Dict[str, Any],
    today: Optional[dt.date] = None,
) -> Edital:
    """Reaplica filtro de ruído, financiador e regras de revisão sem perder histórico/UID."""
    # Sanitiza JSON bruto 'budgetOverview' do Horizon Europe/EU já salvo no banco
    if edital.value_text and "budgetTopicActionMap" in edital.value_text:
        eu = parse_eu_budget_overview(
            edital.value_text,
            topic_id=edital.call_code,
            fx_rates=settings.get("fx_rates", DEFAULT_FX_RATES),
        )
        if eu is not None:
            disp, g_brl, p_brl, eu_dl = eu
            edital.value_text = disp
            if g_brl is not None:
                edital.global_value_brl = g_brl
            if p_brl is not None:
                edital.project_value_brl = p_brl
            if not edital.deadline_iso and eu_dl:
                edital.deadline_iso = eu_dl

    source_id = _infer_source_id(edital)
    is_pp = "programa prioritário capda/suframa" in edital.title.lower()
    raw = RawOpportunity(
        title=edital.title,
        url=edital.canonical_url,
        source_id=source_id,
        source_name=edital.sources[0] if edital.sources else edital.agency,
        agency=edital.agency,
        scope=edital.scope,
        description=edital.summary,
        raw_text="{} {} {}".format(edital.title, edital.summary, edital.value_text),
        call_code=edital.call_code,
        deadline_text=edital.deadline_text,
        deadline_iso=edital.deadline_iso,
        value_text=edital.value_text,
        pdf_urls=[edital.pdf_url] if edital.pdf_url else [],
        major_agency=edital.major_agency,
        is_rolling=edital.is_rolling,
        status_hint="encerrado" if edital.status == STATUS_ENCERRADO else "aberto",
        extra_meta={
            "require_call_signal": source_id in ("idesam_ppbio", "belmont_forum", "serrapilheira"),
            "suframa_pp_active": is_pp,
        },
    )
    fresh = classify_opportunity(raw, profile, settings, today=today)
    edital.funder_hint = edital.funder_hint or fresh.funder_hint
    edital.partnership_info = edital.partnership_info or fresh.partnership_info
    edital.score = fresh.score
    edital.matched_themes = fresh.matched_themes or edital.matched_themes
    edital.priority_rank = fresh.priority_rank
    edital.days_remaining = fresh.days_remaining
    edital.urgency_badge = fresh.urgency_badge

    # Nunca ressuscita itens que o Gemini já confirmou como descartados/inelegíveis
    gemini_discarded = (
        edital.analyzed_by == "regras+gemini"
        and edital.status in (STATUS_DESCARTADO, STATUS_INELEGIVEL)
    )
    if gemini_discarded and not is_pp:
        edital.needs_manual_review = False
        return edital

    edital.adherence = fresh.adherence
    edital.status = fresh.status
    edital.exclusion_reason = fresh.exclusion_reason
    edital.needs_manual_review = fresh.needs_manual_review
    if edital.status == STATUS_INELEGIVEL:
        edital.eligibility = ELIGIBILITY_INELEGIVEL
        edital.eligibility_reason = fresh.exclusion_reason
    elif edital.status == STATUS_DESCARTADO:
        edital.eligibility_reason = fresh.exclusion_reason
    return edital
