"""
Test window for the direct ARIS connection (Connection/ARIS.py), similar to the web page of dis.exe: state, monitors,
Init/Start/Stop/Clear/Save/Shutdown, pressure range, mode, live spectrum (counts per channel or relative per mass with
the species), total pressure and partial pressures.

    python -m Utility.ARISTest              read only: only requests values (and the spectrum while the device measures)
    python -m Utility.ARISTest --control    the buttons send commands (Init and Shutdown ask first)

dis.exe must be closed (it uses the same UDP port). Closing this window does not shut the ARIS down.
"""

import argparse
import sys
import traceback
from datetime import datetime
from pathlib import Path


import numpy as np
import pyqtgraph as pg


from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import (
    QApplication, QWidget, QHBoxLayout, QVBoxLayout, QGridLayout, QLabel, QPushButton, QComboBox, QDoubleSpinBox,
    QLineEdit, QCheckBox, QListWidget, QGroupBox, QMessageBox, QSplitter
)


from Connection.ARIS import ARIS_FOLDER, ARISConfig, ARISConnection, ARISSession


SAVE_FOLDER = Path(__file__).resolve().parents[1] / 'Log' / 'aris'
# masses with partial pressures in the table
PARTIAL_MASSES = [2, 4, 14, 16, 18, 28, 32, 40, 44]


class ARISTestWindow(QWidget):
    """
    :param session: measurement session on an open connection
    :param control: buttons send commands (otherwise read only)
    """

    def __init__(self, session: ARISSession, control: bool):
        super().__init__()
        self.session = session
        self.connection = session.connection
        self.control = control
        self.setWindowTitle(f'ARIS test - {session.config.name} ({session.config.ip}) - {"CONTROL" if control else "read only"}')
        self.resize(1400, 850)

        layout = QHBoxLayout(self)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        layout.addWidget(splitter)
        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        splitter.addWidget(left)

        # state
        state_box = QGroupBox('Device')
        state_grid = QGridLayout(state_box)
        self.labels: dict[str, QLabel] = {}
        names = [
            'Connection', 'State', 'Status', 'Error', 'Ready', 'Firmware', 'Range check', 'Measurement', 'Elapsed',
            'Count rate', 'Total count rate', 'Pressure', 'Pirani', 'Drift tube', 'Extraction', 'CEM', 'Heating',
            'Emission', 'Valid / stops'
        ]
        for row, name in enumerate(names):
            state_grid.addWidget(QLabel(name), row, 0)
            label = QLabel('-')
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            state_grid.addWidget(label, row, 1)
            self.labels[name] = label
        left_layout.addWidget(state_box)

        # controls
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

        self.combobox_range = QComboBox()
        self.combobox_range.addItems(session.config.rangeModes())
        self.combobox_range.setCurrentText(session.range_mode)
        self.combobox_range.currentTextChanged.connect(self.rangeChanged)
        self.combobox_mode = QComboBox()
        self.combobox_mode.addItems(['single', 'continuous'])
        self.combobox_mode.currentTextChanged.connect(lambda mode: setattr(self.session, 'mode', mode))
        self.spinbox_duration = self.spinbox(session.duration, 'duration', ' s (0 = no limit)')
        self.spinbox_spectrum_window = self.spinbox(session.spectrum_window, 'spectrum_window', ' s')
        self.spinbox_pressure_window = self.spinbox(session.pressure_window, 'pressure_window', ' s')
        self.edit_prefix = QLineEdit('ARIS_')
        self.edit_comment = QLineEdit('')
        self.checkbox_autosave = QCheckBox('Save at the end of a measurement')
        rows = [
            ('Pressure range', self.combobox_range), ('Mode', self.combobox_mode), ('Duration', self.spinbox_duration),
            ('Spectrum averaging', self.spinbox_spectrum_window), ('Pressure averaging', self.spinbox_pressure_window),
            ('Prefix', self.edit_prefix), ('Comment', self.edit_comment), ('', self.checkbox_autosave)
        ]
        for row, (name, widget) in enumerate(rows, start=2):
            control_layout.addWidget(QLabel(name), row, 0)
            control_layout.addWidget(widget, row, 1, 1, 2)
        left_layout.addWidget(control_box)

        # partial pressures
        partial_box = QGroupBox('Partial pressures (N2 equivalent, mass ± 0.5)')
        partial_grid = QGridLayout(partial_box)
        self.partial_labels: dict[int, QLabel] = {}
        for index, mass in enumerate(PARTIAL_MASSES):
            name = session.species.get(mass, '')
            partial_grid.addWidget(QLabel(f'{mass} {name}'), index // 3, (index % 3) * 2)
            label = QLabel('-')
            partial_grid.addWidget(label, index // 3, (index % 3) * 2 + 1)
            self.partial_labels[mass] = label
        left_layout.addWidget(partial_box)

        self.message_list = QListWidget()
        left_layout.addWidget(QLabel('Messages'))
        left_layout.addWidget(self.message_list, stretch=1)

        # spectrum
        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        plot_options = QHBoxLayout()
        self.combobox_plot = QComboBox()
        self.combobox_plot.addItems(['Relative per mass', 'Counts per channel'])
        self.combobox_plot.currentTextChanged.connect(self.plotChanged)
        self.checkbox_log = QCheckBox('log y')
        self.checkbox_log.toggled.connect(lambda state: self.plot.setLogMode(y=state))
        plot_options.addWidget(self.combobox_plot)
        plot_options.addWidget(self.checkbox_log)
        plot_options.addStretch()
        right_layout.addLayout(plot_options)
        self.plot = pg.PlotWidget()
        self.plot.showGrid(x=True, y=True, alpha=0.3)
        self.curve = self.plot.plot(pen=pg.mkPen('#00AEFF', width=1.5), stepMode=None)
        self.species_items: list[pg.TextItem] = []
        right_layout.addWidget(self.plot)
        splitter.addWidget(right)
        splitter.setSizes([420, 980])
        self.plotChanged()

        self.shown_messages = 0
        self.was_measuring = False
        self.timer = QTimer(self)
        self.timer.setInterval(int(session.update_interval * 1000))
        self.timer.timeout.connect(self.tick)
        self.timer.start()
        # last spectrum held by the device (read only request) and whether it is counting
        try:
            self.connection.requestSpectrum()
        except OSError as error:
            session.message(f'Spectrum request failed: {error}')
        self.tick()

    def spinbox(self, value: float, attribute: str, suffix: str) -> QDoubleSpinBox:
        spinbox = QDoubleSpinBox()
        spinbox.setRange(0, 100000)
        spinbox.setDecimals(1)
        spinbox.setValue(value)
        spinbox.setSuffix(suffix)
        spinbox.valueChanged.connect(lambda new: setattr(self.session, attribute, new))
        return spinbox

    # actions
    def run(self, name: str, function):
        """Runs a command and shows errors in the message list"""

        if not self.control:
            return
        try:
            function()
        except Exception as error:
            self.session.message(f'{name} failed: {error}')

    def init(self):
        values = self.session.config.initValues(self.session.range_mode)
        pirani = self.connection.values.get('piraniPressure', float('nan'))
        answer = QMessageBox.question(
            self, 'Initialize ARIS',
            f'Init switches on the high voltages (SEM up to {values.get("uSemTarget", 0):.0f} V, drift tube '
            f'{values.get("u0", 0):.0f} V) and the filament (emission {values.get("ieTarget", 0):g} µA, '
            f'{self.session.range_mode}).\n\nThe pressure must be below 1E-4 mbar (Pirani reading now: {pirani:g}).\n\nInitialize?'
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.run('Init', self.session.init)

    def start(self):
        self.run('Start', self.session.start)

    def stop(self):
        self.run('Stop', self.session.stop)

    def clear(self):
        self.run('Clear', self.session.clear)

    def save(self):
        try:
            self.session.saveData(SAVE_FOLDER, self.edit_prefix.text(), self.edit_comment.text())
        except Exception as error:
            self.session.message(f'Save failed: {error}')

    def shutdown(self):
        answer = QMessageBox.question(self, 'Shut down ARIS', 'Stop the measurement and switch off voltages and filament?')
        if answer == QMessageBox.StandardButton.Yes:
            self.run('Shutdown', self.session.shutdown)

    def rangeChanged(self, range_mode: str):
        if self.control:
            self.run('Range', lambda: self.session.setRange(range_mode))
        else:
            # read only: only the pressure map for the shown pressure
            self.session.range_mode = range_mode
            self.session.pressure_map = self.session.config.pressureMap(range_mode)

    # display
    def plotChanged(self, *args):
        per_mass = self.combobox_plot.currentText() == 'Relative per mass'
        self.plot.setLabel('bottom', 'Mass [u]' if per_mass else 'Channel (5.5 ns)')
        self.plot.setLabel('left', 'Relative per mass unit' if per_mass else 'Counts')
        for item in self.species_items:
            self.plot.removeItem(item)
        self.species_items = []
        if per_mass:
            for mass, name in self.session.species.items():
                item = pg.TextItem(f'{mass}\n{name}', color='#AAAAAA', anchor=(0.5, 1))
                self.plot.addItem(item, ignoreBounds=True)
                self.species_items.append(item)
        self.updatePlot()

    def updatePlot(self):
        per_mass = self.combobox_plot.currentText() == 'Relative per mass'
        if per_mass:
            x, y = self.session.masses, self.session.relativeSpectrum()
        else:
            x, y = np.arange(len(self.session.masses)), self.session.spectrumCounts()
        if self.checkbox_log.isChecked():
            y = np.where(y > 0, y, np.nan)
        self.curve.setData(x, y, connect='finite')
        if per_mass:
            top = np.nanmax(y) if np.any(np.isfinite(y)) else 1
            for item, mass in zip(self.species_items, self.session.species):
                inside = (self.session.masses > mass - 0.5) & (self.session.masses < mass + 0.5)
                height = np.nanmax(y[inside]) if np.any(np.isfinite(y[inside])) else 0
                # only label peaks that are there (otherwise all labels pile up at the bottom)
                visible = bool(np.isfinite(height) and height > 0 and (self.checkbox_log.isChecked() or height >= 0.01 * top))
                item.setVisible(visible)
                if visible:
                    item.setPos(mass, np.log10(height) if self.checkbox_log.isChecked() else height)

    def tick(self):
        session, connection = self.session, self.connection
        try:
            session.tick()
        except Exception as error:
            session.message(f'Update failed: {error}')
        if self.was_measuring and not session.measuring and self.checkbox_autosave.isChecked():
            self.save()
        self.was_measuring = session.measuring

        values = connection.values
        state = connection.state
        set_label = lambda name, text: self.labels[name].setText(text)
        last = f'{(datetime.now().timestamp() - connection.last_reply):.1f} s ago' if connection.last_reply else 'never'
        set_label('Connection', f'{connection.config.ip}:{connection.config.port}, last reply {last}')
        set_label('State', state)
        self.labels['State'].setStyleSheet(
            'color: #1DFF00' if state == 'online' else 'color: #FF2600' if state in ('disconnected', 'hash mismatch') else ''
        )
        set_label('Status', f'{connection.status_text} ({connection.status})')
        set_label('Error', f'{connection.error_text} ({connection.error})')
        self.labels['Error'].setStyleSheet('color: #FF2600' if connection.error > 1 else '')
        set_label('Ready', 'Ready' if connection.raw_values.get('ready') else 'NotReady')
        set_label('Firmware', '.'.join(map(str, connection.firmware)) + f', hw rev {connection.raw_values.get("hwRevision", "-")}')
        rate = session.count_rate
        check = 'UnderRange' if rate < 50 else 'InRange' if rate <= 10000 else 'OverRange'
        set_label('Range check', f'{check} ({session.range_mode})' if session.measuring else '-')
        set_label('Measurement', ('running' if session.measuring else 'stopped') + f' (device {"counting" if connection.running else "idle"})')
        set_label('Elapsed', f'{session.elapsed:.1f} s')
        set_label('Count rate', f'{rate:.1f} /s')
        set_label('Total count rate', f'{session.total_count_rate:.1f} /s')
        set_label('Pressure', f'{session.average_pressure:.3E} mbar (now {session.pressure:.2E})')
        set_label('Pirani', f'{values.get("piraniPressure", float("nan")):g} (raw)')
        set_label('Drift tube', f'{values.get("driftTubeVoltageMonitor", float("nan")):.1f} V')
        set_label('Extraction', f'{values.get("extractionVoltageMonitor", float("nan")):.1f} V')
        set_label('CEM', f'{values.get("cemVoltageMonitor", float("nan")):.0f} V')
        set_label('Heating', f'{values.get("heatingCurrentMonitor", float("nan")):.3f} A')
        set_label('Emission', f'{values.get("emissionCurrentMonitor", float("nan")):.1f} µA')
        set_label('Valid / stops', f'{connection.raw_values.get("totalValids", "-")} / {connection.raw_values.get("totalStops", "-")}')

        for mass, label in self.partial_labels.items():
            label.setText(f'{session.partialPressure(mass):.2E}')

        online = state == 'online'
        enabled = {
            'Init': state == 'not initialized', 'Start': online and not session.measuring, 'Stop': session.measuring,
            'Clear': online, 'Save': True, 'Shutdown': online
        }
        for name, button in self.buttons.items():
            button.setEnabled(enabled[name] and (self.control or name == 'Save'))

        for timestamp, text in session.messages[self.shown_messages:]:
            self.message_list.addItem(f'{datetime.fromtimestamp(timestamp):%H:%M:%S}  {text}')
            self.message_list.scrollToBottom()
        self.shown_messages = len(session.messages)
        self.updatePlot()

    def closeEvent(self, event):
        """Closes the socket (the ARIS stays in its state; a running measurement of this window is stopped)"""

        self.timer.stop()
        if self.control and self.session.measuring:
            self.run('Stop', self.session.stop)
        self.connection.close()
        super().closeEvent(event)


def main():
    parser = argparse.ArgumentParser(description='Test window for the direct ARIS connection')
    parser.add_argument('--control', action='store_true', help='allow commands (Init, Start, Stop, Clear, Shutdown)')
    parser.add_argument('--config', default=str(ARIS_FOLDER / 'devcfg' / 'ARIS_3-C-01-3.json'), help='device config of the manufacturer')
    parser.add_argument('--range', default=None, help='pressure range (default: from the config)')
    arguments = parser.parse_args()

    app = QApplication(sys.argv)
    sys.excepthook = lambda kind, error, trace: print(''.join(traceback.format_exception(kind, error, trace)), file=sys.stderr)
    config = ARISConfig(arguments.config)
    try:
        connection = ARISConnection(config).open()
    except ConnectionError as error:
        QMessageBox.critical(None, 'ARIS test', str(error))
        return 1
    window = ARISTestWindow(ARISSession(connection, arguments.range), arguments.control)
    window.show()
    return app.exec()


if __name__ == '__main__':
    sys.exit(main())
