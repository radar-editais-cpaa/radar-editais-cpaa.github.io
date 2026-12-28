from __future__ import annotations

import re
from typing import Optional

from .models import RawOpportunity

"""Filtro determinístico de ruído e aderência: separa editais reais e aderentes à Embrapa Amazônia Ocidental.

Itens descartados NÃO são apagados: vão para a aba/painel "Descartados (Auditoria)" com o motivo.
"""

# Textos de link genéricos que nunca são títulos de edital
_GENERIC_LINK_RE = re.compile(
    r"^\s*(ver detalhes|veja mais|ver mais|leia mais|saiba mais|continue reading|read more|learn more|"
    r"clique aqui|acesse|acessar|compartilhe|mais informa[çc][õo]es|download|baixar|abrir|link|"
    r"click here|iki strategy 2030|strategy 2030)\b",
    re.IGNORECASE,
)

# Sinais fortes de que o item é uma oportunidade de financiamento
_CALL_SIGNAL_RE = re.compile(
    r"(edita(l|is)\b|chamada|chamamento|call for|calls for|open call|\bcall\b|funding opportunit|"
    r"grant program|grants program|request for (applications|proposals)|\brfa\b|\brfp\b|\bnofo\b|"
    r"inscri[çc][õo]es|submiss[ãa]o|submeter|prazo|deadline|sele[çc][ãa]o p[úu]blica|"
    r"programa de apoio|programa priorit[áa]rio|candidatura|propostas|collaborative research action|"
    r"\bcra\b|subven[çc][ãa]o|oportunidade de financiamento|apply now|applications? (are )?(open|due))",
    re.IGNORECASE,
)

# Padrões típicos de notícias, relatórios e conteúdo institucional
_NEWS_RE = re.compile(
    r"(conquista(m|r)?\b|premiad[oa]s?\b|premia\b|vence(m|dores?)?\b|homenage|celebra|comemora|"
    r"\breúne\b|\breune\b|apresenta resultados|retrata|document[áa]rio|podcast|webinar|entrevista|"
    r"\bartigo\b|opini[ãa]o|reportagem|\bespecial\b|relat[óo]rio anual|annual report|discussion paper|"
    r"\bannounces?\b|\bawarded\b|award winners|new report|now available|learning center|demo day|"
    r"\bexpo\b|mutir[ãa]o|folha de s|gazeta|estad[ãa]o|\bg1\b|hip[óo]teses|considera[çc][õo]es|"
    r"encontros|cadastra\b|alcan[çc]am|fecha o ano|resultado (final|preliminar|parcial)|homologa|"
    r"industry day|request for information|\brfi\b|sources sought|vozes do|lan[çc]amento do livro|"
    r"\bposse\b|nomea[çc][ãa]o|cargos? de diretor|concurso p[úu]blico|processo seletivo simplificado)",
    re.IGNORECASE,
)

# Temas sem aderência direta com a Embrapa Amazônia Ocidental (clínica humana/SUS, fármacos, ciber, defesa etc.)
_OUT_OF_DOMAIN_RE = re.compile(
    r"(cl[íi]nica estrat[ée]gica para o sus|pesquisa n[ãa]o cl[íi]nica e cl[íi]nica|"
    r"\bmonoclonal antibod|\badverse drug reactions\b|point-of-care diagnostics|"
    r"disabilities through the life course|\bhuman exposome\b|innovative antimicrobials|"
    r"insumo farmac[êe]utico|\boncologia\b|medicamentos humanos|ensaio cl[íi]nico|"
    r"national cyber hubs|workforce of the future|\bbuild to scale\b|"
    r"erdc broad agency|national infrastructure investments|\bsmart factory\b|"
    r"cooperativas de reciclagem|health adaptation to climate change|"
    r"chemical industry action plan|solar radiation modification|"
    r"click here for more information|\biki strategy 2030\b|fip bioeconomia e sustentabilidade|"
    r"economia circular\s*[-–]\s*petr[óo]leo|hidrog[êe]nio de baixa emiss[ãa]o|"
    r"centros? de compet[êe]ncia embrapii.{0,30}intelig[êe]ncia artificial)",
    re.IGNORECASE,
)

# Temas estritamente bloqueados mesmo se houver palavra genérica de clima/ambiente
_HARD_BLOCK_RE = re.compile(
    r"(cl[íi]nica estrat[ée]gica para o sus|pesquisa n[ãa]o cl[íi]nica e cl[íi]nica|"
    r"basic funding alliance em sa[úu]de|voltados [àa] [áa]rea da sa[úu]de|"
    r"terapias com rna mensageiro|enfrentamento ao feminic[íi]dio|"
    r"desinforma[çc][ãa]o digital,\s*regula[çc][ãa]o|"
    r"national cyber hubs|\bmonoclonal antibod|\badverse drug reactions\b|"
    r"point-of-care diagnostics|disabilities through the life course|"
    r"workforce of the future|\bsmart factory\b|cooperativas de reciclagem|"
    r"click here for more information|\biki strategy 2030\b|"
    r"^\s*(?:anexo\s+[ivxlcdm\d]+\b|retifica[çc][ãa]o\s+n|errata\s+n|formul[áa]rio\s+de\s+proposta|"
    r"modelo\s+estruturado|termo\s+de\s+compromisso))",
    re.IGNORECASE,
)

_AGRO_OVERRIDE_RE = re.compile(
    r"(agro|florest|forest|amaz[ôo]n|bioeconom|biodivers|aquicult|piscicult|pesca|"
    r"uma s[óo] sa[úu]de|one health|agricultura familiar|\bsolo\b|\bsoil\b|carbono|ppbio|ppfrh)",
    re.IGNORECASE,
)

# Programas domésticos dos EUA que não aceitam instituições estrangeiras
_US_DOMESTIC_RE = re.compile(
    r"\b(tribal|tribes?|school lunch|national school|great lakes|veterans?|alzheimer|clinical trial|"
    r"rural utilities|dairy business|head start|medicare|medicaid|opioid|homeless|k-12|"
    r"minority[- ]serving|hbcu|hispanic[- ]serving|cybersecurity|cyberinfrastructure|"
    r"solomon islands|state agencies|u\.s\. territories|workforce development|"
    r"family health|biomedical)\b",
    re.IGNORECASE,
)

# Programas para startups/empresas privadas (não aplicáveis a pesquisadores da Embrapa)
_STARTUP_RE = re.compile(
    r"\b(startups?|acelera[çc][ãa]o|aceleradora|ventures?|founders|activate|incuba[çc][ãa]o de empresas|"
    r"cr[ée]dito|financiamento reembols[áa]vel|cpsi)\b",
    re.IGNORECASE,
)

# Chamada/contratação local de outro estado: "(Teresina/PI)" ou "(São Paulo/SP)"
_LOCAL_UF_RE = re.compile(r"\(([^()/]{2,40})/([A-Z]{2})\)")

_MAJOR_KEYWORDS_RE = re.compile(
    r"\b(finep|bndes|fundo amaz|embrapii|emprapii|cnpq|capes|fapeam|confap|mma|mda|mapa|mcti|suframa|capda|"
    r"ppbio|ppfrh|ppi\s*4\.0|horizon|giz|iki|gef|fao|bid|idb|belmont|serrapilheira|amaz[oô]nia\+10)\b",
    re.IGNORECASE,
)


_NON_REIMBURSABLE_ALLOW_RE = re.compile(
    r"(n[ãa]o\s+reembols[áa]vel|subven[çc][ãa]o\s+econ[ôo]mica|fundo\s+perdido|"
    r"bolsas?\s+de\s+pesquisa|aux[íi]lio\s+[àa]\s+pesquisa)",
    re.IGNORECASE,
)

_REIMBURSABLE_CREDIT_RE = re.compile(
    r"(financiamento\s+reembols[áa]vel|linha\s+de\s+cr[ée]dito|opera[çc][ãa]o\s+de\s+cr[ée]dito|"
    r"empr[ée]stimo|cr[ée]dito\s+rural|cr[ée]dito\s+para\s+infraestrutura|"
    r"bndes\s*[-–—]\s*cr[ée]dito|fundo\s+clima\s+autom[áa]tico|"
    r"fundo\s+clima\s*[-–—]\s*(?:ind[úu]stria|m[áa]quinas|servi[çc]os|transi[çc][ãa]o|florestas|log[íi]stica)|"
    r"/financiamento/produto/fundo-clima|financiamento\s+de\s+m[áa]quinas\s+e\s+equipamentos|"
    r"financiamento\s+autom[áa]tico|financiamento\s+de\s+investimento|financiamento\s+de\s+infraestrutura|"
    r"desenvolvimento\s+urbano\s+resiliente|transporte\s+coletivo\s+e\s+mobilidade\s+verdes?)",
    re.IGNORECASE,
)


def is_reimbursable_credit_text(
    title: str,
    description: str = "",
    url: str = "",
    modality: str = "",
) -> bool:
    """Detecta linhas de crédito/empréstimo reembolsáveis (não editais de fomento)."""
    blob = "{} {} {} {}".format(title or "", description or "", url or "", modality or "")
    if not _REIMBURSABLE_CREDIT_RE.search(blob):
        return False
    return not bool(_NON_REIMBURSABLE_ALLOW_RE.search(blob))


def detect_non_call(raw: RawOpportunity, theme_score: int) -> Optional[str]:
    """Retorna o motivo do descarte se o item NÃO parecer um edital relevante à CPAA; senão None."""
    title = (raw.title or "").strip()
    blob = "{} {} {}".format(title, raw.description or "", raw.value_text or "")
    source = (raw.source_id or "").lower()

    if len(title) < 12 or _GENERIC_LINK_RE.match(title):
        return "Link genérico de navegação (não é edital)"

    # Programas Prioritários ativos da SUFRAMA/CAPDA sempre passam
    if raw.extra_meta.get("suframa_pp_active") or "programa prioritário capda/suframa" in title.lower():
        return None

    # Bloqueio temático absoluto (clínica humana/SUS, ciber, fábricas, anexos, links genéricos)
    if _HARD_BLOCK_RE.search(title) or _HARD_BLOCK_RE.search(raw.description or ""):
        return "Fora do escopo temático da Embrapa Amazônia Ocidental (clínica/SUS, fármacos, ciber, anexo ou área não aderente)"

    if is_reimbursable_credit_text(title, raw.description or "", raw.url or ""):
        return "Linha de crédito/financiamento reembolsável (empréstimo — não é edital de fomento para pesquisadores)"

    if _OUT_OF_DOMAIN_RE.search(title) and not _AGRO_OVERRIDE_RE.search(title):
        return "Fora do escopo temático da Embrapa Amazônia Ocidental"

    # Fontes estruturadas de oportunidades (APIs oficiais)
    if source == "grants_gov":
        if _US_DOMESTIC_RE.search(blob):
            return "Programa doméstico dos EUA (não aceita instituições estrangeiras)"
        if _NEWS_RE.search(title):
            return "Aviso/evento informativo, não é chamada de financiamento"
        if theme_score < 10:
            return "Baixa aderência temática à Embrapa Amazônia Ocidental"
        return None
    if source == "eu_funding_tenders":
        if theme_score < 12:
            return "Baixa aderência temática à Embrapa Amazônia Ocidental"
        return None

    has_call_signal = bool(_CALL_SIGNAL_RE.search(blob))
    has_news_signal = bool(_NEWS_RE.search(title))
    major_kw = bool(_MAJOR_KEYWORDS_RE.search("{} {}".format(title, raw.agency)))

    if has_news_signal and not _CALL_SIGNAL_RE.search(title):
        return "Notícia/conteúdo institucional (não é edital)"

    if raw.extra_meta.get("require_call_signal") and not has_call_signal:
        return "Página de notícias/blog sem indício de chamada aberta"

    m_uf = _LOCAL_UF_RE.search(title)
    if m_uf and m_uf.group(2) != "AM":
        return "Chamada/contratação local de outro estado ({}/{})".format(m_uf.group(1).strip(), m_uf.group(2))

    if source == "atlas_do_fomento" or "atlas" in (raw.source_name or "").lower():
        if _STARTUP_RE.search(blob) and not major_kw:
            return "Programa para startups/empresas privadas (não aplicável a pesquisadores)"
        if not major_kw and theme_score < 12:
            return "Baixa aderência temática à Embrapa Amazônia Ocidental"

    return None
