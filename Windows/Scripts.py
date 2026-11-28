from __future__ import annotations
from typing import TYPE_CHECKING
from datetime import datetime
from pathlib import Path
from time import monotonic


from os import makedirs
from os.path import join, exists, abspath


from PyQt6.QtWidgets import (
    QSplitter, QWidget, QBoxLayout, QVBoxLayout, QPushButton, QLabel, QInputDialog, QMessageBox, QToolBar, QProgressBar,
    QHBoxLayout, QSizePolicy
)
from PyQt6.QtCore import Qt, QTimer, QUrl
from PyQt6.QtGui import QDesktopServices, QCloseEvent


from Config.GlobalConf import GlobalConf, DefaultParams
from Config.StylesConf import Colors

from Socket.ScriptServer import ScriptServer, CommandQueue, formatDuration, dryRun, stepCommands, isWaitUntil, isControl

from Utility.AutoReconnect import EventLog
from Utility.Layouts import IconButton, TabWidget, VBoxTitleLayout, FilesList, FileEditor, FilePath
from Utility.FileDialogs import selectFolderDialog
from Utility.Icons import getIcon
from Utility.ScriptEditor import ScriptEditor, ScriptCatalog, FindReplaceBar

if TYPE_CHECKING:
    from Windows.Main import MainWindow


class ScriptsWindow(TabWidget):
    """
    Widget for scripts to run

    :param parent: parent widget
    """

    def __init__(self, parent: MainWindow):
        super().__init__(parent)

        self.main_layout = QBoxLayout(QBoxLayout.Direction.TopToBottom)
        self.setLayout(self.main_layout)

        self.path_scripts = DefaultParams.script_folder
        self.extension_scripts = DefaultParams.script_extension
        self.scripts: list[str] = []
        makedirs(abspath(self.path_scripts), exist_ok=True)

        self.script_server: ScriptServer | None = None
        # name and start (monotonic) of the running script (for the events)
        self.script_run_name = ''
        self.script_run_start = 0.

        # SPLITTER
        self.splitter = QSplitter()
        self.splitter.setChildrenCollapsible(False)
        self.main_layout.addWidget(self.splitter)

        # SCRIPT SELECTION
        self.script_selection_vbox = VBoxTitleLayout('Script Selection', parent=self, add_stretch=True)
        self.script_selection_group_vbox = QVBoxLayout()

        # Add script and update
        self.script_add_update_hbox = QHBoxLayout()
        self.script_add_update_hbox.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        self.script_selection_group_vbox.addLayout(self.script_add_update_hbox)

        # New script button
        self.script_new_button = QPushButton('Add new Script')
        self.script_new_button.setToolTip('Add a new script')
        self.script_new_button.pressed.connect(self.addNewScript)
        self.script_add_update_hbox.addWidget(self.script_new_button, alignment=Qt.AlignmentFlag.AlignHCenter)

        # Update button
        self.script_update_button = IconButton()
        self.script_update_button.setIcon(getIcon('refresh.svg'))
        self.script_update_button.setToolTip('Update list')
        self.script_add_update_hbox.addWidget(self.script_update_button, alignment=Qt.AlignmentFlag.AlignHCenter)

        # Scripts grid
        self.script_selection_list = FilesList(folder=self.path_scripts, extensions=self.extension_scripts)
        self.script_selection_list.setToolTip(f'Scripts in the folder "{self.path_scripts}" - select one to edit it')
        self.script_selection_group_vbox.addWidget(self.script_selection_list)
        self.script_selection_list.currentRowChanged.connect(self.editScript)

        self.script_update_button.pressed.connect(self.script_selection_list.listFiles)

        # Add a parent to the basic_control_vbox and add that to the splitter
        self.script_selection_vbox_parent = QWidget(self)
        self.script_selection_vbox.setBodyLayout(self.script_selection_group_vbox)
        self.script_selection_vbox_parent.setLayout(self.script_selection_vbox)
        self.splitter.addWidget(self.script_selection_vbox_parent)

        # SCRIPT EDITOR
        self.script_editor_vbox = VBoxTitleLayout('Script Editor', parent=self, add_stretch=True)
        self.script_editor_group_vbox = QVBoxLayout()

        self.script_splitter = QSplitter(Qt.Orientation.Vertical)
        self.script_splitter.setChildrenCollapsible(False)
        self.script_editor_group_vbox.addWidget(self.script_splitter)

        # Top part
        self.script_editor_top_vbox = QVBoxLayout()
        self.script_editor_top_vbox_parent = QWidget(self)
        self.script_editor_top_vbox_parent.setLayout(self.script_editor_top_vbox)
        self.script_splitter.addWidget(self.script_editor_top_vbox_parent)

        # Headline
        self.script_selected_headline = QLabel('Selected script: None')
        self.script_editor_top_vbox.addWidget(self.script_selected_headline, alignment=Qt.AlignmentFlag.AlignHCenter)

        # Text editor (syntax highlighting, autocomplete of the devices and their functions, see <setDevices>)
        self.script_editor = ScriptEditor(readonly=False)
        self.script_editor_path = ''
        self.script_editor.setDisabled(True)
        self.script_editor.setToolTip('Select script first to edit')
        self.script_editor_top_vbox.addWidget(self.script_editor)

        # find/replace below the editor (Ctrl+F / Ctrl+H in the editor)
        self.find_bar = FindReplaceBar(self.script_editor)
        self.script_editor.find_requested.connect(self.find_bar.showBar)
        self.script_editor_top_vbox.addWidget(self.find_bar)

        # changes of the open file outside of the GUI (other editor, git): text and modification time of the file as
        # loaded/saved, checked every second
        self.script_file_text: str | None = None
        self.script_file_mtime: float | None = None
        self.script_file_asking = False
        self.script_file_timer = QTimer(self)
        self.script_file_timer.setInterval(1000)
        self.script_file_timer.timeout.connect(self.checkScriptFile)
        self.script_file_timer.start()

        # syntax check and duration estimate while editing (debounced)
        self.script_check_timer = QTimer(self)
        self.script_check_timer.setSingleShot(True)
        self.script_check_timer.setInterval(300)
        self.script_check_timer.timeout.connect(self.checkScript)
        self.script_editor.textChanged.connect(self.script_check_timer.start)

        # Bottom part
        self.script_editor_bottom_vbox = QVBoxLayout()
        self.script_editor_bottom_vbox_parent = QWidget(self)
        self.script_editor_bottom_vbox_parent.setLayout(self.script_editor_bottom_vbox)
        self.script_splitter.addWidget(self.script_editor_bottom_vbox_parent)

        # Run script toolbar
        self.toolbar = QToolBar()
        self.toolbar.setFloatable(False)
        self.toolbar.setMovable(False)
        self.toolbar.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.toolbar.toggleViewAction().setEnabled(False)
        self.script_editor_bottom_vbox.addWidget(self.toolbar)

        # Run script toolbar: start
        self.script_action_run = self.toolbar.addAction(getIcon('play.svg'), 'Run')
        self.script_action_run.setToolTip('<b>Run</b> the current selected script')
        self.script_action_run.triggered.connect(lambda: self.runScript())

        # Run script toolbar: dry run
        self.script_action_dry_run = self.toolbar.addAction(getIcon('list-checks.svg'), 'Dry run')
        self.script_action_dry_run.setToolTip('<b>Dry run</b>: lists all steps of the script with their planned start time in the output below.<br>Nothing is sent to the devices. Commands with an unknown function or wrong arguments are marked.')
        self.script_action_dry_run.triggered.connect(lambda: self.dryRunScript())

        # Run script toolbar: abort
        self.script_action_abort = self.toolbar.addAction(getIcon('abort.svg'), 'Abort')
        self.script_action_abort.setToolTip('<b>Abort</b> the currently running script')
        self.script_action_abort.setEnabled(False)
        self.script_action_abort.triggered.connect(lambda: self.abortScript())

        # Run script toolbar: progress bar (planned time, with the time until the next step and the remaining time)
        self.script_run_progress = QProgressBar(self)
        self.script_run_progress.setToolTip('Progress of the script (planned time): executed steps, time until the next step and remaining time.\nThe real duration is longer if commands take longer than the interval.')
        self.script_run_progress.setMinimumWidth(150)
        self.script_run_progress.setMaximumWidth(600)
        self.script_run_progress.setTextVisible(True)
        self.toolbar.addWidget(self.script_run_progress)
        self.progress_timer = QTimer(self)
        self.progress_timer.setInterval(200)
        self.progress_timer.timeout.connect(self.updateProgress)

        # Run script toolbar: number of steps and planned duration of the selected script, or the error of the script
        self.script_info = QLabel()
        self.script_info.setToolTip('Syntax check of the script: number of steps and planned duration, or the first error')
        self.script_info.setContentsMargins(10, 0, 0, 0)
        # a long error must not widen the window (the full text is in the tooltip), but the label takes the free space
        self.script_info.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.script_info.setMinimumWidth(80)
        self.toolbar.addWidget(self.script_info)

        # Output folder for the results (CSV) and the output (log) of every run
        self.output_hbox = QHBoxLayout()
        self.script_editor_bottom_vbox.addLayout(self.output_hbox)
        self.output_label = QLabel('Output folder:')
        self.output_hbox.addWidget(self.output_label)
        self.output_folder = FilePath(
            placeholder='Folder for the results and logs of the scripts',
            function=self.selectOutputFolder
        )
        self.output_folder.setToolTip('Every run writes <script>_<date>_<time>.csv (every command and its answer, PRINT texts) and\n<script>_<date>_<time>.log (the output below) into this folder')
        default_folder = str(Path(self.path_scripts) / 'results')
        self.output_folder.setPath(GlobalConf.settings.value(self.output_folder_name, defaultValue=default_folder, type=str))
        self.output_hbox.addWidget(self.output_folder)
        self.output_open_button = IconButton()
        self.output_open_button.setIcon(getIcon('open_external.svg'))
        self.output_open_button.setToolTip('Open output: opens the output folder with the results and logs of the scripts in the file explorer')
        self.output_open_button.clicked.connect(self.openOutputFolder)
        self.output_hbox.addWidget(self.output_open_button)

        # Script output
        self.script_output = FileEditor(self, line_numbering=False, highlighting=False)
        self.script_output.setToolTip('Output (log) of the running script')
        self.script_output.setPlaceholderText('Output of the script is here')
        self.script_editor_bottom_vbox.addWidget(self.script_output)

        # Stretch to bottom
        self.script_editor_group_vbox.setAlignment(Qt.AlignmentFlag.AlignTop)

        # Add a parent to the basic_control_vbox and add that to the splitter
        self.script_editor_vbox_parent = QWidget(self)
        self.script_editor_vbox.setBodyLayout(self.script_editor_group_vbox)
        self.script_editor_vbox_parent.setLayout(self.script_editor_vbox)
        self.splitter.addWidget(self.script_editor_vbox_parent)

        # Division between columns
        self.splitter.setStretchFactor(0, 20)
        self.splitter.setStretchFactor(1, 80)

        # set up editor
        self.editScript(self.script_selection_list.currentRow())

    output_folder_name = 'script_output_folder'

    def setDevices(self, devices: dict[str, type]):
        """
        Devices of the CommandServer for the script editor (autocomplete, highlighting, check of the function names)

        :param devices: {device name: connection class}, e.g. {'PSU': ISEGConnection}
        """

        self.script_editor.setCatalog(ScriptCatalog(devices))
        self.checkScript()

    def selectOutputFolder(self) -> str | None:
        """Folder dialog for the output folder (None if cancelled), the folder is remembered"""

        folder = selectFolderDialog(
            self,
            'Select the output folder for the results and logs of the scripts',
            self.output_folder.path or None
        )
        if not folder:
            return None
        GlobalConf.settings.setValue(self.output_folder_name, folder)
        return folder

    def openOutputFolder(self):
        """Opens the output folder in the file explorer (it does not exist before the first run)"""

        folder = Path(self.output_folder.path or Path(self.path_scripts) / 'results').resolve()
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            GlobalConf.logger.warning(f'Output folder "{folder}" could not be created because of: {error}')
            self.writeStatusBar(f'Output folder "{folder}" could not be created')
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def addNewScript(self):
        """Add new script"""

        new_name, ok = QInputDialog.getText(self, 'Create new script', 'Name:')
        if ok and new_name:
            if not new_name.endswith(f'.{self.extension_scripts}'):
                new_name += f'.{self.extension_scripts}'

            new_path = join(self.path_scripts, new_name)

            if exists(new_path):
                QMessageBox.warning(self, 'Error', 'File with this name already exists!')
                return

            try:
                with open(new_path, 'w', encoding=DefaultParams.script_encoding) as _:
                    self.writeStatusBar(f'Script file "{new_path}" generated successfully')
                self.script_selection_list.selected_file = new_name
                self.script_selection_list.listFiles()

            except FileNotFoundError:
                self.writeStatusBar(f'Script file "{new_path}" could not be generated')

    def saveScript(self):
        """
        Saves the script in the editor to its file (the editor keeps the file), only if it was edited: an unchanged
        editor would overwrite changes of the file made outside of the GUI (e.g. a git update of the example script
        while the GUI was running)
        """

        if not self.script_editor_path or not self.script_editor.document().isModified():
            return

        try:
            text = self.script_editor.toPlainText()
            with open(self.script_editor_path, 'w', encoding='utf-8') as file:
                file.write(text)
            self.script_editor.document().setModified(False)
            self.rememberScriptFile(self.script_editor_path, text)
        except (FileNotFoundError, FileExistsError, OSError) as error:
            GlobalConf.logger.warning(f'Script "{self.script_editor_path}" could not be saved because of: {error}')
            self.writeStatusBar(f'File "{self.script_editor_path}" could not be saved')

    def loadScript(self, script_path: str) -> bool:
        """Loads script from given path"""

        try:
            with open(script_path, 'r', encoding='utf-8') as file:
                text = file.read()
            self.script_editor.setPlainText(text)
            self.script_editor.document().setModified(False)
            self.rememberScriptFile(script_path, text)
            return True
        except (FileNotFoundError, FileExistsError, OSError) as error:
            GlobalConf.logger.warning(f'Script "{script_path}" could not be loaded because of: {error}')
            self.writeStatusBar(f'Error while loading script "{script_path}"')
            return False

    @staticmethod
    def fileTime(path: str) -> float | None:
        """Modification time of a file (None if it does not exist)"""
        try:
            return Path(path).stat().st_mtime
        except OSError:
            return None

    def rememberScriptFile(self, path: str, text: str):
        """Text and modification time of the open file after loading/saving (changes outside are compared with them)"""

        self.script_file_text = text
        self.script_file_mtime = self.fileTime(path)

    def checkScriptFile(self):
        """
        Called every second: if the open file was changed outside of the GUI, an unchanged editor reloads it; if the
        editor has unsaved changes, the user decides: reload (the changes in the editor are lost) or keep (the next
        save overwrites the file)
        """

        if not self.script_editor_path or self.script_file_asking or self.script_file_text is None:
            return
        mtime = self.fileTime(self.script_editor_path)
        if mtime is None or mtime == self.script_file_mtime:
            return
        path = self.script_editor_path
        try:
            with open(path, 'r', encoding='utf-8') as file:
                text = file.read()
        except (OSError, UnicodeDecodeError) as error:
            GlobalConf.logger.debug(f'Script "{path}" could not be read for the change check: {error}')
            return
        if text == self.script_file_text:
            # only touched (same content)
            self.script_file_mtime = mtime
            return

        name = Path(path).name
        if not self.script_editor.document().isModified():
            self.reloadScriptFile(text)
            self.writeStatusBar(f'Script "{name}" was changed outside of the program and reloaded')
            GlobalConf.logger.info(f'Script "{path}" was changed outside of the program and reloaded')
            return

        self.script_file_asking = True
        try:
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Icon.Warning)
            box.setWindowTitle('Script changed outside')
            box.setText(f'The script <b>{name}</b> was changed outside of the program, but the editor has unsaved changes.')
            box.setInformativeText('Reload: show the file, the changes in the editor are lost.<br>Keep: keep the text of the editor, the next save (e.g. Run) overwrites the file.')
            button_reload = box.addButton('Reload', QMessageBox.ButtonRole.DestructiveRole)
            button_keep = box.addButton('Keep', QMessageBox.ButtonRole.RejectRole)
            box.setDefaultButton(button_keep)
            box.setEscapeButton(button_keep)
            box.exec()
            # another script may have been selected meanwhile
            if path != self.script_editor_path:
                return
            if box.clickedButton() is button_reload:
                self.reloadScriptFile(text)
                GlobalConf.logger.info(f'Script "{path}" was changed outside of the program and reloaded, the changes in the editor were discarded')
            else:
                # the file stays as it is until the editor is saved, not asked again for this change
                self.script_file_text = text
                self.script_file_mtime = mtime
                GlobalConf.logger.info(f'Script "{path}" was changed outside of the program, the text of the editor was kept')
        finally:
            self.script_file_asking = False

    def reloadScriptFile(self, text: str):
        """Shows the new text of the open file (the cursor stays in its line if possible)"""

        line = self.script_editor.textCursor().blockNumber()
        scroll = self.script_editor.verticalScrollBar().value()
        self.script_editor.setPlainText(text)
        self.script_editor.document().setModified(False)
        self.rememberScriptFile(self.script_editor_path, text)
        document = self.script_editor.document()
        block = document.findBlockByNumber(min(line, document.blockCount() - 1))
        cursor = self.script_editor.textCursor()
        cursor.setPosition(block.position())
        self.script_editor.setTextCursor(cursor)
        self.script_editor.verticalScrollBar().setValue(scroll)

    def editScript(self, list_idx: int):
        """
        Script to edit

        :param list_idx: index of list
        """

        if list_idx < 0 or list_idx >= self.script_selection_list.count():
            self.script_editor.clear()
            self.script_selected_headline.setText('Selected script: None')
            self.script_editor.setDisabled(True)
            self.script_editor.setToolTip('Select script first to edit')
            self.script_editor_path = ''
            self.script_action_run.setDisabled(True)
            self.script_action_dry_run.setDisabled(True)
            self.script_action_abort.setDisabled(True)
            return

        name = self.script_selection_list.item(list_idx).data(100)

        self.saveScript()
        # the editor is cleared now, it must not be saved into the old file anymore
        self.script_editor_path = ''

        self.script_editor.clear()
        self.script_selected_headline.setText('Selected script: None')
        self.script_editor.setDisabled(True)
        self.script_editor.setToolTip('Select script first to edit')

        # open new script file
        script_path = str(join(self.path_scripts, f'{name}'))
        if not self.loadScript(script_path):
            return

        self.script_editor_path = script_path
        self.script_selected_headline.setText(f'Selected script: {name}')
        self.script_editor.setDisabled(False)
        self.script_editor.setToolTip('')
        self.script_action_run.setDisabled(False)
        self.script_action_dry_run.setDisabled(False)
        self.checkScript()

    def checkScript(self):
        """Syntax check of the script in the editor: shows the number of steps and the planned duration, or the error"""

        if not self.script_editor_path:
            self.script_info.setText('')
            self.script_editor.setError(0)
            return

        script = self.script_editor.toPlainText()
        queue = CommandQueue.parseScript(script)
        if queue.error:
            self.script_info.setText(queue.error)
            self.script_info.setToolTip(queue.error)
            self.script_info.setStyleSheet(f'color: {Colors.color_red}')
            self.script_editor.setError(queue.error_line, queue.error)
            return
        self.script_editor.setError(0)

        info = f'{len(queue.queue)} steps, about {formatDuration(queue.duration())}'
        tooltip = 'Number of steps and planned duration of the script\n(longer if commands take longer than the interval)'
        waits = sum(1 for step in queue.queue for command in stepCommands(step) if isWaitUntil(command))
        if waits:
            info += f' + {waits} WAIT_UNTIL'
            tooltip += '\nplus the time of the WAIT_UNTIL lines (they wait until their condition is true)'
        if any(isControl(command) for step in queue.queue for command in stepCommands(step)):
            tooltip += '\nwith every IF/ELSE block executed and no BREAK taken (shorter if blocks are skipped)'
        # the parser does not know the devices: unknown devices/functions and wrong arguments are only found here
        unknown = self.script_editor.catalog.checkScript(script)
        if unknown:
            info += f' - line {unknown[0][0]}: {unknown[0][1]}'
            if len(unknown) > 1:
                info += f' (+{len(unknown) - 1} more)'
            messages = '\n'.join(f'Line {line}: {message}' for line, message in unknown)
            tooltip += f'\n\nUnknown devices/functions or wrong arguments (the commands would fail):\n{messages}'
        self.script_info.setText(info)
        self.script_info.setToolTip(tooltip)
        self.script_info.setStyleSheet(f'color: {Colors.color_orange}' if unknown else '')

    def updateProgress(self):
        """Called by timer while a script runs: progress, time until the next step and remaining time"""

        if self.script_server is None:
            return

        index, steps, until_next, remaining = self.script_server.progressInfo()
        self.script_run_progress.setValue(self.script_server.progress())
        if index < steps:
            self.script_run_progress.setFormat(f'Step {index}/{steps}, next in {formatDuration(until_next)}, {formatDuration(remaining)} left')
        else:
            self.script_run_progress.setFormat(f'Step {steps}/{steps}, {formatDuration(remaining)} left')

    def dryRunScript(self):
        """Lists all steps of the script in the output without sending anything"""

        name = Path(self.script_editor_path).name if self.script_editor_path else 'script'
        queue = CommandQueue.parseScript(self.script_editor.toPlainText())
        self.script_output.clear()
        self.script_run_progress.setValue(0)
        self.script_run_progress.setFormat('%p%')
        if queue.error:
            self.script_output.setPlainText(f'Dry run of "{name}" not possible, the script has an error:\n{queue.error}')
            return
        catalog = self.script_editor.catalog
        lines, problems = dryRun(queue, None if catalog.isEmpty() else catalog.checkCall)
        self.script_output.setPlainText('\n'.join([f'Script "{name}"'] + lines))
        problems_text = f', {problems} commands with a problem' if problems else ''
        self.writeStatusBar(f'Dry run of "{name}": {len(queue.queue)} steps{problems_text}')

    def disableWidgets(self, state: bool):
        """Disables needed widgets"""

        self.script_selection_list.setDisabled(state)
        self.script_editor.setDisabled(state)
        self.output_folder.setDisabled(state)

        self.script_action_run.setDisabled(state)
        self.script_action_dry_run.setDisabled(state)
        self.script_action_abort.setEnabled(state)

        self.script_update_button.setDisabled(state)
        self.script_new_button.setDisabled(state)

    def runScript(self):
        """Run the given script"""

        self.saveScript()
        self.disableWidgets(True)

        self.script_run_progress.setValue(0)
        self.script_run_progress.setFormat('%p%')

        self.script_output.clear()

        script_name = Path(self.script_editor_path).stem if self.script_editor_path else 'script'
        output_folder = Path(self.output_folder.path or Path(self.path_scripts) / 'results')
        results_file = output_folder / f'{script_name}_{datetime.now():%Y%m%d_%H%M%S}.csv'

        try:
            # known data elements (e.g. mean, std, n of ELECTROMETER:readAverage) get their own columns in the CSV
            self.script_server = ScriptServer(
                self.script_editor.toPlainText(),
                results_file=results_file,
                result_elements=self.script_editor.catalog.resultElements
            )
            log_name = results_file.with_suffix('.log').name
            self.script_output.appendPlainText(f'Results (every command and its answer) are written to "{results_file.resolve()}", the output to "{log_name}"')
            self.script_output.appendPlainText(
                f'{len(self.script_server.command_queue.queue)} steps, planned duration {formatDuration(self.script_server.duration())}'
            )
            self.script_server.log.connect(self.processLogScript)
            self.script_server.finish.connect(self.processFinishScript)
            self.script_run_progress.setToolTip('')
            self.script_server.start()
            self.progress_timer.start()

        except (ValueError, ConnectionError, ConnectionRefusedError) as error:
            self.script_output.setPlainText(str(error))
            self.abortScript()
            EventLog.log('Scripts', 'script_start_failed', f'"{script_name}" could not be started: {error}')
            return

        self.script_run_name = script_name
        self.script_run_start = monotonic()
        steps = len(self.script_server.command_queue.queue)
        planned = formatDuration(self.script_server.duration())
        EventLog.log(
            'Scripts',
            'script_start',
            f'"{script_name}" started: {steps} steps, planned {planned}, results "{results_file.name}"',
            steps
        )

    def abortScript(self):
        """Abort the script"""

        self.progress_timer.stop()

        # stop script server
        if self.script_server is not None:
            if self.script_server.isRunning():
                index, steps, _, _ = self.script_server.progressInfo()
                duration = monotonic() - self.script_run_start
                EventLog.log(
                    'Scripts',
                    'script_aborted',
                    f'"{self.script_run_name}" aborted after {formatDuration(duration)} at step {index}/{steps}',
                    duration
                )
            self.script_server.stop()
            self.script_server = None

        self.disableWidgets(False)

        self.script_run_progress.setValue(0)
        self.script_run_progress.setFormat('%p%')

    def processFinishScript(self):
        """Processes finished script"""

        self.progress_timer.stop()
        self.disableWidgets(False)

        duration = monotonic() - self.script_run_start
        # the script stopped by itself (WAIT_UNTIL timeout, a variable without value, ...)
        error = self.script_server.worker.error if self.script_server is not None else ''
        if error:
            self.script_run_progress.setFormat('Stopped (see output)')
            self.script_run_progress.setToolTip(error)
            EventLog.log(
                'Scripts',
                'script_stopped',
                f'"{self.script_run_name}" stopped after {formatDuration(duration)}: {error}',
                duration
            )
            return

        self.script_run_progress.setValue(100)
        self.script_run_progress.setFormat('Finished')
        EventLog.log(
            'Scripts',
            'script_finished',
            f'"{self.script_run_name}" finished after {formatDuration(duration)}',
            duration
        )

    def processLogScript(self, log: str):
        """Processes the log messages of the script running"""

        self.script_output.appendPlainText(log)

    def closeEvent(self, event: QCloseEvent):
        """Save current script editor"""

        self.abortScript()
        self.saveScript()
