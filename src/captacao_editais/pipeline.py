from __future__ import annotations

import concurrent.futures
import datetime as dt
import json
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .classifier import classify_opportunity, reclassify_existing_edital
from .collectors import _extract_page_metadata, collect_from_source, collect_offline_dir
from .dates import compute_urgency_badge, extract_deadline, now_iso
from .dedup import deduplicate_editais
from .exporters import export_all_outputs
from .gemini_analyzer import GeminiAnalyzer
from .google_sheets_sync import sync_to_google_sheets
from .http_client import HttpClient, HttpClientError
from .models import (
    STATUS_ABERTO,
    STATUS_DESCARTADO,
    STATUS_INELEGIVEL,
    Edital,
    RawOpportunity,
    RunStats,
    SourceConfig,
    SourceHealth,
)
from .money import DEFAULT_FX_RATES, extract_money_info, is_high_value, parse_eu_budget_overview
from .pdf_reader import fetch_and_extract_pdf
from .relevance import is_reimbursable_credit_text
from .storage import EditalStorage


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def load_project_configs(project_root: Path) -> Tuple[Dict[str, Any], Dict[str, Any], List[SourceConfig]]:
    settings = load_json(project_root / "config" / "settings.json")
    profile = load_json(project_root / "config" / "embrapa_cpaa_profile.json")
    sources_raw = load_json(project_root / "config" / "sources.json")
    sources = [SourceConfig.from_dict(s) for s in sources_raw]
    return settings, profile, sources


def _collect_one_source(
    source: SourceConfig,
    http: HttpClient,
    max_detail_fetches: int,
) -> Tuple[List[RawOpportunity], SourceHealth]:
    t0 = time.monotonic()
    checked = now_iso()
    try:
        items = collect_from_source(source, http, max_detail_fetches=max_detail_fetches)
        ms = int((time.monotonic() - t0) * 1000)
        status = "ok" if items else "empty"
        return items, SourceHealth(
            source_id=source.id,
            source_name=source.name,
            status=status,
            items_found=len(items),
            duration_ms=ms,
            checked_at=checked,
        )
    except Exception as exc:
        ms = int((time.monotonic() - t0) * 1000)
        return [], SourceHealth(
            source_id=source.id,
            source_name=source.name,
            status="error",
            items_found=0,
            error_message=str(exc)[:250],
            duration_ms=ms,
            checked_at=checked,
        )


def run_pipeline(
    project_root: Path,
    db_path: Optional[Path] = None,
    output_dir: Optional[Path] = None,
    offline_dir: Optional[Path] = None,
    source_filter: Optional[List[str]] = None,
    use_ai: bool = True,
    with_discovery: bool = False,
    sync_sheets: bool = True,
    max_ai_items: Optional[int] = None,
    download_pdfs: bool = True,
    verbose: bool = True,
) -> Tuple[RunStats, Dict[str, Path], List[Edital]]:
    settings, profile, sources = load_project_configs(project_root)
    paths_cfg = settings.get("paths", {})
    http_cfg = settings.get("http", {})
    gcfg = settings.get("gemini", {})
    dedup_threshold = float(settings.get("dedup", {}).get("title_similarity_threshold", 0.84))
    urgent_days = int(settings.get("urgent_days", 15))
    warning_days = int(settings.get("warning_days", 30))
    panorama_note = str(settings.get("panorama", {}).get("suframa_note", ""))

    resolved_db = db_path or (project_root / paths_cfg.get("db_path", "data/editais.db"))
    resolved_out = output_dir or (project_root / paths_cfg.get("output_dir", "output"))
    pdf_cache = project_root / paths_cfg.get("pdf_cache_dir", "data/pdf_cache")

    stats = RunStats(
        run_id=uuid.uuid4().hex[:12],
        started_at=now_iso(),
        mode="offline" if offline_dir else "live",
    )

    http = HttpClient(
        timeout_seconds=int(http_cfg.get("timeout_seconds", 25)),
        max_retries=int(http_cfg.get("max_retries", 2)),
        backoff_seconds=float(http_cfg.get("backoff_seconds", 1.5)),
        user_agent=str(http_cfg.get("user_agent", "CaptacaoEditaisCPAA/1.0")),
    )

    storage = EditalStorage(resolved_db)
    raw_items: List[RawOpportunity] = []
    health_list: List[SourceHealth] = []

    try:
        # 1. Coleta (offline ou concorrente em fontes reais)
        if offline_dir is not None:
            if verbose:
                print("[1/5] Carregando fixtures offline de: {}".format(offline_dir))
            t0 = time.monotonic()
            raw_items = collect_offline_dir(offline_dir)
            ms = int((time.monotonic() - t0) * 1000)
            stats.sources_total = 1
            stats.sources_ok = 1
            health_list.append(SourceHealth(
                source_id="offline_fixtures",
                source_name="Fixtures Offline ({})".format(offline_dir.name),
                status="ok" if raw_items else "empty",
                items_found=len(raw_items),
                duration_ms=ms,
                checked_at=now_iso(),
            ))
        else:
            active_sources = [s for s in sources if s.enabled]
            if source_filter:
                wanted = {sf.lower() for sf in source_filter}
                active_sources = [s for s in active_sources if s.id.lower() in wanted]
            stats.sources_total = len(active_sources)
            if verbose:
                print("[1/5] Coletando de {} fontes oficiais e APIs (em paralelo)...".format(len(active_sources)))
            max_workers = max(1, min(int(http_cfg.get("max_workers", 6)), len(active_sources) or 1))
            max_details = int(http_cfg.get("max_detail_fetches_per_source", 12))
            with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
                futs = {
                    pool.submit(_collect_one_source, src, http, max_details): src
                    for src in active_sources
                }
                for fut in concurrent.futures.as_completed(futs):
                    items, sh = fut.result()
                    raw_items.extend(items)
                    health_list.append(sh)
                    if sh.status == "error":
                        stats.sources_error += 1
                    else:
                        stats.sources_ok += 1
                    if verbose:
                        mark = "OK" if sh.status == "ok" else ("VAZIO" if sh.status == "empty" else "ERRO")
                        print("   - [{:<5}] {:<48} ({} itens, {} ms)".format(mark, sh.source_id, sh.items_found, sh.duration_ms))

        # Descoberta opcional via Google Search Grounding (Gemini)
        gemini = GeminiAnalyzer(http, settings)
        if (with_discovery or bool(gcfg.get("enable_grounded_discovery", False))) and use_ai and gemini.available and offline_dir is None:
            if verbose:
                print("[1b/5] Executando descoberta complementar via Gemini Google Search Grounding...")
            found_disc = gemini.run_grounded_discovery(
                max_queries=int(gcfg.get("discovery_max_queries", 4)),
                verify_urls=True,
            )
            raw_items.extend(found_disc)
            health_list.append(SourceHealth(
                source_id="gemini_discovery",
                source_name="Gemini Grounded Discovery",
                status="ok" if found_disc else "empty",
                items_found=len(found_disc),
                checked_at=now_iso(),
            ))
            if verbose:
                print("   - Descobertos com URL válida: {}".format(len(found_disc)))

        stats.raw_items_collected = len(raw_items)
        storage.save_source_health(health_list)

        # 2. Classificação determinística + Deduplicação em 3 níveis
        if verbose:
            print("[2/5] Classificando e deduplicando {} registros coletados...".format(len(raw_items)))
        classified: List[Edital] = [classify_opportunity(r, profile, settings) for r in raw_items]
        raw_context_by_url: Dict[str, str] = {}
        for r in raw_items:
            raw_context_by_url[r.url] = (r.raw_text or r.description or "")

        deduped = deduplicate_editais(classified, title_threshold=dedup_threshold)
        stats.deduped_items = len(deduped)

        # 3. Persistência incremental no SQLite + detecção de prorrogações
        prev_open_by_uid: Dict[str, Edital] = {
            e.uid: e for e in storage.get_all() if e.status == STATUS_ABERTO
        }
        saved_editais, merge_counts = storage.upsert_batch(deduped, title_threshold=dedup_threshold)
        stats.new_items = merge_counts["new"]
        stats.extended_items = merge_counts["extended"]
        stats.updated_items = merge_counts["updated"]

        # 4. Análise inteligente em lotes com Gemini Free Tier (somente novos/alterados)
        ai_limit = max_ai_items if max_ai_items is not None else int(gcfg.get("max_items_per_run", 120))
        if use_ai and gemini.available and ai_limit > 0:
            analyzed_ok, analyzed_err = _run_gemini_batches(
                storage=storage,
                gemini=gemini,
                http=http,
                settings=settings,
                raw_context_by_url=raw_context_by_url,
                pdf_cache=pdf_cache,
                ai_limit=ai_limit,
                download_pdfs=download_pdfs and offline_dir is None,
                dedup_threshold=dedup_threshold,
                verbose=verbose,
            )
            stats.gemini_analyzed = analyzed_ok
            stats.gemini_errors = analyzed_err
        else:
            if verbose:
                reason = "desativado (--no-ai)" if not use_ai else "GEMINI_API_KEY não configurada"
                print("[3/5] Triagem Gemini pulada ({}). Usando motor determinístico.".format(reason))

        # Atualiza contagem regressiva e encerramentos
        stats.expired_items = storage.refresh_deadlines(urgent_days=urgent_days, warning_days=warning_days)

        # Varredura permanente para remover linhas de crédito/empréstimo já salvas no cache
        credit_purged = 0
        for cached_e in storage.get_all():
            if cached_e.status != STATUS_ABERTO:
                continue
            is_fc_bndes_loan = (
                "fundo clima" in (cached_e.agency or "").lower()
                and "/financiamento/produto/fundo-clima" in (cached_e.canonical_url or "").lower()
            )
            if is_fc_bndes_loan or is_reimbursable_credit_text(
                cached_e.title, cached_e.summary, cached_e.canonical_url, cached_e.modality
            ):
                cached_e.status = STATUS_DESCARTADO
                cached_e.exclusion_reason = "Linha de crédito/financiamento reembolsável (empréstimo — não é edital de fomento para pesquisadores)"
                cached_e.is_high_value = False
                cached_e.needs_manual_review = False
                storage._insert_or_replace(cached_e)
                credit_purged += 1
        if credit_purged:
            storage.conn.commit()

        final_editais = storage.get_all()
        open_items = [e for e in final_editais if e.status == STATUS_ABERTO]
        stats.open_items = len(open_items)
        stats.high_value_open = sum(1 for e in open_items if e.is_high_value)
        stats.manual_review_items = sum(1 for e in open_items if e.needs_manual_review)
        stats.excluded_items = sum(1 for e in final_editais if e.status in (STATUS_INELEGIVEL, STATUS_DESCARTADO))

        # 5. Exportação (Painel HTML interativo + XLSX + Boletim HTML/MD + CSV + JSON)
        if verbose:
            print("[4/5] Gerando painel interativo, planilha Excel (.xlsx), boletim HTML/Markdown e CSV...")
        exported_paths = export_all_outputs(
            resolved_out,
            final_editais,
            storage.get_source_health(),
            panorama_note,
        )

        # Registro de alterações nos editais abertos (console + Markdown + GitHub Step Summary)
        changelog_lines, changelog_md = _build_open_diff_report(prev_open_by_uid, final_editais)
        changelog_path = resolved_out / "changelog_ultima_rodada.md"
        changelog_path.write_text(changelog_md, encoding="utf-8")
        if verbose and (prev_open_by_uid or changelog_lines):
            for ln in changelog_lines:
                print(ln, flush=True)

        # Sincronização opcional gratuita com Google Sheets
        if sync_sheets:
            ok_sync, msg_sync = sync_to_google_sheets(exported_paths["sheets_json"])
            stats.sheets_synced = ok_sync
            if verbose:
                print("[5/5] Google Sheets: {}".format(msg_sync))
        elif verbose:
            print("[5/5] Sincronização Google Sheets pulada (--no-sheets).")

        stats.finished_at = now_iso()
        storage.record_run(stats)
        return stats, exported_paths, final_editais
    finally:
        storage.close()


def _build_open_diff_report(
    prev_open: Dict[str, Edital],
    final_editais: List[Edital],
) -> Tuple[List[str], str]:
    """Gera resumo legível (console + Markdown) dos editais que entraram, saíram ou foram prorrogados."""
    curr_open = {e.uid: e for e in final_editais if e.status == STATUS_ABERTO}
    final_by_uid = {e.uid: e for e in final_editais}

    entered = sorted(
        [curr_open[uid] for uid in curr_open if uid not in prev_open],
        key=lambda e: (e.agency or "", e.title or ""),
    )
    left = sorted(
        [
            (prev_open[uid], final_by_uid.get(uid))
            for uid in prev_open
            if uid not in curr_open
        ],
        key=lambda pair: (pair[0].agency or "", pair[0].title or ""),
    )
    extended = sorted(
        [e for e in curr_open.values() if e.change_type == "PRORROGADO"],
        key=lambda e: (e.agency or "", e.title or ""),
    )

    ref_br = dt.date.today().strftime("%d/%m/%Y")
    md_lines: List[str] = [
        "## Alterações nos Editais Abertos — {}".format(ref_br),
        "",
        "**Total abertos:** {} → {}".format(len(prev_open), len(curr_open)),
        "",
    ]
    console_lines: List[str] = [
        "",
        "ALTERAÇÕES NOS EDITAIS ABERTOS ({} -> {}):".format(len(prev_open), len(curr_open)),
    ]

    if not entered and not left and not extended:
        msg = "Nenhuma alteração na lista de editais abertos nesta rodada."
        md_lines.append(msg)
        console_lines.append("   {}".format(msg))
        return console_lines, "\n".join(md_lines) + "\n"

    if entered:
        md_lines.append("### + Entraram nos abertos ({})".format(len(entered)))
        console_lines.append("   + Entraram nos abertos ({}):".format(len(entered)))
        for e in entered:
            val_txt = e.value_text or "Não informado"
            dl_txt = e.deadline_text or "Não informado"
            md_lines.append(
                "- **{}** | {} — Valor: `{}` | Prazo: `{}`".format(
                    e.agency, e.title, val_txt, dl_txt
                )
            )
            console_lines.append(
                "     + {} | {} | Valor: {} | Prazo: {}".format(
                    e.agency, e.title[:90], val_txt, dl_txt
                )
            )
        md_lines.append("")

    if left:
        md_lines.append("### - Saíram dos abertos ({})".format(len(left)))
        console_lines.append("   - Saíram dos abertos ({}):".format(len(left)))
        for old_e, new_e in left:
            new_status = new_e.status if new_e is not None else "removido"
            reason = (
                (new_e.exclusion_reason or "").strip()
                if new_e is not None
                else ""
            )
            if not reason:
                dl_info = (new_e.deadline_text if new_e is not None else old_e.deadline_text) or "Não informado"
                reason = "prazo: {}".format(dl_info) if new_status == "encerrado" else dl_info
            md_lines.append(
                "- `[{}]` **{}** | {} — {}".format(
                    new_status, old_e.agency, old_e.title, reason
                )
            )
            console_lines.append(
                "     - [{}] {} | {} — {}".format(
                    new_status, old_e.agency, old_e.title[:90], reason[:110]
                )
            )
        md_lines.append("")

    if extended:
        md_lines.append("### ~ Prorrogados ({})".format(len(extended)))
        console_lines.append("   ~ Prorrogados ({}):".format(len(extended)))
        for e in extended:
            dl_txt = e.deadline_text or "Não informado"
            md_lines.append(
                "- **{}** | {} — Novo prazo: `{}`".format(e.agency, e.title, dl_txt)
            )
            console_lines.append(
                "     ~ {} | {} — Novo prazo: {}".format(e.agency, e.title[:90], dl_txt)
            )
        md_lines.append("")

    return console_lines, "\n".join(md_lines) + "\n"


def _needs_deep_enrichment(e: Edital) -> bool:
    """Identifica editais abertos sem valor ou prazo explícito para busca profunda em página/PDF."""
    if e.status != STATUS_ABERTO:
        return False
    val_low = (e.value_text or "").strip().lower()
    missing_value = (not e.best_value_brl) and (
        not val_low
        or any(
            tok in val_low
            for tok in (
                "não informado",
                "nao informado",
                "valor no edital",
                "consultar edital",
                "não informado no extrato",
            )
        )
    )
    dl_low = (e.deadline_text or "").strip().lower()
    missing_deadline = (not e.is_rolling) and (
        not e.deadline_iso or "não informado" in dl_low or "nao informado" in dl_low
    )
    return missing_value or missing_deadline


def _run_gemini_batches(
    storage: EditalStorage,
    gemini: GeminiAnalyzer,
    http: HttpClient,
    settings: Dict[str, Any],
    raw_context_by_url: Dict[str, str],
    pdf_cache: Path,
    ai_limit: int,
    download_pdfs: bool,
    dedup_threshold: float,
    verbose: bool,
) -> Tuple[int, int]:
    gcfg = settings.get("gemini", {})
    http_cfg = settings.get("http", {})
    batch_size = max(1, int(gcfg.get("batch_size", 8)))
    max_pdfs = int(http_cfg.get("max_pdfs_per_run", 35))
    max_pdf_bytes = int(http_cfg.get("max_pdf_bytes", 15_728_640))
    fx_rates = settings.get("fx_rates") or DEFAULT_FX_RATES
    hv_threshold = float(settings.get("high_value_threshold_brl", 1_000_000.0))
    urgent_days = int(settings.get("urgent_days", 15))
    warning_days = int(settings.get("warning_days", 30))

    all_current = storage.get_all()
    to_analyze = [
        e for e in all_current
        if e.status == STATUS_ABERTO
        and (
            (e.analyzed_by != "regras+gemini" or e.analyzed_hash != e.content_hash)
            or (download_pdfs and _needs_deep_enrichment(e) and not (e.analyzed_hash or "").endswith(":deep"))
        )
    ]
    to_analyze.sort(
        key=lambda e: (
            0 if _needs_deep_enrichment(e) else 1,
            0 if e.is_high_value else (1 if e.needs_manual_review else 2),
            -e.score,
        )
    )
    selected = to_analyze[:ai_limit]

    if not selected:
        if verbose:
            print("[3/5] Nenhum edital novo/alterado pendente para análise do Gemini.", flush=True)
        return 0, 0

    total_batches = (len(selected) + batch_size - 1) // batch_size
    if verbose:
        print(
            "[3/5] Analisando {} editais com Gemini ({}) em {} lote(s) de até {}...".format(
                len(selected), gemini.model, total_batches, batch_size
            ),
            flush=True,
        )

    pdfs_downloaded = 0
    ok_total = 0
    err_total = 0

    for b_idx in range(total_batches):
        chunk = selected[b_idx * batch_size : (b_idx + 1) * batch_size]
        batch_input: List[Tuple[Edital, str]] = []
        deep_attempted_uids = set()
        for e in chunk:
            ctx = raw_context_by_url.get(e.canonical_url, e.summary)
            extra_text_parts: List[str] = []
            needs_deep = _needs_deep_enrichment(e)

            if (
                download_pdfs
                and needs_deep
                and not e.pdf_url
                and e.canonical_url
                and not e.canonical_url.lower().endswith(".pdf")
            ):
                deep_attempted_uids.add(e.uid)
                try:
                    resp = http.get(e.canonical_url)
                    meta = _extract_page_metadata(resp.text(), resp.url)
                    if meta.get("text"):
                        extra_text_parts.append("[CONTEÚDO DA PÁGINA OFICIAL]\n{}".format(meta["text"][:5000]))
                    if meta.get("pdf_urls"):
                        e.pdf_url = meta["pdf_urls"][0]
                except (HttpClientError, Exception):
                    pass

            if download_pdfs and e.pdf_url and pdfs_downloaded < max_pdfs:
                if needs_deep:
                    deep_attempted_uids.add(e.uid)
                pdf_txt = fetch_and_extract_pdf(
                    e.pdf_url,
                    http,
                    pdf_cache,
                    max_bytes=max_pdf_bytes,
                    max_chars=24000,
                )
                if pdf_txt:
                    extra_text_parts.append("[TRECHO DO PDF OFICIAL]\n{}".format(pdf_txt))
                    pdfs_downloaded += 1

            if extra_text_parts:
                extra_joined = "\n\n".join(extra_text_parts)
                ctx = "{}\n\n{}".format(ctx, extra_joined)
                if needs_deep:
                    # Rede de segurança determinística caso o Gemini omita valor/prazo presente no PDF
                    if not e.best_value_brl and (
                        not e.value_text
                        or any(
                            tok in (e.value_text or "").lower()
                            for tok in ("não informado", "nao informado", "valor no edital", "consultar edital", "não informado no extrato")
                        )
                    ):
                        money = extract_money_info(extra_joined, fx_rates=fx_rates)
                        if money.max_value_brl:
                            e.global_value_brl = money.global_value_brl or e.global_value_brl
                            e.project_value_brl = money.project_value_brl or e.project_value_brl
                            e.value_text = money.display_text
                            e.currency = money.currency
                            if is_high_value(money.max_value_brl, hv_threshold):
                                e.is_high_value = True
                    if not e.is_rolling and (
                        not e.deadline_iso or "não informado" in (e.deadline_text or "").lower()
                    ):
                        dl_iso, dl_text, dl_rolling = extract_deadline(extra_joined)
                        if dl_iso or dl_rolling:
                            e.deadline_iso = dl_iso or e.deadline_iso
                            if dl_text and dl_text != "Não informado":
                                e.deadline_text = dl_text
                            e.is_rolling = e.is_rolling or dl_rolling
                            e.days_remaining, e.urgency_badge = compute_urgency_badge(
                                e.deadline_iso,
                                is_rolling=e.is_rolling,
                                urgent_days=urgent_days,
                                warning_days=warning_days,
                            )

            batch_input.append((e, ctx))

        results = gemini.analyze_batch(batch_input)
        batch_ok: List[Edital] = []
        batch_err = 0
        batch_disc = 0
        batch_disc_items: List[Edital] = []
        for upd_e, ok in results:
            if ok:
                if upd_e.uid in deep_attempted_uids and _needs_deep_enrichment(upd_e):
                    base_hash = (upd_e.content_hash or "").replace(":deep", "")
                    upd_e.analyzed_hash = "{}:deep".format(base_hash)
                batch_ok.append(upd_e)
                if upd_e.status in (STATUS_DESCARTADO, STATUS_INELEGIVEL):
                    batch_disc += 1
                    batch_disc_items.append(upd_e)
            else:
                batch_err += 1

        if batch_ok:
            storage.upsert_batch(batch_ok, title_threshold=dedup_threshold)
        ok_total += len(batch_ok)
        err_total += batch_err

        if verbose:
            if batch_ok:
                print(
                    "   - Lote {}/{} ({} editais) -> {} analisados ({} descartados como ruído) [modelo: {}]".format(
                        b_idx + 1, total_batches, len(chunk), len(batch_ok), batch_disc, gemini.active_model
                    ),
                    flush=True,
                )
                for d_item in batch_disc_items:
                    print(
                        "       × [{}] {} | {} — {}".format(
                            d_item.status,
                            d_item.agency,
                            (d_item.title or "")[:75],
                            (d_item.exclusion_reason or "")[:90],
                        ),
                        flush=True,
                    )
            else:
                print(
                    "   - Lote {}/{} falhou: {}".format(b_idx + 1, total_batches, gemini.last_error or "erro desconhecido"),
                    flush=True,
                )

        if not batch_ok and ("HTTP 401" in gemini.last_error or "HTTP 403" in gemini.last_error):
            if verbose:
                print("   - Interrompendo lotes Gemini devido a erro de autenticação/permissão.", flush=True)
            err_total += len(selected) - ((b_idx + 1) * batch_size)
            break

    return ok_total, err_total


def run_reclean(
    project_root: Path,
    db_path: Optional[Path] = None,
    output_dir: Optional[Path] = None,
    use_ai: bool = True,
    sync_sheets: bool = False,
    max_ai_items: Optional[int] = None,
    reclean_all: bool = False,
    download_pdfs: bool = False,
    verbose: bool = True,
) -> Tuple[RunStats, Dict[str, Path], List[Edital]]:
    """Reaplica filtro de ruído determinístico e opcionalmente analisa lotes com Gemini no banco existente."""
    settings, profile, _sources = load_project_configs(project_root)
    paths_cfg = settings.get("paths", {})
    http_cfg = settings.get("http", {})
    gcfg = settings.get("gemini", {})
    dedup_threshold = float(settings.get("dedup", {}).get("title_similarity_threshold", 0.84))
    urgent_days = int(settings.get("urgent_days", 15))
    warning_days = int(settings.get("warning_days", 30))
    panorama_note = str(settings.get("panorama", {}).get("suframa_note", ""))

    resolved_db = db_path or (project_root / paths_cfg.get("db_path", "data/editais.db"))
    resolved_out = output_dir or (project_root / paths_cfg.get("output_dir", "output"))
    pdf_cache = project_root / paths_cfg.get("pdf_cache_dir", "data/pdf_cache")

    if not resolved_db.is_file():
        raise FileNotFoundError("Banco de dados não encontrado em {}".format(resolved_db))

    stats = RunStats(run_id="reclean-" + uuid.uuid4().hex[:8], started_at=now_iso(), mode="reclean")
    http = HttpClient(
        timeout_seconds=int(http_cfg.get("timeout_seconds", 25)),
        max_retries=int(http_cfg.get("max_retries", 2)),
        backoff_seconds=float(http_cfg.get("backoff_seconds", 1.5)),
        user_agent=str(http_cfg.get("user_agent", "CaptacaoEditaisCPAA/1.0")),
    )

    storage = EditalStorage(resolved_db)
    try:
        all_rows = storage.get_all()
        before_open = sum(1 for e in all_rows if e.status == STATUS_ABERTO)
        if verbose:
            print("[1/4] Reaplicando filtro de ruído e financiadores em {} registros (abertos antes: {})...".format(len(all_rows), before_open), flush=True)

        updated_rows: List[Edital] = []
        sanitized_eu = 0
        for e in all_rows:
            if e.value_text and "budgetTopicActionMap" in e.value_text:
                eu = parse_eu_budget_overview(
                    e.value_text,
                    topic_id=e.call_code,
                    fx_rates=settings.get("fx_rates", DEFAULT_FX_RATES),
                )
                if eu is not None:
                    disp, g_brl, p_brl, eu_dl = eu
                    e.value_text = disp
                    if g_brl is not None:
                        e.global_value_brl = g_brl
                    if p_brl is not None:
                        e.project_value_brl = p_brl
                    if not e.deadline_iso and eu_dl:
                        e.deadline_iso = eu_dl
                    sanitized_eu += 1
                    if not reclean_all and e.analyzed_by == "regras+gemini":
                        updated_rows.append(e)
                        continue
            if not reclean_all and e.analyzed_by == "regras+gemini":
                continue
            updated_rows.append(reclassify_existing_edital(e, profile, settings))

        for e in updated_rows:
            storage._insert_or_replace(e)
        storage.conn.commit()
        if verbose and sanitized_eu:
            print("   - Orçamentos Horizon Europe formatados: {}".format(sanitized_eu), flush=True)

        after_det = storage.get_all()
        after_det_open = sum(1 for e in after_det if e.status == STATUS_ABERTO)
        after_det_disc = sum(1 for e in after_det if e.status in (STATUS_DESCARTADO, STATUS_INELEGIVEL))
        if verbose:
            print("   - Após filtro determinístico: {} abertos | {} descartados/inelegíveis".format(after_det_open, after_det_disc), flush=True)

        gemini = GeminiAnalyzer(http, settings)
        ai_limit = max_ai_items if max_ai_items is not None else int(gcfg.get("max_items_per_run", 120))
        if use_ai and gemini.available and ai_limit > 0:
            if verbose:
                print("[2/4] Executando análise em lotes no Gemini...", flush=True)
            ok_cnt, err_cnt = _run_gemini_batches(
                storage=storage,
                gemini=gemini,
                http=http,
                settings=settings,
                raw_context_by_url={},
                pdf_cache=pdf_cache,
                ai_limit=ai_limit,
                download_pdfs=download_pdfs,
                dedup_threshold=dedup_threshold,
                verbose=verbose,
            )
            stats.gemini_analyzed = ok_cnt
            stats.gemini_errors = err_cnt
        elif verbose:
            reason = "desativado (--no-ai)" if not use_ai else "GEMINI_API_KEY não configurada"
            print("[2/4] Gemini pulado ({}).".format(reason), flush=True)

        stats.expired_items = storage.refresh_deadlines(urgent_days=urgent_days, warning_days=warning_days)
        final_editais = storage.get_all()
        open_items = [e for e in final_editais if e.status == STATUS_ABERTO]
        stats.raw_items_collected = len(final_editais)
        stats.deduped_items = len(final_editais)
        stats.open_items = len(open_items)
        stats.high_value_open = sum(1 for e in open_items if e.is_high_value)
        stats.manual_review_items = sum(1 for e in open_items if e.needs_manual_review)
        stats.excluded_items = sum(1 for e in final_editais if e.status in (STATUS_INELEGIVEL, STATUS_DESCARTADO))

        if verbose:
            print("[3/4] Gerando painel interativo (painel_editais.html), Excel (.xlsx), boletim e CSV...", flush=True)
        exported_paths = export_all_outputs(
            resolved_out,
            final_editais,
            storage.get_source_health(),
            panorama_note,
        )

        # Registro de alterações nos editais abertos (console + Markdown + GitHub Step Summary)
        changelog_lines, changelog_md = _build_open_diff_report(prev_open_by_uid, final_editais)
        changelog_path = resolved_out / "changelog_ultima_rodada.md"
        changelog_path.write_text(changelog_md, encoding="utf-8")
        if verbose and (prev_open_by_uid or changelog_lines):
            for ln in changelog_lines:
                print(ln, flush=True)

        if sync_sheets:
            ok_sync, msg_sync = sync_to_google_sheets(exported_paths["sheets_json"])
            stats.sheets_synced = ok_sync
            if verbose:
                print("[4/4] Google Sheets: {}".format(msg_sync), flush=True)
        elif verbose:
            print("[4/4] Sincronização Google Sheets pulada (--no-sheets).", flush=True)

        stats.finished_at = now_iso()
        storage.record_run(stats)
        return stats, exported_paths, final_editais
    finally:
        storage.close()


def print_summary(stats: RunStats, exported: Dict[str, Path], editais: List[Edital]) -> None:
    open_items = [e for e in editais if e.status == "aberto"]
    hv_items = [e for e in open_items if e.is_high_value]
    print("\n" + "=" * 72)
    print("RESUMO — CAPTAÇÃO DE EDITAIS (EMBRAPA AMAZÔNIA OCIDENTAL / MANAUS-AM)")
    print("=" * 72)
    print("Fontes verificadas:       {} (OK: {} | Erros: {})".format(stats.sources_total, stats.sources_ok, stats.sources_error))
    print("Itens coletados brutos:   {} → Deduplicados: {}".format(stats.raw_items_collected, stats.deduped_items))
    print("Novos / Prorrogados:      {} novos | {} prorrogados | {} atualizados".format(stats.new_items, stats.extended_items, stats.updated_items))
    print("Excluídos/descartados:    {} (FAPs, graduação, notícias/ruído)".format(stats.excluded_items))
    print("Total ABERTOS elegíveis:  {}".format(stats.open_items))
    print("🚨 PRIORIDADE ≥ R$ 1M:    {}".format(stats.high_value_open))
    print("⚠️ Revisão Alto Valor:    {}".format(stats.manual_review_items))
    print("Analisados pelo Gemini:   {} (erros: {})".format(stats.gemini_analyzed, stats.gemini_errors))
    print("-" * 72)
    if hv_items:
        print("DESTAQUES ≥ R$ 1 MILHÃO:")
        for e in hv_items[:8]:
            print("  • {} | {} | Prazo: {}".format(e.urgency_badge, e.title[:65], e.deadline_text))
        print("-" * 72)
    print("Arquivos gerados:")
    for label, p in exported.items():
        print("  • {:<12}: {}".format(label, p))
    print("=" * 72)
