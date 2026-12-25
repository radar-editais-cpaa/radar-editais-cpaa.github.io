from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, Optional, Tuple


class _PostRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Google Apps Script responde 302 após executar doPost; lê o destino via GET."""

    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        if code in (301, 302, 303):
            return urllib.request.Request(newurl, headers={"Accept": "application/json"}, method="GET")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def sync_to_google_sheets(
    payload_path: Path,
    webhook_url: Optional[str] = None,
    token: Optional[str] = None,
    timeout_seconds: int = 45,
) -> Tuple[bool, str]:
    """Envia payload JSON para o Web App gratuito do Google Apps Script."""
    url = (webhook_url or os.environ.get("GOOGLE_SHEETS_WEBHOOK_URL", "")).strip()
    secret = (token or os.environ.get("GOOGLE_SHEETS_TOKEN", "")).strip()
    if not url:
        return False, "GOOGLE_SHEETS_WEBHOOK_URL não configurado — sincronização pulada."
    if not url.startswith("https://script.google.com/"):
        return False, "URL inválida: o webhook deve iniciar com https://script.google.com/."
    if not payload_path.is_file():
        return False, "Arquivo payload não encontrado: {}".format(payload_path)

    data: Dict[str, Any] = json.loads(payload_path.read_text(encoding="utf-8"))
    if secret:
        data["token"] = secret

    body = json.dumps(data, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    opener = urllib.request.build_opener(_PostRedirectHandler())
    try:
        with opener.open(req, timeout=timeout_seconds) as resp:
            txt = resp.read().decode("utf-8", errors="replace")
            try:
                res_json = json.loads(txt)
                if res_json.get("ok") is True:
                    return True, str(res_json.get("message", "Google Sheets sincronizado com sucesso."))
                return False, "Apps Script retornou erro: {}".format(res_json.get("error", txt[:200]))
            except json.JSONDecodeError:
                return (200 <= resp.status < 300), txt[:200]
    except urllib.error.HTTPError as exc:
        return False, "HTTP {} ao sincronizar Google Sheets.".format(exc.code)
    except Exception as exc:
        return False, "Falha ao sincronizar Google Sheets: {}".format(exc)
