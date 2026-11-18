"""
Test window for the direct ARIS connection (Connection/ARIS.py, a port of the server of dis.exe), similar to the web
page of dis.exe: the parameters are shown like there (from the config: visibility per user level, editable ones as
inputs, modes), state (ready, status, error, limit message), Init/Start/Stop/Clear/Save/Shutdown, server messages and
the charts of the config (counts or relative counts per channel, relative per mass with the species).

The saved files are identical in format to the ones of dis.exe (same keys, order and number formatting, file name
<prefix><UTC time>.json, same file is overwritten until the next start like in dis.exe).

    python -m Utility.ARISTest              read only: only GET_PARA/GET_SPECTRUM are sent
    python -m Utility.ARISTest --control    commands and parameters are sent (Init and Shutdown ask first)

dis.exe must be closed (it uses the same UDP port). Closing this window does not shut the ARIS down (a measurement
started here is stopped).
"""

import argparse
import math
import sys
import traceback
from datetime import datetime
from pathlib import Path


import numpy as np
import pyqtgraph as pg


from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import (
    QApplication, QWidget, QHBoxLayout, QVBoxLayout, QGridLayout, QLabel, QPushButton, QComboBox, QDoubleSpinBox,
    QSpinBox, QLineEdit, QPlainTextEdit, QCheckBox, QListWidget, QGroupBox, QMessageBox, QSplitter, QFileDialog,
    QScrollArea
)


from Connection.ARIS import DEFAULT_CONFIG, ARISConfig, ARISModel, jsNumber, isDefined


ROLES = ['user', 'advanced', 'admin']
# masses with partial pressures in the table (not in dis.exe)
PARTIAL_MASSES = [2, 4, 14, 16, 18, 28, 32, 40, 44]
SERIES_COLORS = ['#00AEFF', '#FF9500', '#1DFF00', '#FF2600', '#B000FF', '#FFE600']


def roleAllows(required: str, role: str) -> bool:
    """A parameter with visible/editable `required` is shown/editable for the user level `role`"""
    if required not in ROLES:
        return False
    return ROLES.index(role) >= ROLES.index(required)


def formatValue(value, parameter: dict) -> str:
    """Value with the format and unit of the config"""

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


class ARISTestWindow(QWidget):
    """
    :param model: open model (port of the dis.exe session)
    :param control: commands and parameter changes are sent (otherwise read only)
    """

    def __init__(self, model: ARISModel, control: bool):
        super().__init__()
        self.model = model
        self.control = control
        self.parameters = {parameter['name']: parameter for parameter in model.parameters}
        self.charts = [parameter for parameter in model.parameters if parameter['type'] == 'chart']
        config = model.config
        self.setWindowTitle(
            f'ARIS test - {config["name"]} ({config["device"]["ip"]}) - {"CONTROL" if control else "read only"}'
        )
        self.resize(1450, 900)

        layout = QHBoxLayout(self)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        layout.addWidget(splitter)
        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(left)
        splitter.addWidget(scroll)

        # top bar of the web page: ready, status, error, limit message + device state
        state_box = QGroupBox('Device')
        state_grid = QGridLayout(state_box)
        self.state_labels: dict[str, QLabel] = {}
        for row, name in enumerate([
            'Connection', 'Device status', 'Ready', 'Status', 'Error', 'Limit message', 'Firmware', 'Device error'
        ]):
            state_grid.addWidget(QLabel(name), row, 0)
            label = QLabel('-')
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            state_grid.addWidget(label, row, 1)
            self.state_labels[name] = label
        left_layout.addWidget(state_box)

        # buttons
        control_box = QGroupBox('Control' + ('' if control else ' (read only, start with --control)'))
        control_layout = QGridLayout(control_box)
        self.buttons: dict[str, QPushButton] = {}
        for index, (name, slot) in enumerate([
            ('Init', self.init), ('Start', self.start), ('Stop', self.stop),
            ('Clear', self.clear), ('Save', self.save), ('Shutdown', self.shutdown)
        ]):
            button = QPushButton(name)
            button.clicked.connect(slot)
            control_layout.addWidget(button, index // 3, index % 3)
            self.buttons[name] = button
        self.buttons['Shutdown'].setStyleSheet('QPushButton:enabled { color: #FF2600 }')
        control_layout.addWidget(QLabel('Save folder'), 2, 0)
        self.edit_folder = QLineEdit(str(model.save_folder) if model.save_folder else '')
        self.edit_folder.editingFinished.connect(self.folderChanged)
        control_layout.addWidget(self.edit_folder, 2, 1)
        button_folder = QPushButton('Browse')
        button_folder.clicked.connect(self.browseFolder)
        control_layout.addWidget(button_folder, 2, 2)
        control_layout.addWidget(QLabel('User level'), 3, 0)
        self.combobox_role = QComboBox()
        self.combobox_role.addItems(ROLES)
        self.combobox_role.currentTextChanged.connect(self.buildParameters)
        control_layout.addWidget(self.combobox_role, 3, 1, 1, 2)
        left_layout.addWidget(control_box)

        # parameters (from the config like the web page)
        self.parameter_box = QGroupBox('Parameters')
        self.parameter_grid = QGridLayout(self.parameter_box)
        self.parameter_widgets: dict[str, QWidget] = {}
        self.shown_mode = None
        left_layout.addWidget(self.parameter_box)

        # partial pressures (not in dis.exe)
        partial_box = QGroupBox('Partial pressures (not in dis.exe: share of the counts within mass ± 0.5 x pressure)')
        partial_grid = QGridLayout(partial_box)
        self.partial_labels: dict[int, QLabel] = {}
        for index, mass in enumerate(PARTIAL_MASSES):
            name = model.speciesMap.get(str(mass), '')
            partial_grid.addWidget(QLabel(f'{mass} {name}'), index // 3, (index % 3) * 2)
            label = QLabel('-')
            partial_grid.addWidget(label, index // 3, (index % 3) * 2 + 1)
            self.partial_labels[mass] = label
        left_layout.addWidget(partial_box)

        left_layout.addWidget(QLabel('Server messages'))
        self.message_list = QListWidget()
        self.message_list.setMinimumHeight(120)
        left_layout.addWidget(self.message_list, stretch=1)

        # charts
        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        plot_options = QHBoxLayout()
        self.combobox_chart = QComboBox()
        self.combobox_chart.currentTextChanged.connect(self.chartChanged)
        self.checkbox_log = QCheckBox('log y')
        self.checkbox_log.toggled.connect(self.logChanged)
        self.checkbox_species = QCheckBox('species')
        self.checkbox_species.setChecked(True)
        self.checkbox_species.toggled.connect(lambda: self.updatePlot())
        plot_options.addWidget(self.combobox_chart)
        plot_options.addWidget(self.checkbox_log)
        plot_options.addWidget(self.checkbox_species)
        plot_options.addStretch()
        right_layout.addLayout(plot_options)
        self.plot = pg.PlotWidget()
        self.plot.showGrid(x=True, y=True, alpha=0.3)
        self.curves: list = []
        self.species_items: list[pg.TextItem] = []
        right_layout.addWidget(self.plot)
        splitter.addWidget(right)
        splitter.setSizes([480, 970])

        self.shown_messages = 0
        self.buildParameters()
        self.updateCharts()
        self.timer = QTimer(self)
        self.timer.setInterval(int(model.config['updateInterval']))
        self.timer.timeout.connect(self.tick)
        self.timer.start()
        self.refresh()

    # parameters
    @property
    def role(self) -> str:
        return self.combobox_role.currentText()

    @property
    def mode(self):
        return (self.model.state or self.model.input).get('mode')

    def parameterShown(self, parameter: dict) -> bool:
        modes = parameter.get('modes')
        return (
            parameter['type'] != 'chart' and parameter.get('position', 'params') == 'params'
            and roleAllows(parameter.get('visible', 'user'), self.role) and (not modes or self.mode in modes)
        )

    def buildParameters(self, *args):
        while self.parameter_grid.count():
            item = self.parameter_grid.takeAt(0)
            if item.widget():
                item.widget().hide()
                item.widget().deleteLater()
        self.parameter_widgets = {}
        self.shown_mode = self.mode
        state = self.model.state or self.model.input
        row = 0
        for parameter in self.model.parameters:
            if not self.parameterShown(parameter):
                continue
            name = parameter['name']
            label = QLabel(parameter.get('displayName') or name)
            if parameter.get('tooltip'):
                label.setToolTip(parameter['tooltip'])
            self.parameter_grid.addWidget(label, row, 0)
            widget = self.parameterWidget(parameter, state.get(name))
            self.parameter_grid.addWidget(widget, row, 1)
            self.parameter_widgets[name] = widget
            row += 1

    def parameterWidget(self, parameter: dict, value) -> QWidget:
        name = parameter['name']
        if not roleAllows(parameter.get('editable', 'none'), self.role):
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
            widget = QSpinBox() if integer else QDoubleSpinBox()
            if not integer:
                widget.setDecimals(int(parameter.get('format', {}).get('decimals', 2)))
            low, high = jsNumber(parameter.get('min', 0)), jsNumber(parameter.get('max', 100))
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
        widget.setEnabled(self.control)
        return widget

    def setParameter(self, name: str, value):
        if not self.control:
            return
        if isinstance(value, float) and value.is_integer():
            value = int(value)
        self.model.setParameter(name, value)
        if name == 'mode':
            QTimer.singleShot(0, self.buildParameters)
            QTimer.singleShot(0, self.updateCharts)

    def updateParameters(self, state: dict):
        running = bool(state.get('running'))
        for name, widget in self.parameter_widgets.items():
            parameter = self.parameters[name]
            value = state.get(name)
            if isinstance(widget, QLabel):
                widget.setText(formatValue(value, parameter))
                continue
            widget.setEnabled(self.control and not (parameter.get('disableOnActiveMeasurement') and running))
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

    # actions
    def run(self, name: str, function):
        if not self.control:
            return
        try:
            function()
        except Exception as error:
            self.message_list.addItem(f'{datetime.now():%H:%M:%S}  {name} failed: {error}')

    def init(self):
        state = self.model.state or {}
        pirani = state.get('piraniPressure', float('nan'))
        answer = QMessageBox.question(
            self, 'Initialize ARIS',
            f'Init switches on the high voltages (SEM up to {jsNumber(state.get("uSemTarget")):.0f} V, drift tube '
            f'{jsNumber(state.get("u0")):.0f} V) and the filament (emission {jsNumber(state.get("ieTarget")):g} µA, '
            f'{state.get("rangeMode")}).\n\nThe pressure must be below 1E-4 mbar (Pirani reading now: {pirani}).\n\n'
            f'Initialize?'
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.run('Init', self.model.init)

    def start(self):
        self.run('Start', self.model.start)

    def stop(self):
        self.run('Stop', self.model.stop)

    def clear(self):
        self.run('Clear', self.model.clear)

    def save(self):
        # saving only writes a file: also allowed in read only mode
        self.model.save()

    def shutdown(self):
        answer = QMessageBox.question(self, 'Shut down ARIS', 'Stop the measurement and switch off voltages and filament?')
        if answer == QMessageBox.StandardButton.Yes:
            self.run('Shutdown', self.model.shutdown)

    def folderChanged(self):
        text = self.edit_folder.text().strip()
        self.model.save_folder = Path(text) if text else None

    def browseFolder(self):
        folder = QFileDialog.getExistingDirectory(self, 'Save folder', self.edit_folder.text())
        if folder:
            self.edit_folder.setText(folder)
            self.folderChanged()

    # charts
    def visibleCharts(self) -> list[dict]:
        return [
            chart for chart in self.charts
            if roleAllows(chart.get('visible', 'user'), self.role) and (not chart.get('modes') or self.mode in chart['modes'])
        ]

    def updateCharts(self):
        current = self.combobox_chart.currentText()
        self.combobox_chart.blockSignals(True)
        self.combobox_chart.clear()
        charts = self.visibleCharts() or self.charts
        for chart in charts:
            self.combobox_chart.addItem(chart.get('displayName') or chart['name'], chart['name'])
        index = self.combobox_chart.findText(current)
        self.combobox_chart.setCurrentIndex(max(index, 0))
        self.combobox_chart.blockSignals(False)
        self.chartChanged()

    def currentChart(self) -> dict | None:
        name = self.combobox_chart.currentData()
        return next((chart for chart in self.charts if chart['name'] == name), None)

    def chartChanged(self, *args):
        chart = self.currentChart()
        for curve in self.curves:
            self.plot.removeItem(curve)
        self.curves = []
        for _, item in self.species_items:
            self.plot.removeItem(item)
        self.species_items = []
        if chart is None:
            return
        self.plot.setLabel('bottom', chart['xAxis'].get('displayName', ''))
        self.plot.setLabel('left', chart['yAxis'].get('displayName', ''))
        if chart['xAxis'].get('name') == 'windowFn2':
            for mass, name in self.model.speciesMap.items():
                item = pg.TextItem(f'{mass}\n{name}', color='#AAAAAA', anchor=(0.5, 1))
                self.plot.addItem(item, ignoreBounds=True)
                self.species_items.append((float(mass), item))
        self.updatePlot()

    def logChanged(self, state: bool):
        self.plot.setLogMode(y=state)
        self.updatePlot()

    def updatePlot(self):
        chart = self.currentChart()
        state = self.model.state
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
                x = np.array(state[x_name], dtype=float) if x_name and isinstance(state.get(x_name), list) else np.arange(len(y), dtype=float)
                curves.append((series, x, y))
        while len(self.curves) < len(curves):
            index = len(self.curves)
            self.curves.append(self.plot.plot(pen=pg.mkPen(SERIES_COLORS[index % len(SERIES_COLORS)], width=1.2)))
        while len(self.curves) > len(curves):
            self.plot.removeItem(self.curves.pop())
        log = self.checkbox_log.isChecked()
        top_y = np.nan
        for curve, (series, x, y) in zip(self.curves, curves):
            if log:
                y = np.where(y > 0, y, np.nan)
            else:
                y = np.where(np.isfinite(y), y, np.nan)
            if series.get('type') == 'bar':
                curve.setData(np.append(x - 0.5, x[-1] + 0.5) if len(x) else x, np.nan_to_num(y), stepMode='center', fillLevel=0, brush=(0, 174, 255, 80))
            else:
                curve.setData(x, y, connect='finite')
            if np.any(np.isfinite(y)):
                top_y = np.nanmax([top_y, np.nanmax(y)])
        # species labels on the peaks of the first series
        if self.species_items and curves:
            _, x, y = curves[0]
            for mass, item in self.species_items:
                inside = (x > mass - 0.5) & (x < mass + 0.5) & np.isfinite(y)
                height = np.nanmax(y[inside]) if np.any(inside) else np.nan
                visible = bool(self.checkbox_species.isChecked() and np.isfinite(height) and height > 0 and (log or height >= 0.01 * top_y))
                item.setVisible(visible)
                if visible:
                    item.setPos(mass, np.log10(height) if log else height)

    # update
    def tick(self):
        try:
            self.model.tick()
        except Exception:
            self.message_list.addItem(f'{datetime.now():%H:%M:%S}  Update failed: {traceback.format_exc(limit=2)}')
        self.refresh()

    def refresh(self):
        state = self.model.state
        if state is None:
            return
        device = self.model.device
        age = (datetime.now().timestamp() * 1000 - device.lastResponseTime) / 1000
        replies = sum(device.received.values())
        set_label = lambda name, text: self.state_labels[name].setText(text)
        set_label('Connection', f'{device.address[0]}:{device.address[1]}, replies {replies}, last {age:.1f} s ago')
        status = state.get('deviceStatus', '-')
        set_label('Device status', status)
        self.state_labels['Device status'].setStyleSheet(
            'color: #1DFF00' if status == 'online' else 'color: #FF2600' if status == 'error' else ''
        )
        for label, name in (('Ready', 'ready'), ('Status', 'status'), ('Error', 'error')):
            set_label(label, formatValue(state.get(name), self.parameters[name]) if name in self.parameters else str(state.get(name)))
        self.state_labels['Error'].setStyleSheet('color: #FF2600' if jsNumber(state.get('error', 0)) > 1 else '')
        set_label('Limit message', str(state.get('limitMessage', '-')))
        set_label('Firmware', str(state.get('firmwareVersion', '-')))
        set_label('Device error', state.get('deviceError') or '-')

        if self.mode != self.shown_mode:
            self.buildParameters()
            self.updateCharts()
        self.updateParameters(state)

        online = status == 'online'
        running = bool(state.get('running'))
        enabled = {
            'Init': status in ('not_initialized', 'shutdown'), 'Start': online and not running, 'Stop': running,
            'Clear': online, 'Save': True, 'Shutdown': online
        }
        for name, button in self.buttons.items():
            button.setEnabled(enabled[name] and (self.control or name == 'Save'))

        # partial pressures from the spectrum shown (not in dis.exe)
        counts = np.array([jsNumber(value) if isDefined(value) else 0 for value in state.get('raw', [])], dtype=float)
        masses = np.array(state.get('windowFn2', []), dtype=float)
        total = np.nansum(counts)
        pressure = jsNumber(state.get('avgCoarsePressure' if state.get('mode') == 'continuous' else 'totalCoarsePressure', 0))
        for mass, label in self.partial_labels.items():
            if total > 0 and len(masses) == len(counts):
                inside = (masses >= mass - 0.5) & (masses < mass + 0.5)
                label.setText(f'{np.nansum(counts[inside]) / total * pressure:.2E}')
            else:
                label.setText('-')

        messages = state.get('serverMessages', [])
        if len(messages) < self.shown_messages:
            self.message_list.clear()
            self.shown_messages = 0
        for message in messages[self.shown_messages:]:
            moment = datetime.fromtimestamp(message['ts'] / 1000)
            self.message_list.addItem(f'{moment:%H:%M:%S}  {message["text"]}')
            self.message_list.scrollToBottom()
        self.shown_messages = len(messages)
        self.updatePlot()

    def closeEvent(self, event):
        """Closes the socket (the ARIS stays initialized; a running measurement is stopped in control mode)"""

        self.timer.stop()
        try:
            if self.control and self.model.state and self.model.state.get('running'):
                self.model.stop()
                self.model.tick()
        finally:
            self.model.close()
        super().closeEvent(event)


def main():
    parser = argparse.ArgumentParser(description='Test window for the direct ARIS connection')
    parser.add_argument('--control', action='store_true', help='send commands and parameters (Init, Start, Stop, ...)')
    parser.add_argument('--config', default=str(DEFAULT_CONFIG), help='device config of the manufacturer')
    parser.add_argument('--save-folder', default=None, help='folder of the save files (default: saves of dis.exe)')
    arguments = parser.parse_args()

    app = QApplication(sys.argv)
    sys.excepthook = lambda kind, error, trace: print(''.join(traceback.format_exception(kind, error, trace)), file=sys.stderr)
    model = ARISModel(ARISConfig(arguments.config), arguments.save_folder, read_only=not arguments.control)
    try:
        model.open()
    except ConnectionError as error:
        QMessageBox.critical(None, 'ARIS test', str(error))
        return 1
    window = ARISTestWindow(model, arguments.control)
    window.show()
    return app.exec()


if __name__ == '__main__':
    sys.exit(main())
