"""
Watchdog of the GUI thread: logs if the GUI thread did not process its events for longer than a limit (default 0.5 s),
with the place in the code where it was hanging. Such a block is felt as a frozen or lagging GUI, e.g. a blocking device
call in the GUI thread or a library that keeps the Python GIL while it waits (genicam did that, see Connection/Camera.py).

A QTimer in the GUI thread sets a heartbeat every 100 ms, a background thread compares it with the clock. The stack of the
GUI thread is taken while it is blocked, so the log says where it was. A library that keeps the GIL also stops the
watchdog thread; then the block is only noticed when it is over (the stack shows where the GUI thread continued).
"""

import sys
import threading
import traceback
from time import monotonic


from PyQt6.QtCore import QObject, QTimer


from Config.GlobalConf import GlobalConf


class GuiWatchdog(QObject):
    """
    Logs blocks of the GUI thread longer than <limit> seconds (one warning per block, after it is over)

    :param limit: blocks longer than this are logged in s (0 or less: the watchdog is off)
    :param beat_interval: interval of the heartbeat timer in ms
    :param parent: parent object (the watchdog must be created in the GUI thread)
    """

    def __init__(self, limit: float = 0.5, beat_interval: int = 100, parent=None):
        super().__init__(parent)
        self.limit = limit
        self.beat_interval = beat_interval
        # time of the last heartbeat (None until the event loop runs)
        self.last_beat: float | None = None
        self.gui_thread_id = threading.get_ident()
        # blocks found so far: number and longest duration (for the summary in the log at the end)
        self.blocks = 0
        self.longest = 0.
        # stack of the GUI thread taken during the current block
        self._stack: list[str] | None = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

        self.timer = QTimer(self)
        self.timer.setInterval(beat_interval)
        self.timer.timeout.connect(self.beat)

    def start(self):
        """Starts the heartbeat and the watchdog thread (nothing if the limit is 0 or less)"""

        if self.limit <= 0 or self._thread is not None:
            return
        self.timer.start()
        self._stop.clear()
        self._thread = threading.Thread(target=self._watch, name='GuiWatchdog', daemon=True)
        self._thread.start()

    def stop(self):
        """Stops the watchdog (logs a summary if there were blocks)"""

        self.timer.stop()
        self._stop.set()
        if self._thread is not None:
            self._thread.join(1)
            self._thread = None
        if self.blocks:
            GlobalConf.logger.warning(f'GUI watchdog: the GUI thread was blocked {self.blocks} times longer than {self.limit:g} s, longest {self.longest:.2f} s')

    def beat(self):
        """Heartbeat (GUI thread): a block that just ended is logged"""

        now = monotonic()
        with self._lock:
            last, self.last_beat = self.last_beat, now
            stack, self._stack = self._stack, None
        if last is None:
            return
        # the timer itself adds up to one interval
        blocked = now - last - self.beat_interval / 1000
        if blocked > self.limit:
            self.reportBlock(blocked, stack)

    def reportBlock(self, duration: float, stack: list[str] | None):
        """Logs one block of the GUI thread"""

        self.blocks += 1
        self.longest = max(self.longest, duration)
        where = ''
        if stack:
            # the innermost frames of the program are the interesting ones (Qt/library frames at the end are kept as well)
            where = '\nGUI thread was at:\n' + ''.join(stack[-8:]).rstrip()
        else:
            where = ' (no stack: the watchdog thread did not run during the block, a library probably kept the GIL)'
        GlobalConf.logger.warning(f'GUI watchdog: the GUI thread was blocked for {duration:.2f} s (limit {self.limit:g} s){where}')

    def _watch(self):
        """Watchdog thread: takes the stack of the GUI thread while it is blocked"""

        check = min(0.1, self.limit / 2)
        while not self._stop.wait(check):
            with self._lock:
                last = self.last_beat
                taken = self._stack is not None
            if last is None or taken:
                continue
            if monotonic() - last - self.beat_interval / 1000 > self.limit:
                frame = sys._current_frames().get(self.gui_thread_id)
                stack = traceback.format_stack(frame) if frame is not None else []
                with self._lock:
                    # only if the block is still going on (no heartbeat in between)
                    if self.last_beat == last:
                        self._stack = stack
