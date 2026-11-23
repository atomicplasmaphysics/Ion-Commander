from time import sleep
from random import random
from socket import socket


from serial import Serial


from Config.GlobalConf import GlobalConf


class VirtualSerial(Serial):
    """Virtual implementation of Serial with no functionality"""

    def __init__(self):
        sleep(1)
        super().__init__()

    def write(self, data: bytes):
        """Logs the data"""

        GlobalConf.logger.debug(f'Virtual Serial: Writing: {data}')
        sleep(0.5)

    def read(self, size: int = 1) -> bytes:
        """Returns a random number"""

        GlobalConf.logger.debug('Virtual Serial: Reading')
        sleep(0.5)
        return str(int(random() * 100)).encode('utf-8')

    def readline(self, size: int = -1) -> bytes:
        """Returns a random number"""

        GlobalConf.logger.debug('Virtual Serial: Reading line')
        sleep(0.5)
        return str(int(random() * 100)).encode('utf-8')

    def close(self):
        """Logs the closing"""

        GlobalConf.logger.debug('Virtual Serial: Closing')
        sleep(0.5)


class VirtualSocket(socket):
    """Virtual implementation of serial with no functionality"""

    def __init__(self):
        sleep(1)
        super().__init__()

    def send(self, data: bytes, flags: int = ...) -> int:
        """Logs the data"""

        GlobalConf.logger.debug(f'Virtual Socket: Writing: {data}')
        sleep(0.5)
        return 1

    def recv(self, bufsize: int, flags: int = ...) -> bytes:
        """Returns a random number"""

        GlobalConf.logger.debug('Virtual Socket: Reading')
        sleep(0.5)
        return str(int(random() * 100)).encode('utf-8')

    def close(self):
        """Logs the closing"""

        GlobalConf.logger.debug('Virtual Socket: Closing')
        sleep(0.5)
