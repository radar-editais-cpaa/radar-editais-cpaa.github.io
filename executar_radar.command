#!/bin/bash
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$PROJECT_DIR"

echo "================================================================"
echo "  Radar de Editais — Embrapa Amazônia Ocidental (Manaus/AM)"
echo "================================================================"

if [ -x "$PROJECT_DIR/.venv/bin/python3" ]; then
  PY="$PROJECT_DIR/.venv/bin/python3"
else
  PY="python3"
fi

if [ ! -f "$PROJECT_DIR/.env" ]; then
  echo ""
  echo "[AVISO] Arquivo .env não encontrado."
  echo "O sistema vai rodar apenas com o motor determinístico (sem Gemini)."
  echo "Para ativar a análise inteligente gratuita: cp .env.example .env e adicione GEMINI_API_KEY."
  echo ""
fi

PYTHONPATH="$PROJECT_DIR/src" "$PY" -m captacao_editais run "$@"

if [ -f "$PROJECT_DIR/output/painel_editais.html" ]; then
  open "$PROJECT_DIR/output/painel_editais.html" || true
fi
if [ -d "$PROJECT_DIR/output" ]; then
  open "$PROJECT_DIR/output" || true
fi

echo ""
echo "Concluído! Pressione Enter para fechar."
read -r _
