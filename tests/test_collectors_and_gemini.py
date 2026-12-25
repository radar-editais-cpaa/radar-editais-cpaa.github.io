from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from captacao_editais.classifier import classify_opportunity
from captacao_editais.collectors import (
    parse_eu_sedia_response,
    parse_finep_api_response,
    parse_grants_gov_response,
    parse_html_list,
    parse_pap_mcti_api_response,
    parse_rss_or_atom,
)
from captacao_editais.pdf_reader import _smart_combine_pdf_pages
from captacao_editais.gemini_analyzer import GeminiAnalyzer
from captacao_editais.http_client import HttpResponse
from captacao_editais.models import CATEGORIES, ELIGIBILITY_PROPONENTE, RawOpportunity, SourceConfig
from captacao_editais.pipeline import load_project_configs


class TestCollectorsAndGemini(unittest.TestCase):
    def setUp(self) -> None:
        self.settings, self.profile, _ = load_project_configs(ROOT)
        self.demo_dir = ROOT / "tests" / "fixtures" / "demo_pack"

    def test_eu_sedia_parser(self) -> None:
        data = json.loads((self.demo_dir / "eu_sedia_sample.json").read_text(encoding="utf-8"))
        src = SourceConfig(
            id="eu_funding_tenders", name="EU", agency="Horizon Europe",
            type="eu_sedia_api", tier="api", scope="internacional", url="https://ec.europa.eu", major_agency=True,
        )
        items = parse_eu_sedia_response(data, src)
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0].call_code, "HORIZON-CL6-2027-FOREST-01")
        self.assertEqual(items[0].deadline_iso, "2027-04-15")
        self.assertIn("25,000,000", items[0].value_text)

    def test_grants_gov_parser(self) -> None:
        data = json.loads((self.demo_dir / "grants_gov_sample.json").read_text(encoding="utf-8"))
        src = SourceConfig(
            id="grants_gov", name="Grants.gov", agency="Grants.gov",
            type="grants_gov_api", tier="api", scope="internacional", url="https://www.grants.gov", major_agency=True,
        )
        items = parse_grants_gov_response(data, src)
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0].status_hint, "aberto")
        self.assertEqual(items[0].deadline_iso, "2027-03-15")
        self.assertEqual(items[1].status_hint, "encerrado")

    def test_html_and_rss_parsers(self) -> None:
        html_src = """
        <html><body><ul>
          <li><a href="/chamadas/chamada-36-2026">Chamada Pública CNPq Nº 36/2026 – Cursos em Biodiversidade</a> Prazo: 12/02/2027</li>
          <li><a href="/contato">Contato</a></li>
        </ul></body></html>
        """
        src = SourceConfig(
            id="cnpq", name="CNPq", agency="CNPq", type="html_list",
            tier="nacional", scope="nacional", url="https://www.gov.br/cnpq", extra={"link_patterns": ["chamada"]},
        )
        items = parse_html_list(html_src, src)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].deadline_iso, "2027-02-12")

        rss = """<?xml version="1.0"?><rss><channel><item>
          <title>Edital FINEP Bioeconomia 2027</title>
          <link>https://www.finep.gov.br/bioeconomia</link>
          <description>R$ 50 milhões globais. Prazo: 30/05/2027.</description>
        </item></channel></rss>"""
        rss_items = parse_rss_or_atom(rss, src)
        self.assertEqual(len(rss_items), 1)
        self.assertEqual(rss_items[0].deadline_iso, "2027-05-30")

    def test_gemini_structured_analyzer_mocked(self) -> None:
        mock_http = MagicMock()
        gemini_json = {
            "elegibilidade": ELIGIBILITY_PROPONENTE,
            "justificativa_elegibilidade": "Embrapa elegível como ICT pública proponente.",
            "grau_aderencia": "Alta",
            "categoria": CATEGORIES[2],
            "modalidade": "P&D Cooperativo (ICT + Cooperativas)",
            "foco_tematico_resumo": "Tecnologias para agricultura familiar e bioeconomia na Amazônia.",
            "valor_texto": "R$ 100 milhões globais (R$ 3M a R$ 15M por projeto)",
            "valor_global_brl_estimado": 100000000,
            "valor_projeto_brl_estimado": 15000000,
            "prazo_final_iso": "2027-04-30",
            "prazo_final_texto": "30/04/2027",
            "fluxo_continuo": False,
            "observacoes_erratas": "Sem erratas.",
            "eh_alto_valor_1m": True,
            "motivo_exclusao": "",
        }
        body = json.dumps({
            "candidates": [{"content": {"parts": [{"text": json.dumps(gemini_json)}]}}]
        }).encode("utf-8")
        mock_http.post_json.return_value = HttpResponse(
            url="https://generativelanguage.googleapis.com",
            status=200,
            headers={"content-type": "application/json"},
            body=body,
        )

        settings_copy = dict(self.settings)
        settings_copy["gemini"] = dict(self.settings["gemini"], min_delay_seconds=0.0)
        analyzer = GeminiAnalyzer(mock_http, settings_copy, api_key="test-key-fake")
        raw = RawOpportunity(
            title="FINEP Cooperamais Tecnologia",
            url="https://finep.gov.br/cooperamais",
            source_id="finep_chamadas",
            source_name="FINEP",
            agency="FINEP",
            scope="nacional",
            description="Edital ICT + cooperativas.",
        )
        edital = classify_opportunity(raw, self.profile, self.settings)
        enriched, ok = analyzer.analyze_edital(edital, raw_context="R$ 100 milhões globais.")
        self.assertTrue(ok)
        self.assertEqual(enriched.analyzed_by, "regras+gemini")
        self.assertTrue(enriched.is_high_value)
        self.assertEqual(enriched.category, CATEGORIES[2])
        self.assertEqual(enriched.global_value_brl, 100_000_000.0)

    def test_gemini_endpoint_routing_and_batch_and_noise_filter(self) -> None:
        from captacao_editais.collectors import parse_wp_posts
        from captacao_editais.models import STATUS_ABERTO, STATUS_DESCARTADO

        mock_http = MagicMock()
        single_body = json.dumps({
            "candidates": [{"content": {"parts": [{"text": json.dumps({
                "eh_edital_aberto": True,
                "financiador": "FINEP",
                "elegibilidade": ELIGIBILITY_PROPONENTE,
                "justificativa_elegibilidade": "OK",
                "grau_aderencia": "Alta",
                "categoria": CATEGORIES[0],
                "modalidade": "Projeto",
                "foco_tematico_resumo": "Resumo",
                "valor_texto": "R$ 2 milhões",
                "prazo_final_texto": "30/05/2027",
                "fluxo_continuo": False,
                "eh_alto_valor_1m": True,
            })}]}}]
        }).encode("utf-8")
        mock_http.post_json.return_value = HttpResponse(
            url="https://generativelanguage.googleapis.com",
            status=200,
            headers={"content-type": "application/json"},
            body=single_body,
        )

        settings_copy = dict(self.settings)
        settings_copy["gemini"] = dict(
            self.settings["gemini"],
            min_delay_seconds=0.0,
            model="gemini-3.5-flash-lite",
            backend="aistudio",
        )
        raw = RawOpportunity(
            title="Edital Teste",
            url="https://example.org/edital",
            source_id="src",
            source_name="Src",
            agency="FINEP",
            scope="nacional",
            description="Teste.",
        )

        # Chave AQ. -> Google AI Studio v1beta por padrão (verificado no ambiente real)
        analyzer_aq = GeminiAnalyzer(mock_http, settings_copy, api_key="AQ.fake-key")
        self.assertEqual(analyzer_aq.endpoint_mode, "Google AI Studio (chave AQ.)")
        e1 = classify_opportunity(raw, self.profile, self.settings)
        _, ok1 = analyzer_aq.analyze_edital(e1)
        self.assertTrue(ok1)
        call_aq = mock_http.post_json.call_args
        self.assertEqual(
            call_aq[0][0],
            "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent",
        )
        self.assertEqual(call_aq[0][1]["contents"][0]["role"], "user")
        self.assertEqual(call_aq[1]["headers"]["x-goog-api-key"], "AQ.fake-key")

        # backend="vertex" -> Vertex AI Express Mode v1
        settings_vertex = dict(settings_copy)
        settings_vertex["gemini"] = dict(settings_copy["gemini"], backend="vertex")
        analyzer_vx = GeminiAnalyzer(mock_http, settings_vertex, api_key="AQ.fake-key")
        self.assertEqual(analyzer_vx.endpoint_mode, "Vertex AI Express Mode")
        e2 = classify_opportunity(raw, self.profile, self.settings)
        _, ok2 = analyzer_vx.analyze_edital(e2)
        self.assertTrue(ok2)
        self.assertEqual(
            mock_http.post_json.call_args[0][0],
            "https://aiplatform.googleapis.com/v1/publishers/google/models/gemini-3.5-flash-lite:generateContent",
        )

        # analyze_batch com item válido e item de ruído
        batch_body = json.dumps({
            "candidates": [{"content": {"parts": [{"text": json.dumps({
                "itens": [
                    {
                        "id": "0",
                        "eh_edital_aberto": True,
                        "financiador": "FINEP",
                        "elegibilidade": ELIGIBILITY_PROPONENTE,
                        "justificativa_elegibilidade": "OK",
                        "grau_aderencia": "Alta",
                        "categoria": CATEGORIES[2],
                        "modalidade": "ICT + Cooperativa",
                        "foco_tematico_resumo": "Bioeconomia.",
                        "valor_texto": "R$ 100 milhões",
                        "valor_global_brl_estimado": 100000000,
                        "prazo_final_texto": "30/05/2027",
                        "fluxo_continuo": False,
                        "eh_alto_valor_1m": True,
                    },
                    {
                        "id": "1",
                        "eh_edital_aberto": False,
                        "motivo_descarte": "Notícia sobre prêmio conquistado",
                        "financiador": "IDESAM",
                        "elegibilidade": ELIGIBILITY_PROPONENTE,
                        "justificativa_elegibilidade": "Notícia",
                        "grau_aderencia": "Baixa",
                        "categoria": CATEGORIES[0],
                        "modalidade": "Notícia",
                        "foco_tematico_resumo": "Não é edital.",
                        "valor_texto": "Não informado",
                        "prazo_final_texto": "Não informado",
                        "fluxo_continuo": False,
                        "eh_alto_valor_1m": False,
                    },
                ]
            })}]}}]
        }).encode("utf-8")
        mock_http.post_json.return_value = HttpResponse(
            url="https://generativelanguage.googleapis.com",
            status=200,
            headers={"content-type": "application/json"},
            body=batch_body,
        )
        raw_news = RawOpportunity(
            title="Projeto recebe destaque em evento",
            url="https://example.org/noticia",
            source_id="src",
            source_name="Src",
            agency="IDESAM",
            scope="regional_am",
            description="Resumo de notícia.",
        )
        res = analyzer_aq.analyze_batch([
            (classify_opportunity(raw, self.profile, self.settings), "R$ 100M"),
            (classify_opportunity(raw_news, self.profile, self.settings), "Notícia"),
        ])
        self.assertEqual(len(res), 2)
        self.assertTrue(res[0][1] and res[1][1])
        self.assertEqual(res[0][0].status, STATUS_ABERTO)
        self.assertEqual(res[1][0].status, STATUS_DESCARTADO)

        # Links genéricos e posts jornalísticos WP devem ser filtrados
        html_noise = """
        <html><body><ul>
          <li><a href="/x/1">Ver detalhes</a></li>
          <li><a href="/x/2">Compartilhe por WhatsApp</a></li>
          <li><a href="/x/3">Chamada Pública CNPq Nº 40/2026 – Pesquisa Amazônica</a> Prazo: 10/04/2027</li>
        </ul></body></html>
        """
        src_html = SourceConfig(
            id="cnpq", name="CNPq", agency="CNPq", type="html_list",
            tier="nacional", scope="nacional", url="https://www.gov.br/cnpq",
        )
        parsed = parse_html_list(html_noise, src_html)
        self.assertEqual(len(parsed), 1)
        self.assertIn("40/2026", parsed[0].title)

        wp_posts = [
            {
                "title": {"rendered": "Idesam e CNP Seguradora conquistam prêmio nacional por projeto de conservação da biodiversidade na Amazônia"},
                "link": "https://idesam.org/premio-cnp",
                "excerpt": {"rendered": "Projeto apoiado por edital recebeu reconhecimento."},
                "content": {"rendered": "<p>O projeto conquistou o prêmio nacional.</p>"},
            },
            {
                "title": {"rendered": "Chamada Pública PPBio Bioeconomia 2027"},
                "link": "https://idesam.org/chamada-ppbio-2027",
                "excerpt": {"rendered": "Inscrições abertas para submissão de projetos até 30/05/2027."},
                "content": {"rendered": "<p>Edital de fomento para ICTs em Manaus/AM.</p>"},
            },
        ]
        src_wp = SourceConfig(
            id="idesam_ppbio", name="IDESAM", agency="IDESAM", type="wp_or_html",
            tier="regional_am", scope="regional_am", url="https://idesam.org/ppbio/",
        )
        wp_items = parse_wp_posts(wp_posts, src_wp)
        self.assertEqual(len(wp_items), 1)
        self.assertIn("PPBio", wp_items[0].title)
        self.assertTrue(wp_items[0].extra_meta.get("require_call_signal"))

    def test_finep_api_parser(self) -> None:
        from captacao_editais.collectors import parse_finep_api_response

        data = {
            "items": [
                {
                    "id": 1336861,
                    "titulo": "Finep Mais Inovação Brasil – Tecnologias para Cooperativas",
                    "situacao": {"key": "aberta", "name": "Aberta"},
                    "prazoProposto": "2027-03-25T17:00:00.000Z",
                    "descricaoRawText": "Subvenção e ICTs. R$ 100 milhões globais.",
                    "temaPrincipal": {"name": "Meio Ambiente - Água e Clima"},
                    "publicoAlvo": [{"name": "Cooperativa"}, {"name": "ICT"}, {"name": "Receita: até R$ 4,8 Mi"}],
                },
                {
                    "id": 999999,
                    "titulo": "Chamada Encerrada Antiga",
                    "situacao": {"key": "encerrada", "name": "Encerrada"},
                    "prazoProposto": "2024-01-10T17:00:00.000Z",
                },
            ]
        }
        src = SourceConfig(
            id="finep_chamadas", name="FINEP", agency="FINEP", type="finep_api",
            tier="nacional", scope="nacional", url="https://www.finep.gov.br/o/c/chamadapublicas",
            major_agency=True,
        )
        items = parse_finep_api_response(data, src)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].url, "https://www.finep.gov.br/e/chamada-publica/222684/1336861")
        self.assertEqual(items[0].deadline_iso, "2027-03-25")
        self.assertIn("Cooperativa", items[0].description)
        self.assertIn("ICT", items[0].description)
        self.assertNotIn("Receita:", items[0].description)

        # Card CONFAP com âncora genérica "Ver detalhes" dentro de container pai
        confap_html = """
        <div class="card-edital">
          <h3>Chamada Transnacional Conjunta FOREST 2026</h3>
          <p>Prazo: 14 de junho de 2027. Orçamento: 40 milhões de euros.</p>
          <div class="btn-wrap"><a href="/pt/editais/119/chamada-transnacional-conjunta-forest-2026">Ver detalhes</a></div>
        </div>
        """
        src_confap = SourceConfig(
            id="confap_editais", name="CONFAP", agency="CONFAP", type="html_list",
            tier="internacional", scope="internacional", url="https://confap.org.br/pt/editais",
            extra={"link_patterns": ["/editais/", "chamada"]},
        )
        c_items = parse_html_list(confap_html, src_confap)
        self.assertEqual(len(c_items), 1)
        self.assertIn("FOREST 2026", c_items[0].title)
        self.assertNotEqual(c_items[0].title.lower(), "ver detalhes")

        # Cards irmãos <div class="item"> do CNPq não podem vazar prazo de um edital para o próximo
        cnpq_cards_html = """
        <div id="content-core">
          <div class="item visualIEFloatFix">
            <h2><a href="/chamadas/chamada-27-2026">Chamada CNPq Nº 27/2026 - Eventos Climáticos Extremos</a></h2>
            <div><p>Inscrições: 04/12/2026 a 01/02/2027</p></div>
          </div>
          <div class="item visualIEFloatFix">
            <h2><a href="/chamadas/chamada-40-2026">Chamada Pública MCTI/CNPq/ICISTE Nº 40/2026</a></h2>
            <div><p>Inscrições: 21 /12/2026 a 15/02/2027</p></div>
          </div>
        </div>
        """
        src_cnpq = SourceConfig(
            id="cnpq_govbr", name="CNPq", agency="CNPq", type="html_list",
            tier="nacional", scope="nacional", url="https://www.gov.br/cnpq/pt-br/chamadas/abertas-para-submissao",
            extra={"link_patterns": ["chamada"]},
        )
        cnpq_items = parse_html_list(cnpq_cards_html, src_cnpq)
        self.assertEqual(len(cnpq_items), 2)
        self.assertEqual(cnpq_items[0].deadline_iso, "2027-02-01")
        self.assertEqual(cnpq_items[1].deadline_iso, "2027-02-15")

        # Filtro de erratas descarta frases genéricas de FAQ/anexo e preserva erratas/fases reais
        from captacao_editais.gemini_analyzer import clean_errata_note
        self.assertEqual(clean_errata_note("FAQ da chamada de eventos climáticos extremos."), "")
        self.assertEqual(clean_errata_note("Anexo de termo de compromisso."), "")
        self.assertEqual(clean_errata_note("Novo programa listado no portal."), "")
        self.assertIn("Errata", clean_errata_note("Errata nº 1 de 13/10/2026 alterou critérios do CA-DT."))

    def test_wp_custom_calls_parser_ppbio(self) -> None:
        from captacao_editais.collectors import parse_wp_custom_calls

        data = [
            {
                "id": 101,
                "date": "2026-04-07T10:00:00",
                "title": {"rendered": "Desafio Bioinovação Amazônia"},
                "link": "https://chamadas.idesam.org/chamada/bioinovacao/",
                "content": {"rendered": "<script>console.log('x')</script><p>Submissão aberta até 30/06/2027 para ICTs e startups.</p>"},
                "meta_box": {"resumo": "Aporte para bioeconomia na Amazônia Ocidental"},
            },
            {
                "id": 102,
                "date": "2025-09-22T10:00:00",
                "title": {"rendered": "Chamada Antiga PPBio"},
                "link": "https://chamadas.idesam.org/chamada/antiga/",
                "content": {"rendered": "<p>Inscrições encerradas.</p>"},
            },
        ]
        src = SourceConfig(
            id="ppbio_chamadas", name="PPBio", agency="PPBio / IDESAM (CAPDA)",
            type="wp_custom_type", tier="regional_am", scope="regional_am",
            url="https://chamadas.idesam.org/", major_agency=True,
        )
        items = parse_wp_custom_calls(data, src)
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0].status_hint, "aberto")
        self.assertFalse(items[0].extra_meta.get("require_call_signal"))
        self.assertNotIn("console.log", items[0].description)
        self.assertEqual(items[0].deadline_iso, "2027-06-30")
        self.assertEqual(items[1].status_hint, "encerrado")

    def test_suframa_pps_parser_and_gemini_no_resurrect_low_adherence(self) -> None:
        from captacao_editais.collectors import parse_suframa_pp_detail, parse_suframa_pps_index
        from captacao_editais.models import ELIGIBILITY_INELEGIVEL, STATUS_INELEGIVEL

        index_html = """
        <div id="content-core">
          <h2>Programas Prioritários em atividade</h2>
          <a href="/suframa/pt-br/zfm/pesquisa-desenvolvimento-e-inovacao-pd-i-new-1/modalidades/programas-prioritarios-2/programa-prioritario-bioeconomia">Bioeconomia (PPBIO)</a>
          <a href="/suframa/pt-br/zfm/pesquisa-desenvolvimento-e-inovacao-pd-i-new-1/modalidades/programas-prioritarios-2/industria-4-0-ppi-4-0">Indústria 4.0 (PPI4.0)</a>
          <a href="/suframa/pt-br/assuntos/pdi/modalidades/pps/pprh">Formação de Recursos Humanos (PPFRH)</a>
          <h2>Programas Prioritários sem coordenação ativa</h2>
          <a href="/suframa/pt-br/zfm/pesquisa-desenvolvimento-e-inovacao-pd-i-new-1/modalidades/programas-prioritarios-2/economia-digital">Economia Digital (PPED)</a>
          <a href="/suframa/pt-br/assuntos/pdi/modalidades/pps/ppei">Fomento ao Empreendedorismo Inovador (PPEI)</a>
        </div><div class="visualClear"></div>
        """
        entries = parse_suframa_pps_index(index_html, "https://www.gov.br/suframa/pt-br/assuntos/pdi/modalidades/pps")
        active = [e for e in entries if e[2]]
        inactive = [e for e in entries if not e[2]]
        self.assertEqual(len(active), 3)
        self.assertEqual(len(inactive), 2)

        src = SourceConfig(
            id="suframa_capda", name="SUFRAMA / CAPDA", agency="CAPDA / SUFRAMA",
            type="suframa_pps", tier="regional_am", scope="regional_am",
            url="https://www.gov.br/suframa/pt-br/assuntos/pdi/modalidades/pps", major_agency=True,
        )
        detail_html = '<div id="content-core"><p>O PPBio é coordenado pelo IDESAM para Bioeconomia.</p><a href="https://www.gov.br/suframa/plano.pdf">Plano</a></div><div class="visualClear"></div>'
        raw_pp = parse_suframa_pp_detail("Bioeconomia (PPBIO)", "https://www.gov.br/suframa/ppbio", detail_html, src)
        self.assertTrue(raw_pp.is_rolling)
        self.assertTrue(raw_pp.extra_meta.get("suframa_pp_active"))
        e_pp = classify_opportunity(raw_pp, self.profile, self.settings)
        self.assertTrue(e_pp.is_high_value)
        self.assertEqual(e_pp.adherence, "Alta")

        # Gemini NÃO deve ressuscitar edital de clínica/SUS marcado como Inelegível
        analyzer = GeminiAnalyzer(MagicMock(), self.settings, api_key="AQ.fake")
        raw_sus = RawOpportunity(
            title="Pesquisa Clínica SUS", url="https://finep.gov.br/sus",
            source_id="finep_chamadas", source_name="FINEP", agency="FINEP",
            scope="nacional", description="R$ 50 milhões", major_agency=True,
        )
        e_sus = classify_opportunity(raw_sus, self.profile, self.settings)
        e_sus.is_high_value = True
        out = analyzer._apply_result(e_sus, {
            "eh_edital_aberto": True,
            "financiador": "FINEP",
            "elegibilidade": ELIGIBILITY_INELEGIVEL,
            "justificativa_elegibilidade": "Saúde humana/SUS, fora do escopo da Embrapa.",
            "grau_aderencia": "Baixa",
            "categoria": CATEGORIES[0],
            "modalidade": "Pesquisa clínica",
            "foco_tematico_resumo": "Clínica SUS.",
            "valor_texto": "R$ 50 milhões",
            "prazo_final_texto": "30/03/2027",
            "fluxo_continuo": False,
            "eh_alto_valor_1m": True,
        })
        self.assertEqual(out.status, STATUS_INELEGIVEL)
        self.assertFalse(out.needs_manual_review)

    def test_pap_mcti_api_parser(self) -> None:
        src = SourceConfig(
            id="pap_mcti_radar",
            name="PAP / MCTI",
            agency="PAP / MCTI",
            type="pap_mcti_api",
            tier="agregador",
            scope="nacional",
            url="https://pap.mcti.gov.br/api/editais?limit=200",
            major_agency=True,
        )
        payload = [
            {
                "chave": "abc123",
                "fonte": "cnpq",
                "agencia_nome": "CNPq",
                "esfera": "Federal",
                "uf_restricao": "",
                "titulo": "Chamada CNPq Bioeconomia na Amazônia",
                "numero": "33/2026",
                "url": "https://www.gov.br/cnpq/chamada-33-2026",
                "descricao": "Apoio a projetos de bioeconomia e agrofloresta na Amazônia.",
                "publico": "Pesquisadores e ICTs",
                "financiavel": "Custeio e capital",
                "valor": 5000000.0,
                "data_inicio": "2026-12-01",
                "data_fim": "2027-02-15",
                "status_radar": "aberto",
                "prazo_tipo": "prazo",
                "proximo_corte": None,
            },
            {
                "chave": "def456",
                "fonte": "fapemig",
                "agencia_nome": "FAPEMIG",
                "esfera": "Estadual (MG)",
                "uf_restricao": "MG",
                "titulo": "Chamada FAPEMIG 004/2026",
                "numero": "004/2026",
                "url": "https://fapemig.br/004-2026",
                "descricao": "Exclusivo para ICTs-MG.",
                "valor": 1000000.0,
                "prazo_tipo": "continuo",
                "proximo_corte": "2027-03-01",
            },
        ]
        items = parse_pap_mcti_api_response(payload, src)
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0].agency, "CNPq")
        self.assertEqual(items[0].scope, "nacional")
        self.assertEqual(items[0].call_code, "33/2026")
        self.assertIn("5.000.000,00", items[0].value_text)
        self.assertFalse(items[0].is_rolling)

        self.assertEqual(items[1].scope, "estadual_mg")
        self.assertTrue(items[1].is_rolling)
        self.assertEqual(items[1].deadline_iso, "2027-03-01")

    def test_rank_pdf_urls_and_finep_documentos(self) -> None:
        src = SourceConfig(
            id="finep_chamadas",
            name="FINEP",
            agency="FINEP",
            type="finep_api",
            tier="nacional",
            scope="nacional",
            url="https://www.finep.gov.br/o/c/chamadapublicas",
            major_agency=True,
        )
        payload = {
            "items": [
                {
                    "id": 754098,
                    "titulo": "Desafios Tecnológicos para Agricultura Familiar",
                    "situacao": {"key": "aberta", "name": "Aberta"},
                    "descricaoRawText": "Subvenção econômica para agricultura familiar.",
                    "documentos": [
                        {
                            "documentoProprietario": {
                                "link": {
                                    "href": "/documents/20117/206285/Resultado_preliminar_Agricultura.pdf",
                                    "label": "Resultado_preliminar_Agricultura.pdf",
                                }
                            }
                        },
                        {
                            "documentoProprietario": {
                                "link": {
                                    "href": "/documents/20117/206285/03_03_26_Anexo_3_HOJE.pdf",
                                    "label": "03_03_26_Anexo_3_HOJE.pdf",
                                }
                            }
                        },
                        {
                            "documentoProprietario": {
                                "link": {
                                    "href": "/documents/20117/206285/Manual_Cliente_Cadastro.pdf",
                                    "label": "Manual_Cliente_Cadastro.pdf",
                                }
                            }
                        },
                        {
                            "documentoProprietario": {
                                "link": {
                                    "href": "/documents/20120/758476/15_05_2026_DFAF_Edital_2a_RERRATIFICACAO.pdf",
                                    "label": "15_05_2026_DFAF_Edital_2a_RERRATIFICACAO.pdf",
                                }
                            }
                        },
                    ],
                }
            ]
        }
        items = parse_finep_api_response(payload, src)
        self.assertEqual(len(items), 1)
        self.assertTrue(items[0].pdf_urls)
        self.assertIn("15_05_2026_DFAF_Edital_2a_RERRATIFICACAO.pdf", items[0].pdf_urls[0])
        self.assertTrue(items[0].pdf_urls[0].startswith("https://www.finep.gov.br/"))

    def test_pdf_smart_combine_keeps_late_cronograma_and_budget(self) -> None:
        pages = []
        for i in range(1, 25):
            if i == 20:
                pages.append(
                    "Página 20\n"
                    "CRONOGRAMA DA SELEÇÃO\n"
                    "Prazo final de submissão de propostas: 30/06/2027.\n"
                    "Recursos financeiros totais: R$ 150 milhões.\n"
                    "Fim do cronograma."
                )
            else:
                pages.append(f"Página {i} " + ("Texto genérico de contextualização institucional sem datas. " * 25))
        combined = _smart_combine_pdf_pages(pages, max_chars=24000)
        self.assertLessEqual(len(combined), 24000)
        self.assertIn("TRECHOS DE CRONOGRAMA, PRAZO E RECURSOS NO PDF", combined)
        self.assertIn("30/06/2027", combined)
        self.assertIn("R$ 150 milhões", combined)


if __name__ == "__main__":
    unittest.main()
