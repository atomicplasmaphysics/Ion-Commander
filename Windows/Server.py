from __future__ import annotations
from typing import TYPE_CHECKING
from datetime import datetime
from pathlib import Path


from PyQt6.QtCore import Qt, QTimer, QUrl
from PyQt6.QtGui import QDesktopServices, QCloseEvent
from PyQt6.QtWidgets import (
    QVBoxLayout, QHBoxLayout, QGridLayout, QLabel, QPushButton, QGroupBox, QMessageBox, QTableWidget, QTableWidgetItem,
    QHeaderView, QPlainTextEdit, QInputDialog, QLineEdit, QAbstractItemView
)


from Config.GlobalConf import GlobalConf, DefaultParams
from Config.StylesConf import Colors

from Socket.CommandServer import CommandServer, AccessMode, hashPassword

from Utility.Layouts import TabWidget, ComboBox, IndicatorLedButton, IndicatorLed, IconButton
from Utility.AutoReconnect import EventLog
from Utility.Dialogs import showMessageBox
from Utility.Icons import getIcon

if TYPE_CHECKING:
    from Windows.Main import MainWindow


# folder of the command logs (next to the log of the GUI)
COMMAND_LOG_FOLDER = Path(__file__).resolve().parents[1] / DefaultParams.logging_folder / DefaultParams.logging_log_folder


class ServerWindow(TabWidget):
    """
    Tab of the CommandServer: status and restart, access of external clients (read only, password), connected clients,
    the commands and answers and optionally a log file of the commands of external clients

    :param parent: main window
    :param server: the CommandServer of the GUI
    """

    # lines in the list of the commands
    max_command_lines = 1000

    def __init__(self, parent: MainWindow, server: CommandServer):
        super().__init__(parent)

        self.server = server
        self.server.command_logged.connect(self.commandLogged)

        self.main_layout = QVBoxLayout(self)
        self.main_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.setLayout(self.main_layout)

        self.top_hbox = QHBoxLayout()
        self.top_hbox.setAlignment(Qt.AlignmentFlag.AlignLeft)
        self.main_layout.addLayout(self.top_hbox)

        # Server
        self.server_group_box = QGroupBox('Server')
        self.top_hbox.addWidget(self.server_group_box, alignment=Qt.AlignmentFlag.AlignTop)
        self.server_grid = QGridLayout()
        self.server_group_box.setLayout(self.server_grid)

        self.indicator_running = IndicatorLed(off_color=Colors.color_red)
        self.indicator_running.setToolTip('Green if the CommandServer is running')
        self.status_running = QLabel('')
        self.status_running.setToolTip('State of the CommandServer')
        self.button_restart = QPushButton('Restart')
        self.button_restart.setIcon(getIcon('refresh.svg'))
        self.button_restart.setToolTip('Stops the CommandServer and starts it again with host, port and number of clients of the preferences.\nAll connections are closed: running scripts stop and external clients must connect again.')
        self.button_restart.clicked.connect(self.restartServer)
        self.server_grid.addWidget(QLabel('State'), 0, 0)
        self.server_grid.addWidget(self.indicator_running, 0, 1)
        self.server_grid.addWidget(self.status_running, 0, 2)
        self.server_grid.addWidget(self.button_restart, 0, 3)

        self.status_address = QLabel('')
        self.status_address.setToolTip('Host and port the clients connect to (Settings > Preferences... > CommandServer, applied with "Restart")')
        self.status_address.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.server_grid.addWidget(QLabel('Address'), 1, 0)
        self.server_grid.addWidget(self.status_address, 1, 2, 1, 2)

        self.status_since = QLabel('')
        self.status_since.setToolTip('Time of the last start of the CommandServer')
        self.server_grid.addWidget(QLabel('Running since'), 2, 0)
        self.server_grid.addWidget(self.status_since, 2, 2, 1, 2)

        self.status_devices = QLabel(', '.join(self.server.devices))
        self.status_devices.setToolTip('Device names of the commands, e.g. PSU:measureVoltage(0) (COMMANDSERVER.md)')
        self.server_grid.addWidget(QLabel('Devices'), 3, 0)
        self.server_grid.addWidget(self.status_devices, 3, 2, 1, 2)

        # Access
        self.access_group_box = QGroupBox('Access of external clients')
        self.access_group_box.setToolTip('The scripts of the Scripts tab always have full access')
        self.top_hbox.addWidget(self.access_group_box, alignment=Qt.AlignmentFlag.AlignTop)
        self.access_grid = QGridLayout()
        self.access_group_box.setLayout(self.access_grid)

        self.combobox_access = ComboBox(
            entries=[mode.value for mode in AccessMode],
            entries_save=list(AccessMode),
            tooltips=[
                'Every function of the devices can be called',
                'Only functions that read: get..., read..., measure..., is..., ...Get (laser); everything else is answered with state 5',
                'Reading for everybody; all functions after "LOGIN <password>" (CommandClient.login), only for that connection',
            ]
        )
        self.combobox_access.setCurrentIndex(list(AccessMode).index(self.server.access))
        self.combobox_access.setToolTip('Which functions external clients (other programs, other PCs) may call')
        self.combobox_access.currentIndexChanged.connect(self.accessChanged)
        self.access_grid.addWidget(QLabel('Access'), 0, 0)
        self.access_grid.addWidget(self.combobox_access, 0, 1)

        self.button_password = QPushButton('Set password...')
        self.button_password.setToolTip('Password for the access "Password" (only a hash is stored, empty: no password)')
        self.button_password.clicked.connect(self.setPassword)
        self.status_password = QLabel('')
        self.access_grid.addWidget(self.button_password, 1, 0)
        self.access_grid.addWidget(self.status_password, 1, 1)

        # Logging
        self.logging_group_box = QGroupBox('Logging')
        self.top_hbox.addWidget(self.logging_group_box, alignment=Qt.AlignmentFlag.AlignTop)
        self.logging_grid = QGridLayout()
        self.logging_group_box.setLayout(self.logging_grid)

        self.button_log_commands = IndicatorLedButton(
            'Log commands of external clients',
            initial_state=GlobalConf.settings.value(GlobalConf.cs_log_commands_name, defaultValue=False, type=bool)
        )
        self.button_log_commands.setToolTip(f'Writes every command and answer of external clients into a file per day:\n"{COMMAND_LOG_FOLDER / "commandserver_<date>.log"}"\n(not the scripts of the Scripts tab, they have their own results and log files)')
        self.button_log_commands.clicked.connect(self.logCommandsToggled)
        self.button_log_folder = IconButton()
        self.button_log_folder.setIcon(getIcon('open.svg'))
        self.button_log_folder.setToolTip('Opens the folder of the command logs')
        self.button_log_folder.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(COMMAND_LOG_FOLDER))))
        self.logging_grid.addWidget(self.button_log_commands, 0, 0)
        self.logging_grid.addWidget(self.button_log_folder, 0, 1)

        self.button_show_scripts = IndicatorLedButton('Show the commands of scripts', initial_state=False)
        self.button_show_scripts.setToolTip('Also show the commands and answers of the scripts of the Scripts tab in the list below (many lines)')
        self.logging_grid.addWidget(self.button_show_scripts, 1, 0)

        # Clients
        self.clients_group_box = QGroupBox('Connected clients')
        self.main_layout.addWidget(self.clients_group_box)
        self.clients_vbox = QVBoxLayout()
        self.clients_group_box.setLayout(self.clients_vbox)

        self.table_clients = QTableWidget(0, 6)
        self.table_clients.setHorizontalHeaderLabels(['Client', 'Type', 'Connected since', 'Commands', 'Access', 'Last command'])
        self.table_clients.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table_clients.horizontalHeader().setStretchLastSection(True)
        self.table_clients.verticalHeader().setVisible(False)
        self.table_clients.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table_clients.setToolTip('Connections to the CommandServer (scripts of the Scripts tab and external clients)')
        self.table_clients.setMaximumHeight(160)
        self.clients_vbox.addWidget(self.table_clients)

        # Commands
        self.commands_group_box = QGroupBox('Commands and answers')
        self.main_layout.addWidget(self.commands_group_box, stretch=1)
        self.commands_vbox = QVBoxLayout()
        self.commands_group_box.setLayout(self.commands_vbox)

        self.text_commands = QPlainTextEdit()
        self.text_commands.setReadOnly(True)
        self.text_commands.setMaximumBlockCount(self.max_command_lines)
        self.text_commands.setToolTip(f'The last {self.max_command_lines} commands (">") and answers ("<") since the start of the GUI')
        self.commands_vbox.addWidget(self.text_commands)

        self.update_timer = QTimer()
        self.update_timer.setInterval(1000)
        self.update_timer.timeout.connect(self.updateStatus)
        self.update_timer.start()
        self.updateStatus()
        self.updatePasswordStatus()

    @staticmethod
    def savedAccess() -> AccessMode:
        """Returns the stored access of external clients (full access if none is stored)"""

        name = GlobalConf.settings.value(GlobalConf.cs_access_name, defaultValue=AccessMode.FULL.name, type=str)
        return AccessMode[name] if name in AccessMode.__members__ else AccessMode.FULL

    @staticmethod
    def savedPasswordHash() -> str:
        """Returns the stored "salt:hash" of the password ('' if none is set)"""
        return GlobalConf.settings.value(GlobalConf.cs_password_name, defaultValue='', type=str)

    def updateStatus(self):
        """Shows the state of the server and the connected clients"""

        server = self.server
        self.indicator_running.setValue(server.is_running)
        if server.is_running:
            self.status_running.setText('Running')
            self.status_running.setStyleSheet('')
            self.status_since.setText(f'{datetime.fromtimestamp(server.start_time):%Y-%m-%d %H:%M:%S}')
        else:
            self.status_running.setText(f'Not running ({server.last_error})' if server.last_error else 'Not running')
            self.status_running.setStyleSheet(f'color: {Colors.color_red}')
            self.status_since.setText('-')
        self.status_address.setText(f'{server.host}:{server.port}')

        clients = server.clientList()
        self.table_clients.setRowCount(len(clients))
        for row, client in enumerate(clients):
            access = server.clientAccess(client).value
            if client.logged_in:
                access += ' (logged in)'
            cells = [
                client.name,
                'Script (Scripts tab)' if client.script else 'External',
                f'{datetime.fromtimestamp(client.connected):%Y-%m-%d %H:%M:%S}',
                str(client.commands),
                access,
                client.last_command,
            ]
            for column, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if column == 5 and client.last_time:
                    item.setToolTip(f'{text}\nat {datetime.fromtimestamp(client.last_time):%H:%M:%S}')
                self.table_clients.setItem(row, column, item)

    def updatePasswordStatus(self):
        """Shows if a password is set (red if the access needs one and none is set)"""

        has_password = bool(self.server.password_hash)
        self.status_password.setText('Password set' if has_password else 'No password set')
        missing = self.server.access == AccessMode.PASSWORD and not has_password
        self.status_password.setStyleSheet(f'color: {Colors.color_red}' if missing else '')
        self.status_password.setToolTip('Without a password nobody can log in: external clients can only read' if missing else '')

    def accessChanged(self):
        """Access of external clients changed (applied immediately, also to connected clients; logged as event)"""

        access = self.combobox_access.getValue(save=True)
        if access == self.server.access:
            return
        self.server.access = access
        GlobalConf.settings.setValue(GlobalConf.cs_access_name, access.name)
        GlobalConf.settings.sync()
        EventLog.log('CommandServer', 'access_changed', f'Access of external clients: {access.value}')
        self.updatePasswordStatus()
        self.updateStatus()
        if access == AccessMode.PASSWORD and not self.server.password_hash:
            self.setPassword()

    def setPassword(self):
        """Asks for the password (twice), only its hash is stored; empty: no password"""

        password, ok = QInputDialog.getText(
            self,
            'CommandServer password',
            'Password for the access "Password" (empty: no password):',
            QLineEdit.EchoMode.Password
        )
        if not ok:
            return
        if password:
            repeated, ok = QInputDialog.getText(self, 'CommandServer password', 'Repeat the password:', QLineEdit.EchoMode.Password)
            if not ok:
                return
            if repeated != password:
                showMessageBox(self, QMessageBox.Icon.Warning, 'CommandServer password', 'The passwords are not the same, the password was not changed.')
                return
        self.server.password_hash = hashPassword(password) if password else ''
        GlobalConf.settings.setValue(GlobalConf.cs_password_name, self.server.password_hash)
        GlobalConf.settings.sync()
        EventLog.log('CommandServer', 'password_changed', 'Password of the CommandServer set' if password else 'Password of the CommandServer removed')
        self.updatePasswordStatus()

    def logCommandsToggled(self):
        """Logging of the commands of external clients switched on/off"""

        GlobalConf.settings.setValue(GlobalConf.cs_log_commands_name, self.button_log_commands.value())
        GlobalConf.settings.sync()

    def restartServer(self):
        """Restarts the server (asks first if clients are connected)"""

        clients = self.server.clientList()
        if clients:
            scripts = sum(client.script for client in clients)
            text = f'{len(clients)} client{"" if len(clients) == 1 else "s"} connected'
            if scripts:
                text += f', {scripts} of them running script{"" if scripts == 1 else "s"} (they stop)'
            _, answer = showMessageBox(
                self,
                QMessageBox.Icon.Question,
                'Restart CommandServer',
                f'Restart the CommandServer? {text}.',
                'All connections are closed, external clients must connect again.',
                standard_buttons=QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
            )
            if answer != QMessageBox.StandardButton.Yes:
                return

        running = self.server.restartServer(DefaultParams.cs_host, DefaultParams.cs_port, DefaultParams.cs_max_connections)
        EventLog.log('CommandServer', 'restarted', f'CommandServer restarted on {self.server.host}:{self.server.port}' if running else f'CommandServer restart failed: {self.server.last_error}')
        self.updateStatus()
        self.main_window.updateServerStatus()

    def commandLogged(self, client: str, direction: str, text: str, script: bool):
        """
        Shows a command or answer and writes it into the log file (external clients, if switched on)

        :param client: "host:port" of the client
        :param direction: '>' command, '<' answer
        :param text: command or answer
        :param script: the client is a script of the Scripts tab
        """

        now = datetime.now()
        line = f'{now:%H:%M:%S.%f}'[:-3] + f'  {client}{" (script)" if script else ""}  {direction} {text}'
        if not script or self.button_show_scripts.value():
            self.text_commands.appendPlainText(line)
        if script or not self.button_log_commands.value():
            return
        try:
            COMMAND_LOG_FOLDER.mkdir(parents=True, exist_ok=True)
            with open(COMMAND_LOG_FOLDER / f'commandserver_{now:%Y-%m-%d}.log', 'a', encoding='utf-8') as file:
                file.write(f'{now:%Y-%m-%d} {line}\n')
        except OSError as error:
            GlobalConf.logger.error(f'CommandServer: could not write the command log: {error}')

    def closeEvent(self, event: QCloseEvent):
        """Stops the update timer"""

        self.update_timer.stop()
        super().closeEvent(event)
