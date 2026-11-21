from typing import Callable


from PyQt6.QtGui import QCloseEvent
from PyQt6.QtWidgets import QDialog, QVBoxLayout, QHBoxLayout, QPushButton, QLabel, QProgressBar, QMessageBox, QWidget


from Config.GlobalConf import DefaultParams

from DB.db import DB

from Windows.DatabaseBackups import BackupWorker, sizeText


class LegacyPressureDialog(QDialog):
    """
    Deletes the old pressure tables ("Pressure", "PressureRS485") after checking that every reading is in the new table.
    The check takes about a minute and runs in the background, the delete checks again in the same transaction.

    :param database: database
    :param backups_function: opens the backups dialog (a backup + restore makes the file smaller)
    :param parent: parent widget
    """

    def __init__(
        self,
        database: DB,
        backups_function: Callable[[], None] | None = None,
        parent: QWidget | None = None
    ):
        super().__init__(parent)
        self.database = database
        self.backups_function = backups_function
        self.worker: BackupWorker | None = None
        self.report: dict | None = None

        self.setWindowTitle('Delete old pressure tables')
        self.setMinimumWidth(560)

        layout = QVBoxLayout(self)
        self.label_info = QLabel()
        self.label_info.setWordWrap(True)
        layout.addWidget(self.label_info)

        self.label_result = QLabel()
        self.label_result.setWordWrap(True)
        layout.addWidget(self.label_result)

        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)
        self.progress.hide()
        layout.addWidget(self.progress)

        buttons = QHBoxLayout()
        layout.addLayout(buttons)
        self.button_check = QPushButton('Check')
        self.button_check.setToolTip('Compares every reading of the old tables with the table of all gauges (only reads, about a minute)')
        self.button_check.clicked.connect(self.check)
        buttons.addWidget(self.button_check)
        self.button_delete = QPushButton('Delete old tables')
        self.button_delete.setToolTip('Checks again and deletes the old tables in one transaction (only possible after a successful check)')
        self.button_delete.setEnabled(False)
        self.button_delete.clicked.connect(self.delete)
        buttons.addWidget(self.button_delete)
        self.button_backups = QPushButton('Backups...')
        self.button_backups.setToolTip('A backup is a compact copy: create one and restore it to make the database file smaller')
        self.button_backups.clicked.connect(self.openBackups)
        self.button_backups.setVisible(backups_function is not None)
        buttons.addWidget(self.button_backups)
        buttons.addStretch(1)
        self.button_close = QPushButton('Close')
        self.button_close.clicked.connect(self.close)
        buttons.addWidget(self.button_close)

        self.showTables()

    def beforeMigrationBackups(self) -> list[str]:
        """Names of the copies that were made before the pressure data was moved"""

        folder = self.database.database_path.parent / DefaultParams.db_backup_folder
        if not folder.exists():
            return []
        return sorted(path.name for path in folder.iterdir() if 'before_pressure_migration' in path.name)

    def showTables(self):
        """Shows the old tables and what the check/delete does"""

        tables = self.database.legacyPressureTables()
        if not tables:
            self.label_info.setText('There are no old pressure tables in the database (anymore).')
            self.button_check.setEnabled(False)
            return
        backups = self.beforeMigrationBackups()
        text = (
            f'<p>The old pressure tables <b>{", ".join(tables)}</b> (one column per gauge) were copied to the table with all gauges '
            f'("{self.database.pressure_table.name}") when this version was started the first time. Since then they are not used anymore, '
            f'but they still take space in the database file.</p>'
            '<p><b>Check</b> compares every reading of the old tables with the new table (time, gauge and pressure). Only if all '
            'readings are found, they can be deleted. The delete checks again in the same transaction, so nothing is deleted if a '
            'single reading is missing. The names of the gauges are kept.</p>'
        )
        if backups:
            text += f'<p>Copy of the database before the data was moved: <i>{", ".join(backups)}</i> (in the backup folder).</p>'
        else:
            text += '<p>No copy from before the data was moved was found in the backup folder: create a backup first if you want to keep the old tables.</p>'
        self.label_info.setText(text)

    def isBusy(self) -> bool:
        """Returns if the check or the delete is running"""
        return self.worker is not None

    def cancelAndWait(self):
        """Stops a running check/delete (a delete is rolled back) and waits until it stopped"""

        if self.worker is not None:
            self.database.interruptLegacyPressure()
            self.worker.wait()

    def _start(self, text: str, function: Callable, finished: Callable):
        """Runs function in the background, finished gets the result or the exception"""

        self.label_result.setText(text)
        self.progress.show()
        self.button_check.setEnabled(False)
        self.button_delete.setEnabled(False)

        def done(result: object):
            """Called with the result when the background work is finished"""

            self.worker = None
            self.progress.hide()
            self.button_check.setEnabled(bool(self.database.legacyPressureTables()))
            finished(result)

        self.worker = BackupWorker(function)
        self.worker.result.connect(done)
        self.worker.start()

    def check(self):
        """Checks the old tables in the background"""

        self._start(
            'Checking all readings of the old tables, this takes about a minute...',
            self.database.checkLegacyPressure,
            self.checked
        )

    def checked(self, result: dict | Exception):
        """Shows the result of the check"""

        if isinstance(result, Exception):
            self.report = None
            stopped = 'Interrupted' in str(result)
            self.label_result.setText('The check was stopped.' if stopped else f'<b>The check failed:</b> {result}')
            return
        self.report = result
        rows = ', '.join(f'{table}: {info["rows"]:,} rows' for table, info in result['tables'].items())
        if result['ok']:
            self.label_result.setText(f'<b style="color: #2e9e44">Check passed:</b> every reading of the old tables is in the new table ({rows}).')
            self.button_delete.setEnabled(True)
        else:
            self.label_result.setText(f'<b style="color: #d03030">The old tables must not be deleted:</b> {DB.legacyPressureProblem(result)} ({rows})')

    def delete(self):
        """Asks and deletes the old tables in the background (checked again in the same transaction)"""

        if self.report is None or not self.report['ok']:
            return
        rows = sum(info['rows'] for info in self.report['tables'].values())
        answer = QMessageBox.question(
            self,
            'Delete old pressure tables?',
            f'Delete the old tables {", ".join(self.report["tables"])} with {rows:,} rows?\n\n'
            'Their readings are in the new table (checked). This cannot be undone, except with a backup from before.',
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        size = self.database.getSize()
        self._start(
            'Checking again and deleting, this takes about a minute...',
            self.database.deleteLegacyPressure,
            lambda result: self.deleted(result, size)
        )

    def deleted(self, result: dict | Exception, size_before: int):
        """Shows the result of the delete"""

        if isinstance(result, Exception):
            self.label_result.setText(f'<b>Nothing was deleted:</b> {result}')
            self.showTables()
            return
        self.report = None
        self.showTables()
        self.label_result.setText(
            '<p><b style="color: #2e9e44">The old pressure tables were deleted.</b></p>'
            f'<p>The database file stays at {sizeText(size_before)} for now: the free space is used for new data first. To make the file '
            'smaller, open <b>Backups...</b>, create a backup (a compact copy) and restore it.</p>'
        )

    def openBackups(self):
        """Opens the backups dialog"""

        if self.backups_function is not None:
            self.backups_function()

    def closeEvent(self, event: QCloseEvent):
        """A running check or delete keeps running (the main window waits for it when the program is closed)"""
        super().closeEvent(event)
