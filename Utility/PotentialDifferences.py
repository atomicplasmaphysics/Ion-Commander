from typing import NamedTuple
from enum import Enum


from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QBrush, QColor, QPalette
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QCheckBox, QTableWidget, QTableWidgetItem, QLabel, QHeaderView, QMessageBox,
    QAbstractItemView, QDialog, QPushButton
)


class DifferenceViolation(NamedTuple):
    """
    Potential difference between two channels that is larger than allowed

    :param channel: channel that is set
    :param other: other channel
    :param potential: new potential of the channel in V
    :param other_potential: potential of the other channel in V
    :param difference: absolute difference in V
    :param limit: allowed absolute difference in V
    """

    channel: int
    other: int
    potential: float
    other_potential: float
    difference: float
    limit: float


def differenceKey(channel_a: int, channel_b: int) -> tuple[int, int]:
    """Key of a channel pair in the limits (smaller channel first)"""
    return min(channel_a, channel_b), max(channel_a, channel_b)


def checkDifferences(
    channel: int,
    potential: float,
    potentials: list[float],
    limits: dict[tuple[int, int], float]
) -> list[DifferenceViolation]:
    """
    Checks the potential differences of a channel to all other channels

    Example: limit DT1<->DT2 = 500 V, DT2 at 0 V, DT1 is set to 600 V -> difference 600 V is too large

    :param channel: channel that is set
    :param potential: new potential of the channel in V (with sign)
    :param potentials: current potentials of all channels in V (with sign), the entry of the channel is ignored
    :param limits: {(channel a, channel b): maximum absolute difference in V}, pairs without limit are not checked
    :returns: violated limits (empty if everything is allowed)
    """

    violations = []
    for other, other_potential in enumerate(potentials):
        if other == channel:
            continue
        limit = limits.get(differenceKey(channel, other))
        if limit is None:
            continue
        difference = abs(potential - other_potential)
        # small tolerance for the rounding of the input fields
        if difference > limit + 1E-6:
            violations.append(DifferenceViolation(channel, other, potential, other_potential, difference, limit))
    return violations


def formatVoltage(voltage: float) -> str:
    """Short text of a voltage ("600 V", "-1500.5 V")"""
    return f'{voltage:.6g} V'


class DifferenceAnswer(Enum):
    """Answers of the warning dialog <askDifferenceViolation>"""

    SET_ANYWAY = 'set'
    ABORT = 'abort'
    EDIT_LIMITS = 'edit'


def askDifferenceViolation(
    parent: QWidget | None,
    names: list[str],
    violations: list[DifferenceViolation]
) -> DifferenceAnswer:
    """
    Warning dialog if a voltage would exceed allowed potential differences: set anyway, abort or edit the limits

    :param parent: parent widget
    :param names: names of the channels
    :param violations: violated limits of one channel (see <checkDifferences>)
    :returns: <DifferenceAnswer> (abort if the dialog is closed)
    """

    channel = violations[0].channel
    lines = []
    for violation in violations:
        lines.append(f'<li>{names[violation.other]} ({formatVoltage(violation.other_potential)}): difference <b>{formatVoltage(violation.difference)}</b>, allowed {formatVoltage(violation.limit)}</li>')

    msg_box = QMessageBox(parent)
    msg_box.setIcon(QMessageBox.Icon.Warning)
    msg_box.setWindowTitle('Potential difference too large!')
    msg_box.setText(f'Setting <b>{names[channel]}</b> to <b>{formatVoltage(violations[0].potential)}</b> exceeds the allowed potential difference:')
    msg_box.setInformativeText(f'<ul>{"".join(lines)}</ul>The voltage is only sent with "Set anyway". "Abort" restores the previous value.')
    button_set = msg_box.addButton('Set anyway', QMessageBox.ButtonRole.AcceptRole)
    button_set.setToolTip('Send the voltage to the device although the difference is too large')
    button_edit = msg_box.addButton('Edit limits...', QMessageBox.ButtonRole.ActionRole)
    button_edit.setToolTip('Open the table of the allowed potential differences (also at the bottom of the EBIS panel), checked again afterwards')
    button_abort = msg_box.addButton('Abort', QMessageBox.ButtonRole.RejectRole)
    button_abort.setToolTip('Do not set the voltage, the previous value is restored')
    msg_box.setDefaultButton(button_abort)
    msg_box.setEscapeButton(button_abort)
    msg_box.exec()

    clicked = msg_box.clickedButton()
    if clicked is button_set:
        return DifferenceAnswer.SET_ANYWAY
    if clicked is button_edit:
        return DifferenceAnswer.EDIT_LIMITS
    return DifferenceAnswer.ABORT


class PotentialDifferenceTable(QWidget):
    """
    Table of the allowed absolute potential differences between channels (upper triangle, empty cell: no limit)
    with a checkbox to switch the check off

    :param names: names of the channels
    :param enabled: check enabled
    :param limits: {(channel a, channel b): maximum absolute difference in V}
    :param parent: parent widget
    :param applied: text at the end of the explanation, when the values are used
    """

    # the check was switched on/off or a cell was edited by the user (not emitted by <setValues>)
    edited = pyqtSignal()

    def __init__(
        self,
        names: list[str],
        enabled: bool,
        limits: dict[tuple[int, int], float],
        parent: QWidget | None = None,
        applied: str = 'Applied immediately after saving.'
    ):
        super().__init__(parent)
        self.names = list(names)
        # cells are filled by the program (no <edited>)
        self.loading = False

        self.main_layout = QVBoxLayout()
        self.main_layout.setContentsMargins(0, 0, 0, 0)
        self.setLayout(self.main_layout)

        self.checkbox_enabled = QCheckBox('Check the potential differences when a voltage is set')
        self.checkbox_enabled.setToolTip('On: setting a voltage that exceeds an allowed difference shows a warning (set anyway, abort or edit the limits).\nOff: the table is ignored.')
        self.checkbox_enabled.setChecked(enabled)
        self.checkbox_enabled.toggled.connect(self.updateEnabled)
        self.checkbox_enabled.toggled.connect(lambda _: self.edited.emit())
        self.main_layout.addWidget(self.checkbox_enabled)

        self.label_info = QLabel(f'Maximum absolute voltage difference between two channels in V (empty: no limit). The set values are compared, a channel of a negative module (e.g. the cathode) counts as negative potential. {applied}')
        self.label_info.setWordWrap(True)
        self.main_layout.addWidget(self.label_info)

        count = len(names)
        self.table = QTableWidget(count - 1, count - 1)
        # rows: first channel (all but the last one), columns: second channel (all but the first one)
        self.table.setVerticalHeaderLabels(names[:-1])
        self.table.setHorizontalHeaderLabels(names[1:])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setToolTip('Maximum absolute voltage difference between the channel of the row and the channel of the column in V (empty: no limit)')

        # tint of the text color on the background: visible in the light and the dark theme
        base = self.palette().color(QPalette.ColorRole.Base).getRgb()[:3]
        text = self.palette().color(QPalette.ColorRole.Text).getRgb()[:3]
        tint = [round(0.8 * base_part + 0.2 * text_part) for base_part, text_part in zip(base, text)]
        disabled_brush = QBrush(QColor(*tint))
        self.loading = True
        for row in range(count - 1):
            for column in range(count - 1):
                channel_a, channel_b = row, column + 1
                item = QTableWidgetItem()
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if channel_b <= channel_a:
                    # lower triangle: the pair is already in the upper triangle
                    item.setFlags(Qt.ItemFlag.NoItemFlags)
                    item.setBackground(disabled_brush)
                    item.setText('–')
                self.table.setItem(row, column, item)
        self.loading = False
        self.setValues(enabled, limits)
        self.table.itemChanged.connect(self.itemEdited)

        # show all rows without scrolling
        height = self.table.horizontalHeader().height() + 2 * self.table.frameWidth()
        height += sum(self.table.rowHeight(row) for row in range(self.table.rowCount()))
        self.table.setMinimumHeight(height)
        self.table.setMaximumHeight(height)
        self.main_layout.addWidget(self.table)

        self.updateEnabled(enabled)

    def setValues(self, enabled: bool, limits: dict[tuple[int, int], float]):
        """
        Shows the check state and the limits (e.g. after they were changed in another table), <edited> is not emitted

        :param enabled: check enabled
        :param limits: {(channel a, channel b): maximum absolute difference in V}
        """

        self.loading = True
        try:
            self.checkbox_enabled.blockSignals(True)
            self.checkbox_enabled.setChecked(enabled)
            self.checkbox_enabled.blockSignals(False)
            self.updateEnabled(enabled)
            count = len(self.names)
            for row in range(count - 1):
                for column in range(row, count - 1):
                    item = self.table.item(row, column)
                    limit = limits.get((row, column + 1))
                    item.setText('' if limit is None else f'{limit:g}')
                    item.setBackground(QBrush())
            self.setNames(self.names)
        finally:
            self.loading = False

    def setNames(self, names: list[str]):
        """
        Changes the names of the channels (headers and tooltips), e.g. after a channel was renamed

        :param names: names of the channels (same number as before)
        """

        if len(names) != len(self.names):
            return
        self.names = list(names)
        loading = self.loading
        self.loading = True
        self.table.setVerticalHeaderLabels(self.names[:-1])
        self.table.setHorizontalHeaderLabels(self.names[1:])
        count = len(self.names)
        for row in range(count - 1):
            for column in range(row, count - 1):
                self.table.item(row, column).setToolTip(
                    f'Maximum |U({self.names[row]}) - U({self.names[column + 1]})| in V (empty: no limit)'
                )
        self.loading = loading

    def itemEdited(self, _item: QTableWidgetItem):
        """A cell was edited by the user"""

        if not self.loading:
            self.edited.emit()

    def updateEnabled(self, enabled: bool):
        """The table is greyed out if the check is off"""
        self.table.setEnabled(enabled)

    def enabled(self) -> bool:
        """Check enabled"""
        return self.checkbox_enabled.isChecked()

    def limits(self) -> tuple[dict[tuple[int, int], float], list[str]]:
        """
        Entered limits and errors (invalid cells are marked red)

        :returns: ({(channel a, channel b): limit in V}, list of error messages)
        """

        limits = {}
        errors = []
        count = len(self.names)
        # coloring the cells emits itemChanged
        loading = self.loading
        self.loading = True
        try:
            for row in range(count - 1):
                for column in range(row, count - 1):
                    channel_a, channel_b = row, column + 1
                    item = self.table.item(row, column)
                    text = item.text().strip().replace(',', '.')
                    item.setBackground(QBrush())
                    if not text:
                        continue
                    try:
                        limit = float(text)
                        if not limit >= 0 or limit == float('inf'):
                            raise ValueError
                    except ValueError:
                        errors.append(f'{self.names[channel_a]} - {self.names[channel_b]}: "{item.text()}" is not a voltage >= 0')
                        item.setBackground(QBrush(Qt.GlobalColor.red))
                        continue
                    limits[(channel_a, channel_b)] = limit
        finally:
            self.loading = loading
        return limits, errors


class PotentialDifferenceDialog(QDialog):
    """
    Dialog with the table of the allowed potential differences (opened by "Edit limits..." of the warning), the values
    are stored with "Save"

    :param parent: parent widget
    :param names: names of the channels
    :param enabled: check enabled
    :param limits: {(channel a, channel b): maximum absolute difference in V}
    """

    def __init__(
        self,
        parent: QWidget | None,
        names: list[str],
        enabled: bool,
        limits: dict[tuple[int, int], float]
    ):
        super().__init__(parent)
        self.setWindowTitle('Allowed potential differences')
        self.setMinimumWidth(550)

        self.main_layout = QVBoxLayout()
        self.setLayout(self.main_layout)

        self.table = PotentialDifferenceTable(
            names,
            enabled,
            limits,
            applied='Used immediately after "Save" (the same table is at the bottom of the EBIS panel).'
        )
        self.main_layout.addWidget(self.table)

        buttons_layout = QHBoxLayout()
        buttons_layout.addStretch(1)
        self.main_layout.addLayout(buttons_layout)
        self.button_cancel = QPushButton('Cancel')
        self.button_cancel.setToolTip('Close without saving')
        self.button_cancel.clicked.connect(self.reject)
        buttons_layout.addWidget(self.button_cancel)
        self.button_save = QPushButton('Save')
        self.button_save.setToolTip('Store the limits, they are used immediately')
        self.button_save.clicked.connect(self.save)
        buttons_layout.addWidget(self.button_save)

        # result after "Save": (enabled, limits)
        self.result_values: tuple[bool, dict[tuple[int, int], float]] | None = None
        self.table.table.setFocus()

    def save(self):
        """Checks the values, closes the dialog if they are valid (stored by the caller from <result_values>)"""

        limits, errors = self.table.limits()
        if errors:
            error_text = '\n'.join(errors)
            QMessageBox.warning(self, 'Invalid values!', f'Some values are invalid, nothing was saved:\n{error_text}')
            return
        self.result_values = (self.table.enabled(), limits)
        self.accept()
