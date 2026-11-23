import logging
import logging.config
import logging.handlers
from contextlib import contextmanager
from typing import Iterator
import json
from pathlib import Path
from os import makedirs


from Config.GlobalConf import GlobalConf, DefaultParams


class CustomFormatter(logging.Formatter):
    """
    Formats the logging output and also applies colors
    """

    blue = '\x1b[34;20m'
    yellow = '\x1b[33;20m'
    green = '\x1b[32;20m'
    red = '\x1b[31;20m'
    bold_red = '\x1b[31;1m'
    reset = '\x1b[0m'
    format = '%(asctime)s - %(levelname)-8s - %(message)s (%(filename)s:%(lineno)d)'

    FORMATS = {
        logging.DEBUG: blue + format + reset,
        logging.INFO: green + format + reset,
        logging.WARNING: yellow + format + reset,
        logging.ERROR: red + format + reset,
        logging.CRITICAL: bold_red + format + reset
    }

    def format(self, record: logging.LogRecord) -> str:
        """Returns formatted record"""

        log_fmt = self.FORMATS.get(record.levelno)
        formatter = logging.Formatter(log_fmt)
        return formatter.format(record)


def setupLogging(level: int = logging.WARNING):
    """
    Set up logging

    :param level: logging level
    """

    root_path = Path(__file__).parents[1]

    makedirs(root_path / DefaultParams.logging_folder / DefaultParams.logging_log_folder, exist_ok=True)

    with open(root_path / DefaultParams.logging_folder / DefaultParams.logging_json_file, 'r', encoding='utf-8') as log_file:
        config = json.load(log_file)
    config['handlers']['console']['level'] = logging.getLevelName(level)
    config['handlers']['file']['filename'] = str(root_path / DefaultParams.logging_folder / DefaultParams.logging_log_folder / f'{GlobalConf.title.replace(" ", "_")}.log')
    logging.config.dictConfig(config)


@contextmanager
def matplotlibLogLevel(level: int) -> Iterator[None]:
    """
    Contextmanager for matplotlib log levels

    :param level: logging level
    """

    logger = logging.getLogger('matplotlib')
    previous_level = logger.getEffectiveLevel()
    logger.setLevel(level)
    try:
        yield
    finally:
        logger.setLevel(previous_level)


def main():
    """
    Simple routine to generate some generic log messages of different levels
    """

    setupLogging(logging.DEBUG)
    logger = logging.getLogger(GlobalConf.title)

    logger.debug('debug message')
    logger.info('info message')
    logger.warning('warning message')
    logger.error('error message')
    logger.critical('critical message')

    try:
        1/0
    except ZeroDivisionError:
        logger.exception('exception message')


if __name__ == '__main__':
    main()
