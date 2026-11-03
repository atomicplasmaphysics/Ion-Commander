"""
Small client for the CommandServer of Ion Commander (see COMMANDSERVER.md).
Only uses the Python standard library, so this file can be copied into other programs.

    from CommandClient import CommandClient

    with CommandClient() as client:
        print(client.query('PSU:measureVoltage(0)'))   # (0, '1234.5')
        print(client.value('PSU:measureVoltage(0)'))   # 1234.5
"""

import ast
from select import select
from socket import create_connection


class _NanInf(ast.NodeTransformer):
    """Replaces the names nan and inf (str() of float values) by numbers"""

    def visit_Name(self, node: ast.Name):
        if node.id in ('nan', 'inf'):
            return ast.copy_location(ast.Constant(float(node.id)), node)
        return node


def parseAnswer(text: str):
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
    Connection to the CommandServer. Send one command and wait for its answer before sending the next one
    (the server has no message delimiter). Several clients can be connected at the same time.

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
        self.socket = None

    def __enter__(self):
        self.open()
        return self

    def __exit__(self, exception_type, exception_value, exception_traceback):
        self.close()

    def open(self):
        """Connects to the server (raises ConnectionRefusedError if the GUI or its CommandServer is not running)"""
        self.socket = create_connection((self.host, self.port), timeout=self.timeout)

    def close(self):
        """Closes the connection (the devices stay connected in the GUI)"""

        if self.socket is not None:
            self.socket.close()
            self.socket = None

    def query(self, command: str) -> tuple[int, str]:
        """
        Sends one command and returns (state, answer). State 0 = no error, see COMMANDSERVER.md for the others.

        :param command: e.g. "PSU:measureVoltage(0)" (at most 1024 bytes)
        :raises TimeoutError: if there is no answer within the timeout (then reconnect, a late answer would be read
                              as the answer of the next command)
        """

        if self.socket is None:
            self.open()
        data = command.encode(self.encoding)
        if len(data) > 1024:
            raise ValueError('A command can have at most 1024 bytes')
        self.socket.sendall(data)
        try:
            answer = self.socket.recv(65536)
        except TimeoutError:
            self.close()
            raise
        if not answer:
            raise ConnectionError('The CommandServer closed the connection')
        # long answers can arrive in several packets (the answer has no end marker)
        while select([self.socket], [], [], 0.01)[0]:
            more = self.socket.recv(65536)
            if not more:
                break
            answer += more
        state, _, text = answer.decode(self.encoding).partition(':')
        return int(state), text

    def value(self, command: str):
        """
        Sends one command and returns the answer as Python value (see <parseAnswer>)

        :raises CommandError: if the state is not 0
        """

        state, answer = self.query(command)
        if state != 0:
            raise CommandError(command, state, answer)
        return parseAnswer(answer)

    def isConnected(self, device: str) -> bool:
        """Returns if a device is connected in the GUI (e.g. "PSU")"""
        return self.query(device)[0] == 0


def main():
    with CommandClient() as client:
        for device in ['PSU', 'EBIS', 'LASER', 'DELAY', 'PRESSURE', 'POWER', 'CAMERA', 'ELECTROMETER']:
            print(device, client.query(device))


if __name__ == '__main__':
    main()
