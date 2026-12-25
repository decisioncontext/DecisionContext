from __future__ import annotations

from collections import defaultdict
from contextvars import ContextVar
from datetime import datetime, timezone
import json
import logging
import re
import threading
import time
import uuid
from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import Response

from app.config import get_settings

request_id_ctx: ContextVar[str] = ContextVar("request_id", default="-")
_SAFE_REQ_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")


class JsonLogFormatter(logging.Formatter):
    """Emit structured JSON log records correlated by request_id."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "ts": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "request_id": request_id_ctx.get("-"),
            "msg": record.getMessage(),
        }
        for key in ("method", "path", "status_code", "duration_ms", "event", "detail"):
            val = getattr(record, key, None)
            if val is not None:
                payload[key] = val
        if record.exc_info:
            payload["exc_info"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


class _RequestIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id_ctx.get("-")
        return True


def configure_logging(level: str = "INFO", json_enabled: bool = True) -> None:
    root = logging.getLogger()
    root.setLevel(getattr(logging, level.upper(), logging.INFO))
    formatter: logging.Formatter
    if json_enabled:
        formatter = JsonLogFormatter()
    else:
        formatter = logging.Formatter(
            "%(asctime)s %(levelname)s [%(name)s] [req=%(request_id)s] %(message)s"
        )

    if not root.handlers:
        handler = logging.StreamHandler()
        root.addHandler(handler)
    for h in root.handlers:
        h.setFormatter(formatter)
        if not any(isinstance(f, _RequestIdFilter) for f in h.filters):
            h.addFilter(_RequestIdFilter())


class MetricsRegistry:
    """Thread-safe in-process Prometheus text exposition registry."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.http_requests_total: dict[tuple[str, str], int] = defaultdict(int)
        self.http_errors_total: int = 0
        self.http_request_duration_seconds_sum: float = 0.0
        self.http_request_duration_seconds_count: int = 0
        self.realtime_active_connections: int = 0

    def observe_request(self, method: str, status_code: int, duration_seconds: float) -> None:
        status_class = f"{status_code // 100}xx"
        with self._lock:
            self.http_requests_total[(method.upper(), status_class)] += 1
            if status_code >= 500:
                self.http_errors_total += 1
            self.http_request_duration_seconds_sum += max(0.0, duration_seconds)
            self.http_request_duration_seconds_count += 1

    def increment_error(self) -> None:
        with self._lock:
            self.http_errors_total += 1

    def inc_realtime(self, delta: int = 1) -> None:
        with self._lock:
            self.realtime_active_connections = max(0, self.realtime_active_connections + delta)

    def render_prometheus(self) -> str:
        with self._lock:
            req_items = sorted(self.http_requests_total.items())
            err_total = self.http_errors_total
            dur_sum = self.http_request_duration_seconds_sum
            dur_count = self.http_request_duration_seconds_count
            rt_conns = self.realtime_active_connections

        lines = [
            "# HELP http_requests_total Total HTTP requests processed by method and status class.",
            "# TYPE http_requests_total counter",
        ]
        for (method, status_class), count in req_items:
            lines.append(
                f'http_requests_total{{method="{method}",status_class="{status_class}"}} {count}'
            )
        lines.extend(
            [
                "# HELP http_errors_total Total unhandled exceptions and 5xx responses.",
                "# TYPE http_errors_total counter",
                f"http_errors_total {err_total}",
                "# HELP http_request_duration_seconds Cumulative HTTP request latency.",
                "# TYPE http_request_duration_seconds summary",
                f"http_request_duration_seconds_sum {dur_sum:.6f}",
                f"http_request_duration_seconds_count {dur_count}",
                "# HELP realtime_active_connections Active WebSocket and SSE subscriber count.",
                "# TYPE realtime_active_connections gauge",
                f"realtime_active_connections {rt_conns}",
            ]
        )
        return "\n".join(lines) + "\n"


metrics = MetricsRegistry()
_http_logger = logging.getLogger("decisioncontext.http")


class ObservabilityMiddleware(BaseHTTPMiddleware):
    """Attach request IDs, security headers, latency metrics, and structured logs."""

    async def dispatch(self, request: Request, call_next) -> Response:
        incoming_id = (request.headers.get("x-request-id") or "").strip()
        req_id = incoming_id if _SAFE_REQ_ID_RE.match(incoming_id) else uuid.uuid4().hex[:16]
        token = request_id_ctx.set(req_id)
        start = time.perf_counter()

        try:
            response = await call_next(request)
        except Exception:
            duration = time.perf_counter() - start
            metrics.observe_request(request.method, 500, duration)
            _http_logger.exception(
                "Unhandled exception during HTTP request",
                extra={
                    "method": request.method,
                    "path": request.url.path,
                    "status_code": 500,
                    "duration_ms": round(duration * 1000, 2),
                },
            )
            request_id_ctx.reset(token)
            raise

        duration = time.perf_counter() - start
        metrics.observe_request(request.method, response.status_code, duration)

        response.headers["X-Request-Id"] = req_id
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault(
            "Permissions-Policy",
            "camera=(self), microphone=(self), display-capture=(self), geolocation=(), payment=(), usb=()",
        )
        response.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        if get_settings().effective_cookie_secure:
            response.headers.setdefault(
                "Strict-Transport-Security",
                "max-age=31536000; includeSubDomains",
            )
        if request.url.path.startswith(("/api/", "/mcp")):
            response.headers.setdefault("Cache-Control", "no-store")

        _http_logger.info(
            "HTTP request completed",
            extra={
                "method": request.method,
                "path": request.url.path,
                "status_code": response.status_code,
                "duration_ms": round(duration * 1000, 2),
            },
        )
        request_id_ctx.reset(token)
        return response
