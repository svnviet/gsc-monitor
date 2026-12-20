"""Ship a script run's logs and one trace to the telemetry hub over OTLP/HTTP.

Configured only by the standard OTEL_* variables in `.env` (gitignored; the hub
token lives there, never in code):

    OTEL_SERVICE_NAME, OTEL_RESOURCE_ATTRIBUTES, OTEL_EXPORTER_OTLP_ENDPOINT,
    OTEL_EXPORTER_OTLP_HEADERS (Authorization=Bearer%20<token>)

Each run is one root span; every log record emitted inside it carries that
span's trace_id/span_id. Best-effort: with OTEL_EXPORTER_OTLP_ENDPOINT unset,
OpenTelemetry missing, or the hub down, the script runs exactly as before
(exports are batched with a 5 s timeout and never raise).
"""

from __future__ import annotations

import logging
import os
from contextlib import contextmanager
from pathlib import Path

EXPORT_TIMEOUT_S = 5


def _load_env(path: Path = Path(__file__).with_name(".env")) -> None:
    """Minimal .env reader (no python-dotenv here); never overrides real env vars."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip())


class _OtlpHandler(logging.Handler):
    """stdlib logging -> OTLP log records (the SDK dropped its LoggingHandler in 1.46).

    Records carry the active span's context, so each line links to the run's trace.
    """

    def __init__(self, provider) -> None:
        super().__init__(logging.INFO)
        self._provider = provider

    def emit(self, record: logging.LogRecord) -> None:
        try:
            from opentelemetry import context
            from opentelemetry.logs import LogRecord, SeverityNumber

            severity = (
                SeverityNumber.ERROR if record.levelno >= logging.ERROR
                else SeverityNumber.WARN if record.levelno >= logging.WARNING
                else SeverityNumber.INFO
            )
            attributes = {"logger": record.name}
            if record.exc_info and record.exc_info[0] is not None:
                attributes["exception.type"] = record.exc_info[0].__name__
                attributes["exception.stacktrace"] = logging.Formatter().formatException(record.exc_info)
            self._provider.get_logger(record.name).emit(
                LogRecord(
                    timestamp=int(record.created * 1e9),
                    context=context.get_current(),
                    severity_text=record.levelname,
                    severity_number=severity,
                    body=record.getMessage(),
                    attributes=attributes,
                )
            )
        except Exception:  # telemetry must never break the script, and must not log from here
            pass


@contextmanager
def run(span_name: str):
    """Wrap one script run: a root span plus OTLP export of root-logger records."""
    _load_env()
    endpoint = os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT", "").rstrip("/")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    if not endpoint:
        yield
        return
    try:
        from opentelemetry.exporter.otlp.proto.http.log_exporter import OTLPLogExporter
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.sdk.logs import LoggerProvider
        from opentelemetry.sdk.logs.export import BatchLogRecordProcessor
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor
        from opentelemetry.trace import Status, StatusCode

        # Resource.create() merges OTEL_SERVICE_NAME / OTEL_RESOURCE_ATTRIBUTES:
        # only service.name, service.instance.id and deployment.environment, which the
        # hub turns into its labels. The exporters read OTEL_EXPORTER_OTLP_HEADERS.
        resource = Resource.create({})
        tracer_provider = TracerProvider(resource=resource)
        tracer_provider.add_span_processor(
            BatchSpanProcessor(OTLPSpanExporter(endpoint=f"{endpoint}/v1/traces", timeout=EXPORT_TIMEOUT_S))
        )
        logger_provider = LoggerProvider(resource=resource)
        logger_provider.add_log_record_processor(
            BatchLogRecordProcessor(OTLPLogExporter(endpoint=f"{endpoint}/v1/logs", timeout=EXPORT_TIMEOUT_S))
        )
        handler = _OtlpHandler(logger_provider)
    except Exception as exc:  # OpenTelemetry missing or misconfigured: run without telemetry
        print(f"[telemetry] disabled: {type(exc).__name__}: {exc}")
        yield
        return

    # The export path's own loggers would feed back into the exporter.
    for noisy in ("opentelemetry", "urllib3", "googleapiclient", "google"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    root.addHandler(handler)
    tracer = tracer_provider.get_tracer("gsc-monitor")
    try:
        with tracer.start_as_current_span(span_name, record_exception=False) as span:
            try:
                yield
            except SystemExit as exc:
                if exc.code not in (0, None):
                    span.set_status(Status(StatusCode.ERROR, f"exit {exc.code}"))
                raise
            except BaseException as exc:
                span.set_status(Status(StatusCode.ERROR, type(exc).__name__))
                logging.getLogger(span_name).exception("run failed")
                raise
    finally:
        root.removeHandler(handler)
        for provider in (tracer_provider, logger_provider):
            try:
                provider.shutdown()  # flushes what is still queued; bounded by the export timeout
            except Exception:
                pass
