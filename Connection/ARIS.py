"""
Direct connection to the D.I.S ARIS (Advanced Residual Investigation System, time-of-flight residual gas analyzer)
without the manufacturer's server dis.exe.

The protocol was taken from the sources embedded in dis.exe 2.6.16 (udpClient.ts, device.ts, model.ts):
- UDP, device 192.168.15.7:12888, the PC binds the local port 12888 (dis.exe binds the same port: only one of both can run)
- all numbers big-endian; a command is one byte (+ arguments), a reply starts with REPLY_ID 20 and the command byte
- GET_PARA (41)        -> firmware (4 bytes), count, count x (id byte, int32): the read values (monitors, status, error, ...)
- GET_SPECTRUM (13)    -> 3 packets (packet id 1/2/3) with 350/350/324 int32 counts (time-of-flight channels of 5.5 ns,
                          summed since the start), packet 3 also roi, numberOfEvents, numberOfDoubleEvents, runningState
- START (10)           mode byte, roiMin int16, roiMax int16, preset int32, double hit correction byte (dis.exe: 0,0,0,0,1)
- STOP (11), CLEAR (12), SHUTDOWN (16)
- INIT (15)            13 int32 in the order of the hwInit/hwPid parameters of the device config: voltages, settle time,
                       filament and emission targets. The firmware ramps the voltages and regulates the emission itself.
- CHANGE_EMISSION (17) ieTarget, ieMin, ieMax, uSemTarget (int32), when the pressure range is changed while initialized
- SET_PARA (31)        id byte, int32 (dis.exe never sends it in normal use, not offered here)

Values are converted with the factors of the device config (hardware = display * factor, e.g. 1.37 per V, 1667 per A,
7.6986 per µA), the config file of the manufacturer is only read (devcfg/ARIS_<serial>.json, "do not modify").

The measurement logic of dis.exe is here too (ARISSession): single (stops after the duration) and continuous (spectrum
averaged over the last seconds), count rate -> total pressure with the pressure map of the range, mass axis
m = a * (channel - b)^2 + c, relative spectrum per mass unit, partial pressures of mass ranges (N2 equivalent).
The temporal mode (series of single measurements) of dis.exe is not implemented yet.
"""

import json
import socket
import struct
from dataclasses import dataclass, field
from pathlib import Path
from time import time


import numpy as np


# default installation of the manufacturer's software (only the config files are read)
ARIS_FOLDER = Path(r'C:\Users\AG_WI\Desktop\ARIS\DIS\ARIS')

CMD_START = 10
CMD_STOP = 11
CMD_CLEAR = 12
CMD_GET_SPECTRUM = 13
CMD_INIT = 15
CMD_SHUTDOWN = 16
CMD_CHANGE_EMISSION = 17
CMD_SET_PARA = 31
CMD_GET_PARA = 41
REPLY_ID = 20

SPECTRUM_SIZE = 1024
# channels per spectrum packet (packet id 1, 2, 3)
SPECTRUM_PACKETS = {1: (0, 350), 2: (350, 350), 3: (700, 324)}

STATUS_TEXTS = [
    'empty', 'Not initialized', 'Switch voltages', 'Wait for voltages to settle', 'Ramp SEM voltage',
    'Wait for SEM voltage to settle', 'Switch filament', 'Wait for filament to settle', 'Initialize Emission',
    'Regulate Emission', 'Shutdown'
]
ERROR_TEXTS = [
    'unknown', 'Normal', 'Sem Error', 'HV Error', 'Filament Error', 'Emission Error', 'Regulation Error',
    'Pirani Error', 'Pirani over pressure', 'Pirani not ready'
]


def hashToInt32(text: str) -> int:
    """Hash of the device config (4 characters) as the device reports it (mcHashDevice)"""

    if len(text) != 4:
        raise ValueError(f'The hash needs 4 characters: {text}')
    return struct.unpack('>i', bytes(ord(character) & 0x7F for character in text))[0]


def toHardwareValue(value: float, config: dict) -> int:
    """Display value -> integer of the device (same rounding as dis.exe: truncation for linear, rounding for log)"""

    factor = config.get('factor', 1) or 1
    offset = config.get('offset', 0) or 0
    if config.get('linLog') == 'log':
        return int(round((np.log10(value) - offset) / factor))
    return int(value * factor + offset) & 0x7FFFFFFF


def toDisplayValue(value: int, config: dict) -> float:
    """Integer of the device -> display value"""

    factor = config.get('factor', 1) or 1
    offset = config.get('offset', 0) or 0
    if config.get('linLog') == 'log':
        return float(10 ** (factor * value + offset))
    return (value - offset) / factor


@dataclass
class ARISConfig:
    """
    Device config of the manufacturer (read only)

    :param path: devcfg/ARIS_<serial>.json
    """

    path: Path
    data: dict = field(default_factory=dict)

    def __post_init__(self):
        self.path = Path(self.path)
        self.data = json.loads(self.path.read_text(encoding='utf-8'))

    @property
    def folder(self) -> Path:
        return self.path.parent

    @property
    def device(self) -> dict:
        return self.data['device']

    @property
    def ip(self) -> str:
        return self.device['ip']

    @property
    def port(self) -> int:
        return int(self.device['remotePort'])

    @property
    def local_port(self) -> int:
        return int(self.device['localPort'])

    @property
    def name(self) -> str:
        return self.data.get('id', self.device.get('id', 'ARIS'))

    @property
    def hash(self) -> int:
        return hashToInt32(self.device['mcHash'])

    def deviceParameters(self, *kinds: str) -> list[dict]:
        """Device parameters (mcId, kind, name, factor, ...) of the given kinds in the order of the file"""
        return [parameter for parameter in self.device['params'] if not kinds or parameter['kind'] in kinds]

    def sessionParameter(self, name: str) -> dict:
        """Parameter of the web page (default value, options, preset values of a selection)"""
        return next((parameter for parameter in self.data.get('parameters', []) if parameter['name'] == name), {})

    def defaults(self) -> dict:
        """Default values of all session parameters"""
        return {
            parameter['name']: parameter['defaultValue']
            for parameter in self.data.get('parameters', []) if 'defaultValue' in parameter
        }

    def rangeModes(self) -> list[str]:
        return list(self.sessionParameter('rangeMode').get('options', []))

    def rangeValues(self, range_mode: str) -> dict:
        """Values that the pressure range sets (emission targets, pressure map, ...)"""
        return dict(self.sessionParameter('rangeMode').get('setValues', {}).get(range_mode, {}))

    def massCalibration(self) -> tuple[float, float, float, str]:
        """(a, b, c, formula) of the mass axis"""

        defaults = self.defaults()
        formula = defaults.get('windowFnSelect', 'a*(t-b)^2 + c')
        values = {**defaults, **self.sessionParameter('windowFnSelect').get('setValues', {}).get(formula, {})}
        return float(values['windowA']), float(values['windowB']), float(values['windowC']), formula

    def initValues(self, range_mode: str) -> dict:
        """Display values of the init parameters (defaults of the session, overwritten by the pressure range)"""

        values = {**self.defaults(), **self.rangeValues(range_mode)}
        return {parameter['name']: float(values.get(parameter['name'], parameter.get('defaultValue', 0) or 0))
                for parameter in self.deviceParameters('hwInit', 'hwPid')}

    def initHardwareValues(self, range_mode: str) -> dict:
        """Integers of the INIT command in the order of the device config"""

        values = self.initValues(range_mode)
        return {parameter['name']: toHardwareValue(values[parameter['name']], parameter)
                for parameter in self.deviceParameters('hwInit', 'hwPid')}

    def pressureMap(self, range_mode: str) -> np.ndarray:
        """(count rate, pressure) of the pressure range, sorted by the count rate"""

        name = self.rangeValues(range_mode).get('pressureMap')
        if not name:
            return np.zeros((0, 2))
        rows = []
        for line in (self.folder / name).read_text(encoding='utf-8').splitlines():
            parts = line.split(',')
            try:
                rows.append((float(parts[0]), float(parts[1])))
            except (ValueError, IndexError):
                continue
        return np.array(sorted(rows)) if rows else np.zeros((0, 2))

    def species(self) -> dict[int, str]:
        """Mass -> species names (species.csv)"""

        name = self.data.get('species', 'species.csv')
        path = self.folder / Path(name).name
        result = {}
        if path.exists():
            for line in path.read_text(encoding='utf-8').splitlines()[1:]:
                parts = [part.strip() for part in line.split(',')]
                if parts and parts[0].isdigit():
                    result[int(parts[0])] = ', '.join(parts[1:])
        return result


def pressureFromCountRate(count_rate: float, pressure_map: np.ndarray) -> float:
    """Total pressure (N2 equivalent) from the count rate: linear interpolation in the pressure map like dis.exe"""

    if not len(pressure_map):
        return 0.
    count_rates, pressures = pressure_map[:, 0], pressure_map[:, 1]
    index = int(np.searchsorted(count_rates, count_rate, side='left'))
    if index >= len(count_rates):
        return float(pressures[-1])
    rate_a, pressure_a = (count_rates[index - 1], pressures[index - 1]) if index > 0 else (0., 0.)
    rate_b, pressure_b = count_rates[index], pressures[index]
    return float(pressure_a + (pressure_b - pressure_a) * (count_rate - rate_a) / (rate_b - rate_a))


class ARISConnection:
    """
    UDP connection to the ARIS. Not blocking: send the requests (update(), commands) and call poll() regularly, it reads
    all received packets and updates the values.

    :param config: device config of the manufacturer
    :param timeout: time without any reply after which the device counts as disconnected in s
    """

    def __init__(self, config: ARISConfig, timeout: float = 5.):
        self.config = config
        self.timeout = timeout
        self.address = (config.ip, config.port)
        self.socket: socket.socket | None = None

        self.read_parameters = {parameter['mcId']: parameter for parameter in config.deviceParameters('hwRd')}
        self.values: dict[str, float] = {}
        self.raw_values: dict[str, int] = {}
        self.firmware = (0, 0, 0, 0)
        self.spectrum = np.zeros(SPECTRUM_SIZE, dtype=np.int64)
        self._spectrum_parts = np.zeros(SPECTRUM_SIZE, dtype=np.int64)
        self.spectrum_info: dict[str, int] = {}
        self.spectrum_time = 0.
        self.last_reply = 0.
        self.running = False
        self.shutdown_sent = False
        self.replies: list[int] = []

    # connection
    def open(self) -> 'ARISConnection':
        """Binds the local port (fails if dis.exe runs, it uses the same port)"""

        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.bind(('', self.config.local_port))
        except OSError as error:
            sock.close()
            raise ConnectionError(
                f'Local UDP port {self.config.local_port} is in use ({error}). Close dis.exe (the manufacturer\'s server '
                f'uses the same port), only one program can talk to the ARIS.'
            ) from error
        sock.setblocking(False)
        self.socket = sock
        return self

    def close(self):
        if self.socket is not None:
            self.socket.close()
            self.socket = None

    def __enter__(self):
        return self.open()

    def __exit__(self, *args):
        self.close()

    def send(self, data: bytes):
        if self.socket is None:
            raise ConnectionError('ARIS connection not open')
        self.socket.sendto(data, self.address)

    # state
    @property
    def connected(self) -> bool:
        """A reply came within the timeout"""
        return self.last_reply > 0 and time() - self.last_reply < self.timeout

    @property
    def status(self) -> int:
        return int(self.raw_values.get('status', 0))

    @property
    def status_text(self) -> str:
        return STATUS_TEXTS[self.status] if 0 <= self.status < len(STATUS_TEXTS) else f'status {self.status}'

    @property
    def error(self) -> int:
        return int(self.raw_values.get('error', 0))

    @property
    def error_text(self) -> str:
        return ERROR_TEXTS[self.error] if 0 <= self.error < len(ERROR_TEXTS) else f'error {self.error}'

    @property
    def state(self) -> str:
        """'disconnected', 'hash mismatch', 'not initialized', 'online' (initialized or initializing), 'unknown' like dis.exe"""

        if not self.connected:
            return 'disconnected'
        if 'mcHashDevice' in self.raw_values and self.raw_values['mcHashDevice'] != self.config.hash:
            return 'hash mismatch'
        if self.status == 0:
            return 'unknown'
        if self.status == 1:
            return 'not initialized'
        return 'online'

    @property
    def online(self) -> bool:
        return self.state == 'online'

    # requests
    def update(self):
        """Requests the values, and the spectrum if a measurement runs (dis.exe does this every 0.5 s)"""

        self.send(bytes([CMD_GET_PARA]))
        if self.online and self.running:
            self.send(bytes([CMD_GET_SPECTRUM]))

    def requestSpectrum(self):
        self.send(bytes([CMD_GET_SPECTRUM]))

    # commands (only accepted by the device in the right state; the checks are the ones of dis.exe)
    def start(self, mode: int = 0, roi_min: int = 0, roi_max: int = 0, preset: int = 0, double_correction: bool = True):
        """Starts counting (dis.exe always sends mode 0, roi 0/0, preset 0, double hit correction on)"""

        if not self.online:
            raise RuntimeError(f'ARIS not initialized ({self.state})')
        self.send(struct.pack('>BBhhiB', CMD_START, mode, roi_min, roi_max, preset, 1 if double_correction else 0))

    def stop(self):
        if self.online:
            self.send(bytes([CMD_STOP]))

    def clear(self):
        if self.online:
            self.send(bytes([CMD_CLEAR]))
            self.spectrum[:] = 0

    def init(self, range_mode: str) -> dict:
        """
        Initializes the ARIS: the firmware switches on the voltages (drift tube, extraction, SEM up to uSemTarget) and
        the filament and regulates the emission current of the pressure range. Returns the sent values.
        """

        if self.state not in ('not initialized', 'online'):
            raise RuntimeError(f'ARIS cannot be initialized ({self.state})')
        values = self.config.initHardwareValues(range_mode)
        self.send(struct.pack(f'>B{len(values)}i', CMD_INIT, *values.values()))
        self.shutdown_sent = False
        return values

    def changeEmission(self, range_mode: str) -> tuple[int, int, int, int]:
        """New emission targets of the pressure range while initialized (dis.exe sends this when the range changes)"""

        values = self.config.initHardwareValues(range_mode)
        arguments = (values['ieTarget'], values['ieMin'], values['ieMax'], values['uSemTarget'])
        if self.online:
            self.send(struct.pack('>B4i', CMD_CHANGE_EMISSION, *arguments))
        return arguments

    def shutdown(self):
        """Stops and shuts down (voltages and filament off, needed before the power supply is unplugged)"""

        self.send(bytes([CMD_STOP]))
        self.send(bytes([CMD_SHUTDOWN]))
        self.shutdown_sent = True

    # replies
    def poll(self) -> list[int]:
        """Reads all received packets, returns the commands that were answered"""

        answered = []
        if self.socket is None:
            return answered
        while True:
            try:
                data, _ = self.socket.recvfrom(8192)
            except BlockingIOError:
                break
            except ConnectionResetError:
                # Windows: ICMP port unreachable of an earlier send
                continue
            command = self.handlePacket(data)
            if command is not None:
                answered.append(command)
        self.replies = answered
        return answered

    def handlePacket(self, data: bytes) -> int | None:
        """Parses a reply, returns its command or None"""

        if len(data) < 2 or data[0] != REPLY_ID:
            return None
        command = data[1]
        self.last_reply = time()
        if command == CMD_GET_PARA:
            self.firmware = tuple(data[2:6])
            count = data[6]
            position = 7
            for _ in range(count):
                if position + 5 > len(data):
                    break
                parameter_id = data[position]
                value = struct.unpack_from('>i', data, position + 1)[0]
                position += 5
                parameter = self.read_parameters.get(parameter_id)
                if parameter is not None:
                    self.raw_values[parameter['name']] = value
                    self.values[parameter['name']] = toDisplayValue(value, parameter)
        elif command == CMD_GET_SPECTRUM:
            packet = data[2]
            offset, size = SPECTRUM_PACKETS.get(packet, (None, None))
            if offset is None or len(data) < 3 + 4 * size:
                return None
            self._spectrum_parts[offset:offset + size] = struct.unpack_from(f'>{size}i', data, 3)
            if packet == 3 and len(data) >= 3 + 4 * size + 16:
                roi, events, double_events, running_state = struct.unpack_from('>4i', data, 3 + 4 * size)
                self.spectrum_info = {
                    'roi': roi, 'numberOfEvents': events, 'numberOfDoubleEvents': double_events, 'runningState': running_state
                }
                self.spectrum = self._spectrum_parts.copy()
                self.spectrum_time = time()
                # the device reports whether it counts (also after a start by another program before this one)
                self.running = bool(running_state)
        elif command == CMD_START:
            self.running = True
        elif command == CMD_STOP:
            self.running = False
        elif command == CMD_CLEAR:
            self.spectrum[:] = 0
            self._spectrum_parts[:] = 0
        elif command == CMD_SHUTDOWN:
            self.running = False
        return command


class ARISSession:
    """
    Measurement logic of dis.exe on top of the connection: call tick() every update interval (0.5 s).

    :param connection: open connection
    :param range_mode: pressure range ('High pressure', 'Medium pressure', 'Low pressure')
    """

    def __init__(self, connection: ARISConnection, range_mode: str | None = None):
        self.connection = connection
        self.config = connection.config
        defaults = self.config.defaults()
        self.range_mode = range_mode or defaults.get('rangeMode', 'Medium pressure')
        self.mode = 'single'
        self.duration = float(defaults.get('measurementDuration', 20))
        self.spectrum_window = float(defaults.get('slidingWindowSizeSpectrum', 10))
        self.pressure_window = float(defaults.get('slidingWindowSizePressure', 10))
        self.update_interval = float(self.config.data.get('updateInterval', 500)) / 1000

        a, b, c, formula = self.config.massCalibration()
        channels = np.arange(SPECTRUM_SIZE, dtype=float)
        if formula == 'a*t^2 + b*t + c':
            self.masses = a * channels ** 2 + b * channels + c
            self.mass_per_channel = a * channels / 2 + b
        else:
            self.masses = a * (channels - b) ** 2 + c
            self.mass_per_channel = a * (channels - b) * 2
        self.masses = np.clip(self.masses, 0, 2048)
        self.species = self.config.species()
        self.pressure_map = self.config.pressureMap(self.range_mode)

        self.measuring = False
        self.started_at = 0.
        self.elapsed = 0.
        self.last_tick = 0.
        self.last_valids: int | None = None
        self.valids_since_start = 0
        self.recorded_time = 0.
        self.deltas: list[np.ndarray] = []
        self.valid_deltas: list[int] = []
        self.pressures: list[float] = []
        self.last_spectrum = np.zeros(SPECTRUM_SIZE)
        self.count_rate = 0.
        self.total_count_rate = 0.
        self.pressure = 0.
        self.average_pressure = 0.
        self.messages: list[tuple[float, str]] = []
        self.last_error = 1

    def message(self, text: str):
        self.messages.append((time(), text))

    def setRange(self, range_mode: str):
        """Changes the pressure range (pressure map; new emission targets if initialized)"""

        self.range_mode = range_mode
        self.pressure_map = self.config.pressureMap(range_mode)
        if self.connection.online:
            self.connection.changeEmission(range_mode)
            self.message(f'Emission changed for {range_mode}')

    def init(self):
        values = self.connection.init(self.range_mode)
        self.message(f'Init sent ({self.range_mode}): {values}')

    def shutdown(self):
        self.stop()
        self.connection.shutdown()
        self.message('Shutdown sent')

    def start(self):
        self.connection.clear()
        self.connection.start()
        self.measuring = True
        self.started_at = time()
        self.elapsed = 0.
        self.valids_since_start = 0
        self.recorded_time = 0.
        self.deltas.clear()
        self.valid_deltas.clear()
        self.pressures.clear()
        self.last_spectrum = np.zeros(SPECTRUM_SIZE)
        self.message(f'Measurement started ({self.mode})')

    def stop(self):
        if self.measuring:
            self.connection.stop()
            self.measuring = False
            self.message('Measurement finished')

    def clear(self):
        self.connection.clear()
        self.deltas.clear()
        self.valid_deltas.clear()
        self.last_spectrum = np.zeros(SPECTRUM_SIZE)

    def tick(self):
        """One update: request values/spectrum, count rate, pressure, averages, automatic stop"""

        now = time()
        dt = now - self.last_tick if self.last_tick else 0.
        self.last_tick = now
        connection = self.connection
        connection.poll()
        connection.update()

        valids = connection.raw_values.get('totalValids')
        valids_delta = 0
        if valids is not None:
            if self.last_valids is not None:
                valids_delta = max(0, valids - self.last_valids)
            self.last_valids = valids
        self.count_rate = valids_delta / dt if dt > 0 else 0.

        if self.measuring:
            self.elapsed = now - self.started_at
            self.recorded_time += dt
            self.valids_since_start += valids_delta
            spectrum = connection.spectrum.astype(float)
            delta = spectrum - self.last_spectrum
            self.last_spectrum = spectrum
            window = max(1, int(np.ceil(self.spectrum_window / self.update_interval)))
            if delta.sum() >= 0:
                self.deltas.append(delta)
                self.valid_deltas.append(valids_delta)
                del self.deltas[:-window], self.valid_deltas[:-window]
            if self.mode in ('single', 'raw') and self.duration > 0 and self.elapsed >= self.duration:
                self.stop()

        self.total_count_rate = self.valids_since_start / self.recorded_time if self.recorded_time > 0 else 0.
        self.pressure = pressureFromCountRate(self.count_rate, self.pressure_map)
        if self.measuring:
            self.pressures.append(self.pressure)
            del self.pressures[:-max(1, int(np.ceil(self.pressure_window / self.update_interval)))]
        self.average_pressure = float(np.mean(self.pressures)) if self.pressures else 0.

        if connection.error > 1 and connection.error != self.last_error:
            self.message(f'ERROR: {connection.error_text}')
        self.last_error = connection.error

    # results
    def spectrumCounts(self) -> np.ndarray:
        """Counts per channel: summed since the start, continuous: averaged over the spectrum window"""

        if self.mode == 'continuous':
            return np.mean(self.deltas, axis=0) if self.deltas else np.zeros(SPECTRUM_SIZE)
        return self.connection.spectrum.astype(float)

    def validCounts(self) -> float:
        if self.mode == 'continuous':
            return float(np.mean(self.valid_deltas)) if self.valid_deltas else 0.
        if self.valids_since_start <= 0:
            # spectrum held by the device from an earlier measurement: its counts (without the double hits)
            return float(self.connection.spectrum.sum())
        return float(self.valids_since_start)

    def relativeSpectrum(self) -> np.ndarray:
        """Probability density per mass unit (dis.exe: mappedRelative)"""

        valids = self.validCounts()
        if valids <= 0:
            return np.zeros(SPECTRUM_SIZE)
        with np.errstate(divide='ignore', invalid='ignore'):
            relative = self.spectrumCounts() / valids / self.mass_per_channel
        return np.nan_to_num(relative, nan=0., posinf=0., neginf=0.)

    def partialPressure(self, mass: float, width: float = 0.5) -> float:
        """Share of the counts within mass ± width times the total pressure (N2 equivalent, rough)"""

        counts = self.spectrumCounts()
        total = counts.sum()
        if total <= 0:
            return 0.
        inside = (self.masses >= mass - width) & (self.masses < mass + width)
        pressure = self.average_pressure if self.mode == 'continuous' else pressureFromCountRate(self.total_count_rate, self.pressure_map)
        return float(counts[inside].sum() / total * pressure)

    def saveData(self, folder: Path, prefix: str = 'ARIS_', comment: str = '') -> Path:
        """Saves the spectrum (channel, mass, counts, relative) and the state as JSON"""

        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        from datetime import datetime
        path = folder / f'{prefix}{datetime.now():%Y-%m-%dT%H-%M-%S}.json'
        path.write_text(json.dumps({
            'device': self.config.name,
            'firmware': '.'.join(map(str, self.connection.firmware)),
            'time': datetime.now().isoformat(timespec='seconds'),
            'comment': comment,
            'rangeMode': self.range_mode,
            'mode': self.mode,
            'duration_s': self.elapsed,
            'totalCountRate': self.total_count_rate,
            'pressure_mbar': self.average_pressure if self.mode == 'continuous' else pressureFromCountRate(self.total_count_rate, self.pressure_map),
            'values': self.connection.values,
            'masses': self.masses.tolist(),
            'counts': self.spectrumCounts().tolist(),
            'relative': self.relativeSpectrum().tolist(),
        }, indent=1), encoding='utf-8')
        self.message(f'Saved {path}')
        return path


def selfTest():
    """Offline checks (no device): hash, init values like dis.exe sent them, packet parsing"""

    config = ARISConfig(ARIS_FOLDER / 'devcfg' / 'ARIS_3-C-01-3.json')
    assert config.hash == 1381058898, config.hash
    # logged by dis.exe on 2026-11-18 09:39 (Medium pressure)
    expected = {'u0': 411, 'ua': 0, 'tSettle': 60, 'uSemTarget': 3425, 'uSemStep': 411, 'ihInitial': 1667, 'ieStart': 76,
                'ihMaxEmissionStart': 3000, 'ihStepEmission': 333, 'ieTarget': 384, 'ieMin': 307, 'ieMax': 461, 'maxRegulationTime': 60}
    values = config.initHardwareValues('Medium pressure')
    assert values == expected and list(values) == list(expected), values
    print('init (Medium pressure):', values)
    print('init (Low pressure):', config.initHardwareValues('Low pressure'))

    connection = ARISConnection(config)
    packet = bytes([REPLY_ID, CMD_GET_PARA, 2, 7, 0, 163, 3]) + struct.pack('>BiBiBi', 118, 9, 119, 1, 109, 1539)
    connection.handlePacket(packet)
    assert connection.status_text == 'Regulate Emission' and connection.error_text == 'Normal'
    assert abs(connection.values['emissionCurrentMonitor'] - 1539 / 7.6986) < 1E-9
    counts = np.arange(SPECTRUM_SIZE)
    for packet_id, (offset, size) in SPECTRUM_PACKETS.items():
        data = bytes([REPLY_ID, CMD_GET_SPECTRUM, packet_id]) + struct.pack(f'>{size}i', *counts[offset:offset + size])
        if packet_id == 3:
            data += struct.pack('>4i', 0, 123, 4, 1)
        connection.handlePacket(data)
    assert (connection.spectrum == counts).all() and connection.spectrum_info['numberOfEvents'] == 123
    assert abs(pressureFromCountRate(1000, config.pressureMap('Low pressure'))) > 0
    print('masses: channel 0 ->', round(ARISSession(connection).masses[0], 3), ', channel 1023 ->', round(ARISSession(connection).masses[-1], 1))
    print('ARIS self test passed')


if __name__ == '__main__':
    selfTest()
