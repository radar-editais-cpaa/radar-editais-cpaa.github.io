from __future__ import annotations

import os
from pathlib import Path
from typing import Dict, Optional


def load_dotenv(env_path: Optional[Path] = None, override: bool = False) -> Dict[str, str]:
    """Carrega variáveis de um arquivo .env simples sem dependências externas."""
    loaded: Dict[str, str] = {}
    if env_path is None:
        env_path = Path.cwd() / ".env"
    if not env_path.is_file():
        return loaded

    try:
        content = env_path.read_text(encoding="utf-8")
    except OSError:
        return loaded

    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].strip()
        if "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if not key:
            continue
        if len(val) >= 2 and ((val[0] == '"' and val[-1] == '"') or (val[0] == "'" and val[-1] == "'")):
            val = val[1:-1]
        loaded[key] = val
        if override or key not in os.environ:
            os.environ[key] = val
    return loaded
