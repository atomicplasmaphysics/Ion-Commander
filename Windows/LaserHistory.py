from datetime import datetime


from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QTabWidget, QTableWidget, QTableWidgetItem, QHeaderView,
    QAbstractItemView, QWidget
)


from Connection.Monaco import MonacoHistoryEntry, MonacoSession
from Connection.Threaded import ThreadedConnection


def formatTime(time: datetime | None) -> str:
    """Time of the laser as text ('' if unknown)"""
    return f'{time:%Y-%m-%d %H:%M:%S}' if time is not None else ''


def sessionsSummary(sessions: list[MonacoSession]) -> tuple[str, bool]:
    """
    Short text of the connections of the laser for the panel and whether another connection has the control

    :param sessions: result of ?SESSIONS (<MonacoConnection.sessionsGet>)
    :returns: (text, True if a connection that is not this program has the control)
    """

    controlling = [session for session in sessions if session.controlling]
    foreign = [session for session in controlling if not session.current]
    plural = '' if len(sessions) == 1 else 's'
    text = f'{len(sessions)} connection{plural}'
    if controlling:
        sources = []
        for session in controlling:
            sources.append(f'{session.source} (this program)' if session.current else session.source)
        text += f', control: {", ".join(sources)}'
    else:
        text += ', nobody has the control'
    return text, bool(foreign)


class LaserHistoryDialog(QDialog):
    """
    Fault history (?FH), warning history (?WH) and active connections (?SESSIONS) of the Monaco, only read

    :param threaded_connection: threaded connection of the laser panel (<ThreadedMonacoConnection>)
    :param parent: parent widget
    """

    def __init__(self, threaded_connection: ThreadedConnection | None, parent: QWidget | None = None):
        super().__init__(parent)
        self.threaded_connection = threaded_connection
        self.setWindowTitle('Laser: fault/warning history and connections')
        self.resize(820, 520)

        self.main_layout = QVBoxLayout()
        self.setLayout(self.main_layout)

        self.tabs = QTabWidget()
        self.main_layout.addWidget(self.tabs)
        self.table_faults = self.createTable(['Time (laser)', 'Code', 'Type', 'Description'])
        self.table_faults.setToolTip('Fault history of the laser (?FH), newest first, times of the clock of the laser')
        self.tabs.addTab(self.table_faults, 'Fault history')
        self.table_warnings = self.createTable(['Time (laser)', 'Code', 'Type', 'Description'])
        self.table_warnings.setToolTip('Warning history of the laser (?WH), newest first, times of the clock of the laser')
        self.tabs.addTab(self.table_warnings, 'Warning history')
        self.table_sessions = self.createTable(
            ['Source', 'Control', 'Access', 'Last activity (laser)', 'Heartbeat', 'This program']
        )
        self.table_sessions.setToolTip('Active connections of the laser (?SESSIONS). Only one connection has the control: a stale session (e.g. USB of the\nCoherent software) with the control can block commands of this program.')
        self.tabs.addTab(self.table_sessions, 'Connections')

        buttons = QHBoxLayout()
        self.main_layout.addLayout(buttons)
        self.status = QLabel('')
        self.status.setWordWrap(True)
        buttons.addWidget(self.status, 1)
        self.button_refresh = QPushButton('Refresh')
        self.button_refresh.setToolTip('Read the histories and the connections again (only queries, nothing is changed)')
        self.button_refresh.clicked.connect(self.refresh)
        buttons.addWidget(self.button_refresh)
        self.button_close = QPushButton('Close')
        self.button_close.clicked.connect(self.close)
        buttons.addWidget(self.button_close)

        # answers that are still missing of the last refresh
        self.pending = 0
        self.errors: list[str] = []
        self.refresh()

    @staticmethod
    def createTable(headers: list[str]) -> QTableWidget:
        """Read-only table with the given columns"""

        table = QTableWidget(0, len(headers))
        table.setHorizontalHeaderLabels(headers)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.verticalHeader().setVisible(False)
        header = table.horizontalHeader()
        for column in range(len(headers) - 1):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        header.setStretchLastSection(True)
        return table

    @staticmethod
    def fillTable(table: QTableWidget, rows: list[list[str]]):
        """Shows the rows in the table"""

        table.setRowCount(len(rows))
        for row, values in enumerate(rows):
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                if column > 0 and value.lstrip('-').isdigit():
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                table.setItem(row, column, item)

    def refresh(self):
        """Requests the histories and the connections (answers arrive in the GUI thread)"""

        if self.threaded_connection is None or self.threaded_connection.isDummy():
            self.status.setText('The laser is not connected.')
            return
        if self.pending:
            return
        self.errors = []
        self.pending = 3
        self.status.setText('Reading ...')
        self.button_refresh.setEnabled(False)
        threaded = self.threaded_connection
        threaded.callback(
            lambda result: self.showHistory(self.table_faults, 'fault history', result),
            threaded.fhGet()
        )
        threaded.callback(
            lambda result: self.showHistory(self.table_warnings, 'warning history', result),
            threaded.whGet()
        )
        threaded.callback(self.showSessions, threaded.sessionsGet())

    def answered(self, name: str, result: object) -> bool:
        """Counts an answer, False if it is an error (shown in the status)"""

        self.pending = max(0, self.pending - 1)
        ok = not isinstance(result, Exception)
        if not ok:
            self.errors.append(f'{name}: {result}')
        if not self.pending:
            self.button_refresh.setEnabled(True)
            if self.errors:
                self.status.setText(f'Errors: {"; ".join(self.errors)}')
            else:
                self.status.setText(f'Read at {datetime.now():%H:%M:%S}')
        return ok

    def showHistory(self, table: QTableWidget, name: str, entries: list[MonacoHistoryEntry]):
        """Shows the fault or warning history"""

        if not self.answered(name, entries):
            return
        rows = [[formatTime(entry.time), str(entry.code), entry.type, entry.description] for entry in entries]
        self.fillTable(table, rows)
        title = 'Fault history' if table is self.table_faults else 'Warning history'
        self.tabs.setTabText(self.tabs.indexOf(table), f'{title} ({len(entries)})')

    def showSessions(self, sessions: list[MonacoSession]):
        """Shows the active connections"""

        if not self.answered('connections', sessions):
            return
        rows = []
        for session in sessions:
            rows.append([
                session.source,
                'Yes' if session.controlling else 'No',
                session.access,
                formatTime(session.active),
                session.heartbeat,
                'Yes' if session.current else ''
            ])
        self.fillTable(self.table_sessions, rows)
        text, foreign = sessionsSummary(sessions)
        self.tabs.setTabText(self.tabs.indexOf(self.table_sessions), f'Connections ({len(sessions)})')
        description = self.table_sessions.toolTip().split('\n\n')[0]
        self.table_sessions.setToolTip(f'{description}\n\n{text}')
