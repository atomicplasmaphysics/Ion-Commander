import ast
from socket import create_connection, socket


class _NanInf(ast.NodeTransformer):
    """Replaces the names nan and inf (str() of float values) by numbers"""

    def visit_Name(self, node: ast.Name) -> ast.AST:
        """Called by the NodeTransformer for every name (method name given by ast)"""

        if node.id in ('nan', 'inf'):
            return ast.copy_location(ast.Constant(float(node.id)), node)
        return node


def parseAnswer(text: str) -> object:
    """
    Converts an answer text to a Python value: number, list, tuple, dict, None, True/False (also with nan/inf inside),
    else the text itself, e.g. "1.5" -> 1.5, "(1e-09, nan)" -> (1e-09, nan), "OK" -> "OK"
    """

    try:
        return ast.literal_eval(_NanInf().visit(ast.parse(text.strip(), mode='eval')))
    except (ValueError, SyntaxError, TypeError):
        return text


class CommandError(RuntimeError):
    """The CommandServer answered with a state other than 0"""

    def __init__(self, command: str, state: int, answer: str):
        super().__init__(f'"{command}" failed with state {state}: {answer}')
        self.command = command
        self.state = state
        self.answer = answer


class CommandClient:
    """
    Connection to the CommandServer. Commands and answers are single lines (terminated by "\n"); send one command and
    wait for its answer before sending the next one. Several clients can be connected at the same time.

    :param host: host of the CommandServer (Preferences > CommandServer, default localhost)
    :param port: port of the CommandServer (default 6969)
    :param timeout: seconds to wait for an answer (a device can take long, e.g. readAverage or a lost connection)
    :param encoding: encoding of the server (utf-8)
    """

    def __init__(self, host: str = 'localhost', port: int = 6969, timeout: float = 10, encoding: str = 'utf-8'):
        self.host = host
        self.port = port
        self.timeout = timeout
        self.encoding = encoding
        self.socket: socket | None = None
        # received data after the last complete answer
        self.buffer = b''

    def __enter__(self) -> 'CommandClient':
        """Connects to the server"""

        self.open()
        return self

    def __exit__(self, exception_type: type | None, exception_value: Exception | None, exception_traceback: object):
        """Closes the connection"""
        self.close()

    def open(self):
        """Connects to the server (raises ConnectionRefusedError if the GUI or its CommandServer is not running)"""

        # the server only listens on IPv4: "localhost" would try IPv6 first, which takes about 2 s on Windows
        host = '127.0.0.1' if self.host == 'localhost' else self.host
        self.socket = create_connection((host, self.port), timeout=self.timeout)
        self.buffer = b''

    def close(self):
        """Closes the connection (the devices stay connected in the GUI)"""

        if self.socket is not None:
            self.socket.close()
            self.socket = None

    def query(self, command: str) -> tuple[int, str]:
        """
        Sends one command and returns (state, answer). State 0 = no error, see COMMANDSERVER.md for the others.

        :param command: e.g. "PSU:measureVoltage(0)" (one line)
        :raises TimeoutError: if there is no answer within the timeout (then reconnect, a late answer would be read
                              as the answer of the next command)
        """

        if '\n' in command or '\r' in command:
            raise ValueError('A command is one line (no line breaks)')
        if self.socket is None:
            self.open()
        self.socket.sendall(f'{command}\n'.encode(self.encoding))
        try:
            while b'\n' not in self.buffer:
                data = self.socket.recv(65536)
                if not data:
                    self.close()
                    raise ConnectionError('The CommandServer closed the connection')
                self.buffer += data
        except TimeoutError:
            self.close()
            raise
        line, _, self.buffer = self.buffer.partition(b'\n')
        state, _, text = line.decode(self.encoding).partition(':')
        return int(state), text

    def value(self, command: str) -> object:
        """
        Sends one command and returns the answer as Python value (see <parseAnswer>)

        :raises CommandError: if the state is not 0
        """

        state, answer = self.query(command)
        if state != 0:
            raise CommandError(command, state, answer)
        return parseAnswer(answer)

    def login(self, password: str):
        """
        Allows all functions for this connection if the CommandServer needs a password (access "Password" in the
        CommandServer tab); without it the connection can only read

        :raises CommandError: if the password is wrong
        """

        state, answer = self.query(f'LOGIN {password}')
        if state != 0:
            raise CommandError('LOGIN', state, answer)

    def access(self) -> str:
        """Returns the access of this connection ("Full access" or "Read only")"""
        return self.query('ACCESS')[1]

    def isConnected(self, device: str) -> bool:
        """Returns if a device is connected in the GUI (e.g. "PSU")"""
        return self.query(device)[0] == 0


def main():
    """Asks the running GUI which devices are connected (only reads)"""

    with CommandClient() as client:
        for device in ['PSU', 'EBIS', 'LASER', 'DELAY', 'PRESSURE', 'POWER', 'CAMERA', 'ELECTROMETER']:
            print(device, client.query(device))


if __name__ == '__main__':
    main()
