from __future__ import annotations

import csv
import datetime as dt
import html
import json
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional

from .dashboard import generate_interactive_dashboard
from .dates import format_date_br
from .gemini_analyzer import clean_errata_note
from .models import CATEGORIES, Edital, SourceHealth
from .money import format_brl
from .xlsx_writer import EDITAL_HEADERS, _edital_row_values, _sort_editais, write_xlsx_workbook


def _format_value_summary(e: Edital) -> str:
    parts: List[str] = []
    if e.value_text and e.value_text != "Não informado":
        parts.append(e.value_text)
    if e.global_value_brl is not None and "R$" not in e.value_text:
        parts.append("(~{} est. global)".format(format_brl(e.global_value_brl)))
    if e.project_value_brl is not None and "por projeto" not in e.value_text.lower():
        parts.append("até {} / projeto".format(format_brl(e.project_value_brl)))
    return " ".join(parts) if parts else "Não informado (verificar edital)"


def generate_markdown_bulletin(
    editais: List[Edital],
    panorama_note: str,
    reference_date: Optional[str] = None,
) -> str:
    ref_date = reference_date or dt.date.today().strftime("%d de %B de %Y")
    open_items = _sort_editais([e for e in editais if e.status == "aberto"])
    high_value = [e for e in open_items if e.is_high_value]
    manual_rev = [e for e in open_items if e.needs_manual_review and not e.is_high_value]

    lines: List[str] = [
        "# Levantamento Atualizado de Editais — Embrapa Amazônia Ocidental (Manaus/AM)",
        "",
        "Chamadas públicas e editais internacionais, nacionais e estaduais (AM) vigentes em **{}**, filtrados para elegibilidade institucional da **Embrapa Amazônia Ocidental** (como proponente principal ou parceira em rede) e de seus pesquisadores.".format(ref_date),
        "",
        "> **Resumo Executivo:** {} editais abertos | **{} editais ≥ R$ 1 milhão** | {} para revisão de alto valor | {} urgentes (≤ 15 dias)".format(
            len(open_items),
            len(high_value),
            len(manual_rev),
            sum(1 for e in open_items if e.days_remaining is not None and 0 <= e.days_remaining <= 15),
        ),
        "",
    ]

    if high_value:
        lines.append("## 🚨 ALERTA PRIORITÁRIO: Editais a partir de R$ 1 Milhão")
        lines.append("")
        lines.append("| Urgência | Título / Agência | Valor Estimado | Prazo | Aderência | Link |")
        lines.append("|---|---|---|---|---|---|")
        for e in high_value:
            lines.append(
                "| {} | **{}** ({}) | {} | {} | {} | [Abrir]({}) |".format(
                    e.urgency_badge,
                    e.title.replace("|", "/"),
                    e.agency.replace("|", "/"),
                    _format_value_summary(e).replace("|", "/"),
                    e.deadline_text,
                    e.adherence,
                    e.canonical_url,
                )
            )
        lines.append("")

    for cat in CATEGORIES:
        cat_items = _sort_editais([e for e in open_items if e.category == cat])
        if not cat_items:
            continue
        lines.append("## {}".format(cat))
        lines.append("")
        for e in cat_items:
            hv_tag = " **[🚨 ≥ R$ 1M]**" if e.is_high_value else ""
            chg_tag = " `[{}]`".format(e.change_type) if e.change_type in ("NOVO", "PRORROGADO") else ""
            disp_title = (e.title_pt or "").strip() or e.title
            partnership = (e.partnership_info or "").strip() or e.eligibility
            lines.extend([
                "* **Nome do Edital / Agência Financiadora:** {} / {}{}{}".format(disp_title, e.agency, hv_tag, chg_tag),
                "  * **Resumo (o que financia):** {}".format(e.summary),
                "  * **Precisa de parceria além da Embrapa?** {}".format(partnership),
                "  * **Modalidade / Tipo de Apoio:** {}".format(e.modality or "P&D&I"),
                "  * **Grau de Aderência à Embrapa:** {} ({})".format(e.adherence, e.eligibility),
                "  * **Valor global ou por projeto:** {}".format(_format_value_summary(e)),
                "  * **Prazo final para submissão:** {} — {}".format(e.deadline_text, e.urgency_badge),
                "  * **Link direto:** {}".format(e.canonical_url),
            ])
            clean_note = clean_errata_note(e.notes)
            if clean_note:
                lines.append("  * **Observações / Erratas:** {}".format(clean_note))
            lines.append("")

    if manual_rev:
        lines.append("## ⚠️ Revisão Manual — Agências de Grande Porte (Evitar Perda de Editais ≥ R$ 1M)")
        lines.append("")
        for e in manual_rev:
            lines.append(
                "* **{}** ({}) — Prazo: {} — [Link]({})".format(
                    e.title, e.agency, e.deadline_text, e.canonical_url
                )
            )
        lines.append("")

    fapeam_open = [e for e in open_items if "fapeam" in (e.agency + " " + " ".join(e.sources)).lower()]
    suframa_open = [e for e in open_items if any(k in (e.agency + " " + e.title).lower() for k in ("suframa", "capda", "ppbio", "idesam"))]

    lines.extend([
        "## Panorama Regional — Amazonas (FAPEAM) e CAPDA / SUFRAMA",
        "",
        "* **FAPEAM (Amazonas):** {}".format(
            "{} oportunidade(s) ativa(s): {}.".format(
                len(fapeam_open),
                "; ".join(e.title for e in fapeam_open[:5]),
            )
            if fapeam_open
            else "Sem novas chamadas estaduais isoladas abertas identificadas nesta coleta."
        ),
        "* **CAPDA / SUFRAMA (PPBio, PPI, PPFP):** {}".format(
            "{} oportunidade(s) ativa(s): {}.".format(
                len(suframa_open),
                "; ".join(e.title for e in suframa_open[:5]),
            )
            if suframa_open
            else panorama_note
        ),
        "",
    ])
    return "\n".join(lines)


def generate_html_bulletin(
    editais: List[Edital],
    panorama_note: str,
    reference_date: Optional[str] = None,
) -> str:
    ref_date = reference_date or dt.date.today().strftime("%d/%m/%Y")
    open_items = _sort_editais([e for e in editais if e.status == "aberto"])
    high_value = [e for e in open_items if e.is_high_value]
    manual_rev = [e for e in open_items if e.needs_manual_review and not e.is_high_value]
    urgent_cnt = sum(1 for e in open_items if e.days_remaining is not None and 0 <= e.days_remaining <= 15)
    new_cnt = sum(1 for e in open_items if e.change_type == "NOVO")

    def _esc(val: Any) -> str:
        return html.escape(str(val or ""), quote=True)

    parts: List[str] = [
        '<!DOCTYPE html><html lang="pt-BR"><head><meta charset="utf-8">',
        '<title>Boletim de Editais — Embrapa Amazônia Ocidental</title>',
        '</head><body style="margin:0;padding:0;background:#f3f4f6;font-family:Arial,Helvetica,sans-serif;color:#1f2937;">',
        '<table width="100%" cellpadding="0" cellspacing="0" style="background:#f3f4f6;padding:24px 0;"><tr><td align="center">',
        '<table width="780" cellpadding="0" cellspacing="0" style="max-width:780px;width:100%;background:#ffffff;border-radius:8px;overflow:hidden;border:1px solid #d1d5db;">',
        # Header Embrapa green
        '<tr><td style="background:#006B3F;color:#ffffff;padding:24px 28px;">',
        '<div style="font-size:12px;letter-spacing:1px;text-transform:uppercase;opacity:0.9;">Embrapa Amazônia Ocidental • Manaus/AM</div>',
        '<h1 style="margin:6px 0 4px 0;font-size:22px;line-height:1.25;">Boletim de Captação de Editais</h1>',
        '<div style="font-size:13px;opacity:0.92;">Levantamento atualizado em {} — oportunidades nacionais, internacionais e FAPEAM/SUFRAMA</div>'.format(_esc(ref_date)),
        '</td></tr>',
        # KPI bar
        '<tr><td style="background:#e6f4ec;padding:14px 28px;border-bottom:1px solid #cce6d8;">',
        '<table width="100%" cellpadding="4" cellspacing="0"><tr>',
        '<td align="center"><strong style="font-size:20px;color:#004d2c;">{}</strong><br><span style="font-size:11px;color:#374151;">Editais Abertos</span></td>'.format(len(open_items)),
        '<td align="center"><strong style="font-size:20px;color:#9b1c1c;">{}</strong><br><span style="font-size:11px;color:#374151;">🚨 ≥ R$ 1 Milhão</span></td>'.format(len(high_value)),
        '<td align="center"><strong style="font-size:20px;color:#b45309;">{}</strong><br><span style="font-size:11px;color:#374151;">Urgentes (≤15d)</span></td>'.format(urgent_cnt),
        '<td align="center"><strong style="font-size:20px;color:#1d4ed8;">{}</strong><br><span style="font-size:11px;color:#374151;">Novos</span></td>'.format(new_cnt),
        '</tr></table></td></tr>',
        '<tr><td style="padding:24px 28px;">',
    ]

    # Alerta prioritário >= R$ 1M
    if high_value:
        parts.append(
            '<div style="background:#fff1e6;border:2px solid #c2410c;border-radius:6px;padding:16px;margin-bottom:24px;">'
            '<h2 style="margin:0 0 10px 0;font-size:16px;color:#9a3412;">🚨 ALERTA PRIORITÁRIO — Editais a partir de R$ 1 Milhão</h2>'
            '<table width="100%" cellpadding="6" cellspacing="0" style="border-collapse:collapse;font-size:12px;">'
            '<tr style="background:#fed7aa;color:#7c2d12;text-align:left;">'
            '<th>Urgência</th><th>Edital / Agência</th><th>Valor Est.</th><th>Prazo</th><th>Link</th></tr>'
        )
        for e in high_value:
            parts.append(
                '<tr style="border-bottom:1px solid #fdba74;">'
                '<td style="white-space:nowrap;">{}</td>'
                '<td><strong>{}</strong><br><span style="color:#4b5563;">{}</span></td>'
                '<td>{}</td>'
                '<td style="white-space:nowrap;">{}</td>'
                '<td><a href="{}" style="color:#006B3F;font-weight:bold;">Abrir</a></td>'
                '</tr>'.format(
                    _esc(e.urgency_badge),
                    _esc(e.title),
                    _esc(e.agency),
                    _esc(_format_value_summary(e)),
                    _esc(e.deadline_text),
                    _esc(e.canonical_url),
                )
            )
        parts.append('</table></div>')

    # No e-mail, prioriza editais com aderência Alta/Média ou >= R$ 1M para manter conciso
    email_items = [e for e in open_items if e.is_high_value or e.adherence in ("Alta", "Média")]
    omitted_low = len(open_items) - len(email_items)

    # Categorias
    for cat in CATEGORIES:
        cat_items = _sort_editais([e for e in email_items if e.category == cat])
        if not cat_items:
            continue
        parts.append(
            '<h2 style="margin:22px 0 10px 0;padding:8px 12px;background:#006B3F;color:#ffffff;'
            'font-size:14px;border-radius:4px;">{} ({})</h2>'.format(_esc(cat), len(cat_items))
        )
        for e in cat_items:
            border_color = "#c2410c" if e.is_high_value else "#d1d5db"
            bg_color = "#fffaf5" if e.is_high_value else "#ffffff"
            badges = []
            if e.is_high_value:
                badges.append('<span style="background:#9a3412;color:#fff;padding:2px 6px;border-radius:3px;font-size:10px;font-weight:bold;">≥ R$ 1M</span>')
            if e.change_type in ("NOVO", "PRORROGADO"):
                badges.append('<span style="background:#1d4ed8;color:#fff;padding:2px 6px;border-radius:3px;font-size:10px;font-weight:bold;">{}</span>'.format(_esc(e.change_type)))
            badges.append('<span style="background:#e5e7eb;color:#111827;padding:2px 6px;border-radius:3px;font-size:10px;">{}</span>'.format(_esc(e.urgency_badge)))

            disp_title = (e.title_pt or "").strip() or e.title
            partnership = (e.partnership_info or "").strip() or e.eligibility
            parts.append(
                '<div style="border:1px solid {bc};background:{bg};border-radius:6px;padding:12px 14px;margin-bottom:10px;font-size:13px;line-height:1.45;">'
                '<div style="margin-bottom:4px;">{badges}</div>'
                '<div style="font-size:14px;font-weight:bold;color:#111827;margin-bottom:4px;">{title}</div>'
                '<div style="color:#006B3F;font-weight:bold;font-size:12px;margin-bottom:6px;">{agency}</div>'
                '<div style="margin-bottom:4px;">{summary}</div>'
                '<div><strong>Precisa de parceria além da Embrapa?</strong> {partnership}</div>'
                '<div><strong>Valor:</strong> {val} &nbsp;|&nbsp; <strong>Prazo final:</strong> {deadline}</div>'
                '<div><strong>Aderência:</strong> {adherence} &nbsp;|&nbsp; <strong>Modalidade:</strong> {modality}</div>'
                '{notes}'
                '<div style="margin-top:6px;"><a href="{url}" style="color:#006B3F;font-weight:bold;text-decoration:none;">🔗 Acessar edital oficial →</a></div>'
                '</div>'.format(
                    bc=border_color,
                    bg=bg_color,
                    badges=" ".join(badges),
                    title=_esc(disp_title),
                    agency=_esc(e.agency),
                    modality=_esc(e.modality or "P&D&I"),
                    adherence=_esc(e.adherence),
                    partnership=_esc(partnership),
                    summary=_esc(e.summary),
                    val=_esc(_format_value_summary(e)),
                    deadline=_esc(e.deadline_text),
                    notes=('<div><strong>Observações:</strong> {}</div>'.format(_esc(clean_errata_note(e.notes))) if clean_errata_note(e.notes) else ""),
                    url=_esc(e.canonical_url),
                )
            )

    if omitted_low > 0:
        parts.append(
            '<div style="background:#f8fafc;border:1px solid #cbd5e1;border-radius:6px;padding:12px 14px;margin-top:16px;font-size:12px;color:#475569;">'
            'Outros <strong>{} edital(is)</strong> de menor aderência foram omitidos deste resumo de e-mail para facilitar a leitura. '
            'Consulte todos com busca e filtros no arquivo <strong>painel_editais.html</strong> ou na planilha Excel.'
            '</div>'.format(omitted_low)
        )

    if manual_rev:
        parts.append(
            '<div style="background:#fef9c3;border:1px solid #ca8a04;border-radius:6px;padding:14px;margin-top:18px;font-size:12px;">'
            '<h3 style="margin:0 0 8px 0;font-size:14px;color:#854d0e;">⚠️ Revisão Manual (Agências de Grande Porte — Regra Anti-Perda ≥ R$ 1M)</h3><ul style="margin:0;padding-left:18px;">'
        )
        for e in manual_rev:
            parts.append(
                '<li><strong>{}</strong> ({}) — Prazo: {} — <a href="{}">Abrir</a></li>'.format(
                    _esc(e.title), _esc(e.agency), _esc(e.deadline_text), _esc(e.canonical_url)
                )
            )
        parts.append('</ul></div>')

    # Panorama regional
    fapeam_open = [e for e in open_items if "fapeam" in (e.agency + " " + " ".join(e.sources)).lower()]
    suframa_open = [e for e in open_items if any(k in (e.agency + " " + e.title).lower() for k in ("suframa", "capda", "ppbio", "idesam"))]
    parts.append(
        '<div style="background:#f3f4f6;border-left:4px solid #006B3F;padding:14px 16px;margin-top:22px;font-size:12px;line-height:1.5;">'
        '<h3 style="margin:0 0 6px 0;font-size:14px;color:#004d2c;">Panorama Regional: FAPEAM (AM) &amp; CAPDA / SUFRAMA</h3>'
        '<p style="margin:4px 0;"><strong>FAPEAM:</strong> {}</p>'
        '<p style="margin:4px 0;"><strong>CAPDA / SUFRAMA:</strong> {}</p>'
        '</div>'.format(
            _esc("{} chamada(s) ativa(s): {}.".format(len(fapeam_open), "; ".join(e.title for e in fapeam_open[:4])))
            if fapeam_open else "Sem novas chamadas estaduais isoladas abertas identificadas nesta coleta.",
            _esc("{} chamada(s) ativa(s): {}.".format(len(suframa_open), "; ".join(e.title for e in suframa_open[:4])))
            if suframa_open else _esc(panorama_note),
        )
    )

    parts.append(
        '</td></tr>'
        '<tr><td style="background:#f9fafb;color:#6b7280;font-size:11px;padding:14px 28px;border-top:1px solid #e5e7eb;text-align:center;">'
        'Gerado automaticamente pelo Sistema Local de Captação de Editais — Embrapa Amazônia Ocidental (Manaus/AM). '
        'Confirme sempre prazos, erratas e elegibilidade diretamente no link oficial antes da submissão.'
        '</td></tr></table></td></tr></table></body></html>'
    )
    return "".join(parts)


def write_csv(output_path: Path, editais: List[Edital]) -> Path:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    open_items = _sort_editais([e for e in editais if e.status == "aberto"])
    with output_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f, delimiter=";")
        writer.writerow(EDITAL_HEADERS)
        for e in open_items:
            writer.writerow(_edital_row_values(e))
    return output_path


def build_sheets_payload(
    editais: List[Edital],
    source_health: List[SourceHealth],
    panorama_note: str,
    reference_date: str,
) -> Dict[str, Any]:
    open_items = _sort_editais([e for e in editais if e.status == "aberto"])
    high_value = [e for e in open_items if e.is_high_value]
    manual_rev = [e for e in open_items if e.needs_manual_review]
    closed_items = sorted(
        [e for e in editais if e.status == "encerrado"],
        key=lambda e: e.deadline_iso or "",
        reverse=True,
    )
    return {
        "generated_at": dt.datetime.now().replace(microsecond=0).isoformat(),
        "reference_date": reference_date,
        "institution": "Embrapa Amazônia Ocidental (Manaus/AM)",
        "headers": EDITAL_HEADERS,
        "panorama_note": panorama_note,
        "stats": {
            "open_count": len(open_items),
            "high_value_count": len(high_value),
            "manual_review_count": len(manual_rev),
            "closed_count": len(closed_items),
            "urgent_count": sum(1 for e in open_items if e.days_remaining is not None and 0 <= e.days_remaining <= 15),
        },
        "priority_1m": [_edital_row_values(e) for e in high_value],
        "open_items": [_edital_row_values(e) for e in open_items],
        "manual_review": [_edital_row_values(e) for e in manual_rev],
        "closed_items": [_edital_row_values(e) for e in closed_items],
        "source_health": [sh.to_dict() for sh in source_health],
        "categories": CATEGORIES,
    }


def export_all_outputs(
    output_dir: Path,
    editais: List[Edital],
    source_health: List[SourceHealth],
    panorama_note: str,
    save_history: bool = True,
) -> Dict[str, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    ref_date_br = dt.date.today().strftime("%d/%m/%Y")
    stamp = dt.date.today().strftime("%Y%m%d")

    xlsx_path = output_dir / "editais_embrapa_amazonia_ocidental.xlsx"
    dashboard_path = output_dir / "painel_editais.html"
    md_path = output_dir / "boletim_email.md"
    static_html_path = output_dir / "boletim_email_estatico.html"
    csv_path = output_dir / "editais_abertos.csv"
    json_path = output_dir / "editais_sheets.json"

    write_xlsx_workbook(xlsx_path, editais, source_health, panorama_note, reference_date=ref_date_br)
    dashboard_path.write_text(
        generate_interactive_dashboard(
            editais, source_health, panorama_note, reference_date=ref_date_br,
            include_discarded=False, page_title="Boletim de Captação de Editais",
        ),
        encoding="utf-8",
    )
    static_html_path.write_text(generate_html_bulletin(editais, panorama_note, reference_date=ref_date_br), encoding="utf-8")
    md_path.write_text(generate_markdown_bulletin(editais, panorama_note, reference_date=ref_date_br), encoding="utf-8")
    write_csv(csv_path, editais)
    payload = build_sheets_payload(editais, source_health, panorama_note, ref_date_br)
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    if save_history:
        hist_dir = output_dir / "historico"
        hist_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(str(xlsx_path), str(hist_dir / "editais_{}.xlsx".format(stamp)))
        shutil.copy2(str(dashboard_path), str(hist_dir / "painel_{}.html".format(stamp)))

    return {
        "painel": dashboard_path,
        "xlsx": xlsx_path,
        "md": md_path,
        "html_estatico": static_html_path,
        "csv": csv_path,
        "sheets_json": json_path,
    }
