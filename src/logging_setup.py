import logging
from pathlib import Path


DEFAULT_LOG_PATH = Path(__file__).resolve().parent.parent / "logs" / "taskmaster.log"
LOG_FORMAT = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"


def configure_logging(log_path: str | Path = DEFAULT_LOG_PATH,
                      level: int = logging.INFO) -> logging.FileHandler:
    log_path = Path(log_path)
    parent_dir = log_path.parent
    parent_dir.mkdir(mode=0o777, parents=True, exist_ok=True)

    formatter = logging.Formatter(fmt=LOG_FORMAT, datefmt=DATE_FORMAT)

    handler = logging.FileHandler(log_path, mode="a", encoding="utf-8", delay=False)
    handler.setFormatter(formatter)
    handler.setLevel(level)

    logger = logging.getLogger()
    logger.setLevel(level)
    logger.addHandler(handler)
    return handler


def close_logging(handler: logging.FileHandler, previous_level: int) -> None:
    logger = logging.getLogger()
    logger.removeHandler(handler)
    handler.close()
    logger.setLevel(previous_level)