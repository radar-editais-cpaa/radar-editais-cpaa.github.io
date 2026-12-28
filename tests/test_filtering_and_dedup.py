from __future__ import annotations

import datetime as dt
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from captacao_editais.classifier import classify_opportunity
from captacao_editais.dedup import canonicalize_url, deduplicate_editais
from captacao_editais.models import CATEGORIES, ELIGIBILITY_INELEGIVEL, RawOpportunity
from captacao_editais.pipeline import load_project_configs


class TestFilteringAndDedup(unittest.TestCase):
    def setUp(self) -> None:
        self.settings, self.profile, _ = load_project_configs(ROOT)
        self.today = dt.date(2026, 12, 22)

    def test_excludes_fapero_and_fapespa(self) -> None:
        r_fapero = RawOpportunity(
            title="Edital FAPERO Nº 09/2026 – Apoio em Rondônia",
            url="https://fapero.ro.gov.br/09",
            source_id="atlas",
            source_name="Atlas",
            agency="FAPERO",
            scope="nacional",
            description="Exclusivo para pesquisadores de Rondônia.",
        )
        e = classify_opportunity(r_fapero, self.profile, self.settings, today=self.today)
        self.assertEqual(e.status, "inelegivel")
        self.assertEqual(e.eligibility, ELIGIBILITY_INELEGIVEL)

        r_fapespa = RawOpportunity(
            title="Chamada FAPESPA 2026 – Bioeconomia no Pará",
            url="https://fapespa.pa.gov.br/12",
            source_id="atlas",
            source_name="Atlas",
            agency="FAPESPA",
            scope="nacional",
            description="Fomento exclusivo da Fundação de Amparo à Pesquisa do Pará.",
        )
        e2 = classify_opportunity(r_fapespa, self.profile, self.settings, today=self.today)
        self.assertEqual(e2.status, "inelegivel")

    def test_keeps_fapeam_and_amazonia_plus_10_with_other_faps(self) -> None:
        r_am10 = RawOpportunity(
            title="Programa Desafios da Amazônia – Amazônia+10 (CONFAP / FAPEAM / FAPERO)",
            url="https://fundoamazonia.gov.br/desafios",
            source_id="fundo_amazonia",
            source_name="Fundo Amazônia",
            agency="CONFAP / Fundo Amazônia",
            scope="regional_am",
            description="Rede interinstitucional com FAPEAM, FAPERO e Fundo Amazônia. R$ 181 milhões globais.",
            major_agency=True,
        )
        e = classify_opportunity(r_am10, self.profile, self.settings, today=self.today)
        self.assertEqual(e.status, "aberto")
        self.assertTrue(e.is_high_value)

    def test_excludes_undergrad_exchange(self) -> None:
        r_ug = RawOpportunity(
            title="Programa de Intercâmbio de Graduação 2027",
            url="https://example.org/grad",
            source_id="test",
            source_name="Test",
            agency="Agência Educacional",
            scope="internacional",
            description="Bolsas de intercâmbio de graduação para estudantes universitários.",
        )
        e = classify_opportunity(r_ug, self.profile, self.settings, today=self.today)
        self.assertEqual(e.status, "inelegivel")

    def test_zero_loss_high_value_missing_budget_major_agency(self) -> None:
        r_finep = RawOpportunity(
            title="Chamada FINEP Infraestrutura Laboratorial Florestal",
            url="https://finep.gov.br/infra-florestal",
            source_id="finep_chamadas",
            source_name="FINEP",
            agency="FINEP",
            scope="nacional",
            description="Aquisição de grandes equipamentos e infraestrutura laboratorial multiusuário.",
            major_agency=True,
            deadline_iso="2027-04-01",
        )
        e = classify_opportunity(r_finep, self.profile, self.settings, today=self.today)
        self.assertEqual(e.status, "aberto")
        self.assertTrue(e.needs_manual_review)
        self.assertEqual(e.category, CATEGORIES[3])

    def test_dedup_merges_confap_and_fapeam_forest_2026(self) -> None:
        r1 = RawOpportunity(
            title="Chamada Transnacional Conjunta FOREST 2026",
            url="https://www.confap.org.br/pt/editais/119/forest?utm_source=x",
            source_id="confap_editais",
            source_name="CONFAP",
            agency="CONFAP",
            scope="internacional",
            call_code="forest_2026",
            description="Orçamento € 40.000.000,00.",
            deadline_iso="2027-02-02",
        )
        r2 = RawOpportunity(
            title="Chamada Transnacional Conjunta FOREST 2026 – Resolução nº 038/2026",
            url="https://www.fapeam.am.gov.br/editais/forest-2026/",
            source_id="fapeam_editais",
            source_name="FAPEAM",
            agency="FAPEAM",
            scope="regional_am",
            call_code="forest_2026",
            description="Apoio estadual no Amazonas para a chamada FOREST 2026.",
            deadline_iso="2027-02-02",
        )
        e1 = classify_opportunity(r1, self.profile, self.settings, today=self.today)
        e2 = classify_opportunity(r2, self.profile, self.settings, today=self.today)
        merged = deduplicate_editais([e1, e2])
        self.assertEqual(len(merged), 1)
        self.assertIn("CONFAP", merged[0].sources)
        self.assertIn("FAPEAM", merged[0].sources)
        self.assertTrue(merged[0].is_high_value)

    def test_canonical_url_strips_tracking(self) -> None:
        u1 = canonicalize_url("https://www.confap.org.br/pt/editais/119/?utm_source=a&utm_campaign=b#top")
        u2 = canonicalize_url("http://confap.org.br/pt/editais/119")
        self.assertEqual(u1, u2)

    def test_relevance_filters_real_noise_and_keeps_real_calls(self) -> None:
        from captacao_editais.relevance import detect_non_call

        noise_cases = [
            ("idesam_ppbio", "Idesam e CNP Seguradora conquistam prêmio nacional por projeto de conservação da biodiversidade na Amazônia", "IDESAM", "Notícia"),
            ("belmont_forum", "Belmont Forum 2025 Annual Report: a year of collaboration, growth and transdisciplinary action", "Belmont Forum", "Report"),
            ("serrapilheira", "Nove novos podcasts que dão vozes à ciência estão disponíveis nas plataformas", "Instituto Serrapilheira", "Podcast"),
            ("atlas_do_fomento", "AWS ACTIVATE FOR STARTUPS — inscrições em fluxo contínuo", "Atlas do Fomento", "Créditos para startups"),
            ("atlas_do_fomento", "CPSI 19/2026 — SECRETARIA DA FAZENDA DO ESTADO DO PIAUI (Teresina/PI) — inscrições até 23/12/2026", "Atlas do Fomento", "Contratação local"),
            ("grants_gov", "Interdisciplinary Research to Understand the Complex Biology of Resilience to Alzheimer’s", "HHS-NIH (Grants.gov)", "Alzheimer research"),
            ("grants_gov", "Harvest to Hallways: National School Lunch Program, Equipment Assistance Grants", "USDA-FNS (Grants.gov)", "School lunch"),
            ("finep_chamadas", "Pesquisa Não Clínica e Clínica Estratégica para o SUS", "FINEP", "Saúde pública / SUS"),
            ("eu_funding_tenders", "National Cyber Hubs", "Horizon Europe", "Cybersecurity"),
            ("eu_funding_tenders", "Development of monoclonal antibodies to prevent and treat infections from Filoviruses", "Comissão Europeia", "Pharma"),
            ("eu_funding_tenders", "Personalised approaches to reduce risks from Adverse Drug Reactions", "Horizon Europe", "Clinical"),
            ("atlas_do_fomento", "Smart Factory- FINEP (SENAI) — inscrições até 22/01/2027", "FINEP / SENAI", "Indústria"),
            ("giz_iki", "Click here for more information on the funding programme", "GIZ / IKI", "Link genérico"),
        ]
        for src_id, title, agency, desc in noise_cases:
            r = RawOpportunity(
                title=title, url="https://example.org/x", source_id=src_id,
                source_name=agency, agency=agency, scope="nacional", description=desc,
            )
            self.assertIsNotNone(detect_non_call(r, theme_score=20), "Deveria descartar: {}".format(title))

        valid_cases = [
            ("finep_chamadas", "Chamada Pública FINEP/MDA – Cooperamais Tecnologia: ICT", "FINEP", "R$ 100 milhões globais; inscrições abertas"),
            ("confap_editais", "Chamada Transnacional Conjunta FOREST 2026", "CONFAP", "Propostas até 02/02/2027"),
            ("serrapilheira", "Serrapilheira lança edital com R$ 3 milhões em apoio a cinco jovens cientistas", "Instituto Serrapilheira", "Inscrições abertas"),
            ("grants_gov", "International Tropical Agroforestry and Soil Carbon Resilience Grant", "USDA-NIFA (Grants.gov)", "agroforestry soil carbon"),
            ("suframa_capda", "Programa Prioritário CAPDA/SUFRAMA — PPBio — Bioeconomia (Fluxo Contínuo)", "PPBio / IDESAM (CAPDA/SUFRAMA)", "Recursos Lei de Informática ZFM"),
        ]
        for src_id, title, agency, desc in valid_cases:
            r = RawOpportunity(
                title=title, url="https://example.org/y", source_id=src_id,
                source_name=agency, agency=agency, scope="internacional", description=desc,
            )
            self.assertIsNone(detect_non_call(r, theme_score=30), "NÃO deveria descartar: {}".format(title))

    def test_capda_priority_program_funders_and_finep_dedup(self) -> None:
        from captacao_editais.funders import primary_funder

        self.assertEqual(primary_funder("PPBio / IDESAM (CAPDA)", "Desafio Bioinovação"), "PPBio / IDESAM (CAPDA)")
        self.assertEqual(primary_funder("PPEI / Softex Amazônia (CAPDA)", "Voa Amazônia"), "PPEI / Softex Amazônia (CAPDA)")
        self.assertEqual(primary_funder("PPI 4.0 / CITS Amazonas (CAPDA)", "Indústria 4.0"), "PPI 4.0 / CITS (CAPDA)")
        self.assertEqual(primary_funder("PPFRH / Fundação Matias Machline (CAPDA)", "Formação"), "PPFRH / FMM (CAPDA)")
        self.assertEqual(primary_funder("USDA-NIFA (Grants.gov)", "Agroforestry"), "EUA (Grants.gov)")

        e1 = classify_opportunity(RawOpportunity(
            title="Finep COOPERAMAIS Brasil Tecnologias – Empresas",
            url="https://www.finep.gov.br/e/chamada-publica/222684/123",
            source_id="finep_chamadas", source_name="FINEP", agency="FINEP", scope="nacional",
            description="R$ 120 milhões globais.", deadline_iso="2027-04-30", major_agency=True,
        ), self.profile, self.settings, today=self.today)
        e2 = classify_opportunity(RawOpportunity(
            title="Finep COOPERAMAIS Brasil Tecnologias – Empresas — inscrições até 30/04/2027",
            url="https://www.atlasdofomento.com.br/finep-cooperamais",
            source_id="atlas_do_fomento", source_name="Atlas do Fomento", agency="FINEP", scope="nacional",
            description="Subvenção.", deadline_iso="2027-04-30", major_agency=True,
        ), self.profile, self.settings, today=self.today)
        self.assertEqual(len(deduplicate_editais([e1, e2])), 1)

    def test_partnership_info_and_cooperamais_empresas_and_serrapilheira(self) -> None:
        from captacao_editais.models import ELIGIBILITY_PARCEIRA, ELIGIBILITY_PESQUISADOR

        r_coop = RawOpportunity(
            title="Finep COOPERAMAIS Brasil Tecnologias – Empresas",
            url="https://www.finep.gov.br/e/chamada-publica/222684/1060720",
            source_id="finep_chamadas", source_name="FINEP", agency="FINEP", scope="nacional",
            description="Subvenção econômica em fluxo contínuo para empresas associadas a cooperativas da agricultura familiar. R$ 120 milhões.",
            deadline_iso="2027-04-30", is_rolling=True, major_agency=True,
        )
        e_coop = classify_opportunity(r_coop, self.profile, self.settings, today=self.today)
        self.assertEqual(e_coop.status, "aberto")
        self.assertEqual(e_coop.eligibility, ELIGIBILITY_PARCEIRA)
        self.assertIn("cooperativa", e_coop.partnership_info.lower())
        self.assertIn("embrapa", e_coop.partnership_info.lower())

        r_serra = RawOpportunity(
            title="Serrapilheira lança edital com R$ 3 milhões em apoio a cinco jovens cientistas",
            url="https://serrapilheira.org/edital-2026",
            source_id="serrapilheira", source_name="Instituto Serrapilheira", agency="Instituto Serrapilheira",
            scope="nacional", description="Apoio de R$ 3 milhões a cinco jovens cientistas. Inscrições até 15/02/2027.",
            major_agency=True,
        )
        e_serra = classify_opportunity(r_serra, self.profile, self.settings, today=self.today)
        self.assertEqual(e_serra.status, "aberto")
        self.assertEqual(e_serra.eligibility, ELIGIBILITY_PESQUISADOR)
        self.assertTrue(e_serra.partnership_info.lower().startswith("não"))

        r_pp = RawOpportunity(
            title="Programa Prioritário CAPDA/SUFRAMA — PPBio — Bioeconomia (Fluxo Contínuo)",
            url="https://www.gov.br/suframa/ppbio",
            source_id="suframa_capda", source_name="SUFRAMA", agency="PPBio / IDESAM (CAPDA/SUFRAMA)",
            scope="regional_am", description="Recursos Lei de Informática ZFM.", is_rolling=True,
            major_agency=True, extra_meta={"suframa_pp_active": True},
        )
        e_pp = classify_opportunity(r_pp, self.profile, self.settings, today=self.today)
        self.assertIn("idesam", e_pp.partnership_info.lower())

        # Descarbonização EMBRAPII 03/2026 não deve ser bloqueada, mas BASIC FUNDING Saúde deve ser
        from captacao_editais.relevance import detect_non_call
        r_descarb = RawOpportunity(
            title="Chamada Interna nº 03 para Projetos de Alto Impacto em Descarbonização e Circularidade nos Setores de Aço e Cimento – GIZ/IKI",
            url="https://embrapii.org.br/03", source_id="embrapii_chamadas", source_name="EMBRAPII",
            agency="EMBRAPII", scope="nacional", description="Biomassa e biocarvão.",
        )
        self.assertIsNone(detect_non_call(r_descarb, theme_score=30))
        r_saude = RawOpportunity(
            title="BASIC FUNDING ALLIANCE em Saúde",
            url="https://embrapii.org.br/saude", source_id="embrapii_chamadas", source_name="EMBRAPII",
            agency="EMBRAPII", scope="nacional", description="P&D em saúde.",
        )
        self.assertIsNotNone(detect_non_call(r_saude, theme_score=30))

    def test_clean_summary_text_never_cuts_mid_word(self) -> None:
        from captacao_editais.models import clean_summary_text

        ppbio = (
            "O Programa Prioritário de Bioeconomia (PPBio) é coordenado pelo Instituto de Conservação "
            "e Desenvolvimento Sustentável da Amazônia ( IDESAM), e possui a finalidade de captar recursos "
            "de investimentos em PD&I para geração de novos produtos, serviços e negócios voltados a "
            "Bioeconomia Amazônica. Possuindo as seguintes a brangências : Prospecção de princípios ativos "
            "e novos materiais a partir da biodiversidade amazônica; Biologia sintética, engenharia metabólica, "
            "nanobiotecnologia, biomimética e bioinformática; Processos, produtos e serviços destin"
        )
        cleaned = clean_summary_text(ppbio, max_chars=550)
        self.assertTrue(cleaned.endswith("Bioeconomia Amazônica."))
        self.assertIn("(IDESAM)", cleaned)
        self.assertNotIn("destin", cleaned)

        long_multi = (
            "Esta chamada financia projetos de bioeconomia e sistemas agroflorestais na Amazônia. " * 10
        ).strip()
        out_multi = clean_summary_text(long_multi, max_chars=400)
        self.assertLessEqual(len(out_multi), 400)
        self.assertTrue(out_multi.endswith("."))

        long_single = ("palavra " * 120).strip()
        out_single = clean_summary_text(long_single, max_chars=300)
        self.assertLessEqual(len(out_single), 300)
        self.assertTrue(out_single.endswith("…"))
        self.assertTrue(out_single[:-1].endswith("palavra"))

    def test_blocks_reimbursable_credit_lines_but_keeps_non_reimbursable_grants(self) -> None:
        from captacao_editais.relevance import detect_non_call, is_reimbursable_credit_text

        blocked_cases = [
            RawOpportunity(
                title="Fundo Clima - Indústria Verde",
                url="https://www.bndes.gov.br/wps/portal/site/home/financiamento/produto/fundo-clima",
                source_id="fundo_clima_bndes", source_name="Fundo Clima",
                agency="Fundo Clima / BNDES", scope="nacional",
                description="Financiamento de Inovação para indústria.",
            ),
            RawOpportunity(
                title="Fundo Clima Automático - Projetos de Investimento",
                url="https://www.bndes.gov.br/wps/portal/site/home/financiamento/produto/fundo-clima/auto",
                source_id="fundo_clima_bndes", source_name="Fundo Clima",
                agency="Fundo Clima / BNDES", scope="nacional",
                description="Financiamento Automático para empresas.",
            ),
            RawOpportunity(
                title="Desenvolvimento Urbano Resiliente e Sustentável",
                url="https://example.org/urbano",
                source_id="bndes_chamadas", source_name="BNDES",
                agency="BNDES", scope="nacional",
                description="Financiamento de infraestrutura urbana.",
            ),
            RawOpportunity(
                title="BNDES - Crédito Serviços 4.0",
                url="https://atlasdofomento.com.br/programas/credito-servicos-40",
                source_id="atlas_do_fomento", source_name="Atlas",
                agency="BNDES", scope="nacional",
                description="Linha de crédito para empresas.",
            ),
        ]
        for r in blocked_cases:
            self.assertTrue(is_reimbursable_credit_text(r.title, r.description, r.url), r.title)
            self.assertIsNotNone(detect_non_call(r, theme_score=30), r.title)

        allowed = RawOpportunity(
            title="Chamada Pública FINEP Subvenção Econômica Não Reembolsável em Bioeconomia",
            url="https://www.finep.gov.br/chamada/bioeconomia-2027",
            source_id="finep_chamadas", source_name="FINEP",
            agency="FINEP", scope="nacional",
            description="Recursos não reembolsáveis e subvenção econômica para projetos de bioeconomia na Amazônia.",
        )
        self.assertFalse(is_reimbursable_credit_text(allowed.title, allowed.description, allowed.url))
        self.assertIsNone(detect_non_call(allowed, theme_score=40))


if __name__ == "__main__":
    unittest.main()
