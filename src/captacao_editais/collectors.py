from __future__ import annotations

import html as html_lib
import json
import re
import urllib.parse
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .dates import extract_deadline, format_date_br, is_rolling_text, parse_single_date
from .http_client import HttpClient, HttpClientError
from .models import RawOpportunity, SourceConfig, clean_summary_text
from .money import parse_eu_budget_overview

_STRIP_TAGS_RE = re.compile(r"<[^>]+>")
_WHITESPACE_RE = re.compile(r"\s+")

_NAV_NOISE_WORDS = {
    "home", "início", "inicio", "contato", "sobre", "quem somos", "transparência",
    "transparencia", "política de privacidade", "politica de privacidade",
    "acessibilidade", "mapa do site", "login", "entrar", "ouvidoria",
    "imprensa", "notícias", "noticias", "saiba mais", "leia mais", "ver mais",
    "clique aqui", "voltar", "próximo", "proximo", "anterior", "buscar", "pesquisar",
    "english", "español", "espanol", "português", "portugues", "facebook", "instagram",
    "youtube", "twitter", "linkedin", "acesso à informação", "acesso a informacao",
}

_PDF_EXT_RE = re.compile(r"\.pdf(?:\?|$)|/@@download/file", re.IGNORECASE)
_CALL_POSITIVE_RE = re.compile(
    r"(chamada|edital|chamamento|resolu[çc][ãa]o|sele[çc][ãa]o|fomento|subven[çc][ãa]o|"
    r"apoio|programa|bolsa|produtividade|call\b|grant|funding|proposal|opportunity|"
    r"desafios|prospera|horizon|forest|cooperamais|ppbio|capda|pr[ée]-proposta)",
    re.IGNORECASE,
)


def strip_html(raw: str) -> str:
    if not raw:
        return ""
    cleaned = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", raw, flags=re.IGNORECASE | re.DOTALL)
    cleaned = _STRIP_TAGS_RE.sub(" ", cleaned)
    cleaned = html_lib.unescape(cleaned)
    return _WHITESPACE_RE.sub(" ", cleaned).strip()


class _AnchorExtractor(HTMLParser):
    """Extrai links <a> com texto e contexto completo do bloco pai (puro stdlib)."""

    def __init__(self) -> None:
        super().__init__()
        self.links: List[Dict[str, str]] = []
        self._in_a = False
        self._in_skip = 0
        self._href = ""
        self._buf: List[str] = []
        self._block_buf: List[str] = []
        self._block_link_indices: List[int] = []
        self._in_block = 0
        self._card_depths: List[int] = []

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        low = tag.lower()
        if low in ("script", "style", "noscript", "nav", "footer"):
            self._in_skip += 1
            return
        attr_dict = dict(attrs)
        cls_low = (attr_dict.get("class") or "").lower()
        is_card_div = low == "div" and any(
            tok in cls_low.split() for tok in ("item", "card", "card-edital", "edital", "chamada", "entry", "post")
        )
        if low in ("tr", "li", "article", "div", "section"):
            self._in_block += 1
            if low in ("tr", "li", "article") or is_card_div:
                # Fecha qualquer bloco pendente antes de iniciar o novo card (evita vazar datas do edital anterior)
                if self._block_link_indices:
                    full_ctx = _WHITESPACE_RE.sub(" ", html_lib.unescape("".join(self._block_buf))).strip()[:600]
                    for idx in self._block_link_indices:
                        self.links[idx]["context"] = full_ctx
                self._block_buf = []
                self._block_link_indices = []
                self._card_depths.append(self._in_block)
        if low == "a" and self._in_skip == 0:
            href = (attr_dict.get("href") or "").strip()
            if href and not href.startswith(("#", "javascript:", "mailto:", "tel:")):
                self._in_a = True
                self._href = href
                self._buf = []

    def handle_endtag(self, tag: str) -> None:
        low = tag.lower()
        if low in ("script", "style", "noscript", "nav", "footer") and self._in_skip > 0:
            self._in_skip -= 1
            return
        if low == "a" and self._in_a:
            text = _WHITESPACE_RE.sub(" ", html_lib.unescape("".join(self._buf))).strip()
            ctx = _WHITESPACE_RE.sub(" ", html_lib.unescape("".join(self._block_buf))).strip()
            if text or self._href:
                self.links.append({"href": self._href, "text": text, "context": ctx[:600]})
                self._block_link_indices.append(len(self.links) - 1)
            self._in_a = False
            self._href = ""
            self._buf = []
        if low in ("tr", "li", "article", "div", "section") and self._in_block > 0:
            if self._card_depths and self._in_block == self._card_depths[-1]:
                self._card_depths.pop()
                if self._block_link_indices:
                    full_ctx = _WHITESPACE_RE.sub(" ", html_lib.unescape("".join(self._block_buf))).strip()[:600]
                    for idx in self._block_link_indices:
                        self.links[idx]["context"] = full_ctx
                    self._block_link_indices = []
                self._block_buf = []
            self._in_block -= 1

    def handle_data(self, data: str) -> None:
        if self._in_skip > 0:
            return
        if self._in_a:
            self._buf.append(data)
        if self._in_block > 0 and len(self._block_buf) < 80:
            self._block_buf.append(data + " ")


def _extract_links(html_text: str, base_url: str) -> List[Dict[str, str]]:
    """Usa BeautifulSoup se disponível; senão usa parser stdlib."""
    links: List[Dict[str, str]] = []
    try:
        from bs4 import BeautifulSoup  # type: ignore

        soup = BeautifulSoup(html_text, "html.parser")
        for tag in soup.find_all(["script", "style", "noscript", "nav", "footer"]):
            tag.decompose()
        for a in soup.find_all("a", href=True):
            href = str(a["href"]).strip()
            if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
                continue
            text = _WHITESPACE_RE.sub(" ", a.get_text(" ", strip=True))
            parent = a.find_parent(["tr", "li", "article"]) or a.parent
            ctx = _WHITESPACE_RE.sub(" ", parent.get_text(" ", strip=True)) if parent else text
            # Se a âncora for genérica (ex.: "Ver detalhes" no CONFAP), sobe até 5 ancestrais procurando o card completo
            if _GENERIC_ANCHOR_RE.match(text):
                cur = a.parent
                for _ in range(5):
                    if cur is None or getattr(cur, "name", "") in ("body", "html", "main"):
                        break
                    cur_txt = _WHITESPACE_RE.sub(" ", cur.get_text(" ", strip=True))
                    # Ignora wrappers de página inteira com barra de filtro ("Escolha um ano: Ver todos 2017...")
                    if "escolha um ano:" in cur_txt.lower() or "ver todos 2017" in cur_txt.lower():
                        break
                    if 35 <= len(cur_txt) <= 1000:
                        heading = cur.find(["h1", "h2", "h3", "h4", "h5", "strong"])
                        h_txt = _WHITESPACE_RE.sub(" ", heading.get_text(" ", strip=True)) if heading else ""
                        if h_txt and len(h_txt) >= 12 and not _GENERIC_ANCHOR_RE.match(h_txt):
                            ctx = "{} | {}".format(h_txt, cur_txt)
                            break
                        ctx = cur_txt
                        break
                    cur = cur.parent
            abs_url = urllib.parse.urljoin(base_url, href)
            links.append({"href": abs_url, "text": text, "context": ctx[:600]})
        return links
    except ImportError:
        pass

    parser = _AnchorExtractor()
    parser.feed(html_text)
    for item in parser.links:
        item["href"] = urllib.parse.urljoin(base_url, item["href"])
        links.append(item)
    return links


_GENERIC_ANCHOR_RE = re.compile(
    r"^\s*(ver detalhes|veja mais|ver mais|leia mais|saiba mais|saiba mais sobre|continue reading|"
    r"read more|learn more|clique aqui|acesse|acessar|compartilhe|compartilhe por whatsapp|"
    r"mais informa[çc][õo]es|editais de chamamento p[úu]blico|chamamento p[úu]blico|"
    r"click here for more information.*|iki strategy 2030|strategy 2030)\s*$",
    re.IGNORECASE,
)

_WP_STRONG_CALL_RE = re.compile(
    r"(edita(l|is)\b|chamada|chamamento|sele[çc][ãa]o|inscri[çc][õo]es|submiss[ãa]o|"
    r"fomento|call for|open call|\bgrant\b|\bcra\b|resolu[çc][ãa]o)",
    re.IGNORECASE,
)

_WP_NEWS_SKIP_RE = re.compile(
    r"(conquista(m|r)?\b|premiad[oa]s?\b|premia\b|document[áa]rio|podcast|webinar|"
    r"entrevista|relat[óo]rio anual|annual report|discussion paper|folha de s|gazeta|"
    r"expo\b|mutir[ãa]o|alcan[çc]am|demo day|vozes do|hip[óo]teses|encontros|"
    r"considera[çc][õo]es|cadastra\b|fecha o ano)",
    re.IGNORECASE,
)


_ANNEX_OR_RESULT_RE = re.compile(
    r"^\s*(?:anexo\s+[ivxlcdm\d]+\b|retifica[çc][ãa]o\s+n|errata\s+n|"
    r"formul[áa]rio\s+de\s+proposta|modelo\s+estruturado|termo\s+de\s+compromisso|"
    r"resultado\s+(?:final|preliminar|parcial)|lista\s+de\s+propostas|"
    r"ata\s+de\s+julgamento|edital\s+de\s+retifica[çc][ãa]o)",
    re.IGNORECASE,
)


def _title_from_url_slug(url: str) -> str:
    """Extrai um título legível do slug final da URL (ex.: /editais/119/chamada-forest-2026)."""
    try:
        path = urllib.parse.urlparse(url).path.rstrip("/")
        slug = path.rsplit("/", 1)[-1]
        slug = re.sub(r"\.(html?|php|pdf)$", "", slug, flags=re.IGNORECASE)
        slug = re.sub(r"[-_]+", " ", slug).strip()
        if len(slug) < 12 or slug.isdigit():
            return ""
        # Evita nomes de arquivos sem sentido
        if re.fullmatch(r"[a-z0-9]{1,4}\d+", slug, re.IGNORECASE):
            return ""
        return slug[0].upper() + slug[1:]
    except Exception:
        return ""


def _extract_title_from_context(ctx: str, href: str = "") -> str:
    """Extrai um título limpo do contexto de um card quando a âncora é genérica (ex.: 'Ver detalhes')."""
    if ctx:
        cleaned = _WHITESPACE_RE.sub(" ", ctx).strip()
        cleaned = re.sub(
            r"\b(ver detalhes|veja mais|saiba mais|leia mais|continue reading|compartilhe por whatsapp)\b",
            " ",
            cleaned,
            flags=re.IGNORECASE,
        )
        cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip(" -|•·:")
        if len(cleaned) >= 20:
            seg = re.split(r"[|•\n]|\.\s+", cleaned)[0].strip()
            candidate = seg[:240] if len(seg) >= 20 else cleaned[:240]
            if not _GENERIC_ANCHOR_RE.match(candidate):
                return candidate
    if href:
        slug_title = _title_from_url_slug(href)
        if slug_title:
            return slug_title[:240]
    return ""


def _is_good_candidate_link(
    href: str,
    text: str,
    context: str,
    link_patterns: List[str],
    base_url: str,
) -> bool:
    if not href.startswith(("http://", "https://")):
        return False
    low_text = text.lower().strip()
    if len(low_text) < 10 and not _PDF_EXT_RE.search(href):
        return False
    if low_text in _NAV_NOISE_WORDS:
        return False
    if "compartilhe" in low_text or low_text.startswith("saiba mais sobre"):
        return False
    # Ignora PDFs diretos de pastas CNPq já cobertas pela página HTML da chamada (evita duplicatas de slug)
    if _PDF_EXT_RE.search(href) and "gov.br/cnpq/" in href.lower() and "/chamada-no-" in href.lower():
        return False
    if _ANNEX_OR_RESULT_RE.search(text):
        return False
    if _GENERIC_ANCHOR_RE.match(text):
        # Só mantém âncora genérica ("Ver detalhes") se o card pai ou slug tiver título claro
        if not _extract_title_from_context(context, href):
            return False
    if href.rstrip("/") == base_url.rstrip("/"):
        return False
    # Bloqueia links sociais/arquivos de imagem
    if any(dom in href.lower() for dom in ("facebook.com", "instagram.com", "twitter.com", "x.com", "youtube.com", "linkedin.com", "wa.me", "api.whatsapp.com")):
        return False
    if re.search(r"\.(png|jpe?g|gif|svg|css|js|ico|zip|mp4)$", href.lower().split("?")[0]):
        return False

    combined = "{} {} {}".format(href, text, context).lower()
    pattern_hit = any(p.lower() in combined for p in link_patterns) if link_patterns else True
    keyword_hit = bool(_CALL_POSITIVE_RE.search(combined)) or bool(_PDF_EXT_RE.search(href))

    return (pattern_hit and keyword_hit) or bool(_PDF_EXT_RE.search(href) and len(low_text) >= 8)


def rank_pdf_urls(candidates: List[Tuple[str, str]]) -> List[str]:
    """Ranqueia URLs de PDF priorizando o edital/chamada principal (e rerratificações) sobre anexos, manuais e resultados."""
    best_by_url: Dict[str, Tuple[int, int]] = {}
    for idx, (url, label) in enumerate(candidates):
        clean_url = (url or "").strip()
        if not clean_url:
            continue
        filename = urllib.parse.unquote(urllib.parse.urlparse(clean_url).path.rsplit("/", 1)[-1]).lower()
        blob = "{} {}".format(filename, (label or "").lower())
        score = 0
        if "edital" in blob or "chamada" in blob:
            score += 40
        if any(
            tok in blob
            for tok in ("rerratific", "retific", "regulamento", "termo de refer", "texto integral", "call", "guidelines")
        ):
            score += 25
        if ("edital" in blob) and any(tok in blob for tok in ("2a_rerratific", "3a_rerratific", "rerratific")):
            score += 12
        if "2026" in blob or "2027" in blob:
            score += 6

        if any(tok in blob for tok in ("resultado", "aprovado", "habilitado", "classificado", "homolog", "ata_")):
            score -= 45
        if any(tok in blob for tok in ("manual_cliente", "manual do cliente", "tutorial", "faq", "formulario", "planilha", "modelo")):
            score -= 40
        if "anexo" in blob and not ("edital" in blob and "anexo_" not in blob):
            score -= 25
        if "aviso" in blob:
            score -= 15

        prev = best_by_url.get(clean_url)
        if prev is None or score > prev[0]:
            best_by_url[clean_url] = (score, idx)

    return [u for u, _ in sorted(best_by_url.items(), key=lambda kv: (-kv[1][0], kv[1][1]))]


def _extract_page_metadata(html_text: str, page_url: str) -> Dict[str, Any]:
    """Extrai título <h1>, texto principal (sem menus), links de PDF e data/prazo de uma página de detalhe."""
    page_title = ""
    m_h1 = re.search(r"<h1[^>]*>(.*?)</h1>", html_text, re.IGNORECASE | re.DOTALL)
    if m_h1:
        cand_h1 = strip_html(m_h1.group(1))
        if 10 <= len(cand_h1) <= 280 and not _GENERIC_ANCHOR_RE.match(cand_h1):
            page_title = cand_h1

    # Remove cabeçalho, navegação e rodapé; prioriza conteúdo principal (#content-core, <main>, <article>)
    cleaned_html = re.sub(
        r"<(header|nav|footer|aside|script|style|noscript)[^>]*>.*?</\1>",
        " ",
        html_text,
        flags=re.IGNORECASE | re.DOTALL,
    )
    main_html = cleaned_html
    m_core = re.search(r'id=["\']content-core["\'][^>]*>(.*?)<div class=["\']visualClear["\']', cleaned_html, re.IGNORECASE | re.DOTALL)
    if m_core:
        main_html = m_core.group(1)
    else:
        m_main = re.search(r"<(main|article)[^>]*>(.*?)</\1>", cleaned_html, re.IGNORECASE | re.DOTALL)
        if m_main and len(strip_html(m_main.group(2))) >= 120:
            main_html = m_main.group(2)

    plain = strip_html(main_html)
    pdf_candidates: List[Tuple[str, str]] = []
    for link in _extract_links(html_text, page_url):
        href = link["href"]
        href_low = href.lower()
        if _PDF_EXT_RE.search(href) or (
            "/documents/" in href_low and (".pdf" in href_low or "download=true" in href_low)
        ):
            pdf_candidates.append((href, "{} {}".format(link.get("text", ""), link.get("context", ""))))
    ranked_pdfs = rank_pdf_urls(pdf_candidates)
    deadline_iso, deadline_text, is_rolling = extract_deadline(plain)
    return {
        "title": page_title,
        "text": plain[:6000],
        "pdf_urls": ranked_pdfs[:5],
        "deadline_iso": deadline_iso,
        "deadline_text": deadline_text,
        "is_rolling": is_rolling,
    }


def parse_html_list(
    html_text: str,
    source: SourceConfig,
    base_url: Optional[str] = None,
    max_items: int = 35,
) -> List[RawOpportunity]:
    """Extrai oportunidades candidatas de uma página HTML genérica ou de órgão público."""
    origin = base_url or source.url
    link_patterns = list(source.extra.get("link_patterns", []))
    raw_links = _extract_links(html_text, origin)
    seen_urls = set()
    items: List[RawOpportunity] = []

    for link in raw_links:
        href = link["href"]
        text = link["text"]
        ctx = link["context"]
        if href in seen_urls:
            continue
        if not _is_good_candidate_link(href, text, ctx, link_patterns, origin):
            continue
        seen_urls.add(href)

        if _GENERIC_ANCHOR_RE.match(text):
            title = _extract_title_from_context(ctx, href)
        else:
            title = text if len(text) >= 12 else _extract_title_from_context(ctx, href)
        if len(title) < 12 or _GENERIC_ANCHOR_RE.match(title) or _ANNEX_OR_RESULT_RE.search(title):
            continue
        if title.lower().strip() == "chamamento público" or len(title.strip()) < 22 and title.lower().startswith("chamamento"):
            continue
        pdf_urls = [href] if _PDF_EXT_RE.search(href) else []
        deadline_iso, deadline_text, is_rolling = extract_deadline(ctx)
        items.append(
            RawOpportunity(
                title=title[:320],
                url=href,
                source_id=source.id,
                source_name=source.name,
                agency=source.agency,
                scope=source.scope,
                description=ctx[:800],
                raw_text=ctx[:1200],
                deadline_text=deadline_text,
                deadline_iso=deadline_iso,
                is_rolling=is_rolling,
                pdf_urls=pdf_urls,
                major_agency=source.major_agency,
            )
        )
        if len(items) >= max_items:
            break

    return items


def parse_eu_sedia_response(data: Dict[str, Any], source: SourceConfig) -> List[RawOpportunity]:
    """Converte resposta JSON da API SEDIA (EU Funding & Tenders Portal)."""
    items: List[RawOpportunity] = []
    results = data.get("results") or []
    for entry in results:
        meta = entry.get("metadata") or {}
        if not isinstance(meta, dict):
            meta = {}

        def _first(key: str, default: str = "") -> str:
            val = meta.get(key)
            if isinstance(val, list) and val:
                return str(val[0]).strip()
            if val is not None:
                return str(val).strip()
            val2 = entry.get(key)
            if isinstance(val2, list) and val2:
                return str(val2[0]).strip()
            if val2 is not None:
                return str(val2).strip()
            return default

        identifier = _first("identifier") or _first("callIdentifier") or str(entry.get("reference") or "")
        title = strip_html(_first("title") or str(entry.get("summary") or identifier))
        if not title:
            continue

        raw_desc = strip_html(_first("descriptionByte") or _first("summary") or str(entry.get("content") or ""))
        deadline_raw = _first("deadlineDate") or _first("deadlineDatesLong")
        deadline_iso = parse_single_date(deadline_raw) if deadline_raw else None
        if not deadline_iso and deadline_raw.isdigit() and len(deadline_raw) >= 12:
            import datetime as dt

            try:
                deadline_iso = dt.datetime.utcfromtimestamp(int(deadline_raw) / 1000.0).date().isoformat()
            except (ValueError, OSError):
                deadline_iso = None

        budget_raw = _first("budgetOverview") or _first("totalBudget") or _first("budget")
        eu_parsed = parse_eu_budget_overview(budget_raw, topic_id=identifier) if budget_raw else None
        if eu_parsed is not None:
            budget_text, _g_brl, _p_brl, eu_deadline = eu_parsed
            if not deadline_iso and eu_deadline:
                deadline_iso = eu_deadline
        elif budget_raw and not any(sym in budget_raw for sym in ("€", "EUR", "eur")):
            budget_text = "EUR {}".format(budget_raw)
        else:
            budget_text = budget_raw

        topic_url = _first("url")
        if not topic_url and identifier:
            topic_url = (
                "https://ec.europa.eu/info/funding-tenders/opportunities/portal/screen/"
                "opportunities/topic-details/{}".format(urllib.parse.quote(identifier.lower()))
            )
        elif not topic_url:
            topic_url = "https://ec.europa.eu/info/funding-tenders/opportunities/portal/screen/opportunities/calls-for-proposals"

        items.append(
            RawOpportunity(
                title=title[:320],
                url=topic_url,
                source_id=source.id,
                source_name=source.name,
                agency=source.agency,
                scope="internacional",
                call_code=identifier,
                description=raw_desc[:1200],
                raw_text="{} {} {}".format(title, raw_desc, budget_text)[:2500],
                deadline_text=format_date_br(deadline_iso) if deadline_iso else (deadline_raw or "Não informado"),
                deadline_iso=deadline_iso,
                value_text=budget_text or "Ver tópico Horizon Europe / EU",
                major_agency=True,
                extra_meta={"eu_identifier": identifier},
            )
        )
    return items


def parse_grants_gov_response(data: Dict[str, Any], source: SourceConfig) -> List[RawOpportunity]:
    """Converte resposta JSON da API Grants.gov v1/api/search2."""
    items: List[RawOpportunity] = []
    payload = data.get("data") if isinstance(data.get("data"), dict) else data
    hits = payload.get("oppHits") or []
    for hit in hits:
        if not isinstance(hit, dict):
            continue
        opp_id = str(hit.get("id") or "").strip()
        number = str(hit.get("number") or "").strip()
        title = strip_html(str(hit.get("title") or "").strip())
        if not title:
            continue
        agency_name = str(hit.get("agencyName") or hit.get("agencyCode") or "Grants.gov").strip()
        close_raw = str(hit.get("closeDate") or "").strip()
        deadline_iso = parse_single_date(close_raw, prefer_mdy=True) if close_raw else None
        status_str = str(hit.get("oppStatus") or "posted").lower()
        url = (
            "https://www.grants.gov/search-results-detail/{}".format(opp_id)
            if opp_id
            else "https://www.grants.gov/search-grants"
        )
        desc = "Agência: {} | Código: {} | Status: {} | Abertura: {}".format(
            agency_name,
            number or "N/A",
            status_str,
            hit.get("openDate") or "N/A",
        )
        items.append(
            RawOpportunity(
                title=title[:320],
                url=url,
                source_id=source.id,
                source_name=source.name,
                agency="{} (Grants.gov)".format(agency_name),
                scope="internacional",
                call_code=number,
                description=desc,
                raw_text="{} {}".format(title, desc),
                deadline_text=format_date_br(deadline_iso) if deadline_iso else (close_raw or "Não informado"),
                deadline_iso=deadline_iso,
                value_text="USD (verificar elegibilidade internacional no edital)",
                major_agency=True,
                status_hint="aberto" if status_str in ("posted", "forecasted") else "encerrado",
            )
        )
    return items


def parse_rss_or_atom(xml_text: str, source: SourceConfig, max_items: int = 40) -> List[RawOpportunity]:
    """Parser RSS 2.0 / Atom usando apenas xml.etree.ElementTree."""
    items: List[RawOpportunity] = []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return items

    def _local(tag: str) -> str:
        return tag.split("}", 1)[-1].lower()

    entries = [elem for elem in root.iter() if _local(elem.tag) in ("item", "entry")]
    for entry in entries[:max_items]:
        title = ""
        link = ""
        desc = ""
        pub = ""
        for child in entry:
            name = _local(child.tag)
            if name == "title":
                title = strip_html(child.text or "")
            elif name == "link":
                if child.text and child.text.strip():
                    link = child.text.strip()
                elif child.attrib.get("href"):
                    link = child.attrib["href"].strip()
            elif name in ("description", "summary", "content"):
                candidate = strip_html(child.text or "")
                if len(candidate) > len(desc):
                    desc = candidate
            elif name in ("pubdate", "published", "updated"):
                pub = (child.text or "").strip()

        if not title or not link:
            continue
        deadline_iso, deadline_text, is_rolling = extract_deadline(desc + " " + title)
        items.append(
            RawOpportunity(
                title=title[:320],
                url=link,
                source_id=source.id,
                source_name=source.name,
                agency=source.agency,
                scope=source.scope,
                description=desc[:1000],
                raw_text="{} {}".format(title, desc)[:2000],
                deadline_text=deadline_text,
                deadline_iso=deadline_iso,
                is_rolling=is_rolling,
                published_at=pub or None,
                major_agency=source.major_agency,
            )
        )
    return items


_CLOSED_CALL_RE = re.compile(
    r"\b(inscri[çc][õo]es encerradas|chamada encerrada|edital encerrado|\bencerrad[oa]\b|\bfinalizad[oa]\b)\b",
    re.IGNORECASE,
)


def _flatten_meta_strings(obj: Any, out: List[str], depth: int = 0) -> None:
    if depth > 3 or len(out) > 40:
        return
    if isinstance(obj, str):
        clean = strip_html(obj)
        if clean and len(clean) >= 3:
            out.append(clean[:500])
    elif isinstance(obj, dict):
        for v in obj.values():
            _flatten_meta_strings(v, out, depth + 1)
    elif isinstance(obj, list):
        for v in obj[:15]:
            _flatten_meta_strings(v, out, depth + 1)


def parse_wp_custom_calls(items_json: Any, source: SourceConfig, max_items: int = 35) -> List[RawOpportunity]:
    """Converte Custom Post Types dedicados de chamadas/programas do WordPress (ex.: PPBio/IDESAM, PPEI/Softex)."""
    if not isinstance(items_json, list):
        return []
    items: List[RawOpportunity] = []
    for post in items_json[:max_items]:
        if not isinstance(post, dict):
            continue
        title_obj = post.get("title") or {}
        excerpt_obj = post.get("excerpt") or {}
        content_obj = post.get("content") or {}
        title = strip_html(title_obj.get("rendered", "") if isinstance(title_obj, dict) else str(title_obj))
        link = str(post.get("link") or "").strip()
        excerpt = strip_html(excerpt_obj.get("rendered", "") if isinstance(excerpt_obj, dict) else str(excerpt_obj))
        content_html = content_obj.get("rendered", "") if isinstance(content_obj, dict) else str(content_obj)
        content_txt = strip_html(content_html)
        if not title or not link:
            continue

        meta_parts: List[str] = []
        for meta_key in ("meta_box", "acf", "meta"):
            if post.get(meta_key):
                _flatten_meta_strings(post.get(meta_key), meta_parts)
        meta_txt = " | ".join(meta_parts[:15])

        combined = " ".join(p for p in (title, excerpt, meta_txt, content_txt[:2000]) if p).strip()
        status_hint = "encerrado" if _CLOSED_CALL_RE.search(combined) else "aberto"
        pdf_urls = [l["href"] for l in _extract_links(content_html, link) if _PDF_EXT_RE.search(l["href"])]
        deadline_iso, deadline_text, is_rolling = extract_deadline(combined)
        desc = (excerpt or meta_txt or content_txt)[:900] or "Programa/chamada prioritária — verifique detalhes no portal oficial."

        items.append(
            RawOpportunity(
                title=title[:320],
                url=link,
                source_id=source.id,
                source_name=source.name,
                agency=source.agency,
                scope=source.scope,
                description=desc,
                raw_text=combined[:3000],
                deadline_text=deadline_text,
                deadline_iso=deadline_iso,
                is_rolling=is_rolling,
                pdf_urls=pdf_urls[:4],
                published_at=str(post.get("date") or "")[:10] or None,
                major_agency=source.major_agency,
                status_hint=status_hint,
                extra_meta={"require_call_signal": False},
            )
        )
    return items


def collect_wp_custom_type(source: SourceConfig, http: HttpClient) -> List[RawOpportunity]:
    """Coleta Custom Post Type REST do WordPress (fallback para HTML apenas se API falhar)."""
    wp_url = source.extra.get("wp_api_url")
    if wp_url:
        try:
            resp = http.get(str(wp_url), headers={"Accept": "application/json"}, verify_ssl=source.verify_ssl)
            items = parse_wp_custom_calls(resp.json(), source)
            if items:
                return items
        except Exception:
            pass
    return collect_html_list(source, http)


def parse_wp_posts(posts: Any, source: SourceConfig, max_items: int = 25) -> List[RawOpportunity]:
    """Converte resposta JSON da API REST do WordPress (/wp-json/wp/v2/posts)."""
    if not isinstance(posts, list):
        return []
    items: List[RawOpportunity] = []
    for post in posts[:max_items]:
        if not isinstance(post, dict):
            continue
        title_obj = post.get("title") or {}
        excerpt_obj = post.get("excerpt") or {}
        content_obj = post.get("content") or {}
        title = strip_html(title_obj.get("rendered", "") if isinstance(title_obj, dict) else str(title_obj))
        link = str(post.get("link") or "").strip()
        excerpt = strip_html(excerpt_obj.get("rendered", "") if isinstance(excerpt_obj, dict) else str(excerpt_obj))
        content_html = content_obj.get("rendered", "") if isinstance(content_obj, dict) else str(content_obj)
        content_txt = strip_html(content_html)
        if not title or not link:
            continue
        combined = "{} {} {}".format(title, excerpt, content_txt[:1500])
        if _WP_NEWS_SKIP_RE.search(title) and not _WP_STRONG_CALL_RE.search(title):
            continue
        if not _WP_STRONG_CALL_RE.search(combined):
            continue
        pdf_urls = [l["href"] for l in _extract_links(content_html, link) if _PDF_EXT_RE.search(l["href"])]
        deadline_iso, deadline_text, is_rolling = extract_deadline(combined)
        items.append(
            RawOpportunity(
                title=title[:320],
                url=link,
                source_id=source.id,
                source_name=source.name,
                agency=source.agency,
                scope=source.scope,
                description=(excerpt or content_txt)[:900],
                raw_text=combined[:2500],
                deadline_text=deadline_text,
                deadline_iso=deadline_iso,
                is_rolling=is_rolling,
                pdf_urls=pdf_urls[:4],
                published_at=str(post.get("date") or "")[:10] or None,
                major_agency=source.major_agency,
                extra_meta={"require_call_signal": True},
            )
        )
    return items


def parse_atlas_json(data: Any, source: SourceConfig, max_items: int = 80) -> List[RawOpportunity]:
    """Converte base aberta JSON do Atlas do Fomento (ou listas JSON genéricas de editais)."""
    records: List[Any] = []
    if isinstance(data, list):
        records = data
    elif isinstance(data, dict):
        for key in ("items", "data", "editais", "programas", "results", "oportunidades"):
            val = data.get(key)
            if isinstance(val, list):
                records = val
                break

    items: List[RawOpportunity] = []
    for rec in records[:max_items]:
        if not isinstance(rec, dict):
            continue
        title = strip_html(str(rec.get("titulo") or rec.get("title") or rec.get("nome") or rec.get("name") or "").strip())
        url = str(rec.get("url") or rec.get("link") or rec.get("link_oficial") or "").strip()
        if not title or not url:
            continue
        agency = str(rec.get("agencia") or rec.get("orgao") or rec.get("agency") or rec.get("instituicao") or source.agency).strip()
        desc = strip_html(str(rec.get("descricao") or rec.get("description") or rec.get("resumo") or rec.get("objetivo") or ""))
        deadline_raw = str(rec.get("prazo") or rec.get("data_encerramento") or rec.get("deadline") or "").strip()
        deadline_iso = parse_single_date(deadline_raw) if deadline_raw else None
        value_raw = str(rec.get("valor") or rec.get("orcamento") or rec.get("value") or "").strip()
        items.append(
            RawOpportunity(
                title=title[:320],
                url=url,
                source_id=source.id,
                source_name=source.name,
                agency=agency,
                scope=str(rec.get("escopo") or source.scope).lower(),
                description=desc[:1000],
                raw_text="{} {} {} {}".format(title, agency, desc, value_raw)[:2500],
                deadline_text=format_date_br(deadline_iso) if deadline_iso else (deadline_raw or "Não informado"),
                deadline_iso=deadline_iso,
                value_text=value_raw or "Não informado",
                major_agency=False,
            )
        )
    return items


def collect_eu_sedia_api(source: SourceConfig, http: HttpClient) -> List[RawOpportunity]:
    """Consulta API REST oficial do EU Funding & Tenders Portal (SEDIA)."""
    queries = list(source.extra.get("queries", ["Amazon forest biodiversity", "agroforestry"]))
    page_size = int(source.extra.get("page_size", 15))
    collected: List[RawOpportunity] = []
    seen = set()

    query_blob = json.dumps({
        "bool": {
            "must": [
                {"terms": {"type": ["1", "2"]}},
                {"terms": {"status": ["31094502", "31094501"]}},  # Open & Forthcoming
            ]
        }
    }).encode("utf-8")
    sort_blob = json.dumps({"field": "sortStatus", "order": "ASC"}).encode("utf-8")
    lang_blob = json.dumps(["en"]).encode("utf-8")

    last_err: Optional[Exception] = None
    for q in queries:
        url = "{}?{}".format(
            source.url,
            urllib.parse.urlencode({
                "apiKey": "SEDIA",
                "text": q,
                "pageSize": str(page_size),
                "pageNumber": "1",
            }),
        )
        try:
            resp = http.post_multipart(
                url,
                fields=[
                    ("query", "blob", query_blob, "application/json"),
                    ("sort", "blob", sort_blob, "application/json"),
                    ("languages", "blob", lang_blob, "application/json"),
                ],
                verify_ssl=source.verify_ssl,
            )
            data = resp.json()
            for item in parse_eu_sedia_response(data, source):
                if item.url not in seen:
                    seen.add(item.url)
                    collected.append(item)
        except Exception as exc:
            last_err = exc
            continue

    if not collected and last_err is not None:
        raise HttpClientError("EU SEDIA API falhou: {}".format(last_err))
    return collected


def collect_grants_gov_api(source: SourceConfig, http: HttpClient) -> List[RawOpportunity]:
    """Consulta API REST pública Grants.gov (v1/api/search2)."""
    queries = list(source.extra.get("queries", ["Amazon forest", "tropical agriculture"]))
    rows = int(source.extra.get("rows_per_query", 15))
    collected: List[RawOpportunity] = []
    seen = set()
    last_err: Optional[Exception] = None

    for q in queries:
        payload = {
            "rows": rows,
            "keyword": q,
            "oppNum": "",
            "eligibilities": "",
            "agencies": "",
            "oppStatuses": "forecasted|posted",
            "aln": "",
            "fundingCategories": "",
        }
        try:
            resp = http.post_json(source.url, payload, verify_ssl=source.verify_ssl)
            data = resp.json()
            for item in parse_grants_gov_response(data, source):
                if item.url not in seen:
                    seen.add(item.url)
                    collected.append(item)
        except Exception as exc:
            last_err = exc
            continue

    if not collected and last_err is not None:
        raise HttpClientError("Grants.gov API falhou: {}".format(last_err))
    return collected


def collect_atlas_fomento(source: SourceConfig, http: HttpClient) -> List[RawOpportunity]:
    """Tenta endpoints abertos RSS/JSON do Atlas do Fomento; fallback para HTML."""
    candidates = list(source.extra.get("candidate_endpoints", []))
    for ep in candidates:
        try:
            resp = http.get(ep, verify_ssl=source.verify_ssl)
            text = resp.text().strip()
            if not text:
                continue
            if text.startswith(("{", "[")):
                items = parse_atlas_json(json.loads(text), source)
                if items:
                    return items
            elif "<rss" in text.lower() or "<feed" in text.lower() or "<item>" in text.lower():
                items = parse_rss_or_atom(text, source)
                if items:
                    return items
        except (HttpClientError, json.JSONDecodeError, ValueError):
            continue

    resp = http.get(source.url, verify_ssl=source.verify_ssl)
    return parse_html_list(resp.text(), source, base_url=resp.url)


def parse_finep_api_response(data: Dict[str, Any], source: SourceConfig) -> List[RawOpportunity]:
    """Converte resposta JSON da API oficial Liferay da FINEP (/o/c/chamadapublicas)."""
    items: List[RawOpportunity] = []
    entries = data.get("items") or []
    for it in entries:
        if not isinstance(it, dict):
            continue
        sit = it.get("situacao") or {}
        sit_key = str(sit.get("key") or "").lower().strip() if isinstance(sit, dict) else ""
        sit_name = str(sit.get("name") or "").lower().strip() if isinstance(sit, dict) else ""
        if sit_key != "aberta" and sit_name != "aberta":
            continue
        call_id = str(it.get("id") or "").strip()
        title = strip_html(str(it.get("titulo") or "").strip())
        if not title or not call_id:
            continue
        url = "https://www.finep.gov.br/e/chamada-publica/222684/{}".format(call_id)
        deadline_raw = str(it.get("prazoProposto") or "").strip()
        deadline_iso = parse_single_date(deadline_raw) if deadline_raw else None
        desc_raw = strip_html(str(it.get("descricaoRawText") or it.get("descricao") or ""))
        tema_obj = it.get("temaPrincipal") or {}
        tema = str(tema_obj.get("name") or "").strip() if isinstance(tema_obj, dict) else ""
        pub_list = it.get("publicoAlvo") or []
        publico = ", ".join(
            str(p.get("name") or "").strip()
            for p in pub_list
            if isinstance(p, dict)
            and p.get("name")
            and not str(p.get("name") or "").strip().lower().startswith("receita:")
        )
        parts = []
        if tema:
            parts.append("Tema: {}.".format(tema))
        if publico:
            parts.append("Público-alvo: {}.".format(publico))
        if desc_raw:
            parts.append(desc_raw)
        fontes_recurso = it.get("fontesDeRecurso") or []
        if isinstance(fontes_recurso, list) and fontes_recurso:
            fontes_txt = "; ".join(
                strip_html(
                    " ".join(
                        str(fr.get(k) or "")
                        for k in ("nome", "titulo", "fonte", "valor", "descricao")
                        if fr.get(k)
                    )
                )
                if isinstance(fr, dict)
                else str(fr)
                for fr in fontes_recurso
            ).strip()
            if fontes_txt:
                parts.append("Fontes de recurso: {}.".format(fontes_txt))

        pdf_candidates: List[Tuple[str, str]] = []
        for doc in it.get("documentos") or []:
            if not isinstance(doc, dict):
                continue
            dp = doc.get("documentoProprietario") or {}
            if not isinstance(dp, dict):
                continue
            link_obj = dp.get("link") or {}
            if not isinstance(link_obj, dict):
                continue
            href = str(link_obj.get("href") or "").strip()
            label = " ".join(
                x
                for x in (
                    str(link_obj.get("label") or ""),
                    str(doc.get("legenda") or ""),
                    str(doc.get("dataDePublicacao") or ""),
                )
                if x
            )
            if href and (".pdf" in href.lower() or ".pdf" in label.lower()):
                full_url = urllib.parse.urljoin("https://www.finep.gov.br", href)
                pdf_candidates.append((full_url, label))
        ranked_pdfs = rank_pdf_urls(pdf_candidates)

        combined = " ".join(parts).strip()
        is_rolling = is_rolling_text(combined)
        deadline_text = (
            ("Fluxo contínuo até {}".format(format_date_br(deadline_iso)) if is_rolling else format_date_br(deadline_iso))
            if deadline_iso
            else ("Fluxo contínuo" if is_rolling else "Não informado")
        )
        items.append(
            RawOpportunity(
                title=title[:320],
                url=url,
                source_id=source.id,
                source_name=source.name,
                agency=source.agency,
                scope="nacional",
                call_code="finep_{}".format(call_id),
                description=combined[:1200] or "Chamada pública aberta FINEP.",
                raw_text="{} {}".format(title, combined)[:3500],
                deadline_text=deadline_text,
                deadline_iso=deadline_iso,
                is_rolling=is_rolling,
                value_text="Não informado",
                pdf_urls=ranked_pdfs[:5],
                major_agency=True,
                status_hint="aberto",
            )
        )
    return items


def collect_finep_api(source: SourceConfig, http: HttpClient) -> List[RawOpportunity]:
    """Consulta API JSON oficial da FINEP para chamadas públicas abertas."""
    resp = http.get(
        source.url,
        headers={"Accept": "application/json"},
        verify_ssl=source.verify_ssl,
    )
    return parse_finep_api_response(resp.json(), source)


def _format_pap_value(valor: Any) -> str:
    """Formata o valor numérico retornado pela API do PAP/MCTI."""
    if valor is None:
        return ""
    try:
        num = float(valor)
    except (TypeError, ValueError):
        return ""
    if num <= 0:
        return ""
    formatted = f"{num:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"R$ {formatted}"


def parse_pap_mcti_api_response(data: Any, source: SourceConfig) -> List[RawOpportunity]:
    """Converte a resposta JSON de /api/editais do PAP/MCTI em RawOpportunity."""
    if isinstance(data, dict):
        records = data.get("editais") or data.get("items") or data.get("results") or []
    elif isinstance(data, list):
        records = data
    else:
        records = []

    items: List[RawOpportunity] = []
    for row in records:
        if not isinstance(row, dict):
            continue
        title = strip_html(str(row.get("titulo") or ""))
        url = str(row.get("url") or "").strip()
        if not title or not url:
            continue

        agency_name = strip_html(str(row.get("agencia_nome") or row.get("fonte") or source.agency))
        esfera = strip_html(str(row.get("esfera") or ""))
        uf_restricao = strip_html(str(row.get("uf_restricao") or ""))
        numero = strip_html(str(row.get("numero") or ""))
        descricao = strip_html(str(row.get("descricao") or ""))
        publico = strip_html(str(row.get("publico") or ""))
        financiavel = strip_html(str(row.get("financiavel") or ""))

        prazo_tipo = str(row.get("prazo_tipo") or "").strip().lower()
        is_rolling = prazo_tipo in {"continuo", "rodadas"}
        data_fim = str(row.get("proximo_corte") or row.get("data_fim") or "").strip() or None
        prazo_trecho = strip_html(str(row.get("prazo_trecho") or ""))

        if is_rolling and data_fim:
            deadline_text = f"Fluxo contínuo (próximo corte: {data_fim})"
        elif is_rolling:
            deadline_text = "Fluxo contínuo"
        elif data_fim:
            deadline_text = data_fim
        elif prazo_trecho:
            deadline_text = prazo_trecho
        else:
            deadline_text = ""

        scope = source.scope
        if uf_restricao:
            scope = "regional_am" if uf_restricao.upper() == "AM" else f"estadual_{uf_restricao.lower()}"
        elif "federal" in esfera.lower():
            scope = "nacional"

        raw_parts = [p for p in [esfera, descricao, publico, financiavel, prazo_trecho] if p]
        raw_text = "\n".join(raw_parts)
        pdf_urls = [url] if url.lower().endswith(".pdf") else []

        items.append(
            RawOpportunity(
                title=title,
                url=url,
                source_id=source.id,
                source_name=source.name,
                agency=agency_name,
                scope=scope,
                description=descricao,
                raw_text=raw_text,
                call_code=numero,
                deadline_text=deadline_text,
                deadline_iso=data_fim,
                value_text=_format_pap_value(row.get("valor")),
                pdf_urls=pdf_urls,
                major_agency=True,
                is_rolling=is_rolling,
                status_hint=str(row.get("status_radar") or "aberto"),
                published_at=str(row.get("data_inicio") or "").strip() or None,
                extra_meta={
                    "pap_chave": row.get("chave"),
                    "pap_fonte": row.get("fonte"),
                    "uf_restricao": uf_restricao,
                    "esfera": esfera,
                    "publico": publico,
                    "financiavel": financiavel,
                },
            )
        )
    return items


def collect_pap_mcti_api(source: SourceConfig, http: HttpClient) -> List[RawOpportunity]:
    """Consulta a API pública do Radar PAP/MCTI como agregador nacional/estadual."""
    resp = http.get(
        source.url,
        headers={"Accept": "application/json"},
        verify_ssl=source.verify_ssl,
    )
    return parse_pap_mcti_api_response(resp.json(), source)


def collect_wp_or_html(source: SourceConfig, http: HttpClient) -> List[RawOpportunity]:
    """Tenta API REST WordPress e complementa com HTML da página de editais."""
    collected: List[RawOpportunity] = []
    seen = set()
    wp_err: Optional[Exception] = None
    html_err: Optional[Exception] = None

    wp_url = source.extra.get("wp_api_url")
    if wp_url:
        try:
            resp = http.get(str(wp_url), headers={"Accept": "application/json"}, verify_ssl=source.verify_ssl)
            data = resp.json()
            for item in parse_wp_posts(data, source):
                if item.url not in seen:
                    seen.add(item.url)
                    collected.append(item)
        except Exception as exc:
            wp_err = exc

    try:
        resp = http.get(source.url, verify_ssl=source.verify_ssl)
        for item in parse_html_list(resp.text(), source, base_url=resp.url):
            if item.url not in seen:
                seen.add(item.url)
                collected.append(item)
    except Exception as exc:
        html_err = exc

    # Se o HTML respondeu HTTP 200 (mesmo com 0 editais listados no momento), não falha por causa de 401/403 no wp-json
    if not collected and html_err is not None:
        raise HttpClientError("Falha ao coletar {}: {}".format(source.id, html_err or wp_err))
    return collected


def collect_html_list(
    source: SourceConfig,
    http: HttpClient,
    max_detail_fetches: int = 8,
) -> List[RawOpportunity]:
    """Coleta lista HTML tentando URLs de fallback e enriquecendo itens novos."""
    urls_to_try = [source.url] + list(source.extra.get("fallback_urls", []))
    items: List[RawOpportunity] = []
    last_err: Optional[Exception] = None

    for target_url in urls_to_try:
        try:
            resp = http.get(target_url, verify_ssl=source.verify_ssl)
            parsed = parse_html_list(resp.text(), source, base_url=resp.url)
            if parsed:
                items = parsed
                break
        except HttpClientError as exc:
            last_err = exc
            continue

    if not items and last_err is not None:
        raise last_err

    # URLs extras opcionais (ex.: paginação ?b_start:int=20 no CNPq)
    seen_urls = {it.url for it in items}
    for extra_url in list(source.extra.get("extra_urls", [])):
        try:
            resp = http.get(str(extra_url), verify_ssl=source.verify_ssl)
            for it in parse_html_list(resp.text(), source, base_url=resp.url):
                if it.url not in seen_urls:
                    seen_urls.add(it.url)
                    items.append(it)
        except HttpClientError:
            continue

    # Enriquecimento das páginas individuais: a página oficial do edital é sempre a fonte autoritativa de prazo e texto
    for item in items[:max_detail_fetches]:
        if _PDF_EXT_RE.search(item.url):
            continue
        try:
            detail_resp = http.get(item.url, verify_ssl=source.verify_ssl)
            ctype = detail_resp.headers.get("content-type", "").lower()
            if "html" not in ctype:
                continue
            meta = _extract_page_metadata(detail_resp.text(), detail_resp.url)
            if meta.get("title"):
                # Atualiza título se o original veio de âncora curta ou slug de URL
                cur_t = item.title.strip()
                if len(cur_t) < 28 or _GENERIC_ANCHOR_RE.match(cur_t) or cur_t.lower() == _title_from_url_slug(item.url).lower():
                    item.title = meta["title"][:320]
            if meta["pdf_urls"]:
                for p in meta["pdf_urls"]:
                    if p not in item.pdf_urls:
                        item.pdf_urls.append(p)
            # Prazo encontrado na página própria do edital prevalece sobre o snippet da listagem
            if meta["deadline_iso"]:
                item.deadline_iso = meta["deadline_iso"]
                item.deadline_text = meta["deadline_text"]
            if meta["is_rolling"]:
                item.is_rolling = True
            if meta["text"] and len(meta["text"]) >= 80:
                item.raw_text = meta["text"]
                item.description = meta["text"][:1000]
        except HttpClientError:
            continue

    return items


def parse_suframa_pps_index(html_text: str, base_url: str) -> List[Tuple[str, str, bool]]:
    """Extrai os Programas Prioritários (ativos e inativos) da página oficial da SUFRAMA/CAPDA."""
    m = re.search(r'id="content-core"[^>]*>(.*?)<div class="visualClear"', html_text, re.IGNORECASE | re.DOTALL)
    core = m.group(1) if m else html_text
    idx_inactive = core.lower().find("sem coordenação ativa")
    if idx_inactive < 0:
        idx_inactive = core.lower().find("sem coordenacao ativa")

    active_section = core[:idx_inactive] if idx_inactive > 0 else core
    inactive_section = core[idx_inactive:] if idx_inactive > 0 else ""

    results: List[Tuple[str, str, bool]] = []
    seen = set()

    def _scan(section: str, is_active: bool) -> None:
        for href, label in re.findall(r'<a[^>]+href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', section, re.IGNORECASE | re.DOTALL):
            abs_url = urllib.parse.urljoin(base_url, href.strip())
            clean_lbl = strip_html(label)
            if not abs_url.startswith(("http://", "https://")):
                continue
            low_url = abs_url.lower()
            if "suframa" not in low_url:
                continue
            if not any(k in low_url for k in ("bioeconomia", "industria-4-0", "pprh", "ppfrh", "economia-digital", "ppei")):
                continue
            if abs_url in seen:
                continue
            seen.add(abs_url)
            results.append((clean_lbl or abs_url, abs_url, is_active))

    _scan(active_section, True)
    _scan(inactive_section, False)
    return results


def parse_suframa_pp_detail(
    name: str,
    detail_url: str,
    html_text: str,
    source: SourceConfig,
) -> RawOpportunity:
    """Extrai detalhes, coordenadora, portal externo e PDF de um Programa Prioritário SUFRAMA/CAPDA."""
    m = re.search(r'id="content-core"[^>]*>(.*?)<div class="visualClear"', html_text, re.IGNORECASE | re.DOTALL)
    core = m.group(1) if m else html_text
    plain = strip_html(core)
    key_low = (name + " " + detail_url).lower()

    if "pprh" in key_low or "ppfrh" in key_low or "formação de recursos humanos" in key_low or "formacao de recursos humanos" in key_low:
        short = "PPFRH — Formação de Recursos Humanos"
        agency = "PPFRH / Fundação Matias Machline (CAPDA/SUFRAMA)"
        ext_portal = "https://www.gov.br/suframa/pt-br/assuntos/pdi/modalidades/pps/pprh"
    elif "ppi4" in key_low or "ppi 4" in key_low or "industria-4-0" in key_low or "indústria 4.0" in key_low or "pp40" in key_low:
        short = "PPI 4.0 — Indústria 4.0 e Modernização Industrial"
        agency = "PPI 4.0 / CITS Amazonas (CAPDA/SUFRAMA)"
        ext_portal = "https://ppi40.cits.br/"
    elif "ppbio" in key_low or "bioeconomia" in key_low:
        short = "PPBio — Bioeconomia"
        agency = "PPBio / IDESAM (CAPDA/SUFRAMA)"
        ext_portal = "https://chamadas.idesam.org/"
    else:
        short = name[:100]
        agency = source.agency
        ext_portal = ""

    pdfs: List[str] = []
    for href, _lbl in re.findall(r'<a[^>]+href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', core, re.IGNORECASE | re.DOTALL):
        abs_h = urllib.parse.urljoin(detail_url, href.strip())
        if _PDF_EXT_RE.search(abs_h) and abs_h not in pdfs:
            pdfs.append(abs_h)

    summary = clean_summary_text(plain, max_chars=750)
    if ext_portal:
        summary = "{} | Portal da coordenadora: {}".format(summary, ext_portal)

    return RawOpportunity(
        title="Programa Prioritário CAPDA/SUFRAMA — {} (Fluxo Contínuo)".format(short),
        url=detail_url,
        source_id=source.id,
        source_name=source.name,
        agency=agency,
        scope="regional_am",
        description=summary[:1200],
        raw_text="{} {} {}".format(short, agency, plain[:3500]),
        deadline_text="Fluxo contínuo (Lei de Informática da ZFM)",
        deadline_iso=None,
        is_rolling=True,
        value_text="Recursos obrigatórios de PD&I da Lei de Informática da ZFM (alto volume — fluxo contínuo)",
        pdf_urls=pdfs[:4],
        major_agency=True,
        status_hint="aberto",
        extra_meta={"require_call_signal": False, "suframa_pp_active": True},
    )


def collect_suframa_pps(source: SourceConfig, http: HttpClient) -> List[RawOpportunity]:
    """Coleta todos os Programas Prioritários ativos listados em gov.br/suframa/.../pps."""
    resp = http.get(source.url, verify_ssl=source.verify_ssl)
    entries = parse_suframa_pps_index(resp.text(), resp.url)
    items: List[RawOpportunity] = []
    for name, url, is_active in entries:
        if not is_active:
            continue
        try:
            detail_resp = http.get(url, verify_ssl=source.verify_ssl)
            items.append(parse_suframa_pp_detail(name, detail_resp.url, detail_resp.text(), source))
        except HttpClientError:
            items.append(parse_suframa_pp_detail(name, url, name, source))
    return items


def collect_rss(source: SourceConfig, http: HttpClient, max_detail_fetches: int = 12) -> List[RawOpportunity]:
    resp = http.get(source.url, verify_ssl=source.verify_ssl)
    items = parse_rss_or_atom(resp.text(), source)
    # Enriquece itens recentes sem prazo no RSS (ex.: EMBRAPII) lendo o cronograma na página oficial
    fetched = 0
    for item in items:
        if fetched >= max_detail_fetches:
            break
        if item.deadline_iso or _PDF_EXT_RE.search(item.url):
            continue
        # Evita gastar requisições em resultados finais ou anos antigos (<= 2023)
        if re.search(r"resultado\s+(final|preliminar)|/20(1\d|2[0-3])\b", item.title, re.IGNORECASE):
            continue
        fetched += 1
        try:
            detail_resp = http.get(item.url, verify_ssl=source.verify_ssl)
            ctype = detail_resp.headers.get("content-type", "").lower()
            if "html" not in ctype:
                continue
            meta = _extract_page_metadata(detail_resp.text(), detail_resp.url)
            if meta["deadline_iso"]:
                item.deadline_iso = meta["deadline_iso"]
                item.deadline_text = meta["deadline_text"]
            if meta["is_rolling"]:
                item.is_rolling = True
            if meta["text"] and len(meta["text"]) >= 80:
                item.raw_text = meta["text"]
                if len(item.description) < 180:
                    item.description = meta["text"][:900]
        except HttpClientError:
            continue
    return items


def collect_from_source(
    source: SourceConfig,
    http: HttpClient,
    max_detail_fetches: int = 8,
) -> List[RawOpportunity]:
    stype = source.type.lower()
    if stype == "eu_sedia_api":
        return collect_eu_sedia_api(source, http)
    if stype == "finep_api":
        return collect_finep_api(source, http)
    if stype == "pap_mcti_api":
        return collect_pap_mcti_api(source, http)
    if stype == "grants_gov_api":
        return collect_grants_gov_api(source, http)
    if stype == "atlas_fomento":
        return collect_atlas_fomento(source, http)
    if stype == "suframa_pps":
        return collect_suframa_pps(source, http)
    if stype == "wp_custom_type":
        return collect_wp_custom_type(source, http)
    if stype == "wp_or_html":
        return collect_wp_or_html(source, http)
    if stype == "rss":
        return collect_rss(source, http, max_detail_fetches=max_detail_fetches)
    return collect_html_list(source, http, max_detail_fetches=max_detail_fetches)


def collect_offline_dir(offline_dir: Path) -> List[RawOpportunity]:
    """Carrega fixtures locais (.json, .html, .xml) para testes e demonstrações offline."""
    items: List[RawOpportunity] = []
    if not offline_dir.is_dir():
        raise FileNotFoundError("Diretório offline não encontrado: {}".format(offline_dir))

    for path in sorted(offline_dir.iterdir()):
        if not path.is_file():
            continue
        stem = path.stem
        suffix = path.suffix.lower()
        text = path.read_text(encoding="utf-8", errors="replace")

        if suffix == ".json":
            data = json.loads(text)
            if "eu_sedia" in stem or (isinstance(data, dict) and "results" in data and isinstance(data["results"], list) and data["results"] and "metadata" in data["results"][0]):
                src = SourceConfig(
                    id="eu_funding_tenders",
                    name="EU Funding & Tenders Portal",
                    agency="Comissão Europeia / Horizon Europe",
                    type="eu_sedia_api",
                    tier="api",
                    scope="internacional",
                    url="https://ec.europa.eu",
                    major_agency=True,
                )
                items.extend(parse_eu_sedia_response(data, src))
            elif "grants_gov" in stem or (isinstance(data, dict) and isinstance(data.get("data"), dict) and "oppHits" in data["data"]):
                src = SourceConfig(
                    id="grants_gov",
                    name="Grants.gov",
                    agency="Grants.gov (Governo dos EUA)",
                    type="grants_gov_api",
                    tier="api",
                    scope="internacional",
                    url="https://www.grants.gov",
                    major_agency=True,
                )
                items.extend(parse_grants_gov_response(data, src))
            elif isinstance(data, list) and data and isinstance(data[0], dict) and "url" in data[0]:
                # Lista direta de oportunidades em formato fixture padronizado
                for rec in data:
                    items.append(
                        RawOpportunity(
                            title=str(rec["title"]),
                            url=str(rec["url"]),
                            source_id=str(rec.get("source_id", stem)),
                            source_name=str(rec.get("source_name", stem)),
                            agency=str(rec.get("agency", stem)),
                            scope=str(rec.get("scope", "nacional")),
                            description=str(rec.get("description", "")),
                            raw_text=str(rec.get("raw_text", rec.get("description", ""))),
                            call_code=str(rec.get("call_code", "")),
                            deadline_text=str(rec.get("deadline_text", "")),
                            deadline_iso=rec.get("deadline_iso"),
                            value_text=str(rec.get("value_text", "")),
                            pdf_urls=list(rec.get("pdf_urls", [])),
                            major_agency=bool(rec.get("major_agency", False)),
                            is_rolling=bool(rec.get("is_rolling", False)),
                            status_hint=str(rec.get("status_hint", "aberto")),
                        )
                    )
            else:
                src = SourceConfig(
                    id=stem,
                    name="Atlas do Fomento",
                    agency="Atlas do Fomento",
                    type="atlas_fomento",
                    tier="agregador",
                    scope="nacional",
                    url="https://www.atlasdofomento.com.br",
                    major_agency=False,
                )
                items.extend(parse_atlas_json(data, src))
        elif suffix in (".xml", ".rss", ".atom"):
            src = SourceConfig(
                id=stem,
                name=stem,
                agency=stem,
                type="rss",
                tier="nacional",
                scope="nacional",
                url="https://example.org",
            )
            items.extend(parse_rss_or_atom(text, src))
        elif suffix in (".html", ".htm"):
            src = SourceConfig(
                id=stem,
                name=stem,
                agency=stem.upper(),
                type="html_list",
                tier="nacional",
                scope="internacional" if "confap" in stem else ("regional_am" if "fapeam" in stem or "suframa" in stem else "nacional"),
                url="https://www.example.org/{}".format(stem),
                major_agency=any(k in stem for k in ("finep", "cnpq", "confap", "fapeam", "fundo")),
            )
            items.extend(parse_html_list(text, src, base_url=src.url))

    return items
