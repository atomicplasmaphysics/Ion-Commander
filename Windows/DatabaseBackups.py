from pathlib import Path
from typing import Callable


from PyQt6.QtCore import QThread, QUrl, pyqtSignal
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QPushButton, QTableWidget, QTableWidgetItem, QAbstractItemView, QHeaderView,
    QMessageBox, QCheckBox, QLabel, QProgressBar
)


from DB.db import DB
from DB.backup import DatabaseBackup, Backup, BackupCancelled, BackupError

from Utility.Dialogs import showMessageBox


def sizeText(size: float) -> str:
    """
    Returns the text of a file size

    :param size: size in bytes
    """

    for unit in ['B', 'kB', 'MB', 'GB', 'TB']:
        if size < 1024 or unit == 'TB':
            break
        size /= 1024
    return f'{size:.1f} {unit}'


class BackupWorker(QThread):
    """
    Runs a function in the background

    :param function: function to run
    :param args: arguments of function
    """

    result = pyqtSignal(object)

    def __init__(self, function: Callable, *args):
        super().__init__()
        self.function = function
        self.args = args

    def run(self):
        """Emits the return value of the function, or the exception if it failed"""

        try:
            self.result.emit(self.function(*self.args))
        except Exception as error:
            self.result.emit(error)


class DatabaseBackupsDialog(QDialog):
    """
    Dialog to create and restore backups of the database. Everything slow runs in the background, the logging continues meanwhile.

    :param database: database
    :param restored_function: called after the database was replaced by a backup
    """

    def __init__(self, database: DB, restored_function: Callable[[Path, Path], None]):
        super().__init__()
        self.setWindowTitle('Database backups')
        self.resize(720, 420)

        self.backup = DatabaseBackup(database)
        self.restored_function = restored_function
        self.worker: BackupWorker | None = None
        self.restore_source: Path | None = None
        self.backups: list[Backup] = []

        self.main_layout = QVBoxLayout()
        self.setLayout(self.main_layout)

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(['Date', 'Size', 'File'])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.table.itemSelectionChanged.connect(self.updateButtons)
        self.main_layout.addWidget(self.table)

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setVisible(False)
        self.main_layout.addWidget(self.progress_bar)

        self.status_label = QLabel('')
        self.status_label.setWordWrap(True)
        self.main_layout.addWidget(self.status_label)

        self.buttons_hbox = QHBoxLayout()
        self.main_layout.addLayout(self.buttons_hbox)

        self.button_create = QPushButton('Create backup')
        self.button_create.setToolTip('Copies the database into the backup folder. The logging continues meanwhile')
        self.button_create.clicked.connect(self.createBackup)
        self.buttons_hbox.addWidget(self.button_create)

        self.checkbox_compress = QCheckBox('As zip file')
        self.checkbox_compress.setToolTip('Compresses the backup: the file gets about a third smaller, but this takes several times longer')
        self.buttons_hbox.addWidget(self.checkbox_compress)

        self.button_restore = QPushButton('Restore...')
        self.button_restore.setToolTip('Replaces the database by the selected backup. The current database is kept in the backup folder')
        self.button_restore.clicked.connect(self.restoreBackup)
        self.buttons_hbox.addWidget(self.button_restore)

        self.button_cancel = QPushButton('Cancel')
        self.button_cancel.setToolTip('Stops the running backup, the database in use does not change')
        self.button_cancel.clicked.connect(self.cancel)
        self.buttons_hbox.addWidget(self.button_cancel)

        self.buttons_hbox.addStretch(1)

        self.button_folder = QPushButton('Open folder')
        self.button_folder.setToolTip('Opens the backup folder in the file explorer (e.g. to delete old backups or to copy them to another disk)')
        self.button_folder.clicked.connect(self.openFolder)
        self.buttons_hbox.addWidget(self.button_folder)

        self.updateTable()

    def isBusy(self) -> bool:
        """Returns if a backup or a restore is running"""
        return self.worker is not None

    def cancelAndWait(self):
        """Stops the running backup or restore and waits until it stopped (e.g. when the application is closed)"""

        if self.worker is not None:
            self.backup.cancel()
            self.worker.wait()

    def openFolder(self):
        """Opens the backup folder in the file explorer"""

        self.backup.folder.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.backup.folder)))

    def updateTable(self):
        """Shows all backups, newest first"""

        self.backups = self.backup.list()
        self.table.setRowCount(0)
        for backup in self.backups:
            row = self.table.rowCount()
            self.table.insertRow(row)
            texts = (
                f'{backup.time:%Y-%m-%d %H:%M:%S}',
                sizeText(backup.size),
                str(backup.path.relative_to(self.backup.folder))
            )
            for column, text in enumerate(texts):
                self.table.setItem(row, column, QTableWidgetItem(text))
        self.table.resizeColumnsToContents()
        self.updateButtons()

    def selectedBackup(self) -> Backup | None:
        """Returns the selected backup"""

        row = self.table.currentRow()
        return self.backups[row] if self.table.selectedItems() and 0 <= row < len(self.backups) else None

    def updateButtons(self):
        """Enables the buttons that can be used now"""

        busy = self.isBusy()
        self.button_create.setEnabled(not busy)
        self.checkbox_compress.setEnabled(not busy)
        self.button_restore.setEnabled(not busy and self.selectedBackup() is not None)
        self.button_cancel.setEnabled(busy)
        self.progress_bar.setVisible(busy)

    def _start(self, text: str, finished_function: Callable, function: Callable, *args):
        """
        Runs a function in the background

        :param text: text that is shown meanwhile
        :param finished_function: called with the result of the function
        :param function: function to run
        :param args: arguments of function
        """

        self.status_label.setText(text)

        def finished(result: object):
            """The background work is done"""

            self.worker.wait()
            self.worker = None
            finished_function(result)
            self.updateButtons()

        self.worker = BackupWorker(function, *args)
        self.worker.result.connect(finished)
        self.worker.start()
        self.updateButtons()

    def _failed(self, title: str, error: Exception):
        """
        Shows what went wrong

        :param title: title of message box
        :param error: error
        """

        if isinstance(error, BackupCancelled):
            self.status_label.setText('Cancelled, nothing was changed.')
            return
        self.status_label.setText(f'{title} {error}')
        showMessageBox(
            None,
            QMessageBox.Icon.Critical,
            title,
            'Nothing was changed, the current database is still used.',
            str(error)
        )

    def createBackup(self):
        """Creates a backup in the background"""

        def created(result: Path | Exception):
            """Shows the created backup or the error"""

            if isinstance(result, Exception):
                self._failed('Backup failed!', result)
                return
            self.status_label.setText(f'Backup created and checked: {result.name} ({sizeText(result.stat().st_size)})')
            self.updateTable()

        self._start(
            'Creating backup, the logging continues meanwhile...',
            created,
            self.backup.create,
            self.checkbox_compress.isChecked()
        )

    def cancel(self):
        """Cancels the running backup"""

        self.status_label.setText('Cancelling...')
        self.backup.cancel()

    def restoreBackup(self):
        """Replaces the database by the selected backup after asking. The backup is prepared and checked in the background"""

        backup = self.selectedBackup()
        if backup is None:
            return

        answer = QMessageBox.question(
            self,
            'Restore backup',
            f'Replace the database by this backup?\n\n{backup.path.name}\nfrom {backup.time:%Y-%m-%d %H:%M:%S}\n\nEverything logged after this backup will not be in the database anymore. The current database is not deleted, it is moved into the backup folder and also listed here.',
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No
        )
        if answer != QMessageBox.StandardButton.Yes:
            return

        self.restore_source = backup.path
        self._start(
            'Preparing and checking the backup, the current database is not touched yet...',
            self.restorePrepared,
            self.backup.prepareRestore,
            backup.path
        )

    def restorePrepared(self, result: Path | Exception):
        """
        The backup is prepared: replaces the database (quick, in the thread that uses the database)

        :param result: path of the prepared file or the error
        """

        if isinstance(result, Exception):
            self._failed('Restore failed!', result)
            return

        try:
            saved_path = self.backup.finishRestore(result)
        except (BackupError, OSError) as error:
            self._failed('Restore failed!', error)
            self.updateTable()
            return

        self.status_label.setText(f'Restored {self.restore_source.name}. The previous database is now {saved_path.name}.')
        self.updateTable()
        self.restored_function(self.restore_source, saved_path)
