"""
Camera soak test: live images of the camera for days, outside of the GUI, to find out why the camera stops sending
images (stalls seen after many hours of live image) and which recovery works.

Run (the camera must not be connected in the GUI):
    venv\\Scripts\\python.exe -m Utility.CameraSoak [--interval 0.03] [--folder Log/camera_soak]

- uses the same CameraConnection as the GUI (Connection/Camera.py) and grabs an image every <interval> s like the live
  image of the camera panel (default 30 ms, DefaultParams.camera_live_interval)
- window: image, running time, frames, fps, age of the last image, stalls and recoveries, events
- a stall (no image) is recovered step by step: restart of the acquisition, reconnect, reconnect after a pause; every
  step and the camera state (temperature, supply voltage, link, stream counters) are logged
- files in the folder: soak.log (log), events.jsonl (one JSON per event), stats.csv (camera state every minute),
  status.json (written every 2 s, heartbeat for an external watcher), stall_<n>.flag (created at every stall),
  tracebacks.txt (stacks of all threads if the window or the camera thread hangs)
"""

import argparse
import csv
import faulthandler
import json
import logging
import os
import sys
import threading
import traceback
from datetime import datetime, timedelta
from pathlib import Path
from time import monotonic, sleep, time

import numpy as np

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QImage, QPixmap, QFont
from PyQt6.QtWidgets import QApplication, QWidget, QLabel, QVBoxLayout, QHBoxLayout, QGridLayout, QPlainTextEdit

from Config.GlobalConf import GlobalConf, DefaultParams
from Connection.Camera import CameraConnection, listCameras


def formatDuration(seconds: float) -> str:
    """e.g. 1 d 02:03:04"""

    seconds = int(max(seconds, 0))
    days, rest = divmod(seconds, 86400)
    hours, rest = divmod(rest, 3600)
    minutes, seconds = divmod(rest, 60)
    text = f'{hours:02d}:{minutes:02d}:{seconds:02d}'
    return f'{days} d {text}' if days else text


class Soak:
    """
    Grabs images in a thread, detects stalls, recovers and logs everything

    :param folder: output folder
    :param interval: time between two image requests in s
    :param camera_id: camera (empty: the first one)
    """

    # failed images in a row -> recovery step
    restart_after = 3
    reconnect_after = 6
    pause_reconnect_after = 10
    # afterwards: reconnect every <retry_interval> s
    retry_interval = 30
    stats_interval = 60
    # a single call of the camera thread that takes longer is a hang (grabImage has a timeout of ~2 s)
    stuck_after = 30

    def __init__(self, folder: Path, interval: float, camera_id: str = ''):
        self.folder = folder
        self.folder.mkdir(parents=True, exist_ok=True)
        self.interval = interval
        self.camera_id = camera_id

        self.lock = threading.Lock()
        self.running = True
        self.camera: CameraConnection | None = None
        self.started = time()
        self.frames = 0
        self.frame_times: list[float] = []
        self.last_image_time: float | None = None
        self.latest_image: np.ndarray | None = None
        self.failed_in_row = 0
        self.stalls = 0
        self.recoveries: dict[str, int] = {}
        self.stall_started: float | None = None
        self.stall_steps: list[str] = []
        self.last_stall: dict | None = None
        self.state = 'starting'
        self.call_name = ''
        self.call_started: float | None = None
        self.next_retry = 0.
        self.last_stats = 0.
        self.stuck_reported = False
        self.events: list[str] = []
        self.last_camera_state: dict = {}
        self.firstError = ''
        self.firstErrorTrace = ''
        self.firstErrorState: dict = {}

        self.logger = GlobalConf.logger
        self.logger.setLevel(logging.DEBUG)
        handler = logging.FileHandler(self.folder / 'soak.log', encoding='utf-8')
        handler.setFormatter(logging.Formatter('%(asctime)s - %(levelname)-8s - %(message)s (%(filename)s:%(lineno)d)'))
        self.logger.addHandler(handler)
        console = logging.StreamHandler()
        console.setLevel(logging.INFO)
        console.setFormatter(handler.formatter)
        self.logger.addHandler(console)

        self.stats_file = self.folder / 'stats.csv'
        self.stats_columns = [
            'time', 'uptime_s', 'frames', 'fps', 'failed_in_row', 'stalls', 'temperature_C', 'supply_V', 'supply_A',
            'link_speed', 'link_throughput', 'device_uptime_s', 'exposure_us', 'resulting_fps', 'delivered', 'dropped', 'lost',
            'incomplete', 'started', 'input_buffers', 'output_buffers', 'announced', 'process_mb', 'threads'
        ]
        if not self.stats_file.exists():
            with open(self.stats_file, 'w', newline='', encoding='utf-8') as file:
                csv.writer(file).writerow(self.stats_columns)

        self.thread = threading.Thread(target=self.run, name='camera', daemon=True)

    # ------------------------------------------------------------------ logging
    def event(self, kind: str, message: str, **data):
        """Logs an event (events.jsonl, soak.log, window)"""

        entry = {'time': datetime.now().isoformat(timespec='seconds'), 'uptime_s': round(time() - self.started), 'event': kind, 'message': message, **data}
        with open(self.folder / 'events.jsonl', 'a', encoding='utf-8') as file:
            file.write(json.dumps(entry, default=str) + '\n')
        self.logger.info(f'{kind}: {message} {data if data else ""}')
        with self.lock:
            self.events.append(f'{entry["time"][5:].replace("T", " ")}  {kind}: {message}')
            self.events = self.events[-200:]

    # ------------------------------------------------------------------ camera state
    def cameraState(self) -> dict:
        """Temperature, supply, link and stream counters of the camera (what can be read, only in the camera thread)"""

        state = {}
        camera = self.camera
        acquirer = getattr(camera, '_acquirer', None) if camera is not None else None
        if acquirer is None:
            return state
        for key, node_map_getter, name in [
            ('temperature_C', lambda: acquirer.remote_device.node_map, 'DeviceTemperature'),
            ('supply_V', lambda: acquirer.remote_device.node_map, 'PowerSupplyVoltage'),
            ('supply_A', lambda: acquirer.remote_device.node_map, 'PowerSupplyCurrent'),
            ('link_speed', lambda: acquirer.remote_device.node_map, 'DeviceLinkSpeed'),
            ('link_throughput', lambda: acquirer.remote_device.node_map, 'DeviceLinkCurrentThroughput'),
            ('device_uptime_s', lambda: acquirer.remote_device.node_map, 'DeviceUptime'),
            ('exposure_us', lambda: acquirer.remote_device.node_map, 'ExposureTime'),
            ('resulting_fps', lambda: acquirer.remote_device.node_map, 'AcquisitionResultingFrameRate'),
            ('delivered', lambda: acquirer.data_streams[0].node_map, 'StreamDeliveredFrameCount'),
            ('dropped', lambda: acquirer.data_streams[0].node_map, 'StreamDroppedFrameCount'),
            ('lost', lambda: acquirer.data_streams[0].node_map, 'StreamLostFrameCount'),
            ('incomplete', lambda: acquirer.data_streams[0].node_map, 'StreamIncompleteFrameCount'),
            ('started', lambda: acquirer.data_streams[0].node_map, 'StreamStartedFrameCount'),
            ('input_buffers', lambda: acquirer.data_streams[0].node_map, 'StreamInputBufferCount'),
            ('output_buffers', lambda: acquirer.data_streams[0].node_map, 'StreamOutputBufferCount'),
            ('announced', lambda: acquirer.data_streams[0].node_map, 'StreamAnnouncedBufferCount'),
            ('is_grabbing', lambda: acquirer.data_streams[0].node_map, 'StreamIsGrabbing'),
        ]:
            try:
                value = getattr(node_map_getter(), name).value
                state[key] = round(value, 3) if isinstance(value, float) else value
            except Exception as error:
                state[key] = f'error: {type(error).__name__}'
        try:
            state['device_speed'] = acquirer.device.node_map.DeviceCurrentSpeed.value
        except Exception as error:
            state['device_speed'] = f'error: {type(error).__name__}'
        return state

    def processState(self) -> dict:
        """Memory and threads of this process"""

        state = {'threads': threading.active_count()}
        try:
            import ctypes
            from ctypes import wintypes

            class Counters(ctypes.Structure):
                _fields_ = [('cb', wintypes.DWORD), ('PageFaultCount', wintypes.DWORD), ('PeakWorkingSetSize', ctypes.c_size_t),
                            ('WorkingSetSize', ctypes.c_size_t), ('QuotaPeakPagedPoolUsage', ctypes.c_size_t),
                            ('QuotaPagedPoolUsage', ctypes.c_size_t), ('QuotaPeakNonPagedPoolUsage', ctypes.c_size_t),
                            ('QuotaNonPagedPoolUsage', ctypes.c_size_t), ('PagefileUsage', ctypes.c_size_t),
                            ('PeakPagefileUsage', ctypes.c_size_t)]
            counters = Counters()
            counters.cb = ctypes.sizeof(Counters)
            ctypes.windll.psapi.GetProcessMemoryInfo(ctypes.windll.kernel32.GetCurrentProcess(), ctypes.byref(counters), counters.cb)
            # PagefileUsage = private bytes (memory leaks show up here)
            state['process_mb'] = round(counters.PagefileUsage / 1e6, 1)
        except Exception:
            pass
        return state

    def writeStats(self):
        """One row of stats.csv"""

        state = {**self.cameraState(), **self.processState()}
        row = {
            'time': datetime.now().isoformat(timespec='seconds'), 'uptime_s': round(time() - self.started), 'frames': self.frames,
            'fps': round(self.fps(), 2), 'failed_in_row': self.failed_in_row, 'stalls': self.stalls, **state
        }
        with open(self.stats_file, 'a', newline='', encoding='utf-8') as file:
            csv.writer(file).writerow([row.get(column, '') for column in self.stats_columns])
        with self.lock:
            self.last_camera_state = state

    def fps(self) -> float:
        times = self.frame_times
        if len(times) < 2 or times[-1] - times[0] <= 0:
            return 0.
        return (len(times) - 1) / (times[-1] - times[0])

    # ------------------------------------------------------------------ camera thread
    def call(self, name: str, function, *args):
        """Calls a camera function and remembers what runs (for the hang detection)"""

        self.call_name = name
        self.call_started = monotonic()
        try:
            return function(*args)
        finally:
            self.call_started = None
            if self.stuck_reported:
                self.event('unstuck', f'{name} returned after it hung')
                self.stuck_reported = False

    def connect(self) -> bool:
        """Opens the camera, True if successful"""

        try:
            camera_id = self.camera_id or listCameras()[0][0]
            camera = CameraConnection(camera_id)
            self.call('open', camera.open)
            self.camera = camera
            self.event('connected', f'{self.call("identification", camera.identification)}', state=self.cameraState())
            return True
        except Exception as error:
            self.event('connect_failed', f'{type(error).__name__}: {error}')
            self.camera = None
            return False

    def disconnect(self):
        """Closes the camera (errors are only logged)"""

        camera, self.camera = self.camera, None
        if camera is None:
            return
        try:
            self.call('close', camera.close)
        except Exception as error:
            self.event('close_failed', f'{type(error).__name__}: {error}')

    def run(self):
        """Camera thread"""

        self.event(
            'soak_started', f'interval {self.interval} s, buffers {CameraConnection.num_buffers}, frame rate limit {CameraConnection.frame_rate_limit}, folder {self.folder}',
            pid=os.getpid(), buffers=CameraConnection.num_buffers, frame_rate_limit=CameraConnection.frame_rate_limit
        )
        while self.running and not self.connect():
            self.state = 'no camera, retrying'
            sleep(self.retry_interval)

        while self.running:
            cycle_start = monotonic()
            try:
                if self.camera is None:
                    raise ConnectionError('not connected')
                image = self.call('grabImage', self.camera.grabImage)
                self.imageReceived(image)
            except Exception as error:
                self.imageFailed(error)

            if monotonic() - self.last_stats >= self.stats_interval and self.camera is not None:
                self.last_stats = monotonic()
                try:
                    self.call('stats', self.writeStats)
                except Exception as error:
                    self.logger.warning(f'stats failed: {error}')

            rest = self.interval - (monotonic() - cycle_start)
            if rest > 0:
                sleep(rest)

        self.disconnect()
        self.event('soak_stopped', f'{self.frames} frames, {self.stalls} stalls')

    def imageReceived(self, image: np.ndarray):
        """New image: counters, end of a stall"""

        now = time()
        with self.lock:
            self.frames += 1
            self.last_image_time = now
            self.latest_image = image
            self.frame_times = [t for t in self.frame_times if now - t < 5] + [now]
        if self.stall_started is not None:
            duration = now - self.stall_started
            method = self.stall_steps[-1] if self.stall_steps else 'by itself'
            self.recoveries[method] = self.recoveries.get(method, 0) + 1
            self.event('recovered', f'images again after {duration:.1f} s, {self.failed_in_row} failed images, recovered {method}',
                       duration_s=round(duration, 1), failed=self.failed_in_row, steps=self.stall_steps, method=method, state=self.cameraState())
            if self.last_stall is not None:
                self.last_stall.update(recovered=datetime.now().isoformat(timespec='seconds'), duration_s=round(duration, 1), method=method)
            self.stall_started = None
            self.stall_steps = []
        self.failed_in_row = 0
        self.state = 'live'

    def imageFailed(self, error: Exception):
        """No image: stall detection and recovery steps"""

        self.failed_in_row += 1
        text = f'{type(error).__name__}: {error}'
        if self.failed_in_row == 1:
            self.logger.warning(f'no image: {text}')
            self.firstError = text
            self.firstErrorTrace = traceback.format_exc()
            self.firstErrorState = self.cameraState()

        if self.failed_in_row == self.restart_after:
            # a stall: logged with the state of the camera, flag for the watcher
            self.stalls += 1
            # the stall started with the last image
            self.stall_started = self.last_image_time or time()
            self.last_stall = {'number': self.stalls, 'started': datetime.fromtimestamp(self.stall_started).isoformat(timespec='seconds'), 'error': self.firstError}
            self.event(
                'stall', f'no image {self.failed_in_row} times in a row ({self.firstError}), after {formatDuration(time() - self.started)} of soak, {self.frames} frames',
                number=self.stalls, error=self.firstError, trace=self.firstErrorTrace, state_first=self.firstErrorState,
                state_now=self.cameraState(), process=self.processState(), last_image=self.last_image_time
            )
            (self.folder / f'stall_{self.stalls}.flag').write_text(json.dumps(self.last_stall), encoding='utf-8')
            self.recoveryStep('restart_acquisition')

        elif self.failed_in_row == self.reconnect_after:
            self.recoveryStep('reconnect')

        elif self.failed_in_row == self.pause_reconnect_after:
            self.recoveryStep('reconnect_after_pause')

        elif self.failed_in_row > self.pause_reconnect_after and monotonic() >= self.next_retry:
            self.recoveryStep('reconnect_retry')

        elif self.failed_in_row > self.restart_after:
            # between the steps: not faster than the grab timeout
            sleep(0.5)

    def recoveryStep(self, step: str):
        """One step of the recovery"""

        self.stall_steps.append(step)
        self.state = f'stalled: {step}'
        self.event('recovery_step', step, failed=self.failed_in_row)
        try:
            if step == 'restart_acquisition':
                if self.camera is not None:
                    self.call('restartAcquisition', self.camera.restartAcquisition)
            else:
                self.disconnect()
                if step != 'reconnect':
                    sleep(5)
                self.connect()
        except Exception as error:
            self.event('recovery_step_failed', f'{step}: {type(error).__name__}: {error}', trace=traceback.format_exc())
        self.next_retry = monotonic() + self.retry_interval

    # ------------------------------------------------------------------ status for the window and the watcher
    def status(self) -> dict:
        """Current state (also written to status.json)"""

        now = time()
        with self.lock:
            age = None if self.last_image_time is None else now - self.last_image_time
            return {
                'time': datetime.now().isoformat(timespec='seconds'),
                'pid': os.getpid(),
                'started': datetime.fromtimestamp(self.started).isoformat(timespec='seconds'),
                'running_s': round(now - self.started),
                'frames': self.frames,
                'fps': round(self.fps(), 2),
                'last_image_age_s': None if age is None else round(age, 2),
                'state': self.state,
                'failed_in_row': self.failed_in_row,
                'stalls': self.stalls,
                'recoveries': dict(self.recoveries),
                'last_stall': self.last_stall,
                'call': self.call_name if self.call_started is not None else '',
                'call_running_s': None if self.call_started is None else round(monotonic() - self.call_started, 1),
            }

    def checkStuck(self):
        """Called by the window: a camera call that does not return is logged once with the stacks of all threads"""

        started = self.call_started
        if started is None or self.stuck_reported or monotonic() - started < self.stuck_after:
            return
        self.stuck_reported = True
        stacks = dumpStacks()
        with open(self.folder / 'tracebacks.txt', 'a', encoding='utf-8') as file:
            file.write(f'\n===== {datetime.now().isoformat(timespec="seconds")} camera thread stuck in {self.call_name} =====\n{stacks}\n')
        self.event('stuck', f'camera call {self.call_name} runs for {monotonic() - started:.0f} s', stacks=stacks)
        (self.folder / f'stuck_{int(time())}.flag').write_text(self.call_name, encoding='utf-8')


def dumpStacks() -> str:
    """Stacks of all Python threads"""

    names = {thread.ident: thread.name for thread in threading.enumerate()}
    text = []
    for ident, frame in sys._current_frames().items():
        text.append(f'--- thread {names.get(ident, ident)}')
        text.extend(line.rstrip() for line in traceback.format_stack(frame))
    return '\n'.join(text)


class SoakWindow(QWidget):
    """Window with the image and the state"""

    def __init__(self, soak: Soak):
        super().__init__()
        self.soak = soak
        self.setWindowTitle(f'Camera soak test (buffers {CameraConnection.num_buffers}, frame rate limit {CameraConnection.frame_rate_limit})')
        self.resize(1100, 800)

        layout = QHBoxLayout(self)
        self.image_label = QLabel('no image yet')
        self.image_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image_label.setMinimumSize(480, 360)
        layout.addWidget(self.image_label, stretch=3)

        side = QVBoxLayout()
        layout.addLayout(side, stretch=2)
        big = QFont()
        big.setPointSize(16)
        big.setBold(True)
        self.label_running = QLabel()
        self.label_running.setFont(big)
        side.addWidget(self.label_running)
        self.label_state = QLabel()
        self.label_state.setFont(big)
        side.addWidget(self.label_state)

        grid = QGridLayout()
        side.addLayout(grid)
        self.values: dict[str, QLabel] = {}
        for row, name in enumerate(['Started', 'Frames', 'fps', 'Last image', 'Stalls', 'Recoveries', 'Last stall', 'Camera', 'Call']):
            grid.addWidget(QLabel(f'{name}:'), row, 0, alignment=Qt.AlignmentFlag.AlignTop)
            label = QLabel('-')
            label.setWordWrap(True)
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            grid.addWidget(label, row, 1)
            self.values[name] = label

        side.addWidget(QLabel('Events:'))
        self.event_text = QPlainTextEdit()
        self.event_text.setReadOnly(True)
        side.addWidget(self.event_text, stretch=1)
        side.addWidget(QLabel(f'Files: {soak.folder}'))

        self.shown_events = 0
        self.timer = QTimer(self)
        self.timer.setInterval(200)
        self.timer.timeout.connect(self.refresh)
        self.timer.start()
        self.status_timer = QTimer(self)
        self.status_timer.setInterval(2000)
        self.status_timer.timeout.connect(self.writeStatus)
        self.status_timer.start()

        # the window itself hangs (e.g. the camera library holds the GIL): faulthandler dumps the stacks of all threads
        self.traceback_file = open(soak.folder / 'tracebacks.txt', 'a', encoding='utf-8')
        self.watchdog = QTimer(self)
        self.watchdog.setInterval(1000)
        self.watchdog.timeout.connect(lambda: faulthandler.dump_traceback_later(20, repeat=False, file=self.traceback_file))
        self.watchdog.start()

    def refresh(self):
        """Shows the state and the newest image"""

        status = self.soak.status()
        self.label_running.setText(f'Running {formatDuration(status["running_s"])}')
        age = status['last_image_age_s']
        ok = age is not None and age < 3
        self.label_state.setText(f'{"LIVE" if ok else "NO IMAGE"} - {status["state"]}')
        self.label_state.setStyleSheet(f'color: {"#2ecc40" if ok else "#ff4136"};')
        self.values['Started'].setText(status['started'].replace('T', ' '))
        self.values['Frames'].setText(f'{status["frames"]:,}')
        self.values['fps'].setText(f'{status["fps"]:.1f}')
        self.values['Last image'].setText('-' if age is None else f'{age:.2f} s ago')
        self.values['Stalls'].setText(str(status['stalls']))
        self.values['Recoveries'].setText(', '.join(f'{k}: {v}' for k, v in status['recoveries'].items()) or '-')
        stall = status['last_stall']
        self.values['Last stall'].setText('-' if not stall else ', '.join(f'{k}: {v}' for k, v in stall.items()))
        state = getattr(self.soak, 'last_camera_state', {})
        if state:
            self.values['Camera'].setText(
                f'{state.get("temperature_C", "?")} °C, {state.get("supply_V", "?")} V, {state.get("supply_A", "?")} A, {state.get("device_speed", "")}, '
                f'dropped {state.get("dropped", "?")}, lost {state.get("lost", "?")}, incomplete {state.get("incomplete", "?")}, {state.get("process_mb", "?")} MB'
            )
        self.values['Call'].setText(f'{status["call"]} {status["call_running_s"]} s' if status['call'] else '-')
        self.soak.checkStuck()

        with self.soak.lock:
            events = self.soak.events[:]
            image = self.soak.latest_image
            self.soak.latest_image = None
        if len(events) != self.shown_events:
            self.event_text.setPlainText('\n'.join(reversed(events)))
            self.shown_events = len(events)

        if image is not None:
            step = max(1, image.shape[1] // 720)
            small = image[::step, ::step]
            if small.dtype != np.uint8:
                small = (small.astype(np.float32) * (255 / max(float(small.max()), 1))).astype(np.uint8)
            small = np.ascontiguousarray(small)
            height, width = small.shape
            qimage = QImage(small.data, width, height, width, QImage.Format.Format_Grayscale8)
            self.image_label.setPixmap(QPixmap.fromImage(qimage).scaled(
                self.image_label.size(), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.FastTransformation))

    def writeStatus(self):
        """status.json: heartbeat for the watcher"""

        path = self.soak.folder / 'status.json'
        temporary = path.with_suffix('.tmp')
        temporary.write_text(json.dumps(self.soak.status(), default=str, indent=1), encoding='utf-8')
        # another process may read the file just now (Windows refuses the replace then): next time
        try:
            os.replace(temporary, path)
        except PermissionError:
            pass

    def closeEvent(self, event):
        self.soak.running = False
        self.soak.thread.join(10)
        faulthandler.cancel_dump_traceback_later()
        super().closeEvent(event)


def main():
    parser = argparse.ArgumentParser(description='Camera soak test')
    parser.add_argument('--interval', type=float, default=DefaultParams.camera_live_interval / 1000, help='time between two images in s')
    parser.add_argument('--folder', default='Log/camera_soak', help='output folder')
    parser.add_argument('--camera', default='', help='camera id (default: the first one)')
    parser.add_argument('--buffers', type=int, default=None, help='number of stream buffers (default: CameraConnection.num_buffers)')
    parser.add_argument('--frame-rate', type=float, default=None, help='frame rate limit of the camera in fps (default: CameraConnection.frame_rate_limit, 0 = no limit)')
    arguments = parser.parse_args()
    if arguments.buffers is not None:
        CameraConnection.num_buffers = arguments.buffers
    if arguments.frame_rate is not None:
        CameraConnection.frame_rate_limit = arguments.frame_rate or None

    app = QApplication(sys.argv)
    soak = Soak(Path(arguments.folder).resolve(), arguments.interval, arguments.camera)

    # PyQt aborts the process on an exception in a slot (without a trace if there is no console): log it instead
    def logException(exception_type, exception, trace):
        soak.event('exception', f'{exception_type.__name__}: {exception}', trace=''.join(traceback.format_exception(exception_type, exception, trace)))

    sys.excepthook = logException
    threading.excepthook = lambda hook: logException(hook.exc_type, hook.exc_value, hook.exc_traceback)
    # crashes in C code (access violation, abort): stacks of all threads
    crash_file = open(soak.folder / 'crash.txt', 'a', encoding='utf-8')
    crash_file.write(f'\n===== started {datetime.now().isoformat(timespec="seconds")} pid {os.getpid()} =====\n')
    crash_file.flush()
    faulthandler.enable(file=crash_file, all_threads=True)
    window = SoakWindow(soak)
    window.show()
    soak.thread.start()
    sys.exit(app.exec())


if __name__ == '__main__':
    main()
