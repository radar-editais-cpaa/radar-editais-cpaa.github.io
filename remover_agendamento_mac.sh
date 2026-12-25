#!/bin/bash
set -euo pipefail

PLIST_NAME="br.embrapa.cpaa.captacao-editais"
PLIST_PATH="$HOME/Library/LaunchAgents/${PLIST_NAME}.plist"

if [ -f "$PLIST_PATH" ]; then
  launchctl unload "$PLIST_PATH" 2>/dev/null || true
  rm -f "$PLIST_PATH"
  echo "Agendamento automático removido com sucesso."
else
  echo "Nenhum agendamento ativo encontrado."
fi
