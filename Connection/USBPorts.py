from dataclasses import dataclass

import serial.tools.list_ports as list_ports
from serial import Serial, SerialException
from time import sleep, monotonic


from Config.GlobalConf import GlobalConf

from Connection.VirtualDevice import VirtualSerial

# DIAGNOSTICS (Preferences > diagnostics): echo errors, see Utility/Diagnostics.py
from Utility.Diagnostics import Diagnostics


def getComports(not_available_entry: bool = False) -> list[tuple[str, str, str]]:
    """
    Returns list of comports as tuple of (port, description, hardware id)

    :parm not_available_entry: add a not-available entry if there are no comports available
    """

    comports = [(port, description, hardware_id) for port, description, hardware_id in sorted(list_ports.comports())]
    if not comports and not_available_entry:
        comports = [('None', 'There is no comport available', '')]

    return comports


@dataclass(frozen=True)
class USBAdapter:
    """
    USB serial adapter of a device. The chip type (USB id, e.g. FTDI 0403:6001) is the same for different devices, the
    serial number is unique for every adapter. An adapter without serial number (e.g. Prolific) is found by its USB id if
    it is the only adapter of this type. Windows may give an adapter another comport (e.g. in another USB socket)

    :param serial_number: serial number of the adapter ('': none)
    :param vid: USB vendor id (only used without serial number)
    :param pid: USB product id (only used without serial number)
    """

    serial_number: str = ''
    vid: int = 0
    pid: int = 0

    def comport(self) -> str:
        """Comport of the adapter ('' if it is not connected or not unique)"""

        ports = list_ports.comports()
        if self.serial_number:
            return next((port.device for port in ports if port.serial_number == self.serial_number), '')
        if self.vid:
            matches = [port.device for port in ports if port.vid == self.vid and port.pid == self.pid]
            return matches[0] if len(matches) == 1 else ''
        return ''

    def matches(self, comport: str) -> bool:
        """True if the comport is this adapter (checked without opening the port)"""

        port = next((port for port in list_ports.comports() if port.device.lower() == comport.lower()), None)
        if port is None:
            return False
        if self.serial_number:
            return port.serial_number == self.serial_number
        return bool(self.vid) and port.vid == self.vid and port.pid == self.pid

    def wrongPort(self, comport: str) -> str:
        """
        Reason why the comport is not the port of this adapter ('' if it is)

        :param comport: comport to check
        """

        if self.matches(comport):
            return ''
        adapter_port = self.comport()
        where = f'it is on "{adapter_port}"' if adapter_port else 'it is not connected (or another adapter is used: change it in the code)'
        return f'"{comport}" is not the USB adapter of the device ({self.text()}), {where}'

    def text(self) -> str:
        """Serial number or USB id of the adapter for tooltips"""
        return f'serial number {self.serial_number}' if self.serial_number else f'USB id {self.vid:04X}:{self.pid:04X}'

    def automaticComport(self, comport: str, device: str) -> str:
        """
        Comport for an automatic connect (start, reconnect): the comport of the adapter, the given one if the adapter is
        not found. The serial number is checked without opening a port (no commands to a wrong device)

        :param comport: last comport of the device
        :param device: name of the device for the log
        """

        adapter_port = self.comport()
        if not adapter_port:
            return comport
        if adapter_port.lower() != comport.lower():
            GlobalConf.logger.info(f'{device}: the USB adapter ({self.text()}) is on "{adapter_port}" now (was "{comport}")')
        return adapter_port


def findComport(serial_number: str) -> str:
    """
    Comport of the USB serial adapter with this serial number ('' if it is not connected)

    :param serial_number: serial number of the adapter
    """
    return USBAdapter(serial_number).comport()


def printComports():
    """Prints all available com ports"""

    ports = getComports()

    print('List of COM Ports:')
    if not ports:
        print('  NO COM PORTS AVAILABLE')
        return

    print('  PORT: DESCRIPTION [HARDWARE ID]')
    for port, description, hardware_id in ports:
        print(f'  {port}: {description} [{hardware_id}]')


class COMConnection:
    """
    Context manager for Serial connection

    :param comport: COM Port
    :param timeout: Timeout [in s]
    :param encoding: Encoding
    :param baudrate: Baudrate [in Bd/s]
    :param echo: If device has echo. Will be checked
    :param cleaning: If output cache should be cleared when entering and exiting
    :param tx_term: transmission terminator characters (e.g.: '\r', '\n', '\r\n')
    :param auto_tx_term: If automatic the tx_term characters will be automatically inserted
    :param init_sleep: time for waiting on connection
    :param debug: If debug is enabled
    """

    def __init__(
        self,
        comport: str,
        timeout: float = 0.05,
        encoding: str = 'utf-8',
        baudrate: int = 9600,
        echo: bool = True,
        cleaning: bool = True,
        tx_term: str = '\r\n',
        auto_tx_term: bool = True,
        init_sleep: int = 0,
        debug: bool = False
    ):
        self.comport = comport
        self.timeout = timeout
        self.encoding = encoding
        self.baudrate = baudrate
        self.echo = echo
        self.cleaning = cleaning
        self.tx_term = tx_term
        self.auto_tx_term = auto_tx_term
        self.init_sleep = init_sleep
        self.debug = debug

        self.serial: Serial | None = None

    def __enter__(self) -> 'COMConnection':
        """Enter serial connection and clean possible outputs"""
        return self.open()

    def open(self) -> 'COMConnection':
        """Opens the connection"""
        if self.serial is None:
            if self.comport != 'virtual':
                self.serial = Serial(self.comport, baudrate=self.baudrate, timeout=self.timeout)
            else:
                self.serial = VirtualSerial()

        sleep(self.init_sleep)

        self.clean()
        return self

    def __exit__(self, exception_type: type | None, exception_value: Exception | None, exception_traceback: object):
        """Clean possible outputs and close connection"""
        self.close()

    def close(self):
        """Closes the connection (also if cleaning fails, e.g. a lost or wrong port)"""
        if self.serial is None:
            return
        try:
            self.clean()
        except (SerialException, OSError) as error:
            GlobalConf.logger.debug(f'Cleaning port "{self.comport}" before closing failed: {error}')
        self.serial.close()
        self.serial = None

    # clean: the input is dropped until the device was quiet for <clean_quiet_time> s (at most <clean_maximum_time> s)
    clean_quiet_time = 0.15
    clean_maximum_time = 1.

    def clean(self):
        """
        Clean connection: waits until the device stopped sending and drops the input. A device that answers later than
        the timeout sends the rest of its answer after a pause, reading only until the first empty line (one timeout)
        left it in the input: every following command got the answer of the previous one (echo errors in a row).
        """

        if not self.cleaning:
            return

        if self.serial is None:
            raise ConnectionError('Connection has not been established')

        if not hasattr(self.serial, 'reset_input_buffer'):
            # virtual serial
            while self.serial.readline():
                pass
            return

        end = monotonic() + self.clean_maximum_time
        while True:
            self.serial.reset_input_buffer()
            sleep(self.clean_quiet_time)
            if not self.serial.in_waiting or monotonic() > end:
                break
        self.serial.reset_input_buffer()

    def write(self, cmd: str):
        """
        Write command string to connection

        :param cmd: instruction command
        """

        if self.serial is None:
            raise ConnectionError('Connection has not been established')

        if self.auto_tx_term and not cmd.endswith(self.tx_term):
            cmd += self.tx_term

        cmd_encode = cmd.encode(self.encoding)
        # DIAGNOSTICS (Preferences > diagnostics): start of the command
        write_time = monotonic()
        self.writeBytes(cmd_encode)

        # if echo is not on
        if not self.echo:
            return

        # if echo is on
        echo_cmd = self.readline()
        if echo_cmd != cmd:
            # DIAGNOSTICS (Preferences > diagnostics): timing of the echo error and the bytes that were already waiting
            Diagnostics.echoError(self.serial, self.comport, cmd, echo_cmd, monotonic() - write_time)
            self.clean()
            raise ConnectionError(f'Sent command does not match echo command: {cmd!r} was sent and {echo_cmd!r} was received on port "{self.comport}"')

    def writeBytes(self, cmd: bytes):
        """
        Writes command in bytes to connection

        :param cmd: instruction command
        """

        self.serial.write(cmd)
        if self.debug:
            GlobalConf.logger.debug(f'Command {cmd} was written to port "{self.comport}"')

    def readline(self) -> str:
        """Reads output line"""

        if self.serial is None:
            raise ConnectionError('Connection has not been established')

        return self.serial.readline().decode(self.encoding)

    def read(self, count: int = 1024) -> str:
        """
        Read defined length of output bytes

        :param count: bytes to read
        """

        if self.serial is None:
            raise ConnectionError('Connection has not been established')

        return self.serial.read(count).decode(self.encoding)


def main():
    """Lists the comports"""

    for comport in getComports():
        print(comport)

    with COMConnection('virtual', echo=False, cleaning=False) as com:
        com.write('*IDN?')
        print(com.readline())


if __name__ == '__main__':
    main()
