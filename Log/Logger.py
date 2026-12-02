import faulthandler
import logging
import re
import logging.config
import logging.handlers
import sys
import threading
from contextlib import contextmanager
from datetime import datetime
from time import monotonic
from types import TracebackType
from typing import Iterator, TextIO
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


# file of faulthandler (must stay open while the program runs)
crash_file: TextIO | None = None
# last time an uncaught exception was logged and how often it came since then {(type, file, line): (time, count)}
exception_times: dict[tuple[str, str, int], tuple[float, int]] = {}
# the same uncaught exception is logged at most once in this time [in s]
EXCEPTION_LOG_INTERVAL = 10


def logUncaughtException(exception_type: type[BaseException], exception: BaseException, trace: TracebackType | None, thread: str = ''):
    """
    Logs an uncaught exception (e.g. in a Qt slot, they are only printed otherwise). The same exception (type and place)
    is logged at most once every EXCEPTION_LOG_INTERVAL seconds with the number of repetitions, so it cannot flood the
    console and the log
    """

    frame = trace
    while frame is not None and frame.tb_next is not None:
        frame = frame.tb_next
    key = (exception_type.__name__, frame.tb_frame.f_code.co_filename if frame else '', frame.tb_lineno if frame else 0)
    now = monotonic()
    last, count = exception_times.get(key, (0., 0))
    if now - last < EXCEPTION_LOG_INTERVAL:
        exception_times[key] = (last, count + 1)
        return
    exception_times[key] = (now, 0)
    repeated = f' (came {count} more times in the last {now - last:.0f} s)' if count else ''
    where = f' in thread {thread}' if thread else ''
    GlobalConf.logger.error(f'Uncaught exception{where}{repeated}: {exception_type.__name__}: {exception}', exc_info=(exception_type, exception, trace))


# last time a Qt message was logged and how often it came since then {text: (time, count)}
qt_message_times: dict[str, tuple[float, int]] = {}


def logQtMessage(message_type: object, context: object, message: str):
    """
    Logs a message of Qt (e.g. "Could not parse stylesheet"). Without a console Qt writes them only to the debugger
    output of Windows (not visible in PyCharm). The same message is logged at most once every EXCEPTION_LOG_INTERVAL s
    """

    from PyQt6.QtCore import QtMsgType

    # the same message for other objects (only the address differs) counts as the same
    key = re.sub(r'0x[0-9a-fA-F]+', '0x...', message)
    now = monotonic()
    last, count = qt_message_times.get(key, (0., 0))
    if now - last < EXCEPTION_LOG_INTERVAL:
        qt_message_times[key] = (last, count + 1)
        return
    qt_message_times[key] = (now, 0)
    repeated = f' (came {count} more times in the last {now - last:.0f} s)' if count else ''
    levels = {
        QtMsgType.QtDebugMsg: logging.DEBUG,
        QtMsgType.QtInfoMsg: logging.INFO,
        QtMsgType.QtWarningMsg: logging.WARNING,
        QtMsgType.QtCriticalMsg: logging.ERROR,
        QtMsgType.QtFatalMsg: logging.CRITICAL
    }
    GlobalConf.logger.log(levels.get(message_type, logging.WARNING), f'Qt: {message}{repeated}')


def setupCrashLogging():
    """
    Uncaught exceptions and the messages of Qt are logged (limited), a crash of native code (e.g. access violation
    0xC0000005) writes the stacks of all threads into crash.log of the log folder (faulthandler)
    """

    global crash_file

    sys.excepthook = logUncaughtException
    # messages of Qt (warnings of style sheets, layouts, ...) in the log
    from PyQt6.QtCore import qInstallMessageHandler
    qInstallMessageHandler(logQtMessage)
    threading.excepthook = lambda hook: logUncaughtException(hook.exc_type, hook.exc_value, hook.exc_traceback, hook.thread.name if hook.thread else '')

    path = Path(__file__).parents[1] / DefaultParams.logging_folder / DefaultParams.logging_log_folder / 'crash.log'
    crash_file = open(path, 'a', encoding='utf-8')
    crash_file.write(f'\n===== {datetime.now():%Y-%m-%d %H:%M:%S} start of {GlobalConf.title} {GlobalConf.version} =====\n')
    crash_file.flush()
    faulthandler.enable(file=crash_file, all_threads=True)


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
