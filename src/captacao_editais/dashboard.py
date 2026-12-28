from __future__ import annotations

import datetime as dt
import html
import json
from typing import Any, Dict, List, Optional

from .classifier import describe_partnership
from .dates import format_date_br
from .funders import detect_funders, primary_funder
from .gemini_analyzer import clean_errata_note
from .models import (
    CATEGORIES,
    STATUS_ABERTO,
    Edital,
    SourceHealth,
    clean_summary_text,
)
from .money import format_brl


_THEME_LABELS: Dict[str, str] = {
    "sistemas_agroflorestais_manejo": "Sistemas Agroflorestais & Manejo",
    "bioeconomia_sociobioeconomia": "Bioeconomia & Sociobiodiversidade",
    "fruticultura_culturas_amazonicas": "Fruticultura & Culturas Amazônicas",
    "aquicultura_piscicultura": "Aquicultura & Piscicultura",
    "clima_solo_descarbonizacao": "Clima, Solo & Carbono",
    "biotecnologia_sanidade_tecnologia": "Biotecnologia, Sanidade & Agri-Tech",
}


def _is_direct_submission(partnership_text: str) -> bool:
    low = (partnership_text or "").strip().lower()
    return low.startswith("não") or low.startswith("nao")


def _serialize_edital(e: Edital) -> Dict[str, Any]:
    funder = primary_funder(e.agency, e.title, e.funder_hint)
    all_funders = detect_funders(e.agency, e.title, [e.funder_hint] if e.funder_hint else ())
    if funder not in all_funders:
        all_funders.insert(0, funder)

    best_val = e.best_value_brl or 0.0
    if e.value_text and e.value_text != "Não informado":
        val_display = e.value_text
    elif best_val > 0:
        val_display = "~{}".format(format_brl(best_val))
    else:
        val_display = "Não informado no resumo (consultar edital oficial)"

    display_title = (e.title_pt or "").strip() or e.title
    original_title = e.title if (e.title_pt and e.title_pt.strip().lower() != e.title.strip().lower()) else ""

    partnership = (e.partnership_info or "").strip() or describe_partnership(
        eligibility=e.eligibility,
        text_low=(e.title + " " + e.summary).lower(),
        agency_low=(e.agency or "").lower(),
        scope=e.scope,
        is_suframa_pp="programa prioritário capda/suframa" in e.title.lower(),
    )

    dl_text = (
        e.deadline_text
        if (e.deadline_text and e.deadline_text != "Não informado")
        else format_date_br(e.deadline_iso)
    )
    if e.deadline_iso and dl_text.strip() == e.deadline_iso:
        dl_text = (
            "Fluxo contínuo até {}".format(format_date_br(e.deadline_iso))
            if e.is_rolling
            else format_date_br(e.deadline_iso)
        )

    themes_pretty = [_THEME_LABELS.get(t, t.replace("_", " ").title()) for t in (e.matched_themes or [])]

    return {
        "uid": e.uid,
        "call_code": (e.call_code or "").strip(),
        "title": display_title,
        "original_title": original_title,
        "agency": e.agency,
        "funder": funder,
        "funders": all_funders,
        "sources": list(e.sources or []),
        "url": e.canonical_url,
        "pdf_url": (e.pdf_url or "").strip(),
        "scope": e.scope or "nacional",
        "category": e.category or CATEGORIES[0],
        "modality": e.modality or "Fomento à Pesquisa / Inovação",
        "eligibility": e.eligibility or "",
        "eligibility_reason": (e.eligibility_reason or "").strip(),
        "partnership_info": partnership,
        "needs_partner": not _is_direct_submission(partnership),
        "adherence": e.adherence or "Média",
        "base_score": int(e.score or 0),
        "matched_themes": themes_pretty,
        "summary": clean_summary_text(e.summary or "", max_chars=550) or "Consulte os detalhes completos no link oficial do edital.",
        "value_text": val_display,
        "best_value_brl": best_val,
        "is_high_value": bool(e.is_high_value),
        "deadline_text": dl_text,
        "deadline_iso": e.deadline_iso or "",
        "is_rolling": bool(e.is_rolling),
        "days_remaining": e.days_remaining,
        "urgency_badge": e.urgency_badge or "",
        "status": e.status,
        "notes": clean_errata_note(e.notes or ""),
        "change_type": e.change_type or "ATIVO",
        "priority_rank": int(e.priority_rank or 0),
    }


def _safe_json_for_script(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False).replace("</", "<\\/")


def _esc(val: Any) -> str:
    return html.escape(str(val or ""), quote=True)


def _render_deadline_badge_html(item: Dict[str, Any]) -> str:
    if item.get("status") == "encerrado":
        return '<span class="badge b-closed">Encerrado</span>'
    days = item.get("days_remaining")
    is_rolling = bool(item.get("is_rolling"))
    if days is not None and days >= 0:
        if days <= 15:
            return '<span class="badge b-urg">🔴 Encerra em {} dia(s)</span>'.format(days)
        if days <= 30:
            return '<span class="badge b-warn">🟡 {} dia(s) restantes</span>'.format(days)
        if is_rolling:
            return '<span class="badge b-roll">♾️ Fluxo contínuo ({}d)</span>'.format(days)
    elif is_rolling:
        return '<span class="badge b-roll">♾️ Fluxo contínuo</span>'
    return ""


def _render_card_html(item: Dict[str, Any]) -> str:
    is_hv = bool(item.get("is_high_value"))
    badges = ['<span class="badge b-funder">{}</span>'.format(_esc(item.get("funder")))]
    if is_hv:
        badges.append('<span class="badge b-hv">💰 ≥ R$ 1 milhão</span>')
    if item.get("change_type") == "NOVO":
        badges.append('<span class="badge b-new">✨ Novo</span>')
    elif item.get("change_type") == "PRORROGADO":
        badges.append('<span class="badge b-roll">⏰ Prorrogado</span>')
    dl_badge = _render_deadline_badge_html(item)
    if dl_badge:
        badges.append(dl_badge)

    needs_partner = bool(item.get("needs_partner"))
    partner_cls = "partner-yes" if needs_partner else "partner-no"
    partner_icon = (
        "🤝 Precisa de parceria além da Embrapa?"
        if needs_partner
        else "✅ Precisa de parceria além da Embrapa?"
    )
    orig_html = (
        '<div class="card-orig-title">Título original no portal: {}</div>'.format(_esc(item.get("original_title")))
        if item.get("original_title")
        else ""
    )
    notes_html = (
        '<div class="card-notes"><strong>Observação / Errata:</strong> {}</div>'.format(_esc(item.get("notes")))
        if item.get("notes")
        else ""
    )
    card_cls = "card hv" if is_hv else "card"
    return (
        '<article class="{card_cls}">'
        '<div class="card-top">{badges}</div>'
        '<h3 class="card-title">{title}</h3>'
        '{orig_html}'
        '<p class="card-summary">{summary}</p>'
        '<div class="info-grid">'
        '<div class="info-box"><div class="info-label">💰 Valor disponível</div><div class="info-val">{value_text}</div></div>'
        '<div class="info-box"><div class="info-label">📅 Prazo para envio</div><div class="info-val">{deadline_text}</div></div>'
        '<div class="info-box {partner_cls}"><div class="info-label">{partner_icon}</div><div class="info-val">{partnership_info}</div></div>'
        '</div>'
        '{notes_html}'
        '<div class="card-foot">'
        '<span><strong>Modalidade:</strong> {modality} &nbsp;•&nbsp; <strong>Órgão:</strong> {agency}</span>'
        '<div class="card-actions">'
        '<button class="btn-sm btn-copy-one" type="button">📋 Copiar resumo</button>'
        '<a class="btn-sm btn-green" href="{url}" target="_blank" rel="noopener">Acessar edital oficial ↗</a>'
        '</div>'
        '</div>'
        '</article>'
    ).format(
        card_cls=card_cls,
        badges="".join(badges),
        title=_esc(item.get("title")),
        orig_html=orig_html,
        summary=_esc(item.get("summary")),
        value_text=_esc(item.get("value_text")),
        deadline_text=_esc(item.get("deadline_text")),
        partner_cls=partner_cls,
        partner_icon=partner_icon,
        partnership_info=_esc(item.get("partnership_info")),
        notes_html=notes_html,
        modality=_esc(item.get("modality")),
        agency=_esc(item.get("agency")),
        url=_esc(item.get("url")),
    )


def _render_cards_list_html(items: List[Dict[str, Any]], categories: List[str]) -> str:
    if not items:
        return (
            '<div class="empty"><strong>Nenhum edital aberto disponível</strong> neste levantamento.</div>'
        )

    def _sort_key(item: Dict[str, Any]) -> Any:
        days = item.get("days_remaining")
        d_val = days if (days is not None and days >= 0) else 99999
        return (0 if item.get("is_high_value") else 1, d_val, str(item.get("title") or "").lower())

    sorted_items = sorted(items, key=_sort_key)
    grouped: Dict[str, List[Dict[str, Any]]] = {c: [] for c in categories}
    fallback_cat = categories[0] if categories else "Outros Editais"
    for item in sorted_items:
        cat = item.get("category") if item.get("category") in grouped else fallback_cat
        grouped.setdefault(cat, []).append(item)

    parts: List[str] = []
    for cat, cat_items in grouped.items():
        if not cat_items:
            continue
        suffix = " edital" if len(cat_items) == 1 else " editais"
        parts.append(
            '<div class="cat-header"><span>{}</span><span class="cat-cnt">{}{}</span></div>'.format(
                _esc(cat), len(cat_items), suffix
            )
        )
        for item in cat_items:
            parts.append(_render_card_html(item))
    return "\n".join(parts)


def _render_scope_buttons_html(open_items: List[Dict[str, Any]]) -> str:
    labels = [
        ("", "Todos"),
        ("internacional", "Internacional"),
        ("nacional", "Nacional"),
        ("regional_am", "Amazonas / SUFRAMA"),
    ]
    parts: List[str] = []
    for key, label in labels:
        cnt = sum(1 for x in open_items if x.get("scope") == key) if key else len(open_items)
        cls = "scope-btn active" if key == "" else "scope-btn"
        parts.append(
            '<button type="button" class="{}">{} <span class="cnt">{}</span></button>'.format(
                cls, _esc(label), cnt
            )
        )
    return "".join(parts)


def _render_panorama_html(pan: Dict[str, Any]) -> str:
    fapeam_count = int(pan.get("fapeam_count") or 0)
    fapeam_titles = pan.get("fapeam_titles") or []
    fapeam_txt = (
        "{} chamada(s) aberta(s): {}.".format(fapeam_count, "; ".join(fapeam_titles))
        if fapeam_count
        else "Nenhuma nova chamada estadual isolada da FAPEAM aberta nesta data."
    )
    suframa_count = int(pan.get("suframa_count") or 0)
    suframa_titles = pan.get("suframa_titles") or []
    suframa_txt = (
        "{} programa(s) ativo(s) em fluxo contínuo: {}.".format(suframa_count, "; ".join(suframa_titles))
        if suframa_count
        else (pan.get("suframa_note") or "Consulte a página oficial de Programas Prioritários da SUFRAMA/CAPDA.")
    )
    return (
        '<h2>🌿 Panorama Regional — Amazonas (FAPEAM) e CAPDA / SUFRAMA</h2>'
        '<p><strong>FAPEAM (Amazonas):</strong> {fapeam}</p>'
        '<p><strong>Programas Prioritários CAPDA / SUFRAMA (Lei de Informática da ZFM):</strong> {suframa}'
        ' &nbsp;<a href="https://www.gov.br/suframa/pt-br/assuntos/pdi/modalidades/pps" target="_blank" rel="noopener">Consultar página oficial da SUFRAMA ↗</a></p>'
        '<p style="font-size:12.5px;color:#475569;"><em>Como captar nos Programas Prioritários:</em> os recursos do <strong>PPBio (IDESAM)</strong>, <strong>PPFRH (Fundação Matias Machline)</strong> e <strong>PPI 4.0 (CITS Amazonas)</strong> funcionam majoritariamente em fluxo contínuo, por articulação direta com a instituição coordenadora e empresas incentivadas da Zona Franca de Manaus.</p>'
    ).format(fapeam=_esc(fapeam_txt), suframa=_esc(suframa_txt))


def generate_interactive_dashboard(
    editais: List[Edital],
    source_health: List[SourceHealth],
    panorama_note: str,
    reference_date: Optional[str] = None,
    include_discarded: bool = False,
    page_title: str = "Boletim de Captação de Editais",
) -> str:
    """Gera painel HTML interativo (Radar CPAA) 100% estático para uso local ou GitHub Pages."""
    del source_health, include_discarded  # mantidos na assinatura por compatibilidade; nunca expostos ao usuário
    ref_date = reference_date or dt.date.today().strftime("%d/%m/%Y")

    visible_editais = [e for e in editais if e.status == STATUS_ABERTO]
    serialized = [_serialize_edital(e) for e in visible_editais]
    open_items = serialized
    hv_items = [x for x in open_items if x["is_high_value"]]
    urg_items = [x for x in open_items if x["days_remaining"] is not None and 0 <= x["days_remaining"] <= 15]
    direct_items = [x for x in open_items if not x["needs_partner"]]

    fapeam_open = [x for x in open_items if "fapeam" in (x["funder"] + " " + x["agency"]).lower()]
    suframa_open = [
        x for x in open_items
        if any(
            k in (x["funder"] + " " + x["agency"] + " " + x["title"]).lower()
            for k in ("suframa", "capda", "ppbio", "ppfrh", "ppi 4.0", "idesam", "cits")
        )
    ]

    panorama_payload = {
        "fapeam_count": len(fapeam_open),
        "fapeam_titles": [x["title"] for x in fapeam_open[:6]],
        "suframa_count": len(suframa_open),
        "suframa_titles": [x["title"] for x in suframa_open[:6]],
        "suframa_note": panorama_note,
    }

    payload = {
        "reference_date": ref_date,
        "categories": list(CATEGORIES),
        "items": serialized,
        "panorama": panorama_payload,
    }

    total_open = len(open_items)
    results_count_text = "Mostrando {} de {} edital(is)".format(total_open, total_open)

    return (
        _DASHBOARD_TEMPLATE
        .replace("__PAGE_TITLE__", html.escape(page_title, quote=True))
        .replace("__REF_DATE__", html.escape(ref_date, quote=True))
        .replace("__KPI_OPEN__", str(total_open))
        .replace("__KPI_HV__", str(len(hv_items)))
        .replace("__KPI_URG__", str(len(urg_items)))
        .replace("__KPI_DIRECT__", str(len(direct_items)))
        .replace("__SCOPE_BUTTONS_HTML__", _render_scope_buttons_html(open_items))
        .replace("__RESULTS_COUNT__", results_count_text)
        .replace("__INITIAL_CARDS_HTML__", _render_cards_list_html(open_items, list(CATEGORIES)))
        .replace("__INITIAL_PANORAMA_HTML__", _render_panorama_html(panorama_payload))
        .replace("__DATA_JSON__", _safe_json_for_script(payload))
    )


_DASHBOARD_TEMPLATE = r"""<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__PAGE_TITLE__ — Embrapa Amazônia Ocidental</title>
<style>
  :root {
    --green: #006B3F;
    --green-dark: #004D2C;
    --green-soft: #ECFDF5;
    --green-border: #A7F3D0;
    --teal: #0F766E;
    --teal-bg: #F0FDFA;
    --teal-border: #99F6E4;
    --amber: #B45309;
    --amber-bg: #FFFBEB;
    --amber-border: #FCD34D;
    --alert: #C2410C;
    --alert-bg: #FFF7ED;
    --alert-border: #FDBA74;
    --danger: #991B1B;
    --danger-bg: #FEF2F2;
    --blue: #1E40AF;
    --blue-bg: #EFF6FF;
    --blue-border: #BFDBFE;
    --purple: #6D28D9;
    --purple-bg: #F5F3FF;
    --purple-border: #DDD6FE;
    --bg: #F4F6F8;
    --card: #FFFFFF;
    --border: #E2E8F0;
    --text: #0F172A;
    --text-body: #334155;
    --muted: #64748B;
    --shadow-sm: 0 1px 3px rgba(15,23,42,0.05);
    --shadow-pop: 0 12px 32px rgba(15,23,42,0.14), 0 2px 6px rgba(15,23,42,0.06);
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
    background: var(--bg);
    color: var(--text);
    line-height: 1.5;
    -webkit-font-smoothing: antialiased;
  }

  /* Header */
  header {
    background: linear-gradient(135deg, #003E24 0%, var(--green) 60%, #0D8A56 100%);
    color: #fff;
    padding: 20px 24px;
  }
  .header-inner {
    max-width: 1120px;
    margin: 0 auto;
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    align-items: center;
    gap: 14px;
  }
  .eyebrow {
    font-size: 11px;
    text-transform: uppercase;
    letter-spacing: 0.9px;
    opacity: 0.88;
    font-weight: 700;
  }
  header h1 {
    margin: 3px 0 2px;
    font-size: 22px;
    font-weight: 800;
    letter-spacing: -0.3px;
  }
  .header-meta { font-size: 13px; opacity: 0.92; }
  .header-actions {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    align-items: center;
  }
  .btn-copy-top, .btn-header-ghost {
    border: none;
    padding: 9px 14px;
    border-radius: 9px;
    font-size: 12.5px;
    font-weight: 700;
    cursor: pointer;
    transition: transform 0.1s, background 0.15s;
    display: inline-flex;
    align-items: center;
    gap: 6px;
  }
  .btn-copy-top {
    background: #fff;
    color: var(--green-dark);
    box-shadow: var(--shadow-sm);
  }
  .btn-copy-top:hover { background: #ECFDF5; transform: translateY(-1px); }
  .btn-header-ghost {
    background: rgba(255,255,255,0.14);
    color: #fff;
    border: 1px solid rgba(255,255,255,0.28);
  }
  .btn-header-ghost:hover { background: rgba(255,255,255,0.24); transform: translateY(-1px); }

  main {
    max-width: 1120px;
    margin: 0 auto;
    padding: 18px 20px 92px;
  }

  /* Executive KPI strip */
  .kpi-grid {
    display: grid;
    grid-template-columns: repeat(4, minmax(0, 1fr));
    gap: 10px;
    margin-bottom: 14px;
  }
  @media (max-width: 740px) {
    .kpi-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  }
  .kpi {
    background: var(--card);
    border: 1.5px solid var(--border);
    border-radius: 12px;
    padding: 12px 15px;
    cursor: pointer;
    display: flex;
    align-items: center;
    justify-content: space-between;
    text-align: left;
    box-shadow: var(--shadow-sm);
    transition: border-color 0.15s, box-shadow 0.15s, transform 0.1s;
  }
  .kpi:hover { transform: translateY(-1px); border-color: #CBD5E1; }
  .kpi.active { border-color: var(--green); box-shadow: 0 0 0 3px rgba(0,107,63,0.1); }
  .kpi-hv.active { border-color: var(--alert); box-shadow: 0 0 0 3px rgba(194,65,12,0.12); }
  .kpi-urg.active { border-color: var(--danger); box-shadow: 0 0 0 3px rgba(153,27,27,0.1); }
  .kpi-dir.active { border-color: var(--blue); box-shadow: 0 0 0 3px rgba(30,64,175,0.1); }
  .kpi-lbl { font-size: 12px; color: var(--muted); font-weight: 600; }
  .kpi-num { font-size: 24px; font-weight: 800; line-height: 1; }
  .kpi-open .kpi-num { color: var(--green-dark); }
  .kpi-hv .kpi-num { color: var(--alert); }
  .kpi-urg .kpi-num { color: var(--danger); }
  .kpi-dir .kpi-num { color: var(--blue); }

  /* 30-Day Deadline Timeline */
  .timeline-card {
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 13px 16px 14px;
    margin-bottom: 14px;
    box-shadow: var(--shadow-sm);
    display: none;
  }
  .timeline-card.show { display: block; }
  .timeline-head {
    display: flex;
    justify-content: space-between;
    align-items: center;
    flex-wrap: wrap;
    gap: 8px;
    margin-bottom: 10px;
  }
  .timeline-title {
    font-size: 13px;
    font-weight: 700;
    color: var(--text);
    display: flex;
    align-items: center;
    gap: 7px;
  }
  .timeline-sub { font-size: 12px; color: var(--muted); }
  .timeline-track-wrap {
    position: relative;
    padding: 36px 8px 22px;
  }
  .timeline-axis {
    height: 4px;
    background: linear-gradient(90deg, #DC2626 0%, #F59E0B 48%, #10B981 100%);
    border-radius: 999px;
    position: relative;
  }
  .timeline-ticks {
    display: flex;
    justify-content: space-between;
    font-size: 10.5px;
    color: var(--muted);
    font-weight: 600;
    margin-top: 7px;
  }
  .tl-pin {
    position: absolute;
    top: 4px;
    transform: translateX(-50%);
    border: 1.5px solid var(--green);
    background: #fff;
    color: var(--text);
    border-radius: 999px;
    padding: 2px 8px;
    font-size: 11px;
    font-weight: 700;
    cursor: pointer;
    white-space: nowrap;
    box-shadow: 0 2px 6px rgba(15,23,42,0.1);
    transition: transform 0.12s, background 0.12s, color 0.12s;
  }
  .tl-pin::after {
    content: "";
    position: absolute;
    left: 50%;
    top: 100%;
    transform: translateX(-50%);
    width: 2px;
    height: 11px;
    background: currentColor;
    opacity: 0.45;
  }
  .tl-pin.urg { border-color: #DC2626; color: #991B1B; }
  .tl-pin.warn { border-color: #D97706; color: #92400E; }
  .tl-pin:hover, .tl-pin.active {
    background: var(--green);
    color: #fff;
    border-color: var(--green-dark);
    transform: translateX(-50%) translateY(-2px);
    z-index: 10;
  }
  .tl-pin.urg.active { background: #DC2626; border-color: #991B1B; }

  /* Researcher Profile & Match 0-100 Panel */
  .profile-card {
    background: var(--card);
    border: 1.5px solid var(--green-border);
    border-radius: 12px;
    margin-bottom: 14px;
    box-shadow: var(--shadow-sm);
    overflow: hidden;
  }
  .profile-header {
    padding: 11px 16px;
    background: linear-gradient(90deg, #ECFDF5 0%, #F8FAFC 100%);
    display: flex;
    justify-content: space-between;
    align-items: center;
    flex-wrap: wrap;
    gap: 10px;
    cursor: pointer;
    user-select: none;
  }
  .profile-title-wrap {
    display: flex;
    align-items: center;
    gap: 10px;
    flex-wrap: wrap;
  }
  .profile-title {
    font-size: 13.5px;
    font-weight: 800;
    color: var(--green-dark);
  }
  .profile-status {
    font-size: 11.5px;
    font-weight: 700;
    padding: 2px 9px;
    border-radius: 999px;
    background: #fff;
    border: 1px solid var(--green-border);
    color: var(--green-dark);
  }
  .profile-status.is-active {
    background: var(--green);
    color: #fff;
    border-color: var(--green);
  }
  .profile-body {
    display: none;
    padding: 14px 16px 15px;
    border-top: 1px solid var(--border);
  }
  .profile-card.open .profile-body { display: block; }
  .preset-row {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    margin-bottom: 12px;
    align-items: center;
  }
  .preset-lbl {
    font-size: 11px;
    font-weight: 700;
    text-transform: uppercase;
    color: var(--muted);
    margin-right: 4px;
  }
  .preset-btn {
    border: 1px solid #CBD5E1;
    background: #F8FAFC;
    color: #334155;
    padding: 5px 10px;
    border-radius: 999px;
    font-size: 12px;
    font-weight: 600;
    cursor: pointer;
    transition: all 0.12s;
  }
  .preset-btn:hover { border-color: var(--green); color: var(--green-dark); }
  .preset-btn.active { background: var(--green); color: #fff; border-color: var(--green); }
  .profile-grid {
    display: grid;
    grid-template-columns: 1.5fr 1fr 0.85fr;
    gap: 10px;
    margin-bottom: 10px;
  }
  @media (max-width: 820px) {
    .profile-grid { grid-template-columns: 1fr; }
  }
  .p-field label {
    display: block;
    font-size: 11px;
    font-weight: 700;
    color: var(--muted);
    text-transform: uppercase;
    letter-spacing: 0.35px;
    margin-bottom: 4px;
  }
  .p-field input, .p-field select {
    width: 100%;
    padding: 8px 10px;
    border: 1px solid #CBD5E1;
    border-radius: 8px;
    font-size: 13px;
    background: #fff;
    color: var(--text);
  }
  .p-field input:focus, .p-field select:focus {
    outline: none;
    border-color: var(--green);
    box-shadow: 0 0 0 3px rgba(0,107,63,0.1);
  }
  .profile-foot {
    display: flex;
    justify-content: space-between;
    align-items: center;
    flex-wrap: wrap;
    gap: 10px;
    padding-top: 8px;
    border-top: 1px dashed var(--border);
  }
  .profile-check {
    display: inline-flex;
    align-items: center;
    gap: 7px;
    font-size: 12.5px;
    color: var(--text-body);
    font-weight: 600;
    cursor: pointer;
  }
  .profile-check input { accent-color: var(--green); width: 15px; height: 15px; }

  /* Tabs */
  .tabs {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    margin-bottom: 14px;
    border-bottom: 1px solid var(--border);
  }
  .tab {
    border: none;
    border-bottom: 2.5px solid transparent;
    background: transparent;
    color: var(--muted);
    padding: 9px 14px 10px;
    font-size: 13.5px;
    font-weight: 600;
    cursor: pointer;
    display: inline-flex;
    align-items: center;
    gap: 7px;
    margin-bottom: -1px;
    transition: color 0.12s, border-color 0.12s;
  }
  .tab:hover { color: var(--text); }
  .tab.active { color: var(--green-dark); border-bottom-color: var(--green); font-weight: 700; }
  .tab-count {
    font-size: 11px;
    padding: 1.5px 7px;
    border-radius: 999px;
    background: #E2E8F0;
    color: #334155;
    font-weight: 700;
  }
  .tab.active .tab-count { background: var(--green-soft); color: var(--green-dark); }

  /* Sleek Toolbar */
  .toolbar {
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 10px 12px;
    margin-bottom: 10px;
    box-shadow: var(--shadow-sm);
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    align-items: center;
    position: relative;
  }
  .search-wrap {
    position: relative;
    flex: 1 1 250px;
    min-width: 210px;
  }
  .search-wrap input {
    width: 100%;
    padding: 9px 30px 9px 34px;
    border: 1px solid #CBD5E1;
    border-radius: 8px;
    font-size: 13.5px;
    background: #F8FAFC;
    color: var(--text);
    outline: none;
    transition: border-color 0.15s, background 0.15s;
  }
  .search-wrap input:focus {
    background: #fff;
    border-color: var(--green);
    box-shadow: 0 0 0 3px rgba(0,107,63,0.1);
  }
  .search-icon {
    position: absolute; left: 10px; top: 50%; transform: translateY(-50%);
    font-size: 14px; color: var(--muted); pointer-events: none;
  }
  .clear-btn {
    position: absolute; right: 6px; top: 50%; transform: translateY(-50%);
    border: none; background: transparent; color: var(--muted);
    font-size: 18px; cursor: pointer; display: none; padding: 0 5px;
  }
  .clear-btn.visible { display: block; }

  .scope-bar {
    display: inline-flex;
    background: #F1F5F9;
    padding: 3px;
    border-radius: 9px;
    gap: 2px;
    flex-wrap: wrap;
  }
  .scope-btn {
    border: none;
    background: transparent;
    color: #475569;
    padding: 6px 10px;
    border-radius: 6px;
    font-size: 12px;
    font-weight: 600;
    cursor: pointer;
    display: inline-flex;
    align-items: center;
    gap: 4px;
    white-space: nowrap;
  }
  .scope-btn:hover { color: var(--text); }
  .scope-btn.active {
    background: #fff;
    color: var(--green-dark);
    box-shadow: 0 1px 2px rgba(15,23,42,0.08);
    font-weight: 700;
  }
  .scope-btn .cnt { font-size: 10.5px; opacity: 0.7; font-weight: 700; }

  .dd-wrap { position: relative; }
  .dd-btn {
    border: 1px solid #CBD5E1;
    background: #fff;
    color: var(--text);
    padding: 7px 12px;
    border-radius: 8px;
    font-size: 12.5px;
    font-weight: 600;
    cursor: pointer;
    display: inline-flex;
    align-items: center;
    gap: 6px;
    white-space: nowrap;
  }
  .dd-btn:hover { border-color: #94A3B8; background: #F8FAFC; }
  .dd-btn.has-filter {
    background: var(--green-soft);
    border-color: var(--green);
    color: var(--green-dark);
  }
  .dd-menu {
    display: none;
    position: absolute;
    top: calc(100% + 6px);
    right: 0;
    min-width: 300px;
    max-width: 350px;
    background: #fff;
    border: 1px solid var(--border);
    border-radius: 12px;
    box-shadow: var(--shadow-pop);
    z-index: 200;
    padding: 12px;
  }
  .dd-menu.open { display: block; }
  .dd-head {
    display: flex;
    justify-content: space-between;
    align-items: center;
    font-size: 11px;
    font-weight: 700;
    color: var(--muted);
    text-transform: uppercase;
    letter-spacing: 0.4px;
    padding: 2px 2px 8px;
    border-bottom: 1px solid var(--border);
    margin-bottom: 8px;
  }
  .dd-link {
    border: none; background: transparent; color: var(--green);
    font-size: 12px; font-weight: 700; cursor: pointer; padding: 0;
  }
  .dd-link:hover { text-decoration: underline; }
  .agency-list {
    max-height: 290px;
    overflow-y: auto;
    display: flex;
    flex-direction: column;
    gap: 2px;
  }
  .agency-opt {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    padding: 6px 8px;
    border-radius: 7px;
    font-size: 12.5px;
    cursor: pointer;
    user-select: none;
  }
  .agency-opt:hover { background: #F1F5F9; }
  .agency-opt-left { display: flex; align-items: center; gap: 8px; min-width: 0; }
  .agency-opt input[type="checkbox"] { accent-color: var(--green); width: 15px; height: 15px; cursor: pointer; margin: 0; }
  .agency-opt .a-name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .agency-opt .a-cnt {
    font-size: 11px; color: var(--muted); background: #F1F5F9;
    padding: 1px 6px; border-radius: 999px; font-weight: 700;
  }
  .adv-field { margin-bottom: 10px; }
  .adv-field label {
    display: block; font-size: 11px; font-weight: 700;
    color: var(--muted); text-transform: uppercase; letter-spacing: 0.35px; margin-bottom: 4px;
  }
  .adv-field select {
    width: 100%; padding: 7px 9px; border: 1px solid #CBD5E1;
    border-radius: 7px; font-size: 12.5px; background: #fff; color: var(--text);
  }
  .theme-grid { display: flex; flex-wrap: wrap; gap: 5px; }
  .theme-pill {
    border: 1px solid #CBD5E1; background: #F8FAFC; color: #334155;
    padding: 3px 9px; border-radius: 999px; font-size: 11.5px; font-weight: 600; cursor: pointer;
  }
  .theme-pill:hover { border-color: var(--green); color: var(--green-dark); }
  .theme-pill.active { background: var(--green); color: #fff; border-color: var(--green); }

  /* Active filter chips */
  .active-chips {
    display: none;
    flex-wrap: wrap;
    gap: 6px;
    align-items: center;
    margin-bottom: 10px;
  }
  .active-chips.show { display: flex; }
  .chip {
    display: inline-flex; align-items: center; gap: 5px;
    background: var(--green-soft); border: 1px solid var(--green-border);
    color: var(--green-dark); font-size: 12px; font-weight: 600;
    padding: 3px 10px; border-radius: 999px;
  }
  .chip button {
    border: none; background: transparent; color: var(--green-dark);
    font-size: 14px; font-weight: 700; cursor: pointer; padding: 0; line-height: 1;
  }

  /* Alert Banner for >= 1M tab */
  .hv-banner {
    display: none;
    background: var(--alert-bg);
    border: 1.5px solid var(--alert-border);
    border-radius: 10px;
    padding: 12px 16px;
    margin-bottom: 14px;
    color: #9A3412;
    font-size: 13.5px;
  }
  .hv-banner.show { display: block; }

  .results-bar {
    display: flex;
    justify-content: space-between;
    align-items: center;
    flex-wrap: wrap;
    gap: 8px;
    margin: 6px 2px 12px;
    font-size: 13px;
    color: var(--muted);
  }
  .results-actions {
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
  }

  /* Category Headings (Executive Report Style) */
  .cat-header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    background: var(--green-soft);
    border-left: 5px solid var(--green);
    color: var(--green-dark);
    padding: 10px 16px;
    border-radius: 0 9px 9px 0;
    margin: 22px 0 12px;
    font-size: 15px;
    font-weight: 700;
  }
  .cat-header:first-child { margin-top: 4px; }
  .cat-header .cat-cnt {
    font-size: 12px;
    font-weight: 700;
    background: #fff;
    color: var(--green-dark);
    padding: 2px 10px;
    border-radius: 999px;
    border: 1px solid var(--green-border);
  }

  /* Executive Briefing Cards */
  .card {
    background: var(--card);
    border: 1px solid var(--border);
    border-left: 4px solid var(--green);
    border-radius: 12px;
    padding: 16px 18px 14px;
    margin-bottom: 12px;
    box-shadow: var(--shadow-sm);
    transition: box-shadow 0.14s, border-color 0.14s;
  }
  .card:hover { box-shadow: 0 4px 14px rgba(15,23,42,0.08); }
  .card.hv { border-left-color: var(--alert); background: #FFFCFA; }
  .card.closed { border-left-color: #94A3B8; background: #FAFBFC; opacity: 0.9; }
  .card.compared { box-shadow: 0 0 0 2px var(--purple); }

  .card-top {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    align-items: center;
    margin-bottom: 8px;
  }
  .badge {
    font-size: 11px; font-weight: 700; padding: 2.5px 8px;
    border-radius: 5px; background: #F1F5F9; color: #334155; white-space: nowrap;
  }
  .b-funder { background: var(--green-soft); color: var(--green-dark); border: 1px solid var(--green-border); }
  .b-hv { background: var(--alert-bg); color: var(--alert); border: 1px solid var(--alert-border); }
  .b-new { background: var(--purple-bg); color: var(--purple); border: 1px solid var(--purple-border); }
  .b-urg { background: var(--danger-bg); color: var(--danger); }
  .b-warn { background: var(--amber-bg); color: var(--amber); border: 1px solid var(--amber-border); }
  .b-roll { background: var(--blue-bg); color: var(--blue); border: 1px solid var(--blue-border); }
  .b-adh-alta { background: #DCFCE7; color: #166534; }
  .b-adh-media { background: #F1F5F9; color: #475569; }
  .b-closed { background: #E2E8F0; color: #475569; }
  .b-score-high { background: #065F46; color: #fff; }
  .b-score-mid { background: var(--teal-bg); color: var(--teal); border: 1px solid var(--teal-border); }
  .b-score-low { background: var(--amber-bg); color: var(--amber); border: 1px solid var(--amber-border); }

  /* Score Breakdown Strip inside card */
  .match-strip {
    background: #F8FAFC;
    border: 1px solid var(--border);
    border-radius: 9px;
    padding: 9px 12px;
    margin: 8px 0 11px;
  }
  .match-strip-top {
    display: flex;
    justify-content: space-between;
    align-items: center;
    flex-wrap: wrap;
    gap: 8px;
    margin-bottom: 7px;
  }
  .match-score-pill {
    font-size: 12.5px;
    font-weight: 800;
    color: var(--green-dark);
  }
  .match-tags { display: flex; flex-wrap: wrap; gap: 5px; }
  .match-tag {
    font-size: 10.5px;
    font-weight: 700;
    background: var(--green-soft);
    color: var(--green-dark);
    padding: 2px 7px;
    border-radius: 999px;
  }
  .match-bars {
    display: grid;
    grid-template-columns: repeat(4, minmax(0, 1fr));
    gap: 8px;
  }
  @media (max-width: 680px) {
    .match-bars { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  }
  .mbar-lbl {
    display: flex;
    justify-content: space-between;
    font-size: 10.5px;
    font-weight: 700;
    color: var(--muted);
    margin-bottom: 3px;
  }
  .mbar-track {
    height: 6px;
    background: #E2E8F0;
    border-radius: 999px;
    overflow: hidden;
  }
  .mbar-fill {
    height: 100%;
    background: var(--green);
    border-radius: 999px;
  }

  .card-title {
    font-size: 16px;
    font-weight: 700;
    color: var(--text);
    line-height: 1.35;
    margin: 0 0 3px;
  }
  .card-orig-title {
    font-size: 12px;
    color: var(--muted);
    margin: 0 0 8px;
    font-style: italic;
  }
  .card-summary {
    font-size: 14px;
    color: var(--text-body);
    margin: 6px 0 12px;
    line-height: 1.55;
  }

  /* 3-Column Essential Info Grid */
  .info-grid {
    display: grid;
    grid-template-columns: 1fr 0.9fr 1.45fr;
    gap: 10px;
    margin-bottom: 12px;
  }
  @media (max-width: 780px) {
    .info-grid { grid-template-columns: 1fr; }
    .dd-menu { left: 0; right: auto; }
  }
  .info-box {
    background: #F8FAFC;
    border: 1px solid var(--border);
    border-radius: 9px;
    padding: 9px 12px;
    font-size: 13px;
    color: var(--text);
  }
  .info-box.partner-yes {
    background: var(--blue-bg);
    border-color: var(--blue-border);
  }
  .info-box.partner-no {
    background: var(--green-soft);
    border-color: var(--green-border);
  }
  .info-label {
    font-size: 11px;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.35px;
    color: var(--muted);
    margin-bottom: 3px;
  }
  .info-box.partner-yes .info-label { color: #1E40AF; }
  .info-box.partner-no .info-label { color: var(--green-dark); }
  .info-val { font-weight: 600; line-height: 1.38; }

  .card-notes {
    background: var(--amber-bg);
    border: 1px solid var(--amber-border);
    color: #92400E;
    border-radius: 8px;
    padding: 7px 11px;
    font-size: 12.5px;
    margin-bottom: 10px;
  }

  .card-foot {
    display: flex;
    justify-content: space-between;
    align-items: center;
    flex-wrap: wrap;
    gap: 10px;
    padding-top: 10px;
    border-top: 1px solid #F1F5F9;
    font-size: 12.5px;
    color: var(--muted);
  }
  .card-actions { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; }
  .btn-sm {
    border: 1px solid #CBD5E1;
    background: #fff;
    color: #334155;
    padding: 6px 10px;
    border-radius: 7px;
    font-size: 12px;
    font-weight: 600;
    cursor: pointer;
    text-decoration: none;
    display: inline-flex;
    align-items: center;
    gap: 4px;
  }
  .btn-sm:hover { background: #F1F5F9; }
  .btn-sm.is-saved { background: #FEF3C7; border-color: #F59E0B; color: #92400E; }
  .btn-sm.is-compared { background: var(--purple-bg); border-color: var(--purple); color: var(--purple); }
  .btn-green { background: var(--green); color: #fff; border-color: var(--green); }
  .btn-green:hover { background: var(--green-dark); }

  .empty {
    text-align: center; padding: 44px 20px; background: var(--card);
    border: 1px dashed #CBD5E1; border-radius: 12px; color: var(--muted); font-size: 14px;
  }

  /* Regional Panorama Box */
  .panorama-box {
    background: var(--card);
    border: 1px solid var(--green-border);
    border-left: 5px solid var(--green);
    border-radius: 12px;
    padding: 18px 22px;
    margin-top: 28px;
    box-shadow: var(--shadow-sm);
  }
  .panorama-box h2 {
    margin: 0 0 10px;
    font-size: 16px;
    color: var(--green-dark);
  }
  .panorama-box p {
    margin: 6px 0;
    font-size: 13.5px;
    color: var(--text-body);
    line-height: 1.55;
  }
  .panorama-box a { color: var(--green); font-weight: 700; text-decoration: none; }
  .panorama-box a:hover { text-decoration: underline; }

  /* Floating Compare Dock */
  .compare-dock {
    position: fixed;
    bottom: 16px;
    left: 50%;
    transform: translateX(-50%);
    background: #0F172A;
    color: #fff;
    padding: 10px 16px;
    border-radius: 12px;
    box-shadow: var(--shadow-pop);
    display: none;
    align-items: center;
    gap: 12px;
    z-index: 400;
    max-width: calc(100vw - 24px);
    flex-wrap: wrap;
  }
  .compare-dock.show { display: flex; }
  .compare-dock .btn-dock {
    border: none;
    background: var(--green);
    color: #fff;
    padding: 7px 13px;
    border-radius: 8px;
    font-size: 12.5px;
    font-weight: 700;
    cursor: pointer;
  }
  .compare-dock .btn-dock:hover { background: #0D8A56; }
  .compare-dock .btn-dock-clear {
    border: 1px solid rgba(255,255,255,0.28);
    background: transparent;
    color: #E2E8F0;
    padding: 6px 10px;
    border-radius: 8px;
    font-size: 12px;
    font-weight: 600;
    cursor: pointer;
  }

  /* Modals (Details + Compare) */
  .modal-backdrop {
    position: fixed;
    inset: 0;
    background: rgba(15,23,42,0.56);
    display: none;
    align-items: center;
    justify-content: center;
    padding: 18px;
    z-index: 600;
  }
  .modal-backdrop.open { display: flex; }
  .modal-box {
    background: #fff;
    border-radius: 14px;
    width: 100%;
    max-width: 780px;
    max-height: 90vh;
    overflow-y: auto;
    box-shadow: var(--shadow-pop);
    display: flex;
    flex-direction: column;
  }
  .modal-box.wide { max-width: 1040px; }
  .modal-head {
    padding: 16px 20px 12px;
    border-bottom: 1px solid var(--border);
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    gap: 12px;
    position: sticky;
    top: 0;
    background: #fff;
    z-index: 5;
  }
  .modal-head h2 { margin: 4px 0 0; font-size: 18px; line-height: 1.3; color: var(--text); }
  .modal-close {
    border: 1px solid var(--border);
    background: #F8FAFC;
    color: var(--text);
    width: 32px;
    height: 32px;
    border-radius: 8px;
    font-size: 18px;
    cursor: pointer;
    flex-shrink: 0;
  }
  .modal-body { padding: 16px 20px; font-size: 13.5px; color: var(--text-body); }
  .modal-section { margin-bottom: 14px; }
  .modal-section h4 {
    margin: 0 0 6px;
    font-size: 11.5px;
    text-transform: uppercase;
    letter-spacing: 0.4px;
    color: var(--muted);
  }
  .modal-foot {
    padding: 12px 20px;
    border-top: 1px solid var(--border);
    display: flex;
    justify-content: space-between;
    align-items: center;
    flex-wrap: wrap;
    gap: 8px;
    background: #F8FAFC;
    position: sticky;
    bottom: 0;
  }
  .compare-table-wrap { overflow-x: auto; }
  .compare-table {
    width: 100%;
    border-collapse: collapse;
    font-size: 13px;
  }
  .compare-table th, .compare-table td {
    border: 1px solid var(--border);
    padding: 9px 11px;
    vertical-align: top;
    text-align: left;
  }
  .compare-table th {
    background: #F8FAFC;
    color: var(--muted);
    font-size: 11.5px;
    text-transform: uppercase;
    width: 140px;
  }

  .toast {
    position: fixed; bottom: 20px; right: 20px;
    background: #0F172A; color: #fff; padding: 10px 16px;
    border-radius: 9px; font-size: 13px; font-weight: 600;
    opacity: 0; pointer-events: none; transition: opacity 0.2s; z-index: 999;
  }
  .toast.show { opacity: 1; }
  .no-js-banner {
    background: var(--blue-bg);
    border: 1px solid var(--blue-border);
    color: var(--blue);
    border-radius: 10px;
    padding: 11px 15px;
    font-size: 13px;
    margin-bottom: 14px;
    line-height: 1.5;
  }
  .js-ready .no-js-banner { display: none; }
  footer {
    text-align: center;
    font-size: 12px;
    color: var(--muted);
    margin-top: 20px;
  }
</style>
</head>
<body>
<header>
  <div class="header-inner">
    <div>
      <div class="eyebrow">Embrapa Amazônia Ocidental • Manaus/AM</div>
      <h1>__PAGE_TITLE__</h1>
      <div class="header-meta">Atualizado em __REF_DATE__ • Radar de editais nacionais, internacionais e Amazonas/SUFRAMA com match 0–100, agenda .ics e comparador</div>
    </div>
    <div class="header-actions">
      <button class="btn-header-ghost" id="btnExportCsv" type="button" title="Baixar editais filtrados em CSV (Excel)">⬇️ Exportar CSV</button>
      <button class="btn-header-ghost" id="btnShareLink" type="button" title="Copiar link com os filtros atuais">🔗 Copiar link</button>
      <button class="btn-copy-top" id="btnCopyFiltered" type="button" title="Copia os editais exibidos em formato limpo para colar no Gmail">📧 Copiar para Gmail</button>
    </div>
  </div>
</header>

<main>
  <div class="no-js-banner" id="noJsBanner">
    <strong>ℹ️ Visualização simplificada:</strong> este visualizador bloqueou os filtros interativos (comum em pré-visualizações do Google Drive, WhatsApp ou celular). Todos os editais estão listados abaixo — para usar a busca e os filtros, <strong>baixe o arquivo e abra no navegador</strong> (Chrome, Safari ou Edge).
  </div>

  <div class="kpi-grid">
    <button class="kpi kpi-open active" id="kpiOpen" type="button">
      <span class="kpi-lbl">📋 Editais Abertos</span>
      <span class="kpi-num" id="kpiOpenNum">__KPI_OPEN__</span>
    </button>
    <button class="kpi kpi-hv" id="kpiHv" type="button" title="Editais a partir de R$ 1 Milhão">
      <span class="kpi-lbl">💰 ≥ R$ 1 Milhão</span>
      <span class="kpi-num" id="kpiHvNum">__KPI_HV__</span>
    </button>
    <button class="kpi kpi-urg" id="kpiUrg" type="button">
      <span class="kpi-lbl">⏳ Prazo Próximo (≤ 15d)</span>
      <span class="kpi-num" id="kpiUrgNum">__KPI_URG__</span>
    </button>
    <button class="kpi kpi-dir" id="kpiDirect" type="button">
      <span class="kpi-lbl">✅ Submissão Direta</span>
      <span class="kpi-num" id="kpiDirectNum">__KPI_DIRECT__</span>
    </button>
  </div>

  <!-- Interactive 30-day deadline timeline -->
  <section class="timeline-card" id="timelineSection">
    <div class="timeline-head">
      <div class="timeline-title">📅 Prazos dos próximos 30 dias</div>
      <div class="timeline-sub" id="timelineSummary">Clique em um marco para filtrar os editais que encerram até aquela data.</div>
    </div>
    <div class="timeline-track-wrap">
      <div class="timeline-axis" id="timelineAxis"></div>
      <div class="timeline-ticks">
        <span>Hoje</span><span>+7d</span><span>+14d</span><span>+21d</span><span>+30d</span>
      </div>
    </div>
  </section>

  <!-- Researcher CPAA Profile Matcher (0-100) -->
  <section class="profile-card" id="profileCard">
    <div class="profile-header" id="profileToggle">
      <div class="profile-title-wrap">
        <span class="profile-title">🎯 Match por Perfil CPAA (Nota 0–100 explicável)</span>
        <span class="profile-status" id="profileStatus">Personalizar por linha de pesquisa ▾</span>
      </div>
      <span style="font-size:12px;color:var(--muted);font-weight:600;">Ordena editais por Tema (50) + Elegibilidade (30) + Prazo (10) + Valor (10)</span>
    </div>
    <div class="profile-body">
      <div class="preset-row" id="cpaaPresets">
        <span class="preset-lbl">Linhas da CPAA:</span>
      </div>
      <div class="profile-grid">
        <div class="p-field">
          <label for="profileTopics">O que você pesquisa ou quer financiar? (separe por vírgula)</label>
          <input id="profileTopics" type="text" placeholder="Ex.: guaraná, sistemas agroflorestais, tambaqui, carbono no solo, bioinsumos">
        </div>
        <div class="p-field">
          <label for="profileRole">Formato de submissão preferido</label>
          <select id="profileRole">
            <option value="">Qualquer formato (Embrapa ou rede)</option>
            <option value="proponente">Embrapa como Proponente Principal</option>
            <option value="pesquisador">Pesquisador(a) Individual / Bolsa</option>
            <option value="parceria">Em Rede / Parceria com Empresa ou Cooperativa</option>
          </select>
        </div>
        <div class="p-field">
          <label for="profileBudget">Valor mínimo desejado (R$)</label>
          <input id="profileBudget" type="number" min="0" step="50000" placeholder="Ex.: 500000">
        </div>
      </div>
      <div class="profile-foot">
        <label class="profile-check">
          <input type="checkbox" id="profileHidePartner">
          Ocultar editais que exigem parceria externa obrigatória
        </label>
        <div style="display:flex;gap:8px;align-items:center;">
          <button type="button" class="btn-sm" id="btnClearProfile">Limpar perfil</button>
          <button type="button" class="btn-sm btn-green" id="btnApplyProfile">Ordenar para meu perfil</button>
        </div>
      </div>
    </div>
  </section>

  <div class="tabs" id="tabsBar">
    <button class="tab active" data-tab="aberto" type="button">Editais Abertos <span class="tab-count" id="cntTabAberto">__KPI_OPEN__</span></button>
    <button class="tab" data-tab="hv" type="button">💰 Alto Valor (≥ R$ 1 Milhão) <span class="tab-count" id="cntTabHv">__KPI_HV__</span></button>
    <button class="tab" data-tab="saved" type="button">⭐ Salvos <span class="tab-count" id="cntTabSaved">0</span></button>
  </div>

  <div class="toolbar">
    <div class="search-wrap">
      <span class="search-icon">🔍</span>
      <input id="searchInput" type="text" placeholder="Buscar tema (ex.: bioeconomia, açaí, clima, cooperativa), agência ou valor...">
      <button class="clear-btn" id="clearSearch" type="button" title="Limpar busca">×</button>
    </div>

    <div class="scope-bar" id="scopeButtons">__SCOPE_BUTTONS_HTML__</div>

    <div class="dd-wrap">
      <button class="dd-btn" id="agencyDropdownBtn" type="button">🏛️ Agências ▾</button>
      <div class="dd-menu" id="agencyMenu">
        <div class="dd-head">
          <span>Escolher agência financiadora</span>
          <button class="dd-link" id="btnClearAgencies" type="button">Limpar</button>
        </div>
        <div class="agency-list" id="agencyPills"></div>
      </div>
    </div>

    <div class="dd-wrap">
      <button class="dd-btn" id="filtersDropdownBtn" type="button">📂 Filtros &amp; Parceria ▾</button>
      <div class="dd-menu" id="filtersMenu">
        <div class="dd-head">
          <span>Refinar lista</span>
          <button class="dd-link" id="btnReset" type="button">Limpar tudo</button>
        </div>
        <div class="adv-field">
          <label for="partnerSelect">Exige parceria externa?</label>
          <select id="partnerSelect">
            <option value="">Todos os formatos</option>
            <option value="direct">Não — só Embrapa ou pesquisador(a)</option>
            <option value="partner">Sim — exige empresa, cooperativa ou rede</option>
          </select>
        </div>
        <div class="adv-field">
          <label for="deadlineTypeSelect">Tipo de prazo</label>
          <select id="deadlineTypeSelect">
            <option value="">Todos os prazos</option>
            <option value="fixed">Com data de encerramento</option>
            <option value="rolling">Fluxo contínuo</option>
            <option value="30">Encerra em até 30 dias</option>
            <option value="60">Encerra em até 60 dias</option>
          </select>
        </div>
        <div class="adv-field">
          <label for="catSelect">Categoria de Pesquisa</label>
          <select id="catSelect"><option value="">Todas as categorias</option></select>
        </div>
        <div class="adv-field">
          <label for="adhSelect">Grau de Aderência</label>
          <select id="adhSelect">
            <option value="">Alta e Média</option>
            <option value="Alta">Somente Alta</option>
            <option value="Média">Somente Média</option>
          </select>
        </div>
        <div class="adv-field">
          <label for="sortSelect">Organizar por</label>
          <select id="sortSelect">
            <option value="category">Por categoria (formato relatório)</option>
            <option value="match">Mais aderentes ao perfil (0–100)</option>
            <option value="deadline">Prazo mais próximo primeiro</option>
            <option value="value">Maior valor disponível</option>
            <option value="agency">Agência (A–Z)</option>
          </select>
        </div>
        <div class="adv-field" style="margin-bottom:2px;">
          <label>Temas rápidos</label>
          <div class="theme-grid" id="themePills"></div>
        </div>
      </div>
    </div>
  </div>

  <div class="active-chips" id="activeChips"></div>

  <div class="hv-banner" id="hvBanner">
    <strong>ALERTA PRIORITÁRIO — Editais a partir de R$ 1 Milhão:</strong> oportunidades de grande porte abertas para a Embrapa Amazônia Ocidental (como proponente principal, parceira em rede/cooperativa ou pesquisador individual).
  </div>

  <div class="results-bar">
    <div id="resultsCount">__RESULTS_COUNT__</div>
    <div class="results-actions" id="resultsHint"></div>
  </div>

  <div id="cardsList">__INITIAL_CARDS_HTML__</div>

  <section class="panorama-box" id="panoramaBox">__INITIAL_PANORAMA_HTML__</section>

  <footer>
    Confirme sempre prazos, erratas e exigências de submissão diretamente no link oficial de cada edital antes do envio da proposta.
  </footer>
</main>

<!-- Floating Compare Dock -->
<div class="compare-dock" id="compareDock">
  <span id="compareDockText">⚖️ 0 editais selecionados para comparar</span>
  <button type="button" class="btn-dock" id="btnOpenCompare">Comparar lado a lado</button>
  <button type="button" class="btn-dock-clear" id="btnClearCompare">Limpar</button>
</div>

<!-- Details & Match Breakdown Modal -->
<div class="modal-backdrop" id="detailModal" role="dialog" aria-modal="true">
  <div class="modal-box">
    <div class="modal-head">
      <div>
        <div class="card-top" id="modalBadges" style="margin-bottom:4px;"></div>
        <h2 id="modalTitle"></h2>
      </div>
      <button type="button" class="modal-close" id="btnCloseDetail" title="Fechar">×</button>
    </div>
    <div class="modal-body" id="modalBody"></div>
    <div class="modal-foot" id="modalFoot"></div>
  </div>
</div>

<!-- Side-by-Side Comparison Modal -->
<div class="modal-backdrop" id="compareModal" role="dialog" aria-modal="true">
  <div class="modal-box wide">
    <div class="modal-head">
      <div>
        <div class="eyebrow" style="color:var(--green-dark);">Comparador de Oportunidades • Embrapa CPAA</div>
        <h2>Comparação Lado a Lado</h2>
      </div>
      <button type="button" class="modal-close" id="btnCloseCompare" title="Fechar">×</button>
    </div>
    <div class="modal-body">
      <div class="compare-table-wrap" id="compareTableWrap"></div>
    </div>
  </div>
</div>

<div class="toast" id="toast"></div>

<script id="editais-data" type="application/json">__DATA_JSON__</script>
<script>
(function() {
  document.documentElement.classList.add('js-ready');
  const noJsBanner = document.getElementById('noJsBanner');
  if (noJsBanner) noJsBanner.style.display = 'none';
  const DATA = JSON.parse(document.getElementById('editais-data').textContent || '{}');
  const ITEMS = DATA.items || [];
  const CATEGORIES = DATA.categories || [];
  const SAVED_KEY = 'cpaa_radar_saved_v1';
  const PROFILE_KEY = 'cpaa_radar_profile_v1';

  const CPAA_PRESETS = [
    { id: 'saf', label: '🌳 Agrofloresta & Manejo', topics: 'sistemas agroflorestais, agrofloresta, manejo florestal, restauração, recuperação de áreas degradadas, silvicultura' },
    { id: 'bio', label: '🌿 Bioeconomia & Amazônia', topics: 'bioeconomia, sociobioeconomia, sociobiodiversidade, biodiversidade, bioinsumos, cadeias de valor, amazônia' },
    { id: 'frut', label: '🍍 Fruticultura & Culturas', topics: 'fruticultura, guaraná, cupuaçu, açaí, banana, citros, cacau, mandioca, dendê, seringueira, agricultura familiar' },
    { id: 'aqui', label: '🐟 Piscicultura & Aquicultura', topics: 'piscicultura, aquicultura, pesca, tambaqui, pirarucu, recursos pesqueiros' },
    { id: 'clima', label: '🌎 Clima, Solo & Carbono', topics: 'mudanças climáticas, carbono, descarbonização, solo, biochar, recursos hídricos, economia circular' },
    { id: 'biotec', label: '🧬 Biotecnologia & Sanidade', topics: 'biotecnologia, genômica, sanidade vegetal, fitossanidade, agricultura digital, drones, sensoriamento remoto, inovação aberta' }
  ];

  const QUICK_THEMES = [
    { label: 'Bioeconomia', query: 'bioeconomia ppbio' },
    { label: 'Floresta & Clima', query: 'floresta clima carbono forest climate' },
    { label: 'Biodiversidade', query: 'biodiversidade biodiversity' },
    { label: 'Agricultura Familiar', query: 'agricultura familiar cooperativa cooperamais' },
    { label: 'Aquicultura & Pesca', query: 'aquicultura piscicultura pesca aquaculture' },
    { label: 'Bolsas & Eventos', query: 'bolsa produtividade evento congresso curso' },
    { label: 'SUFRAMA / ZFM', query: 'suframa capda ppbio ppfrh ppi zfm' }
  ];

  const SCOPE_LABELS = {
    '': 'Todos',
    'internacional': 'Internacional',
    'nacional': 'Nacional',
    'regional_am': 'Amazonas / SUFRAMA'
  };

  function loadStorage(key, fallback) {
    try {
      const raw = localStorage.getItem(key);
      return raw ? JSON.parse(raw) : fallback;
    } catch (e) { return fallback; }
  }
  function saveStorage(key, val) {
    try { localStorage.setItem(key, JSON.stringify(val)); } catch (e) {}
  }

  const savedProfile = loadStorage(PROFILE_KEY, {});
  const state = {
    tab: 'aberto',
    agencies: [],
    query: '',
    category: '',
    adherence: '',
    partner: '',
    deadlineType: '',
    maxDays: null,
    scope: '',
    sort: 'category',
    onlyUrgent: false,
    quickTheme: '',
    quickTerms: [],
    savedUids: new Set(loadStorage(SAVED_KEY, [])),
    compareUids: [],
    profile: {
      presetId: savedProfile.presetId || '',
      topics: savedProfile.topics || '',
      role: savedProfile.role || '',
      budget: savedProfile.budget || '',
      hidePartner: !!savedProfile.hidePartner
    }
  };

  const norm = s => String(s || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
  const esc = s => String(s || '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const toast = msg => {
    const el = document.getElementById('toast');
    el.textContent = msg;
    el.classList.add('show');
    clearTimeout(toast._t);
    toast._t = setTimeout(() => el.classList.remove('show'), 2400);
  };

  const openItems = ITEMS.filter(x => x.status === 'aberto');
  const hvItems = openItems.filter(x => x.is_high_value);
  const urgItems = openItems.filter(x => x.days_remaining !== null && x.days_remaining >= 0 && x.days_remaining <= 15);
  const directItems = openItems.filter(x => !x.needs_partner);

  document.getElementById('kpiOpenNum').textContent = openItems.length;
  document.getElementById('kpiHvNum').textContent = hvItems.length;
  document.getElementById('kpiUrgNum').textContent = urgItems.length;
  document.getElementById('kpiDirectNum').textContent = directItems.length;
  document.getElementById('cntTabAberto').textContent = openItems.length;
  document.getElementById('cntTabHv').textContent = hvItems.length;

  const catSel = document.getElementById('catSelect');
  CATEGORIES.forEach(cat => {
    const opt = document.createElement('option');
    opt.value = cat; opt.textContent = cat; catSel.appendChild(opt);
  });

  function isProfileActive() {
    return !!(state.profile.topics.trim() || state.profile.role || state.profile.budget || state.profile.hidePartner);
  }

  /* Transparent 0-100 Match Engine (Tema 50 + Elegibilidade 30 + Prazo 10 + Valor 10) */
  function computeMatch(e) {
    const hay = norm([
      e.title, e.original_title, e.summary, e.agency, e.funder,
      e.category, e.modality, e.partnership_info, (e.matched_themes || []).join(' ')
    ].join(' '));

    const topicTokens = state.profile.topics
      .split(/[,;\n]+/)
      .map(s => norm(s).trim())
      .filter(s => s.length >= 2);

    const matchedKeywords = [];
    let topicScore = 0;

    if (topicTokens.length) {
      let hits = 0;
      topicTokens.forEach(tk => {
        if (hay.includes(tk)) {
          hits += 1;
          matchedKeywords.push(tk);
        } else {
          const words = tk.split(/\s+/).filter(w => w.length >= 4);
          if (words.length && words.every(w => hay.includes(w))) {
            hits += 0.85;
            matchedKeywords.push(tk);
          }
        }
      });
      const ratio = Math.min(1, hits / Math.min(topicTokens.length, 3));
      const baseAdh = e.adherence === 'Alta' ? 12 : (e.adherence === 'Média' ? 7 : 3);
      topicScore = Math.round(Math.min(50, baseAdh + ratio * 38));
    } else {
      const themesCount = (e.matched_themes || []).length;
      const baseAdh = e.adherence === 'Alta' ? 38 : (e.adherence === 'Média' ? 28 : 16);
      topicScore = Math.min(50, baseAdh + Math.min(12, themesCount * 4));
    }

    // Eligibility & Partnership (0-30)
    const eligLow = norm(e.eligibility || '');
    let eligScore = 22;
    let eligNote = 'Elegível para a Embrapa Amazônia Ocidental.';
    if (state.profile.role === 'proponente') {
      if (!e.needs_partner && eligLow.includes('proponente')) { eligScore = 30; eligNote = 'Alinhado: Embrapa pode submeter como proponente principal.'; }
      else if (!e.needs_partner) { eligScore = 26; eligNote = 'Submissão direta disponível sem parceria obrigatória.'; }
      else { eligScore = 15; eligNote = 'Exige parceria externa além da Embrapa.'; }
    } else if (state.profile.role === 'pesquisador') {
      if (eligLow.includes('pesquisador') || hay.includes('bolsa') || !e.needs_partner) { eligScore = 29; eligNote = 'Compatível com submissão individual ou pesquisador(a).'; }
      else { eligScore = 16; eligNote = 'Foco institucional ou em rede; confira regras de proponente.'; }
    } else if (state.profile.role === 'parceria') {
      if (e.needs_partner || eligLow.includes('parceira') || hay.includes('empresa') || hay.includes('cooperativa')) { eligScore = 30; eligNote = 'Ideal para submissão em rede / parceria externa.'; }
      else { eligScore = 24; eligNote = 'Aceita submissão direta (também permite rede).'; }
    } else {
      eligScore = !e.needs_partner ? 28 : 23;
      eligNote = !e.needs_partner ? 'Submissão direta pela Embrapa ou pesquisador(a).' : 'Elegível em rede / parceria externa.';
    }

    // Deadline Window (0-10)
    let deadlineScore = 7;
    let deadlineNote = 'Prazo não informado no resumo.';
    if (e.is_rolling) {
      deadlineScore = 10;
      deadlineNote = 'Fluxo contínuo — flexibilidade total para preparar proposta.';
    } else if (e.days_remaining !== null && e.days_remaining >= 0) {
      if (e.days_remaining >= 20) { deadlineScore = 10; deadlineNote = 'Boa janela de preparação (' + e.days_remaining + ' dias).'; }
      else if (e.days_remaining >= 10) { deadlineScore = 8; deadlineNote = 'Janela moderada (' + e.days_remaining + ' dias).'; }
      else if (e.days_remaining >= 5) { deadlineScore = 6; deadlineNote = 'Prazo apertado (' + e.days_remaining + ' dias).'; }
      else { deadlineScore = 4; deadlineNote = 'Prazo muito curto (' + e.days_remaining + ' dias).'; }
    }

    // Value / Budget (0-10)
    const targetBudget = parseFloat(state.profile.budget) || 0;
    const valBrl = Number(e.best_value_brl || 0);
    let valueScore = 6;
    let valueNote = 'Valor não informado explicitamente no resumo.';
    if (targetBudget > 0) {
      if (valBrl >= targetBudget) { valueScore = 10; valueNote = 'Atende ou supera o valor desejado.'; }
      else if (valBrl > 0) { valueScore = Math.max(3, Math.round((valBrl / targetBudget) * 8)); valueNote = 'Valor informado abaixo da meta definida.'; }
      else { valueScore = 5; valueNote = 'Valor não informado; conferir limites no edital oficial.'; }
    } else if (e.is_high_value) {
      valueScore = 10; valueNote = 'Edital de alto porte (≥ R$ 1 milhão).';
    } else if (valBrl > 0) {
      valueScore = 8; valueNote = 'Valor disponível informado no edital.';
    }

    const total = Math.max(0, Math.min(100, topicScore + eligScore + deadlineScore + valueScore));
    let tier = 'Pode interessar';
    let tierCls = 'b-score-low';
    if (total >= 80) { tier = 'Muito aderente'; tierCls = 'b-score-high'; }
    else if (total >= 65) { tier = 'Aderente'; tierCls = 'b-score-mid'; }

    return {
      total, tier, tierCls,
      topicScore, eligScore, deadlineScore, valueScore,
      eligNote, deadlineNote, valueNote,
      matchedKeywords: matchedKeywords.slice(0, 5)
    };
  }

  /* RFC 5545 .ics calendar generator (100% client-side!) */
  function downloadIcs(e) {
    if (!e.deadline_iso) {
      toast('Este edital não possui data fixa de encerramento.');
      return;
    }
    const cleanDate = e.deadline_iso.replace(/-/g, '');
    if (!/^\d{8}$/.test(cleanDate)) {
      toast('Data do edital em formato não reconhecido.');
      return;
    }
    const dtObj = new Date(
      parseInt(cleanDate.slice(0, 4), 10),
      parseInt(cleanDate.slice(4, 6), 10) - 1,
      parseInt(cleanDate.slice(6, 8), 10)
    );
    dtObj.setDate(dtObj.getDate() + 1);
    const nextDate = dtObj.getFullYear().toString() +
      String(dtObj.getMonth() + 1).padStart(2, '0') +
      String(dtObj.getDate()).padStart(2, '0');
    const escIcs = s => String(s || '').replace(/\\/g, '\\\\').replace(/;/g, '\\;').replace(/,/g, '\\,').replace(/\n/g, '\\n');
    const desc = [
      'Agência: ' + e.agency,
      'Valor: ' + e.value_text,
      'Parceria: ' + e.partnership_info,
      'Link oficial: ' + e.url
    ].join('\\n');
    const ics = [
      'BEGIN:VCALENDAR',
      'VERSION:2.0',
      'PRODID:-//Embrapa CPAA//Radar de Editais//PT-BR',
      'BEGIN:VEVENT',
      'UID:' + (e.uid || cleanDate) + '@cpaa.embrapa.br',
      'DTSTART;VALUE=DATE:' + cleanDate,
      'DTEND;VALUE=DATE:' + nextDate,
      'SUMMARY:Prazo Edital (' + escIcs(e.funder) + '): ' + escIcs(e.title),
      'DESCRIPTION:' + desc,
      'URL:' + e.url,
      'BEGIN:VALARM',
      'TRIGGER:-P7D',
      'ACTION:DISPLAY',
      'DESCRIPTION:Faltam 7 dias para o encerramento do edital!',
      'END:VALARM',
      'END:VEVENT',
      'END:VCALENDAR'
    ].join('\r\n');

    const blob = new Blob([ics], { type: 'text/calendar;charset=utf-8' });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = 'prazo_' + (e.uid || 'edital').slice(0, 12) + '.ics';
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    setTimeout(() => URL.revokeObjectURL(a.href), 1500);
    toast('Lembrete .ics baixado (com aviso 7 dias antes)!');
  }

  /* CSV bulk export of currently filtered items */
  function exportFilteredCsv(list) {
    if (!list.length) { toast('Nenhum edital visível para exportar.'); return; }
    const cols = ['Nota Match', 'Título', 'Agência', 'Escopo', 'Categoria', 'Valor', 'Prazo', 'Dias Restantes', 'Parceria', 'Aderência', 'URL Oficial'];
    const q = v => '"' + String(v == null ? '' : v).replace(/"/g, '""') + '"';
    const rows = [cols.map(q).join(';')];
    list.forEach(e => {
      const m = computeMatch(e);
      rows.push([
        m.total, e.title, e.agency, SCOPE_LABELS[e.scope] || e.scope, e.category,
        e.value_text, e.deadline_text, e.days_remaining == null ? '' : e.days_remaining,
        e.partnership_info, e.adherence, e.url
      ].map(q).join(';'));
    });
    const blob = new Blob(['\uFEFF' + rows.join('\r\n')], { type: 'text/csv;charset=utf-8;' });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = 'editais_cpaa_filtrados.csv';
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    setTimeout(() => URL.revokeObjectURL(a.href), 1500);
    toast('CSV exportado com ' + list.length + ' edital(is)!');
  }

  /* Shareable URL hash */
  function buildShareHash() {
    const p = new URLSearchParams();
    if (state.tab !== 'aberto') p.set('tab', state.tab);
    if (state.query.trim()) p.set('q', state.query.trim());
    if (state.scope) p.set('scope', state.scope);
    if (state.agencies.length) p.set('ag', state.agencies.join('|'));
    if (state.category) p.set('cat', state.category);
    if (state.adherence) p.set('adh', state.adherence);
    if (state.partner) p.set('par', state.partner);
    if (state.deadlineType) p.set('dl', state.deadlineType);
    if (state.maxDays !== null) p.set('days', String(state.maxDays));
    if (state.onlyUrgent) p.set('urg', '1');
    if (state.sort !== 'category') p.set('sort', state.sort);
    if (state.profile.topics.trim()) p.set('pt', state.profile.topics.trim());
    if (state.profile.role) p.set('pr', state.profile.role);
    if (state.profile.budget) p.set('pb', state.profile.budget);
    return p.toString();
  }

  function applyHashOnLoad() {
    const raw = (window.location.hash || '').replace(/^#/, '');
    if (!raw) return;
    const p = new URLSearchParams(raw);
    if (p.get('tab')) state.tab = p.get('tab');
    if (p.get('q')) state.query = p.get('q');
    if (p.get('scope')) state.scope = p.get('scope');
    if (p.get('ag')) state.agencies = p.get('ag').split('|').filter(Boolean);
    if (p.get('cat')) state.category = p.get('cat');
    if (p.get('adh')) state.adherence = p.get('adh');
    if (p.get('par')) state.partner = p.get('par');
    if (p.get('dl')) state.deadlineType = p.get('dl');
    if (p.get('days')) state.maxDays = parseInt(p.get('days'), 10);
    if (p.get('urg') === '1') state.onlyUrgent = true;
    if (p.get('sort')) state.sort = p.get('sort');
    if (p.get('pt')) state.profile.topics = p.get('pt');
    if (p.get('pr')) state.profile.role = p.get('pr');
    if (p.get('pb')) state.profile.budget = p.get('pb');
  }

  function baseTabItems() {
    if (state.tab === 'hv') return hvItems;
    if (state.tab === 'saved') return openItems.filter(x => state.savedUids.has(x.uid));
    return openItems;
  }

  function renderTimeline(pool) {
    const sec = document.getElementById('timelineSection');
    const axis = document.getElementById('timelineAxis');
    const summary = document.getElementById('timelineSummary');
    const within30 = pool.filter(x => x.days_remaining !== null && x.days_remaining >= 0 && x.days_remaining <= 30 && !x.is_rolling);
    if (!within30.length) {
      sec.classList.remove('show');
      return;
    }
    sec.classList.add('show');
    summary.textContent = within30.length + ' edital(is) encerram nos próximos 30 dias. Clique em um marco para filtrar até aquela data.';
    axis.innerHTML = '';

    // Group by day bucket (within 2-day proximity so pins don't overlap)
    const buckets = [];
    within30.slice().sort((a, b) => a.days_remaining - b.days_remaining).forEach(item => {
      const last = buckets[buckets.length - 1];
      if (last && Math.abs(item.days_remaining - last.day) <= 2) {
        last.items.push(item);
        last.maxDay = Math.max(last.maxDay, item.days_remaining);
      } else {
        buckets.push({ day: item.days_remaining, maxDay: item.days_remaining, items: [item] });
      }
    });

    buckets.forEach(b => {
      const pct = Math.max(4, Math.min(96, (b.maxDay / 30) * 100));
      const first = b.items[0];
      const shortAgency = String(first.funder || first.agency || '').split(/[\/(]/)[0].trim().slice(0, 11);
      const extra = b.items.length > 1 ? ' +' + (b.items.length - 1) : '';
      const btn = document.createElement('button');
      btn.type = 'button';
      const urgCls = b.maxDay <= 15 ? ' urg' : (b.maxDay <= 22 ? ' warn' : '');
      const actCls = state.maxDays === b.maxDay ? ' active' : '';
      btn.className = 'tl-pin' + urgCls + actCls;
      btn.style.left = pct + '%';
      btn.title = b.items.map(x => x.funder + ': ' + x.title + ' (' + x.days_remaining + 'd)').join('\n');
      btn.textContent = shortAgency + extra + ' · ' + b.maxDay + 'd';
      btn.onclick = () => {
        state.maxDays = (state.maxDays === b.maxDay) ? null : b.maxDay;
        render();
      };
      axis.appendChild(btn);
    });
  }

  function renderProfilePresets() {
    const row = document.getElementById('cpaaPresets');
    row.innerHTML = '<span class="preset-lbl">Linhas da CPAA:</span>';
    CPAA_PRESETS.forEach(pr => {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'preset-btn' + (state.profile.presetId === pr.id ? ' active' : '');
      btn.textContent = pr.label;
      btn.onclick = () => {
        if (state.profile.presetId === pr.id) {
          state.profile.presetId = '';
          state.profile.topics = '';
        } else {
          state.profile.presetId = pr.id;
          state.profile.topics = pr.topics;
          state.sort = 'match';
          document.getElementById('sortSelect').value = 'match';
        }
        document.getElementById('profileTopics').value = state.profile.topics;
        saveStorage(PROFILE_KEY, state.profile);
        render();
      };
      row.appendChild(btn);
    });

    const statusEl = document.getElementById('profileStatus');
    if (isProfileActive()) {
      const presetObj = CPAA_PRESETS.find(p => p.id === state.profile.presetId);
      statusEl.textContent = presetObj ? ('Ativo: ' + presetObj.label) : 'Perfil ativo (Match 0–100)';
      statusEl.classList.add('is-active');
    } else {
      statusEl.textContent = 'Personalizar por linha de pesquisa ▾';
      statusEl.classList.remove('is-active');
    }
  }

  function renderScopeButtons() {
    const pool = baseTabItems();
    const wrap = document.getElementById('scopeButtons');
    wrap.innerHTML = '';
    ['', 'internacional', 'nacional', 'regional_am'].forEach(key => {
      const cnt = key ? pool.filter(x => x.scope === key).length : pool.length;
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'scope-btn' + (state.scope === key ? ' active' : '');
      btn.innerHTML = SCOPE_LABELS[key] + ' <span class="cnt">' + cnt + '</span>';
      btn.onclick = () => {
        state.scope = (state.scope === key && key) ? '' : key;
        state.agencies = [];
        render();
      };
      wrap.appendChild(btn);
    });
  }

  function renderAgencyDropdown() {
    let pool = baseTabItems();
    if (state.scope) pool = pool.filter(x => x.scope === state.scope);
    const counts = {};
    pool.forEach(item => {
      const f = item.funder || 'Outros';
      counts[f] = (counts[f] || 0) + 1;
    });
    const sorted = Object.entries(counts).sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));

    const listEl = document.getElementById('agencyPills');
    listEl.innerHTML = '';
    sorted.forEach(([name, count]) => {
      const lbl = document.createElement('label');
      lbl.className = 'agency-opt';
      const checked = state.agencies.includes(name);
      lbl.innerHTML =
        '<span class="agency-opt-left">' +
          '<input type="checkbox"' + (checked ? ' checked' : '') + '>' +
          '<span class="a-name">' + esc(name) + '</span>' +
        '</span>' +
        '<span class="a-cnt">' + count + '</span>';
      const cb = lbl.querySelector('input');
      cb.addEventListener('change', () => {
        if (cb.checked) {
          if (!state.agencies.includes(name)) state.agencies.push(name);
        } else {
          state.agencies = state.agencies.filter(a => a !== name);
        }
        render();
      });
      listEl.appendChild(lbl);
    });

    const btn = document.getElementById('agencyDropdownBtn');
    if (state.agencies.length === 0) {
      btn.textContent = '🏛️ Agências ▾';
      btn.classList.remove('has-filter');
    } else if (state.agencies.length === 1) {
      const shortName = state.agencies[0].length > 18 ? state.agencies[0].slice(0, 17) + '…' : state.agencies[0];
      btn.textContent = '🏛️ ' + shortName + ' ▾';
      btn.classList.add('has-filter');
    } else {
      btn.textContent = '🏛️ Agências (' + state.agencies.length + ') ▾';
      btn.classList.add('has-filter');
    }
  }

  function renderThemePills() {
    const wrap = document.getElementById('themePills');
    wrap.innerHTML = '';
    QUICK_THEMES.forEach(t => {
      const btn = document.createElement('button');
      btn.type = 'button';
      const active = state.quickTheme === t.label;
      btn.className = 'theme-pill' + (active ? ' active' : '');
      btn.textContent = t.label;
      btn.onclick = () => {
        if (active) { state.quickTheme = ''; state.quickTerms = []; }
        else { state.quickTheme = t.label; state.quickTerms = t.query.split(/\s+/).map(norm); }
        render();
      };
      wrap.appendChild(btn);
    });
  }

  function renderActiveChips() {
    const wrap = document.getElementById('activeChips');
    wrap.innerHTML = '';
    const chips = [];
    if (state.onlyUrgent) chips.push({ label: 'Prazo próximo (≤ 15d)', clear: () => { state.onlyUrgent = false; } });
    if (state.maxDays !== null) chips.push({ label: 'Timeline: encerra em até ' + state.maxDays + 'd', clear: () => { state.maxDays = null; } });
    if (state.deadlineType === 'fixed') chips.push({ label: 'Com data de encerramento', clear: () => { state.deadlineType = ''; document.getElementById('deadlineTypeSelect').value = ''; } });
    if (state.deadlineType === 'rolling') chips.push({ label: 'Fluxo contínuo', clear: () => { state.deadlineType = ''; document.getElementById('deadlineTypeSelect').value = ''; } });
    if (state.deadlineType === '30') chips.push({ label: 'Encerra em até 30 dias', clear: () => { state.deadlineType = ''; document.getElementById('deadlineTypeSelect').value = ''; } });
    if (state.deadlineType === '60') chips.push({ label: 'Encerra em até 60 dias', clear: () => { state.deadlineType = ''; document.getElementById('deadlineTypeSelect').value = ''; } });
    if (state.partner === 'direct') chips.push({ label: 'Submissão direta (sem parceria obrigatória)', clear: () => { state.partner = ''; document.getElementById('partnerSelect').value = ''; } });
    if (state.partner === 'partner') chips.push({ label: 'Exige parceria externa', clear: () => { state.partner = ''; document.getElementById('partnerSelect').value = ''; } });
    if (state.scope) chips.push({ label: SCOPE_LABELS[state.scope] || state.scope, clear: () => { state.scope = ''; } });
    state.agencies.forEach(a => chips.push({ label: a, clear: () => { state.agencies = state.agencies.filter(x => x !== a); } }));
    if (state.category) chips.push({ label: state.category.replace(/^\d+\.\s*/, '').slice(0, 34), clear: () => { state.category = ''; catSel.value = ''; } });
    if (state.adherence) chips.push({ label: 'Aderência: ' + state.adherence, clear: () => { state.adherence = ''; document.getElementById('adhSelect').value = ''; } });
    if (state.quickTheme) chips.push({ label: 'Tema: ' + state.quickTheme, clear: () => { state.quickTheme = ''; state.quickTerms = []; } });
    if (state.profile.hidePartner) chips.push({ label: 'Perfil: sem parceria externa', clear: () => { state.profile.hidePartner = false; document.getElementById('profileHidePartner').checked = false; saveStorage(PROFILE_KEY, state.profile); } });

    const advCount = (state.partner ? 1 : 0) + (state.deadlineType ? 1 : 0) + (state.category ? 1 : 0) + (state.adherence ? 1 : 0) + (state.quickTheme ? 1 : 0) + (state.sort !== 'category' ? 1 : 0);
    const fBtn = document.getElementById('filtersDropdownBtn');
    fBtn.textContent = advCount > 0 ? ('📂 Filtros (' + advCount + ') ▾') : '📂 Filtros & Parceria ▾';
    fBtn.classList.toggle('has-filter', advCount > 0);

    if (!chips.length) { wrap.classList.remove('show'); return; }
    wrap.classList.add('show');
    chips.forEach(ch => {
      const span = document.createElement('span');
      span.className = 'chip';
      span.innerHTML = esc(ch.label) + ' <button type="button" title="Remover filtro">×</button>';
      span.querySelector('button').onclick = () => { ch.clear(); render(); };
      wrap.appendChild(span);
    });
    const clearAll = document.createElement('button');
    clearAll.type = 'button';
    clearAll.className = 'dd-link';
    clearAll.style.marginLeft = '4px';
    clearAll.textContent = 'Limpar tudo';
    clearAll.onclick = resetAll;
    wrap.appendChild(clearAll);
  }

  function sortComparator(a, b) {
    if (state.sort === 'match') {
      const ma = computeMatch(a).total;
      const mb = computeMatch(b).total;
      return (mb - ma) || ((b.is_high_value ? 1 : 0) - (a.is_high_value ? 1 : 0)) || a.title.localeCompare(b.title);
    }
    if (state.sort === 'deadline') {
      const da = (a.days_remaining !== null && a.days_remaining >= 0) ? a.days_remaining : 99999;
      const db = (b.days_remaining !== null && b.days_remaining >= 0) ? b.days_remaining : 99999;
      return da - db || a.title.localeCompare(b.title);
    }
    if (state.sort === 'value') {
      return (b.best_value_brl || 0) - (a.best_value_brl || 0) || a.title.localeCompare(b.title);
    }
    if (state.sort === 'agency') {
      return String(a.funder || '').localeCompare(String(b.funder || '')) || a.title.localeCompare(b.title);
    }
    const hvDiff = (b.is_high_value ? 1 : 0) - (a.is_high_value ? 1 : 0);
    if (hvDiff !== 0) return hvDiff;
    const da = (a.days_remaining !== null && a.days_remaining >= 0) ? a.days_remaining : 99999;
    const db = (b.days_remaining !== null && b.days_remaining >= 0) ? b.days_remaining : 99999;
    return (da - db) || a.title.localeCompare(b.title);
  }

  function getFiltered() {
    const q = norm(state.query).trim();
    let list = baseTabItems().slice();
    if (state.onlyUrgent) list = list.filter(x => x.days_remaining !== null && x.days_remaining >= 0 && x.days_remaining <= 15);
    if (state.maxDays !== null) list = list.filter(x => x.days_remaining !== null && x.days_remaining >= 0 && x.days_remaining <= state.maxDays);
    if (state.deadlineType === 'fixed') list = list.filter(x => !x.is_rolling && !!x.deadline_iso);
    if (state.deadlineType === 'rolling') list = list.filter(x => x.is_rolling);
    if (state.deadlineType === '30') list = list.filter(x => x.days_remaining !== null && x.days_remaining >= 0 && x.days_remaining <= 30);
    if (state.deadlineType === '60') list = list.filter(x => x.days_remaining !== null && x.days_remaining >= 0 && x.days_remaining <= 60);
    if (state.partner === 'direct' || state.profile.hidePartner) list = list.filter(x => !x.needs_partner);
    if (state.partner === 'partner') list = list.filter(x => x.needs_partner);
    if (state.scope) list = list.filter(x => x.scope === state.scope);
    if (state.agencies.length) {
      list = list.filter(x => state.agencies.includes(x.funder) || (x.funders || []).some(f => state.agencies.includes(f)));
    }
    if (state.category) list = list.filter(x => x.category === state.category);
    if (state.adherence) list = list.filter(x => x.adherence === state.adherence);
    if (state.quickTheme && state.quickTerms.length) {
      list = list.filter(x => {
        const hay = norm([x.title, x.original_title, x.agency, x.funder, x.summary, x.category, x.modality, x.partnership_info].join(' '));
        return state.quickTerms.some(t => hay.includes(t));
      });
    }
    if (q) {
      const terms = q.split(/\s+/).filter(Boolean);
      list = list.filter(x => {
        const hay = norm([x.title, x.original_title, x.agency, x.funder, x.summary, x.category, x.modality, x.value_text, x.partnership_info, x.deadline_text, (x.matched_themes || []).join(' ')].join(' '));
        return terms.every(t => hay.includes(t));
      });
    }
    list.sort(sortComparator);
    return list;
  }

  function formatDeadlineBadge(e) {
    if (e.status === 'encerrado') return '<span class="badge b-closed">Encerrado</span>';
    if (e.days_remaining !== null && e.days_remaining >= 0) {
      if (e.days_remaining <= 15) return '<span class="badge b-urg">🔴 Encerra em ' + e.days_remaining + ' dia(s)</span>';
      if (e.days_remaining <= 30) return '<span class="badge b-warn">🟡 ' + e.days_remaining + ' dia(s) restantes</span>';
      if (e.is_rolling) return '<span class="badge b-roll">♾️ Fluxo contínuo (' + e.days_remaining + 'd)</span>';
    } else if (e.is_rolling) {
      return '<span class="badge b-roll">♾️ Fluxo contínuo</span>';
    }
    return '';
  }

  function renderMatchBarsHtml(m) {
    const bar = (lbl, val, max) =>
      '<div>' +
        '<div class="mbar-lbl"><span>' + lbl + '</span><span>' + val + '/' + max + '</span></div>' +
        '<div class="mbar-track"><div class="mbar-fill" style="width:' + Math.round((val / max) * 100) + '%;"></div></div>' +
      '</div>';
    return '<div class="match-bars">' +
      bar('Tema', m.topicScore, 50) +
      bar('Elegibilidade', m.eligScore, 30) +
      bar('Prazo', m.deadlineScore, 10) +
      bar('Valor', m.valueScore, 10) +
    '</div>';
  }

  function toggleSaved(uid) {
    if (state.savedUids.has(uid)) {
      state.savedUids.delete(uid);
      toast('Removido dos salvos.');
    } else {
      state.savedUids.add(uid);
      toast('Edital salvo neste navegador (aba ⭐ Salvos)!');
    }
    saveStorage(SAVED_KEY, Array.from(state.savedUids));
    render();
  }

  function toggleCompare(uid) {
    if (state.compareUids.includes(uid)) {
      state.compareUids = state.compareUids.filter(x => x !== uid);
    } else {
      if (state.compareUids.length >= 4) {
        toast('Você pode comparar até 4 editais por vez.');
        return;
      }
      state.compareUids.push(uid);
    }
    render();
  }

  function openDetailModal(e) {
    const m = computeMatch(e);
    const saved = state.savedUids.has(e.uid);
    const compared = state.compareUids.includes(e.uid);

    const badges = ['<span class="badge b-funder">' + esc(e.funder) + '</span>'];
    badges.push('<span class="badge ' + m.tierCls + '">🎯 ' + m.total + '/100 · ' + esc(m.tier) + '</span>');
    if (e.is_high_value) badges.push('<span class="badge b-hv">💰 ≥ R$ 1 milhão</span>');
    if (e.call_code) badges.push('<span class="badge">Nº ' + esc(e.call_code) + '</span>');
    const dl = formatDeadlineBadge(e);
    if (dl) badges.push(dl);

    document.getElementById('modalBadges').innerHTML = badges.join('');
    document.getElementById('modalTitle').textContent = e.title;

    const themes = (e.matched_themes || []).map(t => '<span class="match-tag">' + esc(t) + '</span>').join('');
    const kwTags = (m.matchedKeywords || []).map(k => '<span class="match-tag">Em comum: ' + esc(k) + '</span>').join('');

    document.getElementById('modalBody').innerHTML =
      '<div class="match-strip">' +
        '<div class="match-strip-top">' +
          '<span class="match-score-pill">Composição da nota: ' + m.total + '/100 (' + esc(m.tier) + ')</span>' +
          '<div class="match-tags">' + kwTags + themes + '</div>' +
        '</div>' +
        renderMatchBarsHtml(m) +
        '<div style="font-size:12px;color:var(--muted);margin-top:8px;">' +
          '<strong>Elegibilidade:</strong> ' + esc(m.eligNote) + ' &nbsp;•&nbsp; ' +
          '<strong>Prazo:</strong> ' + esc(m.deadlineNote) + ' &nbsp;•&nbsp; ' +
          '<strong>Valor:</strong> ' + esc(m.valueNote) +
        '</div>' +
      '</div>' +
      (e.original_title ? '<div class="modal-section"><h4>Título original</h4><div>' + esc(e.original_title) + '</div></div>' : '') +
      '<div class="modal-section"><h4>Do que se trata</h4><div>' + esc(e.summary) + '</div></div>' +
      '<div class="info-grid">' +
        '<div class="info-box"><div class="info-label">💰 Valor disponível</div><div class="info-val">' + esc(e.value_text) + '</div></div>' +
        '<div class="info-box"><div class="info-label">📅 Prazo para envio</div><div class="info-val">' + esc(e.deadline_text) + '</div></div>' +
        '<div class="info-box ' + (e.needs_partner ? 'partner-yes' : 'partner-no') + '"><div class="info-label">' + (e.needs_partner ? '🤝 Precisa de parceria além da Embrapa?' : '✅ Precisa de parceria além da Embrapa?') + '</div><div class="info-val">' + esc(e.partnership_info) + '</div></div>' +
      '</div>' +
      (e.eligibility_reason ? '<div class="modal-section"><h4>Enquadramento CPAA / Elegibilidade</h4><div><strong>' + esc(e.eligibility) + ':</strong> ' + esc(e.eligibility_reason) + '</div></div>' : '') +
      '<div class="modal-section"><h4>Categoria &amp; Modalidade</h4><div>' + esc(e.category) + ' &nbsp;•&nbsp; ' + esc(e.modality) + ' &nbsp;•&nbsp; <strong>Órgão:</strong> ' + esc(e.agency) + '</div></div>' +
      (e.sources && e.sources.length ? '<div class="modal-section"><h4>Fontes oficiais consultadas</h4><div>' + esc(e.sources.join(' • ')) + '</div></div>' : '') +
      (e.notes ? '<div class="card-notes"><strong>Observação / Errata:</strong> ' + esc(e.notes) + '</div>' : '');

    const foot = document.getElementById('modalFoot');
    foot.innerHTML =
      '<div style="display:flex;gap:6px;flex-wrap:wrap;">' +
        '<button type="button" class="btn-sm' + (saved ? ' is-saved' : '') + '" id="mBtnSave">' + (saved ? '★ Salvo' : '☆ Salvar') + '</button>' +
        '<button type="button" class="btn-sm' + (compared ? ' is-compared' : '') + '" id="mBtnCompare">' + (compared ? '⚖️ Comparando' : '⚖️ Comparar') + '</button>' +
        (e.deadline_iso ? '<button type="button" class="btn-sm" id="mBtnIcs">📅 Agenda (.ics)</button>' : '') +
        '<button type="button" class="btn-sm" id="mBtnCopy">📋 Copiar resumo</button>' +
      '</div>' +
      '<div style="display:flex;gap:6px;flex-wrap:wrap;">' +
        (e.pdf_url ? '<a class="btn-sm" href="' + esc(e.pdf_url) + '" target="_blank" rel="noopener">📄 Abrir PDF ↗</a>' : '') +
        '<a class="btn-sm btn-green" href="' + esc(e.url) + '" target="_blank" rel="noopener">Acessar edital oficial ↗</a>' +
      '</div>';

    foot.querySelector('#mBtnSave').onclick = () => { toggleSaved(e.uid); openDetailModal(e); };
    foot.querySelector('#mBtnCompare').onclick = () => { toggleCompare(e.uid); openDetailModal(e); };
    const icsBtn = foot.querySelector('#mBtnIcs');
    if (icsBtn) icsBtn.onclick = () => downloadIcs(e);
    foot.querySelector('#mBtnCopy').onclick = () => copyRich([e], 'Resumo do edital copiado para o Gmail!');

    document.getElementById('detailModal').classList.add('open');
  }

  function openCompareModal() {
    const selected = state.compareUids.map(id => ITEMS.find(x => x.uid === id)).filter(Boolean);
    if (selected.length < 2) {
      toast('Selecione pelo menos 2 editais para comparar.');
      return;
    }
    const rows = [
      ['Edital', e => '<strong>' + esc(e.title) + '</strong>'],
      ['Agência', e => '<span class="badge b-funder">' + esc(e.funder) + '</span><br><span style="font-size:11.5px;color:var(--muted);">' + esc(e.agency) + '</span>'],
      ['Match CPAA (0–100)', e => { const m = computeMatch(e); return '<span class="badge ' + m.tierCls + '">' + m.total + '/100 · ' + esc(m.tier) + '</span>'; }],
      ['Valor disponível', e => esc(e.value_text)],
      ['Prazo para envio', e => esc(e.deadline_text) + (e.days_remaining !== null && e.days_remaining >= 0 ? '<br><small>(' + e.days_remaining + ' dias)</small>' : '')],
      ['Parceria externa?', e => esc(e.partnership_info)],
      ['Escopo', e => esc(SCOPE_LABELS[e.scope] || e.scope)],
      ['Categoria', e => esc(e.category)],
      ['Modalidade', e => esc(e.modality)],
      ['Ações', e => '<a class="btn-sm btn-green" href="' + esc(e.url) + '" target="_blank" rel="noopener">Edital oficial ↗</a>']
    ];
    let htmlTbl = '<table class="compare-table"><tbody>';
    rows.forEach(([label, fn]) => {
      htmlTbl += '<tr><th>' + label + '</th>' + selected.map(e => '<td>' + fn(e) + '</td>').join('') + '</tr>';
    });
    htmlTbl += '</tbody></table>';
    document.getElementById('compareTableWrap').innerHTML = htmlTbl;
    document.getElementById('compareModal').classList.add('open');
  }

  function buildCardElement(e) {
    const m = computeMatch(e);
    const saved = state.savedUids.has(e.uid);
    const compared = state.compareUids.includes(e.uid);
    const showMatchStrip = isProfileActive() || state.sort === 'match';

    const card = document.createElement('article');
    card.className = 'card' + (e.is_high_value ? ' hv' : '') + (compared ? ' compared' : '');

    const badges = ['<span class="badge b-funder">' + esc(e.funder) + '</span>'];
    badges.push('<span class="badge ' + m.tierCls + '">🎯 ' + m.total + '/100 · ' + esc(m.tier) + '</span>');
    if (e.is_high_value) badges.push('<span class="badge b-hv">💰 ≥ R$ 1 milhão</span>');
    if (e.change_type === 'NOVO') badges.push('<span class="badge b-new">✨ Novo</span>');
    else if (e.change_type === 'PRORROGADO') badges.push('<span class="badge b-roll">⏰ Prorrogado</span>');
    const dlBadge = formatDeadlineBadge(e);
    if (dlBadge) badges.push(dlBadge);

    const partnerCls = e.needs_partner ? 'partner-yes' : 'partner-no';
    const partnerIcon = e.needs_partner ? '🤝 Precisa de parceria além da Embrapa?' : '✅ Precisa de parceria além da Embrapa?';

    const matchStripHtml = showMatchStrip
      ? '<div class="match-strip">' +
          '<div class="match-strip-top">' +
            '<span class="match-score-pill">Nota de aderência: ' + m.total + '/100 · ' + esc(m.tier) + '</span>' +
            '<div class="match-tags">' +
              (m.matchedKeywords || []).map(k => '<span class="match-tag">Em comum: ' + esc(k) + '</span>').join('') +
              (e.matched_themes || []).slice(0, 2).map(t => '<span class="match-tag">' + esc(t) + '</span>').join('') +
            '</div>' +
          '</div>' +
          renderMatchBarsHtml(m) +
        '</div>'
      : '';

    card.innerHTML =
      '<div class="card-top">' + badges.join('') + '</div>' +
      '<h3 class="card-title">' + esc(e.title) + '</h3>' +
      (e.original_title ? '<div class="card-orig-title">Título original no portal: ' + esc(e.original_title) + '</div>' : '') +
      '<p class="card-summary">' + esc(e.summary) + '</p>' +
      matchStripHtml +
      '<div class="info-grid">' +
        '<div class="info-box"><div class="info-label">💰 Valor disponível</div><div class="info-val">' + esc(e.value_text) + '</div></div>' +
        '<div class="info-box"><div class="info-label">📅 Prazo para envio</div><div class="info-val">' + esc(e.deadline_text) + '</div></div>' +
        '<div class="info-box ' + partnerCls + '"><div class="info-label">' + partnerIcon + '</div><div class="info-val">' + esc(e.partnership_info) + '</div></div>' +
      '</div>' +
      (e.notes ? '<div class="card-notes"><strong>Observação / Errata:</strong> ' + esc(e.notes) + '</div>' : '') +
      '<div class="card-foot">' +
        '<span><strong>Modalidade:</strong> ' + esc(e.modality) + ' &nbsp;•&nbsp; <strong>Órgão:</strong> ' + esc(e.agency) + '</span>' +
        '<div class="card-actions">' +
          '<button class="btn-sm btn-save' + (saved ? ' is-saved' : '') + '" type="button" title="Salvar nos favoritos">' + (saved ? '★' : '☆') + '</button>' +
          (e.deadline_iso ? '<button class="btn-sm btn-ics" type="button" title="Adicionar lembrete na agenda (.ics)">📅 .ics</button>' : '') +
          '<button class="btn-sm btn-compare' + (compared ? ' is-compared' : '') + '" type="button" title="Comparar lado a lado">⚖️</button>' +
          '<button class="btn-sm btn-detail" type="button">' + (showMatchStrip ? 'Por que esta nota?' : '🔍 Detalhes') + '</button>' +
          '<button class="btn-sm btn-copy-one" type="button">📋 Copiar</button>' +
          '<a class="btn-sm btn-green" href="' + esc(e.url) + '" target="_blank" rel="noopener">Edital oficial ↗</a>' +
        '</div>' +
      '</div>';

    card.querySelector('.btn-save').addEventListener('click', () => toggleSaved(e.uid));
    const icsBtn = card.querySelector('.btn-ics');
    if (icsBtn) icsBtn.addEventListener('click', () => downloadIcs(e));
    card.querySelector('.btn-compare').addEventListener('click', () => toggleCompare(e.uid));
    card.querySelector('.btn-detail').addEventListener('click', () => openDetailModal(e));
    card.querySelector('.btn-copy-one').addEventListener('click', () => {
      copyRich([e], 'Resumo do edital copiado (pronto para colar no Gmail)!');
    });
    return card;
  }

  function renderCards(list) {
    const container = document.getElementById('cardsList');
    container.innerHTML = '';
    if (!list.length) {
      const msg = state.tab === 'saved'
        ? '<strong>Nenhum edital salvo ainda.</strong><br><br>Clique na estrela <strong>☆</strong> em qualquer card para montar sua lista de favoritos.'
        : '<strong>Nenhum edital encontrado</strong> com os filtros atuais.<br><br>Tente limpar a busca ou escolher outra agência.';
      container.innerHTML = '<div class="empty">' + msg + '</div>';
      return;
    }

    if (state.sort === 'category') {
      const grouped = new Map();
      CATEGORIES.forEach(c => grouped.set(c, []));
      list.forEach(e => {
        const cat = grouped.has(e.category) ? e.category : (CATEGORIES[0] || 'Outros Editais');
        if (!grouped.has(cat)) grouped.set(cat, []);
        grouped.get(cat).push(e);
      });
      grouped.forEach((items, cat) => {
        if (!items.length) return;
        const head = document.createElement('div');
        head.className = 'cat-header';
        head.innerHTML = '<span>' + esc(cat) + '</span><span class="cat-cnt">' + items.length + (items.length === 1 ? ' edital' : ' editais') + '</span>';
        container.appendChild(head);
        items.forEach(e => container.appendChild(buildCardElement(e)));
      });
    } else {
      list.forEach(e => container.appendChild(buildCardElement(e)));
    }
  }

  function renderPanorama() {
    const pan = DATA.panorama || {};
    const fapeamTxt = pan.fapeam_count
      ? pan.fapeam_count + ' chamada(s) aberta(s): ' + (pan.fapeam_titles || []).join('; ') + '.'
      : 'Nenhuma nova chamada estadual isolada da FAPEAM aberta nesta data.';
    const suframaTxt = pan.suframa_count
      ? pan.suframa_count + ' programa(s) ativo(s) em fluxo contínuo: ' + (pan.suframa_titles || []).join('; ') + '.'
      : (pan.suframa_note || 'Consulte a página oficial de Programas Prioritários da SUFRAMA/CAPDA.');

    document.getElementById('panoramaBox').innerHTML =
      '<h2>🌿 Panorama Regional — Amazonas (FAPEAM) e CAPDA / SUFRAMA</h2>' +
      '<p><strong>FAPEAM (Amazonas):</strong> ' + esc(fapeamTxt) + '</p>' +
      '<p><strong>Programas Prioritários CAPDA / SUFRAMA (Lei de Informática da ZFM):</strong> ' + esc(suframaTxt) +
      ' &nbsp;<a href="https://www.gov.br/suframa/pt-br/assuntos/pdi/modalidades/pps" target="_blank" rel="noopener">Consultar página oficial da SUFRAMA ↗</a></p>' +
      '<p style="font-size:12.5px;color:#475569;"><em>Como captar nos Programas Prioritários:</em> os recursos do <strong>PPBio (IDESAM)</strong>, <strong>PPFRH (Fundação Matias Machline)</strong> e <strong>PPI 4.0 (CITS Amazonas)</strong> funcionam majoritariamente em fluxo contínuo, por articulação direta com a instituição coordenadora e empresas incentivadas da Zona Franca de Manaus.</p>';
  }

  function formatForEmail(list) {
    return list.map(e => [
      '• ' + e.title + ' — ' + e.agency + (e.is_high_value ? ' [≥ R$ 1 milhão]' : ''),
      '  Resumo: ' + e.summary,
      '  Valor: ' + e.value_text,
      '  Prazo para envio: ' + e.deadline_text,
      '  Precisa de parceria além da Embrapa? ' + e.partnership_info,
      '  Link oficial: ' + e.url
    ].join('\n')).join('\n\n');
  }

  function formatHtmlForGmail(list) {
    const rows = list.map(e => {
      const hvTag = e.is_high_value
        ? '<span style="background:#9a3412;color:#fff;padding:2px 6px;border-radius:3px;font-size:10px;font-weight:bold;margin-right:6px;">≥ R$ 1 MILHÃO</span>' : '';
      const border = e.is_high_value ? '#c2410c' : '#d1d5db';
      const bg = e.is_high_value ? '#fffaf5' : '#ffffff';
      return '<div style="border:1px solid ' + border + ';background:' + bg + ';border-radius:7px;padding:12px 15px;margin-bottom:10px;font-family:Arial,sans-serif;font-size:13px;line-height:1.5;color:#1f2937;">' +
        '<div style="margin-bottom:4px;">' + hvTag + '<span style="color:#006B3F;font-weight:bold;font-size:12px;">' + esc(e.funder) + '</span></div>' +
        '<div style="font-size:14px;font-weight:bold;color:#111827;margin-bottom:4px;">' + esc(e.title) + '</div>' +
        '<div style="margin-bottom:4px;">' + esc(e.summary) + '</div>' +
        '<div><strong>Valor:</strong> ' + esc(e.value_text) + ' &nbsp;|&nbsp; <strong>Prazo:</strong> ' + esc(e.deadline_text) + '</div>' +
        '<div><strong>Precisa de parceria além da Embrapa?</strong> ' + esc(e.partnership_info) + '</div>' +
        '<div style="margin-top:6px;"><a href="' + esc(e.url) + '" style="color:#006B3F;font-weight:bold;text-decoration:none;">Acessar edital oficial →</a></div></div>';
    }).join('');
    return '<div style="font-family:Arial,sans-serif;max-width:740px;">' +
      '<div style="background:#006B3F;color:#fff;padding:14px 18px;border-radius:7px;margin-bottom:12px;">' +
      '<div style="font-size:11px;text-transform:uppercase;opacity:0.9;">Embrapa Amazônia Ocidental • Manaus/AM</div>' +
      '<div style="font-size:18px;font-weight:bold;">Editais Selecionados (' + list.length + ')</div></div>' + rows + '</div>';
  }

  function copyRich(list, label) {
    const plain = formatForEmail(list);
    const htmlStr = formatHtmlForGmail(list);
    if (navigator.clipboard && window.ClipboardItem) {
      try {
        const item = new ClipboardItem({
          'text/plain': new Blob([plain], { type: 'text/plain' }),
          'text/html': new Blob([htmlStr], { type: 'text/html' })
        });
        navigator.clipboard.write([item]).then(() => toast(label)).catch(() => copyText(plain, label));
        return;
      } catch (err) {}
    }
    copyText(plain, label);
  }
  function copyText(text, label) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(() => toast(label)).catch(() => fallbackCopy(text, label));
    } else { fallbackCopy(text, label); }
  }
  function fallbackCopy(text, label) {
    const ta = document.createElement('textarea');
    ta.value = text; document.body.appendChild(ta); ta.select();
    try { document.execCommand('copy'); toast(label); } catch (e) { toast('Erro ao copiar.'); }
    document.body.removeChild(ta);
  }

  function syncActiveUi() {
    document.querySelectorAll('#tabsBar .tab').forEach(b => b.classList.toggle('active', b.dataset.tab === state.tab));
    document.getElementById('cntTabSaved').textContent = state.savedUids.size;
    document.getElementById('kpiOpen').classList.toggle('active', state.tab === 'aberto' && !state.onlyUrgent && !state.partner);
    document.getElementById('kpiHv').classList.toggle('active', state.tab === 'hv' && !state.onlyUrgent && !state.partner);
    document.getElementById('kpiUrg').classList.toggle('active', state.onlyUrgent);
    document.getElementById('kpiDirect').classList.toggle('active', state.partner === 'direct');
    document.getElementById('hvBanner').classList.toggle('show', state.tab === 'hv');
    document.getElementById('clearSearch').classList.toggle('visible', !!state.query);

    const dock = document.getElementById('compareDock');
    if (state.compareUids.length > 0) {
      dock.classList.add('show');
      document.getElementById('compareDockText').textContent =
        '⚖️ ' + state.compareUids.length + ' edital(is) para comparar (máx. 4)';
    } else {
      dock.classList.remove('show');
    }
  }

  function resetAll() {
    state.agencies = []; state.query = ''; state.category = ''; state.adherence = '';
    state.partner = ''; state.deadlineType = ''; state.maxDays = null; state.scope = '';
    state.sort = 'category'; state.onlyUrgent = false; state.quickTheme = ''; state.quickTerms = [];
    searchInput.value = '';
    catSel.value = '';
    document.getElementById('partnerSelect').value = '';
    document.getElementById('deadlineTypeSelect').value = '';
    document.getElementById('adhSelect').value = '';
    document.getElementById('sortSelect').value = 'category';
    render();
  }

  let lastFiltered = [];
  function render() {
    syncActiveUi();
    renderProfilePresets();
    renderTimeline(baseTabItems());
    renderScopeButtons();
    renderAgencyDropdown();
    renderThemePills();
    renderActiveChips();
    lastFiltered = getFiltered();
    const total = baseTabItems().length;
    document.getElementById('resultsCount').textContent = 'Mostrando ' + lastFiltered.length + ' de ' + total + ' edital(is)';
    document.getElementById('resultsHint').textContent = state.sort === 'match'
      ? 'Ordenado por nota de aderência (0–100)'
      : '';
    renderCards(lastFiltered);
    const hasFilter = !!(state.query.trim() || state.scope || state.agencies.length || state.category || state.adherence || state.partner || state.deadlineType || state.maxDays !== null || state.onlyUrgent || state.quickTheme || state.tab === 'saved');
    const panBox = document.getElementById('panoramaBox');
    if (panBox) panBox.style.display = (hasFilter || lastFiltered.length === 0) ? 'none' : '';
  }

  // Dropdown popovers & modals
  const agencyBtn = document.getElementById('agencyDropdownBtn');
  const agencyMenu = document.getElementById('agencyMenu');
  const filtersBtn = document.getElementById('filtersDropdownBtn');
  const filtersMenu = document.getElementById('filtersMenu');

  function closeMenus() {
    agencyMenu.classList.remove('open');
    filtersMenu.classList.remove('open');
  }
  function closeModals() {
    document.getElementById('detailModal').classList.remove('open');
    document.getElementById('compareModal').classList.remove('open');
  }
  agencyBtn.addEventListener('click', ev => {
    ev.stopPropagation();
    const wasOpen = agencyMenu.classList.contains('open');
    closeMenus();
    if (!wasOpen) agencyMenu.classList.add('open');
  });
  filtersBtn.addEventListener('click', ev => {
    ev.stopPropagation();
    const wasOpen = filtersMenu.classList.contains('open');
    closeMenus();
    if (!wasOpen) filtersMenu.classList.add('open');
  });
  agencyMenu.addEventListener('click', ev => ev.stopPropagation());
  filtersMenu.addEventListener('click', ev => ev.stopPropagation());
  document.addEventListener('click', closeMenus);
  document.addEventListener('keydown', ev => { if (ev.key === 'Escape') { closeMenus(); closeModals(); } });

  document.getElementById('btnCloseDetail').onclick = closeModals;
  document.getElementById('btnCloseCompare').onclick = closeModals;
  document.getElementById('detailModal').addEventListener('click', ev => { if (ev.target.id === 'detailModal') closeModals(); });
  document.getElementById('compareModal').addEventListener('click', ev => { if (ev.target.id === 'compareModal') closeModals(); });
  document.getElementById('btnOpenCompare').onclick = openCompareModal;
  document.getElementById('btnClearCompare').onclick = () => { state.compareUids = []; render(); };

  // Profile panel controls
  document.getElementById('profileToggle').addEventListener('click', () => {
    document.getElementById('profileCard').classList.toggle('open');
  });
  document.getElementById('btnApplyProfile').addEventListener('click', () => {
    state.profile.topics = document.getElementById('profileTopics').value;
    state.profile.role = document.getElementById('profileRole').value;
    state.profile.budget = document.getElementById('profileBudget').value;
    state.profile.hidePartner = document.getElementById('profileHidePartner').checked;
    state.sort = 'match';
    document.getElementById('sortSelect').value = 'match';
    saveStorage(PROFILE_KEY, state.profile);
    render();
    toast('Editais reordenados pelo seu perfil CPAA (nota 0–100)!');
  });
  document.getElementById('btnClearProfile').addEventListener('click', () => {
    state.profile = { presetId: '', topics: '', role: '', budget: '', hidePartner: false };
    document.getElementById('profileTopics').value = '';
    document.getElementById('profileRole').value = '';
    document.getElementById('profileBudget').value = '';
    document.getElementById('profileHidePartner').checked = false;
    saveStorage(PROFILE_KEY, state.profile);
    render();
    toast('Perfil limpo.');
  });
  document.getElementById('profileHidePartner').addEventListener('change', e => {
    state.profile.hidePartner = e.target.checked;
    saveStorage(PROFILE_KEY, state.profile);
    render();
  });

  document.getElementById('btnClearAgencies').addEventListener('click', () => { state.agencies = []; render(); });

  document.querySelectorAll('#tabsBar .tab').forEach(btn => {
    btn.addEventListener('click', () => {
      state.tab = btn.dataset.tab; state.agencies = []; state.onlyUrgent = false; state.partner = '';
      document.getElementById('partnerSelect').value = '';
      render();
    });
  });
  document.getElementById('kpiOpen').addEventListener('click', () => { state.tab = 'aberto'; state.onlyUrgent = false; state.partner = ''; state.maxDays = null; document.getElementById('partnerSelect').value = ''; render(); });
  document.getElementById('kpiHv').addEventListener('click', () => { state.tab = 'hv'; state.onlyUrgent = false; state.partner = ''; state.maxDays = null; document.getElementById('partnerSelect').value = ''; render(); });
  document.getElementById('kpiUrg').addEventListener('click', () => { state.tab = 'aberto'; state.onlyUrgent = !state.onlyUrgent; render(); });
  document.getElementById('kpiDirect').addEventListener('click', () => {
    state.tab = 'aberto';
    state.partner = (state.partner === 'direct') ? '' : 'direct';
    document.getElementById('partnerSelect').value = state.partner;
    render();
  });

  const searchInput = document.getElementById('searchInput');
  searchInput.addEventListener('input', () => { state.query = searchInput.value; render(); });
  document.getElementById('clearSearch').addEventListener('click', () => { searchInput.value = ''; state.query = ''; render(); searchInput.focus(); });
  document.getElementById('partnerSelect').addEventListener('change', e => { state.partner = e.target.value; render(); });
  document.getElementById('deadlineTypeSelect').addEventListener('change', e => { state.deadlineType = e.target.value; render(); });
  catSel.addEventListener('change', e => { state.category = e.target.value; render(); });
  document.getElementById('adhSelect').addEventListener('change', e => { state.adherence = e.target.value; render(); });
  document.getElementById('sortSelect').addEventListener('change', e => { state.sort = e.target.value; render(); });
  document.getElementById('btnReset').addEventListener('click', () => { resetAll(); closeMenus(); });

  document.getElementById('btnCopyFiltered').addEventListener('click', () => {
    if (!lastFiltered.length) { toast('Nenhum edital visível para copiar.'); return; }
    copyRich(lastFiltered, lastFiltered.length + ' edital(is) copiado(s) para colar no Gmail!');
  });
  document.getElementById('btnExportCsv').addEventListener('click', () => exportFilteredCsv(lastFiltered));
  document.getElementById('btnShareLink').addEventListener('click', () => {
    const hash = buildShareHash();
    const url = window.location.href.split('#')[0] + (hash ? '#' + hash : '');
    if (hash) window.history.replaceState(null, '', '#' + hash);
    copyText(url, 'Link da busca copiado!');
  });

  // Restore saved state & hash on init
  applyHashOnLoad();
  searchInput.value = state.query;
  catSel.value = state.category;
  document.getElementById('partnerSelect').value = state.partner;
  document.getElementById('deadlineTypeSelect').value = state.deadlineType;
  document.getElementById('adhSelect').value = state.adherence;
  document.getElementById('sortSelect').value = state.sort;
  document.getElementById('profileTopics').value = state.profile.topics;
  document.getElementById('profileRole').value = state.profile.role;
  document.getElementById('profileBudget').value = state.profile.budget;
  document.getElementById('profileHidePartner').checked = state.profile.hidePartner;

  renderPanorama();
  render();
})();
</script>
</body>
</html>
"""
