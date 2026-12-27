"""Sanitized application logging."""
import logging
import re
from app.core.config import settings

_SENSITIVE_RE = re.compile(
    r"(Bearer\s+[A-Za-z0-9\-_\.=]+|"
    r"(?:password|token|confirmation_id|api_key|authorization|secret)\s*[:=]\s*['\"]?[^\s,'\"\}]+)",
    re.IGNORECASE,
)


class RedactingFilter(logging.Filter):
    """Redact credentials, tokens, and confirmation IDs from log records."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = _SENSITIVE_RE.sub("[REDACTED]", record.msg)
        if record.args:
            if isinstance(record.args, dict):
                record.args = {
                    k: "[REDACTED]"
                    if any(s in str(k).lower() for s in ("password", "token", "secret", "auth", "key", "confirmation"))
                    else v
                    for k, v in record.args.items()
                }
            elif isinstance(record.args, tuple):
                record.args = tuple(
                    _SENSITIVE_RE.sub("[REDACTED]", a) if isinstance(a, str) else a
                    for a in record.args
                )
        return True


def get_logger(name: str = "twiggy") -> logging.Logger:
    logger = logging.getLogger(name)
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s [%(name)s] %(message)s")
        )
        handler.addFilter(RedactingFilter())
        logger.addHandler(handler)
    logger.setLevel(getattr(logging, settings.log_level, logging.INFO))
    return logger


logger = get_logger()
