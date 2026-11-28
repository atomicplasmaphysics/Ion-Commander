from threading import Thread, Lock
from socket import socket, AF_INET, SOCK_STREAM, SHUT_RDWR
from ast import parse, Module, Expr, Call, Name, literal_eval
from time import time, sleep
from dataclasses import dataclass, field
from enum import Enum
from hashlib import pbkdf2_hmac
from hmac import compare_digest
from os import urandom
import re


from PyQt6.QtCore import QObject, pyqtSignal


from Config.GlobalConf import GlobalConf, DefaultParams

from Socket.ScriptServer import ScriptServer

from Utility.AutoReconnect import EventLog

from Connection.Threaded import (
    ThreadedISEGConnection, ThreadedThyracontConnection, ThreadedTPG300Connection, ThreadedMixedPressureConnection,
    ThreadedMonacoConnection, ThreadedTLPMxConnection, ThreadedCameraConnection, ThreadedCoboldConnection,
    ThreadedKeithleyConnection, ThreadedAdjustableDelayStage, ThreadedDummyConnection, ThreadedConnection
)
from Connection.ISEG import ISEGConnection
from Connection.Thyracont import ThyracontConnection
from Connection.TPG300 import TPG300Connection
from Connection.MixedPressure import MixedPressureConnection
from Connection.Monaco import MonacoConnection
from Connection.TLPMx import TLPMxConnection
from Connection.Camera import CameraConnection
from Connection.Cobold import CoboldConnection
from Connection.KeithleyPAmeter import KeithleyPAmeterConnection
from Connection.AdjustableDelayStage import AdjustableDelayStage


# functions that must not be called via the CommandServer: they open/close the connection of the GUI or read/write
# directly (the answer would be missing for the GUI)
FORBIDDEN_FUNCTIONS = {'open', 'close', 'clean', 'read', 'readline', 'readBytes', 'readInit', 'parseRead', 'write', 'writeBytes', 'query'}
# functions that only read: get..., is..., has..., read..., measure..., identification... and ...Get (laser)
READ_FUNCTION_PATTERN = re.compile(r'^(?:get|is|has|read|measure|identification)(?![a-z])|Get$')
# reading functions that are not allowed with read-only access (raw access to the connection of the GUI)
READ_ONLY_EXCLUDED = {'readRaw', 'queryRaw'}


def parseFunctionCall(func_str: str) -> tuple[str, list, dict]:
    """
    Parses a function call - provided as string

    Raises ValueError for invalid function calls or malformed arguments
    Raises NameError is function has no name

    :param func_str: function call as string
    :returns: tuple of [
        name: name of function to be called
        args: list of called arguments
        kwargs: dictionary of called keyword arguments
    ]
    """

    tree = parse(func_str)

    if not isinstance(tree, Module) or not tree.body or not isinstance(tree.body[0], Expr):
        raise ValueError('Invalid function call string')

    node = tree.body[0].value

    if not isinstance(node, Call):
        raise ValueError('The provided string is not a function call')

    if not isinstance(node.func, Name):
        raise NameError('Function does not have a name')

    func_name = node.func.id
    args = [literal_eval(arg) for arg in node.args]
    kwargs = {kw.arg: literal_eval(kw.value) for kw in node.keywords}

    return func_name, args, kwargs


class DeviceWrapper:
    """
    Simple wrapper for device connection

    :param threaded_connection: <ThreadedConnection> object
    """

    # class of the device connection: its functions can be called by scripts (autocomplete of the script editor)
    connection_class: type | None = None

    def __init__(self, threaded_connection: ThreadedConnection | None = None):
        if threaded_connection is None:
            threaded_connection = ThreadedDummyConnection()

        self.threaded_connection = threaded_connection


class DeviceISEGWrapper(DeviceWrapper):
    """
    Simple wrapper for <ThreadedISEGConnection>

    :param threaded_connection: ThreadedISEGConnection
    """

    connection_class = ISEGConnection

    def __init__(self, threaded_connection: ThreadedISEGConnection | ThreadedDummyConnection = None):
        super().__init__(threaded_connection)


class DeviceThyracontWrapper(DeviceWrapper):
    """
    Simple wrapper for <ThreadedThyracontConnection>

    :param threaded_connection: ThreadedThyracontConnection
    """

    connection_class = ThyracontConnection

    def __init__(self, threaded_connection: ThreadedThyracontConnection | ThreadedDummyConnection = None):
        super().__init__(threaded_connection)


class DeviceTPG300Wrapper(DeviceWrapper):
    """
    Simple wrapper for <ThreadedTPG300Connection>

    :param threaded_connection: ThreadedTPG300Connection
    """

    connection_class = TPG300Connection

    def __init__(self, threaded_connection: ThreadedTPG300Connection | ThreadedDummyConnection = None):
        super().__init__(threaded_connection)


class DeviceMixedPressureWrapper(DeviceWrapper):
    """
    Simple wrapper for <ThreadedMixedPressureConnection>

    :param threaded_connection: ThreadedMixedPressureConnection
    """

    connection_class = MixedPressureConnection

    def __init__(self, threaded_connection: ThreadedMixedPressureConnection | ThreadedDummyConnection = None):
        super().__init__(threaded_connection)


class DeviceMonacoWrapper(DeviceWrapper):
    """
    Simple wrapper for <ThreadedMonacoConnection>

    :param threaded_connection: ThreadedMonacoConnection
    """

    connection_class = MonacoConnection

    def __init__(self, threaded_connection: ThreadedMonacoConnection | ThreadedDummyConnection = None):
        super().__init__(threaded_connection)


class DeviceTLPMxWrapper(DeviceWrapper):
    """
    Simple wrapper for <ThreadedTLPMxConnection>

    :param threaded_connection: ThreadedTLPMxConnection
    """

    connection_class = TLPMxConnection

    def __init__(self, threaded_connection: ThreadedTLPMxConnection | ThreadedDummyConnection = None):
        super().__init__(threaded_connection)


class DeviceCameraWrapper(DeviceWrapper):
    """
    Simple wrapper for <ThreadedCameraConnection>

    :param threaded_connection: ThreadedCameraConnection
    """

    connection_class = CameraConnection

    def __init__(self, threaded_connection: ThreadedCameraConnection | ThreadedDummyConnection = None):
        super().__init__(threaded_connection)


class DeviceCoboldWrapper(DeviceWrapper):
    """
    Simple wrapper for <ThreadedCoboldConnection>

    :param threaded_connection: ThreadedCoboldConnection
    """

    connection_class = CoboldConnection

    def __init__(self, threaded_connection: ThreadedCoboldConnection | ThreadedDummyConnection = None):
        super().__init__(threaded_connection)


class DeviceKeithleyWrapper(DeviceWrapper):
    """
    Simple wrapper for <ThreadedKeithleyConnection>

    :param threaded_connection: ThreadedKeithleyConnection
    """

    connection_class = KeithleyPAmeterConnection

    def __init__(self, threaded_connection: ThreadedKeithleyConnection | ThreadedDummyConnection = None):
        super().__init__(threaded_connection)


class DeviceDelayStageWrapper(DeviceWrapper):
    """
    Simple wrapper for <ThreadedAdjustableDelayStage>

    :param threaded_connection: ThreadedAdjustableDelayStage
    """

    connection_class = AdjustableDelayStage

    def __init__(self, threaded_connection: ThreadedAdjustableDelayStage | ThreadedDummyConnection = None):
        super().__init__(threaded_connection)


class AccessMode(Enum):
    """Access of external clients to the devices (the scripts of the Scripts tab always have full access)"""

    FULL = 'Full access'
    READ_ONLY = 'Read only'
    PASSWORD = 'Password'


def isReadFunction(name: str) -> bool:
    """True if a function only reads (get..., read..., measure..., is..., ...Get of the laser): allowed with read-only access"""
    return name not in FORBIDDEN_FUNCTIONS and name not in READ_ONLY_EXCLUDED and READ_FUNCTION_PATTERN.search(name) is not None


def hashPassword(password: str, salt: bytes | None = None) -> str:
    """
    Returns "salt:hash" (hex, PBKDF2-SHA256) of a password, stored instead of the password

    :param password: password
    :param salt: salt (None: a new random salt)
    """

    if salt is None:
        salt = urandom(16)
    digest = pbkdf2_hmac('sha256', password.encode('utf-8'), salt, 100000)
    return f'{salt.hex()}:{digest.hex()}'


def checkPassword(password: str, stored: str) -> bool:
    """True if the password belongs to the stored "salt:hash" of <hashPassword>"""

    try:
        salt = bytes.fromhex(stored.split(':')[0])
    except ValueError:
        return False
    return bool(stored) and compare_digest(hashPassword(password, salt), stored)


@dataclass
class ClientInfo:
    """
    A connected client of the <CommandServer>

    :param address: (host, port) of the client
    :param connection: socket of the connection
    :param script: connection of a script of the Scripts tab (always full access, not logged)
    :param connected: time() of the connect
    """

    address: tuple[str, int]
    connection: socket
    script: bool
    connected: float
    commands: int = 0
    last_command: str = ''
    last_time: float = 0.
    logged_in: bool = False
    # answers come from the thread of the client and from the GUI thread (device callbacks)
    send_lock: Lock = field(default_factory=Lock)

    @property
    def name(self) -> str:
        """Address as text "host:port\""""
        return f'{self.address[0]}:{self.address[1]}'


class CommandServer(QObject):
    """
    Server to accept incoming commands to GUI that will be forwarded to the connected devices. Commands and answers are
    single lines (terminated by "\\n"); a command without "\\n" is still taken as one command if nothing follows within
    <unterminated_timeout> (clients written before the framing)

    :param devices: dictionary of device_name and <DeviceWrapper>
    :param host: hostname or ip
    :param port: port that the server will run on
    :param encoding: used encoding
    :param max_connections: maximum number of simultaneous connections
    :param max_packet: maximum bytesize of one recv
    :param access: access of external clients
    :param password_hash: "salt:hash" of the password for <AccessMode.PASSWORD> (see <hashPassword>)
    :param debug: if debug messages should be displayed
    :param daemonic: sets the threads to daemonic
    """

    # (event type, message, value) of a client (connected, disconnected, login), emitted in the thread of the client and
    # logged in the GUI thread (the database is used there)
    client_event = pyqtSignal(str, str, float)
    # (client, direction '>' command or '<' answer, text, script) of every command and answer
    command_logged = pyqtSignal(str, str, str, bool)

    # seconds after which a command without "\n" is complete
    unterminated_timeout = 0.3
    # a command without "\n" that is longer is discarded
    max_command = 65536
    # seconds before the answer to a wrong password (slows down guessing)
    login_delay = 1.

    def __init__(
        self,
        devices: dict[str, DeviceWrapper],
        host: str = DefaultParams.cs_host,
        port: int = DefaultParams.cs_port,
        encoding: str = DefaultParams.cs_encoding,
        max_connections: int = DefaultParams.cs_max_connections,
        max_packet: int = 4096,
        access: AccessMode = AccessMode.FULL,
        password_hash: str = '',
        debug: bool = False,
        daemonic: bool = False
    ):
        super().__init__()

        self.devices = devices

        self.host = host
        self.port = port
        self.encoding = encoding
        self.max_connections = max_connections
        self.max_packet = max_packet
        self.access = access
        self.password_hash = password_hash

        self.debug = debug
        self.daemonic = daemonic

        self.server_socket: socket | None = None

        self.is_running = False
        self.last_error = ''
        # time() of the last start
        self.start_time = 0.

        # connected clients (accessed from several threads)
        self.clients_lock = Lock()
        self.clients: dict[tuple[str, int], ClientInfo] = {}

        self.client_event.connect(self.logClientEvent)

    def logClientEvent(self, event_type: str, message: str, value: float):
        """Logs a client event (connected, disconnected, login)"""
        EventLog.log('CommandServer', event_type, message, value)

    def clientCount(self) -> int:
        """Returns the number of connected clients"""

        with self.clients_lock:
            return len(self.clients)

    def clientList(self) -> list[ClientInfo]:
        """Returns the connected clients (sorted by the time of the connect)"""

        with self.clients_lock:
            return sorted(self.clients.values(), key=lambda client: client.connected)

    def clientAccess(self, client: ClientInfo) -> AccessMode:
        """Returns the access of a client: <AccessMode.FULL> or <AccessMode.READ_ONLY>"""

        if client.script or self.access == AccessMode.FULL:
            return AccessMode.FULL
        if self.access == AccessMode.PASSWORD and client.logged_in:
            return AccessMode.FULL
        return AccessMode.READ_ONLY

    def status(self) -> str:
        """Returns a short human readable status of the server"""

        if not self.is_running:
            if self.last_error:
                return f'CommandServer not running ({self.last_error})'
            return 'CommandServer not running'

        client_count = self.clientCount()
        access = '' if self.access == AccessMode.FULL else f' ({self.access.value.lower()})'
        return f'CommandServer on {self.host}:{self.port}, {client_count} client{"" if client_count == 1 else "s"}{access}'

    def startServer(self) -> bool:
        """Start the server and accept incoming connections in separate threads, returns True if it is running"""

        if self.is_running:
            return True

        try:
            server_socket = socket(AF_INET, SOCK_STREAM)
            self.server_socket = server_socket
            server_socket.bind((self.host, self.port))
            server_socket.listen(self.max_connections)
        except OSError as error:
            # e.g. port already in use by a second instance - the GUI must still work without the server
            self.last_error = f'port {self.port}: {error.strerror or error}'
            GlobalConf.logger.error(f'CommandServer could not be started on "{self.host}:{self.port}": {error}')
            if self.server_socket is not None:
                self.server_socket.close()
            self.server_socket = None
            return False

        self.last_error = ''
        self.is_running = True
        self.start_time = time()
        GlobalConf.logger.info(f'CommandServer started on "{self.host}:{self.port}" ({self.access.value.lower()})')

        Thread(
            target=self.acceptConnections,
            args=(server_socket,),
            daemon=self.daemonic
        ).start()
        return True

    def acceptConnections(self, server_socket: socket):
        """
        Accept multiple client connections

        :param server_socket: listening socket (after a restart the old thread ends with its closed socket)
        """

        while self.is_running and server_socket is self.server_socket:
            try:
                client_socket, client_address = server_socket.accept()

            except TimeoutError:
                continue

            except OSError as error:
                if self.is_running and server_socket is self.server_socket:
                    GlobalConf.logger.error(f'CommandServer stopped accepting connections: {error}')
                break

            if self.debug:
                GlobalConf.logger.debug(f'CommandServer received connection from {client_address}')

            Thread(
                target=self.handleClient,
                args=(client_socket, client_address),
                daemon=self.daemonic
            ).start()

    def handleClient(self, client_socket: socket, client_address: tuple[str, int]):
        """Handle client commands"""

        # the connection of a script of the Scripts tab is not logged (the Scripts tab logs the start and end of the script)
        try:
            local = client_address[0] in ('127.0.0.1', client_socket.getsockname()[0])
        except OSError:
            local = False
        script = local and client_address[1] in ScriptServer.client_ports
        client = ClientInfo(client_address, client_socket, script, time())

        with self.clients_lock:
            self.clients[client_address] = client
            client_count = len(self.clients)

        if not script:
            self.client_event.emit('client_connected', f'Client {client.name} connected ({client_count} connected)', client_count)

        try:
            self._handleClient(client)
        finally:
            with self.clients_lock:
                self.clients.pop(client_address, None)
            if not script:
                commands = client.commands
                self.client_event.emit(
                    'client_disconnected',
                    f'Client {client.name} disconnected after {time() - client.connected:.1f} s and {commands} command{"" if commands == 1 else "s"}',
                    commands
                )

    def _handleClient(self, client: ClientInfo):
        """Handle client commands (loop until the client disconnects): one command per line"""

        buffer = b''
        with client.connection:
            while self.is_running:
                try:
                    # a command without "\n" is complete if nothing follows (clients written before the framing)
                    client.connection.settimeout(self.unterminated_timeout if buffer else None)
                    try:
                        data = client.connection.recv(self.max_packet)
                    except TimeoutError:
                        data = None
                    if data == b'':
                        break

                    if data is None:
                        lines, buffer = [buffer], b''
                    else:
                        buffer += data
                        *lines, buffer = buffer.split(b'\n')
                    if len(buffer) > self.max_command:
                        buffer = b''
                        self.answerCmd(f'Command longer than {self.max_command} bytes without line end, discarded', client, state=3)

                    for line in lines:
                        command = line.decode(self.encoding, errors='replace').strip()
                        if command:
                            self.processCommand(command, client)

                except OSError:
                    # reset, aborted or closed by <stopServer>
                    break
            if self.debug:
                GlobalConf.logger.debug(f'CommandServer closed connection from {client.address}')

    def processCommand(self, command: str, client: ClientInfo):
        """Handles one command of a client (help, LOGIN, ACCESS or a device command)"""

        client.commands += 1
        client.last_command = command
        client.last_time = time()
        self.command_logged.emit(client.name, '>', command, client.script)

        if command.lower() in ['help', '?', 'h', '-help', '--help', '-?', '--?', '-h']:
            self.answerHelp(client)
            return

        keyword = command.split(' ', 1)[0].upper()
        if keyword == 'LOGIN':
            self.login(command[len('LOGIN'):].strip(), client)
            return
        if keyword == 'ACCESS':
            self.answerCmd(self.clientAccess(client).value, client)
            return

        if self.debug:
            GlobalConf.logger.debug(f'CommandServer received message from {client.address}: "{command}"')

        result_state, result_str = self.evaluateCmd(command, client)
        if result_str:
            self.answerCmd(result_str, client, state=result_state)

    def login(self, password: str, client: ClientInfo):
        """LOGIN <password>: all functions for this connection (with <AccessMode.PASSWORD>)"""

        if self.access != AccessMode.PASSWORD:
            self.answerCmd(f'No login needed, access: {self.clientAccess(client).value.lower()}', client)
            return
        if not self.password_hash:
            self.answerCmd('No password is set in the GUI (CommandServer tab), access: read only', client, state=6)
            return
        if not checkPassword(password, self.password_hash):
            sleep(self.login_delay)
            self.client_event.emit('login_failed', f'Client {client.name}: wrong password', 0)
            self.answerCmd('Wrong password, access: read only', client, state=6)
            return
        client.logged_in = True
        self.client_event.emit('login', f'Client {client.name} logged in (all functions)', 1)
        self.answerCmd('Logged in, access: full access', client)

    def answerHelp(self, client: ClientInfo):
        """Answer help message to client"""

        help_msg = f'Send one command per line: DEVICE:func(args) (functions of the classes in the Connection folder), DEVICE to check if the device is connected, ACCESS for the access of this connection ({self.clientAccess(client).value.lower()}), LOGIN <password> for all functions if the server needs a password. Answers are single lines STATE:answer, STATE 0 = no error. Devices: {", ".join(self.devices)}'
        self.answerCmd(help_msg, client)

    def answerCmd(self, answer: object, client: ClientInfo, state: int | None = None):
        """
        Answer client: one line "STATE:answer" (line breaks inside the answer are sent as the two characters \\n)

        :param answer: answer (an exception gives state 1)
        :param client: client to answer
        :param state: state (None: 1 for an exception, else 0)
        """

        if state is None:
            state = int(isinstance(answer, Exception))
        text = f'{state}:{answer}'.replace('\r\n', '\n').replace('\r', '\n').replace('\n', '\\n')

        if self.debug:
            GlobalConf.logger.debug(f'CommandServer answers to {client.address}: "{text}"')

        # the answer of a device comes later in the GUI thread: the client can be gone (timeout, aborted script), an
        # exception here would terminate the GUI
        try:
            with client.send_lock:
                client.connection.sendall(f'{text}\n'.encode(self.encoding))
        except OSError as error:
            GlobalConf.logger.warning(f'CommandServer could not send the answer "{text[:100]}", the client is gone: {error}')
        self.command_logged.emit(client.name, '<', text, client.script)

    def evaluateCmd(self, cmd: str, client: ClientInfo) -> tuple[int, str]:
        """Evaluate sent commands, returns (state, answer) or (0, '') if the device answers later"""

        cmd_split = cmd.split(':')

        device_name = cmd_split[0]
        device = self.devices.get(device_name)

        if device is None:
            return 1, f'Device {device_name} not in device list {self.devices.keys()}'
        if device.threaded_connection is None or device.threaded_connection.isDummy():
            return 2, 'Device connection is not established'

        if len(cmd_split) == 1:
            return 0, 'Ok'

        function_call = ':'.join(cmd_split[1:])
        try:
            func_name, args, kwargs = parseFunctionCall(function_call)

        except (NameError, ValueError, SyntaxError) as error:
            return 3, f'Got error while parsing function call "{function_call}" with error: {error}'

        if func_name in FORBIDDEN_FUNCTIONS:
            return 5, f'"{func_name}" is not allowed: it would open/close or read/write the connection of the GUI directly'
        if self.clientAccess(client) == AccessMode.READ_ONLY and not isReadFunction(func_name):
            login = ' (LOGIN <password> for all functions)' if self.access == AccessMode.PASSWORD else ''
            return 5, f'"{func_name}" is not allowed: this connection can only read (get..., read..., measure..., is..., ...Get){login}'

        try:
            device.threaded_connection.callback(
                lambda x, receiver=client: self.answerCmd(x, receiver),
                getattr(device.threaded_connection, func_name)(*args, **kwargs)
            )

        except (AttributeError, ConnectionError, NameError, TypeError, ValueError) as error:
            return 4, f'Got error while calling function "{func_name}({args}, {kwargs})" for device "{device_name}" with error: {error}'

        return 0, ''

    def stopServer(self):
        """Stop the server and close all connections (the threads of the clients end)"""

        self.is_running = False
        if self.server_socket is not None:
            self.server_socket.close()
            self.server_socket = None
        for client in self.clientList():
            try:
                client.connection.shutdown(SHUT_RDWR)
            except OSError:
                pass
            client.connection.close()
        GlobalConf.logger.info('CommandServer stopped')

    def restartServer(self, host: str, port: int, max_connections: int) -> bool:
        """
        Stops the server (all connections are closed, running scripts stop) and starts it again

        :param host: host (e.g. changed in the preferences)
        :param port: port
        :param max_connections: maximum number of simultaneous connections
        :returns: True if it is running again
        """

        self.stopServer()
        self.host = host
        self.port = port
        self.max_connections = max_connections
        return self.startServer()
