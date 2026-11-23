from typing import Callable


from Config.GlobalConf import GlobalConf

from Utility.Background import BackgroundRunner


class BackgroundConnect:
    """
    Mixin for device panels: opens the connection in a background thread (opening a serial port and the identification
    of the ISEG/Keithley devices take a while, the GUI must not hang meanwhile).

    The panel needs combobox_connection, button_connection and button_connection_refresh; status_connection is used if
    it exists. Call <initBackgroundConnect> in __init__ and <finishBackgroundConnect> in closeEvent.
    """

    def initBackgroundConnect(self):
        """Creates the background thread and the state"""

        self.background = BackgroundRunner()
        # a connection is opened in the background
        self.connecting = False
        # the application is closed: a connection that is opened after that is closed again
        self.closing = False
        # connection that is opened at the moment (closed by <finishBackgroundConnect> if the result does not arrive)
        self.opening_connection: object | None = None

    def openInBackground(
        self,
        connection: object,
        port: str,
        messagebox: bool,
        finished: Callable[[object, str], None],
        failed: Callable[[Exception, str, bool], None]
    ):
        """
        Opens the connection (connection.open()) in the background, the result is passed to the GUI thread

        :param connection: connection object, not opened yet
        :param port: port of the connection
        :param messagebox: passed to failed (show a message box)
        :param finished: called in the GUI thread with (connection, port) if it was opened
        :param failed: called in the GUI thread with (error, port, messagebox) if it failed (the connection is closed)
        """

        self.connecting = True
        self.opening_connection = connection
        self.button_connection.setEnabled(False)
        self.combobox_connection.setEnabled(False)
        self.button_connection_refresh.setEnabled(False)
        if hasattr(self, 'status_connection'):
            self.status_connection.setText('Connecting...')

        def done(_result: object):
            """The connection is open"""

            self.connecting = False
            self.opening_connection = None
            # after closeEvent the widgets may be deleted already: only close the connection
            if self.closing:
                self._closeQuietly(connection)
                return
            self.button_connection.setEnabled(True)
            finished(connection, port)

        def error(exception: Exception):
            """The connection could not be opened"""

            self.connecting = False
            self.opening_connection = None
            self._closeQuietly(connection)
            if self.closing:
                return
            self.button_connection.setEnabled(True)
            failed(exception, port, messagebox)

        self.background.run(connection.open, done, error)

    @staticmethod
    def _closeQuietly(connection: object):
        """Closes a connection, errors are only logged"""

        try:
            connection.close()
        except Exception as error:
            GlobalConf.logger.debug(f'Closing a connection that was not used failed: {error}')

    def finishBackgroundConnect(self, timeout_ms: int = 15000):
        """When the application is closed: waits for a connection that is opened and closes it"""

        self.closing = True
        if not self.background.waitForDone(timeout_ms):
            GlobalConf.logger.warning(f'{type(self).__name__}: opening the connection did not finish within {timeout_ms / 1000:g} s')
        connection = self.opening_connection
        self.opening_connection = None
        if connection is not None:
            self._closeQuietly(connection)
