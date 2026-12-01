import ctypes
import ctypes.wintypes
import gc
import sys
from collections import Counter


from PyQt6.QtCore import QObject, QTimer


from Config.GlobalConf import GlobalConf


class ProcessMemoryCounters(ctypes.Structure):
    """PROCESS_MEMORY_COUNTERS_EX of the Windows API"""

    _fields_ = [
        ('cb', ctypes.wintypes.DWORD),
        ('PageFaultCount', ctypes.wintypes.DWORD),
        ('PeakWorkingSetSize', ctypes.c_size_t),
        ('WorkingSetSize', ctypes.c_size_t),
        ('QuotaPeakPagedPoolUsage', ctypes.c_size_t),
        ('QuotaPagedPoolUsage', ctypes.c_size_t),
        ('QuotaPeakNonPagedPoolUsage', ctypes.c_size_t),
        ('QuotaNonPagedPoolUsage', ctypes.c_size_t),
        ('PagefileUsage', ctypes.c_size_t),
        ('PeakPagefileUsage', ctypes.c_size_t),
        ('PrivateUsage', ctypes.c_size_t)
    ]


def privateMemory() -> float:
    """Private memory of this process in MB (0 if it can not be read, e.g. not on Windows)"""

    if sys.platform != 'win32':
        return 0.
    kernel32 = ctypes.windll.kernel32
    psapi = ctypes.windll.psapi
    kernel32.GetCurrentProcess.restype = ctypes.wintypes.HANDLE
    psapi.GetProcessMemoryInfo.argtypes = [ctypes.wintypes.HANDLE, ctypes.c_void_p, ctypes.wintypes.DWORD]
    counters = ProcessMemoryCounters()
    counters.cb = ctypes.sizeof(counters)
    if not psapi.GetProcessMemoryInfo(kernel32.GetCurrentProcess(), ctypes.byref(counters), counters.cb):
        return 0.
    return counters.PrivateUsage / 2 ** 20


class MemoryMonitor(QObject):
    """
    Logs the private memory of the process every <interval> minutes and, if it grew, the Python object types whose
    number grew the most (to find memory leaks). Python objects that do not grow while the memory does point to a leak in
    a library (Qt, pyqtgraph, a driver)

    :param interval: interval in minutes (0 or less: off)
    :param parent: parent object
    """

    # number of object types in the log
    top_types = 8

    def __init__(self, interval: float = 10, parent: QObject | None = None):
        super().__init__(parent)
        self.interval = interval
        self.start_memory = 0.
        self.last_memory = 0.
        self.last_counts: Counter = Counter()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.check)

    @staticmethod
    def objectCounts() -> Counter:
        """Number of the objects tracked by the garbage collector per type"""
        return Counter(type(item).__name__ for item in gc.get_objects())

    def start(self):
        """Takes the first values and starts the timer (nothing if the interval is 0 or less)"""

        if self.interval <= 0:
            return
        self.start_memory = self.last_memory = privateMemory()
        self.last_counts = self.objectCounts()
        GlobalConf.logger.info(f'Memory: {self.start_memory:.0f} MB at the start of the memory monitor, {sum(self.last_counts.values())} Python objects')
        self.timer.start(int(self.interval * 60000))

    def stop(self):
        """Stops the timer"""
        self.timer.stop()

    def check(self):
        """Logs the memory and the object types that grew the most"""

        memory = privateMemory()
        counts = self.objectCounts()
        grown = (counts - self.last_counts).most_common(self.top_types)
        types = ', '.join(f'{name} +{number}' for name, number in grown) or 'none'
        text = f'Memory: {memory:.0f} MB ({memory - self.last_memory:+.0f} MB in {self.interval:g} min, {memory - self.start_memory:+.0f} MB since the start), {sum(counts.values())} Python objects, grown: {types}'
        if memory - self.last_memory > 50:
            GlobalConf.logger.warning(text)
        else:
            GlobalConf.logger.info(text)
        self.last_memory = memory
        self.last_counts = counts
