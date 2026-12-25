from __future__ import annotations

import hashlib
import io
import re
import shutil
import subprocess
import zlib
from pathlib import Path
from typing import Optional

from .http_client import HttpClient, HttpClientError


def _extract_with_pypdf(pdf_bytes: bytes) -> Optional[str]:
    try:
        from pypdf import PdfReader  # type: ignore
    except ImportError:
        return None
    try:
        reader = PdfReader(io.BytesIO(pdf_bytes))
        chunks = []
        for page in reader.pages[:12]:
            txt = page.extract_text() or ""
            if txt:
                chunks.append(txt)
        return "\n".join(chunks).strip()
    except Exception:
        return None


def _extract_with_pdftotext(pdf_path: Path) -> Optional[str]:
    if not shutil.which("pdftotext"):
        return None
    try:
        res = subprocess.run(
            ["pdftotext", "-l", "12", str(pdf_path), "-"],
            capture_output=True,
            timeout=20,
            check=False,
        )
        if res.returncode == 0 and res.stdout:
            return res.stdout.decode("utf-8", errors="replace").strip()
    except Exception:
        return None
    return None


def _extract_stdlib_fallback(pdf_bytes: bytes) -> str:
    """Extrator leve puro-stdlib para streams FlateDecode de PDFs simples."""
    texts = []
    for match in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", pdf_bytes, re.DOTALL):
        raw_stream = match.group(1)
        data = raw_stream
        try:
            data = zlib.decompress(raw_stream)
        except zlib.error:
            pass
        for s_match in re.finditer(rb"\(([^()\\]*(?:\\.[^()\\]*)*)\)", data):
            chunk = s_match.group(1)
            if len(chunk) < 3:
                continue
            try:
                decoded = chunk.decode("latin-1", errors="ignore")
                decoded = decoded.replace(r"\(", "(").replace(r"\)", ")").replace(r"\n", " ")
                if re.search(r"[A-Za-zÀ-ÿ0-9]{2,}", decoded):
                    texts.append(decoded)
            except Exception:
                continue
        if len(texts) > 1500:
            break
    joined = " ".join(texts)
    return re.sub(r"\s+", " ", joined).strip()


def extract_text_from_pdf_bytes(pdf_bytes: bytes, cached_path: Optional[Path] = None, max_chars: int = 18000) -> str:
    text = _extract_with_pypdf(pdf_bytes)
    if not text and cached_path is not None and cached_path.is_file():
        text = _extract_with_pdftotext(cached_path)
    if not text:
        text = _extract_stdlib_fallback(pdf_bytes)
    return (text or "")[:max_chars]


def fetch_and_extract_pdf(
    url: str,
    http_client: HttpClient,
    cache_dir: Path,
    max_bytes: int = 15_728_640,
    verify_ssl: bool = True,
    max_chars: int = 18000,
) -> Optional[str]:
    """Baixa PDF público com cache local em disco e extrai texto."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]
    pdf_path = cache_dir / "{}.pdf".format(digest)

    if pdf_path.is_file() and pdf_path.stat().st_size > 100:
        try:
            return extract_text_from_pdf_bytes(pdf_path.read_bytes(), cached_path=pdf_path, max_chars=max_chars)
        except OSError:
            pass

    try:
        resp = http_client.get(url, verify_ssl=verify_ssl, max_bytes=max_bytes)
    except HttpClientError:
        return None

    body = resp.body
    ctype = resp.headers.get("content-type", "").lower()
    if not (body.startswith(b"%PDF") or "pdf" in ctype):
        return None

    try:
        pdf_path.write_bytes(body)
    except OSError:
        pass
    return extract_text_from_pdf_bytes(body, cached_path=pdf_path if pdf_path.is_file() else None, max_chars=max_chars)
