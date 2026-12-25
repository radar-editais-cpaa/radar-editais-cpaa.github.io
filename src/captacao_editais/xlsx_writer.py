from __future__ import annotations

import datetime as dt
import html
import re
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .dates import format_date_br
from .gemini_analyzer import clean_errata_note
from .models import CATEGORIES, Edital, SourceHealth
from .money import format_brl

# Remove caracteres de controle ilegais em XML 1.0
_XML_ILLEGAL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

EDITAL_HEADERS: List[str] = [
    "Prioridade",
    "Status / Novidade",
    "Urgência",
    "Prazo Final",
    "Dias Restantes",
    "Categoria",
    "Título do Edital",
    "Agência Financiadora",
    "Escopo",
    "Elegibilidade Embrapa CPAA",
    "Precisa de Parceria Externa?",
    "Grau de Aderência",
    "Modalidade / Tipo de Apoio",
    "Valor (Texto)",
    "Valor Global Est. (BRL)",
    "Valor/Projeto Est. (BRL)",
    "Resumo (O que financia)",
    "Observações / Erratas",
    "Link Oficial",
]

EDITAL_COL_WIDTHS: List[float] = [
    22, 16, 20, 20, 12, 34, 48, 28, 14, 28, 44, 16, 30, 28, 18, 18, 54, 30, 32,
]

# Style IDs para o gerador stdlib OOXML:
# 0 = default normal
# 1 = header Embrapa green (#006B3F) + white bold
# 2 = high value alert row (light amber/red #FFF1E6)
# 3 = urgent row (light red #FDE8E8)
# 4 = warning row (light yellow #FEF9C3)
# 5 = section / title banner (dark green #004D2C + white bold)
# 6 = hyperlink blue underline
# 7 = high value hyperlink (amber bg + blue underline)
# 8 = KPI label bold (soft green #E6F4EC)
# 9 = normal zebra row (#F8FAFC)
# 10 = currency BRL format (normal)
# 11 = currency BRL format (high value)
# 12 = bold text normal
# 13 = header alert red (#9B1C1C) + white bold


def _clean_xml(value: Any) -> str:
    if value is None:
        return ""
    text = str(value)
    text = _XML_ILLEGAL_RE.sub("", text)
    return html.escape(text, quote=True)


def _col_letter(idx_1based: int) -> str:
    result = ""
    n = idx_1based
    while n > 0:
        n, rem = divmod(n - 1, 26)
        result = chr(65 + rem) + result
    return result


def _edital_row_values(e: Edital) -> List[Any]:
    disp_title = (
        "{} ({})".format(e.title_pt.strip(), e.title)
        if e.title_pt and e.title_pt.strip().lower() != e.title.strip().lower()
        else e.title
    )
    partnership = (e.partnership_info or "").strip() or e.eligibility
    return [
        e.priority_badge,
        e.change_type,
        e.urgency_badge,
        e.deadline_text if e.deadline_text and e.deadline_text != "Não informado" else format_date_br(e.deadline_iso),
        e.days_remaining if e.days_remaining is not None else "",
        e.category,
        disp_title,
        e.agency,
        e.scope,
        e.eligibility,
        partnership,
        e.adherence,
        e.modality,
        e.value_text,
        round(e.global_value_brl, 2) if e.global_value_brl is not None else "",
        round(e.project_value_brl, 2) if e.project_value_brl is not None else "",
        e.summary,
        clean_errata_note(e.notes),
        e.canonical_url,
    ]


def _sort_editais(items: Sequence[Edital]) -> List[Edital]:
    return sorted(
        items,
        key=lambda e: (
            0 if e.is_high_value else (1 if e.needs_manual_review else 2),
            e.days_remaining if (e.days_remaining is not None and e.days_remaining >= 0) else 9999,
            -e.score,
            e.title.lower(),
        ),
    )


def _build_sheets_data(
    all_editais: List[Edital],
    source_health: List[SourceHealth],
    panorama_note: str,
    reference_date: str,
) -> List[Tuple[str, List[float], List[List[Tuple[Any, int]]], bool, Optional[str], List[Tuple[str, str]]]]:
    """Prepara estrutura tabular das 6 abas (usada tanto pelo openpyxl quanto pelo stdlib)."""
    open_items = _sort_editais([e for e in all_editais if e.status == "aberto"])
    high_value_items = _sort_editais([e for e in open_items if e.is_high_value])
    manual_review_items = _sort_editais([e for e in open_items if e.needs_manual_review])
    closed_items = sorted(
        [e for e in all_editais if e.status == "encerrado"],
        key=lambda e: e.deadline_iso or "",
        reverse=True,
    )
    discarded_items = sorted(
        [e for e in all_editais if e.status in ("descartado", "inelegivel")],
        key=lambda e: (e.status, e.exclusion_reason.lower(), e.title.lower()),
    )

    fapeam_open = [e for e in open_items if "fapeam" in e.agency.lower() or "fapeam" in " ".join(e.sources).lower()]
    suframa_open = [e for e in open_items if any(k in (e.agency + " " + e.title).lower() for k in ("suframa", "capda", "ppbio", "ppfrh", "ppi 4.0", "idesam", "cits"))]

    # --- Aba 1: Resumo & Alertas ---
    resumo_rows: List[List[Tuple[Any, int]]] = [
        [("PAINEL DE CAPTAÇÃO DE EDITAIS — EMBRAPA AMAZÔNIA OCIDENTAL (MANAUS/AM)", 5), ("", 5), ("", 5), ("", 5)],
        [("Data de geração:", 8), (reference_date, 0), ("Recorte:", 8), ("Manaus/AM, Região Norte, Nacional e Internacional", 0)],
        [("", 0), ("", 0), ("", 0), ("", 0)],
        [("INDICADOR", 1), ("QUANTIDADE", 1), ("DESTAQUE / DETALHE", 1), ("", 1)],
        [("Editais abertos elegíveis / em análise", 0), (len(open_items), 12), ("Deduplicados em 3 níveis (URL + Código + Título)", 0), ("", 0)],
        [("🚨 PRIORIDADE MÁXIMA (≥ R$ 1 Milhão)", 2), (len(high_value_items), 2), ("Ver aba 'PRIORIDADE >= 1M' — nunca descartados", 2), ("", 2)],
        [("⚠️ Revisão Manual (Alto Valor / Sem Orçamento)", 4), (len(manual_review_items), 4), ("Ver aba 'Revisao Alto Valor'", 4), ("", 4)],
        [("Novos nesta execução", 0), (sum(1 for e in open_items if e.change_type == "NOVO"), 0), ("Detectados pela primeira vez no banco SQLite", 0), ("", 0)],
        [("Prazo prorrogado", 0), (sum(1 for e in open_items if e.change_type == "PRORROGADO"), 0), ("Data final estendida em relação à coleta anterior", 0), ("", 0)],
        [("Urgentes (≤ 15 dias)", 3), (sum(1 for e in open_items if e.days_remaining is not None and 0 <= e.days_remaining <= 15), 3), ("Atenção imediata para submissão / articulação", 3), ("", 3)],
        [("Editais encerrados (histórico)", 0), (len(closed_items), 0), ("Arquivados na aba 'Encerrados'", 0), ("", 0)],
        [("", 0), ("", 0), ("", 0), ("", 0)],
        [("DISTRIBUIÇÃO POR CATEGORIA DE PESQUISA", 1), ("ABERTOS", 1), ("≥ R$ 1M", 1), ("INTERNACIONAIS", 1)],
    ]
    for cat in CATEGORIES:
        c_open = [e for e in open_items if e.category == cat]
        c_hv = sum(1 for e in c_open if e.is_high_value)
        c_int = sum(1 for e in c_open if e.scope == "internacional")
        resumo_rows.append([(cat, 0), (len(c_open), 0), (c_hv, 2 if c_hv > 0 else 0), (c_int, 0)])

    resumo_rows.append([("", 0), ("", 0), ("", 0), ("", 0)])
    resumo_rows.append([("PANORAMA REGIONAL: FAPEAM & CAPDA / SUFRAMA", 5), ("", 5), ("", 5), ("", 5)])
    resumo_rows.append([
        ("FAPEAM (Amazonas)", 8),
        (len(fapeam_open), 12),
        ("; ".join(e.title[:70] for e in fapeam_open[:4]) if fapeam_open else "Nenhuma chamada estadual isolada encontrada nesta coleta.", 0),
        ("", 0),
    ])
    resumo_rows.append([
        ("CAPDA / SUFRAMA (PPBio, PPI, PPFP)", 8),
        (len(suframa_open), 12),
        (panorama_note if not suframa_open else "; ".join(e.title[:70] for e in suframa_open[:4]), 0),
        ("", 0),
    ])
    del source_health  # diagnósticos técnicos ficam apenas no CLI (doctor/sources)

    def _build_edital_sheet(
        sheet_items: List[Edital],
        header_style: int = 1,
        group_by_category: bool = False,
    ) -> Tuple[List[List[Tuple[Any, int]]], List[Tuple[str, str]]]:
        rows: List[List[Tuple[Any, int]]] = [[(h, header_style) for h in EDITAL_HEADERS]]
        hyperlinks: List[Tuple[str, str]] = []

        def _append_edital(e: Edital, row_idx_1based: int, zebra: bool) -> None:
            vals = _edital_row_values(e)
            if e.is_high_value:
                base_style = 2
            elif e.days_remaining is not None and 0 <= e.days_remaining <= 15:
                base_style = 3
            elif e.days_remaining is not None and 0 <= e.days_remaining <= 30:
                base_style = 4
            elif zebra:
                base_style = 9
            else:
                base_style = 0

            row_cells: List[Tuple[Any, int]] = []
            link_col_idx = len(EDITAL_HEADERS) - 1
            for c_idx, val in enumerate(vals):
                style = base_style
                if c_idx in (14, 15) and isinstance(val, (int, float)):
                    style = 11 if e.is_high_value else 10
                elif c_idx == link_col_idx and isinstance(val, str) and val.startswith(("http://", "https://")):
                    style = 7 if e.is_high_value else 6
                    ref = "{}{}".format(_col_letter(c_idx + 1), row_idx_1based)
                    hyperlinks.append((ref, val))
                    val = "Abrir Edital"
                row_cells.append((val, style))
            rows.append(row_cells)

        if group_by_category:
            for cat in CATEGORIES:
                cat_items = _sort_editais([e for e in sheet_items if e.category == cat])
                if not cat_items:
                    continue
                banner = [(cat + " ({} editais)".format(len(cat_items)), 5)] + [("", 5)] * (len(EDITAL_HEADERS) - 1)
                rows.append(banner)
                for i, e in enumerate(cat_items):
                    _append_edital(e, len(rows) + 1, i % 2 == 1)
            # Itens em categoria fora da lista padrão (segurança)
            others = [e for e in sheet_items if e.category not in CATEGORIES]
            if others:
                banner = [("Outras Oportunidades ({} editais)".format(len(others)), 5)] + [("", 5)] * (len(EDITAL_HEADERS) - 1)
                rows.append(banner)
                for i, e in enumerate(others):
                    _append_edital(e, len(rows) + 1, i % 2 == 1)
        else:
            for i, e in enumerate(sheet_items):
                _append_edital(e, len(rows) + 1, i % 2 == 1)
        return rows, hyperlinks

    hv_rows, hv_links = _build_edital_sheet(high_value_items, header_style=13)
    open_rows, open_links = _build_edital_sheet(open_items, header_style=1)
    cat_rows, cat_links = _build_edital_sheet(open_items, header_style=1, group_by_category=True)
    rev_rows, rev_links = _build_edital_sheet(manual_review_items, header_style=13)
    cls_rows, cls_links = _build_edital_sheet(closed_items, header_style=1)
    disc_rows, disc_links = _build_edital_sheet(discarded_items, header_style=1)

    last_col = _col_letter(len(EDITAL_HEADERS))
    return [
        ("Resumo & Alertas", [44, 16, 56, 36], resumo_rows, False, None, []),
        ("PRIORIDADE >= 1M", EDITAL_COL_WIDTHS, hv_rows, True, "A1:{}1".format(last_col), hv_links),
        ("Todos Abertos", EDITAL_COL_WIDTHS, open_rows, True, "A1:{}1".format(last_col), open_links),
        ("Por Categoria", EDITAL_COL_WIDTHS, cat_rows, True, None, cat_links),
        ("Revisao Alto Valor", EDITAL_COL_WIDTHS, rev_rows, True, "A1:{}1".format(last_col), rev_links),
        ("Encerrados", EDITAL_COL_WIDTHS, cls_rows, True, "A1:{}1".format(last_col), cls_links),
        ("Descartados", EDITAL_COL_WIDTHS, disc_rows, True, "A1:{}1".format(last_col), disc_links),
    ]


def _styles_xml() -> str:
    return """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
  <numFmts count="1">
    <numFmt numFmtId="164" formatCode="&quot;R$&quot; #,##0.00"/>
  </numFmts>
  <fonts count="6">
    <font><sz val="10"/><name val="Calibri"/><color rgb="FF1F2937"/></font>
    <font><b/><sz val="10"/><name val="Calibri"/><color rgb="FFFFFFFF"/></font>
    <font><b/><sz val="11"/><name val="Calibri"/><color rgb="FFFFFFFF"/></font>
    <font><u/><sz val="10"/><name val="Calibri"/><color rgb="FF0563C1"/></font>
    <font><b/><sz val="10"/><name val="Calibri"/><color rgb="FF1F2937"/></font>
    <font><b/><sz val="10"/><name val="Calibri"/><color rgb="FF9B1C1C"/></font>
  </fonts>
  <fills count="9">
    <fill><patternFill patternType="none"/></fill>
    <fill><patternFill patternType="gray125"/></fill>
    <fill><patternFill patternType="solid"><fgColor rgb="FF006B3F"/></patternFill></fill>
    <fill><patternFill patternType="solid"><fgColor rgb="FFFFF1E6"/></patternFill></fill>
    <fill><patternFill patternType="solid"><fgColor rgb="FFFDE8E8"/></patternFill></fill>
    <fill><patternFill patternType="solid"><fgColor rgb="FFFEF9C3"/></patternFill></fill>
    <fill><patternFill patternType="solid"><fgColor rgb="FF004D2C"/></patternFill></fill>
    <fill><patternFill patternType="solid"><fgColor rgb="FFE6F4EC"/></patternFill></fill>
    <fill><patternFill patternType="solid"><fgColor rgb="FFF8FAFC"/></patternFill></fill>
  </fills>
  <borders count="2">
    <border><left/><right/><top/><bottom/><diagonal/></border>
    <border>
      <left style="thin"><color rgb="FFD1D5DB"/></left>
      <right style="thin"><color rgb="FFD1D5DB"/></right>
      <top style="thin"><color rgb="FFD1D5DB"/></top>
      <bottom style="thin"><color rgb="FFD1D5DB"/></bottom>
      <diagonal/>
    </border>
  </borders>
  <cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>
  <cellXfs count="14">
    <xf numFmtId="0" fontId="0" fillId="0" borderId="1" applyBorder="1" applyAlignment="1"><alignment vertical="top" wrapText="1"/></xf>
    <xf numFmtId="0" fontId="1" fillId="2" borderId="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment vertical="center" wrapText="1"/></xf>
    <xf numFmtId="0" fontId="0" fillId="3" borderId="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment vertical="top" wrapText="1"/></xf>
    <xf numFmtId="0" fontId="0" fillId="4" borderId="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment vertical="top" wrapText="1"/></xf>
    <xf numFmtId="0" fontId="0" fillId="5" borderId="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment vertical="top" wrapText="1"/></xf>
    <xf numFmtId="0" fontId="2" fillId="6" borderId="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment vertical="center" wrapText="1"/></xf>
    <xf numFmtId="0" fontId="3" fillId="0" borderId="1" applyFont="1" applyBorder="1" applyAlignment="1"><alignment vertical="top" wrapText="1"/></xf>
    <xf numFmtId="0" fontId="3" fillId="3" borderId="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment vertical="top" wrapText="1"/></xf>
    <xf numFmtId="0" fontId="4" fillId="7" borderId="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment vertical="center" wrapText="1"/></xf>
    <xf numFmtId="0" fontId="0" fillId="8" borderId="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment vertical="top" wrapText="1"/></xf>
    <xf numFmtId="164" fontId="0" fillId="0" borderId="1" applyNumberFormat="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="top"/></xf>
    <xf numFmtId="164" fontId="4" fillId="3" borderId="1" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="top"/></xf>
    <xf numFmtId="0" fontId="4" fillId="0" borderId="1" applyFont="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center"/></xf>
    <xf numFmtId="0" fontId="1" fillId="4" borderId="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment vertical="center" wrapText="1"/></xf>
  </cellXfs>
</styleSheet>""".replace(
        '<xf numFmtId="0" fontId="1" fillId="4"',
        '<xf numFmtId="0" fontId="5" fillId="4"',
    )


def _sheet_xml(
    widths: List[float],
    rows: List[List[Tuple[Any, int]]],
    freeze_header: bool,
    autofilter_ref: Optional[str],
    hyperlinks: List[Tuple[str, str]],
) -> Tuple[str, Optional[str]]:
    parts = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">',
    ]
    if freeze_header:
        parts.append(
            '<sheetViews><sheetView workbookViewId="0">'
            '<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/>'
            '</sheetView></sheetViews>'
        )
    parts.append('<cols>')
    for idx, w in enumerate(widths, start=1):
        parts.append('<col min="{0}" max="{0}" width="{1:.1f}" customWidth="1"/>'.format(idx, w))
    parts.append('</cols><sheetData>')

    for r_idx, row in enumerate(rows, start=1):
        ht = ' ht="24" customHeight="1"' if r_idx == 1 else ''
        parts.append('<row r="{}"{}>'.format(r_idx, ht))
        for c_idx, (val, style_id) in enumerate(row, start=1):
            ref = "{}{}".format(_col_letter(c_idx), r_idx)
            if val is None or val == "":
                parts.append('<c r="{}" s="{}"/>'.format(ref, style_id))
            elif isinstance(val, (int, float)) and not isinstance(val, bool):
                parts.append('<c r="{}" s="{}"><v>{}</v></c>'.format(ref, style_id, val))
            else:
                parts.append(
                    '<c r="{}" t="inlineStr" s="{}"><is><t xml:space="preserve">{}</t></is></c>'.format(
                        ref, style_id, _clean_xml(val)
                    )
                )
        parts.append('</row>')

    parts.append('</sheetData>')
    if autofilter_ref:
        parts.append('<autoFilter ref="{}"/>'.format(autofilter_ref))

    rels_xml: Optional[str] = None
    if hyperlinks:
        parts.append('<hyperlinks>')
        rel_lines = [
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">',
        ]
        for h_idx, (ref, url) in enumerate(hyperlinks, start=1):
            rid = "rId{}".format(h_idx)
            parts.append('<hyperlink ref="{}" r:id="{}"/>'.format(ref, rid))
            rel_lines.append(
                '<Relationship Id="{}" '
                'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink" '
                'Target="{}" TargetMode="External"/>'.format(rid, _clean_xml(url))
            )
        parts.append('</hyperlinks>')
        rel_lines.append('</Relationships>')
        rels_xml = "".join(rel_lines)

    parts.append('</worksheet>')
    return "".join(parts), rels_xml


def _write_xlsx_stdlib(
    output_path: Path,
    sheets_data: List[Tuple[str, List[float], List[List[Tuple[Any, int]]], bool, Optional[str], List[Tuple[str, str]]]],
) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    sheet_count = len(sheets_data)

    content_types = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">',
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>',
        '<Default Extension="xml" ContentType="application/xml"/>',
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>',
        '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>',
    ]
    for i in range(1, sheet_count + 1):
        content_types.append(
            '<Override PartName="/xl/worksheets/sheet{}.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'.format(i)
        )
    content_types.append('</Types>')

    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
        '</Relationships>'
    )

    wb_parts = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>',
    ]
    wb_rels = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">',
    ]
    for i, (sheet_name, _w, _r, _f, _af, _hl) in enumerate(sheets_data, start=1):
        wb_parts.append(
            '<sheet name="{}" sheetId="{}" r:id="rId{}"/>'.format(_clean_xml(sheet_name[:31]), i, i)
        )
        wb_rels.append(
            '<Relationship Id="rId{0}" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
            'Target="worksheets/sheet{0}.xml"/>'.format(i)
        )
    wb_rels.append(
        '<Relationship Id="rId{}" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" '
        'Target="styles.xml"/>'.format(sheet_count + 1)
    )
    wb_parts.append('</sheets></workbook>')
    wb_rels.append('</Relationships>')

    with zipfile.ZipFile(str(output_path), "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", "".join(content_types))
        zf.writestr("_rels/.rels", root_rels)
        zf.writestr("xl/workbook.xml", "".join(wb_parts))
        zf.writestr("xl/_rels/workbook.xml.rels", "".join(wb_rels))
        zf.writestr("xl/styles.xml", _styles_xml())

        for i, (_name, widths, rows, freeze, autofilter, hyperlinks) in enumerate(sheets_data, start=1):
            ws_xml, ws_rels = _sheet_xml(widths, rows, freeze, autofilter, hyperlinks)
            zf.writestr("xl/worksheets/sheet{}.xml".format(i), ws_xml)
            if ws_rels:
                zf.writestr("xl/worksheets/_rels/sheet{}.xml.rels".format(i), ws_rels)


def _write_xlsx_openpyxl(
    output_path: Path,
    sheets_data: List[Tuple[str, List[float], List[List[Tuple[Any, int]]], bool, Optional[str], List[Tuple[str, str]]]],
) -> None:
    import openpyxl  # type: ignore
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side  # type: ignore

    wb = openpyxl.Workbook()
    default_ws = wb.active
    wb.remove(default_ws)

    thin = Side(style="thin", color="D1D5DB")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    style_map = {
        0: (Font(name="Calibri", size=10, color="1F2937"), PatternFill("solid", fgColor="FFFFFF"), Alignment(vertical="top", wrap_text=True)),
        1: (Font(name="Calibri", size=10, bold=True, color="FFFFFF"), PatternFill("solid", fgColor="006B3F"), Alignment(vertical="center", wrap_text=True)),
        2: (Font(name="Calibri", size=10, color="1F2937"), PatternFill("solid", fgColor="FFF1E6"), Alignment(vertical="top", wrap_text=True)),
        3: (Font(name="Calibri", size=10, color="1F2937"), PatternFill("solid", fgColor="FDE8E8"), Alignment(vertical="top", wrap_text=True)),
        4: (Font(name="Calibri", size=10, color="1F2937"), PatternFill("solid", fgColor="FEF9C3"), Alignment(vertical="top", wrap_text=True)),
        5: (Font(name="Calibri", size=11, bold=True, color="FFFFFF"), PatternFill("solid", fgColor="004D2C"), Alignment(vertical="center", wrap_text=True)),
        6: (Font(name="Calibri", size=10, underline="single", color="0563C1"), PatternFill("solid", fgColor="FFFFFF"), Alignment(vertical="top", wrap_text=True)),
        7: (Font(name="Calibri", size=10, underline="single", color="0563C1"), PatternFill("solid", fgColor="FFF1E6"), Alignment(vertical="top", wrap_text=True)),
        8: (Font(name="Calibri", size=10, bold=True, color="1F2937"), PatternFill("solid", fgColor="E6F4EC"), Alignment(vertical="center", wrap_text=True)),
        9: (Font(name="Calibri", size=10, color="1F2937"), PatternFill("solid", fgColor="F8FAFC"), Alignment(vertical="top", wrap_text=True)),
        10: (Font(name="Calibri", size=10, color="1F2937"), PatternFill("solid", fgColor="FFFFFF"), Alignment(horizontal="right", vertical="top")),
        11: (Font(name="Calibri", size=10, bold=True, color="1F2937"), PatternFill("solid", fgColor="FFF1E6"), Alignment(horizontal="right", vertical="top")),
        12: (Font(name="Calibri", size=10, bold=True, color="1F2937"), PatternFill("solid", fgColor="FFFFFF"), Alignment(horizontal="center", vertical="center")),
        13: (Font(name="Calibri", size=10, bold=True, color="9B1C1C"), PatternFill("solid", fgColor="FDE8E8"), Alignment(vertical="center", wrap_text=True)),
    }

    for sheet_name, widths, rows, freeze, autofilter, hyperlinks in sheets_data:
        ws = wb.create_sheet(title=sheet_name[:31])
        link_dict = dict(hyperlinks)
        for r_idx, row in enumerate(rows, start=1):
            for c_idx, (val, sid) in enumerate(row, start=1):
                cell = ws.cell(row=r_idx, column=c_idx, value=val if val != "" else None)
                font, fill, align = style_map.get(sid, style_map[0])
                cell.font = font
                cell.fill = fill
                cell.alignment = align
                cell.border = border
                if sid in (10, 11):
                    cell.number_format = '"R$" #,##0.00'
                ref = "{}{}".format(_col_letter(c_idx), r_idx)
                if ref in link_dict:
                    cell.hyperlink = link_dict[ref]
        for idx, w in enumerate(widths, start=1):
            ws.column_dimensions[_col_letter(idx)].width = w
        if freeze:
            ws.freeze_panes = "A2"
        if autofilter:
            ws.auto_filter.ref = autofilter

    output_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(str(output_path))


def write_xlsx_workbook(
    output_path: Path,
    editais: List[Edital],
    source_health: List[SourceHealth],
    panorama_note: str,
    reference_date: Optional[str] = None,
) -> Path:
    ref_date = reference_date or dt.date.today().strftime("%d/%m/%Y")
    sheets_data = _build_sheets_data(editais, source_health, panorama_note, ref_date)
    try:
        import openpyxl  # type: ignore  # noqa: F401
        _write_xlsx_openpyxl(output_path, sheets_data)
    except ImportError:
        _write_xlsx_stdlib(output_path, sheets_data)
    return output_path
