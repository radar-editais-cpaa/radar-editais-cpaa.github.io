from __future__ import annotations

import json
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from captacao_editais.models import Edital, RawOpportunity
from captacao_editais.pipeline import _build_open_diff_report, load_project_configs, run_pipeline
from captacao_editais.classifier import classify_opportunity
from captacao_editais.storage import EditalStorage


class TestEndToEndPipeline(unittest.TestCase):
    def test_full_offline_pipeline_and_rerun_dedup_and_extension(self) -> None:
        demo_dir = ROOT / "tests" / "fixtures" / "demo_pack"
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            db_path = tmp_path / "editais.db"
            out_dir = tmp_path / "output"

            stats1, paths1, editais1 = run_pipeline(
                project_root=ROOT,
                db_path=db_path,
                output_dir=out_dir,
                offline_dir=demo_dir,
                use_ai=False,
                sync_sheets=False,
                verbose=False,
            )

            # Verifica saídas criadas
            for key in ("painel", "xlsx", "md", "html_estatico", "csv", "sheets_json"):
                self.assertTrue(paths1[key].is_file(), "Faltou saída: {}".format(key))

            painel_txt = paths1["painel"].read_text(encoding="utf-8")
            self.assertIn('id="searchInput"', painel_txt)
            self.assertIn('id="agencyPills"', painel_txt)
            self.assertIn('id="editais-data"', painel_txt)
            self.assertIn("Precisa de parceria além da Embrapa?", painel_txt)
            # Pré-renderização estática: cards e contadores já presentes no HTML sem depender de JS
            self.assertIn('<article class="card', painel_txt)
            self.assertNotIn('<span class="kpi-num" id="kpiOpenNum">0</span>', painel_txt)
            self.assertNotIn('<div id="cardsList"></div>', painel_txt)
            self.assertIn('id="noJsBanner"', painel_txt)
            self.assertNotIn("Saúde das Fontes", painel_txt)
            self.assertNotIn("Descartados (Auditoria)", painel_txt)
            self.assertNotIn("HTTP 404", painel_txt)
            self.assertNotIn("Analisado por", painel_txt)

            # Nenhum FAPERO/FAPESPA/graduação entre os abertos
            open_items = [e for e in editais1 if e.status == "aberto"]
            open_titles_blob = " ".join(e.title.lower() + " " + e.agency.lower() for e in open_items)
            self.assertNotIn("fapero", open_titles_blob)
            self.assertNotIn("fapespa", open_titles_blob)
            self.assertNotIn("intercâmbio de graduação", open_titles_blob)

            # FOREST 2026 deve ter sido deduplicado em apenas 1 registro
            forest_matches = [e for e in open_items if "forest 2026" in e.title.lower()]
            self.assertEqual(len(forest_matches), 1)
            self.assertIn("CONFAP", " ".join(forest_matches[0].sources))
            self.assertIn("FAPEAM", " ".join(forest_matches[0].sources))

            # Deve haver editais >= R$ 1M e pelo menos 1 em revisão alto valor (FINEP Infra sem valor)
            self.assertGreaterEqual(stats1.high_value_open, 4)
            self.assertGreaterEqual(stats1.manual_review_items, 1)

            # Valida integridade estrutural do .xlsx (ZIP + XML + 6 abas)
            xlsx_path = paths1["xlsx"]
            self.assertTrue(zipfile.is_zipfile(str(xlsx_path)))
            with zipfile.ZipFile(str(xlsx_path), "r") as zf:
                bad = zf.testzip()
                self.assertIsNone(bad)
                wb_xml = zf.read("xl/workbook.xml").decode("utf-8")
                root_el = ET.fromstring(wb_xml)
                ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
                sheet_names = [el.attrib["name"] for el in root_el.findall(".//m:sheet", ns)]
                self.assertEqual(len(sheet_names), 7)
                self.assertIn("PRIORIDADE >= 1M", sheet_names)
                self.assertIn("Revisao Alto Valor", sheet_names)
                self.assertIn("Descartados", sheet_names)
                for member in zf.namelist():
                    if member.endswith(".xml") or member.endswith(".rels"):
                        ET.fromstring(zf.read(member))
                sheet1_xml = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")
                self.assertNotIn("SAÚDE DAS FONTES MONITORADAS", sheet1_xml)
                self.assertNotIn("HTTP 404", sheet1_xml)

            # Valida boletim HTML interativo e Markdown
            html_txt = paths1["painel"].read_text(encoding="utf-8")
            md_txt = paths1["md"].read_text(encoding="utf-8")
            self.assertIn("ALERTA PRIORITÁRIO", html_txt)
            self.assertIn('id="searchInput"', html_txt)
            self.assertIn('id="scopeButtons"', html_txt)
            self.assertIn('id="agencyPills"', html_txt)
            self.assertIn('id="themePills"', html_txt)
            self.assertIn("FAPEAM", html_txt)
            self.assertIn("SUFRAMA", html_txt)
            self.assertNotIn("FAPERO Nº 09/2026", html_txt)
            self.assertIn("ALERTA PRIORITÁRIO", md_txt)
            self.assertIn("FAPEAM", md_txt)

            # Valida payload Google Sheets JSON
            sheets_data = json.loads(paths1["sheets_json"].read_text(encoding="utf-8"))
            self.assertEqual(len(sheets_data["priority_1m"]), stats1.high_value_open)

            # 2ª execução idêntica -> ZERO duplicatas e ZERO novos
            stats2, _paths2, editais2 = run_pipeline(
                project_root=ROOT,
                db_path=db_path,
                output_dir=out_dir,
                offline_dir=demo_dir,
                use_ai=False,
                sync_sheets=False,
                verbose=False,
            )
            self.assertEqual(stats2.new_items, 0)
            self.assertEqual(len(editais2), len(editais1))

            # Simula prorrogação de prazo -> deve detectar PRORROGADO
            settings, profile, _ = load_project_configs(ROOT)
            storage = EditalStorage(db_path)
            try:
                extended = classify_opportunity(
                    RawOpportunity(
                        title="Chamada Pública FINEP/MDA – Cooperamais Tecnologia: ICT",
                        url="https://www.finep.gov.br/chamada-publica/cooperamais-ict-2026",
                        source_id="finep_chamadas",
                        source_name="FINEP — Chamadas Públicas",
                        agency="FINEP / MDA",
                        scope="nacional",
                        description="Prazo prorrogado para 15 de fevereiro de 2027. R$ 100 milhões globais.",
                        deadline_iso="2027-02-15",
                        deadline_text="15 de fevereiro de 2027",
                        major_agency=True,
                    ),
                    profile,
                    settings,
                )
                saved, counts = storage.upsert_batch([extended])
                self.assertEqual(counts["extended"], 1)
                self.assertEqual(saved[0].change_type, "PRORROGADO")
            finally:
                storage.close()

    def test_open_diff_report_tracks_entered_left_and_extended(self) -> None:
        old_kept = Edital(
            uid="u1", canonical_url="https://example.org/1", call_code="c1",
            title="Edital Prorrogado", agency="CNPq", status="aberto",
            value_text="R$ 2 milhões", deadline_text="10/02/2027",
        )
        old_removed = Edital(
            uid="u2", canonical_url="https://example.org/2", call_code="c2",
            title="Chamada Ruído Descartada", agency="CAPES", status="aberto",
            value_text="R$ 500 mil", deadline_text="20/02/2027",
        )
        prev_open = {"u1": old_kept, "u2": old_removed}

        new_kept = Edital(
            uid="u1", canonical_url="https://example.org/1", call_code="c1",
            title="Edital Prorrogado", agency="CNPq", status="aberto",
            value_text="R$ 2 milhões", deadline_text="28/02/2027",
            change_type="PRORROGADO",
        )
        new_removed = Edital(
            uid="u2", canonical_url="https://example.org/2", call_code="c2",
            title="Chamada Ruído Descartada", agency="CAPES", status="descartado",
            exclusion_reason="Fora do escopo de pesquisa da Embrapa CPAA.",
        )
        new_entered = Edital(
            uid="u3", canonical_url="https://example.org/3", call_code="c3",
            title="Novo Edital Bioeconomia", agency="FINEP", status="aberto",
            value_text="R$ 10 milhões", deadline_text="30/04/2027",
        )

        lines, md = _build_open_diff_report(prev_open, [new_kept, new_removed, new_entered])
        joined_lines = "\n".join(lines)
        self.assertIn("2 -> 2", joined_lines)
        self.assertIn("Novo Edital Bioeconomia", joined_lines)
        self.assertIn("Chamada Ruído Descartada", joined_lines)
        self.assertIn("Fora do escopo de pesquisa da Embrapa CPAA.", joined_lines)
        self.assertIn("Edital Prorrogado", joined_lines)
        self.assertIn("28/02/2027", joined_lines)

        self.assertIn("+ Entraram nos abertos (1)", md)
        self.assertIn("- Saíram dos abertos (1)", md)
        self.assertIn("~ Prorrogados (1)", md)
        self.assertIn("Fora do escopo de pesquisa da Embrapa CPAA.", md)


if __name__ == "__main__":
    unittest.main()
