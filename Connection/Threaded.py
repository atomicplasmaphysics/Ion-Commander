from typing import TYPE_CHECKING, Callable
from threading import Event, Thread
from time import time, sleep, monotonic
import sys


from serial import SerialException


from PyQt6.QtCore import QObject, pyqtSignal, QRunnable, pyqtSlot, QThreadPool, QTimer
from PyQt6.QtWidgets import QApplication, QWidget


from Config.GlobalConf import GlobalConf, DefaultParams

from Utility.AutoReconnect import EventLog

from Connection.USBPorts import getComports
from Connection.ISEG import ISEGConnection
from Connection.TPG300 import TPG300Connection
from Connection.Thyracont import ThyracontConnection
from Connection.MixedPressure import MixedPressureConnection
from Connection.ThyracontRS485 import ThyracontRS485Connection
from Connection.Monaco import MonacoConnection
from Connection.TLPMx import TLPMxConnection
from Connection.Camera import CameraConnection
from Connection.Cobold import CoboldConnection
from Connection.KeithleyPAmeter import KeithleyPAmeterConnection
from Connection.AdjustableDelayStage import AdjustableDelayStage


if TYPE_CHECKING:
    base_iseg = ISEGConnection
    base_thyracont = ThyracontConnection
    base_tpg300 = TPG300Connection
    base_mixedpressure = MixedPressureConnection
    base_thyracont_rs485 = ThyracontRS485Connection
    base_monaco = MonacoConnection
    base_tlpmx = TLPMxConnection
    base_camera = CameraConnection
    base_cobold = CoboldConnection
    base_keithley = KeithleyPAmeterConnection
    base_delay_stage = AdjustableDelayStage
else:
    base_iseg = object
    base_thyracont = object
    base_tpg300 = object
    base_mixedpressure = object
    base_thyracont_rs485 = object
    base_monaco = object
    base_tlpmx = object
    base_camera = object
    base_cobold = object
    base_keithley = object
    base_delay_stage = object


class CallbackId:
    """
    Class that increased itself everytime it is called
    """

    def __init__(self):
        self.id = 0

    def increment(self):
        """Increments itself by one"""
        self.id += 1

    def __call__(self) -> int:
        """Executed when instance of class is run"""
        self.increment()
        return self.id


class ConnectionWorkerSignals(QObject):
    """
    Signals for connection worker

    error: callback_id, any occurring error
    result: callback_id, result
    """

    error = pyqtSignal(int, Exception)
    result = pyqtSignal(int, object)


class ConnectionWorker(QRunnable):
    """
    Threaded worker for handling a connection without lagging the input panel

    :param connection: any connection class
    :param auto_delete: auto delete after x time has passed
    """

    max_queue = 100

    def __init__(self, connection: object, auto_delete: int | None = max_queue // 2):
        super().__init__()
        self.connection: ISEGConnection | ThyracontConnection | MonacoConnection | TLPMxConnection = connection
        self.signal = ConnectionWorkerSignals()
        self.running = True
        self.close_called = False
        self.started = False
        self.auto_delete = auto_delete
        self.work = []
        # set when new work arrives, so the worker does not have to poll (polling added up to 0.1 s per call)
        self.work_event = Event()
        # call that runs at the moment (for the detection of a hanging device): start (monotonic), name, arguments
        self.busy_since: float | None = None
        self.busy_call: tuple[str, tuple, dict] | None = None

    @pyqtSlot()
    def run(self):
        """Called when worker is started"""

        self.started = True

        while True:
            if not self.running:
                break

            if not self.work:
                self.work_event.wait(0.1)
                self.work_event.clear()
                continue

            callback_id, _, name, args, kwargs = self.work.pop(0)

            self.busy_call = (name, args, kwargs)
            self.busy_since = monotonic()
            try:
                obj_func = getattr(self.connection, name)
                outcome = (True, obj_func(*args, **kwargs))
            except Exception as error:
                outcome = (False, error)
            finally:
                self.busy_since = None
                self.busy_call = None

            # an abandoned worker (hanging device) returned after all: nobody waits for the result any more, its
            # ThreadedConnection (and with it the signals) may be deleted already
            if not self.running and name != 'close':
                break
            try:
                if outcome[0]:
                    self.signal.result.emit(callback_id, outcome[1])
                else:
                    self.signal.error.emit(callback_id, outcome[1])
            except RuntimeError:
                break

            if name == 'close':
                self.close_called = True
                self.running = False
                self.work = []

    def execute(self, callback_id: int, name: str, *args, **kwargs) -> int | list[int]:
        """
        Adds function call to connection

        :param callback_id: unique id of callback
        :param name: function name
        """

        if name == 'close':
            self.work.insert(0, (callback_id, time(), name, args, kwargs))
            self.work_event.set()
            return callback_id

        if len(self.work) > self.max_queue:
            if self.auto_delete is None:
                self.signal.error.emit(-1, BufferError('Too many tasks in queue'))
                return -1

            self.signal.error.emit(-1, BufferError('Too many tasks in queue, will delete possible oldest ones'))
            auto_delete_time = time() - self.auto_delete
            deleted_callback_ids = []
            for _ in range(len(self.work)):
                try:
                    work = self.work.pop(0)
                    if work[1] > auto_delete_time:
                        self.work.append(work)
                    else:
                        deleted_callback_ids.append(work[0])
                except IndexError:
                    pass
            return deleted_callback_ids

        if not self.running:
            if self.close_called:
                return -10

            self.signal.error.emit(-1, ChildProcessError('Not running'))
            return -1

        self.work.append((callback_id, time(), name, args, kwargs))
        self.work_event.set()
        return callback_id


class ThreadedConnection(QObject):
    """
    Baseclass for threaded connections

    A call that does not return for a long time (a hanging device: no answer, but no exception either) is detected:
    after <hangTime> seconds the worker is abandoned (it ends when the call returns), the connection is closed in the
    background (this usually ends a blocked read) and <connection_aborted_function> is called, so the panel reconnects
    like after a lost connection. Connection classes can give the expected duration of long calls with a method
    _hangTime(name, args, kwargs) -> seconds or None (e.g. many readings of the electrometer).

    :param connection: Connection class
    :param connection_aborted_function: function to be called on aborted or lost connection
    """

    # time that <close> waits for the worker (a hanging call would freeze the GUI otherwise)
    close_timeout = 5.

    def __init__(
        self,
        connection: object | None,
        connection_aborted_function: Callable | None = None
    ):
        super().__init__()
        self.connection = connection
        self.connection_aborted_function = connection_aborted_function

        self.worker = ConnectionWorker(connection)
        self.worker.signal.error.connect(self.handleError)
        self.worker.signal.result.connect(self.executeCallback)

        self.threadpool = QThreadPool.globalInstance()
        if self.connection is not None:
            # every worker runs as long as its connection: a pool without a free thread would only queue it (many devices
            # or abandoned workers of hanging devices)
            if self.threadpool.activeThreadCount() >= self.threadpool.maxThreadCount():
                self.threadpool.setMaxThreadCount(self.threadpool.maxThreadCount() + 1)
            self.threadpool.start(self.worker)

        self.callback_id = CallbackId()
        self.callbacks = {}

        # watchdog: time (monotonic) of the last successful answer of the device, None if there was none yet
        self.last_result_time: float | None = None

        # set on close, so (queued) errors of a closed connection do not trigger a lost connection again
        self.closed = False
        self.connection_aborted = False
        # the device did not answer a call for longer than <hangTime>: the worker was abandoned
        self.hanging = False
        # start of a hanging call that was only reported (no connection_aborted_function)
        self.hang_reported: float | None = None

        # detection of a hanging device (GUI thread)
        self.hang_timer = QTimer(self)
        self.hang_timer.setInterval(1000)
        self.hang_timer.timeout.connect(self.checkHanging)
        if self.connection is not None and DefaultParams.device_hang_time > 0:
            self.hang_timer.start()

    def isDummy(self) -> bool:
        """Returns if it is a dummy <ThreadedConnection>"""

        return self.connection is None

    def deviceName(self) -> str:
        """Short name of the device for the log (class name without "Connection")"""
        return type(self.connection).__name__.replace('Connection', '') if self.connection is not None else 'Dummy'

    def hangTime(self, name: str, args: tuple, kwargs: dict) -> float:
        """
        Seconds after which a call counts as hanging: DefaultParams.device_hang_time, longer if the connection expects a
        longer call (hangTime of the connection class)
        """

        limit = DefaultParams.device_hang_time
        expected = getattr(self.connection, '_hangTime', None)
        if callable(expected):
            try:
                duration = expected(name, args, kwargs)
            except Exception as error:
                GlobalConf.logger.debug(f'{self.deviceName()}: expected duration of {name} unknown: {error}')
                duration = None
            if duration is not None:
                limit = max(limit, float(duration))
        return limit

    def busySeconds(self) -> float | None:
        """Seconds that the current call is running (None if the worker is idle)"""

        since = self.worker.busy_since
        return monotonic() - since if since is not None else None

    def checkHanging(self):
        """Called by the timer: a call that runs longer than its <hangTime> means a hanging device"""

        if self.closed or self.hanging or self.connection_aborted:
            self.hang_timer.stop()
            return
        busy = self.busySeconds()
        call = self.worker.busy_call
        if busy is None or call is None:
            return
        name, args, kwargs = call
        limit = self.hangTime(name, args, kwargs)
        if busy < limit or self.worker.busy_since == self.hang_reported:
            return

        arguments = ', '.join([repr(arg) for arg in args] + [f'{key}={value!r}' for key, value in kwargs.items()])
        message = f'No answer to {name}({arguments}) for {busy:.0f} s (limit {limit:g} s): the device hangs'
        if self.connection_aborted_function is None:
            # nobody can reconnect it: only reported (once per call), the worker keeps waiting
            self.hang_reported = self.worker.busy_since
            GlobalConf.logger.error(f'{self.deviceName()}: {message}')
            EventLog.log(self.deviceName(), 'device_hanging', message, busy)
            return

        self.hanging = True
        self.hang_timer.stop()
        message += ', the connection is closed and reconnected'
        GlobalConf.logger.error(f'{self.deviceName()}: {message}')
        EventLog.log(self.deviceName(), 'device_hanging', message, busy)
        self.abandonWorker()
        self.connection_aborted = True
        self.connection_aborted_function()

    def abandonWorker(self):
        """
        Gives up the worker of a hanging call: it ends when the call returns (its result is ignored), the connection is
        closed in a background thread (closing the port usually ends the blocked read, closing may block as well)
        """

        self.closed = True
        self.worker.running = False
        self.worker.work = []
        self.worker.work_event.set()
        self.callbacks.clear()
        # the abandoned worker keeps its thread until the call returns
        self.threadpool.setMaxThreadCount(self.threadpool.maxThreadCount() + 1)

        connection = self.connection
        device = self.deviceName()

        def closeConnection():
            """Closes the connection of the abandoned worker"""

            try:
                connection.close()
            except Exception as error:
                GlobalConf.logger.debug(f'{device}: closing the hanging connection failed: {error}')

        Thread(target=closeConnection, name=f'{device}HangClose', daemon=True).start()

    def secondsSinceLastResult(self) -> float | None:
        """Returns the seconds since the last successful answer of the device (None if there was none yet)"""

        if self.last_result_time is None:
            return None
        return monotonic() - self.last_result_time

    @pyqtSlot(int, Exception)
    def handleError(self, callback_id: int, error: Exception):
        """
        Called when an exception in the worker thread occurs

        :param callback_id: unique id for which the callback will be performed on
        :param error: exception that occurred
        """

        # errors of an abandoned worker (e.g. the port was closed under the hanging call) are expected
        if self.hanging:
            GlobalConf.logger.debug(f'{self.deviceName()} (hanging, closed): {type(error).__name__}: {error}')
            return

        GlobalConf.logger.error(f'{self.deviceName()}: {type(error).__name__}: {error}')

        # lost connection (e.g. unplugged USB device raises SerialException, closed socket raises ConnectionResetError)
        if isinstance(error, (ConnectionAbortedError, ConnectionResetError, BrokenPipeError, SerialException)):
            # the caller still gets the error (e.g. a scan shows that it failed instead of waiting forever)
            function = self.callbacks.pop(callback_id, None)
            if function is not None:
                try:
                    function(error)
                except (ValueError, AttributeError, TypeError):
                    pass
            if self.connection_aborted_function is not None and not self.closed and not self.connection_aborted:
                self.connection_aborted = True
                self.connection_aborted_function()
            return

        function = self.callbacks.get(callback_id)
        if function is None:
            return

        try:
            function(error)
        except (ValueError, AttributeError, TypeError):
            pass

        del self.callbacks[callback_id]

    def callback(self, function: Callable, callback_id: int | list[int]):
        """
        Calls function when second statement finishes. Expects a callback_id, which is a positive integer if successfull,
        a negative integer if not successfull and a list of integers of deleted callback_ids if queue is already too long

        Example: callback(func_to_execute_on_callback, threaded_connection.func_for_device(args))

        :param function: function to be executed
        :param callback_id: every call of this class will be passed to the worker and return a unique id, which should be passed here
        """

        if self.connection is None:
            raise NotImplementedError('There should not be a callback happening')

        if isinstance(callback_id, list):
            # queue was too long and the oldest tasks were deleted - remove their callbacks too
            for i in callback_id:
                self.callbacks.pop(i, None)
            return

        if not isinstance(callback_id, int):
            raise ValueError(f'Callback id must be <int>, received {type(callback_id)}')
        elif callback_id == -10:
            return
        elif callback_id < 0:
            raise ValueError(f'Callback id "{callback_id}" is invalid')

        self.callbacks[callback_id] = function

    @pyqtSlot(int, object)
    def executeCallback(self, callback_id: int, result: object):
        """
        Executes callback function with given result

        :param callback_id: unique id for which the callback will be performed on
        :param result: result from worker
        """

        if self.connection is None:
            raise NotImplementedError('There should not be a callback happening')

        # result of an abandoned worker (the call returned after all): ignored
        if self.hanging:
            return

        self.last_result_time = monotonic()

        function = self.callbacks.get(callback_id)
        if function is None:
            return
        function(result)
        del self.callbacks[callback_id]

    def close(self):
        """
        Closes the worker (the connection is closed by the worker). Waits at most <close_timeout> seconds: a worker that
        hangs in a call is abandoned (see <abandonWorker>), so closing never freezes the GUI.
        """

        self.closed = True
        self.hang_timer.stop()

        # a worker that did not start yet ends immediately when it starts, otherwise it would run forever
        if not self.worker.started:
            self.worker.running = False
            return

        if not self.worker.running or self.hanging:
            return

        self.worker.execute(self.callback_id(), 'close')

        deadline = monotonic() + self.close_timeout
        while self.worker.running:
            if monotonic() > deadline:
                busy = self.busySeconds()
                call = self.worker.busy_call
                GlobalConf.logger.error(
                    f'{self.deviceName()}: the worker did not close within {self.close_timeout:g} s'
                    + (f' (call {call[0]} runs for {busy:.0f} s)' if call is not None and busy is not None else '')
                    + ', it is abandoned'
                )
                self.hanging = True
                self.abandonWorker()
                return
            sleep(0.02)

    def __getattr__(self, name: str) -> Callable:
        """
        Gets name of accessed attribute on this class

        :param name: name of function
        """

        if self.connection is None:
            raise ConnectionError('No connection established')

        def func(*args, **kwargs) -> int | list[int]:
            """Queues the call of the function of the connection, returns its callback id"""
            return self.worker.execute(self.callback_id(), name, *args, **kwargs)

        return func


class ThreadedISEGConnection(ThreadedConnection, base_iseg):
    """
    Threaded connection for <ISEGConnection>

    :param connection: ISEGConnection
    """

    def __init__(self, connection: ISEGConnection, *args, **kwargs):
        super().__init__(connection, *args, **kwargs)


class ThreadedThyracontConnection(ThreadedConnection, base_thyracont):
    """
    Threaded connection for <ThyracontConnection>

    :param connection: ThyracontConnection
    """

    def __init__(self, connection: ThyracontConnection, *args, **kwargs):
        super().__init__(connection, *args, **kwargs)


class ThreadedTPG300Connection(ThreadedConnection, base_tpg300):
    """
    Threaded connection for <TPG300Connection>

    :param connection: TPG300Connection
    """

    def __init__(self, connection: TPG300Connection, *args, **kwargs):
        super().__init__(connection, *args, **kwargs)


class ThreadedMixedPressureConnection(ThreadedConnection, base_mixedpressure):
    """
    Threaded connection for <MixedPressureConnection>

    :param connection: MixedPressureConnection
    """

    def __init__(self, connection: MixedPressureConnection, *args, **kwargs):
        super().__init__(connection, *args, **kwargs)


class ThreadedThyracontRS485Connection(ThreadedConnection, base_thyracont_rs485):
    """
    Threaded connection for <ThyracontRS485Connection>

    :param connection: ThyracontRS485Connection
    """

    def __init__(self, connection: ThyracontRS485Connection, *args, **kwargs):
        super().__init__(connection, *args, **kwargs)


class ThreadedMonacoConnection(ThreadedConnection, base_monaco):
    """
    Threaded connection for <MonacoConnection>

    :param connection: MonacoConnection
    """

    def __init__(self, connection: MonacoConnection, *args, **kwargs):
        super().__init__(connection, *args, **kwargs)


class ThreadedKeithleyConnection(ThreadedConnection, base_keithley):
    """
    Threaded connection for <KeithleyPAmeterConnection>

    :param connection: KeithleyPAmeterConnection
    """

    def __init__(self, connection: KeithleyPAmeterConnection, *args, **kwargs):
        super().__init__(connection, *args, **kwargs)


class ThreadedAdjustableDelayStage(ThreadedConnection, base_delay_stage):
    """
    Threaded connection for <AdjustableDelayStage>

    :param connection: AdjustableDelayStage
    """

    def __init__(self, connection: AdjustableDelayStage, *args, **kwargs):
        super().__init__(connection, *args, **kwargs)


class ThreadedCoboldConnection(ThreadedConnection, base_cobold):
    """
    Threaded connection for <CoboldConnection>

    :param connection: CoboldConnection
    """

    def __init__(self, connection: CoboldConnection, *args, **kwargs):
        super().__init__(connection, *args, **kwargs)


class ThreadedCameraConnection(ThreadedConnection, base_camera):
    """
    Threaded connection for <CameraConnection>

    :param connection: CameraConnection
    """

    def __init__(self, connection: CameraConnection, *args, **kwargs):
        super().__init__(connection, *args, **kwargs)


class ThreadedTLPMxConnection(ThreadedConnection, base_tlpmx):
    """
    Threaded connection for <TLPMxConnection>

    :param connection: TLPMxConnection
    """

    def __init__(self, connection: TLPMxConnection, *args, **kwargs):
        super().__init__(connection, *args, **kwargs)


class ThreadedDummyConnection(ThreadedConnection):
    """
    Threaded dummy connection
    """

    def __init__(self):
        super().__init__(None)


class ISEGStressTest(QWidget):
    """
    Stress test of the threaded ISEG connection: connects and disconnects again and again while voltages are read
    (only reads)

    :param comport: comport of the ISEG crate
    :param update_time: interval of the readings in ms
    :param connect_time: interval of connecting/disconnecting in ms
    """

    def __init__(self, comport: str = 'COM4', update_time: int = 500, connect_time: int = 1100):
        super().__init__()
        self.comport = comport
        self.connection: None | ISEGConnection = None
        self.threaded_connection: ThreadedDummyConnection | ThreadedISEGConnection = ThreadedDummyConnection()

        self.counter_global = 1

        self.update_timer = QTimer()
        self.update_timer.timeout.connect(self.doUpdate)
        self.update_timer.setInterval(update_time)
        self.update_timer.start()

        self.connect_timer = QTimer()
        self.connect_timer.timeout.connect(self.toggleConnect)
        self.connect_timer.setInterval(connect_time)
        self.connect_timer.start()

    def doUpdate(self):
        """Queues ten readings of the voltage of channel 0"""

        if self.connection is None:
            return

        def readVoltage0(voltage: float, i_glob: int, i_loc: int):
            """Prints a reading"""
            print(f'INFO: {i_glob=}, {i_loc=}: voltage @ channel 0 = {voltage}')

        for i in range(10):
            print(f'INFO: queuing i_glob={self.counter_global}, i_loc={i}')
            self.threaded_connection.callback(
                lambda x, j_glob=self.counter_global, j_loc=i: readVoltage0(x, j_glob, j_loc),
                self.threaded_connection.readVoltage(0)
            )

        self.counter_global += 1

    def toggleConnect(self):
        """Connects if disconnected and the other way round"""

        if self.threaded_connection.isDummy():
            print('INFO: toggling connection -> connect')
            self.doConnect()
        else:
            print('INFO: toggling connection -> disconnect')
            self.doUnconnect()

    def doUnconnect(self):
        """Closes the connection"""

        self.threaded_connection.close()
        self.threaded_connection = ThreadedDummyConnection()

        if self.connection is not None:
            self.connection.close()
            self.connection = None
        self.doReset()

    def doConnect(self):
        """Opens the connection"""

        connect = self.threaded_connection.isDummy()

        self.doUnconnect()

        if connect:
            self.connection = ISEGConnection(
                self.comport,
                echo=ISEGConnection.EchoMode.ECHO_AUTO,
                cleaning=True,
                strict='iseg Spezialelektronik GmbH,NR040060r4050000200,8200005,1.74'
            )
            try:
                self.connection.open()
                self.threaded_connection = ThreadedISEGConnection(self.connection)

            except (SerialException, ConnectionError) as error:
                try:
                    self.connection.close()
                except ConnectionError:
                    pass
                self.connection = None
                self.doReset()

                print(f'Connection error! Could not connect to ISEG crate power supply on port "{self.comport}", because of: {error}')

    def doReset(self):
        """Closes everything and reads the comports"""

        self.threaded_connection.close()
        if self.connection is not None:
            self.connection.close()

        getComports(not_available_entry=True)


def main():
    """Runs the stress test of the threaded ISEG connection (only reads)"""

    app = QApplication(sys.argv)
    test = ISEGStressTest()
    test.doConnect()
    test.doUnconnect()
    test.show()
    app.exec()


if __name__ == '__main__':
    main()
