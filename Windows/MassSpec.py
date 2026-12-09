from __future__ import annotations
import math
import traceback
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Callable


import numpy as np
import pyqtgraph as pg

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QCloseEvent
from PyQt6.QtWidgets import (
    QSplitter, QWidget, QBoxLayout, QVBoxLayout, QHBoxLayout, QGridLayout, QGroupBox, QLabel, QPushButton, QComboBox,
    QSpinBox, QDoubleSpinBox, QLineEdit, QPlainTextEdit, QListWidget, QMessageBox, QTabWidget
)


from Config.GlobalConf import GlobalConf, DefaultParams
from Config.StylesConf import Colors

from Utility.Layouts import (
    TabWidget, VBoxTitleLayout, IndicatorLedButton, FilePath, ConnectionRow, CollapsibleGroupBox, DecimalDoubleSpinBox
)
from Utility.Dialogs import showMessageBox, IPDialog
from Utility.FileDialogs import selectFolderDialog
from Utility.ARISAnalysis import SPECIES, LeakGas, Peak, findPeaks, detectLeakGases, leakGasText

from Connection.ARIS import ARISConfig, ARISModel, jsNumber, isDefined

from Windows.MassSpecAnalysis import SavedSpectraVBoxLayout, arrangeLabels

if TYPE_CHECKING:
    from Windows.Main import MainWindow

# color of the labels of unassigned peaks
UNASSIGNED_COLOR = '#909090'


def levelAllowed(level: str) -> bool:
    """
    If a parameter or chart with this visible/editable level of the device config is shown/editable: the panel always
    uses the highest user level of dis.exe (admin), only 'none' is never shown/editable

    :param level: 'user', 'advanced', 'admin' or 'none'
    """
    return level in ('user', 'advanced', 'admin')


def formatValue(value: object, parameter: dict) -> str:
    """
    Value with the format and the unit of the config

    :param value: value of the state
    :param parameter: parameter of the config
    """

    if not isDefined(value):
        return '-'
    if parameter['type'] == 'select' and parameter.get('editable') == 'none':
        options = parameter.get('options', [])
        number = jsNumber(value)
        if math.isfinite(number) and number.is_integer() and 0 <= number < len(options):
            return f'{options[int(number)]} ({int(number)})'
        return str(value)
    if parameter['type'] != 'number':
        return str(value)
    number = jsNumber(value)
    if not math.isfinite(number):
        return str(value)
    style = parameter.get('format', {}).get('style', 'float')
    decimals = int(parameter.get('format', {}).get('decimals', 2))
    if style == 'int':
        text = f'{number:.0f}'
    elif style == 'scientific':
        text = f'{number:.{decimals}E}'
    else:
        text = f'{number:.{decimals}f}'
    unit = parameter.get('unit')
    return f'{text} {unit}' if unit else text


class ARISVBoxLayout(QVBoxLayout):
    """
    Panel of the ARIS mass spectrometer: direct UDP connection (without dis.exe), device state, measurement buttons, save
    folder and the messages of the session. The model (port of the dis.exe session) is updated every update interval of
    the config. Only one program can use the local port: dis.exe must be closed.
    """

    # after every update of the model
    state_updated = pyqtSignal()
    # pressure from the count rate in mbar (nan: no measurement, None: not connected)
    pressure_changed = pyqtSignal(object)
    # connected or disconnected: True if connected (commands and parameters are sent)
    connection_changed = pyqtSignal(bool)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.connected = False
        self.shown_messages = 0
        self.last_error = ''
        # returns (name, pressure in mbar) of the gauges of the pressure panel for the init dialog, set by the main window
        self.pressures_function: Callable[[], list[tuple[str, float]]] | None = None

        self.ip, self.port = self.savedAddress()
        self.model: ARISModel | None = None
        self.config_error = ''
        try:
            self.model = ARISModel(ARISConfig(), self.savedFolder(), (self.ipText(), self.port))
            self.model.setParameter('autosave', DefaultParams.aris_autosave)
        except (OSError, ValueError, KeyError) as error:
            self.config_error = f'The device config of the manufacturer could not be read: {error}'
            GlobalConf.logger.error(f'ARIS: {self.config_error}')
        try:
            self.savedFolder().mkdir(parents=True, exist_ok=True)
        except OSError as error:
            GlobalConf.logger.error(f'ARIS: save folder could not be created: {error}')

        self.update_timer = QTimer()
        self.update_timer.timeout.connect(self.updateLoop)
        if self.model is not None:
            self.update_timer.setInterval(int(self.model.config['updateInterval']))

        # Connection
        self.connection_group_box = QGroupBox('Connection')
        self.addWidget(self.connection_group_box)
        self.connection_grid = QGridLayout()
        self.connection_group_box.setLayout(self.connection_grid)

        self.connection_row = ConnectionRow('the ARIS', self.manualConnect, settings=self.connectionPreferences)
        self.connection_row.indicator.setToolTip('Green if the ARIS answers')
        self.connection_row.button.setToolTip('Connect to / disconnect from the ARIS (dis.exe must be closed, it uses the same port)')
        self.connection_row.button_settings.setToolTip(f'Set IP address and port of the ARIS (standard: {DefaultParams.toString(DefaultParams.aris_ip)}:{DefaultParams.aris_port})')
        self.label_address = QLabel(f'{self.ipText()}:{self.port}')
        self.label_address.setToolTip('IP address and port of the ARIS (change it with the settings button)')
        self.connection_grid.addWidget(self.connection_row.label, 0, 0)
        self.connection_grid.addWidget(self.connection_row.indicator, 0, 1)
        self.connection_grid.addWidget(self.label_address, 0, 2)
        self.connection_grid.addWidget(self.connection_row.button, 0, 3)
        self.connection_grid.addWidget(self.connection_row.button_settings, 0, 4)
        self.connection_grid.addWidget(self.connection_row.status, 0, 5)
        self.connection_grid.addWidget(self.connection_row.reading_age, 0, 6)
        self.connection_grid.setColumnStretch(5, 1)

        # Device (collapsed by default, the connection status shows errors)
        self.device_group_box = CollapsibleGroupBox('Device', expanded=False)
        self.addWidget(self.device_group_box)
        self.device_grid = QGridLayout()
        self.device_group_box.setContentLayout(self.device_grid)
        self.state_labels: dict[str, QLabel] = {}
        names = ['Device status', 'Ready', 'Status', 'Error', 'Limit message', 'Firmware', 'Device error']
        for row, name in enumerate(names):
            self.device_grid.addWidget(QLabel(name), row, 0)
            label = QLabel('-')
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self.device_grid.addWidget(label, row, 1)
            self.state_labels[name] = label
        self.device_grid.setColumnStretch(1, 1)

        # Measurement
        self.measurement_group_box = QGroupBox('Measurement')
        self.addWidget(self.measurement_group_box)
        self.measurement_vbox = QVBoxLayout()
        self.measurement_group_box.setLayout(self.measurement_vbox)
        self.buttons_grid = QGridLayout()
        self.measurement_vbox.addLayout(self.buttons_grid)

        self.button_init = QPushButton('Init')
        self.button_init.setToolTip('Switches on the high voltages and the filament (the pressure must be below 1E-4 mbar)')
        self.button_init.clicked.connect(self.init)
        self.button_start = QPushButton('Start')
        self.button_start.setToolTip('Starts a measurement with the mode and the parameters of the session')
        self.button_start.clicked.connect(lambda: self.run('Start', self.model.start))
        self.button_stop = QPushButton('Stop')
        self.button_stop.setToolTip('Stops the measurement')
        self.button_stop.clicked.connect(lambda: self.run('Stop', self.model.stop))
        self.button_clear = QPushButton('Clear')
        self.button_clear.setToolTip('Clears the spectrum, the history and the messages')
        self.button_clear.clicked.connect(lambda: self.run('Clear', self.model.clear))
        self.button_save = QPushButton('Save')
        self.button_save.setToolTip('Saves the session into the save folder (same format as dis.exe)')
        self.button_save.clicked.connect(self.save)
        self.button_shutdown = QPushButton('Shutdown')
        self.button_shutdown.setToolTip('Stops the measurement and switches off the high voltages and the filament')
        self.button_shutdown.setStyleSheet(f'QPushButton:enabled {{ color: {Colors.color_red} }}')
        self.button_shutdown.clicked.connect(self.shutdown)
        buttons = [
            self.button_init,
            self.button_start,
            self.button_stop,
            self.button_clear,
            self.button_save,
            self.button_shutdown
        ]
        for index, button in enumerate(buttons):
            self.buttons_grid.addWidget(button, index // 3, index % 3)

        self.save_folder_hbox = QHBoxLayout()
        self.measurement_vbox.addLayout(self.save_folder_hbox)
        self.save_folder_hbox.addWidget(QLabel('Save folder'))
        self.file_path_save_folder = FilePath(function=self.selectSaveFolder)
        self.file_path_save_folder.setToolTip('Folder of the save files (default: folder ARIS in Ion Commander)')
        if self.model is not None and self.model.save_folder is not None:
            self.file_path_save_folder.setPath(str(self.model.save_folder))
        self.save_folder_hbox.addWidget(self.file_path_save_folder, 1)

        # Messages
        self.messages_group_box = QGroupBox('Messages')
        self.addWidget(self.messages_group_box, stretch=1)
        self.messages_vbox = QVBoxLayout()
        self.messages_group_box.setLayout(self.messages_vbox)
        self.list_messages = QListWidget()
        self.list_messages.setToolTip('Messages of the session (like the server messages of dis.exe)')
        self.list_messages.setMinimumHeight(120)
        self.messages_vbox.addWidget(self.list_messages)

        if self.model is None:
            self.connection_row.status.setText('No device config')
            self.connection_row.status.setToolTip(self.config_error)
        self.refresh()

        if GlobalConf.getConnection('aris'):
            self.connect(messagebox=False)

    @staticmethod
    def savedFolder() -> Path:
        """Save folder chosen in the panel (default: folder ARIS in Ion Commander)"""

        folder = GlobalConf.settings.value(GlobalConf.aris_save_folder_name, defaultValue='', type=str)
        return Path(folder) if folder else Path(__file__).resolve().parents[1] / DefaultParams.aris_save_folder

    @staticmethod
    def savedAddress() -> tuple[tuple[int, int, int, int], int]:
        """Returns the address chosen in the panel (IP, port), the default address of the preferences if there is none"""

        text = GlobalConf.settings.value(GlobalConf.aris_address_name, defaultValue='', type=str)
        try:
            ip_text, port_text = text.split(':')
            ip = tuple(int(part) for part in ip_text.split('.'))
            if len(ip) == 4:
                return ip, int(port_text)
        except ValueError:
            pass
        return tuple(DefaultParams.aris_ip), int(DefaultParams.aris_port)

    def ipText(self) -> str:
        """IP address as text, e.g. "192.168.15.7" """
        return '.'.join(str(part) for part in self.ip)

    def connectionPreferences(self):
        """Dialog for the IP address and the port of the ARIS (only while not connected)"""

        if self.connected:
            return
        ip_dialog = IPDialog(ip=self.ip, port=self.port, info=f'the ARIS (standard: {DefaultParams.toString(DefaultParams.aris_ip)}:{DefaultParams.aris_port})')
        ip_dialog.exec()
        self.ip = ip_dialog.getIP()
        self.port = ip_dialog.getPort()
        GlobalConf.settings.setValue(GlobalConf.aris_address_name, f'{self.ipText()}:{self.port}')
        self.label_address.setText(f'{self.ipText()}:{self.port}')
        if self.model is not None:
            self.model.device.address = (self.ipText(), self.port)

    @property
    def control(self) -> bool:
        """If commands and parameters are sent (connected)"""
        return self.connected

    def manualConnect(self):
        """Connect/disconnect button pressed by the user"""

        if self.connected:
            self.unconnect()
        else:
            self.connect()

    def connect(self, messagebox: bool = True):
        """
        Binds the local port and starts the updates

        :param messagebox: show a message box if it fails
        """

        if self.model is None:
            if messagebox:
                showMessageBox(None, QMessageBox.Icon.Critical, 'ARIS', self.config_error)
            return
        try:
            self.model.open()
        except ConnectionError as error:
            GlobalConf.logger.warning(f'ARIS: {error}')
            self.connection_row.status.setText('Port in use (dis.exe running?)')
            if messagebox:
                showMessageBox(None, QMessageBox.Icon.Warning, 'ARIS', str(error))
            return
        self.connected = True
        self.shown_messages = 0
        self.list_messages.clear()
        GlobalConf.updateConnections(aris='connected')
        GlobalConf.logger.info(f'ARIS: connected ({self.label_address.text()})')
        self.update_timer.start()
        self.refresh()
        self.state_updated.emit()
        self.connection_changed.emit(True)

    def closeConnection(self):
        """Stops a running measurement and releases the port, the ARIS stays initialized"""

        self.update_timer.stop()
        if self.model is None or not self.connected:
            return
        try:
            if self.control and self.model.state and self.model.state.get('running'):
                self.model.stop()
                self.model.tick()
        finally:
            self.model.close()
            self.connected = False

    def unconnect(self):
        """Disconnects (it is not connected at the next start)"""

        self.closeConnection()
        GlobalConf.updateConnections(aris='')
        GlobalConf.logger.info('ARIS: disconnected')
        self.connection_row.status.setText('Not connected')
        self.pressure_changed.emit(None)
        self.refresh()
        self.state_updated.emit()
        self.connection_changed.emit(False)

    def updateLoop(self):
        """One update of the model (non blocking UDP), errors are logged once"""

        try:
            self.model.tick()
            self.last_error = ''
        except Exception:
            text = traceback.format_exc(limit=3)
            if text != self.last_error:
                GlobalConf.logger.error(f'ARIS: update failed\n{text}')
                self.last_error = text
        self.refresh()
        self.state_updated.emit()

    def run(self, name: str, function: Callable[[], None]):
        """
        Runs an action of the model (only if commands are sent), errors are shown in the messages

        :param name: name of the action
        :param function: action of the model
        """

        if not self.control:
            return
        try:
            function()
        except Exception as error:
            self.list_messages.addItem(f'{datetime.now():%H:%M:%S}  {name} failed: {error}')

    def init(self):
        """Initializes the ARIS after asking (high voltages and filament)"""

        pressures = self.pressures_function() if self.pressures_function is not None else []
        lines = [f'{name}: {pressure:.2E} mbar' if pressure > 0 else f'{name}: no reading' for name, pressure in pressures]
        text = 'Check that the pressure at the ARIS is below 1E-4 mbar before the Init (high voltages and filament on).'
        if lines:
            text += '\n\nPressures now:\n' + '\n'.join(lines)
        text += f'\n\nInitialize in "{(self.model.state or {}).get("rangeMode", "-")}"?'
        answer = QMessageBox.question(None, 'Initialize ARIS', text)
        if answer == QMessageBox.StandardButton.Yes:
            self.run('Init', self.model.init)

    def shutdown(self):
        """Shuts the ARIS down after asking"""

        answer = QMessageBox.question(None, 'Shut down ARIS', 'Stop the measurement and switch off voltages and filament?')
        if answer == QMessageBox.StandardButton.Yes:
            self.run('Shutdown', self.model.shutdown)

    def save(self):
        """Saves the session with the next update"""

        if self.connected:
            self.model.save()

    def selectSaveFolder(self) -> str | None:
        """Dialog for the save folder, returns the folder (None if cancelled)"""

        start = str(self.model.save_folder) if self.model is not None and self.model.save_folder else ''
        folder = selectFolderDialog(None, 'Folder of the ARIS save files', start)
        if not folder:
            return None
        GlobalConf.settings.setValue(GlobalConf.aris_save_folder_name, folder)
        if self.model is not None:
            self.model.save_folder = Path(folder)
        return folder

    def setStateLabel(self, name: str, text: str, color: str = ''):
        """
        Sets the text of a label of the device box

        :param name: name of the label
        :param text: text
        :param color: text color (empty: default)
        """

        self.state_labels[name].setText(text)
        self.state_labels[name].setStyleSheet(f'color: {color}' if color else '')

    def refresh(self):
        """Shows the state: connection, device box, buttons, messages and the pressure"""

        state = self.model.state if self.model is not None and self.connected else None
        device = self.model.device if self.model is not None else None

        age = None
        if self.connected and sum(device.received.values()):
            age = (datetime.now().timestamp() * 1000 - device.last_response_time) / 1000
        answering = age is not None and age * 1000 < device.connection_timeout
        self.connection_row.indicator.setValue(answering)
        self.connection_row.button.setConnected(self.connected)
        self.connection_row.reading_age.setAge(age, self.connected)
        if self.connected:
            self.connection_row.status.setText('Connected' if answering else 'No answer')

        status = state.get('deviceStatus', '-') if state else '-'
        running = bool(state.get('running')) if state else False
        online = status == 'online'
        if state is None:
            for name in self.state_labels:
                self.setStateLabel(name, '-')
        else:
            parameters = {parameter['name']: parameter for parameter in self.model.parameters}
            color = Colors.color_green if online else Colors.color_red if status == 'error' else ''
            self.setStateLabel('Device status', status, color)
            for label, name in (('Ready', 'ready'), ('Status', 'status'), ('Error', 'error')):
                value = state.get(name)
                self.setStateLabel(label, formatValue(value, parameters[name]) if name in parameters else str(value))
            error_color = Colors.color_red if jsNumber(state.get('error', 0)) > 1 else ''
            self.setStateLabel('Error', self.state_labels['Error'].text(), error_color)
            self.setStateLabel('Limit message', str(state.get('limitMessage', '-')))
            self.setStateLabel('Firmware', str(state.get('firmwareVersion', '-')))
            self.setStateLabel('Device error', state.get('deviceError') or '-')

        enabled = {
            self.button_init: status in ('not_initialized', 'shutdown'),
            self.button_start: online and not running,
            self.button_stop: running,
            self.button_clear: online,
            self.button_shutdown: online
        }
        for button, enable in enabled.items():
            button.setEnabled(enable and self.control)
        self.button_save.setEnabled(self.connected)
        self.connection_row.button_settings.setEnabled(not self.connected)

        if state is None:
            return
        messages = state.get('serverMessages', [])
        if len(messages) < self.shown_messages:
            self.list_messages.clear()
            self.shown_messages = 0
        for message in messages[self.shown_messages:]:
            moment = datetime.fromtimestamp(message['ts'] / 1000)
            self.list_messages.addItem(f'{moment:%H:%M:%S}  {message["text"]}')
            self.list_messages.scrollToBottom()
        self.shown_messages = len(messages)

        # the pressure comes from the count rate: only known while the ARIS measures
        pressure = math.nan
        if state.get('measurementState') == 'recording':
            pressure = jsNumber(state.get('avgCoarsePressure', 0))
        self.pressure_changed.emit(pressure)

    def closeEvent(self):
        """Must be called when application is closed (the connection is restored at the next start)"""
        self.closeConnection()


class ARISParametersVBoxLayout(QVBoxLayout):
    """
    Parameters of the ARIS session like on the web page of dis.exe in the admin user level (from the device config,
    depending on the mode)

    :param aris: panel of the ARIS with the model
    """

    def __init__(self, aris: ARISVBoxLayout, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.aris = aris
        self.parameters = {parameter['name']: parameter for parameter in aris.model.parameters} if aris.model else {}
        self.parameter_widgets: dict[str, QWidget] = {}
        self.shown_mode = None

        self.parameter_group_box = QGroupBox('Parameters')
        self.addWidget(self.parameter_group_box)
        self.parameter_grid = QGridLayout()
        self.parameter_group_box.setLayout(self.parameter_grid)

        self.aris.state_updated.connect(self.updateState)
        self.aris.connection_changed.connect(self.buildParameters)
        self.buildParameters()

    def state(self) -> dict:
        """State of the session (the input before the first update)"""

        if self.aris.model is None:
            return {}
        return self.aris.model.state or self.aris.model.input

    def mode(self) -> object:
        """Measurement mode of the session"""
        return self.state().get('mode')

    def parameterShown(self, parameter: dict) -> bool:
        """
        If the parameter is shown (position, user level, mode)

        :param parameter: parameter of the config
        """

        modes = parameter.get('modes')
        return (
            parameter['type'] != 'chart' and parameter.get('position', 'params') == 'params'
            and levelAllowed(parameter.get('visible', 'user')) and (not modes or self.mode() in modes)
        )

    def buildParameters(self, *args: object):
        """Builds the widgets of the shown parameters"""

        while self.parameter_grid.count():
            item = self.parameter_grid.takeAt(0)
            if item.widget():
                item.widget().hide()
                item.widget().deleteLater()
        self.parameter_widgets = {}
        self.shown_mode = self.mode()
        state = self.state()
        row = 0
        for name, parameter in self.parameters.items():
            if not self.parameterShown(parameter):
                continue
            label = QLabel(parameter.get('displayName') or name)
            if parameter.get('tooltip'):
                label.setToolTip(parameter['tooltip'])
            self.parameter_grid.addWidget(label, row, 0)
            widget = self.parameterWidget(parameter, state.get(name))
            self.parameter_grid.addWidget(widget, row, 1)
            self.parameter_widgets[name] = widget
            row += 1
        self.parameter_grid.setColumnStretch(1, 1)

    def parameterWidget(self, parameter: dict, value: object) -> QWidget:
        """
        Widget of a parameter (label if it is not editable for the user level)

        :param parameter: parameter of the config
        :param value: current value
        """

        name = parameter['name']
        if not levelAllowed(parameter.get('editable', 'none')):
            label = QLabel(formatValue(value, parameter))
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            return label
        if parameter['type'] == 'select':
            widget = QComboBox()
            widget.addItems([str(option) for option in parameter.get('options', [])])
            if isDefined(value):
                widget.setCurrentText(str(value))
            widget.currentTextChanged.connect(lambda text, n=name: self.setParameter(n, text))
        elif parameter['type'] == 'number':
            integer = parameter.get('format', {}).get('style') == 'int'
            widget = QSpinBox() if integer else DecimalDoubleSpinBox()
            if not integer:
                widget.setDecimals(int(parameter.get('format', {}).get('decimals', 2)))
            low = jsNumber(parameter.get('min', 0))
            # dis.exe does not limit inputs to min/max (e.g. durations above 100 s)
            widget.setRange(int(min(low, 0)) if integer else min(low, 0.), 10 ** 7)
            if isDefined(parameter.get('step')):
                widget.setSingleStep(parameter['step'])
            if parameter.get('unit'):
                widget.setSuffix(f' {parameter["unit"]}')
            if isDefined(value) and math.isfinite(jsNumber(value)):
                widget.setValue(int(jsNumber(value)) if integer else jsNumber(value))
            widget.valueChanged.connect(lambda number, n=name: self.setParameter(n, number))
        elif parameter.get('textarea'):
            widget = QPlainTextEdit(str(value) if isDefined(value) else '')
            widget.setMaximumHeight(60)
            widget.textChanged.connect(lambda n=name, w=widget: self.setParameter(n, w.toPlainText()))
        else:
            widget = QLineEdit(str(value) if isDefined(value) else '')
            widget.textEdited.connect(lambda text, n=name: self.setParameter(n, text))
        widget.setEnabled(self.aris.control)
        return widget

    def setParameter(self, name: str, value: object):
        """
        Sets a parameter of the session (only if commands are sent)

        :param name: name of the parameter
        :param value: new value
        """

        if not self.aris.control:
            return
        if isinstance(value, float) and value.is_integer():
            value = int(value)
        self.aris.model.setParameter(name, value)
        if name == 'mode':
            QTimer.singleShot(0, self.buildParameters)

    def updateState(self):
        """Shows the values of the state in the widgets (rebuilds them if the mode changed)"""

        if self.mode() != self.shown_mode:
            self.buildParameters()
        state = self.state()
        running = bool(state.get('running'))
        for name, widget in self.parameter_widgets.items():
            parameter = self.parameters[name]
            value = state.get(name)
            if isinstance(widget, QLabel):
                widget.setText(formatValue(value, parameter))
                continue
            widget.setEnabled(self.aris.control and not (parameter.get('disableOnActiveMeasurement') and running))
            if widget.hasFocus() or not isDefined(value):
                continue
            widget.blockSignals(True)
            if isinstance(widget, QComboBox):
                widget.setCurrentText(str(value))
            elif isinstance(widget, (QSpinBox, QDoubleSpinBox)):
                number = jsNumber(value)
                if math.isfinite(number):
                    widget.setValue(int(number) if isinstance(widget, QSpinBox) else number)
            elif isinstance(widget, QPlainTextEdit):
                if widget.toPlainText() != str(value):
                    widget.setPlainText(str(value))
            elif isinstance(widget, QLineEdit) and widget.text() != str(value):
                widget.setText(str(value))
            widget.blockSignals(False)


class ARISSpectrumVBoxLayout(QVBoxLayout):
    """
    Charts of the device config (spectrum, history, ...) with the species on the peaks and the partial pressures

    :param aris: panel of the ARIS with the model
    """

    def __init__(self, aris: ARISVBoxLayout, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.aris = aris
        self.charts = [parameter for parameter in aris.model.parameters if parameter['type'] == 'chart'] if aris.model else []
        self.shown_mode = None

        self.options_hbox = QHBoxLayout()
        self.options_hbox.setAlignment(Qt.AlignmentFlag.AlignLeft)
        self.addLayout(self.options_hbox)
        self.combobox_chart = QComboBox()
        self.combobox_chart.setToolTip('Chart of the device config (only shown if there is more than one for the mode)')
        self.combobox_chart.currentIndexChanged.connect(self.chartChanged)
        self.options_hbox.addWidget(self.combobox_chart)
        self.button_log = IndicatorLedButton('log y')
        self.button_log.setToolTip('Logarithmic y axis')
        self.button_log.clicked.connect(self.logChanged)
        self.options_hbox.addWidget(self.button_log)
        self.button_species = IndicatorLedButton('Species', initial_state=True)
        self.button_species.setToolTip('Names of the species on the detected peaks (species list of Ion Commander, assigned by the nominal mass)')
        self.button_species.clicked.connect(self.updatePlot)
        self.options_hbox.addWidget(self.button_species)
        leak_colors = ', '.join(f'{gas.title} {gas.color}' for gas in LeakGas)
        self.button_leak_gases = IndicatorLedButton('Leak gases', initial_state=True)
        self.button_leak_gases.setToolTip(f'Peaks of the leak test gases in their color ({leak_colors}) and their share of the total pressure.\nThere is always some helium and nitrogen: a leak shows up as an increase of the share.')
        self.button_leak_gases.clicked.connect(self.updatePlot)
        self.options_hbox.addWidget(self.button_leak_gases)
        self.label_leak_gases = QLabel('')
        self.label_leak_gases.setToolTip('Leak gases whose fingerprint is in the spectrum, with their share of the total pressure (sensitivity corrected)')
        self.options_hbox.addWidget(self.label_leak_gases)

        # zoom like the History: a rectangle or the wheel changes only x, y follows the shown data (from 0)
        self.plot = pg.PlotWidget()
        self.plot.showGrid(x=True, y=True, alpha=0.3)
        self.plot.setMinimumHeight(350)
        # the values are mbar/u or relative: no SI factor on the axis
        self.plot.getAxis('left').enableAutoSIPrefix(False)
        self.plot.getViewBox().setMouseMode(pg.ViewBox.RectMode)
        self.plot.setMouseEnabled(x=True, y=False)
        self.plot.setLimits(xMin=0)
        self.plot.getViewBox().sigXRangeChanged.connect(self.updateYRange)
        # labels that would overlap are hidden (the highest peak stays), zooming shows more
        self.plot.getViewBox().sigXRangeChanged.connect(self.arrangeSpeciesLabels)
        self.plot.getViewBox().sigResized.connect(self.arrangeSpeciesLabels)
        self.addWidget(self.plot, stretch=1)
        self.curves: list[pg.PlotDataItem] = []
        # (x, y) of the drawn curves for the y range
        self.plotted: list[tuple[np.ndarray, np.ndarray]] = []
        # the x range is set to all data (from 0) with the next data, afterwards the zoom of the user stays
        self.reset_x_range = True
        # labels of the peaks (reused, hidden if not needed) and the shown peaks (for the y range)
        self.species_items: list[pg.TextItem] = []
        # shown labels: (item, mass, height of the peak)
        self.species_labels: list[tuple[pg.TextItem, float, float]] = []
        self.peaks: list[Peak] = []

        self.partial_group_box = QGroupBox('Partial pressures')
        self.partial_group_box.setToolTip('Not in dis.exe: share of the counts within mass ± 0.5 times the total pressure')
        self.addWidget(self.partial_group_box)
        self.partial_grid = QGridLayout()
        self.partial_group_box.setLayout(self.partial_grid)
        self.partial_labels: dict[int, QLabel] = {}
        for index, mass in enumerate(DefaultParams.aris_partial_masses):
            name = SPECIES.get(mass, ('', ''))[0]
            self.partial_grid.addWidget(QLabel(f'{mass} {name}'), index // 3, (index % 3) * 2)
            label = QLabel('-')
            self.partial_grid.addWidget(label, index // 3, (index % 3) * 2 + 1)
            self.partial_labels[mass] = label

        self.aris.state_updated.connect(self.updateState)
        self.updateCharts()

    def mode(self) -> object:
        """Measurement mode of the session"""

        if self.aris.model is None:
            return None
        return (self.aris.model.state or self.aris.model.input).get('mode')

    def visibleCharts(self) -> list[dict]:
        """Charts for the mode (admin user level)"""

        return [
            chart for chart in self.charts
            if levelAllowed(chart.get('visible', 'user'))
            and (not chart.get('modes') or self.mode() in chart['modes'])
        ]

    def updateCharts(self, *args: object):
        """Fills the chart combobox"""

        self.shown_mode = self.mode()
        current = self.combobox_chart.currentText()
        self.combobox_chart.blockSignals(True)
        self.combobox_chart.clear()
        for chart in self.visibleCharts() or self.charts:
            self.combobox_chart.addItem(chart.get('displayName') or chart['name'], chart['name'])
        index = self.combobox_chart.findText(current)
        self.combobox_chart.setCurrentIndex(max(index, 0))
        self.combobox_chart.blockSignals(False)
        # nothing to choose with one chart (the name is the label of the y axis)
        self.combobox_chart.setVisible(self.combobox_chart.count() > 1)
        self.chartChanged()

    def currentChart(self) -> dict | None:
        """Chart selected in the combobox"""

        name = self.combobox_chart.currentData()
        return next((chart for chart in self.charts if chart['name'] == name), None)

    def chartChanged(self, *args: object):
        """Shows the selected chart (axes, species labels)"""

        chart = self.currentChart()
        for curve in self.curves:
            self.plot.removeItem(curve)
        self.curves = []
        for item in self.species_items:
            item.hide()
        self.species_labels = []
        self.peaks = []
        if chart is None:
            return
        self.plot.setLabel('bottom', chart['xAxis'].get('displayName', ''))
        self.plot.setLabel('left', chart['yAxis'].get('displayName', ''))
        # a new chart shows all its data again (from 0)
        self.reset_x_range = True
        self.updatePlot()

    def logChanged(self):
        """Logarithmic y axis switched"""

        self.plot.setLogMode(y=self.button_log.value())
        self.updatePlot()

    def updateYRange(self, *args: object):
        """y range of the data in the shown x range: from 0 (linear) or the smallest shown value (log) to the maximum"""

        view_box = self.plot.getViewBox()
        view_box.disableAutoRange(axis=pg.ViewBox.YAxis)
        x_min, x_max = view_box.viewRange()[0]
        shown = [y[(x >= x_min) & (x <= x_max) & np.isfinite(y)] for x, y in self.plotted]
        shown = np.concatenate(shown) if shown else np.array([])
        if not shown.size:
            return
        # room above the peaks for the species labels
        top = 1.4 if self.peaks and self.button_species.value() else 1.05
        if self.button_log.value():
            positive = shown[shown > 0]
            if positive.size:
                low, high = np.log10(positive.min()), np.log10(positive.max())
                self.plot.setYRange(low, high + (high - low) * (top - 1) + 0.1, padding=0)
        elif shown.max() > 0:
            self.plot.setYRange(0, shown.max() * top, padding=0)

    def updateState(self):
        """New state of the model: charts (if the mode changed), plot and partial pressures"""

        if self.mode() != self.shown_mode:
            self.updateCharts()
        self.updatePlot()
        self.updatePartialPressures()

    def updatePlot(self, *args: object):
        """Draws the series of the selected chart and places the species labels on the peaks"""

        chart = self.currentChart()
        state = self.aris.model.state if self.aris.model is not None else None
        if chart is None or state is None:
            return
        x_name = chart['xAxis'].get('name')
        curves = []
        for series in chart.get('series', []):
            data = state.get(series['data'])
            if not isinstance(data, list):
                continue
            rows = data if series.get('isArray') else [data]
            for row in rows:
                y = np.array([jsNumber(value) if isDefined(value) else np.nan for value in row], dtype=float)
                if x_name and isinstance(state.get(x_name), list):
                    x = np.array(state[x_name], dtype=float)
                else:
                    x = np.arange(len(y), dtype=float)
                curves.append((series, x, y))
        while len(self.curves) < len(curves):
            color = Colors.colors[len(self.curves) % len(Colors.colors)]
            self.curves.append(self.plot.plot(pen=pg.mkPen(color, width=1.2)))
        while len(self.curves) > len(curves):
            self.plot.removeItem(self.curves.pop())
        log = self.button_log.value()
        # log: points without counts (<= 0) can not be shown, lines connect the other points and bars start at half of
        # the smallest value
        positive = [y[y > 0] for _, _, y in curves]
        positive = np.concatenate(positive) if positive else np.array([])
        floor = positive.min() / 2 if positive.size else 1E-6
        self.plotted = []
        for curve, (series, x, y) in zip(self.curves, curves):
            y = np.where(np.isfinite(y), y, np.nan)
            if log and series.get('type') == 'bar':
                y = np.where(y > 0, y, floor)
            elif log:
                x, y = x[y > 0], y[y > 0]
            if series.get('type') == 'bar':
                edges = np.append(x - 0.5, x[-1] + 0.5) if len(x) else x
                fill_level = np.log10(floor) if log else 0
                curve.setData(edges, np.nan_to_num(y), stepMode='center', fillLevel=fill_level, brush=(0, 174, 255, 80))
            else:
                curve.setData(x, y, connect='finite')
            self.plotted.append((x, y))
        x_max = max((np.nanmax(x) for x, _ in self.plotted if len(x)), default=0)
        if self.reset_x_range and x_max > 0:
            self.reset_x_range = False
            self.plot.setXRange(0, x_max, padding=0)
        self.updateYRange()

        self.updateSpeciesLabels(chart, curves)

    def updateSpeciesLabels(self, chart: dict, curves: list[tuple[dict, np.ndarray, np.ndarray]]):
        """
        Species labels on the detected peaks of the first series (only for the mass axis): all assigned peaks above
        3E-3 of the highest, peaks of the leak gases found in the spectrum in their color, and the found leak gases

        :param chart: shown chart
        :param curves: (series, x, y) of the chart
        """

        self.peaks = []
        found = {}
        if chart['xAxis'].get('name') == 'windowFn2' and curves:
            _, x, y = curves[0]
            peaks = findPeaks(x, np.nan_to_num(y))
            found = detectLeakGases(peaks, x, np.nan_to_num(y))
            if peaks:
                top = max(peak.height for peak in peaks)
                self.peaks = [
                    peak for peak in peaks
                    if (peak.certain and (peak.height >= 3E-3 * top or peak.leak_gas is not None)) or peak.height >= 1E-2 * top
                ]
        leak_gases = self.button_leak_gases.value()
        self.label_leak_gases.setText(f'Leak gases: {leakGasText(found)}' if leak_gases and chart['xAxis'].get('name') == 'windowFn2' else '')

        shown = self.peaks if self.button_species.value() else []
        log = self.button_log.value()
        while len(self.species_items) < len(shown):
            item = pg.TextItem('', anchor=(0, 0.5), angle=90)
            self.plot.addItem(item, ignoreBounds=True)
            self.species_items.append(item)
        for item, peak in zip(self.species_items, shown):
            if leak_gases and peak.leak_gas in found:
                color = peak.leak_gas.color
            elif not peak.certain or peak.nominal not in SPECIES:
                color = UNASSIGNED_COLOR
            else:
                color = pg.getConfigOption('foreground')
            item.setText(peak.label)
            item.setColor(color)
            item.setToolTip(f'{peak.mass:.2f} u: {peak.candidates}')
            item.setPos(peak.mass, np.log10(peak.height) if log else peak.height)
        for item in self.species_items[len(shown):]:
            item.hide()
        self.species_labels = [(item, peak.mass, peak.height) for item, peak in zip(self.species_items, shown)]
        self.arrangeSpeciesLabels()

    def arrangeSpeciesLabels(self, *args: object):
        """Shows the labels of the highest peaks, labels that would overlap them are hidden"""

        arrangeLabels(self.plot, self.species_labels)

    def updatePartialPressures(self):
        """Partial pressures from the shown spectrum and the total pressure (not in dis.exe)"""

        state = self.aris.model.state if self.aris.model is not None else None
        if state is None:
            return
        counts = np.array([jsNumber(value) if isDefined(value) else 0 for value in state.get('raw', [])], dtype=float)
        masses = np.array(state.get('windowFn2', []), dtype=float)
        total = np.nansum(counts)
        pressure_name = 'avgCoarsePressure' if state.get('mode') == 'continuous' else 'totalCoarsePressure'
        pressure = jsNumber(state.get(pressure_name, 0))
        for mass, label in self.partial_labels.items():
            if total > 0 and len(masses) == len(counts):
                inside = (masses >= mass - 0.5) & (masses < mass + 0.5)
                label.setText(f'{np.nansum(counts[inside]) / total * pressure:.2E} mbar')
            else:
                label.setText('-')


class MassSpecWindow(TabWidget):
    """
    Widget of the ARIS mass spectrometer: device panel with the parameters and the messages (scrollable) on the left,
    charts on the right

    :param parent: parent widget (None: own window, e.g. in main() of Connection/ARIS.py)
    """

    def __init__(self, parent: MainWindow | None):
        super().__init__(parent)

        self.main_layout = QBoxLayout(QBoxLayout.Direction.TopToBottom)
        self.setLayout(self.main_layout)

        self.splitter = QSplitter()
        self.splitter.setChildrenCollapsible(False)
        self.main_layout.addWidget(self.splitter)

        # ARIS (connection, state, measurement, parameters, messages)
        self.aris_vbox = VBoxTitleLayout('ARIS', parent=self, popout_enable=True, scroll_horizontal=False)
        self.aris_group_vbox = ARISVBoxLayout()
        # parameters between the measurement and the messages
        self.parameters_group_vbox = ARISParametersVBoxLayout(self.aris_group_vbox)
        self.aris_group_vbox.insertLayout(self.aris_group_vbox.indexOf(self.aris_group_vbox.messages_group_box), self.parameters_group_vbox)
        self.aris_vbox_parent = QWidget(self)
        self.aris_vbox.setBodyLayout(self.aris_group_vbox)
        self.aris_vbox_parent.setLayout(self.aris_vbox)

        # charts: live spectrum and the saved spectra (analysis, leak rates)
        self.spectrum_vbox = VBoxTitleLayout('Spectrum', parent=self, popout_enable=True)
        self.spectrum_group_vbox = ARISSpectrumVBoxLayout(self.aris_group_vbox)
        self.saved_spectra_vbox = SavedSpectraVBoxLayout(lambda: self.aris_group_vbox.model.save_folder if self.aris_group_vbox.model else None)
        self.spectrum_tabs = QTabWidget()
        live_widget = QWidget()
        live_widget.setLayout(self.spectrum_group_vbox)
        self.spectrum_tabs.addTab(live_widget, 'Live')
        saved_widget = QWidget()
        saved_widget.setLayout(self.saved_spectra_vbox)
        self.spectrum_tabs.addTab(saved_widget, 'Saved spectra')
        self.spectrum_tabs.setTabToolTip(1, 'Saved spectra of a folder: overlay, difference to a baseline, partial pressures and leak rates')
        # new save files are listed when the tab is shown
        self.spectrum_tabs.currentChanged.connect(lambda index: self.saved_spectra_vbox.loadFolder() if index == 1 else None)
        spectrum_body = QVBoxLayout()
        spectrum_body.setContentsMargins(0, 0, 0, 0)
        spectrum_body.addWidget(self.spectrum_tabs)
        self.spectrum_vbox_parent = QWidget(self)
        self.spectrum_vbox.setBodyLayout(spectrum_body)
        self.spectrum_vbox_parent.setLayout(self.spectrum_vbox)

        self.splitter.addWidget(self.aris_vbox_parent)
        self.splitter.addWidget(self.spectrum_vbox_parent)
        self.splitter.setStretchFactor(0, 25)
        self.splitter.setStretchFactor(1, 75)

    def closeEvent(self, event: QCloseEvent):
        """Releases the port of the ARIS"""
        self.aris_group_vbox.closeEvent()
