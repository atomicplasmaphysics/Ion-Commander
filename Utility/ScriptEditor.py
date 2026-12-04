import ast
import inspect
import re
from functools import lru_cache
from html import escape
from typing import NamedTuple, Callable


from PyQt6.QtCore import Qt, QEvent, QModelIndex, QPoint, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QSyntaxHighlighter, QTextCharFormat, QColor, QFont, QPalette, QStandardItemModel, QStandardItem, QTextCursor,
    QKeySequence, QTextDocument, QKeyEvent, QFocusEvent
)
from PyQt6.QtWidgets import (
    QCompleter, QToolTip, QWidget, QHBoxLayout, QLineEdit, QPushButton, QCheckBox, QLabel, QToolButton, QApplication,
    QPlainTextEdit
)


from Config.GlobalConf import GlobalConf

from Utility.Layouts import FileEditor


class ScriptFunction(NamedTuple):
    """
    Function of a device that can be called by scripts

    :param name: name of the function
    :param parameters: parameter names (without self)
    :param signature: full signature with annotations and defaults (without self)
    :param doc: docstring
    :param call_signature: signature without self to check the arguments, None if unknown
    """

    name: str
    parameters: list[str]
    signature: str
    doc: str
    call_signature: inspect.Signature | None = None


# statements of the script language (see Socket/ScriptServer.py): name -> description
SCRIPT_KEYWORDS = {
    'TIME': 'TIME <seconds>\nInterval between the steps (first line of every script)',
    'WAIT': 'WAIT: does nothing for one interval\nWAIT <seconds>: this step takes the given time\nWAIT % <values>: wait times as loop values',
    'VAR': 'VAR <name> <values>: loop of the indented block over the values ($name)\nVAR <name> <value>: variable for the following lines\n'
           'VAR <name> = DEVICE:function(...): variable from the answer of a device (first number), read when the script runs,\n'
           '    usable in commands, PRINT and WAIT_UNTIL (e.g. VAR i = ELECTROMETER:readAverage(10), then PSU:voltageSet(0,$i*1E12))\n'
           'VAR <name> = DEVICE:function(...) FALLBACK <value>: the value if the device answers with an error (instead of\n'
           '    stopping the script), e.g. VAR p = PRESSURE:getPressure(0) FALLBACK 1000',
    'WAIT_UNTIL': 'WAIT_UNTIL DEVICE:function(...) <comparison> <value> [TIMEOUT <seconds>] [EVERY <seconds>] [CONTINUE]\n'
                  'Reads the device again and again (every EVERY seconds, default: TIME) until the condition is true, e.g.\n'
                  '    WAIT_UNTIL PRESSURE:getPressure(0) < 1E-8 TIMEOUT 3600 EVERY 5\n'
                  'Comparisons: < <= > >= == !=, the first number of the answer is compared (True/False = 1/0).\n'
                  'Every reading is written to the results. After TIMEOUT the script stops, with CONTINUE it goes on\n'
                  '(no TIMEOUT: waits until Stop). An error answer (device not connected) counts as "not yet".',
    'PRINT': 'PRINT <text>\nWrites the text into the output and the results (takes no time, %, %1 and $name are replaced)',
    'IF': 'IF <DEVICE:function(...) or value> <comparison> <value>\n'
          'The indented block below only runs if the condition is true (checked when the script reaches the line), e.g.\n'
          '    IF PRESSURE:getPressure(0) > 1E-6\n'
          '    IF $i >= 5\n'
          '    IF LASER:stGet() == \'Standby\'\n'
          'Comparisons: < <= > >= == !=, the first number of the answer is compared (True/False = 1/0), texts only with == and !=.\n'
          'The device call is written to the results, an error answer stops the script. IF takes no time of its own.',
    'ELSE': 'ELSE\nDirectly below the block of an IF (same indentation): its indented block runs if the condition of the IF is false',
    'BREAK': 'BREAK\nLeaves the innermost loop (line with values and an indented block), the script continues after all its\n'
             'repetitions. Usually inside an IF, e.g.\n'
             '    PSU:voltageSet(0,%) 0:1000:10\n'
             '    \tVAR p = PRESSURE:getPressure(0)\n'
             '    \tIF $p > 1E-6\n'
             '    \t\tBREAK',
}

# placeholders "%", "%1", ... and variables "$name" (same as the parser)
PLACEHOLDER_PATTERN = re.compile(r'%\d*|\$[A-Za-z_]\w*')
NUMBER_PATTERN = re.compile(r'(?<![\w$%.])[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?')
STRING_PATTERN = re.compile(r'\'[^\']*\'?|"[^"]*"?')
# "DEVICE:function" at the start of a single command
COMMAND_PATTERN = re.compile(r'\s*([A-Za-z_]\w*)(?::([A-Za-z_]\w*))?')
INDENT_PATTERN = re.compile(r'^\t*')
# device call in "WAIT_UNTIL <call> ...", "IF <call> ..." and "VAR <name> = <call>"
KEYWORD_CALL_PATTERNS = (
    re.compile(r'(WAIT_UNTIL\s+)([^<>=!\s]+)', re.IGNORECASE),
    re.compile(r'(IF\s+)([A-Za-z_]\w*:[^<>=!\s]+)', re.IGNORECASE),
    re.compile(r'(VAR\s+\$?[A-Za-z_]\w*\s*=\s*)(\S+)', re.IGNORECASE),
)
OPTION_PATTERN = re.compile(r'(?<=\s)(TIMEOUT|EVERY|CONTINUE|FALLBACK)(?=\s|$)', re.IGNORECASE)


def keywordCall(body: str) -> tuple[int, str] | None:
    """(position, call) of the device call of a WAIT_UNTIL, IF or "VAR <name> = <call>" line (body without tabs), else None"""

    for pattern in KEYWORD_CALL_PATTERNS:
        match = pattern.match(body)
        if match is not None:
            return match.start(2), match.group(2)
    return None


class CommandPart(NamedTuple):
    """One command "DEVICE:function(arguments)" of a line (several are separated by ";")"""
    device: str
    device_start: int  # position in the command text
    function: str  # '' if only the device is given
    function_start: int  # position in the command text (-1 without function)
    call: str  # "function(arguments)" ('' if only the device is given)


def splitCommand(command: str) -> list[tuple[int, str]]:
    """
    Single commands of "A(1);B(2)" with their start position (";" inside brackets or quotes is kept, like the parser)

    :param command: command text (the first part of a line, without the values)
    """

    parts = []
    start = 0
    depth = 0
    quote = ''
    for position, char in enumerate(command):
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
            parts.append((start, command[start:position]))
            start = position + 1
    parts.append((start, command[start:]))
    return [(start, text) for start, text in parts if text.strip()]


def commandParts(command: str) -> list[CommandPart]:
    """Devices, functions and calls of a command text, e.g. PSU:voltageSet(0,%);PSU:measureVoltage(0)"""

    parts = []
    for start, text in splitCommand(command):
        match = COMMAND_PATTERN.match(text)
        if match is None:
            continue
        function = match.group(2) or ''
        parts.append(CommandPart(
            match.group(1),
            start + match.start(1),
            function,
            start + match.start(2) if function else -1,
            text[match.start(2):].strip() if function else ''
        ))
    return parts


def argumentError(signature: inspect.Signature, call: str) -> str:
    """
    Error message if the arguments of a call do not fit the parameters of the function ('' if they fit or if the call
    can not be checked). Placeholders and variables count as one value, e.g. "voltageSet(%)" has one argument.

    :param signature: signature of the function without self
    :param call: "function(arguments)"
    """

    try:
        node = ast.parse(PLACEHOLDER_PATTERN.sub('0', call).strip(), mode='eval').body
    except (SyntaxError, ValueError):
        # the syntax is checked by the parser or the CommandServer
        return ''
    if isinstance(node, ast.Name):
        return 'the brackets are missing, e.g. "function()"'
    if not isinstance(node, ast.Call):
        return ''
    if any(isinstance(argument, ast.Starred) for argument in node.args) or any(keyword.arg is None for keyword in node.keywords):
        return ''
    try:
        signature.bind(*node.args, **{keyword.arg: keyword.value for keyword in node.keywords})
    except TypeError as error:
        return str(error)
    return ''


@lru_cache(maxsize=None)
def deviceFunctions(connection_class: type) -> dict[str, ScriptFunction]:
    """
    Public functions of a connection class (the CommandServer calls them by name), sorted by name

    :param connection_class: e.g. ISEGConnection
    """

    functions = {}
    members = sorted(inspect.getmembers(connection_class, inspect.isfunction), key=lambda item: item[0].lower())
    for name, function in members:
        if name.startswith('_'):
            continue
        try:
            full_signature = inspect.signature(function)
            parameters = list(full_signature.parameters.values())[1:]
            call_signature = full_signature.replace(parameters=parameters)
        except (TypeError, ValueError):
            parameters = []
            call_signature = None
        signature = f'({", ".join(str(parameter) for parameter in parameters)})'
        functions[name] = ScriptFunction(
            name,
            [parameter.name for parameter in parameters],
            signature,
            inspect.getdoc(function) or '',
            call_signature
        )
    return functions


class ScriptCatalog:
    """
    Devices of the CommandServer and their functions (autocomplete, highlighting and check of the script editor)

    :param devices: {device name: connection class}, e.g. {'PSU': ISEGConnection}
    """

    def __init__(self, devices: dict[str, type] | None = None):
        self.devices = {name: cls for name, cls in (devices or {}).items() if cls is not None}

    def isEmpty(self) -> bool:
        """No devices known (nothing is marked as unknown)"""
        return not self.devices

    def functions(self, device: str) -> dict[str, ScriptFunction]:
        """Functions of a device (empty if the device is unknown)"""

        cls = self.devices.get(device)
        return deviceFunctions(cls) if cls is not None else {}

    def function(self, device: str, name: str) -> ScriptFunction | None:
        """Function of a device or None"""
        return self.functions(device).get(name)

    def resultElements(self, device: str, name: str) -> tuple[tuple[str, str], ...] | None:
        """
        Data elements of the answer of a function ((name, unit), ...) from <result_elements> of the connection class,
        None if unknown (used for the columns of the results CSV of scripts)
        """

        cls = self.devices.get(device)
        elements = getattr(cls, 'result_elements', None) if cls is not None else None
        return elements.get(name) if isinstance(elements, dict) else None

    def checkCommand(self, device: str, function: str | None, call: str = '') -> str:
        """
        Error message for an unknown device or function or wrong arguments, '' if it is fine (or no devices are known)

        :param device: e.g. "PSU"
        :param function: e.g. "voltageSet" ('' or None: only the device)
        :param call: "function(arguments)" to check the number and names of the arguments ('' : not checked)
        """

        if self.isEmpty():
            return ''
        if device not in self.devices:
            return f'unknown device "{device}" (devices: {", ".join(self.devices)})'
        if not function:
            return ''
        known = self.function(device, function)
        if known is None:
            return f'unknown function "{device}:{function}"'
        if call and known.call_signature is not None:
            error = argumentError(known.call_signature, call)
            if error:
                return f'wrong arguments for "{device}:{function}{known.signature}": {error}'
        return ''

    def checkCall(self, command: str) -> str:
        """Error message for a command as it is sent, e.g. "PSU:voltageSet(0,10)" ('' if it is fine)"""

        messages = [self.checkCommand(part.device, part.function, part.call) for part in commandParts(command)]
        return '; '.join(message for message in messages if message)

    def checkScript(self, script: str) -> list[tuple[int, str]]:
        """
        Unknown devices/functions and wrong arguments in a script (the parser does not know the devices)

        :param script: text of the script
        :returns: [(line number, message), ...]
        """

        problems = []
        for line_nbr, line in enumerate(script.split('\n'), 1):
            text = line.strip()
            if line_nbr == 1 or not text or text.startswith('#'):
                continue
            if text.split(' ')[0].upper() in SCRIPT_KEYWORDS:
                # WAIT_UNTIL, IF and "VAR <name> = <call>" contain a device call
                call = keywordCall(text)
                if call is None:
                    continue
                command = call[1]
            else:
                # the command is the first part of the line (values follow after a space)
                command = text.split(' ')[0]
            for part in commandParts(command):
                message = self.checkCommand(part.device, part.function, part.call)
                if message:
                    problems.append((line_nbr, message))
        return problems


def isDarkPalette(palette: QPalette) -> bool:
    """True if the background of text fields is dark"""
    return palette.color(QPalette.ColorRole.Base).lightness() < 128


class ScriptHighlighter(QSyntaxHighlighter):
    """
    Syntax highlighting of scripts: comments, statements (TIME, WAIT, VAR, PRINT), devices, functions, numbers,
    strings, placeholders/variables. Unknown devices/functions and the faulty line (syntax check) are underlined.

    :param document: document of the editor
    :param catalog: known devices and functions
    :param dark: colors for a dark background
    """

    colors_dark = {
        'comment': '#7f848e', 'keyword': '#cc7832', 'device': '#4ec9b0', 'function': '#ffc66d',
        'number': '#6897bb', 'string': '#6a8759', 'placeholder': '#c77dbb', 'error': '#ff5555',
    }
    colors_light = {
        'comment': '#8c8c8c', 'keyword': '#0033b3', 'device': '#00796b', 'function': '#7a3e9d',
        'number': '#1750eb', 'string': '#067d17', 'placeholder': '#c24e00', 'error': '#e00000',
    }

    def __init__(self, document: QTextDocument, catalog: ScriptCatalog, dark: bool = False):
        super().__init__(document)
        self.catalog = catalog
        # line number (starting with 1) and message of the syntax error, 0: none
        self.error_line = 0
        self.error_message = ''

        colors = self.colors_dark if dark else self.colors_light
        self.formats: dict[str, QTextCharFormat] = {}
        for name, color in colors.items():
            text_format = QTextCharFormat()
            text_format.setForeground(QColor(color))
            self.formats[name] = text_format
        self.formats['comment'].setFontItalic(True)
        self.formats['keyword'].setFontWeight(QFont.Weight.Bold)
        self.formats['device'].setFontWeight(QFont.Weight.Bold)
        self.error_color = QColor(colors['error'])

    def setCatalog(self, catalog: ScriptCatalog):
        """New devices/functions (highlights again)"""
        self.catalog = catalog
        self.rehighlight()

    def setError(self, line: int, message: str = ''):
        """Underlines the faulty line (0: no error)"""

        if (line, message) == (self.error_line, self.error_message):
            return
        old_line = self.error_line
        self.error_line, self.error_message = line, message
        for number in {old_line, line}:
            block = self.document().findBlockByNumber(number - 1)
            if number > 0 and block.isValid():
                self.rehighlightBlock(block)

    def underline(self, start: int, length: int):
        """Red wavy underline (keeps the color of the text)"""

        for position in range(start, start + length):
            text_format = QTextCharFormat(self.format(position))
            text_format.setUnderlineStyle(QTextCharFormat.UnderlineStyle.WaveUnderline)
            text_format.setUnderlineColor(self.error_color)
            self.setFormat(position, 1, text_format)

    def highlightBlock(self, text: str):
        """Highlights one line"""

        line_nbr = self.currentBlock().blockNumber() + 1
        indent = len(INDENT_PATTERN.match(text).group(0))
        body = text[indent:]

        # comments only at the beginning of a line (after tabs), like the parser
        if body.startswith('#'):
            self.setFormat(0, len(text), self.formats['comment'])
            return

        word = body.split(' ')[0]
        keyword = word.upper()
        if keyword in SCRIPT_KEYWORDS:
            self.setFormat(indent, len(word), self.formats['keyword'])
            rest_start = indent + len(word)
            if keyword == 'PRINT':
                self.setFormat(rest_start, len(text) - rest_start, self.formats['string'])
            else:
                self.highlightValues(text, rest_start)
            if keyword == 'VAR':
                match = re.match(r'\s+(\$?[A-Za-z_]\w*)', text[rest_start:])
                if match:
                    self.setFormat(rest_start + match.start(1), len(match.group(1)), self.formats['placeholder'])
            call = keywordCall(body)
            if call is not None:
                self.highlightCall(indent + call[0], call[1])
            if keyword == 'WAIT_UNTIL':
                for match in OPTION_PATTERN.finditer(text):
                    self.setFormat(match.start(), len(match.group(0)), self.formats['keyword'])
        elif body:
            self.highlightValues(text, indent)
            self.highlightCall(indent, word)

        if line_nbr == self.error_line and text.strip():
            self.underline(indent, len(text) - indent)

    def highlightCall(self, start: int, command: str):
        """Device and function of the command(s) starting at <start>, unknown names and wrong arguments underlined"""

        for part in commandParts(command):
            device_start = start + part.device_start
            self.setFormat(device_start, len(part.device), self.formats['device'])
            if part.function:
                self.setFormat(start + part.function_start, len(part.function), self.formats['function'])
            message = self.catalog.checkCommand(part.device, part.function, part.call)
            if message.startswith('unknown device'):
                self.underline(device_start, len(part.device))
            elif message.startswith('unknown function'):
                self.underline(start + part.function_start, len(part.function))
            elif message:
                # wrong arguments: the whole call
                self.underline(start + part.function_start, len(part.call))

    def highlightValues(self, text: str, start: int):
        """Numbers, strings and placeholders/variables from <start> to the end of the line"""

        part = text[start:]
        for match in NUMBER_PATTERN.finditer(part):
            self.setFormat(start + match.start(), len(match.group(0)), self.formats['number'])
        for match in PLACEHOLDER_PATTERN.finditer(part):
            self.setFormat(start + match.start(), len(match.group(0)), self.formats['placeholder'])
        for match in STRING_PATTERN.finditer(part):
            self.setFormat(start + match.start(), len(match.group(0)), self.formats['string'])


class ScriptEditor(FileEditor):
    """
    Editor for scripts: syntax highlighting, autocomplete of statements, devices and their functions (Ctrl+Space,
    automatically while typing), the documentation of a function as tooltip and the faulty line underlined.
    Tab/Shift+Tab indent/unindent all selected lines, Ctrl+/ comments/uncomments them, Ctrl+F (Ctrl+H) asks for the
    find/replace bar (<find_requested>, see <FindReplaceBar>).

    :param parent: parent widget
    :param catalog: known devices and functions (see <setCatalog>)
    """

    # Ctrl+F/Ctrl+H: the find/replace bar should be shown (argument: selected text, True for replace)
    find_requested = pyqtSignal(str, bool)

    completion_role = Qt.ItemDataRole.UserRole + 1
    insert_role = Qt.ItemDataRole.UserRole + 2
    kind_role = Qt.ItemDataRole.UserRole + 3
    # width of a tab in spaces
    tab_width = 2

    def __init__(self, parent: QWidget | None = None, catalog: ScriptCatalog | None = None, **kwargs):
        super().__init__(parent, **kwargs)
        self.catalog = catalog or ScriptCatalog()

        self.highlighter = ScriptHighlighter(self.document(), self.catalog, isDarkPalette(self.palette()))

        # completion list: the items are filtered and sorted here (prefix matches first), the completer only shows them
        self.completion_model = QStandardItemModel(self)
        self.completer = QCompleter(self.completion_model, self)
        self.completer.setWidget(self)
        self.completer.setCompletionMode(QCompleter.CompletionMode.UnfilteredPopupCompletion)
        self.completer.setCompletionRole(self.completion_role)
        self.completer.setMaxVisibleItems(12)
        self.completer.activated[QModelIndex].connect(self.insertCompletion)
        self.completer.highlighted[QModelIndex].connect(self.showCompletionDoc)
        # start of the text that is replaced by the completion (position in the document)
        self.completion_start = 0
        self.updateTabWidth()

    def updateTabWidth(self):
        """A tab (indentation of the blocks) is as wide as two spaces (Qt default: 80 px)"""
        self.setTabStopDistance(self.tab_width * self.fontMetrics().horizontalAdvance(' '))

    def changeEvent(self, event: QEvent):
        """Keeps the tab width when the font changes"""

        super().changeEvent(event)
        if event.type() == QEvent.Type.FontChange:
            self.updateTabWidth()

    def setCatalog(self, catalog: ScriptCatalog):
        """Sets the known devices and functions"""

        self.catalog = catalog
        self.highlighter.setCatalog(catalog)

    def setError(self, line: int, message: str = ''):
        """Underlines the faulty line of the syntax check (0: no error)"""
        self.highlighter.setError(line, message)

    # completion

    def channelNames(self, device: str) -> dict[int, str]:
        """Channel numbers of a device -> names in its panel (PSU/EBIS, empty if unknown)"""
        return GlobalConf.device_channels.get(device, {})

    def completionContext(self) -> tuple[str, str, str] | None:
        """
        What can be completed at the cursor

        :returns: ('function', device, prefix), ('channel', device, prefix) for a channel argument of a device with
            channel names, ('start', '', prefix) or None
        """

        cursor = self.textCursor()
        if cursor.hasSelection():
            return None
        line = cursor.block().text()[:cursor.positionInBlock()]
        if line.lstrip('\t').startswith('#'):
            return None
        # channel argument: "DEVICE:function(..." with the cursor in a parameter named "channel" (digits typed so far)
        match = re.search(r'([A-Za-z_]\w*):([A-Za-z_]\w*)\(([^()]*)$', line)
        if match:
            device, name, arguments = match.groups()
            parts = arguments.split(',')
            prefix = parts[-1].strip()
            function = self.catalog.function(device, name)
            index = len(parts) - 1
            if (
                function is not None and index < len(function.parameters) and 'channel' in function.parameters[index].lower()
                and self.channelNames(device) and re.fullmatch(r'\d*', prefix)
            ):
                return 'channel', device, prefix
            return None
        # function after "DEVICE:" (also after ";" for several commands)
        match = re.search(r'(?:^\t*|;\s*)([A-Za-z_]\w*):(\w*)$', line)
        if match:
            return 'function', match.group(1), match.group(2)
        # statement or device at the beginning of the line (or after ";")
        match = re.search(r'(?:^\t*|;\s*)(\w*)$', line)
        if match:
            return 'start', '', match.group(1)
        return None

    @staticmethod
    def matches(prefix: str, names: list[str]) -> list[str]:
        """
        Names that start with the prefix, then names that contain it, then names that contain its characters in this
        order (e.g. "voltS" -> "voltageSet"), ignoring case
        """

        prefix = prefix.lower()
        starting = [name for name in names if name.lower().startswith(prefix)]
        containing = [name for name in names if prefix in name.lower() and not name.lower().startswith(prefix)]
        subsequence = re.compile('.*?'.join(re.escape(char) for char in prefix))
        found = set(starting + containing)
        # best first: the characters start early and are close together ("voltS": voltageSet before configureRampVoltageSet)
        ranked = []
        for name in names:
            match = subsequence.search(name.lower()) if name not in found else None
            if match is not None:
                ranked.append((match.start(), match.end() - match.start(), len(name), name))
        return starting + containing + [name for *_, name in sorted(ranked)]

    def hideCompletion(self):
        """Hides the popup and its documentation"""

        if self.completer.popup().isVisible():
            self.completer.popup().hide()
            QToolTip.hideText()

    def updateCompletion(self, force: bool = False):
        """Shows/updates the completion popup for the text at the cursor (force: also without prefix)"""

        context = self.completionContext()
        if context is None or (not force and context[0] == 'start' and not context[2]):
            self.hideCompletion()
            return
        kind, device, prefix = context

        self.completion_model.clear()
        if kind == 'channel':
            for number, name in self.channelNames(device).items():
                if not str(number).startswith(prefix):
                    continue
                item = QStandardItem(f'{number}  {name}')
                item.setData(str(number), self.completion_role)
                item.setData(str(number), self.insert_role)
                item.setData('channel', self.kind_role)
                item.setData('', Qt.ItemDataRole.ToolTipRole)
                self.completion_model.appendRow(item)
            if self.onlyExactMatch(prefix):
                self.hideCompletion()
                return
        elif kind == 'function':
            functions = self.catalog.functions(device)
            for name in self.matches(prefix, list(functions)):
                function = functions[name]
                item = QStandardItem(f'{name}({", ".join(function.parameters)})')
                item.setData(name, self.completion_role)
                item.setData(f'{name}()' if not function.parameters else f'{name}(', self.insert_role)
                item.setData('function', self.kind_role)
                item.setData(f'{device}:{name}', Qt.ItemDataRole.ToolTipRole)
                self.completion_model.appendRow(item)
        else:
            is_first_line = self.textCursor().block().blockNumber() == 0
            keywords = ['TIME'] if is_first_line else [keyword for keyword in SCRIPT_KEYWORDS if keyword != 'TIME']
            devices = [] if is_first_line else list(self.catalog.devices)
            for name in self.matches(prefix, keywords):
                item = QStandardItem(f'{name}  (statement)')
                item.setData(name, self.completion_role)
                item.setData(f'{name} ', self.insert_role)
                item.setData('keyword', self.kind_role)
                item.setData(name, Qt.ItemDataRole.ToolTipRole)
                self.completion_model.appendRow(item)
            for name in self.matches(prefix, devices):
                item = QStandardItem(f'{name}:  ({self.catalog.devices[name].__name__})')
                item.setData(name, self.completion_role)
                item.setData(f'{name}:', self.insert_role)
                item.setData('device', self.kind_role)
                item.setData(name, Qt.ItemDataRole.ToolTipRole)
                self.completion_model.appendRow(item)

        # an exact match of the only entry: nothing to complete
        if self.completion_model.rowCount() == 0 or (self.onlyExactMatch(prefix) and kind != 'function'):
            self.hideCompletion()
            return

        self.completion_start = self.textCursor().position() - len(prefix)
        popup = self.completer.popup()
        rect = self.cursorRect()
        rect.setWidth(max(300, popup.sizeHintForColumn(0) + popup.verticalScrollBar().sizeHint().width() + 10))
        # the cursor rectangle is relative to the viewport (right of the line numbers)
        rect.translate(self.viewport().pos())
        self.completer.complete(rect)
        popup.setCurrentIndex(self.completer.completionModel().index(0, 0))

    def insertCompletion(self, index: QModelIndex):
        """Replaces the typed prefix by the selected entry"""

        text = index.data(self.insert_role)
        kind = index.data(self.kind_role)
        if not text:
            return
        cursor = self.textCursor()
        cursor.setPosition(self.completion_start)
        cursor.setPosition(self.textCursor().position(), QTextCursor.MoveMode.KeepAnchor)
        cursor.insertText(text)
        self.setTextCursor(cursor)
        QToolTip.hideText()
        if kind == 'device':
            # continue with the functions of the device (after the completer has closed its popup)
            QTimer.singleShot(0, lambda: self.updateCompletion(force=True))
        elif kind == 'function':
            self.showCallTip()
            # a function whose first argument is a channel: show the channels
            QTimer.singleShot(0, self.completeChannel)
        elif kind == 'channel':
            self.showCallTip()

    def completeChannel(self):
        """Shows the channel names if the cursor is at a channel argument"""

        context = self.completionContext()
        if context is not None and context[0] == 'channel':
            self.updateCompletion(force=True)

    def showCompletionDoc(self, index: QModelIndex):
        """Documentation of the highlighted entry next to the popup"""

        popup = self.completer.popup()
        if not popup.isVisible():
            return
        html = self.documentation(index.data(Qt.ItemDataRole.ToolTipRole) or '')
        if not html:
            QToolTip.hideText()
            return
        rect = popup.visualRect(popup.currentIndex())
        QToolTip.showText(popup.mapToGlobal(QPoint(popup.width() + 4, rect.top())), html, popup)

    def documentation(self, name: str) -> str:
        """HTML documentation of "DEVICE:function", a device or a statement ('' if unknown)"""

        if name.upper() in SCRIPT_KEYWORDS:
            return f'<pre>{escape(SCRIPT_KEYWORDS[name.upper()])}</pre>'
        device, _, function_name = name.partition(':')
        if device not in self.catalog.devices:
            return ''
        if not function_name:
            return f'<b>{escape(device)}</b>: {escape(self.catalog.devices[device].__name__)}, {len(self.catalog.functions(device))} functions'
        function = self.catalog.function(device, function_name)
        if function is None:
            return ''
        return f'<b>{escape(device)}:{escape(function.name)}</b>{escape(function.signature)}<pre>{escape(function.doc)}</pre>'

    def callContext(self) -> tuple[str, str] | None:
        """(device, function) if the cursor is inside the brackets of "DEVICE:function(...", else None"""

        cursor = self.textCursor()
        line = cursor.block().text()[:cursor.positionInBlock()]
        match = re.search(r'([A-Za-z_]\w*):([A-Za-z_]\w*)\(([^()]*)$', line)
        if match is None:
            return None
        return match.group(1), match.group(2)

    def showCallTip(self):
        """Signature of the function while the arguments are typed"""

        context = self.callContext()
        function = self.catalog.function(*context) if context is not None else None
        if function is None:
            return
        position = self.viewport().mapToGlobal(self.cursorRect().bottomLeft())
        QToolTip.showText(position, self.documentation(f'{context[0]}:{context[1]}'), self)

    # editing of whole lines

    def selectedBlocks(self) -> tuple[int, int]:
        """First and last block number of the selection (a selection that ends at the start of a line excludes it)"""

        cursor = self.textCursor()
        document = self.document()
        first = document.findBlock(cursor.selectionStart()).blockNumber()
        end_block = document.findBlock(cursor.selectionEnd())
        last = end_block.blockNumber()
        if cursor.hasSelection() and last > first and cursor.selectionEnd() == end_block.position():
            last -= 1
        return first, last

    def onlyExactMatch(self, prefix: str) -> bool:
        """Returns if the only entry of the completion list is the typed text"""

        model = self.completion_model
        return model.rowCount() == 1 and model.item(0).data(self.completion_role) == prefix

    def editLines(self, change: Callable[[str], str]) -> bool:
        """
        Changes every selected line with change(text) -> new text (one undo step), the changed lines stay selected

        :returns: True if a line was changed
        """

        first, last = self.selectedBlocks()
        document = self.document()
        changed = False
        cursor = QTextCursor(document)
        cursor.beginEditBlock()
        for number in range(first, last + 1):
            block = document.findBlockByNumber(number)
            text = block.text()
            new = change(text)
            if new == text:
                continue
            changed = True
            line = QTextCursor(block)
            line.movePosition(QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor)
            line.insertText(new)
        cursor.endEditBlock()
        if changed:
            start = document.findBlockByNumber(first)
            end = document.findBlockByNumber(last)
            selection = QTextCursor(document)
            selection.setPosition(start.position())
            selection.setPosition(end.position() + end.length() - 1, QTextCursor.MoveMode.KeepAnchor)
            self.setTextCursor(selection)
        return changed

    def indentLines(self):
        """Indents the selected lines by one tab"""

        self.editLines(lambda text: '\t' + text if text.strip() else text)

    def unindentLines(self):
        """Removes one level of indentation (a tab or up to <tab_width> spaces) of the selected lines"""

        def unindent(text: str) -> str:
            """Text without one level of indentation"""

            if text.startswith('\t'):
                return text[1:]
            spaces = len(text) - len(text.lstrip(' '))
            return text[min(spaces, self.tab_width):]

        self.editLines(unindent)

    def toggleComment(self):
        """
        Comments the selected lines out ("#" in front of the text, after the indentation) or, if all non-empty selected
        lines are comments, removes the "#"
        """

        first, last = self.selectedBlocks()
        texts = [self.document().findBlockByNumber(number).text() for number in range(first, last + 1)]
        bodies = [text.lstrip(' \t') for text in texts if text.strip()]
        if not bodies:
            return
        uncomment = all(body.startswith('#') for body in bodies)

        def change(text: str) -> str:
            """Text commented out or uncommented"""

            body = text.lstrip(' \t')
            indent = text[:len(text) - len(body)]
            if not body:
                return text
            if uncomment:
                return indent + body[1:]
            return indent + '#' + body

        self.editLines(change)

    def keyPressEvent(self, event: QKeyEvent):
        """
        Keys of the completion popup, Ctrl+Space shows the completion, Tab/Shift+Tab (un)indent the selected lines,
        Ctrl+/ comments them, Ctrl+F/Ctrl+H request the find/replace bar
        """

        popup = self.completer.popup()
        completer_keys = (Qt.Key.Key_Enter, Qt.Key.Key_Return, Qt.Key.Key_Escape, Qt.Key.Key_Tab, Qt.Key.Key_Backtab)
        if popup.isVisible() and event.key() in completer_keys:
            # handled by the completer (enter/tab insert the selected entry, escape closes it)
            event.ignore()
            return

        if event.key() == Qt.Key.Key_Space and event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.updateCompletion(force=True)
            return

        control = bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)
        if control and event.key() in (Qt.Key.Key_F, Qt.Key.Key_H):
            cursor = self.textCursor()
            selected = cursor.selectedText() if cursor.hasSelection() and '\u2029' not in cursor.selectedText() else ''
            self.find_requested.emit(selected, event.key() == Qt.Key.Key_H)
            return

        if not self.isReadOnly():
            # Ctrl+/ (on some keyboard layouts "/" is Shift+7: also Ctrl+Shift+7 and Ctrl+#)
            shift_7 = event.key() == Qt.Key.Key_7 and event.modifiers() & Qt.KeyboardModifier.ShiftModifier
            if control and (event.key() in (Qt.Key.Key_Slash, Qt.Key.Key_NumberSign) or shift_7):
                self.toggleComment()
                return
            if event.key() == Qt.Key.Key_Backtab:
                self.unindentLines()
                return
            if event.key() == Qt.Key.Key_Tab and not control and self.textCursor().hasSelection():
                first, last = self.selectedBlocks()
                selected = self.textCursor().selectedText()
                # a selection inside one line is replaced by a tab as usual, several lines are indented
                if last > first or '\u2029' in selected:
                    self.indentLines()
                    return

        super().keyPressEvent(event)

        text = event.text()
        undo_redo = event.matches(QKeySequence.StandardKey.Undo) or event.matches(QKeySequence.StandardKey.Redo)
        if self.isReadOnly() or undo_redo:
            return
        if text and (text.isalnum() or text in '_:') or (event.key() == Qt.Key.Key_Backspace and popup.isVisible()):
            self.updateCompletion(force=text == ':')
        else:
            self.hideCompletion()
        if text in '(,' and text:
            self.showCallTip()
            self.completeChannel()
        elif text == ')':
            QToolTip.hideText()

    def focusOutEvent(self, event: QFocusEvent):
        """Hides the call tip"""

        if not self.completer.popup().isVisible():
            QToolTip.hideText()
        super().focusOutEvent(event)

    def viewportEvent(self, event: QEvent) -> bool:
        """Tooltips: documentation of the function/device/statement under the mouse, message of a faulty line"""

        if event.type() == QEvent.Type.ToolTip:
            html = self.tooltipAt(event.pos())
            if html:
                QToolTip.showText(event.globalPos(), html, self.viewport())
            else:
                QToolTip.hideText()
            return True
        return super().viewportEvent(event)

    def tooltipAt(self, position: QPoint) -> str:
        """HTML tooltip for the text at a position of the viewport"""

        cursor = self.cursorForPosition(position)
        block = cursor.block()
        text = block.text()
        column = cursor.positionInBlock()
        line_nbr = block.blockNumber() + 1

        parts = []
        if line_nbr == self.highlighter.error_line and self.highlighter.error_message:
            parts.append(f'<span style="color: {self.highlighter.error_color.name()}">{escape(self.highlighter.error_message)}</span>')

        body = text.lstrip('\t')
        indent = len(text) - len(body)
        if body and not body.startswith('#'):
            word = body.split(' ')[0]
            call = keywordCall(body) if word.upper() in SCRIPT_KEYWORDS else (0, word)
            if word.upper() in SCRIPT_KEYWORDS and indent <= column <= indent + len(word):
                parts.append(self.documentation(word))
            elif call is not None:
                start = indent + call[0]
                for part in commandParts(call[1]):
                    if part.function:
                        end = start + part.function_start + len(part.call)
                    else:
                        end = start + part.device_start + len(part.device)
                    if start + part.device_start <= column <= end:
                        message = self.catalog.checkCommand(part.device, part.function, part.call)
                        if message:
                            parts.append(f'<span style="color: {self.highlighter.error_color.name()}">{escape(message)}</span>')
                        if not message.startswith('unknown'):
                            parts.append(self.documentation(f'{part.device}:{part.function}' if part.function else part.device))
        return '<br>'.join(part for part in parts if part)


class FindReplaceBar(QWidget):
    """
    Bar to find and replace text in an editor (Ctrl+F: find, Ctrl+H: replace, Enter: next, Shift+Enter: previous,
    Escape: close). The search wraps around at the end of the text.

    :param editor: editor to search in (QPlainTextEdit)
    :param parent: parent widget
    """

    def __init__(self, editor: QPlainTextEdit, parent: QWidget | None = None):
        super().__init__(parent)
        self.editor = editor

        layout = QHBoxLayout()
        layout.setContentsMargins(0, 0, 0, 0)
        self.setLayout(layout)

        self.line_find = QLineEdit()
        self.line_find.setPlaceholderText('Find')
        self.line_find.setToolTip('Text to find (Enter: next, Shift+Enter: previous, Escape: close)')
        self.line_find.returnPressed.connect(lambda: self.findNext(backward=shiftPressed()))
        self.line_find.textChanged.connect(self.searchFromStart)
        layout.addWidget(self.line_find, 2)
        self.button_previous = QPushButton('Previous')
        self.button_previous.setToolTip('Previous match (Shift+Enter)')
        self.button_previous.clicked.connect(lambda: self.findNext(backward=True))
        layout.addWidget(self.button_previous)
        self.button_next = QPushButton('Next')
        self.button_next.setToolTip('Next match (Enter)')
        self.button_next.clicked.connect(lambda: self.findNext())
        layout.addWidget(self.button_next)
        self.checkbox_case = QCheckBox('Aa')
        self.checkbox_case.setToolTip('Match case')
        layout.addWidget(self.checkbox_case)

        self.line_replace = QLineEdit()
        self.line_replace.setPlaceholderText('Replace with')
        self.line_replace.setToolTip('Replacement (Enter: replace the current match and find the next one)')
        self.line_replace.returnPressed.connect(self.replace)
        layout.addWidget(self.line_replace, 2)
        self.button_replace = QPushButton('Replace')
        self.button_replace.setToolTip('Replace the selected match and find the next one')
        self.button_replace.clicked.connect(self.replace)
        layout.addWidget(self.button_replace)
        self.button_replace_all = QPushButton('All')
        self.button_replace_all.setToolTip('Replace all matches (one undo step)')
        self.button_replace_all.clicked.connect(self.replaceAll)
        layout.addWidget(self.button_replace_all)

        self.status = QLabel('')
        self.status.setToolTip('Number of matches')
        layout.addWidget(self.status)
        self.button_close = QToolButton()
        self.button_close.setText('\u2715')
        self.button_close.setToolTip('Close (Escape)')
        self.button_close.clicked.connect(self.closeBar)
        layout.addWidget(self.button_close)

        self.hide()

    def flags(self, backward: bool = False) -> QTextDocument.FindFlag:
        """Find flags of the options"""

        flags = QTextDocument.FindFlag(0)
        if self.checkbox_case.isChecked():
            flags |= QTextDocument.FindFlag.FindCaseSensitively
        if backward:
            flags |= QTextDocument.FindFlag.FindBackward
        return flags

    def showBar(self, text: str = '', replace: bool = False):
        """Shows the bar with the text to find (e.g. the selection of the editor)"""

        self.show()
        if text:
            self.line_find.blockSignals(True)
            self.line_find.setText(text)
            self.line_find.blockSignals(False)
        self.updateCount()
        target = self.line_replace if replace and self.line_find.text() else self.line_find
        target.setFocus()
        target.selectAll()

    def closeBar(self):
        """Hides the bar, the editor gets the focus"""
        self.hide()
        self.editor.setFocus()

    def keyPressEvent(self, event: QKeyEvent):
        """Escape closes the bar"""

        if event.key() == Qt.Key.Key_Escape:
            self.closeBar()
            return
        super().keyPressEvent(event)

    def count(self) -> int:
        """Number of matches in the text"""

        text = self.line_find.text()
        if not text:
            return 0
        content = self.editor.toPlainText()
        if self.checkbox_case.isChecked():
            return content.count(text)
        return content.lower().count(text.lower())

    def updateCount(self):
        """Shows the number of matches"""

        text = self.line_find.text()
        number = self.count()
        self.status.setText('' if not text else f'{number} match{"" if number == 1 else "es"}')
        self.line_find.setStyleSheet('' if not text or number else 'background-color: rgba(255, 0, 0, 60);')

    def searchFromStart(self):
        """The text to find changed: first match from the start of the selection"""

        self.updateCount()
        if not self.line_find.text():
            return
        cursor = self.editor.textCursor()
        cursor.setPosition(cursor.selectionStart())
        self.editor.setTextCursor(cursor)
        self.findNext()

    def findNext(self, backward: bool = False) -> bool:
        """Selects the next (previous) match, wraps around; False if there is none"""

        text = self.line_find.text()
        if not text:
            return False
        if self.editor.find(text, self.flags(backward)):
            return True
        # wrap around
        cursor = self.editor.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End if backward else QTextCursor.MoveOperation.Start)
        self.editor.setTextCursor(cursor)
        found = self.editor.find(text, self.flags(backward))
        self.updateCount()
        return found

    def selectionMatches(self) -> bool:
        """The selection of the editor is a match"""

        selected = self.editor.textCursor().selectedText()
        text = self.line_find.text()
        if not selected or not text:
            return False
        return selected == text if self.checkbox_case.isChecked() else selected.lower() == text.lower()

    def replace(self):
        """Replaces the selected match and selects the next one"""

        if self.editor.isReadOnly() or not self.line_find.text():
            return
        if self.selectionMatches():
            self.editor.textCursor().insertText(self.line_replace.text())
        self.findNext()
        self.updateCount()

    def replaceAll(self) -> int:
        """Replaces all matches (one undo step), returns their number"""

        text = self.line_find.text()
        if self.editor.isReadOnly() or not text:
            return 0
        document = self.editor.document()
        edit = QTextCursor(document)
        edit.beginEditBlock()
        number = 0
        cursor = document.find(text, 0, self.flags())
        while not cursor.isNull():
            cursor.insertText(self.line_replace.text())
            number += 1
            cursor = document.find(text, cursor.position(), self.flags())
        edit.endEditBlock()
        self.updateCount()
        self.status.setText(f'{number} replaced')
        return number


def shiftPressed() -> bool:
    """Returns if Shift is pressed at the moment (Shift+Enter in the find field searches backwards)"""
    return bool(QApplication.keyboardModifiers() & Qt.KeyboardModifier.ShiftModifier)
