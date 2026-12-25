from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import List, Optional

from .env_loader import load_dotenv
from .exporters import export_all_outputs
from .gemini_analyzer import GeminiAnalyzer
from .http_client import HttpClient
from .pipeline import load_project_configs, print_summary, run_pipeline, run_reclean
from .storage import EditalStorage


def _detect_project_root() -> Path:
    here = Path(__file__).resolve()
    # src/captacao_editais/cli.py -> project_root
    return here.parent.parent.parent


def _cmd_run(args: argparse.Namespace, root: Path) -> int:
    source_filter = [s.strip() for s in args.source.split(",") if s.strip()] if args.source else None
    db_path = Path(args.db_path) if args.db_path else None
    out_dir = Path(args.output_dir) if args.output_dir else None
    off_dir = Path(args.offline_dir) if args.offline_dir else None

    stats, exported, editais = run_pipeline(
        project_root=root,
        db_path=db_path,
        output_dir=out_dir,
        offline_dir=off_dir,
        source_filter=source_filter,
        use_ai=not args.no_ai,
        with_discovery=args.with_discovery,
        sync_sheets=not args.no_sheets,
        max_ai_items=args.max_ai,
        download_pdfs=not args.no_pdfs,
        verbose=not args.quiet,
    )
    if not args.quiet:
        print_summary(stats, exported, editais)
    return 0


def _cmd_export(args: argparse.Namespace, root: Path) -> int:
    settings, _profile, _sources = load_project_configs(root)
    paths_cfg = settings.get("paths", {})
    db_path = Path(args.db_path) if args.db_path else (root / paths_cfg.get("db_path", "data/editais.db"))
    out_dir = Path(args.output_dir) if args.output_dir else (root / paths_cfg.get("output_dir", "output"))
    panorama_note = str(settings.get("panorama", {}).get("suframa_note", ""))

    if not db_path.is_file():
        print("Banco de dados não encontrado em {}. Execute 'run' primeiro.".format(db_path), file=sys.stderr)
        return 1

    storage = EditalStorage(db_path)
    try:
        storage.refresh_deadlines(
            urgent_days=int(settings.get("urgent_days", 15)),
            warning_days=int(settings.get("warning_days", 30)),
        )
        editais = storage.get_all()
        health = storage.get_source_health()
    finally:
        storage.close()

    exported = export_all_outputs(out_dir, editais, health, panorama_note)
    print("Exportação concluída:")
    for k, p in exported.items():
        print("  • {:<12}: {}".format(k, p))
    return 0


def _cmd_sources(_args: argparse.Namespace, root: Path) -> int:
    _settings, _profile, sources = load_project_configs(root)
    print("Fontes configuradas ({} total):\n".format(len(sources)))
    print("{:<22} {:<15} {:<15} {:<6} {}".format("ID", "TIPO", "ESCOPO", "ATIVO", "URL"))
    print("-" * 105)
    for s in sources:
        print("{:<22} {:<15} {:<15} {:<6} {}".format(
            s.id, s.type, s.scope, "sim" if s.enabled else "não", s.url
        ))
    return 0


def _cmd_doctor(_args: argparse.Namespace, root: Path) -> int:
    print("Diagnóstico — Captação de Editais (Embrapa Amazônia Ocidental)")
    print("-" * 60)
    print("Python: {}".format(sys.version.split()[0]))
    print("Projeto: {}".format(root))
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        print("GEMINI_API_KEY: NÃO configurada (use .env)")
    else:
        settings, _p, _s = load_project_configs(root)
        analyzer = GeminiAnalyzer(HttpClient(), settings, api_key=api_key)
        print("GEMINI_API_KEY: configurada ({}) | modelo: {}".format(analyzer.endpoint_mode, analyzer.model))
    print("GOOGLE_SHEETS_WEBHOOK_URL: {}".format("configurada" if os.environ.get("GOOGLE_SHEETS_WEBHOOK_URL") else "não configurada (opcional)"))
    for mod in ("bs4", "openpyxl", "pypdf", "certifi"):
        try:
            __import__(mod)
            print("Pacote opcional {:<14}: instalado".format(mod))
        except ImportError:
            print("Pacote opcional {:<14}: não instalado (fallback stdlib ativo)".format(mod))
    return 0


def _cmd_reclean(args: argparse.Namespace, root: Path) -> int:
    db_path = Path(args.db_path) if args.db_path else None
    out_dir = Path(args.output_dir) if args.output_dir else None
    stats, exported, editais = run_reclean(
        project_root=root,
        db_path=db_path,
        output_dir=out_dir,
        use_ai=not args.no_ai,
        sync_sheets=not args.no_sheets,
        max_ai_items=args.max_ai,
        reclean_all=args.all,
        download_pdfs=args.download_pdfs,
        verbose=not args.quiet,
    )
    if not args.quiet:
        print_summary(stats, exported, editais)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="captacao-editais",
        description="Monitoramento inteligente de editais para a Embrapa Amazônia Ocidental (Manaus/AM).",
    )
    sub = parser.add_subparsers(dest="command")

    p_run = sub.add_parser("run", help="Executa coleta, deduplicação, análise Gemini e exportação.")
    p_run.add_argument("--source", help="Filtra fontes por ID separados por vírgula (ex.: finep_chamadas,fapeam_editais).")
    p_run.add_argument("--offline-dir", help="Usa fixtures locais em vez de acessar a internet.")
    p_run.add_argument("--db-path", help="Caminho alternativo do banco SQLite.")
    p_run.add_argument("--output-dir", help="Diretório alternativo de saída.")
    p_run.add_argument("--no-ai", action="store_true", help="Pula análise do Gemini (apenas motor determinístico).")
    p_run.add_argument("--with-discovery", action="store_true", help="Ativa descoberta extra via Google Search Grounding do Gemini.")
    p_run.add_argument("--max-ai", type=int, help="Limite máximo de editais analisados pelo Gemini nesta execução.")
    p_run.add_argument("--no-pdfs", action="store_true", help="Não baixa PDFs públicos para leitura aprofundada.")
    p_run.add_argument("--no-sheets", action="store_true", help="Não envia atualização ao Google Sheets.")
    p_run.add_argument("--quiet", action="store_true", help="Saída silenciosa.")

    p_exp = sub.add_parser("export", help="Regera planilha Excel, boletim HTML/MD e CSV a partir do banco local.")
    p_exp.add_argument("--db-path", help="Caminho alternativo do banco SQLite.")
    p_exp.add_argument("--output-dir", help="Diretório alternativo de saída.")

    p_rec = sub.add_parser("reclean", help="Reaplica filtro de ruído e análise Gemini no banco existente (sem recoletar).")
    p_rec.add_argument("--db-path", help="Caminho alternativo do banco SQLite.")
    p_rec.add_argument("--output-dir", help="Diretório alternativo de saída.")
    p_rec.add_argument("--no-ai", action="store_true", help="Apenas filtro determinístico (sem Gemini).")
    p_rec.add_argument("--max-ai", type=int, help="Limite máximo de editais enviados ao Gemini.")
    p_rec.add_argument("--all", action="store_true", help="Reaplica regras mesmo em itens já analisados pelo Gemini.")
    p_rec.add_argument("--download-pdfs", action="store_true", help="Baixa PDFs públicos ao reanalisar.")
    p_rec.add_argument("--no-sheets", action="store_true", help="Não envia atualização ao Google Sheets.")
    p_rec.add_argument("--quiet", action="store_true", help="Saída silenciosa.")

    sub.add_parser("sources", help="Lista todas as fontes monitoradas.")
    sub.add_parser("doctor", help="Verifica ambiente, chave Gemini e pacotes opcionais.")
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    root = _detect_project_root()
    load_dotenv(root / ".env")
    parser = build_parser()
    args = parser.parse_args(argv)

    cmd = args.command or "run"
    if cmd == "run":
        if not hasattr(args, "source"):
            args = parser.parse_args(["run"])
        return _cmd_run(args, root)
    if cmd == "export":
        return _cmd_export(args, root)
    if cmd == "reclean":
        return _cmd_reclean(args, root)
    if cmd == "sources":
        return _cmd_sources(args, root)
    if cmd == "doctor":
        return _cmd_doctor(args, root)
    parser.print_help()
    return 1
