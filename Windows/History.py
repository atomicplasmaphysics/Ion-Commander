from __future__ import annotations
from typing import TYPE_CHECKING
import re
import threading
from math import ceil
from datetime import datetime, timedelta


import numpy as np

import pyqtgraph as pg

from PyQt6.QtWidgets import (
    QSplitter, QWidget, QBoxLayout, QHBoxLayout, QVBoxLayout, QPushButton, QGroupBox, QListWidget, QListWidgetItem,
    QApplication, QLabel, QMessageBox, QGraphicsPathItem, QToolButton, QSpinBox
)
from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QPainterPath, QCloseEvent, QColor


from Config.GlobalConf import GlobalConf, DefaultParams
from Config.StylesConf import Colors

from DB.db import DB

from Utility.Functions import mergeArraysFirstColumn
from Utility.FileDialogs import selectFileDialog
from Utility.Dialogs import showMessageBox
from Utility.Layouts import TabWidget, TimeCanvas, IndicatorLedButton, DateTimeEdit, FilePath, ComboBox, plotBackground
from Utility.PressureFit import FitModel, PressureFitResult

if TYPE_CHECKING:
    from Windows.Main import MainWindow


class HistoryWindow(TabWidget):
    """
    Widget for displaying parameter histories

    :param parent: parent widget
    """

    # result of a fit from the fit thread: (request id, model, curve label, PressureFitResult or exception)
    fitFinished = pyqtSignal(object)

    def __init__(self, parent: MainWindow, database: DB):
        super().__init__(parent)

        self.database = database

        self.main_layout = QBoxLayout(QBoxLayout.Direction.TopToBottom)
        margins = self.main_layout.contentsMargins()
        self.main_layout.setContentsMargins(margins.left(), margins.top(), margins.right(), 4)
        self.setLayout(self.main_layout)

        # SPLITTER
        self.splitter = QSplitter(Qt.Orientation.Vertical)
        self.splitter.setChildrenCollapsible(False)
        self.main_layout.addWidget(self.splitter)

        # PARAMETER SELECTION
        self.selection_widget = QWidget()
        self.selection_hbox = QHBoxLayout()
        self.selection_widget.setLayout(self.selection_hbox)

        self.update_timer = QTimer()
        self.update_timer.timeout.connect(self.updatePreview)
        self.update_timer.setInterval(DefaultParams.update_timer_time)

        # downsampling: data is averaged in time buckets inside the database (about <points_per_pixel> points per pixel of the plot).
        # When zooming/panning, the visible range is loaded again with a finer resolution (debounced by the refine timer)
        self.points_per_pixel = 2
        self.selected_range: tuple[int, int] | None = None
        self.loaded_range: tuple[int, int] | None = None
        self.loaded_bucket = 1
        self.plotting = False
        self.event_lines: list[pg.InfiniteLine] = []
        # label and tooltip of every event line, events closer than a label are shown with one label (arrangeEventLabels)
        self.event_texts: list[tuple[str, str]] = []
        self.envelope_items: list = []
        self.envelope_data: list[tuple] = []
        self.current_series: list[tuple[str, np.ndarray, np.ndarray]] = []
        self.fit_items: list = []
        # the fits run in a thread (a slow fit, e.g. a curve the model does not describe, must not block the GUI):
        # only one at a time, a request during a running fit waits (only the newest), results of an other curve/model are dropped
        self.fit_request_id = 0
        self.fit_running = False
        self.fit_pending: tuple | None = None
        self.fit_shown: tuple[str, str] | None = None
        self.fitFinished.connect(self.fitDone)
        # current values at the right end of the curves (only with auto update)
        self.value_labels: list[tuple[pg.TextItem, float, float]] = []

        self.refine_timer = QTimer()
        self.refine_timer.setSingleShot(True)
        self.refine_timer.setInterval(300)
        self.refine_timer.timeout.connect(self.refinePreview)

        # checking/unchecking curves shows them in the visible time range (debounced: several items change at once)
        self.selection_timer = QTimer()
        self.selection_timer.setSingleShot(True)
        self.selection_timer.setInterval(200)
        self.selection_timer.timeout.connect(self.showSelectionChange)
        # checked curves of the last plot (to plot again only if the selection really changed)
        self.shown_selection: list[tuple[int, str]] | None = None

        self.selection_listwidgets: list[QListWidget] = []

        for i, table in enumerate(self.database.tables):
            selection_groupbox = QGroupBox(table.title)
            self.selection_hbox.addWidget(selection_groupbox)

            selection_groupbox_vbox = QVBoxLayout()
            selection_groupbox.setLayout(selection_groupbox_vbox)

            # select/deselect all buttons: hardly used and they need much space
            # selection_button_widget_hbox = QHBoxLayout()
            # selection_groupbox_vbox.addLayout(selection_button_widget_hbox)
            #
            # button_select_all = QPushButton('Select all')
            # button_select_all.clicked.connect(lambda _, idx=i: self.selectAll(idx, Qt.CheckState.Checked))
            # selection_button_widget_hbox.addWidget(button_select_all)
            # button_deselect_all = QPushButton('Deselect all')
            # button_deselect_all.clicked.connect(lambda _, idx=i: self.selectAll(idx, Qt.CheckState.Unchecked))
            # selection_button_widget_hbox.addWidget(button_deselect_all)

            selection_listwidget = QListWidget()
            selection_listwidget.itemChanged.connect(self.selectionChanged)
            self.selection_listwidgets.append(selection_listwidget)
            selection_groupbox_vbox.addWidget(selection_listwidget)

            # tables with names get one entry per name (<updateNames>)
            for _ in [] if table.track_names else list(table.structure.keys())[1:]:
                list_item = QListWidgetItem()
                list_item.setFlags(list_item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                list_item.setCheckState(Qt.CheckState.Unchecked)
                selection_listwidget.addItem(list_item)

        self.updateLabels()

        self.splitter.addWidget(self.selection_widget)

        # PREVIEW AND EXPORT
        self.preview_export_widget = QWidget()
        self.preview_export_vbox = QVBoxLayout()
        self.preview_export_vbox.setContentsMargins(0, 4, 0, 0)
        self.preview_export_vbox.setSpacing(2)
        self.preview_export_widget.setLayout(self.preview_export_vbox)

        self.export_title_hbox = QHBoxLayout()
        self.export_title_hbox.setAlignment(Qt.AlignmentFlag.AlignLeft)
        self.export_title_hbox.setSpacing(8)
        self.preview_export_vbox.addLayout(self.export_title_hbox)

        # Show/hide the selection of the curves (hidden: more space for the plot)
        self.button_selection = QToolButton()
        self.button_selection.setCheckable(True)
        self.button_selection.setChecked(True)
        self.button_selection.setText('Curves')
        self.button_selection.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.button_selection.setArrowType(Qt.ArrowType.DownArrow)
        self.button_selection.setCursor(Qt.CursorShape.PointingHandCursor)
        self.button_selection.setToolTip('Show/hide the selection of the curves (hidden: bigger plot)')
        self.button_selection.toggled.connect(self.showSelection)
        self.export_title_hbox.addWidget(self.button_selection, alignment=Qt.AlignmentFlag.AlignLeft)

        # shows the time range of the start and end time (checked curves are shown at once in the visible range, zooming
        # and panning load the data of the new range)
        self.button_update_preview = QPushButton('Show range')
        self.button_update_preview.setToolTip('Shows the time range from the start to the end time. Checked curves are shown at once and zooming/panning loads the data of the visible range, the start and end time follow it.\nLong time ranges are averaged (downsampled) - zoom in to see all data points')
        self.button_update_preview.clicked.connect(self.updatePreview)
        self.export_title_hbox.addWidget(self.button_update_preview, alignment=Qt.AlignmentFlag.AlignLeft)

        # Start time widget
        self.start_datetime_label = QLabel('Start time:')
        self.export_title_hbox.addWidget(self.start_datetime_label, alignment=Qt.AlignmentFlag.AlignLeft)
        self.start_datetime_widget = DateTimeEdit(
            popup_title='Select date-time for start',
            timestamp=datetime.now() - timedelta(days=30),
            presets=True
        )
        self.start_datetime_widget.setToolTip('Start of the time range')
        self.export_title_hbox.addWidget(self.start_datetime_widget, alignment=Qt.AlignmentFlag.AlignLeft)

        # End time widget
        self.end_datetime_label = QLabel('End time:')
        self.export_title_hbox.addWidget(self.end_datetime_label, alignment=Qt.AlignmentFlag.AlignLeft)
        self.end_datetime_widget = DateTimeEdit(
            popup_title='Select date-time for end',
            timestamp=datetime.now(),
            presets=True
        )
        self.end_datetime_widget.setToolTip('End of the time range')
        self.export_title_hbox.addWidget(self.end_datetime_widget, alignment=Qt.AlignmentFlag.AlignLeft)

        # Auto update button
        self.auto_update_button = IndicatorLedButton('Auto update')
        self.auto_update_button.setToolTip('Shows the last minutes (see the field to the right) and updates every second, the current values are shown at the right end of the curves')
        self.auto_update_button.clicked.connect(self.autoUpdate)
        self.export_title_hbox.addWidget(self.auto_update_button, alignment=Qt.AlignmentFlag.AlignLeft)

        # time span of the auto update
        self.spinbox_auto_minutes = QSpinBox()
        self.spinbox_auto_minutes.setRange(1, 60 * 24 * 7)
        self.spinbox_auto_minutes.setPrefix('last ')
        self.spinbox_auto_minutes.setSuffix(' min')
        self.spinbox_auto_minutes.setValue(GlobalConf.settings.value(self.auto_minutes_name, defaultValue=10, type=int))
        self.spinbox_auto_minutes.setToolTip('Time span of the auto update: the last ... minutes are shown')
        self.spinbox_auto_minutes.valueChanged.connect(self.autoMinutesChanged)
        self.export_title_hbox.addWidget(self.spinbox_auto_minutes, alignment=Qt.AlignmentFlag.AlignLeft)

        self.export_title_hbox.addStretch()

        # Events button
        self.button_events_preview = IndicatorLedButton('Events', initial_state=True)
        self.button_events_preview.setToolTip('Mark events (interlock trips, lost connections, ...) as vertical lines')
        self.button_events_preview.clicked.connect(self.updateEvents)
        self.export_title_hbox.addWidget(self.button_events_preview, alignment=Qt.AlignmentFlag.AlignRight)

        # Min/max envelope button
        self.button_envelope_preview = IndicatorLedButton('Min/Max')
        self.button_envelope_preview.setToolTip('Show the minimum and maximum of every time bucket as shaded band (only for downsampled data),\nso short spikes (e.g. of the pressure) are not averaged away')
        self.button_envelope_preview.clicked.connect(self.replot)
        self.export_title_hbox.addWidget(self.button_envelope_preview, alignment=Qt.AlignmentFlag.AlignRight)

        # Resolution label
        self.label_resolution = QLabel('')
        self.label_resolution.setToolTip('Resolution of the shown data. Zoom in to load the data with a finer resolution.')
        self.export_title_hbox.addWidget(self.label_resolution, alignment=Qt.AlignmentFlag.AlignRight)

        # Y-log button
        self.button_log_y_preview = IndicatorLedButton('Log-y')
        self.button_log_y_preview.setToolTip('Logarithmic y-axis')
        self.button_log_y_preview.clicked.connect(self.logYAxis)
        self.export_title_hbox.addWidget(self.button_log_y_preview, alignment=Qt.AlignmentFlag.AlignRight)

        # less space around the switches and the time fields (the rows are not higher than needed)
        for widget in (
            self.auto_update_button, self.button_events_preview, self.button_envelope_preview, self.button_log_y_preview,
            self.start_datetime_widget, self.end_datetime_widget
        ):
            widget.layout().setContentsMargins(0, 0, 0, 0)

        # Prediction fit (e.g. final pressure after pumping down)
        self.fit_hbox = QHBoxLayout()
        self.fit_hbox.setAlignment(Qt.AlignmentFlag.AlignLeft)
        self.preview_export_vbox.addLayout(self.fit_hbox)

        # the descriptions of all fit models, so a new model is listed automatically
        models_text = '\n'.join(f'{model.title}: {model.description}' for model in FitModel)
        extrapolated_text = ', '.join(model.title for model in FitModel if model.extrapolates)
        self.button_fit_enable = IndicatorLedButton('Fit')
        self.button_fit_enable.setToolTip(f'Fits the visible part of the selected curve (dashed line). The fit stays on and is updated with every update,\nzoom or auto update until it is switched off:\n{models_text}\nExtrapolated into the future: {extrapolated_text}')
        self.button_fit_enable.clicked.connect(self.toggleFit)
        self.button_fit_enable.layout().setContentsMargins(0, 0, 0, 0)
        self.fit_hbox.addWidget(self.button_fit_enable)
        self.combobox_fit_model = ComboBox(entries=[model.title for model in FitModel], entries_save=list(FitModel))
        self.combobox_fit_model.setToolTip(self.button_fit_enable.toolTip())
        self.combobox_fit_model.currentIndexChanged.connect(self.updateFit)
        self.fit_hbox.addWidget(self.combobox_fit_model)
        self.combobox_fit_series = ComboBox(entries=[])
        self.combobox_fit_series.setToolTip('Curve that is fitted')
        self.combobox_fit_series.setMinimumWidth(200)
        self.combobox_fit_series.currentIndexChanged.connect(self.updateFit)
        self.fit_hbox.addWidget(self.combobox_fit_series)
        self.label_fit_result = QLabel('')
        self.label_fit_result.setToolTip('Result of the fit')
        self.fit_hbox.addWidget(self.label_fit_result)
        self.fit_widgets = [self.combobox_fit_model, self.combobox_fit_series, self.label_fit_result]
        for widget in self.fit_widgets:
            widget.setVisible(False)

        # Plotting canvas
        self.time_canvas = TimeCanvas([], grid=True)
        self.time_canvas.getViewBox().sigXRangeChanged.connect(self.viewRangeChanged)
        self.time_canvas.plotItem.ctrl.logYCheck.toggled.connect(self.drawEnvelopes)
        self.time_canvas.plotItem.ctrl.logYCheck.toggled.connect(self.updateValueLabels)
        self.time_canvas.getViewBox().sigRangeChanged.connect(self.arrangeValueLabels)
        self.time_canvas.getViewBox().sigResized.connect(self.arrangeValueLabels)
        self.time_canvas.getViewBox().sigRangeChanged.connect(self.arrangeEventLabels)
        self.time_canvas.getViewBox().sigResized.connect(self.arrangeEventLabels)
        self.preview_export_vbox.addWidget(self.time_canvas, stretch=1)

        self.export_hbox = QHBoxLayout()
        self.export_hbox.setAlignment(Qt.AlignmentFlag.AlignLeft)
        self.preview_export_vbox.addLayout(self.export_hbox)

        # Exporting path
        self.file_path_label = QLabel('File path:')
        self.export_hbox.addWidget(self.file_path_label)
        self.file_path = FilePath(
            placeholder='Select file path for saving',
            function=lambda: selectFileDialog(
                self,
                for_saving=True,
                instruction='Select output file for export',
                file_filter='*.csv'
            )
        )
        self.file_path.setToolTip('CSV file for the export')
        self.export_hbox.addWidget(self.file_path, alignment=Qt.AlignmentFlag.AlignLeft)

        # Exporting button
        self.export_button = QPushButton('Export')
        self.export_button.setToolTip('Export selected data to selected file (full resolution, not downsampled)')
        self.export_button.clicked.connect(self.exportData)
        self.export_hbox.addWidget(self.export_button, alignment=Qt.AlignmentFlag.AlignLeft)

        self.export_hbox.addStretch()

        self.splitter.addWidget(self.preview_export_widget)

        # Division between selection (top) and plot (bottom); the sizes are restored from the last session
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 4)
        self.splitter.setSizes([200, 800])
        splitter_state = GlobalConf.settings.value(self.splitter_state_name, defaultValue=None)
        if splitter_state is not None:
            self.splitter.restoreState(splitter_state)

    splitter_state_name = 'history_splitter_state'
    auto_minutes_name = 'history_auto_update_minutes'

    def closeEvent(self, event: QCloseEvent):
        """Stores the splitter sizes (only if the selection is shown, otherwise the sizes before it was hidden stay)"""

        if self.selection_widget.isVisible() or self.button_selection.isChecked():
            GlobalConf.settings.setValue(self.splitter_state_name, self.splitter.saveState())
        GlobalConf.settings.setValue(self.auto_minutes_name, self.spinbox_auto_minutes.value())
        GlobalConf.settings.sync()
        super().closeEvent(event)

    def showSelection(self, shown: bool):
        """Shows/hides the selection of the curves, hidden the plot gets its space"""

        self.selection_widget.setVisible(shown)
        self.button_selection.setArrowType(Qt.ArrowType.DownArrow if shown else Qt.ArrowType.RightArrow)

    def autoMinutesChanged(self, minutes: int):
        """Time span of the auto update changed: stored, shown immediately if the auto update runs"""

        GlobalConf.settings.setValue(self.auto_minutes_name, minutes)
        if self.auto_update_button.value():
            self.updatePreview()

    def updateLabels(self):
        """Shows the current labels of the database columns in the selection (e.g. after a pressure gauge was renamed), the selection stays"""

        for table, selection_listwidget in zip(self.database.tables, self.selection_listwidgets):
            if table.track_names:
                self.updateNames(table.name, selection_listwidget)
                continue
            for row, attribute in enumerate(list(table.structure.keys())[1:]):
                list_item = selection_listwidget.item(row)
                list_item.setText(self.columnLabel(table.name, attribute))
                list_item.setToolTip(self.columnToolTip(table.name, attribute))

    def updateNames(self, table_name: str, selection_listwidget: QListWidget):
        """
        Shows one entry per name of a table, names that are not used anymore show when they were last used. The selection stays.

        :param table_name: name of table
        :param selection_listwidget: selection of the table
        """

        checked = set()
        for item in self.listItems(selection_listwidget):
            if item.checkState() == Qt.CheckState.Checked:
                checked.add(item.data(Qt.ItemDataRole.UserRole))
        selection_listwidget.clear()
        for name, periods in self.database.getNamePeriods(table_name).items():
            unit = periods[0][1]
            text = f'{name} [{unit}]' if unit else name
            tooltip = [f'{name}:']
            for column_name, _, start_time, end_time in periods:
                start = f'{datetime.fromtimestamp(start_time):%Y-%m-%d %H:%M}' if start_time else 'beginning'
                end = f'{datetime.fromtimestamp(end_time):%Y-%m-%d %H:%M}' if end_time is not None else 'now'
                tooltip.append(f'  {column_name}: {start} to {end}')
            if periods[-1][3] is not None:
                text += f' (until {datetime.fromtimestamp(periods[-1][3]):%Y-%m-%d})'

            list_item = QListWidgetItem(text)
            list_item.setToolTip('\n'.join(tooltip))
            list_item.setData(Qt.ItemDataRole.UserRole, name)
            list_item.setFlags(list_item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            list_item.setCheckState(Qt.CheckState.Checked if name in checked else Qt.CheckState.Unchecked)
            selection_listwidget.addItem(list_item)

    @staticmethod
    def listItems(selection_listwidget: QListWidget) -> list[QListWidgetItem]:
        """Returns all items of a selection"""
        return [selection_listwidget.item(row) for row in range(selection_listwidget.count())]

    def nameData(
        self,
        table_index: int,
        name: str,
        start_time: int,
        end_time: int,
        bucket_seconds: int = 1,
        envelope: bool = False,
        gaps: bool = True
    ) -> np.ndarray | None:
        """
        Returns the readings of a name: only the times when a gauge had this name

        :param table_index: index of table
        :param name: name
        :param start_time: start time as timestamp
        :param end_time: end time as timestamp
        :param bucket_seconds: average data in time buckets of this size
        :param envelope: also return minimum and maximum of every bucket
        :param gaps: nan row between the times, so no line is drawn between them
        :returns: array with time in the first column or None if there is no data
        """

        parts = []
        periods = self.database.getNamePeriods(self.database.tables[table_index].name).get(name, [])
        for column_name, _, period_start, period_end in periods:
            # the next name starts at <period_end>
            first = max(start_time, period_start)
            last = end_time if period_end is None else min(end_time, period_end - 1)
            data = self.database.getPressure(column_name, first, last, bucket_seconds, envelope) if first <= last else False
            if data is False:
                continue

            values = data[1].astype(float)
            values = values[values[:, 0].argsort()]
            if parts and gaps:
                parts.append(np.full((1, values.shape[1]), np.nan))
                parts[-1][0, 0] = values[0, 0]
            parts.append(values)
        return np.concatenate(parts) if parts else None

    @staticmethod
    def nameLabel(item: QListWidgetItem) -> str:
        """
        Returns the label of a curve of a name (with the unit, without the date of the entry)

        :param item: entry of the name
        """

        return re.sub(r' \(until [\d-]+\)$', '', item.text())

    def columnLabel(self, table_name: str, column_name: str, with_unit: bool = True) -> str:
        """
        Returns the current label of a database column (falls back to the column name)

        :param table_name: name of table
        :param column_name: name of column
        :param with_unit: append unit in brackets
        """

        label, unit = self.database.getLabels(table_name).get(column_name, (column_name, ''))
        if with_unit and unit:
            return f'{label} [{unit}]'
        return label

    def columnToolTip(self, table_name: str, column_name: str) -> str:
        """
        Returns tooltip of a database column with its stable id and all previous labels

        :param table_name: name of table
        :param column_name: name of column
        """

        tooltip = f'Database column: {table_name}.{column_name}'
        label_history = self.database.getLabelHistory(table_name, column_name)
        if len(label_history) > 1:
            tooltip += '\nPrevious names:'
            # every label is valid from its timestamp until the timestamp of the next label
            for (_, label, _), (next_timestamp, _, _) in zip(label_history[:-1], label_history[1:]):
                tooltip += f'\n  {label} (until {datetime.fromtimestamp(next_timestamp):%Y-%m-%d %H:%M})'
        return tooltip

    def selectAll(self, listwidget_index: int, state: Qt.CheckState):
        """
        Selects all inside given listwidget

        :param listwidget_index: index of listwidget
        :param state: state of buttons
        """

        for row in range(self.selection_listwidgets[listwidget_index].count()):
            item = self.selection_listwidgets[listwidget_index].item(row)
            if not item.isHidden():
                item.setCheckState(state)

    def showName(
        self,
        table_name: str,
        name: str,
        start_time: datetime,
        end_time: datetime,
        log_y: bool | None = None
    ) -> bool:
        """
        Shows only one curve (e.g. a pressure gauge) in a time range: all other curves are deselected, the auto update is
        switched off and the preview is updated

        :param table_name: name of the table (e.g. "PressureReadings")
        :param name: name of the curve in a table with names (gauge name), or the column name
        :param start_time: start of the range
        :param end_time: end of the range
        :param log_y: logarithmic y-axis (None: unchanged)
        :returns: False if the curve is not in the selection (nothing is changed)
        """

        tables = [table.name for table in self.database.tables]
        if table_name not in tables:
            return False
        index = tables.index(table_name)
        # the name may be new (renamed or added gauge)
        self.updateLabels()
        table = self.database.tables[index]
        columns = [] if table.track_names else list(table.structure.keys())[1:]

        def matches(row: int, item: QListWidgetItem) -> bool:
            """Returns if the entry of the list is the column (or the name) to select"""
            return item.data(Qt.ItemDataRole.UserRole) == name if table.track_names else columns[row] == name

        listwidget = self.selection_listwidgets[index]
        if not any(matches(row, item) for row, item in enumerate(self.listItems(listwidget))):
            return False
        for other_index, other in enumerate(self.selection_listwidgets):
            for row, item in enumerate(self.listItems(other)):
                selected = other_index == index and matches(row, item)
                item.setCheckState(Qt.CheckState.Checked if selected else Qt.CheckState.Unchecked)
                if selected:
                    other.scrollToItem(item)

        if self.auto_update_button.value():
            self.auto_update_button.indicator_led.setValue(False)
            self.autoUpdate()
        if log_y is not None and self.button_log_y_preview.value() != log_y:
            self.button_log_y_preview.indicator_led.setValue(log_y)
            self.logYAxis()
        self.start_datetime_widget.setTime(start_time)
        self.end_datetime_widget.setTime(end_time)
        self.updatePreview()
        return True

    def getTimeRange(self) -> tuple[int, int] | None:
        """Returns the selected (start, end) timestamps or None (with a message box) if they are invalid"""

        start_time = int(self.start_datetime_widget.getTime().timestamp())
        end_time = int(self.end_datetime_widget.getTime().timestamp())

        if end_time <= start_time:
            showMessageBox(
                None,
                QMessageBox.Icon.Warning,
                'End time before start time!',
                f'The selected end time ({datetime.fromtimestamp(end_time)}) is before the selected start time ({datetime.fromtimestamp(start_time)})'
            )
            return None
        return start_time, end_time

    def getSeries(self, start_time: int, end_time: int, bucket_seconds: int = 1, envelope: bool = False) -> list[tuple]:
        """
        Gets checked data as separate series (no merging, so no gaps are filled with nan)

        :param start_time: start time as timestamp
        :param end_time: end time as timestamp
        :param bucket_seconds: average data in time buckets of this size
        :param envelope: also return minimum and maximum of every bucket (only if bucket_seconds > 1)
        :returns: list of (label, time, values) or (label, time, values, minima, maxima) with envelope
        """

        envelope = envelope and bucket_seconds > 1

        series = []
        for i, table in enumerate(self.database.tables):
            if table.track_names:
                for item in self.listItems(self.selection_listwidgets[i]):
                    if item.checkState() != Qt.CheckState.Checked:
                        continue
                    values = self.nameData(
                        i,
                        item.data(Qt.ItemDataRole.UserRole),
                        start_time,
                        end_time,
                        bucket_seconds,
                        envelope
                    )
                    if values is not None:
                        series.append((f'{table.title}: {self.nameLabel(item)}', *values.T))
                continue

            checked = [0]
            for row in range(len(table.structure) - 1):
                if self.selection_listwidgets[i].item(row).checkState() == Qt.CheckState.Checked:
                    checked.append(row + 1)
            if len(checked) < 2:
                continue

            data = self.database.getData(i, tuple(checked), start_time, end_time, bucket_seconds, envelope)
            if data is False:
                continue
            column_names, column_values = data
            column_values = column_values.astype(float)

            for index, column_name in enumerate(column_names[1:]):
                label = f'{table.name}: {self.columnLabel(table.name, column_name)}'
                if envelope:
                    column = 1 + 3 * index
                    series.append((
                        label,
                        column_values[:, 0],
                        column_values[:, column],
                        column_values[:, column + 1],
                        column_values[:, column + 2]
                    ))
                else:
                    series.append((label, column_values[:, 0], column_values[:, index + 1]))
        return series

    def getData(self) -> tuple[np.ndarray, list[str]]:
        """Gets checked data in full resolution, merged into one array (for exporting)"""

        time_range = self.getTimeRange()
        if time_range is None:
            return np.array([]), []
        start_time, end_time = time_range

        datas = []
        labels = []

        for i, table in enumerate(self.database.tables):
            if table.track_names:
                for item in self.listItems(self.selection_listwidgets[i]):
                    if item.checkState() != Qt.CheckState.Checked:
                        continue
                    values = self.nameData(i, item.data(Qt.ItemDataRole.UserRole), start_time, end_time, gaps=False)
                    if values is not None:
                        labels.append(f'{table.title}: {self.nameLabel(item)}')
                        datas.append(values)
                continue

            checked = [0]
            table_labels = []
            for row, attribute in enumerate(list(table.structure.keys())[1:]):
                if self.selection_listwidgets[i].item(row).checkState() == Qt.CheckState.Checked:
                    table_labels.append(f'{table.name}_{attribute}')
                    checked.append(row + 1)
            if not checked:
                continue
            data = self.database.getData(self.database.tables.index(table), tuple(checked), start_time, end_time)

            if data is False:
                continue
            column_names, column_values = data

            labels.extend([f'{table.name}: {self.columnLabel(table.name, column_name)}' for column_name in column_names[1:]])
            # NULL values are exported as nan
            datas.append(column_values.astype(float))

        if not labels:
            return np.array([]), []
        labels.insert(0, 'Time')

        return mergeArraysFirstColumn(datas), labels

    def bucketFor(self, time_span: float) -> int:
        """
        Returns the size of the time buckets (in s) to show about <points_per_pixel> points per pixel of the plot

        :param time_span: shown time span in s
        """

        pixels = max(self.time_canvas.getViewBox().width(), 200)
        return max(1, int(ceil(time_span / (pixels * self.points_per_pixel))))

    def plotSeries(self, start_time: int, end_time: int, bucket_seconds: int) -> bool:
        """
        Loads and plots the checked data in the given range. The x-range of the plot is not changed.

        :returns: True if data was plotted
        """

        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        self.plotting = True
        try:
            self.time_canvas.clean()
            self.envelope_data = []
            self.drawEnvelopes()

            series = self.getSeries(start_time, end_time, bucket_seconds, self.button_envelope_preview.value())
            # a missing bucket is no gap in averaged data, so at least 1.5 buckets
            gap = max(DefaultParams.history_gap, 1.5 * bucket_seconds)
            for label, x, y, *envelope in series:
                x, y, *envelope = self.insertGaps(gap, x, y, *envelope)
                self.time_canvas.plot(x, y, label=label, plot_params={'connect': 'finite'})
                curve = self.time_canvas.graph_curves[-1]
                # clipping and peak-downsampling of pyqtgraph keep the rendering fast and spikes visible
                # (must be set after the curve was added to the plot)
                curve.setClipToView(True)
                curve.setDownsampling(auto=True, method='peak')

                if envelope:
                    self.envelope_data.append((x, envelope[0], envelope[1], curve.opts['pen'].color()))

            self.drawEnvelopes()
            self.current_series = [(label, x, y) for label, x, y, *_ in series]
            self.updateFitSeries()

            self.loaded_range = (start_time, end_time)
            self.loaded_bucket = bucket_seconds
            self.shown_selection = self.checkedCurves()
            resolution = f'{bucket_seconds} s' if bucket_seconds > 1 else 'all data'
            self.label_resolution.setText(f'Resolution: {resolution}')
            self.updateValueLabels()
        finally:
            self.plotting = False
            QApplication.restoreOverrideCursor()

        return bool(series)

    def clearValueLabels(self):
        """Removes the current values at the right end of the curves"""

        for label, _, _ in self.value_labels:
            self.time_canvas.plotItem.removeItem(label)
        self.value_labels = []

    def updateValueLabels(self, *args):
        """With auto update: the last value of every curve at its right end (in the color of the curve, with unit)"""

        self.clearValueLabels()
        if not self.auto_update_button.value():
            return

        log_y = self.time_canvas.plotItem.ctrl.logYCheck.isChecked()
        for (label, x, y), curve in zip(self.current_series, self.time_canvas.graph_curves):
            valid = np.flatnonzero(np.isfinite(y) & np.isfinite(x))
            if not valid.size:
                continue
            last = valid[-1]
            value = float(y[last])
            if log_y and value <= 0:
                continue
            unit = re.search(r'\[(.*)]\s*$', label)
            text = f'{value:.4g} {unit.group(1)}' if unit else f'{value:.4g}'
            color = curve.opts['pen'].color()
            item = pg.TextItem(text, color=color, anchor=(1, 0.5), fill=pg.mkBrush(plotBackground(170)))
            item.setToolTip(f'{label}: {value:.6g} at {datetime.fromtimestamp(float(x[last])):%H:%M:%S}')
            item.setZValue(10)
            self.time_canvas.plotItem.addItem(item, ignoreBounds=True)
            self.value_labels.append((item, float(x[last]), float(np.log10(value)) if log_y else value))
        self.arrangeValueLabels()

    def arrangeValueLabels(self, *args):
        """Places the value labels at the right end of their curves (inside the plot), labels too close are moved apart"""

        if not self.value_labels:
            return
        view_box = self.time_canvas.getViewBox()
        (x_min, x_max), (y_min, y_max) = view_box.viewRange()
        rect = view_box.sceneBoundingRect()
        if rect.height() <= 0 or y_max <= y_min:
            return

        def toScene(y: float) -> float:
            """Value of the plot to the position in the scene"""
            return rect.bottom() - (y - y_min) / (y_max - y_min) * rect.height()

        def toView(scene_y: float) -> float:
            """Position in the scene to the value of the plot"""
            return y_min + (rect.bottom() - scene_y) / rect.height() * (y_max - y_min)

        height = max(label.boundingRect().height() for label, _, _ in self.value_labels)
        order = sorted(range(len(self.value_labels)), key=lambda index: toScene(self.value_labels[index][2]))
        positions = {}
        previous = None
        for index in order:
            scene_y = toScene(self.value_labels[index][2])
            scene_y = min(max(scene_y, rect.top() + height / 2), rect.bottom() - height / 2)
            if previous is not None and scene_y < previous + height:
                scene_y = previous + height
            positions[index] = scene_y
            previous = scene_y
        # labels pushed out at the bottom: shift all up
        overflow = previous + height / 2 - rect.bottom()
        if overflow > 0:
            positions = {index: scene_y - overflow for index, scene_y in positions.items()}

        for index, (label, x, _) in enumerate(self.value_labels):
            label.setPos(min(x, x_max), toView(positions[index]))

    @staticmethod
    def insertGaps(gap: float, x: np.ndarray, *columns: np.ndarray) -> list[np.ndarray]:
        """
        Inserts a nan point between two points further apart than <gap>, so no line is drawn where there was no data

        :param gap: largest time between two connected points in s
        :param x: time values
        :param columns: values of the same length as <x> (e.g. values, minima, maxima)
        :return: [x, *columns] with the inserted points
        """

        indices = np.flatnonzero(np.diff(x) > gap) + 1
        if not indices.size:
            return [x, *columns]
        return [np.insert(x, indices, x[indices - 1] + gap)] + [np.insert(column, indices, np.nan) for column in columns]

    def drawEnvelopes(self):
        """Draws the shaded bands of the curves again (e.g. after the y-axis was changed between linear and logarithmic)"""

        for item in self.envelope_items:
            self.time_canvas.plotItem.removeItem(item)
        self.envelope_items = []

        for x, minima, maxima, color in self.envelope_data:
            self.addEnvelope(x, minima, maxima, color)

    def addEnvelope(self, x: np.ndarray, minima: np.ndarray, maxima: np.ndarray, color: QColor | str):
        """
        Adds a shaded band between minima and maxima in the coordinates of the plot (logarithm with a logarithmic y-axis),
        no band in gaps of the data

        :param x: time values
        :param minima: minimum of every bucket
        :param maxima: maximum of every bucket
        :param color: color of the curve (QColor)
        """

        lower, upper = minima, maxima
        if self.time_canvas.plotItem.ctrl.logYCheck.isChecked():
            positive_values = np.concatenate((minima[minima > 0], maxima[maxima > 0]))
            if not positive_values.size:
                return
            # values <= 0 can not be shown: the band ends at the smallest value that can be shown
            lower = np.log10(np.maximum(minima, positive_values.min()))
            upper = np.log10(np.where(maxima > 0, maxima, np.nan))

        valid = np.isfinite(lower) & np.isfinite(upper)
        if not np.any(valid):
            return

        path = QPainterPath()
        edges = np.flatnonzero(np.diff(np.concatenate(([0], valid.astype(int), [0]))))
        for start, end in zip(edges[0::2], edges[1::2]):
            if end - start >= 2:
                path.addPath(pg.arrayToQPath(
                    np.concatenate((x[start:end], x[start:end][::-1])),
                    np.concatenate((lower[start:end], upper[start:end][::-1]))
                ))
                path.closeSubpath()

        fill_color = pg.mkColor(color)
        fill_color.setAlpha(70)
        band = QGraphicsPathItem(path)
        band.setPen(pg.mkPen(None))
        band.setBrush(pg.mkBrush(fill_color))
        band.setZValue(-1)
        self.time_canvas.plotItem.addItem(band, ignoreBounds=True)
        self.envelope_items.append(band)

        # no visible lines, they are only needed so the automatic y-range includes the band
        for values in (lower, upper):
            edge = pg.PlotCurveItem(x[valid], values[valid], pen=pg.mkPen(None))
            self.time_canvas.plotItem.addItem(edge)
            self.envelope_items.append(edge)

    def replot(self):
        """Plots the loaded range again (e.g. after the min/max option changed)"""

        if self.loaded_range is not None:
            self.plotSeries(*self.loaded_range, self.loaded_bucket)

    def updateFitSeries(self):
        """Fills the curves that can be fitted (pressures first)"""

        labels = [label for label, _, _ in self.current_series]
        current = self.combobox_fit_series.getValue(text=True) if self.combobox_fit_series.entries else ''
        self.combobox_fit_series.reinitialize(entries=labels)
        if current in labels:
            self.combobox_fit_series.setCurrentIndex(labels.index(current))
        else:
            pressures = [i for i, label in enumerate(labels) if label.startswith(self.database.pressure_table.title)]
            if pressures:
                self.combobox_fit_series.setCurrentIndex(pressures[0])

    def clearFit(self):
        """Removes the fit from the plot"""

        for item in self.fit_items:
            self.time_canvas.plotItem.removeItem(item)
        self.fit_items = []
        self.fit_shown = None
        self.label_fit_result.setText('')

    def toggleFit(self):
        """Fit switched on/off: the fit selection is only shown if the fit is on"""

        enabled = self.button_fit_enable.value()
        for widget in self.fit_widgets:
            widget.setVisible(enabled)
        if enabled:
            self.updateFit()
        else:
            self.clearFit()

    def updateFit(self, *args):
        """
        Fits the selected curve in the visible range in the fit thread (only if the fit is switched on). The last fit
        stays drawn until the new one is done.
        """

        if self.plotting or not self.button_fit_enable.value():
            return

        if not self.current_series or not 0 <= self.combobox_fit_series.currentIndex() < len(self.current_series):
            self.clearFit()
            self.label_fit_result.setText('No curve to fit, load data first')
            return

        label, x, y = self.current_series[self.combobox_fit_series.currentIndex()]
        view_start, view_end = self.time_canvas.getViewBox().viewRange()[0]
        visible = (x >= view_start) & (x <= view_end)
        model = self.combobox_fit_model.getValue(save=True)
        unit = re.search(r'\[(.*)]\s*$', label)

        # another curve or model: the old fit is wrong, remove it right away
        if self.fit_shown is not None and self.fit_shown != (model, label):
            self.clearFit()
        if self.fit_shown is None:
            self.label_fit_result.setText(f'{model.title}: fitting...')

        self.fit_request_id += 1
        request = (self.fit_request_id, model, label, x[visible].copy(), y[visible].copy(), unit.group(1) if unit else '')
        if self.fit_running:
            self.fit_pending = request
        else:
            self.startFit(request)

    def startFit(self, request: tuple):
        """Starts the fit thread for the request (id, model, label, x, y, unit)"""

        self.fit_running = True
        threading.Thread(target=self.runFit, args=(request,), name='HistoryFit', daemon=True).start()

    def runFit(self, request: tuple):
        """Fit thread: fits and sends the result (or the exception) to the GUI thread"""

        request_id, model, label, x, y, unit = request
        try:
            outcome = model.fit(x, y, unit)
        except Exception as error:
            outcome = error
        try:
            self.fitFinished.emit((request_id, model, label, outcome))
        except RuntimeError:
            # window already deleted (program closed during the fit)
            pass

    def fitDone(self, payload: tuple):
        """Result of the fit thread: draws it (if it is still the selected curve/model) and starts a waiting fit"""

        request_id, model, label, outcome = payload
        self.fit_running = False
        pending, self.fit_pending = self.fit_pending, None

        selected_label = (
            self.current_series[self.combobox_fit_series.currentIndex()][0]
            if self.current_series and 0 <= self.combobox_fit_series.currentIndex() < len(self.current_series) else None
        )
        # an older result is still shown if it belongs to the selected curve and model (with auto update and a slow
        # fit there is always a newer request waiting)
        selected = (self.combobox_fit_model.getValue(save=True), selected_label)
        if self.button_fit_enable.value() and (model, label) == selected:
            self.showFit(model, label, outcome)
        if pending is not None and self.button_fit_enable.value():
            self.startFit(pending)

    def showFit(self, model: FitModel, label: str, result: PressureFitResult | Exception):
        """Draws the fit result (dashed line) and shows its description"""

        self.clearFit()
        self.fit_shown = (model, label)
        if isinstance(result, Exception):
            self.label_fit_result.setText(f'Fit failed: {result}')
            return

        # predictions from the first fitted point until 3x the fitted time span into the future, peaks only over the fitted range
        span = result.extra['t_span']
        t_fit = np.linspace(result.t_start, result.t_start + (4 if result.prediction else 1) * span, 500)
        curve = pg.PlotDataItem(
            t_fit,
            result.predict(t_fit),
            pen=pg.mkPen(color=Colors.color_red, width=2, style=Qt.PenStyle.DashLine),
            name=f'{model.title} fit: {label}'
        )
        self.time_canvas.plotItem.addItem(curve, ignoreBounds=True)
        self.fit_items.append(curve)

        text = f'{model.title}: {result.description}'
        if model.predicts_final_value:
            reach = result.timeToReach(result.p_inf * 1.1)
            if reach is not None:
                text += f' | 1.1·p∞ reached at {datetime.fromtimestamp(reach):%Y-%m-%d %H:%M}'
        self.label_fit_result.setText(text)

    def updatePreview(self):
        """Updates the preview with given data"""

        if self.auto_update_button.value():
            self.start_datetime_widget.setTime(datetime.now() - timedelta(minutes=self.spinbox_auto_minutes.value()))
            self.end_datetime_widget.setTime(datetime.now())

        time_range = self.getTimeRange()
        if time_range is None:
            return
        start_time, end_time = time_range

        self.selected_range = time_range
        if not self.plotSeries(start_time, end_time, self.bucketFor(end_time - start_time)):
            self.writeStatusBar('No data selected or no datapoints available')

        self.plotting = True
        self.time_canvas.setXRange(start_time, end_time, padding=0)
        self.plotting = False
        self.updateEvents()
        # the fit stays on: fitted again with the new data
        self.updateFit()

    def checkedCurves(self) -> list[tuple[int, str]]:
        """Checked curves as (table index, text of the entry)"""

        return [
            (index, item.text())
            for index, listwidget in enumerate(self.selection_listwidgets)
            for item in self.listItems(listwidget)
            if item.checkState() == Qt.CheckState.Checked
        ]

    def selectionChanged(self, *args):
        """A curve was checked or unchecked: shown after a short delay (several entries may change)"""
        self.selection_timer.start()

    def showSelectionChange(self):
        """Shows the checked curves in the visible time range (the first time: the range of the start and end time)"""

        if self.checkedCurves() == self.shown_selection:
            return
        if self.selected_range is None or self.auto_update_button.value():
            self.updatePreview()
            return
        self.refinePreview(force=True)

    def viewRangeChanged(self, *args):
        """Called when the visible x-range changes (zoom/pan)"""

        if self.plotting or self.selected_range is None or self.auto_update_button.value():
            return
        self.refine_timer.start()

    def refinePreview(self, force: bool = False):
        """
        Loads the visible range if it is not loaded (zoomed out or panned beyond the loaded data) or a finer (zoomed in)
        or coarser (zoomed out) resolution is needed. The start and end time follow the visible range.

        :param force: loads the visible range in any case (e.g. other curves checked)
        """

        if self.selected_range is None or self.loaded_range is None:
            return

        view_start, view_end = self.time_canvas.getViewBox().viewRange()[0]
        view_start = max(view_start, 0)
        if view_end <= view_start:
            return
        self.start_datetime_widget.setTime(datetime.fromtimestamp(view_start))
        self.end_datetime_widget.setTime(datetime.fromtimestamp(view_end))

        wanted_bucket = self.bucketFor(view_end - view_start)
        covered = self.loaded_range[0] <= view_start and view_end <= self.loaded_range[1]
        finer_needed = wanted_bucket * 2 <= self.loaded_bucket
        coarser_needed = wanted_bucket >= self.loaded_bucket * 4
        if force or not covered or finer_needed or coarser_needed:
            # load a bit more than visible, so small pans do not need to load again
            margin = (view_end - view_start) * 0.5
            self.plotSeries(int(max(0, view_start - margin)), int(ceil(view_end + margin)), wanted_bucket)
            self.updateEvents()

        # the fit uses the visible range
        self.updateFit()

    def updateEvents(self):
        """Marks the events of the selected time range as vertical lines"""

        for line in self.event_lines:
            self.time_canvas.plotItem.removeItem(line)
        self.event_lines = []
        self.event_texts = []

        if not self.button_events_preview.value() or self.loaded_range is None:
            return

        for timestamp, source, event_type, message, value in self.database.getEvents(*self.loaded_range):
            color = Colors.color_red if 'interlock' in event_type or event_type == 'fault' else Colors.color_orange
            line = pg.InfiniteLine(
                pos=timestamp,
                angle=90,
                movable=False,
                pen=pg.mkPen(color=color, width=1, style=Qt.PenStyle.DashLine),
                label=f'{source}: {event_type}',
                # the end of the text is at the top of the plot, so the text runs downwards inside the plot (and not out of it)
                labelOpts={'position': 0.98, 'color': color, 'rotateAxis': (1, 0), 'anchors': [(1, 0), (1, 0)]}
            )
            tooltip = f'{datetime.fromtimestamp(timestamp):%Y-%m-%d %H:%M:%S} {source} {event_type}\n{message}'
            line.setToolTip(tooltip)
            self.time_canvas.plotItem.addItem(line, ignoreBounds=True)
            self.event_lines.append(line)
            self.event_texts.append((f'{source}: {event_type}', tooltip))

        self.arrangeEventLabels()

    def arrangeEventLabels(self, *args):
        """
        Events closer together than the height of a label (in pixels) would write over each other: the first event of such
        a group gets one label for all of them (e.g. "Camera: reconnect (3x)" or "Laser: fault (+2 more)"), the others
        none. The tooltip of the line of the first event lists the whole group
        """

        if not self.event_lines:
            return
        view_box = self.time_canvas.getViewBox()
        (x_min, x_max), _ = view_box.viewRange()
        width = view_box.sceneBoundingRect().width()
        if width <= 0 or x_max <= x_min:
            return
        # the text is rotated, so its height is the space it needs along the time axis
        spacing = max(line.label.boundingRect().height() for line in self.event_lines)

        groups: list[list[int]] = []
        group_start = 0.
        for index in sorted(range(len(self.event_lines)), key=lambda i: self.event_lines[i].value()):
            pixel = (self.event_lines[index].value() - x_min) / (x_max - x_min) * width
            if not groups or pixel - group_start >= spacing:
                groups.append([index])
                group_start = pixel
            else:
                groups[-1].append(index)

        for group in groups:
            first = self.event_lines[group[0]]
            texts = [self.event_texts[index][0] for index in group]
            tooltips = [self.event_texts[index][1] for index in group]
            text = texts[0]
            tooltip = tooltips[0]
            if len(group) > 1:
                text = f'{texts[0]} ({len(group)}x)' if len(set(texts)) == 1 else f'{texts[0]} (+{len(group) - 1} more)'
                tooltip = '\n\n'.join(tooltips[:15])
                if len(tooltips) > 15:
                    tooltip += f'\n\n... and {len(tooltips) - 15} more events (zoom in to see them)'
            # visible first: a hidden label does not take over a new text
            first.label.setVisible(True)
            first.label.setFormat(text.replace('{', '{{').replace('}', '}}'))
            first.setToolTip(tooltip)
            for index in group[1:]:
                self.event_lines[index].label.setVisible(False)
                self.event_lines[index].setToolTip(self.event_texts[index][1])

    def exportData(self):
        """Exports the data"""

        if not self.file_path.path:
            showMessageBox(
                None,
                QMessageBox.Icon.Information,
                'File path missing!',
                'There is no file path selected for exporting!'
            )
            self.writeStatusBar('Exporting aborted')
            return

        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)

        data, labels = self.getData()

        if len(labels) < 2:
            self.writeStatusBar('No data selected')
        else:
            try:
                np.savetxt(self.file_path.path, data, delimiter=',', header=','.join(labels), encoding='utf-8')
                self.writeStatusBar('Exported successfully')
            except FileNotFoundError as error:
                showMessageBox(
                    None,
                    QMessageBox.Icon.Warning,
                    'File path not found!',
                    f'The given file path "{self.file_path.path}" can not be opened',
                    str(error)
                )
                self.writeStatusBar('Exporting aborted')

        QApplication.restoreOverrideCursor()

    def autoUpdate(self):
        """Automatically updates graphs"""

        auto_update_status = self.auto_update_button.value()

        self.button_update_preview.setDisabled(auto_update_status)
        self.start_datetime_widget.setDisabled(auto_update_status)
        self.end_datetime_widget.setDisabled(auto_update_status)

        if auto_update_status:
            self.update_timer.start()
            self.updatePreview()
        else:
            self.update_timer.stop()
            self.clearValueLabels()

    def logYAxis(self):
        """Updates the y-axis to be logarithmic or normal"""

        self.time_canvas.setLogY(self.button_log_y_preview.value())
