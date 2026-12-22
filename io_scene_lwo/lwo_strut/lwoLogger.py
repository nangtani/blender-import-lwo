import logging
import sys


def LWOLogger(type, loglevel=logging.INFO) -> logging.Logger:
    """Return the logger with this name, that prints to stdout."""
    logger = logging.getLogger(type)
    logger.setLevel(loglevel)

    stdout_handler = logging.StreamHandler(sys.stdout)
    stdout_handler.setLevel(loglevel)
    formatter = logging.Formatter("%(levelname)7s: %(name)5s - %(message)s")
    stdout_handler.setFormatter(formatter)

    handler_present = False
    for handler in logger.handlers:
        if isinstance(handler, logging.StreamHandler):
            handler_present = True

    if not handler_present:
        logger.addHandler(stdout_handler)
    return logger
