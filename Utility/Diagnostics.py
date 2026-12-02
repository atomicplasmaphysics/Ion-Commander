"""
Diagnostics of stalls and serial echo errors (written to find the cause of the ISEG echo errors in 2026-12: the PC was
busy, mostly by PyCharm running the GUI). Off by default, switched on with DefaultParams.diagnostics (Preferences >
General, after a restart). The hooks are marked with "DIAGNOSTICS" (Connection/USBPorts.py, Windows/Main.py).

- echo errors: time since the command was written and the number of bytes that were already waiting when the read gave
  up (bytes waiting: the device answered in time and this process was too slow; none: the device answered late)
- stalls of the process: a thread sleeps 10 ms in a loop and measures how late it wakes up. A thread can only run with
  the GIL, so a late wake up means that the whole Python process was stalled (e.g. a C call that keeps the GIL). The
  stacks of all threads are logged right after a stall (the thread that caused it is usually still in the same call)
- lags of the GUI thread: a timer of 10 ms in the GUI thread measures how late it is called
- CPU load of the PC and of this process in the last 0.5 - 1 s at a stall (PC at 100 %: overloaded PC; process busy:
  threads fight for the GIL; both low: blocked, e.g. in a driver or by paging)
- garbage collections longer than GC_LIMIT (they keep the GIL and leave no stack behind), shown at a stall
- every <summary_interval> s a summary: stalls, GUI lags and echo errors per second of the 15 s cycle (:00/:15/:30/:45
  is second 0), to see if they come at the same time
"""
import ctypes
import ctypes.wintypes
import gc
import sys
import threading
import traceback
from collections import Counter
from datetime import datetime
from time import monotonic, perf_counter, sleep, time


from Config.GlobalConf import GlobalConf, DefaultParams


# a wake up of the monitor thread later than this is a stall of the process [in s]
STALL_LIMIT = 0.04
# a call of the GUI timer later than this is a lag of the GUI thread [in s]
GUI_LAG_LIMIT = 0.1
# garbage collections longer than this are counted [in s]
GC_LIMIT = 0.02
# stacks of all threads at most every this many seconds (and for every stall longer than STACK_STALL)
STACK_INTERVAL = 30
STACK_STALL = 0.3
# at most one log line for stalls per this many seconds (the others are only counted)
STALL_LOG_INTERVAL = 1
# summary every this many seconds
SUMMARY_INTERVAL = 600
# period that is looked for [in s]
CYCLE = 15


def cpuTimes() -> tuple[float, float, float, float] | None:
    """(time, idle time of all cores, busy time of all cores, time of this process) in s, None if not on Windows"""

    if sys.platform != 'win32':
        return None
    idle, kernel, user = ctypes.wintypes.FILETIME(), ctypes.wintypes.FILETIME(), ctypes.wintypes.FILETIME()
    creation, exit_time, process_kernel, process_user = (ctypes.wintypes.FILETIME() for _ in range(4))
    kernel32 = ctypes.windll.kernel32
    kernel32.GetCurrentProcess.restype = ctypes.wintypes.HANDLE
    kernel32.GetProcessTimes.argtypes = [ctypes.wintypes.HANDLE] + [ctypes.POINTER(ctypes.wintypes.FILETIME)] * 4
    try:
        if not kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
            return None
        if not kernel32.GetProcessTimes(kernel32.GetCurrentProcess(), ctypes.byref(creation), ctypes.byref(exit_time), ctypes.byref(process_kernel), ctypes.byref(process_user)):
            return None
    except (OSError, ctypes.ArgumentError):
        return None

    def seconds(filetime: ctypes.wintypes.FILETIME) -> float:
        return (filetime.dwHighDateTime << 32 | filetime.dwLowDateTime) / 1E7

    # the kernel time of the system includes its idle time
    return monotonic(), seconds(idle), seconds(kernel) + seconds(user) - seconds(idle), seconds(process_kernel) + seconds(process_user)


class Diagnostics:
    """Collects the stalls, GUI lags and echo errors (class attributes: one per process)"""

    lock = threading.Lock()
    stalls: Counter = Counter()
    gui_lags: Counter = Counter()
    echo_errors: Counter = Counter()
    longest_stall = 0.
    last_stall_log = 0.
    last_stack_log = 0.
    last_summary = monotonic()
    running = False
    thread: threading.Thread | None = None
    gui_timer = None
    gui_last = 0.
    gc_start = 0.
    # last CPU sample of <cpuTimes>
    cpu_sample: tuple[float, float, float, float] | None = None
    # start (monotonic) and generation of the last garbage collection (the stall can be noticed before its end)
    gc_start_monotonic = 0.
    gc_generation = -1
    gc_pauses: Counter = Counter()
    longest_gc = 0.
    # last long garbage collection: (end (monotonic), generation, duration [in s], collected objects)
    last_gc: tuple[float, int, float, int] | None = None

    @staticmethod
    def cycleSecond() -> int:
        """Second of the current 15 s cycle (0 at :00, :15, :30, :45)"""
        return int(time()) % CYCLE

    @classmethod
    def start(cls):
        """Starts the monitor thread and the GUI timer (call in the GUI thread)"""

        if not DefaultParams.diagnostics or cls.running:
            return
        cls.running = True
        cls.last_summary = monotonic()
        cls.thread = threading.Thread(target=cls.monitorStalls, name='DiagnosticsStallMonitor', daemon=True)
        cls.thread.start()

        from PyQt6.QtCore import QTimer
        cls.gui_timer = QTimer()
        cls.gui_timer.setInterval(10)
        cls.gui_timer.timeout.connect(cls.checkGuiLag)
        cls.gui_last = monotonic()
        cls.gui_timer.start()
        gc.callbacks.append(cls.gcCallback)
        GlobalConf.logger.info(f'Diagnostics: stalls > {STALL_LIMIT * 1000:.0f} ms, GUI lags > {GUI_LAG_LIMIT * 1000:.0f} ms and echo errors are logged, summary every {SUMMARY_INTERVAL / 60:g} min')

    @classmethod
    def stop(cls):
        """Stops the monitor thread and the GUI timer, logs the last summary"""

        if not cls.running:
            return
        cls.running = False
        if cls.gui_timer is not None:
            cls.gui_timer.stop()
        if cls.gcCallback in gc.callbacks:
            gc.callbacks.remove(cls.gcCallback)
        cls.logSummary()

    @classmethod
    def monitorStalls(cls):
        """Monitor thread: measures how late it wakes up, takes a CPU sample every 0.5 s"""

        interval = 0.01
        last = monotonic()
        cls.cpu_sample = cpuTimes()
        while cls.running:
            sleep(interval)
            now = monotonic()
            stall = now - last - interval
            last = now
            if stall > STALL_LIMIT:
                cls.stall(stall)
            if cls.cpu_sample is not None and now - cls.cpu_sample[0] > 0.5:
                cls.cpu_sample = cpuTimes()
            if now - cls.last_summary > SUMMARY_INTERVAL:
                cls.logSummary()

    @classmethod
    def gcCallback(cls, phase: str, info: dict):
        """Called by the garbage collector at the start and the end of a collection: long ones are counted"""

        if phase == 'start':
            cls.gc_start = perf_counter()
            cls.gc_start_monotonic = monotonic()
            cls.gc_generation = info.get('generation', -1)
            return
        duration = perf_counter() - cls.gc_start
        if duration > GC_LIMIT:
            cls.gc_pauses[cls.cycleSecond()] += 1
            cls.longest_gc = max(cls.longest_gc, duration)
            cls.last_gc = (monotonic(), info.get('generation', -1), duration, info.get('collected', 0))

    @classmethod
    def stall(cls, stall: float):
        """A stall of the process: counted, logged (limited) with the stacks of all threads (limited)"""

        second = cls.cycleSecond()
        with cls.lock:
            cls.stalls[second] += 1
            cls.longest_stall = max(cls.longest_stall, stall)
        now = monotonic()
        stacks = now - cls.last_stack_log > STACK_INTERVAL or stall > STACK_STALL
        if now - cls.last_stall_log < STALL_LOG_INTERVAL and not stacks:
            return
        cls.last_stall_log = now
        text = f'Diagnostics: the process was stalled for {stall * 1000:.0f} ms (second {second} of the {CYCLE} s cycle)'
        current = cpuTimes()
        if cls.cpu_sample is not None and current is not None and current[0] > cls.cpu_sample[0]:
            idle, busy = current[1] - cls.cpu_sample[1], current[2] - cls.cpu_sample[2]
            process = (current[3] - cls.cpu_sample[3]) / (current[0] - cls.cpu_sample[0])
            text += f', CPU of the PC {busy / max(idle + busy, 1E-9):.0%}, of this process {process:.0%} of one core in the last {current[0] - cls.cpu_sample[0]:.1f} s'
        if cls.last_gc is not None and now - cls.last_gc[0] < stall + 0.05:
            _, generation, duration, collected = cls.last_gc
            text += f', during it a garbage collection (generation {generation}) took {duration * 1000:.0f} ms ({collected} objects freed)'
        elif now - cls.gc_start_monotonic < stall + 0.05:
            text += f', a garbage collection (generation {cls.gc_generation}) ran during it'
        if stacks:
            cls.last_stack_log = now
            text += '\n' + cls.threadStacks()
        GlobalConf.logger.warning(text)

    @staticmethod
    def threadStacks() -> str:
        """Stacks of all threads except the monitor thread"""

        names = {thread.ident: thread.name for thread in threading.enumerate()}
        own = threading.get_ident()
        texts = []
        for ident, frame in sys._current_frames().items():
            if ident == own:
                continue
            stack = ''.join(traceback.format_stack(frame, limit=8))
            texts.append(f'Thread {names.get(ident, ident)}:\n{stack}')
        return '\n'.join(texts)

    @classmethod
    def checkGuiLag(cls):
        """GUI timer: measures how late it is called"""

        now = monotonic()
        lag = now - cls.gui_last - 0.01
        cls.gui_last = now
        if lag > GUI_LAG_LIMIT:
            with cls.lock:
                cls.gui_lags[cls.cycleSecond()] += 1

    @classmethod
    def echoError(cls, serial: object, comport: str, command: str, answer: str, read_time: float):
        """
        Called at an echo error before the input is cleaned: logs how long the read waited and how many bytes were
        already waiting (were they there: this process was too slow, none: the device answered late)

        :param serial: serial port
        :param comport: name of the port
        :param command: sent command
        :param answer: received (wrong) echo
        :param read_time: time from writing the command until the read gave up [in s]
        """

        if not DefaultParams.diagnostics or not cls.running:
            return
        try:
            waiting = serial.in_waiting
        except Exception:
            waiting = -1
        second = cls.cycleSecond()
        with cls.lock:
            cls.echo_errors[second] += 1
        GlobalConf.logger.warning(
            f'Diagnostics: echo error on "{comport}" at {datetime.now():%H:%M:%S.%f} (second {second} of the {CYCLE} s cycle): '
            f'read gave up {read_time * 1000:.0f} ms after the command was written, with {len(answer)} of {len(command)} characters, {waiting} bytes were already waiting'
        )

    @classmethod
    def logSummary(cls):
        """Stalls, GUI lags, long garbage collections and echo errors per second of the 15 s cycle since the last summary"""

        with cls.lock:
            stalls, gui_lags, echo_errors, gc_pauses = cls.stalls, cls.gui_lags, cls.echo_errors, cls.gc_pauses
            longest, longest_gc = cls.longest_stall, cls.longest_gc
            cls.stalls, cls.gui_lags, cls.echo_errors, cls.gc_pauses = Counter(), Counter(), Counter(), Counter()
            cls.longest_stall = cls.longest_gc = 0.
            minutes = (monotonic() - cls.last_summary) / 60
            cls.last_summary = monotonic()

        def row(counter: Counter) -> str:
            return ' '.join(f'{counter[second]:3d}' for second in range(CYCLE))

        GlobalConf.logger.info(
            f'Diagnostics summary of {minutes:.0f} min (counts per second of the {CYCLE} s cycle 0 ... {CYCLE - 1}):\n'
            f'  stalls > {STALL_LIMIT * 1000:.0f} ms:  {row(stalls)}  (total {sum(stalls.values())}, longest {longest * 1000:.0f} ms)\n'
            f'  GUI lags > {GUI_LAG_LIMIT * 1000:.0f} ms: {row(gui_lags)}  (total {sum(gui_lags.values())})\n'
            f'  gc > {GC_LIMIT * 1000:.0f} ms:        {row(gc_pauses)}  (total {sum(gc_pauses.values())}, longest {longest_gc * 1000:.0f} ms)\n'
            f'  echo errors:      {row(echo_errors)}  (total {sum(echo_errors.values())})'
        )


def main():
    """Test: a C call that keeps the GIL (sum over a range) must be logged as a stall with the stacks"""

    import logging
    logging.basicConfig(level=logging.INFO)
    GlobalConf.logger = logging.getLogger('diagnostics')
    # switched on for the test (off by default)
    DefaultParams.diagnostics = True

    from PyQt6.QtCore import QCoreApplication, QTimer
    app = QCoreApplication(sys.argv)
    Diagnostics.start()
    QTimer.singleShot(500, lambda: sum(range(20_000_000)))
    # a long garbage collection: many objects that refer to themselves
    QTimer.singleShot(1200, lambda: (setattr(Diagnostics, 'garbage', [[] for _ in range(2_000_000)]), [item.append(item) for item in Diagnostics.garbage], delattr(Diagnostics, 'garbage'), gc.collect()))
    QTimer.singleShot(2000, lambda: (Diagnostics.echoError(None, 'COM0', ':MEAS:VOLT? (@0)\r\n', ':MEAS:V', 0.05), Diagnostics.stop(), app.quit()))
    app.exec()


if __name__ == '__main__':
    main()
