from pathlib import Path
from typing import Callable


import numpy as np
import pyqtgraph as pg

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QFontMetrics
from PyQt6.QtWidgets import (
    QVBoxLayout, QHBoxLayout, QGridLayout, QLabel, QComboBox, QPushButton, QTreeWidget, QTreeWidgetItem, QTableWidget,
    QTableWidgetItem, QDialog, QHeaderView, QSplitter, QWidget, QMessageBox
)


from Config.StylesConf import Colors

from Utility.Layouts import IndicatorLedButton, FilePath, IconButton, DoubleSpinBox
from Utility.Dialogs import showMessageBox
from Utility.FileDialogs import selectFolderDialog
from Utility.Icons import getIcon
from Utility.ARISAnalysis import (
    Gas, ARISMeasurement, Pump, PUMP_KEYS, AIR_N2, AIR_O2, PILEUP_WARNING, LEAK_GAS_PRESSURE, loadPumps, savePumps,
    listMeasurements, leakGasText, labelsWithoutOverlap
)


def arrangeLabels(plot: pg.PlotWidget, labels: list[tuple[pg.TextItem, float, float]]):
    """
    Shows the labels of the highest peaks in the plot, labels that would overlap them are hidden (zoom in for more)

    :param plot: plot of the labels
    :param labels: (item, mass, height of the peak) of the labels
    """

    if not labels:
        return
    view_box = plot.getViewBox()
    x_min, x_max = view_box.viewRange()[0]
    if view_box.width() <= 0 or x_max <= x_min:
        return
    # rotated labels: their width on the x axis is the height of the text (with a small gap)
    label_pixels = QFontMetrics(labels[0][0].textItem.font()).height() + 2
    label_width = label_pixels * (x_max - x_min) / view_box.width()
    shown = labelsWithoutOverlap([mass for _, mass, _ in labels], [height for _, _, height in labels], label_width)
    for (item, _, _), show in zip(labels, shown):
        item.setVisible(show)


class PumpsDialog(QDialog):
    """
    Pumps for the leak rates: name and pumping speed per gas in l/s at the flange (empty: the N2 value is used)

    :param pumps: pumps to edit
    """

    def __init__(self, pumps: list[Pump], *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setWindowTitle('Pumps')
        self.resize(560, 300)

        self.main_layout = QVBoxLayout()
        self.setLayout(self.main_layout)
        info = QLabel('Pumping speeds in l/s at the pump flange (datasheet). Gases without own value (H₂O, O₂, CO₂, IPA, ...) use N2.')
        info.setWordWrap(True)
        self.main_layout.addWidget(info)

        self.table = QTableWidget(0, 1 + len(PUMP_KEYS))
        self.table.setHorizontalHeaderLabels(['Name'] + [f'{key} [l/s]' for key in PUMP_KEYS])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.main_layout.addWidget(self.table)
        for pump in pumps:
            self.addRow(pump)

        buttons_hbox = QHBoxLayout()
        self.main_layout.addLayout(buttons_hbox)
        self.button_add = QPushButton('Add')
        self.button_add.setToolTip('New pump')
        self.button_add.clicked.connect(lambda: self.addRow(Pump('New pump', {'N2': 0})))
        buttons_hbox.addWidget(self.button_add)
        self.button_remove = QPushButton('Remove')
        self.button_remove.setToolTip('Removes the selected pump')
        self.button_remove.clicked.connect(lambda: self.table.removeRow(self.table.currentRow()))
        buttons_hbox.addWidget(self.button_remove)
        buttons_hbox.addStretch(1)
        self.button_cancel = QPushButton('Cancel')
        self.button_cancel.clicked.connect(self.reject)
        buttons_hbox.addWidget(self.button_cancel)
        self.button_save = QPushButton('Save')
        self.button_save.setToolTip('Stores the pumps in the settings')
        self.button_save.clicked.connect(self.save)
        buttons_hbox.addWidget(self.button_save)

    def addRow(self, pump: Pump):
        """Adds a row for a pump"""

        row = self.table.rowCount()
        self.table.insertRow(row)
        self.table.setItem(row, 0, QTableWidgetItem(pump.name))
        for column, key in enumerate(PUMP_KEYS, start=1):
            value = pump.speeds.get(key)
            self.table.setItem(row, column, QTableWidgetItem('' if value is None else f'{value:g}'))

    def pumps(self) -> list[Pump] | None:
        """Pumps of the table, None (and a message) if a value is not a number"""

        pumps = []
        for row in range(self.table.rowCount()):
            name = self.table.item(row, 0).text().strip() if self.table.item(row, 0) else ''
            if not name:
                continue
            speeds = {}
            for column, key in enumerate(PUMP_KEYS, start=1):
                text = self.table.item(row, column).text().strip() if self.table.item(row, column) else ''
                if not text:
                    continue
                try:
                    speeds[key] = float(text)
                except ValueError:
                    showMessageBox(self, QMessageBox.Icon.Warning, 'Pumps', f'"{text}" of {name} ({key}) is not a number.')
                    return None
            pumps.append(Pump(name, speeds))
        return pumps

    def save(self):
        """Stores the pumps and closes the dialog"""

        pumps = self.pumps()
        if pumps is None:
            return
        savePumps(pumps)
        self.accept()


class SortTreeWidgetItem(QTreeWidgetItem):
    """Item of a tree widget that sorts by the value in SORT_ROLE of a column (e.g. numbers), else by the text"""

    SORT_ROLE = Qt.ItemDataRole.UserRole + 1

    def __lt__(self, other: QTreeWidgetItem) -> bool:
        column = self.treeWidget().sortColumn() if self.treeWidget() is not None else 0
        value, other_value = self.data(column, self.SORT_ROLE), other.data(column, self.SORT_ROLE)
        if value is not None and other_value is not None:
            return value < other_value
        return self.text(column).lower() < other.text(column).lower()


class SavedSpectraVBoxLayout(QVBoxLayout):
    """
    Saved ARIS spectra of a folder (save files of dis.exe or Ion Commander): overlay or difference to a baseline,
    partial pressures of the selected gases and leak rates with the pumping speed of a pump

    :param save_folder_function: returns the save folder of the ARIS panel (default folder)
    """

    # columns of the file list
    COLUMNS = ['File', 'Time', 'Pressure [mbar]', 'Range', 'Leak gases (share)']
    COLUMN_TIME = 1
    COLUMN_PRESSURE = 2

    def __init__(self, save_folder_function: Callable[[], Path | None], *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.save_folder_function = save_folder_function
        # loaded measurements {path: (modification time, measurement)}
        self.cache: dict[Path, tuple[float, ARISMeasurement]] = {}
        self.measurements: list[ARISMeasurement] = []
        self.pumps = loadPumps()
        # baseline chosen by the user (None: the earliest checked measurement, Path(): "None" chosen)
        self.chosen_baseline: Path | None = None
        self.curves: list[pg.PlotDataItem] = []
        self.label_items: list[pg.TextItem] = []
        # shown labels: (item, mass, height of the peak)
        self.shown_labels: list[tuple[pg.TextItem, float, float]] = []
        self.plotted: list[tuple[np.ndarray, np.ndarray]] = []

        # Folder
        folder_hbox = QHBoxLayout()
        self.addLayout(folder_hbox)
        folder_hbox.addWidget(QLabel('Folder'))
        self.file_path_folder = FilePath(function=self.selectFolder)
        self.file_path_folder.setToolTip('Folder with the save files (default: save folder of the ARIS panel)')
        folder_hbox.addWidget(self.file_path_folder, 1)
        self.button_refresh = IconButton()
        self.button_refresh.setIcon(getIcon('refresh.svg'))
        self.button_refresh.setToolTip('Reads the folder again (new measurements)')
        self.button_refresh.clicked.connect(self.loadFolder)
        folder_hbox.addWidget(self.button_refresh)

        self.splitter = QSplitter(Qt.Orientation.Vertical)
        self.splitter.setChildrenCollapsible(False)
        self.addWidget(self.splitter, stretch=1)

        # File list
        self.tree_files = QTreeWidget()
        self.tree_files.setColumnCount(len(self.COLUMNS))
        self.tree_files.setHeaderLabels(self.COLUMNS)
        self.tree_files.setRootIsDecorated(False)
        self.tree_files.setToolTip('Check the spectra to show (click a column header to sort). Leak gases: fingerprint found, with the share of the total pressure')
        self.tree_files.itemChanged.connect(self.selectionChanged)
        # sorted by clicking the column header (again: other direction), newest first at the start
        self.tree_files.setSortingEnabled(True)
        self.tree_files.sortByColumn(self.COLUMN_TIME, Qt.SortOrder.DescendingOrder)
        self.splitter.addWidget(self.tree_files)

        # Plot with its options
        plot_widget = QWidget()
        plot_vbox = QVBoxLayout()
        plot_vbox.setContentsMargins(0, 0, 0, 0)
        plot_widget.setLayout(plot_vbox)
        self.splitter.addWidget(plot_widget)
        options_hbox = QHBoxLayout()
        options_hbox.setAlignment(Qt.AlignmentFlag.AlignLeft)
        plot_vbox.addLayout(options_hbox)
        options_hbox.addWidget(QLabel('Baseline'))
        self.combobox_baseline = QComboBox()
        self.combobox_baseline.setMinimumContentsLength(20)
        self.combobox_baseline.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.combobox_baseline.setToolTip('Measurement before the test (spray He/N₂/IPA): differences and leak rates are relative to it')
        self.combobox_baseline.currentIndexChanged.connect(self.update)
        self.combobox_baseline.activated.connect(self.baselineChosen)
        options_hbox.addWidget(self.combobox_baseline)
        self.button_difference = IndicatorLedButton('Difference')
        self.button_difference.setToolTip('Shows the difference to the baseline (test − baseline) instead of the spectra')
        self.button_difference.clicked.connect(self.update)
        options_hbox.addWidget(self.button_difference)
        self.button_log = IndicatorLedButton('log y', initial_state=True)
        self.button_log.setToolTip('Logarithmic y axis (not for the difference)')
        self.button_log.clicked.connect(self.update)
        options_hbox.addWidget(self.button_log)
        self.button_labels = IndicatorLedButton('Species', initial_state=True)
        self.button_labels.setToolTip('Species on the peaks, leak gases in their color')
        self.button_labels.clicked.connect(self.update)
        options_hbox.addWidget(self.button_labels)

        self.plot = pg.PlotWidget()
        self.plot.showGrid(x=True, y=True, alpha=0.3)
        self.plot.setLabel('bottom', 'mass [u]')
        # the values are mbar/u or relative: no SI factor on the axis
        self.plot.getAxis('left').enableAutoSIPrefix(False)
        self.plot.getViewBox().setMouseMode(pg.ViewBox.RectMode)
        self.plot.setMouseEnabled(x=True, y=False)
        self.plot.setLimits(xMin=0)
        self.plot.getViewBox().sigXRangeChanged.connect(self.updateYRange)
        # labels that would overlap are hidden (the highest peak stays), zooming shows more
        self.plot.getViewBox().sigXRangeChanged.connect(lambda *args: arrangeLabels(self.plot, self.shown_labels))
        self.plot.getViewBox().sigResized.connect(lambda *args: arrangeLabels(self.plot, self.shown_labels))
        self.legend = self.plot.addLegend(offset=(-10, 10))
        plot_vbox.addWidget(self.plot, stretch=1)

        # Gases, pump and the table
        table_widget = QWidget()
        table_vbox = QVBoxLayout()
        table_vbox.setContentsMargins(0, 0, 0, 0)
        table_widget.setLayout(table_vbox)
        self.splitter.addWidget(table_widget)
        gases_grid = QGridLayout()
        table_vbox.addLayout(gases_grid)
        gases_grid.addWidget(QLabel('Gases'), 0, 0)
        self.gas_buttons: dict[Gas, IndicatorLedButton] = {}
        leak_gases = {pressure_gas: leak_gas for leak_gas, pressure_gas in LEAK_GAS_PRESSURE.items()}
        for index, gas in enumerate(Gas):
            button = IndicatorLedButton(gas.value.name, initial_state=gas in leak_gases)
            tooltip = f'Partial pressure of {gas.value.name}: mass {gas.value.mass}, {gas.value.fraction:.0%} of its ions there, sensitivity {gas.value.sensitivity:g} relative to N₂'
            if gas in leak_gases:
                tooltip += '\nLeak gas: the cell is in its color if its fingerprint is found in the spectrum'
                button.label.setStyleSheet(f'color: {leak_gases[gas].color}')
            button.setToolTip(tooltip)
            button.clicked.connect(self.updateTable)
            gases_grid.addWidget(button, 0, index + 1)
            self.gas_buttons[gas] = button

        pump_hbox = QHBoxLayout()
        pump_hbox.setAlignment(Qt.AlignmentFlag.AlignLeft)
        table_vbox.addLayout(pump_hbox)
        pump_hbox.addWidget(QLabel('Pump'))
        self.combobox_pump = QComboBox()
        self.combobox_pump.setToolTip('Pump for the leak rate Q = Δp · S_eff (Δp to the baseline)')
        self.combobox_pump.currentIndexChanged.connect(self.updateTable)
        pump_hbox.addWidget(self.combobox_pump)
        self.button_pumps = QPushButton('Pumps...')
        self.button_pumps.setToolTip('Add, change or remove pumps')
        self.button_pumps.clicked.connect(self.editPumps)
        pump_hbox.addWidget(self.button_pumps)
        pump_hbox.addWidget(QLabel('Line conductance'))
        self.spinbox_conductance = DoubleSpinBox(default=0, step_size=10, input_range=(0, 100000), decimals=0, buttons=False)
        self.spinbox_conductance.setToolTip('Conductance of the tube/valve between chamber and pump in l/s: S_eff = 1 / (1/S + 1/C).\n0: the speed at the pump flange (the leak rates are then upper estimates)')
        self.spinbox_conductance.valueChanged.connect(self.updateTable)
        pump_hbox.addWidget(self.spinbox_conductance)
        pump_hbox.addWidget(QLabel('l/s'))
        self.fillPumps()

        self.table = QTableWidget()
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setToolTip('Partial pressures (N₂ equivalent, sensitivity corrected), Δp to the baseline and the leak rate Q = Δp · S_eff')
        table_vbox.addWidget(self.table, stretch=1)
        # mostly the plot: it is hard to read if it is small
        self.splitter.setSizes([110, 600, 200])

        self.setFolder(str(self.save_folder_function() or ''))

    # folder and files
    def selectFolder(self) -> str | None:
        """Dialog for the folder, returns it (None if cancelled)"""

        folder = selectFolderDialog(None, 'Folder of the ARIS save files', self.file_path_folder.path)
        if not folder:
            return None
        self.setFolder(folder)
        return folder

    def setFolder(self, folder: str):
        """Shows the save files of a folder"""

        self.file_path_folder.setPath(folder)
        self.loadFolder()

    def measurement(self, path: Path) -> ARISMeasurement | None:
        """Loaded measurement of a file (cached), None if it is not an ARIS save file"""

        modified = path.stat().st_mtime
        cached = self.cache.get(path)
        if cached is not None and cached[0] == modified:
            return cached[1]
        try:
            measurement = ARISMeasurement(path)
        except (ValueError, KeyError, TypeError, OSError):
            return None
        self.cache[path] = (modified, measurement)
        return measurement

    def loadFolder(self):
        """Reads the save files of the folder into the list (checked files stay checked)"""

        checked = {measurement.path for measurement in self.checkedMeasurements()}
        self.tree_files.blockSignals(True)
        # sorted once at the end (not after every added item)
        self.tree_files.setSortingEnabled(False)
        self.tree_files.clear()
        self.measurements = []
        for path in listMeasurements(self.file_path_folder.path) if self.file_path_folder.path else []:
            measurement = self.measurement(path)
            if measurement is None:
                continue
            self.measurements.append(measurement)
            pileup = ' ⚠ pile-up' if measurement.pileup > PILEUP_WARNING else ''
            item = SortTreeWidgetItem([
                path.stem,
                f'{measurement.time:%Y-%m-%d %H:%M:%S}',
                f'{measurement.pressure:.2E}{pileup}',
                measurement.range_mode,
                leakGasText(measurement.leak_gases)
            ])
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(0, Qt.CheckState.Checked if path in checked else Qt.CheckState.Unchecked)
            item.setData(0, Qt.ItemDataRole.UserRole, len(self.measurements) - 1)
            item.setData(self.COLUMN_TIME, SortTreeWidgetItem.SORT_ROLE, measurement.time.timestamp())
            item.setData(self.COLUMN_PRESSURE, SortTreeWidgetItem.SORT_ROLE, float(measurement.pressure))
            if measurement.pileup > PILEUP_WARNING:
                item.setToolTip(2, f'{measurement.pileup:.1f} counts per valid event: spectrum and pressure are distorted (detector pile-up)')
            self.tree_files.addTopLevelItem(item)
        for column in range(len(self.COLUMNS)):
            self.tree_files.resizeColumnToContents(column)
        self.tree_files.setSortingEnabled(True)
        self.tree_files.blockSignals(False)
        self.selectionChanged()

    def checkedMeasurements(self) -> list[ARISMeasurement]:
        """Checked measurements, oldest first"""

        checked = []
        for index in range(self.tree_files.topLevelItemCount()):
            item = self.tree_files.topLevelItem(index)
            if item.checkState(0) == Qt.CheckState.Checked:
                checked.append(self.measurements[item.data(0, Qt.ItemDataRole.UserRole)])
        return sorted(checked, key=lambda measurement: measurement.time)

    def baseline(self) -> ARISMeasurement | None:
        """Baseline of the combobox (None: no baseline)"""

        path = self.combobox_baseline.currentData()
        return next((measurement for measurement in self.checkedMeasurements() if measurement.path == path), None)

    def baselineChosen(self, *args: object):
        """Baseline chosen by the user: it stays while it is checked ("None" too)"""

        path = self.combobox_baseline.currentData()
        self.chosen_baseline = path if path is not None else Path()

    def selectionChanged(self, *args: object):
        """Checked files changed: baseline choices (the earliest is the default), plot and table"""

        checked = self.checkedMeasurements()
        self.combobox_baseline.blockSignals(True)
        self.combobox_baseline.clear()
        self.combobox_baseline.addItem('None', None)
        for measurement in checked:
            self.combobox_baseline.addItem(measurement.path.stem, measurement.path)
        # the opened list shows the whole file names, the closed combobox may cut them off
        metrics = self.combobox_baseline.fontMetrics()
        names = [self.combobox_baseline.itemText(index) for index in range(self.combobox_baseline.count())]
        self.combobox_baseline.view().setMinimumWidth(max(metrics.horizontalAdvance(name) for name in names) + 40)
        index = self.combobox_baseline.findData(self.chosen_baseline) if self.chosen_baseline is not None else -1
        if self.chosen_baseline == Path():
            index = 0
        elif index < 0 and len(checked) > 1:
            index = 1
        self.combobox_baseline.setCurrentIndex(max(index, 0))
        self.combobox_baseline.blockSignals(False)
        self.plot.enableAutoRange(axis=pg.ViewBox.XAxis)
        self.update()

    # plot
    def update(self, *args: object):
        """Plot and table"""

        self.updatePlot()
        self.updateTable()

    def updatePlot(self):
        """Spectra (dp/dm in mbar/u) or their difference to the baseline, with the species labels"""

        for curve in self.curves:
            self.plot.removeItem(curve)
        self.curves = []
        self.legend.clear()
        self.plotted = []
        checked = self.checkedMeasurements()
        baseline = self.baseline()
        difference = self.button_difference.value() and baseline is not None
        log = self.button_log.value() and not difference
        self.plot.setLogMode(y=log)
        self.plot.setLabel('left', 'Δ dp/dm [mbar/u] (test − baseline)' if difference else 'dp/dm [mbar/u] (N₂ equivalent)')

        for index, measurement in enumerate(checked):
            if difference and measurement is baseline:
                continue
            x = measurement.masses
            y = measurement.dpdm - baseline.dpdmAt(x) if difference else measurement.dpdm
            if log:
                x, y = x[y > 0], y[y > 0]
            name = f'{measurement.path.stem} ({measurement.pressure:.2E} mbar)'
            width = 2 if measurement is baseline and not difference else 1.2
            curve = self.plot.plot(x, y, pen=pg.mkPen(Colors.colors[index % len(Colors.colors)], width=width), name=name)
            self.curves.append(curve)
            self.plotted.append((x, y))
        self.updateLabels(checked, baseline if difference else None, log)
        self.updateYRange()

    def updateLabels(self, checked: list[ARISMeasurement], baseline: ARISMeasurement | None, log: bool):
        """
        Species on the peaks of all checked spectra (one label per nominal mass at the highest curve), peaks of a leak
        gas in its color if its fingerprint is found in one of the spectra

        :param checked: checked measurements
        :param baseline: baseline for the difference (None: spectra)
        :param log: logarithmic y axis
        """

        masses = {}
        found = {leak_gas for measurement in checked for leak_gas in measurement.leak_gases}
        for measurement in checked:
            if not measurement.peaks:
                continue
            top = max(peak.height for peak in measurement.peaks)
            for peak in measurement.peaks:
                if peak.certain and (peak.height >= 3E-3 * top or peak.leak_gas is not None):
                    masses[peak.nominal] = peak
        labels = []
        if self.button_labels.value():
            for nominal, peak in sorted(masses.items()):
                heights = []
                for x, y in self.plotted:
                    inside = (x >= nominal - 0.4) & (x <= nominal + 0.4)
                    if np.any(inside):
                        heights.append(np.max(y[inside]) if baseline is None else y[inside][np.argmax(np.abs(y[inside]))])
                if not heights:
                    continue
                height = max(heights, key=abs)
                if log and height <= 0:
                    continue
                labels.append((peak, height))
        while len(self.label_items) < len(labels):
            item = pg.TextItem('', anchor=(0, 0.5), angle=90)
            self.plot.addItem(item, ignoreBounds=True)
            self.label_items.append(item)
        for item, (peak, height) in zip(self.label_items, labels):
            item.setText(peak.label)
            item.setColor(peak.leak_gas.color if peak.leak_gas in found else pg.getConfigOption('foreground'))
            item.setToolTip(peak.candidates)
            item.setAnchor((0, 0.5) if height >= 0 else (1, 0.5))
            item.setPos(peak.mass, np.log10(height) if log else height)
        for item in self.label_items[len(labels):]:
            item.hide()
        self.shown_labels = [(item, peak.mass, height) for item, (peak, height) in zip(self.label_items, labels)]
        arrangeLabels(self.plot, self.shown_labels)

    def updateYRange(self, *args: object):
        """y range of the shown x range (log: smallest to largest value, linear: from 0 or the most negative value)"""

        view_box = self.plot.getViewBox()
        view_box.disableAutoRange(axis=pg.ViewBox.YAxis)
        x_min, x_max = view_box.viewRange()[0]
        shown = [y[(x >= x_min) & (x <= x_max) & np.isfinite(y)] for x, y in self.plotted]
        shown = np.concatenate(shown) if shown else np.array([])
        if not shown.size:
            return
        if self.plot.getPlotItem().ctrl.logYCheck.isChecked():
            positive = shown[shown > 0]
            if positive.size:
                low, high = np.log10(positive.min()), np.log10(positive.max())
                self.plot.setYRange(low, high + (high - low) * 0.4 + 0.1, padding=0)
        else:
            low, high = min(shown.min(), 0), max(shown.max(), 0)
            span = (high - low) or 1
            self.plot.setYRange(low - (0.3 * span if low < 0 else 0), high + 0.3 * span, padding=0)

    # pumps and table
    def fillPumps(self):
        """Fills the pump combobox (keeps the selection)"""

        current = self.combobox_pump.currentText()
        self.combobox_pump.blockSignals(True)
        self.combobox_pump.clear()
        for pump in self.pumps:
            speeds = ', '.join(f'{key} {value:g}' for key, value in pump.speeds.items())
            self.combobox_pump.addItem(f'{pump.name} ({speeds} l/s)', pump.name)
        index = self.combobox_pump.findData(current.split(' (')[0])
        self.combobox_pump.setCurrentIndex(max(index, 0))
        self.combobox_pump.blockSignals(False)

    def editPumps(self):
        """Dialog for the pumps"""

        dialog = PumpsDialog(self.pumps)
        if dialog.exec():
            self.pumps = loadPumps()
            self.fillPumps()
            self.updateTable()

    def pump(self) -> Pump | None:
        """Pump of the combobox"""
        return next((pump for pump in self.pumps if pump.name == self.combobox_pump.currentData()), None)

    def updateTable(self, *args: object):
        """Partial pressures of the selected gases, Δp to the baseline, leak rates and notes"""

        gases = [gas for gas, button in self.gas_buttons.items() if button.value()]
        checked = self.checkedMeasurements()
        baseline = self.baseline()
        pump = self.pump()
        conductance = self.spinbox_conductance.value()
        headers = ['File', 'Δt [min]', 'p [mbar]']
        for gas in gases:
            headers.append(f'{gas.value.name} [mbar]')
            if baseline is not None:
                headers += [f'Δ{gas.value.name} [mbar]', f'Q {gas.value.name} [mbar·l/s]']
        headers += ['Leak gases (share)', 'Notes']
        self.table.clear()
        self.table.setColumnCount(len(headers))
        self.table.setHorizontalHeaderLabels(headers)
        self.table.setRowCount(len(checked))
        leak_gases = {pressure_gas: leak_gas for leak_gas, pressure_gas in LEAK_GAS_PRESSURE.items()}

        for row, measurement in enumerate(checked):
            reference_time = baseline.time if baseline is not None else checked[0].time
            values = [measurement.path.stem, f'{(measurement.time - reference_time).total_seconds() / 60:+.1f}', f'{measurement.pressure:.2E}']
            colors = [None, None, None]
            for gas in gases:
                pressure = measurement.gasPressure(gas)
                leak_gas = leak_gases.get(gas)
                found = leak_gas is not None and leak_gas in measurement.leak_gases
                values.append(f'{pressure:.2E}')
                colors.append(leak_gas.color if found else None)
                if baseline is not None:
                    delta = pressure - baseline.gasPressure(gas)
                    speed = pump.speed(gas, conductance) if pump is not None else 0
                    values += [f'{delta:+.2E}', f'{delta * speed:+.2E}' if speed and measurement is not baseline else '-']
                    colors += [leak_gas.color if found and delta > 0 else None, None]
            values += [leakGasText(measurement.leak_gases), self.notes(measurement, baseline, gases, pump, conductance)]
            colors += [None, None]
            for column, (text, color) in enumerate(zip(values, colors)):
                item = QTableWidgetItem(text)
                if color is not None:
                    item.setForeground(QColor(color))
                if measurement is baseline:
                    font = item.font()
                    font.setBold(True)
                    item.setFont(font)
                self.table.setItem(row, column, item)
        self.table.resizeColumnsToContents()

    @staticmethod
    def notes(measurement: ARISMeasurement, baseline: ARISMeasurement | None, gases: list[Gas], pump: Pump | None, conductance: float) -> str:
        """
        Notes of a measurement: baseline, pile-up, other range, the air part of a N₂ increase (from O₂)

        :param measurement: measurement of the row
        :param baseline: baseline (None: no baseline)
        :param gases: selected gases
        :param pump: pump for the leak rates
        :param conductance: line conductance in l/s
        """

        notes = []
        if measurement is baseline:
            notes.append('baseline')
        if measurement.pileup > PILEUP_WARNING:
            notes.append(f'⚠ pile-up ({measurement.pileup:.1f} counts/event)')
        if baseline is not None and measurement.range_mode != baseline.range_mode:
            notes.append(f'⚠ other range than the baseline ({measurement.range_mode})')
        if baseline is not None and measurement is not baseline and Gas.N2 in gases:
            # spraying N₂ on an air leak: O₂ drops, an opened leak: N₂ and O₂ rise
            delta_air = (measurement.gasPressure(Gas.O2) - baseline.gasPressure(Gas.O2)) / AIR_O2
            delta_n2 = measurement.gasPressure(Gas.N2) - baseline.gasPressure(Gas.N2) - AIR_N2 * delta_air
            speed = pump.speed(Gas.N2, conductance) if pump is not None else 0
            rate = f' → Q ≈ {delta_n2 * speed:+.1E} mbar·l/s' if speed else ''
            notes.append(f'air part (from O₂) {delta_air:+.1E} mbar, excess N₂ {delta_n2:+.1E} mbar{rate}')
        return ', '.join(notes)
