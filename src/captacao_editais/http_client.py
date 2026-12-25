from __future__ import annotations

import gzip
import ipaddress
import json
import socket
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zlib
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

DEFAULT_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) CaptacaoEditaisCPAA/1.0"
)


class HttpClientError(RuntimeError):
    """Erro controlado de rede ou validação de URL."""


@dataclass
class HttpResponse:
    url: str
    status: int
    headers: Dict[str, str]
    body: bytes

    def text(self, default_charset: str = "utf-8") -> str:
        charset = default_charset
        ctype = self.headers.get("content-type", "")
        if "charset=" in ctype.lower():
            part = ctype.lower().split("charset=", 1)[1].split(";", 1)[0].strip()
            if part:
                charset = part
        for enc in (charset, "utf-8", "latin-1"):
            try:
                return self.body.decode(enc)
            except (UnicodeDecodeError, LookupError):
                continue
        return self.body.decode("utf-8", errors="replace")

    def json(self) -> Any:
        return json.loads(self.text())


def _is_private_ip(host: str) -> bool:
    lower = host.lower().strip("[]")
    if lower in ("localhost", "localhost.localdomain"):
        return True
    try:
        ip = ipaddress.ip_address(lower)
        return ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(lower, None)
        for info in infos:
            addr = info[4][0]
            ip = ipaddress.ip_address(addr)
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
                return True
    except (socket.gaierror, ValueError, OSError):
        # Falha de DNS será tratada pela própria requisição HTTP.
        return False
    return False


def validate_public_url(url: str, resolve_dns: bool = False) -> str:
    """Garante que a URL é pública http/https (proteção básica contra SSRF)."""
    parsed = urllib.parse.urlparse(url.strip())
    if parsed.scheme not in ("http", "https"):
        raise HttpClientError("Esquema de URL não permitido: {}".format(parsed.scheme))
    if not parsed.netloc or not parsed.hostname:
        raise HttpClientError("URL inválida sem hostname: {}".format(url))
    host = parsed.hostname.lower()
    if host in ("localhost", "127.0.0.1", "::1", "0.0.0.0"):
        raise HttpClientError("Host local bloqueado: {}".format(host))
    try:
        ip = ipaddress.ip_address(host.strip("[]"))
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
            raise HttpClientError("Endereço IP privado/local bloqueado: {}".format(host))
    except ValueError:
        if resolve_dns and _is_private_ip(host):
            raise HttpClientError("Hostname resolve para IP privado: {}".format(host))
    return url.strip()


def _build_ssl_context(verify_ssl: bool) -> ssl.SSLContext:
    if not verify_ssl:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx
    try:
        import certifi  # type: ignore
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


def _decode_body(raw: bytes, encoding: str) -> bytes:
    enc = encoding.lower().strip()
    if enc == "gzip":
        try:
            return gzip.decompress(raw)
        except OSError:
            return raw
    if enc == "deflate":
        try:
            return zlib.decompress(raw)
        except zlib.error:
            try:
                return zlib.decompress(raw, -zlib.MAX_WBITS)
            except zlib.error:
                return raw
    return raw


def encode_multipart_form(
    fields: List[Tuple[str, str, bytes, str]],
) -> Tuple[bytes, str]:
    """Constrói corpo multipart/form-data (ex.: API EU SEDIA)."""
    boundary = "----CaptacaoCPAA" + uuid.uuid4().hex
    parts: List[bytes] = []
    for field_name, filename, content, content_type in fields:
        parts.append(("--" + boundary + "\r\n").encode("utf-8"))
        disposition = 'Content-Disposition: form-data; name="{}"'.format(field_name)
        if filename:
            disposition += '; filename="{}"'.format(filename)
        parts.append((disposition + "\r\n").encode("utf-8"))
        if content_type:
            parts.append(("Content-Type: {}\r\n".format(content_type)).encode("utf-8"))
        parts.append(b"\r\n")
        parts.append(content)
        parts.append(b"\r\n")
    parts.append(("--" + boundary + "--\r\n").encode("utf-8"))
    return b"".join(parts), "multipart/form-data; boundary=" + boundary


class HttpClient:
    def __init__(
        self,
        timeout_seconds: int = 25,
        max_retries: int = 2,
        backoff_seconds: float = 1.5,
        user_agent: str = DEFAULT_UA,
    ) -> None:
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self.backoff_seconds = backoff_seconds
        self.user_agent = user_agent

    def request(
        self,
        url: str,
        method: str = "GET",
        data: Optional[bytes] = None,
        headers: Optional[Dict[str, str]] = None,
        verify_ssl: bool = True,
        max_bytes: Optional[int] = None,
        timeout_override: Optional[int] = None,
    ) -> HttpResponse:
        safe_url = validate_public_url(url)
        req_headers = {
            "User-Agent": self.user_agent,
            "Accept-Encoding": "gzip, deflate",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/json;q=0.9,*/*;q=0.8",
        }
        if headers:
            req_headers.update(headers)

        timeout = timeout_override or self.timeout_seconds
        ssl_ctx = _build_ssl_context(verify_ssl)
        last_exc: Optional[Exception] = None

        for attempt in range(self.max_retries + 1):
            try:
                req = urllib.request.Request(
                    safe_url,
                    data=data,
                    headers=req_headers,
                    method=method.upper(),
                )
                with urllib.request.urlopen(req, timeout=timeout, context=ssl_ctx) as resp:
                    if max_bytes is not None:
                        raw = resp.read(max_bytes + 1)
                        if len(raw) > max_bytes:
                            raise HttpClientError(
                                "Resposta excedeu o limite máximo de {} bytes".format(max_bytes)
                            )
                    else:
                        raw = resp.read()
                    resp_headers = {k.lower(): v for k, v in resp.headers.items()}
                    body = _decode_body(raw, resp_headers.get("content-encoding", ""))
                    return HttpResponse(
                        url=resp.geturl(),
                        status=getattr(resp, "status", 200),
                        headers=resp_headers,
                        body=body,
                    )
            except urllib.error.HTTPError as exc:
                err_body = b""
                try:
                    err_body = exc.read(65536)
                    enc = ""
                    if exc.headers is not None:
                        enc = exc.headers.get("Content-Encoding", "") or ""
                    if enc or err_body[:2] == b"\x1f\x8b":
                        err_body = _decode_body(err_body, enc or "gzip")
                except OSError:
                    pass
                status = exc.code
                if status in (429, 500, 502, 503, 504) and attempt < self.max_retries:
                    sleep_s = self.backoff_seconds * (2 ** attempt)
                    time.sleep(sleep_s)
                    last_exc = exc
                    continue
                detail = err_body.decode("utf-8", errors="replace")[:400]
                raise HttpClientError("HTTP {} em {}: {}".format(status, safe_url, detail))
            except (urllib.error.URLError, TimeoutError, socket.timeout, OSError, ssl.SSLError) as exc:
                last_exc = exc
                if attempt < self.max_retries:
                    time.sleep(self.backoff_seconds * (2 ** attempt))
                    continue
                raise HttpClientError("Falha de rede em {}: {}".format(safe_url, exc))

        raise HttpClientError("Falha de rede em {}: {}".format(safe_url, last_exc))

    def get(
        self,
        url: str,
        headers: Optional[Dict[str, str]] = None,
        verify_ssl: bool = True,
        max_bytes: Optional[int] = None,
    ) -> HttpResponse:
        return self.request(url, method="GET", headers=headers, verify_ssl=verify_ssl, max_bytes=max_bytes)

    def post_json(
        self,
        url: str,
        payload: Dict[str, Any],
        headers: Optional[Dict[str, str]] = None,
        verify_ssl: bool = True,
        timeout_override: Optional[int] = None,
    ) -> HttpResponse:
        merged = {"Content-Type": "application/json", "Accept": "application/json"}
        if headers:
            merged.update(headers)
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        return self.request(
            url,
            method="POST",
            data=data,
            headers=merged,
            verify_ssl=verify_ssl,
            timeout_override=timeout_override,
        )

    def post_multipart(
        self,
        url: str,
        fields: List[Tuple[str, str, bytes, str]],
        headers: Optional[Dict[str, str]] = None,
        verify_ssl: bool = True,
    ) -> HttpResponse:
        body, ctype = encode_multipart_form(fields)
        merged = {"Content-Type": ctype, "Accept": "application/json"}
        if headers:
            merged.update(headers)
        return self.request(url, method="POST", data=body, headers=merged, verify_ssl=verify_ssl)

    def check_url_alive(self, url: str, verify_ssl: bool = True) -> bool:
        """Verifica se uma URL pública responde sem erro 404/410."""
        try:
            validate_public_url(url)
            resp = self.request(url, method="HEAD", verify_ssl=verify_ssl, timeout_override=12)
            return 200 <= resp.status < 400
        except HttpClientError as exc:
            msg = str(exc)
            if "HTTP 405" in msg or "HTTP 403" in msg:
                try:
                    resp = self.request(
                        url,
                        method="GET",
                        headers={"Range": "bytes=0-1024"},
                        verify_ssl=verify_ssl,
                        timeout_override=12,
                    )
                    return 200 <= resp.status < 400
                except HttpClientError:
                    return False
            return False
