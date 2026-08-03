from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path

from app.observability import JSONLogFormatter, SensitiveDataFilter


BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_LOG_DIR = BASE_DIR / "logs"


class QueueLogHandler(logging.Handler):
    def __init__(self, log_queue: asyncio.Queue[str]):
        super().__init__()
        self.log_queue = log_queue

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self.log_queue.put_nowait(self.format(record))
        except (RuntimeError, asyncio.QueueFull):
            pass
        except Exception:
            self.handleError(record)


global_log_queue: asyncio.Queue[str] = asyncio.Queue(maxsize=1000)
_shared_handlers: list[logging.Handler] | None = None


def _get_shared_handlers(target_dir: Path) -> list[logging.Handler]:
    global _shared_handlers
    if _shared_handlers is not None:
        return _shared_handlers
    formatter = JSONLogFormatter()
    redactor = SensitiveDataFilter()
    console = logging.StreamHandler()
    console.setFormatter(formatter)
    console.addFilter(redactor)
    queue = QueueLogHandler(global_log_queue)
    queue.setFormatter(formatter)
    queue.addFilter(redactor)
    handlers: list[logging.Handler] = [console, queue]
    if os.getenv("LOG_TO_FILE", "").casefold() in {"1", "true", "yes"}:
        target_dir.mkdir(parents=True, exist_ok=True)
        file_handler = logging.FileHandler(target_dir / "sd_video.jsonl", encoding="utf-8")
        file_handler.setFormatter(formatter)
        file_handler.addFilter(redactor)
        handlers.append(file_handler)
    _shared_handlers = handlers
    return handlers


def get_logger(name: str = "daily_logger", log_dir: str | None = None) -> logging.Logger:
    logger = logging.getLogger(name)
    if logger.handlers:
        return logger
    logger.setLevel(os.getenv("LOG_LEVEL", "INFO").upper())
    target_dir = Path(log_dir) if log_dir else DEFAULT_LOG_DIR
    for handler in _get_shared_handlers(target_dir):
        logger.addHandler(handler)
    logger.propagate = False
    return logger


class DailyLogger:
    def __init__(self, log_directory: str = "logs", logger_name: str = "daily_logger"):
        self.log_directory = str(DEFAULT_LOG_DIR) if log_directory == "logs" else log_directory
        self.logger_name = logger_name
        self.logger = get_logger(logger_name, self.log_directory)
        self.log_queue = global_log_queue

    def get_logger(self) -> logging.Logger:
        return self.logger

    def get_log_queue(self) -> asyncio.Queue[str]:
        return self.log_queue


daily_logger = DailyLogger()
logger = daily_logger.get_logger()
log_queue = daily_logger.get_log_queue()
