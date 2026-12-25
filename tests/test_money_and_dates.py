from __future__ import annotations

import datetime as dt
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from captacao_editais.dates import compute_urgency_badge, extract_deadline, parse_single_date
from captacao_editais.money import extract_money_info, is_high_value


class TestMoneyAndDates(unittest.TestCase):
    def test_brl_millions_and_range(self) -> None:
        info = extract_money_info("R$ 100 milhões globais; R$ 3 milhões a R$ 15 milhões por projeto")
        self.assertEqual(info.currency, "BRL")
        self.assertAlmostEqual(info.global_value_brl or 0, 100_000_000.0)
        self.assertAlmostEqual(info.project_value_brl or 0, 15_000_000.0)
        self.assertTrue(is_high_value(info.max_value_brl))

    def test_eur_conversion_high_value(self) -> None:
        info = extract_money_info("Orçamento indicativo global de até € 40.000.000,00")
        self.assertEqual(info.currency, "EUR")
        self.assertGreater(info.max_value_brl or 0, 200_000_000.0)
        self.assertTrue(is_high_value(info.max_value_brl))

    def test_usd_conversion(self) -> None:
        info = extract_money_info("Total funding USD 2 million", fx_rates={"BRL": 1.0, "USD": 5.8})
        self.assertAlmostEqual(info.max_value_brl or 0, 11_600_000.0)
        self.assertTrue(is_high_value(info.max_value_brl))

    def test_below_one_million(self) -> None:
        info = extract_money_info("Teto de até R$ 200.000,00 por projeto")
        self.assertFalse(is_high_value(info.max_value_brl))

    def test_pt_br_and_en_dates(self) -> None:
        self.assertEqual(parse_single_date("02 de dezembro de 2026"), "2026-12-02")
        self.assertEqual(parse_single_date("31/03/2027"), "2027-03-31")
        self.assertEqual(parse_single_date("March 15, 2027"), "2027-03-15")
        self.assertEqual(parse_single_date("03/15/2027", prefer_mdy=True), "2027-03-15")

    def test_rolling_deadline(self) -> None:
        iso, label, rolling = extract_deadline("Fluxo contínuo até 30 de abril de 2027, às 17h")
        self.assertTrue(rolling)
        self.assertEqual(iso, "2027-04-30")
        self.assertIn("Fluxo contínuo", label)

    def test_date_range_uses_end_date_and_far_future_sentinel(self) -> None:
        iso1, lbl1, roll1 = extract_deadline("Inscrições: 26/11/2026 a 02/03/2027 Chamada Pública CNPq/MCTI Nº 36/2026")
        self.assertEqual(iso1, "2027-03-02")
        self.assertEqual(lbl1, "02/03/2027")
        self.assertFalse(roll1)

        iso2, _lbl2, _roll2 = extract_deadline("Inscrições: 03/09/2026 a 31/03/2027 Chamada CNPq PQ")
        self.assertEqual(iso2, "2027-03-31")

        # Espaço acidental antes da barra (como na Chamada CNPq 40/2026: "21 /12/2026 a 15/02/2027")
        iso4, lbl4, roll4 = extract_deadline("Chamada Inscrições: 21 /12/2026 a 15/02/2027")
        self.assertEqual(iso4, "2027-02-15")
        self.assertEqual(lbl4, "15/02/2027")
        self.assertFalse(roll4)

        # Ano sentinela (ex.: 10/05/2076 do Grants.gov) vira fluxo contínuo sem deadline_iso
        iso3, lbl3, roll3 = extract_deadline("Closing date: 10/05/2076")
        self.assertIsNone(iso3)
        self.assertEqual(lbl3, "Fluxo contínuo")
        self.assertTrue(roll3)

    def test_urgency_badges(self) -> None:
        today = dt.date(2026, 12, 22)
        days, badge = compute_urgency_badge("2026-12-30", today=today)
        self.assertEqual(days, 8)
        self.assertIn("URGENTE", badge)

        days2, badge2 = compute_urgency_badge("2027-01-15", today=today)
        self.assertEqual(days2, 24)
        self.assertIn("ATENÇÃO", badge2)

        days3, badge3 = compute_urgency_badge("2026-12-01", today=today)
        self.assertLess(days3 or 0, 0)
        self.assertIn("ENCERRADO", badge3)

    def test_eu_budget_overview_parser(self) -> None:
        from captacao_editais.money import parse_eu_budget_overview

        raw = (
            'EUR {"budgetYearsColumns":["2027"],"budgetTopicActionMap":{'
            '"115915":[{"action":"HORIZON-NATURE-2027-02-05 - HORIZON-RIA","expectedGrants":3,'
            '"minContribution":5000000,"maxContribution":6000000,"budgetYearMap":{"2027":"16000000"},'
            '"deadlineDates":["2027-01-14"]}],'
            '"115913":[{"action":"HORIZON-NATURE-2027-02-03 - HORIZON-CSA","expectedGrants":1,'
            '"minContribution":4000000,"maxContribution":4000000,"budgetYearMap":{"2027":"4000000"},'
            '"deadlineDates":["2027-01-14"]}]}}'
        )
        # Match específico por topic_id
        res = parse_eu_budget_overview(raw, topic_id="HORIZON-NATURE-2027-02-05", fx_rates={"EUR": 6.2})
        self.assertIsNotNone(res)
        disp, g_brl, p_brl, dl = res  # type: ignore
        self.assertEqual(disp, "€ 16,0 mi globais (€ 5,0 mi a € 6,0 mi / projeto — 3 projetos)")
        self.assertAlmostEqual(g_brl, 16_000_000 * 6.2)
        self.assertAlmostEqual(p_brl, 6_000_000 * 6.2)
        self.assertEqual(dl, "2027-01-14")

        # Fallback agregando o mapa inteiro
        res_all = parse_eu_budget_overview(raw, topic_id="", fx_rates={"EUR": 6.2})
        self.assertIsNotNone(res_all)
        disp_all, g_brl_all, _p_all, _dl_all = res_all  # type: ignore
        self.assertIn("€ 20,0 mi globais", disp_all)
        self.assertAlmostEqual(g_brl_all, 20_000_000 * 6.2)

        # extract_money_info também delega para o parser estruturado
        info = extract_money_info(raw, fx_rates={"BRL": 1.0, "EUR": 6.2})
        self.assertEqual(info.currency, "EUR")
        self.assertNotIn("budgetTopicActionMap", info.display_text)
        self.assertIn("€ 20,0 mi globais", info.display_text)


if __name__ == "__main__":
    unittest.main()
