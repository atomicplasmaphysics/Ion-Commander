from threading import Thread, Lock
from socket import socket, AF_INET, SOCK_STREAM
from ast import parse, Module, Expr, Call, Name, literal_eval
from time import monotonic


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


class CommandServer(QObject):
    """
    Server to accept incoming commands to GUI that will be forwarded to the connected devices

    :param devices: dictionary of device_name and <DeviceWrapper>
    :param host: hostname or ip
    :param port: port that the server will run on
    :param encoding: used encoding
    :param max_connections: maximum number of simultaneous connections
    :param max_packet: maximum bytesize of packet
    :param debug: if debug messages should be displayed
    :param daemonic: sets the threads to daemonic
    """

    # (event type, message, value) of a client that connected/disconnected, emitted in the thread of the client and logged
    # in the GUI thread (the database is used there)
    client_event = pyqtSignal(str, str, float)

    def __init__(
        self,
        devices: dict[str, DeviceWrapper],
        host: str = DefaultParams.cs_host,
        port: int = DefaultParams.cs_port,
        encoding: str = DefaultParams.cs_encoding,
        max_connections: int = DefaultParams.cs_max_connections,
        max_packet: int = 1024,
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

        self.debug = debug
        self.daemonic = daemonic

        self.server_socket: socket | None = None

        self.is_running = False
        self.last_error = ''

        # connected clients (accessed from several threads)
        self.clients_lock = Lock()
        self.clients: set = set()

        self.client_event.connect(self.logClientEvent)

    def logClientEvent(self, event_type: str, message: str, value: float):
        """Logs a connected/disconnected client as event"""
        EventLog.log('CommandServer', event_type, message, value)

    def clientCount(self) -> int:
        """Returns the number of connected clients"""

        with self.clients_lock:
            return len(self.clients)

    def status(self) -> str:
        """Returns a short human readable status of the server"""

        if not self.is_running:
            if self.last_error:
                return f'CommandServer not running ({self.last_error})'
            return 'CommandServer not running'

        client_count = self.clientCount()
        return f'CommandServer on {self.host}:{self.port}, {client_count} client{"" if client_count == 1 else "s"}'

    def startServer(self):
        """Start the server and accept incoming connections in separate threads"""

        if self.is_running:
            return

        try:
            self.server_socket = socket(AF_INET, SOCK_STREAM)
            self.server_socket.bind((self.host, self.port))
            self.server_socket.listen(self.max_connections)
        except OSError as error:
            # e.g. port already in use by a second instance - the GUI must still work without the server
            self.last_error = f'port {self.port}: {error.strerror or error}'
            GlobalConf.logger.error(f'CommandServer could not be started on "{self.host}:{self.port}": {error}')
            if self.server_socket is not None:
                self.server_socket.close()
            self.server_socket = None
            return

        self.last_error = ''
        self.is_running = True

        if self.debug:
            GlobalConf.logger.debug(f'CommandServer started on "{self.host}:{self.port}" with encoding "{self.encoding}"')

        Thread(
            target=self.acceptConnections,
            daemon=self.daemonic
        ).start()

    def acceptConnections(self):
        """Accept multiple client connections"""

        while self.is_running:
            try:
                client_socket, client_address = self.server_socket.accept()

            except TimeoutError:
                continue

            except OSError as error:
                if self.is_running:
                    raise error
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

        with self.clients_lock:
            self.clients.add(client_address)
            client_count = len(self.clients)

        # the connection of a script of the Scripts tab is not logged (the Scripts tab logs the start and end of the script)
        try:
            local = client_address[0] in ('127.0.0.1', client_socket.getsockname()[0])
        except OSError:
            local = False
        logged = not (local and client_address[1] in ScriptServer.client_ports)
        client = f'{client_address[0]}:{client_address[1]}'
        if logged:
            self.client_event.emit('client_connected', f'Client {client} connected ({client_count} connected)', client_count)

        start = monotonic()
        commands = 0
        try:
            commands = self._handleClient(client_socket, client_address)
        finally:
            with self.clients_lock:
                self.clients.discard(client_address)
            if logged:
                self.client_event.emit(
                    'client_disconnected',
                    f'Client {client} disconnected after {monotonic() - start:.1f} s and {commands} command{"" if commands == 1 else "s"}',
                    commands
                )

    def _handleClient(self, client_socket: socket, client_address: tuple[str, int]) -> int:
        """Handle client commands (loop until the client disconnects), returns the number of received commands"""

        commands = 0
        with client_socket:
            while True:
                try:
                    cmd = client_socket.recv(self.max_packet).decode(self.encoding)
                    if not cmd:
                        break
                    commands += 1

                    if cmd.lower() in ['help', '?', 'h', '-help', '--help', '-?', '--?', '-h']:
                        self.answerHelp(client_socket)
                        continue

                    if self.debug:
                        GlobalConf.logger.debug(f'CommandServer received message from {client_address}: "{cmd}"')

                    result_state, result_str = self.evaluateCmd(cmd, client_socket)
                    if result_str:
                        if self.debug:
                            GlobalConf.logger.debug(f'CommandServer instantly answers')
                        self.answerCmd(result_str, client_socket, state=result_state)
                except (ConnectionResetError, ConnectionAbortedError):
                    break
            if self.debug:
                GlobalConf.logger.debug(f'CommandServer closed connection from {client_address}')
        return commands

    def answerHelp(self, client_socket: socket):
        """Answer help message to client"""

        help_msg = 'Call Server via DEVICE:func(args), where the function and its arguments match the Classes in the Connection-folder\nCall DEVICE to see if device is connected\nReturns STATE:answer where STATE is a single digit (0=no error, all else=error)'
        self.answerCmd(help_msg, client_socket)

    def answerCmd(self, answer: object, client_socket: socket, state: int | None = None):
        """Answer client"""

        if state is None:
            state = int(isinstance(answer, Exception))
        answer = f'{state}:{answer}'

        if self.debug:
            GlobalConf.logger.debug(f'CommandServer delayed answers to {client_socket.getsockname()}: "{answer}"')

        # the answer of a device comes later in the GUI thread: the client can be gone (timeout, aborted script), an
        # exception here would terminate the GUI
        try:
            client_socket.sendall(answer.encode(self.encoding))
        except OSError as error:
            GlobalConf.logger.warning(f'CommandServer could not send the answer "{answer[:100]}", the client is gone: {error}')

    def evaluateCmd(self, cmd: str, client_socket: socket) -> tuple[int, str]:
        """Evaluate sent commands"""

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

        except (NameError, ValueError) as error:
            return 3, f'Got error while parsing function call "{function_call}" with error: {error}'

        try:
            device.threaded_connection.callback(
                lambda x, cs=client_socket: self.answerCmd(x, cs),
                getattr(device.threaded_connection, func_name)(*args, **kwargs)
            )

        except (AttributeError, ConnectionError, NameError, TypeError, ValueError) as error:
            return 4, f'Got error while calling function "{func_name}({args}, {kwargs})" for device "{device_name}" with error: {error}'

        return 0, ''

    def stopServer(self):
        """Stop the server and close all connections"""

        self.is_running = False
        if self.server_socket is not None:
            self.server_socket.close()
        if self.debug:
            GlobalConf.logger.debug('CommandServer is stopped')
