import ast
import csv
from datetime import datetime
from itertools import count
import operator
import re
from typing import Callable, Iterator, NamedTuple, Self
from pathlib import Path
from socket import socket, AF_INET, SOCK_STREAM
from time import time, sleep
import logging


from PyQt6.QtCore import pyqtSignal, QObject, QRunnable, pyqtSlot, QThreadPool


from Config.GlobalConf import GlobalConf, DefaultParams


RANGE_PATTERN = re.compile(r'^\s*(-?[\d.]+(?:[eE][-+]?\d+)?)\s*:\s*(-?[\d.]+(?:[eE][-+]?\d+)?)\s*:\s*(-?[\d.]+(?:[eE][-+]?\d+)?)\s*$')
NUMBER_PATTERN = re.compile(r'[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?')
# numbers of an answer including nan/inf (data elements of the results, e.g. "(nan, nan, 0)" of an overflowed average)
ELEMENT_PATTERN = re.compile(r'(?<![\w.])[-+]?(?:nan|inf|(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)(?![\w.])', re.IGNORECASE)
# first device call of a command ("DEVICE:function(")
DEVICE_CALL_PATTERN = re.compile(r'\b([A-Z][A-Z0-9_]*):(\w+)\(')

# data elements of an answer: ((name, unit), ...), e.g. (('mean', 'A'), ('std', 'A'), ('n', ''))
ResultElements = tuple[tuple[str, str], ...]


def resultColumns(elements: ResultElements | None, answer_text: str) -> tuple[str, str, list[str]]:
    """
    Columns of the data elements of an answer for the results CSV

    :param elements: data elements of the function (None or empty: unknown)
    :param answer_text: answer without the state, e.g. "(1.2e-12, 3e-14, 10)"
    :returns: (unit of the first element, description of the elements, values of all elements as text ('' if missing))
    """

    if not elements:
        return '', '', []
    numbers = ELEMENT_PATTERN.findall(answer_text)
    values = [numbers[index] if index < len(numbers) else '' for index in range(len(elements))]
    description = ', '.join(f'{name} [{unit}]' if unit else name for name, unit in elements)
    return elements[0][1], description, values
# placeholders: "%" (value of the line), "%1", "%2", ... (value of the loop line with 0, 1, ... tabs) and variables "$name"
TOKEN_PATTERN = re.compile(r'%(\d+)|%|\$([A-Za-z_]\w*)')
OWN_PLACEHOLDER_PATTERN = re.compile(r'%(?!\d)')
VARIABLE_NAME_PATTERN = re.compile(r'^[A-Za-z_]\w*$')
# "DEVICE:function(arguments)": a single call (WAIT_UNTIL, VAR <name> = <call>)
CALL_PATTERN = re.compile(r'^[A-Za-z_]\w*:[A-Za-z_]\w*\(.*\)$')
# WAIT_UNTIL <call> <comparison> <value> [TIMEOUT <seconds>] [EVERY <seconds>]
# WAIT_UNTIL <call> <comparison> <value> [TIMEOUT <seconds>] [EVERY <seconds>] [CONTINUE] (options in any order)
CONDITION_PATTERN = re.compile(r'^(?P<call>[^<>=!\s]+?)\s*(?P<op><=|>=|==|!=|<|>)\s*(?P<value>[^\s]+)(?P<options>(?:\s+.*)?)$')
# VAR <name> = <call> [FALLBACK <value>]: variable from the answer of a device (read when the script runs)
DEVICE_VARIABLE_PATTERN = re.compile(r'^VAR\s+\$?(?P<name>[^\s=]+)\s*=\s*(?P<call>.*)$', re.IGNORECASE)
FALLBACK_PATTERN = re.compile(r'^(?P<call>.*?)\s+FALLBACK\s+(?P<fallback>\S+)$', re.IGNORECASE)
RUNTIME_TOKEN_PATTERN = re.compile(r'\$[A-Za-z_]\w*')
# IF <left> <comparison> <right>: left is a device call or a value ($name, %, math), right a value or a text
IF_PATTERN = re.compile(r'^(?P<left>.+?)\s*(?P<op><=|>=|==|!=|<|>)\s*(?P<right>.+?)$')
# control steps of IF/ELSE/BREAK ("<keyword> <id> ..."): the script jumps to the matching ELSE/ENDIF/ENDLOOP step
CONTROL_KEYWORDS = ('IF', 'ELSE', 'ENDIF', 'BREAK', 'ENDLOOP')
COMPARISONS = {
    '<': operator.lt, '<=': operator.le, '>': operator.gt, '>=': operator.ge, '==': operator.eq, '!=': operator.ne,
}
# shortest time between two readings of WAIT_UNTIL
MIN_CONDITION_INTERVAL = 0.1
# a script with more steps is not built (e.g. nested ranges by mistake)
MAX_STEPS = 1000000


def expandArguments(arguments: list[str]) -> list[str]:
    """
    Expands ranges "start:stop:step" (stop is included) into single values, other arguments are kept

    Example: ["0:1:0.5", "5"] -> ["0", "0.5", "1", "5"]

    :param arguments: list of arguments
    """

    expanded = []
    for argument in arguments:
        match = RANGE_PATTERN.match(argument)
        if match is None:
            expanded.append(argument.strip())
            continue
        start, stop, step = (float(value) for value in match.groups())
        if step == 0 or (stop - start) / step < 0:
            raise ValueError(f'Invalid range "{argument}" (step must not be 0 and must point from start to stop)')
        count = int(round((stop - start) / step, 9)) + 1
        if count > 100000:
            raise ValueError(f'Range "{argument}" has too many values ({count})')
        expanded.extend(formatNumber(start + i * step) for i in range(count))
    return expanded


def formatNumber(value: float | int) -> str:
    """Short text of a number without float noise (0.30000000000000004 -> "0.3", 2.0 -> "2", 1E-13 -> "1e-13")"""

    if isinstance(value, int):
        return str(value)
    value = float(f'{value:.12g}')
    if value.is_integer() and abs(value) < 1E15:
        return str(int(value))
    return repr(value)


MATH_OPERATORS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Pow: operator.pow,
    ast.USub: operator.neg,
    ast.UAdd: operator.pos,
}
MATH_FUNCTIONS = {'abs': abs, 'round': round, 'min': min, 'max': max}


def evaluateMath(expression: str) -> float | int:
    """
    Safely evaluates basic math: numbers, + - * / // **, brackets and abs(), round(), min(), max()

    :param expression: e.g. "-(5)", "(5)*10+2", "max((5)-10,0)"
    :raises ValueError: if the expression is not basic math
    """

    def evaluate(node: ast.AST) -> float | int:
        """Value of a node of the expression"""

        if isinstance(node, ast.Expression):
            return evaluate(node.body)
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            return node.value
        if isinstance(node, ast.BinOp) and type(node.op) in MATH_OPERATORS:
            left, right = evaluate(node.left), evaluate(node.right)
            if isinstance(node.op, ast.Pow) and abs(right) > 100:
                raise ValueError('exponent too large')
            return MATH_OPERATORS[type(node.op)](left, right)
        if isinstance(node, ast.UnaryOp) and type(node.op) in MATH_OPERATORS:
            return MATH_OPERATORS[type(node.op)](evaluate(node.operand))
        is_function = isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in MATH_FUNCTIONS
        if is_function and not node.keywords:
            return MATH_FUNCTIONS[node.func.id](*[evaluate(argument) for argument in node.args])
        raise ValueError(f'"{expression}" is not basic math')

    try:
        result = evaluate(ast.parse(expression.strip(), mode='eval'))
    except (SyntaxError, TypeError, ZeroDivisionError, OverflowError) as error:
        raise ValueError(f'"{expression}" cannot be calculated: {error}')
    if isinstance(result, complex):
        raise ValueError(f'"{expression}" is complex')
    return result


def splitArguments(arguments: str) -> list[str]:
    """Splits "1,'a,b',[2,3]" at the commas that are not inside brackets or quotes"""

    parts = []
    current = ''
    depth = 0
    quote = ''
    for char in arguments:
        if quote:
            if char == quote:
                quote = ''
        elif char in '\'"':
            quote = char
        elif char in '([{':
            depth += 1
        elif char in ')]}':
            depth -= 1
        elif char == ',' and depth == 0:
            parts.append(current)
            current = ''
            continue
        current += char
    parts.append(current)
    return parts


class ScriptError(ValueError):
    """Error in a line of a script"""

    def __init__(self, line_nbr: int, line: str, message: str):
        super().__init__(f'Line {line_nbr}: "{line}": {message}')
        self.line_nbr = line_nbr


def isNumber(text: str) -> bool:
    """True if the text is a number"""

    try:
        float(text)
        return True
    except ValueError:
        return False


def replaceTokens(text: str, values: dict[str, str], brackets: bool = False, strict: bool = True) -> str:
    """
    Replaces the placeholders "%", "%1", "%2", ... and the variables "$name" in the text by their values

    :param text: text with placeholders
    :param values: {placeholder: value}, e.g. {'%': '5', '%1': '10', '$u': '2'}
    :param brackets: put the values in brackets (for math: "-%" -> "-(5)")
    :param strict: raise ValueError for placeholders without value (else they are kept)
    """

    def replace(match: re.Match) -> str:
        """Value of one placeholder or variable"""

        token = match.group(0)
        if token in values:
            return f'({values[token]})' if brackets else values[token]
        if not strict:
            return token
        if token == '%':
            raise ValueError('"%" has no value (values are given after the command, e.g. "PSU:voltageSet(0,%) 0:10:1")')
        if token.startswith('%'):
            raise ValueError(f'"{token}" has no value (%1, %2, ... are the values of the enclosing loop lines with 0, 1, ... tabs)')
        raise ValueError(f'"{token}" is not defined (define it above with "VAR {token[1:]} <values>" or "VAR {token[1:]} = DEVICE:function(...)")')

    return TOKEN_PATTERN.sub(replace, text)


def evaluateText(text: str, values: dict[str, str]) -> str:
    """
    Replaces the placeholders and variables of a text (e.g. one argument) and calculates basic math with numbers:
    "-%" -> "-5", "$u*2+%1" -> "30", "'file_%.lmf'" -> "'file_5.lmf'" (no math)

    :param text: text with placeholders
    :param values: {placeholder: value}
    :raises ValueError: if a placeholder has no value
    """

    plain = replaceTokens(text, values)
    tokens = [match.group(0) for match in TOKEN_PATTERN.finditer(text)]
    if tokens and all(isNumber(values[token]) for token in tokens):
        try:
            return formatNumber(evaluateMath(replaceTokens(text, values, brackets=True)))
        except ValueError:
            pass
    return plain


def substituteValues(command: str, values: dict[str, str]) -> str:
    """
    Replaces the placeholders and variables in a command. Arguments of the function with basic math are calculated:
    "PSU:voltageSet(1,-%)" with % = 5 -> "PSU:voltageSet(1,-5)", also "%+5", "%*10", "(%1-%)/2", "abs($u)", "max(%,0)".
    Arguments that are no math (e.g. strings 'file_%.lmf') or non-numeric values are simply replaced.
    Several commands ("A(%);B(-%)") are handled separately.

    :param command: command with placeholders
    :param values: {placeholder: value}, e.g. {'%': '5', '%1': '10', '$u': '2'}
    :raises ValueError: if a placeholder has no value
    """

    substituted = []
    for single in splitCommands(command):
        start, stop = single.find('('), single.rfind(')')
        if start < 0 or stop < start:
            substituted.append(replaceTokens(single, values))
            continue

        arguments = [evaluateText(argument, values) for argument in splitArguments(single[start + 1:stop])]
        function = replaceTokens(single[:start], values)
        rest = replaceTokens(single[stop + 1:], values)
        substituted.append(f'{function}({",".join(arguments)}){rest}')
    return ';'.join(substituted)


def substitutePlaceholder(command: str, value: str, placeholder: str = '%') -> str:
    """
    Replaces the placeholder "%" in a command by the value (see <substituteValues>)

    :param command: command with placeholder
    :param value: value of the placeholder
    :param placeholder: placeholder (only "%" is supported)
    """

    return substituteValues(command, {placeholder: value})


def evaluateValues(argument: str, values: dict[str, str]) -> list[str]:
    """
    Evaluates one value of a line: placeholders/variables are replaced, math is calculated and ranges are expanded,
    e.g. "0:$umax:0.5", "0:%1*2:1", "$u*2", "5", "'text'"

    :param argument: one value (between commas) of a line
    :param values: {placeholder: value} of the enclosing loops and the variables
    :raises ValueError: if a placeholder has no value or the range is invalid
    """

    parts = argument.split(':')
    if len(parts) == 3:
        return expandArguments([':'.join(evaluateText(part, values) for part in parts)])
    return expandArguments([evaluateText(argument, values)])


def isPrint(command: str) -> bool:
    """True for "PRINT <text>" (the text is not split at ";")"""
    return command == 'PRINT' or command.startswith('PRINT ')


def isWaitUntil(command: str) -> bool:
    """True for "WAIT_UNTIL <call> <comparison> <value> ..." (built step command)"""
    return command.startswith('WAIT_UNTIL ')


def isSetVariable(command: str) -> bool:
    """True for "SETVAR <name> <call>" (built step command of "VAR <name> = <call>")"""
    return command.startswith('SETVAR ')


def parseCondition(text: str) -> dict[str, str] | None:
    """
    Parts of "<call> <comparison> <value> [TIMEOUT <s>] [EVERY <s>] [CONTINUE]" or None if it is invalid:
    {'call', 'op', 'value', 'timeout', 'every', 'continue'} ('' if an option is not given, continue: 'CONTINUE' or '')
    """

    match = CONDITION_PATTERN.match(text.strip())
    if match is None or not CALL_PATTERN.match(match.group('call')):
        return None
    condition = {
        'call': match.group('call'),
        'op': match.group('op'),
        'value': match.group('value'),
        'timeout': '',
        'every': '',
        'continue': ''
    }
    options = match.group('options').split()
    while options:
        option = options.pop(0).upper()
        if option == 'CONTINUE' and not condition['continue']:
            condition['continue'] = 'CONTINUE'
        elif option in ('TIMEOUT', 'EVERY') and options and not condition[option.lower()]:
            condition[option.lower()] = options.pop(0)
        else:
            return None
    return condition


def isControl(command: str) -> bool:
    """True for the control steps of IF, ELSE and BREAK ("IF 3 <condition>", "ELSE 3", "ENDIF 3", "BREAK 2", "ENDLOOP 2")"""

    parts = command.split(' ', 2)
    return len(parts) >= 2 and parts[0] in CONTROL_KEYWORDS and parts[1].isdigit()


def parseIf(text: str) -> dict[str, str] | None:
    """Parts of "<left> <comparison> <right>" of an IF line or None if it is invalid: {'left', 'op', 'right'}"""

    match = IF_PATTERN.match(text.strip())
    if match is None:
        return None
    return {'left': match.group('left').strip(), 'op': match.group('op'), 'right': match.group('right').strip()}


def compareValues(left: float | str, op: str, right: float | str) -> bool:
    """
    Compares two values of an IF: numbers with all comparisons, texts (quotes are removed) only with == and !=

    :raises ValueError: if a text is compared with <, <=, > or >=
    """

    try:
        return COMPARISONS[op](float(left), float(right))
    except ValueError:
        pass
    left_text, right_text = str(left).strip('\'"'), str(right).strip('\'"')
    if op not in ('==', '!='):
        raise ValueError(f'"{left_text}" {op} "{right_text}": texts can only be compared with == and !=')
    return COMPARISONS[op](left_text, right_text)


def stepCall(command: str) -> str | None:
    """The device call of a WAIT_UNTIL/SETVAR/IF step command (None for other commands)"""

    if isControl(command):
        if not command.startswith('IF '):
            return None
        condition = parseIf(command.split(' ', 2)[2])
        return condition['left'] if condition is not None and CALL_PATTERN.match(condition['left']) else None
    if isWaitUntil(command):
        condition = parseCondition(command[len('WAIT_UNTIL '):])
        return condition['call'] if condition is not None else None
    if isSetVariable(command):
        return command.split(' ', 2)[2].partition(' FALLBACK ')[0]
    return None


def answerValue(answer: str) -> float | str | None:
    """
    Value of an answer of the CommandServer ("state:answer"): the first number (True/False = 1/0),
    the text if it has no number, None if the state is an error

    :param answer: answer as received, e.g. "0:2.3e-08", "0:(1.2e-12, 3e-14, 10)", "0:True"
    """

    state, _, text = answer.partition(':')
    if state != '0':
        return None
    text = text.strip()
    if text in ('True', 'False'):
        return float(text == 'True')
    numbers = NUMBER_PATTERN.findall(text)
    return float(numbers[0]) if numbers else text


def waitSeconds(command: str) -> float | None:
    """Seconds of "WAIT <seconds>", None for other commands (also for the plain "WAIT")"""

    if not command.startswith('WAIT '):
        return None
    return float(command[len('WAIT '):])


def stepCommands(step: str | list[str]) -> list[str]:
    """All single commands of a step (nested loops give lists, "A;B" is split, PRINT texts are kept)"""

    commands = step if isinstance(step, list) else [step]
    return [single for command in commands for single in ([command] if isPrint(command) else splitCommands(command))]


def stepDuration(commands: list[str], interval: float) -> float:
    """
    Duration of a step: "WAIT <seconds>" (the longest one if there are several), 0 if the step only prints,
    else the interval of the script (TIME)

    :param commands: single commands of the step (see <stepCommands>)
    :param interval: interval of the script in seconds
    """

    waits = [seconds for seconds in (waitSeconds(command) for command in commands) if seconds is not None]
    if waits:
        return max(waits)
    # WAIT_UNTIL waits as long as needed (not planned), a step with nothing else takes no time of its own (also IF/ELSE/BREAK)
    if commands and all(isPrint(command) or isWaitUntil(command) or isControl(command) for command in commands):
        return 0.
    return interval


def formatDuration(seconds: float) -> str:
    """Short text of a duration: "45 s", "12 min 5 s", "3 h 20 min" """

    seconds = max(0., seconds)
    if seconds < 60:
        return f'{seconds:.0f} s' if seconds >= 10 else f'{seconds:.1f} s'
    minutes, seconds = divmod(round(seconds), 60)
    if minutes < 60:
        return f'{minutes} min {seconds} s'
    hours, minutes = divmod(minutes, 60)
    return f'{hours} h {minutes} min'


def formatClock(seconds: float) -> str:
    """Time since the start of a script as h:mm:ss.s"""

    minutes, seconds = divmod(max(0., seconds), 60)
    hours, minutes = divmod(int(minutes), 60)
    return f'{hours}:{minutes:02d}:{seconds:04.1f}'


def dryRun(
    queue: 'CommandQueue',
    check: Callable[[str], str] | None = None,
    max_steps: int = 10000
) -> tuple[list[str], int]:
    """
    Dry run of a parsed script: every step with its number, planned start time and commands. Nothing is sent.

    :param queue: parsed script without error
    :param check: returns an error message for a command ('' if it is fine), e.g. <ScriptCatalog.checkCall>
    :param max_steps: only the first steps are listed and checked (a script can have up to a million steps)
    :returns: (lines of the output, number of commands with a problem)
    """

    durations = queue.stepDurations()
    lines = [
        f'Dry run: nothing is sent to the devices. {len(queue.queue)} steps, planned duration {formatDuration(sum(durations))}',
        f'{"Step":>7}  {"Start":>10}  Commands of the step (" | " separates commands that are sent in the same step)',
    ]
    problems = 0
    checked: dict[str, str] = {}
    start = 0.
    for number, (step, duration) in enumerate(zip(queue.queue[:max_steps], durations), 1):
        commands = stepCommands(step)
        lines.append(f'{number:>7}  {formatClock(start):>10}  {"  |  ".join(commands)}')
        for command in commands:
            if check is None or isPrint(command) or command == 'WAIT' or waitSeconds(command) is not None:
                continue
            if isControl(command) and stepCall(command) is None:
                continue
            call = stepCall(command) or command
            # variables from device answers are only known when the script runs: checked with a number
            call = RUNTIME_TOKEN_PATTERN.sub('0', call)
            if command not in checked:
                checked[command] = check(call)
            if checked[command]:
                problems += 1
                lines.append(f'{"":>7}  {"":>10}  ^ problem with "{command}": {checked[command]}')
        start += duration
    if len(queue.queue) > max_steps:
        lines.append(f'... {len(queue.queue) - max_steps} more steps are not listed (and not checked)')
    waits = sum(1 for step in queue.queue for command in stepCommands(step) if isWaitUntil(command))
    waits_text = f', plus the time of {waits} WAIT_UNTIL' if waits else ''
    lines.append(f'End at {formatClock(sum(durations))} (planned, longer if commands take longer than the interval{waits_text})')
    if any(isControl(command) for step in queue.queue for command in stepCommands(step)):
        lines.append('The planned time counts every IF block and ELSE block as executed and no BREAK as taken')
    if check is not None:
        if problems:
            plural = '' if problems == 1 else 's'
            lines.append(f'{problems} command{plural} with a problem (marked with "^"), they would fail')
        else:
            lines.append('All commands are known and have fitting arguments')
    return lines, problems


def splitCommands(command: str) -> list[str]:
    """
    Splits "A(1);B(2)" into ["A(1)", "B(2)"] - several commands in one step (";" inside brackets or quotes is kept)

    :param command: command string
    """

    commands = []
    current = ''
    depth = 0
    quote = ''
    for char in command:
        if quote:
            if char == quote:
                quote = ''
        elif char in '\'"':
            quote = char
        elif char in '([{':
            depth += 1
        elif char in ')]}':
            depth -= 1
        elif char == ';' and depth == 0:
            if current.strip():
                commands.append(current.strip())
            current = ''
            continue
        current += char
    if current.strip():
        commands.append(current.strip())
    return commands


class ScriptLine(NamedTuple):
    """
    One parsed line of a script

    :param number: line number (starting with 1)
    :param indent: number of tabs
    :param kind: 'COMMAND', 'PRINT', 'WAIT', 'VAR', 'WAIT_UNTIL', 'SETVAR' (VAR <name> = <call>), 'IF', 'ELSE' or 'BREAK'
    :param text: command, text of PRINT, seconds of WAIT ('' = one interval), name of the variable,
                 condition of WAIT_UNTIL or IF, "<name> <call>" ('' for ELSE and BREAK)
    :param values: values after the command (not evaluated yet, empty: no values)
    :param source: line without tabs (for error messages)
    """

    number: int
    indent: int
    kind: str
    text: str
    values: list[str]
    source: str


class CommandQueue:
    """
    Container to store command queues

    :param queue: Queue of commands, which can be strings or list of strings
    :param interval: interval of commands
    :param start_time: when command queue was started
    :param command_times: when command times were started
    :param error: error messages
    """

    def __init__(
        self,
        queue: list[str | list[str]],
        interval: float,
        start_time: float = -1,
        command_times: list[float] = None,
        error: str = ''
    ):
        self.queue = queue
        self.interval = interval
        self.start_time = start_time
        if command_times is None:
            command_times = []
        self.command_times = command_times
        self.error = error
        # line number of the error (0: no error or unknown)
        self.error_line = 0
        # step of every ELSE/ENDIF/ENDLOOP control step, e.g. {'ENDIF 3': 12} (where IF and BREAK jump to)
        self.targets: dict[str, int] = {}

    def getQueue(self) -> list[str | list[str]]:
        """Returns the queue"""
        return self.queue

    def stepDurations(self) -> list[float]:
        """Planned duration of every step in seconds"""
        return [stepDuration(stepCommands(step), self.interval) for step in self.queue]

    def duration(self) -> float:
        """Planned duration of the script in seconds (more if commands take longer than the interval)"""
        return sum(self.stepDurations())

    @staticmethod
    def _lineCommand(line: ScriptLine, values: dict[str, str]) -> str | None:
        """
        Command of a line for the given values of the placeholders/variables (None for VAR lines)

        :raises ValueError: if a placeholder has no value or the result is invalid
        """

        if line.kind == 'VAR':
            return None
        if line.kind == 'PRINT':
            # the text is kept as it is, only placeholders/variables with a value are replaced
            return f'PRINT {replaceTokens(line.text, values, strict=False)}'.rstrip()
        if line.kind == 'WAIT':
            if not line.text:
                return 'WAIT'
            text = evaluateText(line.text, values)
            try:
                seconds = float(text)
                if seconds < 0:
                    raise ValueError
            except ValueError:
                raise ValueError(f'"WAIT <seconds>" expects one number >= 0, got "{text}"')
            return f'WAIT {formatNumber(seconds)}'
        if line.kind == 'WAIT_UNTIL':
            condition = parseCondition(line.text)
            call = substituteValues(condition['call'], values)
            limit = evaluateText(condition['value'], values)
            command = f'WAIT_UNTIL {call} {condition["op"]} {limit}'
            for option in ('timeout', 'every'):
                if not condition[option]:
                    continue
                text = evaluateText(condition[option], values)
                try:
                    seconds = float(text)
                    if seconds <= 0:
                        raise ValueError
                except ValueError:
                    raise ValueError(f'{option.upper()} of WAIT_UNTIL expects one number > 0, got "{text}"')
                command += f' {option.upper()} {formatNumber(seconds)}'
            if condition['continue']:
                if not condition['timeout']:
                    raise ValueError('CONTINUE needs a TIMEOUT (the script continues after the timeout instead of stopping)')
                command += ' CONTINUE'
            return command
        if line.kind == 'SETVAR':
            name, rest = line.text.split(' ', 1)
            call, _, fallback = rest.partition(' FALLBACK ')
            command = f'SETVAR {name} {substituteValues(call, values)}'
            if fallback:
                # variables from device answers stay in the fallback until the script runs
                command += f' FALLBACK {evaluateText(fallback, values)}'
            return command
        if line.kind == 'IF':
            # the condition (without the id of the IF): placeholders and known variables are replaced
            condition = parseIf(line.text)
            if CALL_PATTERN.match(condition['left']):
                left = substituteValues(condition['left'], values)
            else:
                left = evaluateText(condition['left'], values)
            return f'{left} {condition["op"]} {evaluateText(condition["right"], values)}'
        return substituteValues(line.text, values)

    @staticmethod
    def _buildCommands(
        lines: list[ScriptLine],
        index: int = 0,
        loop_values: dict[str, str] | None = None,
        variables: dict[str, str] | None = None,
        ids: Iterator[int] | None = None,
        loop_id: int | None = None,
        breaks: set[int] | None = None
    ) -> tuple[list[str | list[str]], int]:
        """
        Builds the steps from the lines. An indented block is a loop: it is executed for every value of the line
        directly above it (the first step of the block is combined with the command of that line, a VAR line has no
        command of its own). Lines on the same level are executed one after another.
        The block of an IF (and ELSE) is executed when the script runs, depending on the condition: control steps
        "IF <id> <condition>", "ELSE <id>", "ENDIF <id>" mark it; "BREAK <id>" jumps behind "ENDLOOP <id>" of its loop.

        :param lines: parsed lines in the order of the script
        :param index: index of the first line of this level
        :param loop_values: values of the enclosing loop lines {'%1': value, '%2': value, ...}
        :param variables: variables {'$name': value} (a VAR line without block sets a variable for the following lines)
        :param ids: numbers of the IF blocks and loops (unique in the script, also for every repetition of a loop)
        :param loop_id: number of the innermost loop (where a BREAK leaves), None outside of loops
        :param breaks: numbers of the loops with a BREAK (they get an ENDLOOP step)
        :returns: (steps, index of the first line that does not belong to this level anymore)
        :raises ScriptError: if a line cannot be built
        """

        loop_values = dict(loop_values or {})
        variables = dict(variables or {})
        if ids is None:
            ids = count(1)
        if breaks is None:
            breaks = set()

        steps = []
        level = lines[index].indent if index < len(lines) else 0
        while index < len(lines) and lines[index].indent == level:
            line = lines[index]
            has_block = index + 1 < len(lines) and lines[index + 1].indent > level

            if line.kind == 'BREAK':
                if has_block:
                    raise ScriptError(line.number, line.source, 'BREAK cannot have an indented block')
                if loop_id is None:
                    raise ScriptError(line.number, line.source, 'BREAK leaves a loop: it is only possible inside the indented block of a line with values (or of an IF in it)')
                steps.append(f'BREAK {loop_id}')
                breaks.add(loop_id)
                index += 1
                continue

            if line.kind == 'ELSE':
                raise ScriptError(line.number, line.source, 'ELSE needs an IF with an indented block directly above it (with the same indentation)')

            if line.kind == 'IF':
                if not has_block:
                    raise ScriptError(line.number, line.source, 'IF needs an indented block below (executed if the condition is true)')
                try:
                    condition = CommandQueue._lineCommand(line, {**loop_values, **variables})
                except ValueError as error:
                    raise ScriptError(line.number, line.source, str(error))
                if_id = next(ids)
                block, index = CommandQueue._buildCommands(lines, index + 1, loop_values, variables, ids, loop_id, breaks)
                steps.append(f'IF {if_id} {condition}')
                steps.extend(block)
                if index < len(lines) and lines[index].indent == level and lines[index].kind == 'ELSE':
                    else_line = lines[index]
                    if not (index + 1 < len(lines) and lines[index + 1].indent > level):
                        raise ScriptError(else_line.number, else_line.source, 'ELSE needs an indented block below (executed if the condition of the IF is false)')
                    else_block, index = CommandQueue._buildCommands(lines, index + 1, loop_values, variables, ids, loop_id, breaks)
                    steps.append(f'ELSE {if_id}')
                    steps.extend(else_block)
                steps.append(f'ENDIF {if_id}')
                continue

            try:
                context = {**loop_values, **variables}
                # variables from device answers ("VAR <name> = <call>") are only known when the script runs, value = name
                runtime = []
                for argument in line.values:
                    runtime += [token for token in RUNTIME_TOKEN_PATTERN.findall(argument) if context.get(token) == token]
                if runtime:
                    raise ValueError(f'{runtime[0]} is read from a device when the script runs, it can only be used in commands, PRINT and WAIT_UNTIL (not as values, ranges or WAIT times)')
                wait_tokens = RUNTIME_TOKEN_PATTERN.findall(line.text)
                if line.kind == 'WAIT' and any(context.get(token) == token for token in wait_tokens):
                    raise ValueError('a variable from a device answer cannot be a WAIT time (use WAIT_UNTIL for conditions)')

                if line.kind == 'SETVAR':
                    if has_block:
                        raise ValueError('"VAR <name> = <call>" reads one value, it cannot have an indented block')
                    name = line.text.split(' ', 1)[0]
                    steps.append(CommandQueue._lineCommand(line, context))
                    variables[f'${name}'] = f'${name}'
                    index += 1
                    continue

                values = [None]
                if line.values:
                    values = [value for argument in line.values for value in evaluateValues(argument, context)]

                # VAR without block: variable for the following lines of this level (and their blocks)
                if line.kind == 'VAR' and not has_block:
                    if len(values) != 1:
                        raise ValueError(f'VAR with several values needs an indented block below (a loop over the values)')
                    variables[f'${line.text}'] = values[0]
                    index += 1
                    continue

                entries = []
                for value in values:
                    value_context = dict(context)
                    if value is not None:
                        value_context['%'] = value
                        value_context[f'%{level + 1}'] = value
                        if line.kind == 'VAR':
                            value_context[f'${line.text}'] = value
                    entries.append((value_context, CommandQueue._lineCommand(line, value_context)))
            except ValueError as error:
                raise ScriptError(line.number, line.source, str(error))

            if not has_block:
                steps.extend(command for _, command in entries if command is not None)
                index += 1
            else:
                next_index = index + 1
                block_loop_id = next(ids)
                for value_context, command in entries:
                    block_loop_values = {}
                    for key, value in value_context.items():
                        if key.startswith('%') and key != '%':
                            block_loop_values[key] = value
                    block_variables = {key: value for key, value in value_context.items() if key.startswith('$')}
                    block, next_index = CommandQueue._buildCommands(
                        lines,
                        index + 1,
                        block_loop_values,
                        block_variables,
                        ids,
                        block_loop_id,
                        breaks
                    )
                    if command is None:
                        steps.extend(block)
                    elif not block:
                        steps.append(command)
                    else:
                        first = block[0].copy() if isinstance(block[0], list) else [block[0]]
                        first.insert(0, command)
                        steps.append(first)
                        steps.extend(block[1:])
                    if len(steps) > MAX_STEPS:
                        raise ScriptError(line.number, line.source, f'the script has more than {MAX_STEPS} steps')
                # a BREAK in the block continues behind all repetitions of the loop
                if block_loop_id in breaks:
                    steps.append(f'ENDLOOP {block_loop_id}')
                index = next_index
        return steps, index

    @staticmethod
    def _parseLine(line_nbr: int, indent: int, line: str) -> ScriptLine:
        """
        Parses one line (without tabs, not empty, no comment)

        :raises ScriptError: if the line is invalid
        """

        # PRINT <text>: the text is shown in the output and written to the results (spaces are kept)
        if line.split(' ')[0].upper() == 'PRINT':
            return ScriptLine(line_nbr, indent, 'PRINT', line[len('PRINT'):].strip(), [], line)

        parts = [part for part in line.split(' ') if part]
        func_name = parts[0]

        def values(start: int) -> list[str]:
            """Values after the command, separated by commas (spaces are removed)"""
            text = ''.join(parts[start:])
            return text.split(',') if text else []

        if func_name.upper() == 'TIME':
            raise ScriptError(line_nbr, line, 'TIME already set in line 1')

        # IF <call or value> <comparison> <value>: the indented block only runs if the condition is true (ELSE: if not)
        if func_name.upper() == 'IF':
            condition = parseIf(line[len(func_name):])
            if condition is None:
                raise ScriptError(
                    line_nbr,
                    line,
                    '"IF <DEVICE:function(...) or value> <comparison> <value>" expected, comparisons: < <= > >= == !=, e.g. "IF PRESSURE:getPressure(0) > 1E-6", "IF $i >= 5" or "IF LASER:stGet() == \'Standby\'"'
                )
            if ';' in condition['left']:
                raise ScriptError(line_nbr, line, 'IF reads one device call, ";" is not possible')
            return ScriptLine(line_nbr, indent, 'IF', line[len(func_name):].strip(), [], line)

        # ELSE: block if the condition of the IF above is false, BREAK: leaves the loop
        if func_name.upper() in ('ELSE', 'BREAK'):
            if len(parts) > 1:
                raise ScriptError(line_nbr, line, f'{func_name.upper()} has no arguments (the block of ELSE is indented below it)')
            return ScriptLine(line_nbr, indent, func_name.upper(), '', [], line)

        # WAIT_UNTIL <call> <comparison> <value> [TIMEOUT <seconds>] [EVERY <seconds>]: reads the device again and again
        if func_name.upper() == 'WAIT_UNTIL':
            condition = parseCondition(line[len(func_name):])
            if condition is None:
                raise ScriptError(
                    line_nbr,
                    line,
                    '"WAIT_UNTIL <DEVICE:function(...)> <comparison> <value> [TIMEOUT <seconds>] [EVERY <seconds>] [CONTINUE]" expected, comparisons: < <= > >= == !=, e.g. "WAIT_UNTIL PRESSURE:getPressure(0) < 1E-8 TIMEOUT 3600 EVERY 5"'
                )
            if ';' in condition['call']:
                raise ScriptError(line_nbr, line, 'WAIT_UNTIL reads one device call, ";" is not possible')
            for option in ('timeout', 'every'):
                if condition[option] and not TOKEN_PATTERN.search(condition[option]):
                    try:
                        if float(condition[option]) <= 0:
                            raise ValueError
                    except ValueError:
                        raise ScriptError(line_nbr, line, f'{option.upper()} expects a number of seconds > 0')
            return ScriptLine(line_nbr, indent, 'WAIT_UNTIL', line[len(func_name):].strip(), [], line)

        # WAIT: one interval, WAIT <seconds>: this step takes the given time instead of the interval,
        # WAIT % <values>: wait times as loop values, WAIT $t / WAIT %1*2: wait time from a variable/loop
        if func_name.upper().startswith('WAIT'):
            if func_name.upper() != 'WAIT':
                raise ScriptError(line_nbr, line, 'unknown statement, did you mean "WAIT", "WAIT <seconds>", "WAIT % <values>" or "WAIT_UNTIL <condition>"?')
            seconds = parts[1] if len(parts) > 1 else ''
            wait_values = values(2)
            if OWN_PLACEHOLDER_PATTERN.search(seconds) and not wait_values:
                raise ScriptError(line_nbr, line, '"%" in WAIT, but no values are given (e.g. "WAIT % 1, 2, 5")')
            if wait_values and not OWN_PLACEHOLDER_PATTERN.search(seconds):
                raise ScriptError(line_nbr, line, f'values were given, but no "%" in WAIT (e.g. "WAIT % 1, 2, 5")')
            if seconds and not TOKEN_PATTERN.search(seconds):
                try:
                    if float(seconds) < 0:
                        raise ValueError
                except ValueError:
                    raise ScriptError(line_nbr, line, '"WAIT <seconds>" expects one number >= 0')
            return ScriptLine(line_nbr, indent, 'WAIT', seconds, wait_values, line)

        # VAR <name> = <call>: variable from the answer of a device (the first number, read when the script runs)
        device_variable = DEVICE_VARIABLE_PATTERN.match(line)
        if func_name.upper() == 'VAR' and device_variable is not None:
            name, call = device_variable.group('name'), device_variable.group('call').strip()
            # FALLBACK <value>: used instead of stopping the script if the device answers with an error
            fallback = ''
            with_fallback = FALLBACK_PATTERN.match(call)
            if with_fallback is not None:
                call, fallback = with_fallback.group('call').strip(), with_fallback.group('fallback')
            if not VARIABLE_NAME_PATTERN.match(name):
                raise ScriptError(line_nbr, line, f'"{name}" is not a valid name (letters, digits and "_", not starting with a digit)')
            if not CALL_PATTERN.match(call) or ';' in call or ' ' in call:
                raise ScriptError(
                    line_nbr,
                    line,
                    '"VAR <name> = <DEVICE:function(...)> [FALLBACK <value>]" expects one device call without spaces, '
                    'e.g. "VAR i = ELECTROMETER:readAverage(10)" or "VAR p = PRESSURE:getPressure(0) FALLBACK 1E-3"'
                )
            text = f'{name} {call} FALLBACK {fallback}' if fallback else f'{name} {call}'
            return ScriptLine(line_nbr, indent, 'SETVAR', text, [], line)

        # VAR <name> <values>: loop over the values (with indented block) or a variable for the following lines
        if func_name.upper() == 'VAR':
            if len(parts) < 3:
                raise ScriptError(line_nbr, line, '"VAR <name> <values>" expects a name and values, e.g. "VAR u 0:100:10"')
            name = parts[1].lstrip('$')
            if not VARIABLE_NAME_PATTERN.match(name):
                raise ScriptError(line_nbr, line, f'"{parts[1]}" is not a valid name (letters, digits and "_", not starting with a digit)')
            return ScriptLine(line_nbr, indent, 'VAR', name, values(2), line)

        command_values = values(1)
        if OWN_PLACEHOLDER_PATTERN.search(func_name) and not command_values:
            raise ScriptError(line_nbr, line, '"%" in function, but no arguments are given')
        if command_values and not OWN_PLACEHOLDER_PATTERN.search(func_name):
            raise ScriptError(line_nbr, line, 'arguments were given, but no "%" in function')
        return ScriptLine(line_nbr, indent, 'COMMAND', func_name, command_values, line)

    @classmethod
    def parseScript(
        cls,
        script: str,
        indent_char: str = '\t',
        comment_char: str = '#'
    ) -> Self:
        """
        Parse provided script and return <CommandQueue> container (with the error message in <error> if it is invalid)

        :param script: script to be parsed
        :param indent_char: character as indent
        :param comment_char: character for commenting (only at line begin)
        """

        cmd_queue = cls([], -1)

        # line number of the first line that is not empty (the line numbers of the errors are the ones of the editor)
        first_line = script[:len(script) - len(script.lstrip())].count('\n') + 1
        script = script.strip()
        script_split = script.split('\n')

        # check if we have script
        if not script:
            cmd_queue.error = 'Empty file'
            cmd_queue.error_line = 1
            return cmd_queue

        # first line is TIME
        args = script_split[0].split()
        first_line_error = len(args) != 2 or args[0].upper() != 'TIME'
        try:
            cmd_queue.interval = float(args[1])
            if cmd_queue.interval < 0:
                first_line_error = True
        except (ValueError, IndexError):
            first_line_error = True

        if first_line_error:
            cmd_queue.interval = -1
            cmd_queue.error = f'Line {first_line}: "{script_split[0].strip()}": "TIME <seconds>" is expected!'
            cmd_queue.error_line = first_line
            return cmd_queue

        # Parse all other lines
        lines = []
        try:
            for line_nbr, line in enumerate(script_split[1:], first_line + 1):

                # strip right side of line
                line = line.rstrip()

                indent = 0
                while line:
                    if not line[0] == indent_char:
                        break
                    indent += 1
                    line = line[1:]

                # check if line is empty or commented out
                if not line or line.startswith(comment_char):
                    continue

                lines.append(cls._parseLine(line_nbr, indent, line))

            # command builder (indented blocks are loops of the line above)
            cmd_queue.queue, index = cls._buildCommands(lines)
            if index < len(lines):
                raise ScriptError(lines[index].number, lines[index].source, 'indentation is less than in the first line of the script')
            # where IF, ELSE and BREAK jump to
            for step_index, step in enumerate(cmd_queue.queue):
                for command in stepCommands(step):
                    if isControl(command) and command.split(' ')[0] in ('ELSE', 'ENDIF', 'ENDLOOP'):
                        cmd_queue.targets[command] = step_index

        except ScriptError as error:
            cmd_queue.queue = []
            cmd_queue.error = str(error)
            cmd_queue.error_line = error.line_nbr

        return cmd_queue


class ScriptServerWorkerSignals(QObject):
    """
    Signals for <ScriptServerWorker>

    log: log messages
    finish: only signal on finish
    result: (elapsed time, step, command, answer) of every sent command
    """

    log = pyqtSignal(str)
    finish = pyqtSignal()
    result = pyqtSignal(float, int, str, str)


class ScriptServerWorker(QRunnable):
    """
    Threaded ScriptServer for communicating with socket server

    :param command_queue: filled <CommandQueue> object
    :param socket_connection: opened socket
    :param encoding: encoding of socket
    """

    def __init__(
        self,
        command_queue: CommandQueue,
        socket_connection: socket,
        encoding: str = 'utf-8'
    ):
        super().__init__()
        self.command_queue = command_queue
        self.socket_connection = socket_connection
        self.encoding = encoding

        self.signal = ScriptServerWorkerSignals()

        self.command_queue_idx = 0
        self.is_running = False
        # time (time()) when the next step is executed
        self.next_time = 0.
        # variables from device answers ("VAR <name> = <call>"), {'$name': value}
        self.variables: dict[str, str] = {}
        # why the script stopped by itself ('' if it finished or was stopped by the user)
        self.error = ''
        # received data after the last complete answer (answers are single lines)
        self.buffer = b''

    def stepDuration(self, commands: list[str]) -> float:
        """Duration of a step (see <stepDuration>)"""
        return stepDuration(commands, self.command_queue.interval)

    @pyqtSlot()
    def run(self):
        """Called when worker is started"""

        self.is_running = True
        self.command_queue.start_time = time()
        self.next_time = self.command_queue.start_time

        while self.is_running:
            if time() < self.next_time:
                sleep(0.001)
                continue

            self.nextCommand()

    def nextCommand(self):
        """Executes next command"""

        if self.socket_connection is None:
            raise ConnectionError('ScriptServer did not establish connection yet')

        if self.command_queue_idx >= len(self.command_queue.queue):
            self.signal.log.emit('ScriptServer executed all commands')
            self.signal.finish.emit()
            self.is_running = False
            return

        # several commands in one step: nested loops and "A;B"
        commands = stepCommands(self.command_queue.queue[self.command_queue_idx])
        # the time of the next step is counted from the planned time of this step (no drift)
        self.next_time += self.stepDuration(commands)

        for command in commands:
            if not self.is_running:
                return
            if command == 'WAIT' or waitSeconds(command) is not None:
                continue
            if isControl(command):
                try:
                    target = self.control(command)
                except ValueError as error:
                    self.fail(f'"{command}": {error}')
                    return
                except OSError as error:
                    if self.is_running:
                        self.fail(f'"{command}": connection to the CommandServer lost ({error})')
                    return
                if target is not None:
                    # the rest of this step is skipped, the script continues with the target step
                    self.command_queue_idx = target
                    return
                continue
            if isPrint(command):
                elapsed_time = time() - self.command_queue.start_time
                text = replaceTokens(command[len('PRINT'):].strip(), self.variables, strict=False)
                self.signal.log.emit(f'PRINT at {elapsed_time:.3f} seconds: {text}')
                # empty state: no command was sent
                self.signal.result.emit(elapsed_time, self.command_queue_idx, 'PRINT', f':{text}')
                continue
            try:
                if isWaitUntil(command):
                    if not self.waitUntil(command):
                        return
                    # the following steps are planned from the end of the wait (no burst of steps to catch up)
                    self.next_time = max(
                        self.next_time,
                        time() + self.stepDuration([c for c in commands if not isWaitUntil(c) and not isPrint(c)])
                    )
                    continue
                if isSetVariable(command):
                    _, name, rest = command.split(' ', 2)
                    call, _, fallback = rest.partition(' FALLBACK ')
                    answer = self.send(self.substituteVariables(call))
                    value = answerValue(answer)
                    if value is None and not fallback:
                        self.fail(f'VAR {name}: "{call}" answered with an error ("{answer}"), the variable has no value')
                        return
                    if value is None:
                        self.variables[f'${name}'] = evaluateText(fallback, self.variables)
                        self.signal.log.emit(
                            f'VAR ${name} = {self.variables[f"${name}"]} (FALLBACK: "{call}" answered with an error "{answer}")'
                        )
                        continue
                    self.variables[f'${name}'] = formatNumber(value) if isinstance(value, float) else value
                    self.signal.log.emit(f'VAR ${name} = {self.variables[f"${name}"]}')
                    continue
                self.send(self.substituteVariables(command))
            except ValueError as error:
                self.fail(f'"{command}": {error}')
                return
            except OSError as error:
                # e.g. the CommandServer was restarted (ConnectionError is an OSError)
                if self.is_running:
                    self.fail(f'"{command}": connection to the CommandServer lost ({error})')
                return

        self.command_queue_idx += 1

    def control(self, command: str) -> int | None:
        """
        Executes a control step of IF, ELSE or BREAK

        :param command: "IF <id> <condition>", "ELSE <id>", "ENDIF <id>", "BREAK <id>" or "ENDLOOP <id>"
        :returns: step to continue with (None: the next command)
        :raises ValueError: if the condition cannot be evaluated
        """

        keyword, control_id, *rest = command.split(' ', 2)
        targets = self.command_queue.targets
        if keyword == 'IF':
            fulfilled, text = self.evaluateCondition(rest[0])
            elapsed_time = time() - self.command_queue.start_time
            self.signal.log.emit(f'IF {text}: {"true" if fulfilled else "false"}')
            # empty state: no command was sent
            self.signal.result.emit(elapsed_time, self.command_queue_idx, f'IF {rest[0]}', f':{text}: {fulfilled}')
            if fulfilled:
                return None
            if f'ELSE {control_id}' in targets:
                return targets[f'ELSE {control_id}'] + 1
            return targets[f'ENDIF {control_id}']
        if keyword == 'ELSE':
            # the block of the IF was executed: the ELSE block is skipped
            return targets[f'ENDIF {control_id}']
        if keyword == 'BREAK':
            self.signal.log.emit('BREAK: the loop is left')
            return targets[f'ENDLOOP {control_id}']
        return None

    def evaluateCondition(self, text: str) -> tuple[bool, str]:
        """
        Evaluates the condition of an IF: a device call is sent (its first number or text is compared), variables from
        device answers are replaced

        :param text: "<left> <comparison> <right>" (placeholders already replaced)
        :returns: (condition is true, condition with the values for the output)
        :raises ValueError: if the device answers with an error or the values cannot be compared
        """

        condition = parseIf(text)
        left = condition['left']
        if CALL_PATTERN.match(left):
            answer = self.send(self.substituteVariables(left))
            left_value = answerValue(answer)
            if left_value is None:
                raise ValueError(f'"{left}" answered with an error ("{answer}")')
        else:
            left_value = evaluateText(left, self.variables)
        right_value = evaluateText(condition['right'], self.variables)
        left_text = formatNumber(left_value) if isinstance(left_value, float) else left_value
        fulfilled = compareValues(left_value, condition['op'], right_value)
        return fulfilled, f'{left_text} {condition["op"]} {right_value}'

    def substituteVariables(self, command: str) -> str:
        """Replaces the variables from device answers in a command (math in the arguments is calculated)"""
        return substituteValues(command, self.variables) if RUNTIME_TOKEN_PATTERN.search(command) else command

    def send(self, command: str) -> str:
        """Sends one command, returns the answer (written to the log and the results)"""

        self.socket_connection.sendall(f'{command}\n'.encode(self.encoding))
        elapsed_time = time() - self.command_queue.start_time
        self.command_queue.command_times.append(elapsed_time)
        while b'\n' not in self.buffer:
            data = self.socket_connection.recv(4096)
            if not data:
                raise ConnectionError('the CommandServer closed the connection')
            self.buffer += data
        line, _, self.buffer = self.buffer.partition(b'\n')
        recv_msg = line.decode(self.encoding)
        self.signal.log.emit(f'ScriptServer sent "{command}" at {elapsed_time:.3f} seconds and received "{recv_msg}"')
        self.signal.result.emit(elapsed_time, self.command_queue_idx, command, recv_msg)
        return recv_msg

    def fail(self, message: str):
        """Stops the script because of an error in a step"""

        self.error = message
        elapsed_time = time() - self.command_queue.start_time
        self.signal.log.emit(f'Script stopped at {elapsed_time:.3f} seconds: {message}')
        self.signal.result.emit(elapsed_time, self.command_queue_idx, 'STOPPED', f'1:{message}')
        self.is_running = False
        self.signal.finish.emit()

    def waitUntil(self, command: str) -> bool:
        """
        WAIT_UNTIL: reads the device again and again until the condition is true (every reading is in the results).
        An error answer counts as "not yet". False if the script was stopped or the timeout is over (the script stops).
        """

        condition = parseCondition(command[len('WAIT_UNTIL '):])
        compare = COMPARISONS[condition['op']]
        timeout = float(condition['timeout']) if condition['timeout'] else None
        every = float(condition['every']) if condition['every'] else (self.command_queue.interval or 1.)
        every = max(MIN_CONDITION_INTERVAL, every)
        start = time()
        timeout_text = f', timeout {formatNumber(timeout)} s' if timeout else ''
        self.signal.log.emit(f'WAIT_UNTIL {condition["call"]} {condition["op"]} {condition["value"]} (every {formatNumber(every)} s{timeout_text})')
        while self.is_running:
            limit = condition['value']
            if RUNTIME_TOKEN_PATTERN.search(limit):
                limit = evaluateText(limit, self.variables)
            try:
                limit_value = float(limit)
            except ValueError:
                raise ValueError(f'the value to compare with is not a number: "{limit}"')
            value = answerValue(self.send(self.substituteVariables(condition['call'])))
            if isinstance(value, float) and compare(value, limit_value):
                self.signal.log.emit(f'WAIT_UNTIL fulfilled after {time() - start:.1f} s: {formatNumber(value)} {condition["op"]} {formatNumber(limit_value)}')
                return True
            if timeout is not None and time() - start >= timeout:
                message = f'WAIT_UNTIL {condition["call"]} {condition["op"]} {limit} was not fulfilled within {formatNumber(timeout)} s (last value: {value})'
                if condition['continue']:
                    elapsed_time = time() - self.command_queue.start_time
                    self.signal.log.emit(f'{message}, the script continues (CONTINUE)')
                    self.signal.result.emit(elapsed_time, self.command_queue_idx, 'WAIT_UNTIL', f'1:{message}, continued')
                    return True
                self.fail(message)
                return False
            wake = time() + every if timeout is None else min(time() + every, start + timeout)
            while self.is_running and time() < wake:
                sleep(min(0.05, max(0., wake - time())))
        return False

    def stop(self):
        """Stops execution of commands"""
        self.is_running = False


class ScriptServer(QObject):
    """
    Server to execute scripts on the <CommandServer>

    :param script: script to be executed
    :param host: hostname or ip
    :param port: port that the server will run on
    :param encoding: used encoding
    :param debug: if debug messages should be displayed
    :param results_file: CSV file of every command and its answer (None: no file),
                         the output (log) of the script goes into a file with the same name and the extension ".log"
    :param result_elements: data elements of the answer of a function: (device, function) -> ((name, unit), ...) or None
                            (e.g. ScriptCatalog.resultElements). Known answers get the unit, a description of the
                            elements and every element in its own column (value, value_2, value_3, ...)
    """

    log = pyqtSignal(str)
    finish = pyqtSignal()

    # local ports of the connections of running scripts: the CommandServer does not log them as client events (the Scripts
    # tab logs its own events)
    client_ports: set[int] = set()

    results_header = ['time_s', 'step', 'command', 'state', 'answer', 'value', 'unit', 'elements']

    def __init__(
        self,
        script: str,
        host: str = DefaultParams.cs_host,
        port: int = DefaultParams.cs_port,
        encoding: str = DefaultParams.cs_encoding,
        debug: bool = False,
        results_file: str | Path | None = None,
        result_elements: Callable[[str, str], ResultElements | None] | None = None
    ):
        super().__init__()
        self.script = script
        self.results_file = Path(results_file) if results_file is not None else None
        self.log_file = self.results_file.with_suffix('.log') if self.results_file is not None else None
        self.result_elements = result_elements

        self.command_queue = CommandQueue.parseScript(script)
        if self.command_queue.error or self.command_queue.interval == -1:
            raise ValueError(self.command_queue.error)

        # columns value_2, value_3, ... for the functions of the script with several data elements
        self.extra_value_columns = 0
        for step in self.command_queue.queue:
            for command in stepCommands(step):
                self.extra_value_columns = max(self.extra_value_columns, len(self.elementsOf(command)) - 1)
        self.header = self.results_header + [f'value_{index + 2}' for index in range(self.extra_value_columns)]

        # remaining planned time from every step to the end (for the progress)
        self.remaining_durations = [0.] * (len(self.command_queue.queue) + 1)
        for index, duration in reversed(list(enumerate(self.command_queue.stepDurations()))):
            self.remaining_durations[index] = self.remaining_durations[index + 1] + duration

        self.host = host
        self.port = port
        self.encoding = encoding
        self.debug = debug

        self.socket = socket(AF_INET, SOCK_STREAM)
        # the port is known before the CommandServer accepts the connection
        self.socket.bind(('', 0))
        self.client_port = self.socket.getsockname()[1]
        ScriptServer.client_ports.add(self.client_port)
        try:
            self.socket.connect((self.host, self.port))
        except OSError:
            self.closeSocket()
            raise
        if self.debug:
            GlobalConf.logger.debug(f'ScriptServer connected to "{self.host}:{self.port}"')

        self.worker = ScriptServerWorker(self.command_queue, self.socket)
        self.worker.signal.log.connect(self.handleLog)
        self.worker.signal.finish.connect(self.handleFinish)
        self.worker.signal.result.connect(self.handleResult)

        if self.results_file is not None:
            self.results_file.parent.mkdir(parents=True, exist_ok=True)
            with open(self.results_file, 'w', newline='', encoding='utf-8') as file:
                csv.writer(file).writerow(self.header)

    def elementsOf(self, command: str) -> ResultElements:
        """Data elements of the answer of the (first) device call of a command (empty if unknown)"""

        if self.result_elements is None:
            return ()
        match = DEVICE_CALL_PATTERN.search(command)
        if match is None:
            return ()
        try:
            return tuple(self.result_elements(match.group(1), match.group(2)) or ())
        except Exception as error:
            GlobalConf.logger.debug(f'ScriptServer: data elements of "{command}" unknown: {error}')
            return ()

    @pyqtSlot(float, int, str, str)
    def handleResult(self, elapsed_time: float, step: int, command: str, answer: str):
        """
        Writes the answer of a command into the results file (state 0: no error, value: first number of the answer).
        Answers with known data elements get the unit, a description and every element in its own column
        """

        if self.results_file is None:
            return
        state, _, answer_text = answer.partition(':')
        numbers = NUMBER_PATTERN.findall(answer_text) if state == '0' else []
        value = numbers[0] if numbers and answer_text.strip() not in ('None', 'Ok') else ''
        unit, description, values = '', '', []
        if state == '0':
            unit, description, values = resultColumns(self.elementsOf(command), answer_text)
        if values:
            value = values[0]
        extra = (values[1:] + [''] * self.extra_value_columns)[:self.extra_value_columns]
        try:
            with open(self.results_file, 'a', newline='', encoding='utf-8') as file:
                row = [f'{elapsed_time:.3f}', step + 1, command, state, answer_text, value, unit, description]
                csv.writer(file).writerow(row + extra)
        except OSError as error:
            GlobalConf.logger.error(f'ScriptServer: could not write results to "{self.results_file}": {error}')

    @pyqtSlot(str)
    def handleLog(self, log: str):
        """Handles log signals (also written to the log file)"""
        if self.debug:
            GlobalConf.logger.debug(log)
        if self.log_file is not None:
            try:
                with open(self.log_file, 'a', encoding='utf-8') as file:
                    file.write(f'{datetime.now():%Y-%m-%d %H:%M:%S.%f}'[:-3] + f' {log}\n')
            except OSError as error:
                GlobalConf.logger.error(f'ScriptServer: could not write the log to "{self.log_file}": {error}')
        self.log.emit(log)

    @pyqtSlot()
    def handleFinish(self):
        """Handles finish signals"""
        if self.debug:
            GlobalConf.logger.debug('ScriptServer finished')
        self.finish.emit()
        self.closeSocket()

    def start(self):
        """Starts the execution of commands"""
        QThreadPool.globalInstance().start(self.worker)

    def stop(self):
        """Stops execution of commands"""
        self.worker.stop()
        self.closeSocket()

    def closeSocket(self):
        """Closes the connection to the CommandServer"""
        self.socket.close()
        ScriptServer.client_ports.discard(self.client_port)

    def isRunning(self) -> bool:
        """Determines if script server is running"""
        return self.worker.is_running

    def duration(self) -> float:
        """Planned duration of the script in seconds"""
        return self.remaining_durations[0]

    def progressInfo(self) -> tuple[int, int, float, float]:
        """
        Returns (executed steps, number of steps, seconds until the next step, remaining seconds).
        The remaining time is the planned time, it is longer if commands take longer than the interval.
        """

        steps = len(self.command_queue.queue)
        index = min(self.worker.command_queue_idx, steps)
        if not self.worker.is_running:
            return index, steps, 0., self.remaining_durations[index] if index < steps else 0.
        until_next = max(0., self.worker.next_time - time())
        return index, steps, until_next, until_next + self.remaining_durations[index]

    def progress(self) -> int:
        """Returns the progress in percent (planned time)"""

        total = self.duration()
        steps = len(self.command_queue.queue)
        if not steps:
            return 0
        index, _, _, remaining = self.progressInfo()
        if total <= 0:
            return round(100 * index / steps)
        return max(0, min(100, round(100 * (total - remaining) / total)))


def main():
    """Parses the example script and prints its dry run (nothing is sent to the CommandServer or the devices)"""

    logging.basicConfig(level=logging.DEBUG)

    script = """
TIME 10
# first line always has to specify the interval of the commands
# lines with a '#' are treated as comment and are ignored
# in line comments do not work
# empty lines will also be ignored

# sleep statement does nothing for a 'cycle'
WAIT
# waits 5 seconds (this step takes 5 s instead of the interval)
WAIT 5
# PRINT writes the text into the output and the results (takes no time)
PRINT starting the laser scan

# commands will be set one after another
# '%' can be used as placeholder and following arguments will be placed inside
# basic math with '%' is calculated, e.g. -%, %+5, %*10, (%-1)/2, abs(%), max(%,0) (no spaces in the command)
LASER:rlSet(%) 23, 24

# %1, %2, ... are the values of the enclosing loop lines (%1: line without tab, %2: line with one tab, ...)
# VAR <name> <values> loops the indented block over the values ($name in the commands, no step of its own),
# VAR <name> <value> without block is a variable for the following lines; WAIT % <values>: wait times as loop values
VAR umax 100
PSU:voltageSet(0,%) 0:$umax:50
\tPSU:voltageSet(1,-%1/2+%) 0, 5
\t\tWAIT % 1, 2

# Tabs '\t' are treated as loops
\tLASER:rrSet(%) 10, 1

# the total code will actually perform following commands:
# (0: wait)
# 1: LASER:rlSet(23) AND LASER:rrSet(10)
# 2: LASER:rrSet(1)
# 3: LASER:rlSet(24) AND LASER:rrSet(10)
# 4: LASER:rrSet(1)
    """

    queue = CommandQueue.parseScript(script)
    if queue.error:
        print(queue.error)
        return
    lines, _ = dryRun(queue)
    print('\n'.join(lines))


if __name__ == '__main__':
    main()
