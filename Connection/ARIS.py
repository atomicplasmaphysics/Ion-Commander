import json
import math
import ntpath
import os
import re
import socket
import struct
from datetime import datetime, timezone
from decimal import Decimal, ROUND_FLOOR, localcontext
from enum import IntEnum
from pathlib import Path
from time import time as _time
from typing import Iterable


from Config.GlobalConf import DefaultParams


SPECTRUM_SIZE = DefaultParams.aris_spectrum_size


class ARISCommand(IntEnum):
    """Command bytes of the UDP protocol (udpClient.ts)"""

    START = 10
    STOP = 11
    CLEAR = 12
    GET_SPECTRUM = 13
    INIT = 15
    SHUTDOWN = 16
    CHANGE_EMISSION = 17
    SET_PARA = 31
    GET_PARA = 41

    @property
    def reads_only(self) -> bool:
        """If the command only reads (allowed in read only mode)"""
        return self in (ARISCommand.GET_PARA, ARISCommand.GET_SPECTRUM)


class _Undefined:
    """JavaScript undefined (properties with it are left out by JSON.stringify, null is None)"""

    _instance = None

    def __new__(cls) -> '_Undefined':
        """Only one instance (like undefined)"""
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __repr__(self) -> str:
        """Shown as undefined"""
        return 'undefined'

    def __bool__(self) -> bool:
        """undefined is falsy"""
        return False


UNDEFINED = _Undefined()
NAN = float('nan')
INF = float('inf')


# JavaScript helpers
def nowMs() -> int:
    """new Date().getTime()"""
    return int(_time() * 1000)


def isDefined(value: object) -> bool:
    """value ?? ... uses the value (not undefined and not null)"""
    return value is not UNDEFINED and value is not None


def jsNumber(value: object) -> float:
    """ToNumber"""

    if isinstance(value, bool):
        return 1. if value else 0.
    if isinstance(value, (int, float)):
        return float(value)
    if value is None:
        return 0.
    if isinstance(value, str):
        text = value.strip()
        if text == '':
            return 0.
        if re.fullmatch(r'[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?', text):
            return float(text)
        if re.fullmatch(r'[+-]?Infinity', text):
            return -INF if text.startswith('-') else INF
        if re.fullmatch(r'0[xX][0-9a-fA-F]+', text):
            return float(int(text, 16))
        return NAN
    return NAN


def jsTruthy(value: object) -> bool:
    """Boolean(value) (NaN, null, undefined, 0 and empty strings are false, lists and objects true)"""
    if value is UNDEFINED or value is None:
        return False
    if isinstance(value, float) and math.isnan(value):
        return False
    if isinstance(value, (list, dict)):
        return True
    return bool(value)


def jsNumberToString(value: float) -> str:
    """Number.prototype.toString() (shortest round trip digits like repr, but the JavaScript exponent rules)"""

    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, int) and abs(value) < 10 ** 21:
        return str(value)
    value = float(value)
    if math.isnan(value):
        return 'NaN'
    if math.isinf(value):
        return 'Infinity' if value > 0 else '-Infinity'
    if value == 0:
        return '0'
    sign, digits, exponent = Decimal(repr(value)).as_tuple()
    digits = list(digits)
    while len(digits) > 1 and digits[-1] == 0:
        digits.pop()
        exponent += 1
    text = ''.join(map(str, digits))
    k = len(digits)
    n = exponent + k
    if k <= n <= 21:
        result = text + '0' * (n - k)
    elif 0 < n <= 21:
        result = text[:n] + '.' + text[n:]
    elif -6 < n <= 0:
        result = '0.' + '0' * (-n) + text
    else:
        e = n - 1
        result = text[0] + ('.' + text[1:] if k > 1 else '') + 'e' + ('+' if e >= 0 else '-') + str(abs(e))
    return ('-' if sign else '') + result


def jsToString(value: object) -> str:
    """String(value) / template literal"""

    if isinstance(value, str):
        return value
    if value is UNDEFINED:
        return 'undefined'
    if value is None:
        return 'null'
    if isinstance(value, (bool, int, float)):
        return jsNumberToString(value)
    if isinstance(value, list):
        return ','.join('' if item is UNDEFINED or item is None else jsToString(item) for item in value)
    return '[object Object]'


_ARRAY_INDEX = re.compile(r'0|[1-9]\d*')


def jsKeyOrder(keys: Iterable) -> list[str]:
    """Order of the own properties of an object: array indices ascending, then the other keys in insertion order"""

    keys = [str(key) for key in keys]
    indices = sorted((key for key in keys if _ARRAY_INDEX.fullmatch(key) and int(key) < 2 ** 32 - 1), key=int)
    return indices + [key for key in keys if not (_ARRAY_INDEX.fullmatch(key) and int(key) < 2 ** 32 - 1)]


def jsonStringify(value: object, indent: str = '  ') -> str:
    """JSON.stringify(value, null, 2)"""

    def encode(item: object, level: int) -> str | None:
        """JSON text of an item, None for undefined (left out in objects, null in arrays)"""
        if item is UNDEFINED:
            return None
        if item is None:
            return 'null'
        if isinstance(item, bool):
            return 'true' if item else 'false'
        if isinstance(item, (int, float)):
            if isinstance(item, float) and not math.isfinite(item):
                return 'null'
            return jsNumberToString(item)
        if isinstance(item, str):
            return json.dumps(item, ensure_ascii=False)
        inner = indent * (level + 1)
        if isinstance(item, (list, tuple)):
            if not item:
                return '[]'
            parts = []
            for element in item:
                text = encode(element, level + 1)
                parts.append('null' if text is None else text)
            return '[\n' + inner + (',\n' + inner).join(parts) + '\n' + indent * level + ']'
        if isinstance(item, dict):
            mapping = {str(key): element for key, element in item.items()}
            parts = []
            for key in jsKeyOrder(mapping.keys()):
                text = encode(mapping[key], level + 1)
                if text is not None:
                    parts.append(json.dumps(key, ensure_ascii=False) + ': ' + text)
            if not parts:
                return '{}'
            return '{\n' + inner + (',\n' + inner).join(parts) + '\n' + indent * level + '}'
        raise TypeError(f'Cannot convert {type(item)} to JSON')

    return encode(value, 0)


def jsToFixedNumber(value: float, digits: int) -> float:
    """+value.toFixed(digits) (exact decimal rounding of the binary value, ties away from zero)"""

    if not math.isfinite(value) or abs(value) >= 1e21:
        return value
    with localcontext() as context:
        context.prec = 1200
        exact = Decimal(value)
        negative = exact < 0
        scaled = (abs(exact) * (Decimal(10) ** digits) + Decimal('0.5')).to_integral_value(ROUND_FLOOR)
        result = float(scaled.scaleb(-digits))
    return -result if negative else result


def jsToInt32(value: float) -> int:
    """ToInt32 (bitwise operators)"""
    value = jsNumber(value)
    if not math.isfinite(value):
        return 0
    result = int(value) % 2 ** 32
    return result - 2 ** 32 if result >= 2 ** 31 else result


def jsToInt16(value: float) -> int:
    """ToInt16 (Int16 of a DataView)"""
    result = jsToInt32(value) % 2 ** 16
    return result - 2 ** 16 if result >= 2 ** 15 else result


def jsToUint8(value: float) -> int:
    """ToUint8 (Uint8 of a DataView)"""
    return jsToInt32(value) % 256


def jsDiv(a: object, b: object) -> float:
    """a / b (division by zero gives Infinity or NaN)"""
    a, b = jsNumber(a), jsNumber(b)
    if b == 0:
        if a == 0 or math.isnan(a):
            return NAN
        return math.copysign(INF, a) * math.copysign(1., b)
    return a / b


def jsRound(value: float) -> float:
    """Math.round"""
    if not math.isfinite(value):
        return value
    return float(math.floor(value + 0.5))


def jsCeil(value: float) -> float:
    """Math.ceil"""
    return float(math.ceil(value)) if math.isfinite(value) else value


def jsFloor(value: float) -> float:
    """Math.floor"""
    return float(math.floor(value)) if math.isfinite(value) else value


def jsMax(*values: object) -> float:
    """Math.max (NaN if one value is NaN)"""
    values = [jsNumber(value) for value in values]
    if any(math.isnan(value) for value in values):
        return NAN
    return max(values)


def jsMin(*values: object) -> float:
    """Math.min (NaN if one value is NaN)"""
    values = [jsNumber(value) for value in values]
    if any(math.isnan(value) for value in values):
        return NAN
    return min(values)


def jsParseFloat(text: str) -> float:
    """parseFloat (the number at the start of the text, NaN if there is none)"""
    match = re.match(r'\s*([+-]?(Infinity|\d+\.?\d*([eE][+-]?\d+)?|\.\d+([eE][+-]?\d+)?))', text)
    if not match:
        return NAN
    number = match.group(1)
    if number.lstrip('+-') == 'Infinity':
        return -INF if number.startswith('-') else INF
    return float(number)


def jsParseInt(text: str) -> int | float:
    """parseInt (the integer at the start of the text, NaN if there is none)"""
    match = re.match(r'\s*([+-]?\d+)', text)
    return int(match.group(1)) if match else NAN


def jsISOString(ms: int) -> str:
    """new Date(ms).toISOString()"""
    moment = datetime.fromtimestamp(ms / 1000, tz=timezone.utc)
    return moment.strftime('%Y-%m-%dT%H:%M:%S.') + f'{ms % 1000:03d}Z'


# names V8 (ICU, English) uses in Date.prototype.toString for the usual UTC offsets here
_TIME_ZONE_NAMES = {
    60: 'Central European Standard Time',
    120: 'Central European Summer Time',
    0: 'Coordinated Universal Time'
}


def jsDateToString(ms: int) -> str:
    """String(new Date(ms)), e.g. 'Wed Nov 18 2026 11:31:46 GMT+0100 (Central European Standard Time)'"""

    moment = datetime.fromtimestamp(ms / 1000).astimezone()
    offset = int(moment.utcoffset().total_seconds() // 60)
    sign = '+' if offset >= 0 else '-'
    name = _TIME_ZONE_NAMES.get(offset, moment.tzname())
    return moment.strftime('%a %b %d %Y %H:%M:%S') + f' GMT{sign}{abs(offset) // 60:02d}{abs(offset) % 60:02d} ({name})'


# value conversion of the device parameters (shared/IDeviceConfig.ts)
def _optional(config: dict, key: str, default: object) -> object:
    """config[key] ?? default"""
    value = config.get(key, UNDEFINED)
    return value if isDefined(value) else default


def toHardwareValue(value: object, config: dict) -> float:
    """Display value -> integer of the device (linear: ToInt32 & 0x7fffffff, log: Math.round)"""

    factor = jsNumber(_optional(config, 'factor', 1))
    offset = jsNumber(_optional(config, 'offset', 0))
    value = jsNumber(value)
    if config.get('linLog') == 'log':
        logarithm = math.log10(value) if value > 0 else (-INF if value == 0 else NAN)
        return jsRound(jsDiv(logarithm - offset, factor))
    return jsToInt32(value * factor + offset) & 0x7FFFFFFF


def toDisplayValue(value: object, config: dict) -> float:
    """Integer of the device -> display value"""

    factor = jsNumber(_optional(config, 'factor', 1))
    offset = jsNumber(_optional(config, 'offset', 0))
    value = jsNumber(value)
    if config.get('linLog') == 'log':
        try:
            return math.pow(10., factor * value + offset)
        except OverflowError:
            return INF
    return jsDiv(value - offset, factor)


def hashToInt32(text: str) -> int:
    """Hash of the device config (4 characters) as the device reports it (mcHashDevice)"""

    if len(text) != 4:
        raise ValueError(f'Hash need to be 4 bytes long was: {text}')
    return struct.unpack('>i', bytes(ord(character) & 0x7F for character in text))[0]


# config normalization (validate.config.ts, zod: keys in schema order, defaults added, optional keys left out)
def _normalize(source: dict, fields: list) -> dict:
    """fields: (key, default or UNDEFINED, conversion or None)"""

    result = {}
    for key, default, conversion in fields:
        if key in source and source[key] is not None:
            value = source[key]
            result[key] = conversion(value) if conversion else value
        elif default is not UNDEFINED:
            result[key] = default() if callable(default) else default
    return result


def _normalizeFormat(value: dict) -> dict:
    """Format of a number (style, decimals)"""
    return _normalize(value, [('style', 'float', None), ('decimals', 2, None)])


def _normalizeLimit(value: dict) -> dict:
    """Limit of a number parameter (below, above, message, action)"""
    return _normalize(value, [
        ('below', UNDEFINED, None), ('above', UNDEFINED, None),
        ('message', UNDEFINED, lambda message: _normalize(message, [
            ('text', UNDEFINED, None), ('type', UNDEFINED, None), ('sendTo', UNDEFINED, None)
        ])),
        ('action', UNDEFINED, None)
    ])


def _normalizeAxis(value: dict) -> dict:
    """Axis of a chart"""
    return _normalize(value, [
        ('format', lambda: {'style': 'float', 'decimals': 2}, _normalizeFormat), ('name', UNDEFINED, None),
        ('displayName', UNDEFINED, None), ('min', 0, None), ('max', 1, None), ('type', 'value', None)
    ])


def _normalizeSeries(value: dict) -> dict:
    """Series of a chart"""
    return _normalize(value, [
        ('data', UNDEFINED, None), ('displayName', UNDEFINED, None), ('type', 'line', None), ('isArray', False, None),
        ('color', UNDEFINED, None)
    ])


def normalizeParameter(parameter: dict) -> dict:
    """Parameter of the session (the fields depend on its type)"""
    kind = parameter.get('type')
    fields = [
        ('type', UNDEFINED, None), ('name', UNDEFINED, None),
        ('displayName', '' if kind == 'chart' else UNDEFINED, None), ('unit', UNDEFINED, None),
        ('visible', 'user', None), ('editable', 'none', None), ('disableOnActiveMeasurement', False, None),
        ('defaultValue', UNDEFINED, None), ('position', 'params', None), ('modes', UNDEFINED, None),
        ('tooltip', UNDEFINED, None)
    ]
    if kind == 'number':
        fields += [
            ('min', 0, None), ('max', 100, None), ('step', UNDEFINED, None),
            ('format', lambda: {'style': 'float', 'decimals': 2}, _normalizeFormat),
            ('limits', UNDEFINED, lambda limits: [_normalizeLimit(limit) for limit in limits])
        ]
    elif kind == 'string':
        fields += [('textarea', False, None), ('resetOnClick', False, None)]
    elif kind == 'select':
        fields += [('options', UNDEFINED, None), ('setValues', UNDEFINED, None)]
    elif kind == 'chart':
        fields += [
            ('xAxis', UNDEFINED, _normalizeAxis), ('yAxis', UNDEFINED, _normalizeAxis),
            ('series', UNDEFINED, lambda series: [_normalizeSeries(item) for item in series])
        ]
    return _normalize(parameter, fields)


def normalizeDeviceParameter(parameter: dict) -> dict:
    """Parameter of the device (mcId, conversion, limits)"""
    return _normalize(parameter, [
        ('mcId', UNDEFINED, None), ('name', UNDEFINED, None), ('kind', UNDEFINED, None), ('linLog', 'lin', None),
        ('factor', 1, None), ('offset', 0, None), ('defaultValue', 0, None), ('min', 0, None), ('max', 100, None)
    ])


def normalizeConfig(config: dict) -> dict:
    """Device config as dis.exe validates it (keys in the order of the schema, defaults added)"""
    return _normalize(config, [
        ('--', UNDEFINED, None), ('id', UNDEFINED, None), ('name', UNDEFINED, None),
        ('updateInterval', UNDEFINED, None), ('species', UNDEFINED, None), ('startId', 1, None),
        ('localDirectory', '', None), ('localFile', '', None), ('saveFileFolder', UNDEFINED, None),
        ('checksum', UNDEFINED, None),
        ('device', UNDEFINED, lambda device: _normalize(device, [
            ('id', UNDEFINED, None), ('ip', UNDEFINED, None), ('name', UNDEFINED, None),
            ('remotePort', UNDEFINED, None), ('localPort', UNDEFINED, None), ('mcHash', UNDEFINED, None),
            ('params', UNDEFINED, lambda params: [normalizeDeviceParameter(parameter) for parameter in params])
        ])),
        ('parameters', UNDEFINED, lambda parameters: [normalizeParameter(parameter) for parameter in parameters])
    ])


class ARISConfig:
    """
    Device config of the manufacturer (read only)

    :param path: devcfg/ARIS_<serial>.json (its parent folder is the working folder of dis.exe), None: DefaultParams
    """

    def __init__(self, path: Path | str | None = None):
        if path is None:
            path = Path(DefaultParams.aris_folder) / DefaultParams.aris_config_file
        self.path = Path(path)
        self.data = json.loads(self.path.read_text(encoding='utf-8'))

    @property
    def folder(self) -> Path:
        """devcfg (localDirectory of dis.exe)"""
        return self.path.parent

    @property
    def base_folder(self) -> Path:
        """Working folder of dis.exe (relative paths of the config are relative to it)"""
        return self.path.parent.parent

    @property
    def name(self) -> str:
        """Name of the device"""
        return self.data.get('name', '')

    @property
    def ip(self) -> str:
        """IP address of the device"""
        return self.data['device']['ip']

    @property
    def port(self) -> int:
        """UDP port of the device"""
        return self.data['device']['remotePort']

    @property
    def local_port(self) -> int:
        """Local UDP port (the device answers to it)"""
        return self.data['device']['localPort']

    def sessionConfig(self) -> dict:
        """Session config exactly as dis.exe holds it (and writes it into the save files)"""

        config = normalizeConfig(self.data)
        directory = self.folder.name
        config['localDirectory'] = directory
        config['localFile'] = ntpath.join(directory, self.path.name)
        config['startId'] = 0
        config['species'] = ntpath.join(directory, config['species']) if jsTruthy(config.get('species')) else UNDEFINED
        return config

    def parameter(self, name: str) -> dict | None:
        """Parameter of the session with this name (None if there is none)"""
        return next((parameter for parameter in self.data['parameters'] if parameter['name'] == name), None)


def loadSpeciesFile(path: Path | None) -> dict:
    """species.csv -> {mass: 'name, name'} with subscript digits (graph/species.ts)"""

    species = {}
    if path is None:
        return species
    text = Path(path).read_text(encoding='utf-8')
    for index, line in enumerate(text.split('\n')):
        if index > 0:
            parts = line.split(',')
            mass = jsParseInt(parts[0])
            names = []
            for part in parts[1:]:
                part = part.strip()
                names.append(''.join(chr(0x2080 + ord(c) - 48) if '0' <= c <= '9' else c for c in part))
            species[jsToString(mass)] = ', '.join(names)
    return species


def loadPressureFile(path: Path) -> list[tuple[float, float]]:
    """pressureMap_<range>.csv -> [(countRate, pressure)] (graph/pressure.ts, errors give an empty map)"""

    result = []
    try:
        text = Path(path).read_text(encoding='utf-8')
    except OSError:
        return result
    for line in text.split('\n'):
        parts = line.split(',')
        pressure = jsParseFloat(parts[1]) if len(parts) > 1 else NAN
        count_rate = jsParseFloat(parts[0])
        if not math.isnan(pressure) and not math.isnan(count_rate):
            result.append((count_rate, pressure))
    return result


def calculatePressureCoarseAvg(count_rate: float, pressure_map: list) -> float:
    """Pressure of a count rate, linear interpolation of the pressure map (graph/pressure.ts)"""
    if not pressure_map:
        return 0
    index = next((i for i, (rate, _) in enumerate(pressure_map) if rate >= count_rate), -1)
    if index == -1:
        return pressure_map[-1][1]
    pa = pressure_map[index - 1][1] if index > 0 else 0
    pb = pressure_map[index][1]
    ca = pressure_map[index - 1][0] if index > 0 else 0
    cb = pressure_map[index][0]
    t = jsDiv(count_rate - ca, cb - ca)
    return pa + (pb - pa) * t


# window functions (graph/window.ts): channel -> mass and its derivative
FORMULAS = {
    'a*t^2 + b*t + c': (
        lambda t, a, b, c: a * t * t + b * t + c,
        lambda t, a, b, c: a * t / 2 + b,
    ),
    'a*(t-b)^2 + c': (
        lambda t, a, b, c: a * (t - b) * (t - b) + c,
        lambda t, a, b, c: a * (t - b) * 2,
    ),
}
_window_cache: dict = {}


def evaluateFormula(
    a: object,
    b: object,
    c: object,
    size: int,
    select: object,
    index: int = 0,
    digits: int = 0
) -> list[float]:
    """Window function of all channels (mass of each channel or its derivative), cached"""
    key = (repr(a), repr(b), repr(c), size, select, index, digits)
    if key not in _window_cache:
        formula = (FORMULAS.get(select) or FORMULAS['a*(t-b)^2 + c'])[index]
        a, b, c = jsNumber(a), jsNumber(b), jsNumber(c)
        result = []
        for t in range(size):
            value = jsToFixedNumber(formula(float(t), a, b, c), digits)
            result.append(jsMax(0, jsMin(2048, value)))
        _window_cache[key] = result
    return list(_window_cache[key])


class ARISDevice:
    """
    Port of Device and the UDP client of dis.exe. Call poll() before each update of the model (it handles the received
    replies like the message events of the client).

    :param config: normalized device config (ARISConfig.sessionConfig()['device'])
    :param read_only: only GET_PARA and GET_SPECTRUM are sent, all other commands are dropped (and logged)
    """

    def __init__(self, config: dict, read_only: bool = False):
        self.config = config
        self.read_only = read_only
        self.firmware_version = [0, 0, 0, 0]
        self.running = False
        self.device_state = 'unknown'
        self.hardware_values: dict = {}
        self.display_values: dict = {}
        self.spectrum: list = [0] * SPECTRUM_SIZE
        self.emission_changed = False
        self.error: str | None = None
        self.connection_timeout = config.get('connectionTimeout', 5000)
        self.mc_hash_number = hashToInt32(config['mcHash'])
        self.address = (config['ip'], config['remotePort'])
        self.socket: socket.socket | None = None
        self.temp_data: list = [UNDEFINED] * SPECTRUM_SIZE
        self.last_response_time = nowMs()
        self.sent: list[tuple[float, str, bool]] = []
        self.received: dict[int, int] = {}
        for parameter in config['params']:
            value = parameter.get('defaultValue', 0)
            self.display_values[parameter['name']] = value if isDefined(value) else 0
            self.hardware_values[parameter['name']] = toHardwareValue(self.display_values[parameter['name']], parameter)

    # socket
    def open(self) -> 'ARISDevice':
        """Binds the local port (fails if dis.exe runs, it uses the same port)"""

        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.bind(('', self.config['localPort']))
        except OSError as error:
            sock.close()
            port = self.config['localPort']
            raise ConnectionError(f'Local UDP port {port} is in use ({error}). Close dis.exe or the other ARIS program, only one program can talk to the ARIS.') from error
        sock.setblocking(False)
        self.socket = sock
        return self

    def close(self):
        """Closes the socket"""
        if self.socket is not None:
            self.socket.close()
            self.socket = None

    def send(self, data: bytes):
        """Sends a packet (in read only mode only GET_PARA and GET_SPECTRUM), the last 200 are kept in sent"""
        command = ARISCommand(data[0])
        allowed = not self.read_only or command.reads_only
        self.sent.append((_time(), command.name, allowed))
        del self.sent[:-200]
        if not allowed or self.socket is None:
            return
        try:
            self.socket.sendto(data, self.address)
        except OSError as error:
            self.error = str(error)
            self.device_state = 'error'

    def poll(self) -> int:
        """Handles all received packets, returns their number"""

        count = 0
        if self.socket is None:
            return count
        while True:
            try:
                data, _ = self.socket.recvfrom(8192)
            except BlockingIOError:
                break
            except ConnectionResetError:
                # Windows: ICMP port unreachable of an earlier send
                continue
            except OSError as error:
                self.error = str(error)
                self.device_state = 'error'
                break
            count += 1
            try:
                self.handleMessage(data)
            except (struct.error, IndexError):
                pass
        return count

    def handleMessage(self, data: bytes):
        """Handles a reply of the device (the first byte is the reply id, the second the command)"""
        if len(data) < 2 or data[0] != DefaultParams.aris_reply_id:
            return
        command = data[1]
        self.received[command] = self.received.get(command, 0) + 1
        if command == ARISCommand.GET_PARA:
            firmware = list(data[2:6])
            count = data[6]
            values = {}
            position = 7
            for _ in range(count):
                parameter_id = data[position]
                values[parameter_id] = struct.unpack_from('>i', data, position + 1)[0]
                position += 5
            self.error = None
            self.last_response_time = nowMs()
            self.updateHardwareValues(firmware, values)
        elif command == ARISCommand.START:
            self.last_response_time = nowMs()
            self.running = True
        elif command == ARISCommand.STOP:
            self.last_response_time = nowMs()
            self.running = False
        elif command == ARISCommand.CLEAR:
            for index in range(SPECTRUM_SIZE):
                self.temp_data[index] = 0
        elif command == ARISCommand.GET_SPECTRUM:
            packet = data[2]
            offset = 0 if packet == 1 else 350 if packet == 2 else 700
            size = 350 if packet in (1, 2) else 324
            self.temp_data[offset:offset + size] = struct.unpack_from(f'>{size}i', data, 3)
            if packet == 3:
                roi, events, double_events, running_state = struct.unpack_from('>4i', data, 3 + 4 * size)
                self.last_response_time = nowMs()
                self.updateSpectrumData({
                    'data': self.temp_data, 'roi': roi, 'numberOfEvents': events,
                    'numberOfDoubleEvents': double_events, 'runningState': running_state
                })
        elif command == ARISCommand.INIT:
            self.error = None
            self.device_state = 'online'
            self.last_response_time = nowMs()
        elif command == ARISCommand.SHUTDOWN:
            self.error = None
            self.device_state = 'shutdown'
        elif command == ARISCommand.CHANGE_EMISSION:
            self.last_response_time = nowMs()

    # values
    def parameterConfig(self, name: str) -> dict | None:
        """Config of the device parameter with this name (None if there is none)"""
        return next((parameter for parameter in self.config['params'] if parameter['name'] == name), None)

    def setParameter(self, name: str, value: object):
        """Sets a display value, writable parameters are sent if the device is online"""
        config = self.parameterConfig(name)
        if config and config['kind'] in ('hwWr', 'hwSt', 'hwInit', 'hwPid'):
            self.display_values[name] = value
            hardware_value = toHardwareValue(value, config)
            if not self.hardware_values[name] == hardware_value:
                self.hardware_values[name] = hardware_value
                if self.device_state == 'online':
                    if config['kind'] == 'hwWr':
                        self.sendSetPara(config['mcId'], hardware_value)
                    elif config['kind'] == 'hwPid':
                        self.emission_changed = True

    def sendParameter(self):
        """Sends the emission parameters if one of them changed"""
        if self.device_state == 'online' and self.emission_changed:
            values = self.hardware_values
            self.sendChangeEmission(values['ieTarget'], values['ieMin'], values['ieMax'], values['uSemTarget'])
            self.emission_changed = False

    def updateHardwareValues(self, firmware: list, values: dict):
        """Values of GET_PARA: display values, device state and the check of the config hash"""
        self.firmware_version = firmware
        for config in self.config['params']:
            if config['kind'] != 'hwRd':
                continue
            value = values.get(config['mcId'])
            if value is not None and value != self.hardware_values.get(config['name']):
                self.hardware_values[config['name']] = value
                self.display_values[config['name']] = toDisplayValue(value, config)
        if self.mc_hash_number != self.hardware_values.get('mcHashDevice'):
            self.device_state = 'error'
            self.error = 'Device config does not correspond with connected device'
        status = self.display_values.get('status')
        if status == 0:
            self.device_state = 'unknown'
        elif status == 1:
            self.device_state = 'not_initialized'
        elif isinstance(status, (int, float)) and status > 1:
            self.device_state = 'online'

    def updateSpectrumData(self, response: dict):
        """Spectrum and the spectrum values (events, roi, ...) of GET_SPECTRUM"""
        self.spectrum = list(response['data'])
        for config in self.config['params']:
            if config['kind'] == 'hwSp':
                value = response.get(config['name'])
                if jsTruthy(value) and not isinstance(value, list):
                    self.display_values[config['name']] = value

    def getState(self) -> dict:
        """State of the device for the graph"""
        return {
            'status': self.device_state,
            'firmwareVersion': self.firmware_version,
            'parameterValues': self.display_values,
            'spectrum': self.spectrum,
            'error': self.error if self.error is not None else UNDEFINED
        }

    def checkConnectionTimeout(self) -> bool:
        """True (and state unknown) if the device did not answer within the connection timeout"""
        if self.last_response_time == 0 or self.device_state != 'online':
            return False
        if nowMs() - self.last_response_time > self.connection_timeout:
            self.device_state = 'unknown'
            self.error = f'Device connection timed out after {self.connection_timeout}ms'
            return True
        return False

    # commands
    def update(self):
        """Requests the parameters and, while running, the spectrum"""
        self.sendGetPara()
        if self.device_state == 'online' and not self.checkConnectionTimeout():
            if self.running:
                self.sendGetSpectrum()

    def start(self):
        """Starts the measurement with the current mode, roi and preset"""
        if self.device_state == 'online':
            values = self.hardware_values
            self.sendStart(
                values['mode'],
                values['roiMin'],
                values['roiMax'],
                values['preset'],
                values['doubleCorrection'] == 1
            )

    def stop(self):
        """Stops the measurement"""
        if self.device_state == 'online':
            self.sendStop()

    def clear(self):
        """Clears the spectrum"""
        if self.device_state == 'online':
            self.sendClear()
            for index in range(len(self.spectrum)):
                self.spectrum[index] = 0

    def changeEmission(self, ie_target: float, ie_min: float, ie_max: float, u_sem_target: float):
        """Changes the emission regulation (target, min, max, SEM voltage)"""
        if self.device_state == 'online':
            self.sendChangeEmission(ie_target, ie_min, ie_max, u_sem_target)

    def init(self):
        """Initializes the device (switches on the high voltages and the filament)"""
        values = {
            config['name']: self.hardware_values[config['name']]
            for config in self.config['params'] if config['kind'] in ('hwInit', 'hwPid')
        }
        self.sendInit(values)
        self.device_state = 'online'
        self.last_response_time = nowMs()

    def shutdown(self):
        """Stops and shuts down the device (voltages and filament off)"""
        self.sendStop()
        self.sendShutdown()

    # packets (udpClient.ts)
    def sendSetPara(self, parameter_id: int, value: float):
        """SET_PARA packet"""
        value = jsToInt32(jsToInt32(value) & 0xFFFFFFFF)
        self.send(struct.pack('>BBi', ARISCommand.SET_PARA, jsToUint8(parameter_id), value))

    def sendGetPara(self):
        """GET_PARA packet"""
        self.send(bytes([ARISCommand.GET_PARA]))

    def sendGetSpectrum(self):
        """GET_SPECTRUM packet"""
        self.send(bytes([ARISCommand.GET_SPECTRUM]))

    def sendStart(self, mode: float, roi_min: float, roi_max: float, preset: float, double_hit_correction: bool):
        """START packet"""
        self.send(struct.pack(
            '>BBhhiB', ARISCommand.START, jsToUint8(mode), jsToInt16(roi_min), jsToInt16(roi_max), jsToInt32(preset),
            1 if double_hit_correction else 0
        ))

    def sendStop(self):
        """STOP packet"""
        self.send(bytes([ARISCommand.STOP]))

    def sendClear(self):
        """CLEAR packet"""
        self.send(bytes([ARISCommand.CLEAR]))

    def sendInit(self, values: dict):
        """INIT packet with the init and emission values"""
        self.send(struct.pack(f'>B{len(values)}i', ARISCommand.INIT, *(jsToInt32(value) for value in values.values())))

    def sendShutdown(self):
        """SHUTDOWN packet"""
        self.send(bytes([ARISCommand.SHUTDOWN]))

    def sendChangeEmission(self, ie_target: float, ie_min: float, ie_max: float, u_sem_target: float):
        """CHANGE_EMISSION packet"""
        self.send(struct.pack(
            '>B4i',
            ARISCommand.CHANGE_EMISSION,
            jsToInt32(ie_target),
            jsToInt32(ie_min),
            jsToInt32(ie_max),
            jsToInt32(u_sem_target)
        ))


class ARISModel:
    """
    Port of the session of dis.exe (session.ts + model.ts): call process() every updateInterval (0.5 s) after
    device.poll(). The state (self.state) has the same keys, order and values as the one dis.exe sends to its web page
    and writes into the save files.

    :param config: device config of the manufacturer
    :param save_folder: folder of the save files (default: saveFileFolder of the config relative to the dis.exe folder)
    :param read_only: the device only sends GET_PARA/GET_SPECTRUM
    """

    def __init__(self, config: ARISConfig, save_folder: Path | str | None = None, read_only: bool = False):
        self.aris_config = config
        self.config = config.sessionConfig()
        self.parameters: list = self.config['parameters']
        self.device = ARISDevice(self.config['device'], read_only)
        self.local_directory = config.folder
        if save_folder is None and jsTruthy(self.config.get('saveFileFolder')):
            save_folder = config.base_folder / self.config['saveFileFolder']
        self.save_folder = Path(save_folder) if save_folder is not None else None

        species = self.config.get('species')
        self.species_map = loadSpeciesFile(config.base_folder / species if jsTruthy(species) else None)
        self.window_function_parameter = next((p for p in self.parameters if p['name'] == 'windowFnSelect'), {})
        self.range_mode_parameter = next((p for p in self.parameters if p['name'] == 'rangeMode'), {})
        self.save_session_timestamp: str | None = None
        self.server_messages: list = []
        self.last_error = 0
        self.measurement = {
            'state': 'idle', 'totalTime': 0, 'totalValids': 0, 'validsInInterval': 0, 'maxDuration': UNDEFINED,
            'currentInterval': 0, 'recordedTime': 0, 'lastStarted': 0, 'lastMode': 'raw'
        }
        self.raw_history: list = []
        self.relative_history: list = []
        self.limit_state: dict = {}

        # states of the graph functions (useState)
        self._select_last: dict[str, str | None] = {'window': None, 'range': None}
        self._last_time = None
        self._triggers = {name: [False, False] for name in ('start', 'stop', 'clear', 'init', 'shutdown', 'save')}
        self._timer: dict | None = None
        self._avg_valids: list = []
        self._avg_spectrum: list = []
        self._avg_pressure: list = []
        self._pressure_maps: dict = {}

        # session input: actions, init and the parameters with a default value
        self.input: dict = {'actions': {}, 'init': {}}
        for parameter in self.parameters:
            if parameter['type'] in ('number', 'string', 'select') and 'defaultValue' in parameter:
                self.input[parameter['name']] = parameter['defaultValue']
        self.state: dict | None = None
        self.saved_files: list[Path] = []

    # session
    def open(self) -> 'ARISModel':
        """Binds the port and runs the first update (like the constructor of the session in dis.exe)"""

        self.device.open()
        self.process(0)
        return self

    def close(self):
        """Closes the socket"""
        self.device.close()

    def tick(self):
        """One update interval: received replies, then the graph"""

        self.device.poll()
        self.process(self.config['updateInterval'] / 1000)

    def process(self, dt: float):
        """Runs the graph with the input and keeps the new state"""
        self.input = {**self.input, 'time': nowMs(), 'fixedDeltaTime': dt}
        state = self.graph(self.input, self.state)
        for key in state:
            if key in self.input:
                self.input[key] = state[key]
        self.input['actions'] = {}
        self.state = state

    def setParameter(self, name: str, value: object):
        """Sets a parameter of the session (sent with the next update)"""
        self.input[name] = value

    def start(self):
        """Starts the measurement with the next update"""
        self.input['actions']['start'] = True

    def stop(self):
        """Stops the measurement with the next update"""
        self.input['actions']['stop'] = True

    def clear(self):
        """Clears the measurement with the next update"""
        self.input['actions']['clear'] = True

    def init(self):
        """Initializes the device with the next update (switches on the high voltages and the filament)"""
        self.input['actions']['init'] = True

    def shutdown(self):
        """Shuts the device down with the next update"""
        self.input['actions']['shutdown'] = True

    def save(self):
        """Saves the session with the next update"""
        self.input['actions']['save'] = True

    # saving
    def saveSessionName(self, prefix: object, extension: str = 'json') -> str:
        """File name of the save files (prefix and the time of the first save of the session)"""
        if self.save_session_timestamp is None:
            self.save_session_timestamp = jsISOString(nowMs())
        prefix = '' if not isDefined(prefix) else jsToString(prefix)
        return f'{prefix}{self.save_session_timestamp[:19]}.{extension}'.replace(':', '-')

    def saveSession(self, session: dict) -> str:
        """Writes the session file like dis.exe, returns the server message"""
        if self.save_folder is None:
            return 'Save file folder not set. Cannot save session'
        path = os.path.abspath(os.path.join(self.save_folder, self.saveSessionName(session.get('savePrefix'))))
        try:
            text = jsonStringify({
                'name': self.config['name'],
                'sessionId': self.config['id'],
                'config': {**self.config, 'parameters': self.parameters, 'device': self.device.config},
                'state': session,
            })
            with open(path, 'w', encoding='utf-8', newline='') as file:
                file.write(text)
            self.saved_files.append(Path(path))
            return f'Saved session to {path}'
        except OSError:
            return f'Cannot write to {path}'

    def saveHistory(
        self,
        prefix: object,
        spectrum: list,
        time: int,
        dt: float,
        record: bool,
        clear: bool
    ) -> str | None:
        """Appends the spectrum to the history file (csv) while recording, returns an error message"""
        if self.save_folder is None:
            return 'Save file folder not set. Cannot save history'
        if record:
            if clear:
                self.save_session_timestamp = None
            path = os.path.abspath(os.path.join(self.save_folder, self.saveSessionName(prefix, 'csv')))
            try:
                with open(path, 'a', encoding='utf-8', newline='') as file:
                    items = [jsDateToString(time), dt, *spectrum]
                    file.write(';'.join('' if not isDefined(item) else jsToString(item) for item in items) + '\n')
            except OSError:
                return f'Cannot write to {path}'

    # measurement bookkeeping
    def resetMeasurement(self, mode: object, duration: object, dead_time: object, max_measurements: object):
        """Resets the measurement bookkeeping for a new measurement"""
        measurement = self.measurement
        measurement['state'] = 'idle'
        measurement['totalTime'] = 0
        measurement['totalValids'] = 0
        if mode in ('single', 'raw'):
            measurement['maxDuration'] = duration
        elif mode == 'temporal' and jsNumber(max_measurements) > 0:
            period = jsNumber(duration) + jsNumber(dead_time)
            measurement['maxDuration'] = period * jsNumber(max_measurements) - jsNumber(dead_time)
        else:
            measurement['maxDuration'] = UNDEFINED
        measurement['currentInterval'] = 0
        measurement['recordedTime'] = 0
        measurement['lastStarted'] = 0
        measurement['validsInInterval'] = 0
        measurement['lastMode'] = mode
        self.save_session_timestamp = None

    def recordMeasurement(self, dt: float, valids: float):
        """Adds the time and the valid events of an update"""
        measurement = self.measurement
        if measurement['state'] == 'recording':
            measurement['totalTime'] += dt
            measurement['recordedTime'] += dt
            measurement['totalValids'] += valids
            measurement['validsInInterval'] += valids
        elif measurement['state'] == 'cooldown':
            measurement['totalTime'] += dt

    def resetLimits(self, input: dict):
        """Resets the limit states and their messages"""
        for limit in self.limit_state.values():
            if 'sendTo' in limit:
                input[limit['sendTo']] = '-'
        self.limit_state = {}

    def hitLimit(self, name: str, index: int) -> bool:
        """True if the same limit was reached three times in a row (index -1: no limit)"""
        if index == -1:
            self.limit_state.pop(name, None)
            return False
        state = self.limit_state.setdefault(name, {})
        if state.get('index') == index:
            state['count'] = state.get('count', 0) + 1
            return state['count'] == 3
        state['index'] = index
        state['count'] = 1
        return False

    # graph helpers (useState based functions of dis.exe)
    def setValuesFromSelect(self, slot: str, selected: object, parameter: dict) -> dict:
        """Values of a select parameter (setValues) when its selection changes"""
        result = {}
        if self._select_last[slot] != selected and jsTruthy(selected):
            set_values = (parameter.get('setValues') or {}).get(selected)
            if set_values:
                result.update(set_values)
            self._select_last[slot] = selected
        return result

    def trigger(self, name: str, value: object) -> bool:
        """True once when the value changes to true (rising edge)"""
        state = self._triggers[name]
        triggered = state[0]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            should = jsTruthy(value)
        else:
            should = value > 0
        state[0] = should
        if not triggered and should:
            state[1] = True
            return True
        state[1] = False
        return False

    def timer(self, time: int, start: bool, stop: bool, clear: bool, max_duration: object) -> dict:
        """Timer of the measurement (running, duration in s, stopped, started)"""
        if self._timer is None:
            self._timer = {'start': time, 'stop': time, 'running': False}
        timer = self._timer
        start_time, stop_time, running = timer['start'], timer['stop'], timer['running']
        stopped = started = False
        if start:
            timer['running'] = True
            timer['start'] = time
            started = True
        if running and (stop or (jsTruthy(max_duration) and (time - start_time) / 1000 >= jsNumber(max_duration))):
            timer['running'] = False
            timer['stop'] = time
            stopped = True
            duration = time - start_time
        elif running:
            duration = time - start_time
        else:
            duration = stop_time - start_time
        if clear:
            timer['running'] = False
            timer['start'] = 0
            timer['stop'] = 0
            stopped = True
            duration = 0
        return {
            'running': False if stopped else True if started else running, 'duration': duration / 1000,
            'stopped': stopped, 'started': started
        }

    @staticmethod
    def avgWindow(entries: list, value: float, window_size: float, recording: bool, clear: bool) -> tuple[list, float]:
        """Sliding average of values over the last window_size updates"""
        if clear:
            entries = []
        if recording and value >= 0:
            entries.append(value)
            if len(entries) > window_size:
                del entries[:len(entries) - int(window_size)]
        total = 0
        for entry in entries:
            total += entry
        return entries, (total / len(entries) if entries else 0)

    @staticmethod
    def avgWindow2d(entries: list, data: list, window_size: float, recording: bool, clear: bool) -> tuple[list, list]:
        """Sliding average of spectra over the last window_size updates"""
        if clear:
            entries = []
        if recording:
            total = data[0]
            for value in data[1:]:
                total += value
            if total >= 0:
                entries.append(data)
                if len(entries) > window_size:
                    del entries[:len(entries) - int(window_size)]
        totals = [0] * len(data)
        for entry in entries:
            for index in range(len(entry)):
                totals[index] += entry[index]
        result = [0] * len(data)
        if entries:
            for index in range(len(data)):
                result[index] = totals[index] / len(entries)
        return entries, result

    def pressureCoarse(self, count_rate: float, pressure_map: object) -> float:
        """Pressure of a count rate with the pressure map file (cached)"""
        if jsTruthy(pressure_map):
            key = jsToString(pressure_map)
            if key not in self._pressure_maps:
                self._pressure_maps[key] = loadPressureFile(self.local_directory / key)
            return calculatePressureCoarseAvg(count_rate, self._pressure_maps[key])
        return 0

    def deviceStep(self, input: dict) -> dict:
        """graph/device.ts"""

        device = self.device
        for key, value in input.items():
            if value is not UNDEFINED:
                device.setParameter(key, value)
        device.sendParameter()
        actions = input['actions']
        if actions.get('shutdown'):
            device.shutdown()
        else:
            if actions.get('start'):
                device.start()
            if actions.get('stop'):
                device.stop()
            if actions.get('clear'):
                device.clear()
            if actions.get('init'):
                device.init()
        device.update()
        state = device.getState()
        return {
            **state['parameterValues'],
            'spectrum': state['spectrum'],
            'firmwareVersion': '.'.join(jsToString(part) for part in state['firmwareVersion']),
            'deviceStatus': state['status'],
            'deviceError': state['error'] if isDefined(state['error']) else '',
        }

    # the graph (model.ts)
    def graph(self, _input: dict, last: dict | None) -> dict:
        """One update of the session (model.ts): limits, triggers, measurement, device, spectra and pressures"""
        input = dict(_input)
        window_selected = _input.get('windowFnSelect', UNDEFINED)
        range_selected = _input.get('rangeMode', UNDEFINED)
        input.update(self.setValuesFromSelect('window', window_selected, self.window_function_parameter))
        input.update(self.setValuesFromSelect('range', range_selected, self.range_mode_parameter))
        time = input['time']
        window_select = input.get('windowFnSelect', UNDEFINED)
        fixed_dt = input['fixedDeltaTime']
        if self._last_time is None:
            self._last_time = time
        last_time = self._last_time
        self._last_time = time
        dt = (time - last_time) / 1000
        measurement = self.measurement

        def get(name: str) -> object:
            """Value of the input (undefined if missing)"""
            return input.get(name, UNDEFINED)

        if measurement['lastMode'] != get('mode'):
            self.resetLimits(input)
            self.resetMeasurement(
                get('mode'),
                get('measurementDuration'),
                get('measurementDeadTime'),
                get('maxMeasurements')
            )

        if measurement['state'] not in ('idle', 'finished'):
            for parameter in self.parameters:
                limits = parameter.get('limits')
                if parameter['type'] != 'number' or not limits:
                    continue
                value = get(parameter['name'])
                if not isDefined(value):
                    value = last.get(parameter['name'], UNDEFINED) if last else UNDEFINED
                if not isDefined(value):
                    continue
                value = jsNumber(value)
                index = next((
                    i for i, limit in enumerate(limits)
                    if (not jsTruthy(limit.get('below')) or value < limit['below'])
                    and (not jsTruthy(limit.get('above')) or value > limit['above'])
                ), -1)
                if self.hitLimit(parameter['name'], index) and index != -1:
                    limit = limits[index]
                    if limit.get('action'):
                        input['actions'][limit['action']] = True
                    message = limit.get('message') or {}
                    display_name = jsToString(parameter.get('displayName', UNDEFINED))
                    text = message.get('text', f'Limit(s) reached for {display_name}')
                    send_to = message.get('sendTo')
                    if send_to:
                        self.limit_state[parameter['name']]['sendTo'] = send_to
                        input[send_to] = f'{message["type"]}|{text}' if message.get('type') else text
                    self.server_messages.append({'ts': time, 'text': text})

        actions = input['actions']
        start = self.trigger('start', actions.get('start'))
        stop = self.trigger('stop', actions.get('stop'))
        clear = self.trigger('clear', actions.get('clear'))
        init = self.trigger('init', actions.get('init'))
        shutdown = self.trigger('shutdown', actions.get('shutdown'))
        save = self.trigger('save', actions.get('save'))
        if save and last:
            self.server_messages.append({'ts': time, 'text': self.saveSession(last)})
        if clear:
            self.resetLimits(input)
            self.server_messages = []
            self.relative_history = []
            self.raw_history = []
            self.save_session_timestamp = None

        t = self.timer(time, start, stop, clear, measurement['maxDuration'])
        if t['stopped'] and not clear and get('autosave') == 'Yes' and last:
            self.server_messages.append({'ts': time, 'text': self.saveSession(last)})

        start_device = stop_device = started_measurement = finished_measurement = False
        if t['started']:
            self.resetLimits(input)
            self.resetMeasurement(
                get('mode'),
                get('measurementDuration'),
                get('measurementDeadTime'),
                get('maxMeasurements')
            )
            measurement['state'] = 'recording'
            measurement['lastStarted'] = time
            start_device = True
            started_measurement = True
            self.relative_history = []
            self.raw_history = []

        period = jsNumber(get('measurementDuration')) + jsNumber(get('measurementDeadTime'))
        next_interval = jsFloor(jsDiv(dt + measurement['totalTime'], period))
        time_in_interval = (dt + measurement['totalTime']) - period * next_interval if math.isfinite(next_interval) else NAN
        next_state = 'recording' if time_in_interval < jsNumber(get('measurementDuration')) else 'cooldown'
        max_measurements = jsNumber(get('maxMeasurements'))

        if measurement['state'] != 'finished' and (t['stopped'] or (
            measurement['lastMode'] == 'temporal' and max_measurements > 0 and (
                next_interval >= max_measurements or (next_interval == max_measurements - 1 and next_state == 'cooldown')
            )
        )):
            measurement['state'] = 'finished'
            measurement['currentInterval'] = next_interval
            stop_device = True
            finished_measurement = True

        recording_temporal = measurement['lastMode'] == 'temporal' and measurement['state'] == 'recording'
        if recording_temporal or measurement['state'] == 'cooldown':
            if next_state != measurement['state']:
                if next_state == 'recording':
                    measurement['state'] = 'recording'
                    measurement['currentInterval'] = next_interval
                    measurement['validsInInterval'] = 0
                    start_device = True
                elif next_state == 'cooldown':
                    measurement['state'] = 'cooldown'
                    measurement['currentInterval'] = next_interval
                    stop_device = True

        heating_current = get('heatingCurrent')
        out = self.deviceStep({
            **input, 'heatingCurrent': heating_current,
            'actions': {'start': start_device, 'stop': stop_device, 'clear': clear, 'init': init, 'shutdown': shutdown}
        })

        if get('saveHistory') == 'Yes':
            self.saveHistory(
                get('savePrefix'),
                out['spectrum'],
                time,
                dt,
                measurement['state'] == 'recording',
                clear or started_measurement
            )
        a, b, c = get('windowA'), get('windowB'), get('windowC')
        window_fn = evaluateFormula(a, b, c, SPECTRUM_SIZE, window_select, 0, 0)
        window_fn2 = evaluateFormula(a, b, c, SPECTRUM_SIZE, window_select, 0, 10)
        window_scale = evaluateFormula(a, b, c, SPECTRUM_SIZE, window_select, 1, 10)

        last_valids = last.get('totalValids', UNDEFINED) if last else UNDEFINED
        last_valids = jsNumber(last_valids) if isDefined(last_valids) else 0
        total_valids = jsNumber(out.get('totalValids', UNDEFINED))
        valids_diff = jsMax(0, total_valids - last_valids)
        self.recordMeasurement(dt, valids_diff)

        last_spectrum = last.get('spectrum', UNDEFINED) if last else UNDEFINED
        if not isDefined(last_spectrum):
            last_spectrum = [0] * SPECTRUM_SIZE
        spectrum_now = out['spectrum']
        delta = [
            jsNumber(value) - (jsNumber(last_spectrum[i]) if i < len(last_spectrum) and isDefined(last_spectrum[i]) else 0)
            if value is not UNDEFINED else NAN
            for i, value in enumerate(spectrum_now)
        ]
        recording = measurement['state'] == 'recording'
        reset = clear or started_measurement
        window_spectrum = jsCeil(jsDiv(get('slidingWindowSizeSpectrum'), fixed_dt))
        self._avg_valids, avg_valids = self.avgWindow(
            self._avg_valids,
            total_valids - last_valids,
            window_spectrum,
            recording,
            reset
        )
        self._avg_spectrum, avg_spectrum = self.avgWindow2d(self._avg_spectrum, delta, window_spectrum, recording, reset)
        continuous = measurement['lastMode'] == 'continuous'
        spectrum = avg_spectrum if continuous else spectrum_now
        valids = avg_valids if continuous else measurement['validsInInterval']

        current_count_rate = jsDiv(valids_diff, dt) if dt != 0 else 0
        total_count_rate = 0
        if measurement['recordedTime'] != 0:
            total_count_rate = jsDiv(measurement['totalValids'], measurement['recordedTime'])
        double_count_rate = jsNumber(out.get('numberOfDoubleEvents', UNDEFINED)) * dt
        raw_relative = [jsDiv(value, valids) if value is not UNDEFINED else NAN for value in spectrum]
        mapped_relative = [
            jsDiv(value, window_scale[i] if i < len(window_scale) and isDefined(window_scale[i]) else 0)
            for i, value in enumerate(raw_relative)
        ]
        if measurement['lastMode'] == 'temporal' and stop_device:
            self.raw_history.append(spectrum)
            self.relative_history.append(mapped_relative)

        pressure_map = get('pressureMap')
        if not isDefined(pressure_map):
            pressure_map = last.get('pressureMap', UNDEFINED) if last else UNDEFINED
        total_pressure = self.pressureCoarse(total_count_rate, pressure_map)
        current_pressure = self.pressureCoarse(current_count_rate, pressure_map)
        window_pressure = jsCeil(jsDiv(get('slidingWindowSizePressure'), fixed_dt))
        self._avg_pressure, avg_pressure = self.avgWindow(
            self._avg_pressure,
            current_pressure,
            window_pressure,
            recording,
            reset
        )

        if init:
            self.server_messages.append({'ts': time, 'text': 'Init sent to device'})
        if shutdown:
            self.server_messages.append({'ts': time, 'text': 'Shutdown sent to device'})
        if started_measurement:
            self.server_messages.append({'ts': time, 'text': 'Measurement started'})
        if finished_measurement:
            self.server_messages.append({'ts': time, 'text': 'Measurement finished'})
        if start_device:
            self.server_messages.append({'ts': time, 'text': 'Device started'})
        if stop_device:
            self.server_messages.append({'ts': time, 'text': 'Device stopped'})
        error = out.get('error', UNDEFINED)
        if isinstance(error, (int, float)) and error > 1 and self.last_error != error:
            error_parameter = next((p for p in self.parameters if p['name'] == 'error'), None)
            text = f'ERROR: {jsToString(error)}'
            if error_parameter and error_parameter['type'] == 'select':
                options = error_parameter.get('options', [])
                index = int(error) if float(error).is_integer() else -1
                text = f'ERROR: {options[index] if 0 <= index < len(options) else "undefined"}'
            self.server_messages.append({'ts': time, 'text': text})
        self.last_error = error

        state = dict(last) if last else {}
        state.update(input)
        state.update(out)
        state.update({
            'measurementState': measurement['state'],
            'time': time,
            'totalCoarsePressure': total_pressure,
            'avgCoarsePressure': avg_pressure,
            'currentCoarsePressure': current_pressure,
            'serverMessages': self.server_messages,
            'windowFnSelect': window_select,
            'running': t['running'],
            'inDeadTime': measurement['state'] == 'cooldown',
            'actualMeasurementDuration': t['duration'],
            'currentMeasurement': measurement['currentInterval'] + 1,
            'finished': measurement['state'] == 'finished',
            'windowFn': window_fn,
            'windowFn2': window_fn2,
            'rawRelative': raw_relative,
            'mappedRelative': mapped_relative,
            'heatingCurrent': heating_current,
            'currentCountRate': current_count_rate,
            'totalCountRate': total_count_rate,
            'doubleCountRate': double_count_rate,
            'raw': spectrum,
            'speciesMap': self.species_map,
            'rawHistory': self.raw_history,
            'relativeHistory': self.relative_history,
        })
        return state


def compareStructure(original: object, mine: object, path: str = '') -> list[str]:
    """Differences in keys, key order and value types between two saved files (values themselves may differ)"""

    differences = []
    if isinstance(original, dict) and isinstance(mine, dict):
        if list(original.keys()) != list(mine.keys()):
            missing = [k for k in original if k not in mine]
            extra = [k for k in mine if k not in original]
            differences.append(f'{path}: keys differ (missing {missing}, extra {extra}, order equal: {not missing and not extra})')
        for key in original:
            if key in mine:
                differences += compareStructure(original[key], mine[key], f'{path}.{key}')
    elif isinstance(original, list) and isinstance(mine, list):
        if original and mine and not isinstance(original[0], (int, float)):
            differences += compareStructure(original[0], mine[0], f'{path}[0]')
    else:
        def kind(value: object) -> str:
            """Type name of a value (number for int and float)"""
            return 'number' if isinstance(value, (int, float)) and not isinstance(value, bool) else type(value).__name__
        if kind(original) != kind(mine) and not (original is None or mine is None):
            differences.append(f'{path}: {kind(original)} != {kind(mine)}')
    return differences


def selfTest(original_file: Path | str | None = Path(DefaultParams.aris_folder) / 'saves' / 'ARIS_2026-11-10T11-26-25.json'):
    """
    Self test without the device (nothing is sent): init values, window function, number format and, with a save file of
    dis.exe, the JSON writer, the config and the keys of the state

    :param original_file: save file of dis.exe to compare with (None: no comparison)
    """

    config = ARISConfig()
    model = ARISModel(config, save_folder=None, read_only=True)
    model.process(0)
    hardware = model.device.hardware_values
    init = {p['name']: hardware[p['name']] for p in model.device.config['params'] if p['kind'] in ('hwInit', 'hwPid')}
    print('init (Medium pressure):', init)
    # what dis.exe sent at the init on 2026-11-18 09:39 (Medium pressure)
    expected = {
        'u0': 411,
        'ua': 0,
        'tSettle': 60,
        'uSemTarget': 3425,
        'uSemStep': 411,
        'ihInitial': 1667,
        'ieStart': 76,
        'ihMaxEmissionStart': 3000,
        'ihStepEmission': 333,
        'ieTarget': 384,
        'ieMin': 307,
        'ieMax': 461,
        'maxRegulationTime': 60
    }
    assert init == expected, init
    state = model.state
    assert state['windowFn2'][340] == 26.9094384128 and state['windowFn'][340] == 27, state['windowFn2'][340]
    assert jsNumberToString(1.0616636073574188e-07) == '1.0616636073574188e-7'
    assert jsNumberToString(313.13868613138686) == '313.13868613138686' and jsNumberToString(535.) == '535'
    assert jsNumberToString(1e21) == '1e+21'
    assert jsNumberToString(0.000001) == '0.000001' and jsNumberToString(1e-7) == '1e-7'
    print('state keys:', len(state), list(state)[:6], '...')

    if original_file:
        text = Path(original_file).read_text(encoding='utf-8')
        original = json.loads(text)
        # JSON writer: re-encoding the original gives the same text
        assert jsonStringify(original) == text, 'JSON writer differs from JSON.stringify'
        # config normalization: same as the config in the original file
        mine = jsonStringify({**model.config, 'parameters': model.parameters, 'device': model.device.config})
        assert mine == jsonStringify(original['config']), 'config differs'
        # state: same keys in the same order (the original has limitMessage once a limit message was shown)
        keys = [key for key in original['state'] if key != 'limitMessage']
        assert list(state.keys()) == keys, (list(state.keys()), keys)
        print(f'JSON writer, config and state keys identical to {original_file}')
    print('ARIS self test passed')


def main(control: bool = False) -> int:
    """
    Self test without the device, then the Mass Spec tab in its own window connected to the ARIS (dis.exe must be
    closed, it uses the same port). Uncaught exceptions are printed instead of closing the window.

    :param control: send commands and parameters (Init, Start, Stop, ...), otherwise read only
    """

    # imported here: the Mass Spec tab imports this module
    import sys
    import traceback
    from PyQt6.QtWidgets import QApplication
    from Windows.MassSpec import MassSpecWindow

    selfTest()

    app = QApplication(sys.argv)
    sys.excepthook = lambda kind, error, trace: print(''.join(traceback.format_exception(kind, error, trace)), file=sys.stderr)
    window = MassSpecWindow(None)
    window.setWindowTitle('ARIS test')
    window.resize(1600, 900)
    aris = window.aris_group_vbox
    aris.setReadOnly(not control)
    if not aris.connected:
        aris.connect()
    window.show()
    return app.exec()


if __name__ == '__main__':
    main()
