from __future__ import annotations
from typing import TYPE_CHECKING, Callable
from math import log10, inf, ceil, isfinite
from collections import deque
from weakref import WeakSet
from time import time
from datetime import datetime
from os import path, listdir, rename as os_rename, remove as os_remove
from shutil import copy
from enum import Enum, auto


import numpy as np

from PyQt6.QtCore import Qt, pyqtSignal, QByteArray, QSize, QRect, QRectF, QPoint, QPointF, QObject, QEvent, QTimer, QDateTime
from PyQt6.QtGui import (
    QIcon, QPainter, QPixmap, QColor, QBrush, QLinearGradient, QPainterPath, QAction, QFont, QFontMetrics, QTextCursor,
    QPen, QTextFormat, QPalette, QValidator, QCloseEvent, QPaintEvent, QMouseEvent, QEnterEvent, QResizeEvent, QImage
)
from PyQt6.QtWidgets import (
    QHBoxLayout, QLabel, QWidget, QVBoxLayout, QSpinBox, QDoubleSpinBox, QCheckBox, QComboBox, QLineEdit, QPushButton,
    QListWidget, QListWidgetItem, QApplication, QStyleOption, QTableWidget, QTableWidgetItem, QAbstractItemView,
    QGridLayout, QLCDNumber, QFrame, QTextEdit, QMenuBar, QMessageBox, QInputDialog, QMenu, QColorDialog, QDialog,
    QGroupBox, QDateTimeEdit, QCalendarWidget, QDial, QHeaderView, QPlainTextEdit, QScrollArea, QSizePolicy, QStyle,
    QStyleOptionButton, QStylePainter, QToolButton, QLayout, QSplashScreen
)
from PyQt6.QtSvg import QSvgRenderer
from PyQt6 import sip

import pyqtgraph as pg
import pyqtgraph.functions


from Config.GlobalConf import GlobalConf, DefaultParams
from Config.StylesConf import Colors, Styles, Forms

from DB.db import DB

from Connection.USBPorts import getComports, USBAdapter

from Utility.ModifyWidget import setWidgetBackground
from Utility.Functions import CyclicList, getPrefix
from Utility.Color import hexToRgb, linearInterpolateColor, qColorToHex
from Utility.FileDialogs import selectFileDialog
from Utility.Icons import getIcon

if TYPE_CHECKING:
    from Windows.Main import MainWindow
    from Utility.Fitting import FitMethod


class SplashPixmap(QPixmap):
    """
    Splash screen image (icons/splash/splash.png, 2300 x 1150 with the title and transparent rounded corners) with texts drawn
    on it: the subtitle below the title, the version bottom left and the signature bottom right (right aligned, so
    longer lines extend to the left). The texts have a dark outline to be readable on the image

    :param image: image path
    :param subtitle: text below the title, e.g. "shutting down..."
    :param version: text bottom left, e.g. "v0.1.177"
    :param signature: lines bottom right, the first one bigger (e.g. name and e-mail)
    """

    def __init__(
        self,
        image: str,
        subtitle: str,
        version: str,
        signature: tuple[str, ...] | list[str]
    ):
        super().__init__(image)

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        width, height = self.width(), self.height()

        self.drawOutlinedText(painter, subtitle, QRect(0, 330, width, 120), Qt.AlignmentFlag.AlignHCenter, 92)
        self.drawOutlinedText(painter, version, QRect(70, height - 150, width // 2, 80), Qt.AlignmentFlag.AlignLeft, 64)

        # bottom up: the last line at the bottom, the first (biggest) line on top
        bottom = height - 70
        for index, line in reversed(list(enumerate(signature))):
            size = 64 if index == 0 else 52
            self.drawOutlinedText(painter, line, QRect(0, bottom - size - 12, width - 70, size + 12), Qt.AlignmentFlag.AlignRight, size)
            bottom -= size + 12
        painter.end()

    @staticmethod
    def drawOutlinedText(painter: QPainter, text: str, box: QRect, align: Qt.AlignmentFlag, pixel_size: int):
        """
        Draws a white text with a dark outline, aligned horizontally in the box and centered vertically

        :param painter: painter of the pixmap
        :param text: text (nothing is drawn if empty)
        :param box: box of the text
        :param align: horizontal alignment (AlignLeft, AlignHCenter or AlignRight)
        :param pixel_size: font size in pixels
        """

        if not text:
            return
        font = QFont('Bahnschrift')
        font.setPixelSize(pixel_size)
        font.setWeight(QFont.Weight.DemiBold)
        metrics = QFontMetrics(font)
        text_width = metrics.horizontalAdvance(text)
        x = box.left()
        if align == Qt.AlignmentFlag.AlignHCenter:
            x = box.left() + (box.width() - text_width) // 2
        elif align == Qt.AlignmentFlag.AlignRight:
            x = box.right() - text_width
        y = box.top() + (box.height() + metrics.ascent() - metrics.descent()) // 2

        path = QPainterPath()
        path.addText(QPointF(x, y), font, text)
        painter.strokePath(path, QPen(QColor(5, 5, 20), pixel_size / 12))
        painter.fillPath(path, QColor(235, 240, 255))


def createSplashScreen(subtitle: str) -> QSplashScreen:
    """
    Splash screen of the start and the shutdown: icons/splash/splash.png with the subtitle, the version and the signature of
    <GlobalConf.splash_signature>, scaled to at most half of the screen

    :param subtitle: text below the title
    """

    pixmap = SplashPixmap('icons/splash/splash.png', subtitle, f'v{GlobalConf.version}', GlobalConf.splash_signature)
    screen = QApplication.primaryScreen().availableVirtualGeometry()
    splash_size = QSize(int(min(766., screen.width() * 0.5)), int(min(383., screen.height() * 0.5)))
    pixmap = pixmap.scaled(splash_size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
    splash = QSplashScreen(pixmap)
    # the rounded corners are transparent
    splash.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
    return splash


class TabWidget(QWidget):
    """
    TabWidgets that acts as extended QWidget

    :param parent: parent widget
    """

    def __init__(
        self,
        parent: MainWindow,
        *args,
        **kwargs
    ):
        super().__init__(*args, parent=parent, **kwargs)
        self.main_window = parent

    def checkClosable(self) -> bool:
        """Checks if this tab is currently closeable"""
        return True

    def writeStatusBar(self, msg: str, visible_time: int = 3000):
        """
        Write to status bar of main window

        :param msg: new text of status bar
        :param visible_time: (optional) time in ms until status bar is cleared again. If 0, then message will stay persistent
        """

        self.main_window.writeStatusBar(msg, visible_time)

    def log(self, db: DB):
        """
        Called to log all important value

        :param db: database class
        """

        pass


class PopoutWidget(QDialog):
    """
    Popout widget used in VBoxTitleLayout if popout is requested

    :param vbox_title_layout: parent VBoxTitleLayout
    """

    def __init__(
        self,
        vbox_title_layout: VBoxTitleLayout
    ):
        self.vbox_title_layout = vbox_title_layout
        super().__init__(self.vbox_title_layout.parent)

        self.setWindowTitle(self.vbox_title_layout.title_str)
        if self.vbox_title_layout.popout_maximized:
            # a normal window (with maximize button, not always on top: it would cover the main window)
            self.setWindowFlags(Qt.WindowType.Window)
        else:
            self.setWindowFlags(Qt.WindowType.Tool | Qt.WindowType.WindowStaysOnTopHint)

        self.vbox_layout = QVBoxLayout()
        self.setLayout(self.vbox_layout)

        self.vbox_title_layout.body_scroll.setParent(self)
        self.vbox_layout.addWidget(self.vbox_title_layout.body_scroll)

        main_screen = self.vbox_title_layout.parent.screen() if self.vbox_title_layout.parent is not None else QApplication.primaryScreen()
        if self.vbox_title_layout.popout_maximized:
            # the whole monitor, preferably another one than the one of the main window
            other_screens = [screen for screen in QApplication.screens() if screen is not main_screen]
            screen = other_screens[0] if other_screens else main_screen
            self.setGeometry(screen.availableGeometry())
            return

        # as large as the content, but at most 90 % of the screen
        content_size = self.vbox_title_layout.body_widget.sizeHint() + QSize(40, 40)
        screen = main_screen.availableGeometry()
        width = min(content_size.width(), int(screen.width() * 0.9))
        height = min(content_size.height(), int(screen.height() * 0.9))
        self.resize(width, height)

    def closeEvent(self, event: QCloseEvent):
        """Called when close button is pressed"""
        self.vbox_title_layout.restoreMainWidget()
        event.accept()

    def reject(self):
        """Called when escape is pressed. QDialog would only hide itself without calling closeEvent"""
        self.close()


class NoButtonFocusFilter(QObject):
    """
    Application wide event filter that removes the keyboard focus from all QPushButtons and prevents them from being
    the auto-default button (otherwise pressing enter, e.g. in a spinbox, triggers the first button of a popped out panel).
    QPushButtons inside real dialogs (e.g. QMessageBox) keep their default behaviour.
    """

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        """Removes the focus from every QPushButton when it is polished"""

        if event.type() == QEvent.Type.Polish and isinstance(obj, QPushButton):
            window = obj.window()
            if not isinstance(window, QDialog) or isinstance(window, PopoutWidget):
                obj.setFocusPolicy(Qt.FocusPolicy.NoFocus)
                obj.setAutoDefault(False)
        return super().eventFilter(obj, event)


class VBoxTitleLayout(QVBoxLayout):
    """
    Class providing a QVBoxLayout with a title and style

    :param title: title of top line
    :param parent: parent widget
    :param title_style: style of title line
    :param title_style_busy: style of title line in busy mode
    :param busy_symbol: symbol when busy
    :param popout_enable: show a button to pop out the panel into its own window
    :param spacing: spacing of widgets
    :param add_stretch: if bool: addStretch(1) after title if True, else do nothing
                        if integer: addSpacing(addStretch) after title
    :param scroll_horizontal: if False, the panel is never narrower than its content
    :param fit_content: the panel is never wider than its content
    :param popout_maximized: the popped out window takes a whole monitor (another one than the main window if there is one)
    """

    # all layouts that can be popped out (to store and restore popped out panels)
    popout_instances: list[VBoxTitleLayout] = []
    # True when the panel was popped out, False when it was put back (e.g. for another layout of the panel)
    popout_changed = pyqtSignal(bool)

    def __init__(
        self,
        title: str,
        parent: QWidget | None = None,
        title_style: str = Styles.title_style_sheet,
        title_style_busy: str = Styles.title_style_sheet,
        busy_symbol: str = '⧖',
        popout_enable: bool = False,
        spacing: int = 0,
        add_stretch: bool | int = 0,
        scroll_horizontal: bool = True,
        fit_content: bool = False,
        popout_maximized: bool = False
    ):
        # not the layout of the parent (it has its own layout): only the parent of the title and the popped out window
        super().__init__()
        self.parent = parent
        self.scroll_horizontal = scroll_horizontal
        self.fit_content = fit_content
        self.popout_maximized = popout_maximized
        self.title_str = title
        self.title_style = title_style
        self.title_style_busy = title_style_busy
        self.busy_symbol = busy_symbol
        self.popout_enable = popout_enable

        self.setSpacing(spacing)
        self.header_layout = QHBoxLayout()

        self.title = QLabel(self.title_str, self.parent)
        self.title.setStyleSheet(title_style)
        self.header_layout.addWidget(self.title)

        self.popout_button: QPushButton | None = None
        self.popout_widget: PopoutWidget | None = None

        if self.popout_enable:
            VBoxTitleLayout.popout_instances.append(self)
            self.popout_button = IconButton(self.parent)
            self.popout_button.setToolTip('Pop out the panel into its own window (click again to put it back)')
            self.popout_button.setIcon(getIcon('open_external.svg'))
            self.popout_button.setStyleSheet(title_style)
            self.popout_button.clicked.connect(self._popout)
            self.header_layout.addWidget(self.popout_button)

        if isinstance(add_stretch, bool) and add_stretch:
            self.header_layout.addStretch(1)
        elif isinstance(add_stretch, int):
            self.header_layout.addSpacing(add_stretch)

        self.addLayout(self.header_layout)

        self.body_widget = QGroupBox(self.parent)

        # scrollbars only appear if the panel does not fit on the screen
        self.body_scroll = QScrollArea(self.parent)
        self.body_scroll.setWidgetResizable(True)
        self.body_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.body_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded if scroll_horizontal else Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.body_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.body_scroll.setWidget(self.body_widget)
        self.addWidget(self.body_scroll)

        self.body_replacement_widget = QGroupBox(self.parent)
        self.body_replacement_layout = QVBoxLayout()
        self.body_replacement_layout.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        self.label_popped_out = QLabel('Widget is popped out.', self.parent)
        self.body_replacement_layout.addWidget(self.label_popped_out)
        self.body_replacement_widget.setLayout(self.body_replacement_layout)
        self.addWidget(self.body_replacement_widget)
        self.body_replacement_widget.setVisible(False)

    def setBodyLayout(self, layout: QLayout):
        """Sets the layout of the body"""

        self.body_widget.setLayout(layout)
        if self.fit_content:
            self.body_widget.installEventFilter(self)
        self.body_scroll.verticalScrollBar().rangeChanged.connect(lambda: self.updateBodyMinimumWidth())
        self.updateBodyMinimumWidth()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """Keeps the width of the panel up to date if the content of the body changes its width"""

        if watched is self.body_widget and event.type() == QEvent.Type.LayoutRequest:
            self.updateBodyMinimumWidth()
        return False

    def scrollbarWidth(self) -> int:
        """Returns the width of the vertical scrollbar, 0 if it is not needed"""

        scrollbar = self.body_scroll.verticalScrollBar()
        return scrollbar.sizeHint().width() if scrollbar.maximum() > 0 else 0

    def contentWidth(self) -> int:
        """Returns the width of the panel that is needed for its content"""

        margins = self.contentsMargins()
        return self.body_widget.minimumSizeHint().width() + self.scrollbarWidth() + margins.left() + margins.right()

    def contentHeight(self) -> int:
        """Returns the height of the panel that is needed for its content"""

        margins = self.contentsMargins()
        header_height = self.header_layout.sizeHint().height() + self.spacing()
        body_height = self.body_widget.sizeHint().height() + 2 * self.body_scroll.frameWidth()
        return header_height + body_height + margins.top() + margins.bottom()

    def updateBodyMinimumWidth(self):
        """Updates the minimum and maximum width of the panel, needed if the content of the body changes its width"""

        if not self.scroll_horizontal:
            self.body_scroll.setMinimumWidth(self.body_widget.minimumSizeHint().width() + self.scrollbarWidth())
        if self.fit_content and self.parentWidget() is not None:
            self.parentWidget().setMaximumWidth(self.contentWidth())

    def busy(self, busy: bool = True, busy_text: str = ''):
        """
        Title changes when busy

        :param busy: is busy or not
        :param busy_text: additional busy text displayed in title
        """

        if busy:
            if not busy_text:
                self.title.setText(f'{self.title_str} {self.busy_symbol}')
            else:
                self.title.setText(f'{self.title_str} {self.busy_symbol} ({busy_text})')
            self.title.setStyleSheet(self.title_style_busy)

        else:
            self.title.setText(self.title_str)
            self.title.setStyleSheet(self.title_style)

    def _popout(self):
        """Removes all widgets from this QVBoxTitleLayout and stores them in the popout widget"""

        if self.popout_widget is None:
            self.removeWidget(self.body_scroll)
            self.body_scroll.setParent(None)

            self.popout_widget = PopoutWidget(self)
            if self.popout_maximized:
                self.popout_widget.showMaximized()
            else:
                self.popout_widget.show()
            self.body_replacement_widget.setVisible(True)
            self.popout_changed.emit(True)

        else:
            self.restoreMainWidget()

    def popoutGeometry(self) -> tuple[int, int, int, int] | None:
        """Returns geometry (x, y, width, height) of the popped out window, None if not popped out"""

        if self.popout_widget is None:
            return None
        geometry = self.popout_widget.geometry()
        return geometry.x(), geometry.y(), geometry.width(), geometry.height()

    def restorePopout(self, geometry: tuple[int, int, int, int] | list[int] | None = None):
        """
        Pops out the panel and moves it to the given geometry, if the window would be visible there.
        Otherwise the default position is used (e.g. the monitor was removed).

        :param geometry: (x, y, width, height) of the popped out window
        """

        if self.popout_widget is None:
            self._popout()

        if geometry is None or len(geometry) != 4:
            return

        rect = QRect(*[int(value) for value in geometry])
        if rect.width() < 50 or rect.height() < 50:
            return

        # the title bar (top left part of the window) must be on one of the screens
        title_point = rect.topLeft() + QPoint(min(50, rect.width() // 2), 10)
        if not any(screen.availableGeometry().contains(title_point) for screen in QApplication.screens()):
            GlobalConf.logger.info(f'Popped out panel "{self.title_str}" would be outside of the screens, using default position')
            return

        if not self.popout_maximized:
            self.popout_widget.setGeometry(rect)
            return

        # a window that was maximized when it was stored is maximized again (on the screen of the stored geometry)
        self.popout_widget.showNormal()
        self.popout_widget.setGeometry(rect)
        screen = QApplication.screenAt(rect.center())
        if screen is not None:
            available = screen.availableGeometry()
            if rect.width() >= 0.95 * available.width() and rect.height() >= 0.9 * available.height():
                self.popout_widget.showMaximized()

    def restoreMainWidget(self):
        """Restores all widgets inside this VBoxTitleLayout"""

        self.body_replacement_widget.setVisible(False)

        popped_out = self.popout_widget is not None
        if self.popout_widget:
            self.popout_widget.close()
            self.popout_widget = None
        self.addWidget(self.body_scroll)
        if popped_out:
            self.popout_changed.emit(False)


class InsertingGridLayout(QGridLayout):
    """
    Extends the QGridLayout such that a row of items can be inserted at once
    """

    def __init__(
        self,
        *args,
        **kwargs
    ):
        super().__init__(*args, **kwargs)

        self.lines: list[tuple[QFrame, int]] = []
        self.max_width = 0

    def _resizeHorizontalLines(self):
        """Resizes all horizontal lines to fit the widest row"""

        for line, row in self.lines:
            self.addWidget(line, row, 0, 1, self.max_width)

    def addHorizontalLine(
        self,
        fixed_columns: int = 0,
        frame_shadow: QFrame.Shadow = QFrame.Shadow.Sunken,
        color: QColor | Qt.GlobalColor | str = Colors.app_background_event
    ):
        """
        Adds a horizontal line

        :param fixed_columns: sets a fixed colum size
        :param frame_shadow: frame shadow mode
        :param color: color of line
        """

        row = self.rowCount()

        enable_rescaling = bool(fixed_columns)
        if not enable_rescaling:
            fixed_columns = self.max_width

        line = QFrame()
        line.setFrameShape(QFrame.Shape.HLine)
        line.setFrameShadow(frame_shadow)
        line.setStyleSheet(f'background-color: {qColorToHex(QColor(color))};')

        if enable_rescaling:
            self.lines.append((line, row))

        self.addWidget(line, row, 0, 1, fixed_columns)

    def addWidgets(self, *widgets: QWidget | tuple[QWidget, int] | None):
        """
        Adds Widgets as new row

        :param widgets: widget - widget that takes one column
                        tuple[widget, columns] - widget that spans over multiple columns
                        None - left out column
        """

        row = self.rowCount()
        width = 0

        for widget in widgets:
            width += 1
            if widget is None:
                continue

            if isinstance(widget, tuple):
                self.addWidget(widget[0], row, width - 1, 1, widget[1])
                width += widget[1] - 1
            else:
                self.addWidget(widget, row, width - 1)

        self.max_width = max(self.max_width, width)
        self._resizeHorizontalLines()


class InputHBoxLayout(QHBoxLayout):
    """
    Quick horizontal layout for checkbox, label and input. Extends the QHBoxLayout.

    :param label: text of label for widget
    :param widget: widget to be displayed
    :param tooltip: (optional) tooltip of label and widget
    :param split: (optional) percentage split between label and widget
    :param disabled: (optional) enable/disable input
    :param hidden: (optional) hide input and label
    :param checkbox: (optional) add checkbox before label. set to True/False if it should be checked on startup
    :param checkbox_connected: (optional) determines if the widget should be enabled/disabled depending on the checkbox state
    """

    def __init__(
        self,
        label: str,
        widget: QWidget | None,
        *args,
        tooltip: str | None = None,
        split: int = 50,
        disabled: bool = False,
        hidden: bool = False,
        checkbox: bool | None = None,
        checkbox_connected: bool = True,
        **kwargs
    ):
        super().__init__(*args, **kwargs)

        self.checkbox = None
        self.default_checkbox = checkbox
        self.label = None
        self.widget = widget

        # Label without checkbox
        if not isinstance(checkbox, bool):
            if widget is None:
                label = f'<b>{label}</b>'
            self.label = QLabel(label)
            if hidden:
                self.label.hide()
            if tooltip is not None:
                self.label.setToolTip(tooltip)
            self.label.mouseReleaseEvent = lambda _: self.mark(False)

            self.addWidget(self.label, stretch=split)
            if widget is None:
                return

        # Label with checkbox
        else:
            self.checkbox = QCheckBox(label)
            self.checkbox.setChecked(checkbox)
            if checkbox_connected and widget is not None:
                self.checkbox.toggled.connect(lambda state: self.widget.setEnabled(state))
            if hidden:
                self.checkbox.hide()
            if tooltip is not None:
                self.checkbox.setToolTip(tooltip)
            self.checkbox.clicked.connect(lambda _: self.mark(False))

            self.addWidget(self.checkbox, stretch=split)
            if widget is None:
                return

        # Widget
        self.widget = widget
        if tooltip is not None:
            self.widget.setToolTip(tooltip)
        if checkbox is False or disabled:
            self.widget.setEnabled(False)
        if hidden:
            self.widget.hide()
        self.addWidget(self.widget, stretch=100 - split)

        self.widget.mouseReleaseEvent = lambda _: self.mark(False)

        if isinstance(self.widget, QSpinBox) or isinstance(self.widget, QDoubleSpinBox):
            self.widget.valueChanged.connect(lambda _: self.mark(False))

    def setEnabled(self, state: bool):
        """
        Enables widget and checkbox

        :param state: True - enable; False - disable
        """

        if self.widget is not None:
            self.widget.setEnabled(state)
        if self.checkbox is not None:
            self.checkbox.setEnabled(state)

    def setHidden(self, state: bool = True):
        """
        Hides/Shows widget

        :param state: True - hide; False - show
        """

        self.label.setHidden(state)
        if self.widget is not None:
            self.widget.setHidden(state)
        if self.checkbox is not None:
            self.checkbox.setHidden(state)

    def mark(self, enable: bool = True):
        """
        Enables/disables widget background color

        :param enable: True - show background; False - no background
        """

        if self.widget is not None:
            setWidgetBackground(self.widget, enable)

    def reset(self):
        """Resets the widget and clears mark"""
        self.mark(False)
        if hasattr(self.widget, 'reset'):
            self.widget.reset()
        if self.checkbox is not None:
            self.checkbox.setChecked(self.default_checkbox)


class SpinBoxRange:
    """
    Special input ranges for SpinBox and DoubleSpinBox
    """

    INF = 2147483647
    NEG_INF = -2147483648
    INF_INF = (NEG_INF, INF)
    ZERO_INF = (0, INF)
    ONE_INF = (1, INF)
    NEG_INF_ZERO = (NEG_INF, 0)
    NEG_ONE_INF = (-1, INF)


class SpinBox(QSpinBox):
    """
    Extension of QSpinBox.

    :param default: default value to start with and reset
    :param step_size: (optional) step size for increasing/decreasing
    :param input_range: (optional) valid input range
    :param scroll: (optional) if scrolling changes the value
    :param buttons: (optional) if buttons for increasing/decreasing should be displayed
    """

    def __init__(
        self,
        *args,
        default: float | int = 0,
        step_size: int | None = None,
        input_range: tuple[float, float] | None = None,
        scroll: bool = False,
        buttons: bool = False,
        **kwargs
    ):
        super().__init__(*args, **kwargs)

        self.setMinimumSize(50, 20)

        default = int(default)
        self.default = default

        if step_size is not None:
            self.setSingleStep(step_size)

        if input_range is not None:
            self.setRange(int(input_range[0]), int(input_range[1]))

        if buttons is False:
            self.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)

        if not scroll:
            self.wheelEvent = lambda event: None

        self.setValue(default)

    def reset(self):
        """Resets itself to its default value"""
        self.setValue(self.default)


class DecimalDoubleSpinBox(QDoubleSpinBox):
    """
    QDoubleSpinBox that takes "." and "," as decimal separator (the numpad key gives "," on a German keyboard): the
    other one is replaced by the decimal separator of the locale while typing or pasting
    """

    def toLocaleDecimal(self, text: str) -> str:
        """Replaces the other decimal separator in the number part of the text (not in the prefix or suffix)"""

        decimal = self.locale().decimalPoint()
        other = ',' if decimal == '.' else '.'
        prefix, suffix = self.prefix(), self.suffix()
        start = len(prefix) if prefix and text.startswith(prefix) else 0
        end = len(text)
        if suffix and text.endswith(suffix) and end - len(suffix) >= start:
            end -= len(suffix)
        return text[:start] + text[start:end].replace(other, decimal) + text[end:]

    def validate(self, text: str, position: int) -> tuple[QValidator.State, str, int]:
        """Validates the input after replacing the other decimal separator"""
        return super().validate(self.toLocaleDecimal(text), position)

    def valueFromText(self, text: str) -> float:
        """Converts the text into the value after replacing the other decimal separator"""
        return super().valueFromText(self.toLocaleDecimal(text))


class DoubleSpinBox(DecimalDoubleSpinBox):
    """
    Extension of QDoubleSpinBox (takes "." and "," as decimal separator, see <DecimalDoubleSpinBox>).

    :param default: default value to start with and reset
    :param step_size: (optional) step size for increasing/decreasing
    :param input_range: (optional) valid input range
    :param scroll: (optional) if scrolling changes the value
    :param decimals: (optional) number of decimal places
    :param buttons: (optional) if buttons for increasing/decreasing should be displayed
    :param readonly: (optional) read only allowed - automatically disables buttons
    :param click_copy: (optional) copies its data into the clipboard - automatically sets readonly
    """

    def __init__(
        self,
        *args,
        default: float = 0,
        step_size: float | None = None,
        input_range: tuple[float, float] | None = None,
        scroll: bool = False,
        decimals: int | None = None,
        buttons: bool = False,
        readonly: bool = False,
        click_copy: bool = False,
        **kwargs
    ):
        super().__init__(*args, **kwargs)

        self.setMinimumSize(50, 20)

        self.default = default
        self.click_copy = click_copy
        self.decimals_min = 1

        if step_size is not None:
            self.setSingleStep(step_size)

        if input_range is not None:
            self.setRange(input_range[0], input_range[1])

        if decimals is not None:
            self.setDecimals(decimals)

        if not buttons or readonly or click_copy:
            self.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)

        if readonly or click_copy:
            self.setReadOnly(True)

        if click_copy:
            self.setToolTip('Click to copy')
            self.setLineEdit(LineEdit(click_copy=True))

        if not scroll:
            self.wheelEvent = lambda event: None

        self.setValue(default)

    def reset(self):
        """Resets itself to its default value"""
        self.setValue(self.default)

    def textFromValue(self, value: float) -> str:
        """Removes unnecessary long tailing zeros in input field"""
        decimals_total = decimals = self.decimals()
        value_str = f'{value:.{decimals_total}f}'
        for char in value_str[::-1]:
            if char != '0':
                break
            decimals -= 1
        decimals = max(decimals, self.decimals_min)
        decimals_remove = decimals_total - decimals
        value_formatted_str = super().textFromValue(value)
        if decimals_remove:
            value_formatted_str = value_formatted_str[:-decimals_remove]
        return value_formatted_str


class IPv4Edit(QWidget):
    """
    Four fields (0-255) for an IPv4 address. Has text() and setText() like a QLineEdit

    :param ip: starting address as tuple of 4 ints or "a.b.c.d"
    """

    def __init__(
        self,
        ip: tuple[int, int, int, int] | str = (0, 0, 0, 0),
        *args,
        **kwargs
    ):
        super().__init__(*args, **kwargs)

        self.main_layout = QHBoxLayout()
        self.main_layout.setContentsMargins(0, 0, 0, 0)
        self.main_layout.setSpacing(2)
        self.setLayout(self.main_layout)

        self.fields: list[SpinBox] = []
        for i in range(4):
            if i:
                self.main_layout.addWidget(QLabel('.'))
            field = SpinBox(default=0, input_range=(0, 255))
            field.setMinimumWidth(40)
            self.fields.append(field)
            self.main_layout.addWidget(field)
        self.main_layout.addStretch(1)

        self.setIP(ip)

    def ip(self) -> tuple[int, int, int, int]:
        """Returns the address as tuple"""
        return tuple(field.value() for field in self.fields)

    def setIP(self, ip: tuple[int, int, int, int] | str):
        """
        Sets the address, invalid text is ignored

        :param ip: address as tuple of 4 ints or "a.b.c.d"
        """

        if isinstance(ip, str):
            try:
                ip = tuple(int(part) for part in ip.replace(',', '.').split('.'))
            except ValueError:
                return

        if len(ip) != 4:
            return

        for field, part in zip(self.fields, ip):
            field.setValue(int(part))

    def text(self) -> str:
        """Returns the address as "a.b.c.d\""""
        return '.'.join(str(part) for part in self.ip())

    def setText(self, text: str):
        """Sets the address from "a.b.c.d\""""
        self.setIP(text)

    def setPlaceholderText(self, text: str):
        """Does nothing, only exists to be used like a QLineEdit"""

    def setToolTip(self, tooltip: str):
        """Sets the tooltip of all fields"""

        super().setToolTip(tooltip)
        for field in self.fields:
            field.setToolTip(tooltip)


class ScientificDoubleSpinBox(QDoubleSpinBox):
    """
    Extension of QDoubleSpinBox for values in scientific notation (e.g. pressures like 1.5E-8)

    :param default: default value to start with and reset
    :param input_range: (optional) valid input range
    :param significant_digits: (optional) number of digits after the decimal point of the mantissa
    :param buttons: (optional) if buttons for increasing/decreasing should be displayed
    :param scroll: (optional) if scrolling changes the value
    """

    def __init__(
        self,
        *args,
        default: float = 0,
        input_range: tuple[float, float] | None = None,
        significant_digits: int = 2,
        buttons: bool = False,
        scroll: bool = False,
        **kwargs
    ):
        super().__init__(*args, **kwargs)

        self.setMinimumSize(70, 20)

        self.default = default
        self.significant_digits = significant_digits

        # QDoubleSpinBox rounds the value to its decimals
        self.setDecimals(323)

        if input_range is not None:
            self.setRange(input_range[0], input_range[1])

        if not buttons:
            self.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)

        if not scroll:
            self.wheelEvent = lambda event: None

        self.setValue(default)

    def reset(self):
        """Resets itself to its default value"""
        self.setValue(self.default)

    def textFromValue(self, value: float) -> str:
        """Displays value in scientific notation"""
        return f'{value:.{self.significant_digits}E}'

    def valueFromText(self, text: str) -> float:
        """Converts text into value"""

        try:
            return float(text.strip().replace(',', '.'))
        except ValueError:
            return self.value()

    def validate(self, text: str, position: int) -> tuple[QValidator.State, str, int]:
        """Validates the input, accepts e.g. "1.5e-8", "1.5E-8" or "0.000000015\""""

        stripped = text.strip().replace(',', '.')
        try:
            value = float(stripped)
        except ValueError:
            # partial input like "1.", "1e", "1e-"
            if stripped == '' or all(char in '0123456789.eE+-' for char in stripped):
                return QValidator.State.Intermediate, text, position
            return QValidator.State.Invalid, text, position

        if self.minimum() <= value <= self.maximum():
            return QValidator.State.Acceptable, text, position
        return QValidator.State.Intermediate, text, position

    def fixup(self, text: str) -> str:
        """Clamps the input to the range when editing is finished"""

        try:
            value = float(text.strip().replace(',', '.'))
        except ValueError:
            return self.textFromValue(self.value())
        return self.textFromValue(min(max(value, self.minimum()), self.maximum()))

    def stepBy(self, steps: int):
        """Steps the mantissa: 1.0E-8 -> 2.0E-8 (up) or 9.0E-9 (down)"""

        value = self.value()
        if value <= 0:
            super().stepBy(steps)
            return

        for _ in range(abs(steps)):
            exponent = int(np.floor(np.log10(value)))
            mantissa = round(value / 10 ** exponent, self.significant_digits)
            if steps > 0:
                value = (mantissa + 1) * 10 ** exponent
            else:
                value = (mantissa - 1) * 10 ** exponent if mantissa > 1 else 9 * 10 ** (exponent - 1)
        self.setValue(min(max(value, self.minimum()), self.maximum()))


class LineEdit(QLineEdit):
    """
    Extension of QLineEdit

    :param default: default value to start with and reset
    :param placeholder: (optional) placeholder text
    :param max_length: (optional) maximum input length
    :param readonly: (optional) read only allowed - automatically disables buttons
    :param click_copy: (optional) copies its data into the clipboard - automatically sets readonly
    """

    def __init__(
        self,
        *args,
        default: str = '',
        placeholder: str | None = None,
        max_length: int | None = None,
        readonly: bool = False,
        click_copy: bool = False,
        **kwargs
    ):
        super().__init__(*args, **kwargs)

        self.default = default
        self.setText(default)
        self.click_copy = click_copy

        if placeholder is not None:
            self.setPlaceholderText(placeholder)

        if max_length is not None:
            self.setMaxLength(max_length)

        if readonly or click_copy:
            self.setReadOnly(True)

        if click_copy:
            self.setToolTip('Click to copy')

    def reset(self):
        """Resets itself to its default value"""
        self.setText(self.default)

    def mousePressEvent(self, event: QMouseEvent):
        """Copies the text into the clipboard if click_copy is set"""

        if self.click_copy:
            QApplication.clipboard().setText(self.text())
        super().mousePressEvent(event)


class ComboBox(QComboBox):
    """
    Extension of QComboBox

    :param default: default selected element
    :param entries: list of possible choices
    :param tooltips: (optional) list of tooltips when hovered over one choice
    :param entries_save: (optional) list of entries for saving
    :param numbering: (optional) numbers entries (starting from this index)
    :param label_default: (optional) labels the default selected
    :param disabled_list: (optional) enable/disable choices
    :param scroll: (optional) enable/disable scrolling
    """

    def __init__(
        self,
        *args,
        default: int = 0,
        entries: list[str] | None = None,
        tooltips: list[str] | None = None,
        entries_save: list | None = None,
        numbering: int | None = None,
        label_default: bool = False,
        disabled_list: list[int] | None = None,
        scroll: bool = False,
        **kwargs
    ):
        super().__init__(*args, **kwargs)

        self.default = default
        self.entries_save = entries_save

        if entries is None:
            entries = []
        self.entries = entries

        if numbering is not None:
            if default:
                self.default -= numbering
            entries = [f'{i + numbering}: {entry}' for i, entry in enumerate(entries)]

        if label_default:
            entries[self.default] = f'{entries[self.default]} (default)'

        self.addItems(entries)
        self.setCurrentIndex(self.default)

        if tooltips is not None and len(tooltips) == len(entries):
            for i, tip in enumerate(tooltips):
                self.setItemData(i, tip, Qt.ItemDataRole.ToolTipRole)

        if disabled_list is not None:
            for i in disabled_list:
                self.model().item(i, 0).setEnabled(False)

        if not scroll:
            self.wheelEvent = lambda event: None

    def reinitialize(
        self,
        default: int = 0,
        entries: list[str] | None = None,
        tooltips: list[str] | None = None,
        entries_save: list | None = None,
        numbering: int | None = None,
        label_default: bool = False,
        disabled_list: list[int] | None = None,
        scroll: bool = False
    ):
        """
        Reinitializes itself

        :param default: default selected element
        :param entries: list of possible choices
        :param tooltips: (optional) list of tooltips when hovered over one choice
        :param entries_save: (optional) list of entries for saving
        :param numbering: (optional) numbers entries (starting from this index)
        :param label_default: (optional) labels the default selected
        :param disabled_list: (optional) enable/disable choices
        :param scroll: (optional) enable/disable scrolling
        """

        self.clear()

        self.default = default
        self.entries_save = entries_save

        if entries is None:
            entries = []
        self.entries = entries

        if numbering is not None:
            if default:
                self.default -= numbering
            entries = [f'{i + numbering}: {entry}' for i, entry in enumerate(entries)]

        if label_default:
            entries[self.default] = f'{entries[self.default]} (default)'

        self.addItems(entries)
        self.setCurrentIndex(self.default)

        if tooltips is not None and len(tooltips) == len(entries):
            for i, tip in enumerate(tooltips):
                self.setItemData(i, tip, Qt.ItemDataRole.ToolTipRole)

        if disabled_list is not None:
            for i in disabled_list:
                self.model().item(i, 0).setEnabled(False)

        if not scroll:
            self.wheelEvent = lambda event: None

    def reset(self):
        """Resets itself to its default value"""
        self.setCurrentIndex(self.default)

    def getValue(self, text: bool = False, save: bool = False) -> int | str | object:
        """
        Returns value of widget

        :param text: return text of selected choice
        :param save: return save element of selected choice
        :return: index of the selected choice, its text or its save element
        """

        current_index = self.currentIndex()
        if text:
            if current_index == -1:
                return '-1'
            return self.entries[current_index]
        if save and self.entries_save is not None:
            if current_index == -1:
                return '-1'
            return self.entries_save[current_index]
        return current_index

    def setValue(self, value: int | object, from_entries_save: bool = False):
        """
        Sets value of widget

        :param value: index to be set or element of entries_save
        :param from_entries_save: value is element of entries_save list
        """

        if from_entries_save:
            value = self.entries_save.index(value)
        self.setCurrentIndex(value)

    def getDefaultSave(self) -> object | None:
        """Returns default from entry_save"""

        if self.default in range(len(self.entries_save)):
            return self.entries_save[self.default]
        return None

    def updateDisabledList(self, disabled_list: list[int] | None = None):
        """
        Update the disabled list

        :param disabled_list: new disabled list
        """

        if disabled_list is None:
            disabled_list = []

        for i in range(len(self.entries)):
            enable = True
            if i in disabled_list:
                enable = False
            self.model().item(i, 0).setEnabled(enable)


class FilePath(QWidget):
    """
    Extension of QLineEdit for selecting and displaying a file path local and remote

    :param placeholder: (optional) placeholder text
    :param function: (optional) function that will be called when local button is pressed.
                                Return value of the function will be displayed.
    :param icon: (optional) icon of pushbutton for local file
    """

    def __init__(
        self,
        placeholder: str | None = None,
        function: Callable | None = None,
        icon: QIcon | None = None,
        **kwargs
    ):
        super().__init__(**kwargs)

        self.layout = QHBoxLayout()
        self.layout.setContentsMargins(0, 0, 0, 0)
        self.setLayout(self.layout)

        self.path = ''
        self.path_display = QLineEdit()
        if placeholder is not None:
            self.path_display.setPlaceholderText(placeholder)
        self.path_display.setReadOnly(True)
        self.path_display.setMinimumWidth(300)
        self.layout.addWidget(self.path_display, Qt.AlignmentFlag.AlignLeft)

        self.function = function
        self.button = IconButton()
        if self.function is not None:
            if icon is None:
                icon = getIcon('open.svg')
            self.button.setIcon(icon)
            self.layout.addWidget(self.button, Qt.AlignmentFlag.AlignRight)

            self.button.clicked.connect(self.selectPath)

    def setPath(self, new_path: str):
        """Sets a path"""
        self.path = new_path
        self.displayPath()

    def displayPath(self):
        """Displays the path in QLineEdit"""
        if not self.path:
            self.path_display.setText('')
            return
        self.path_display.setText(self.path)

    def selectPath(self):
        """Sets a new local path"""
        returned_path = self.function()
        if returned_path is not None:
            self.path = returned_path
            self.displayPath()


class ClockDial(QDial):
    """
    Class extending the QDial as Clock interface

    :param clock_type: type of clock <ClockType>
    :param size: size of clock
    """

    clockValueChanged = pyqtSignal(int)

    class ClockType(Enum):
        """
        Supported clock types
        """

        HOUR_12 = auto()
        HOUR_24 = auto()
        MINUTE = auto()
        SECOND = auto()

    def __init__(
        self,
        clock_type: ClockType,
        *args,
        size: int | None = None,
        **kwargs
    ):
        super().__init__(*args, **kwargs)

        self.clock_type = clock_type
        self.size = size

        if self.clock_type == ClockDial.ClockType.HOUR_12:
            self.max_value = 12
            self.division = 1
        elif self.clock_type == ClockDial.ClockType.HOUR_24:
            self.max_value = 24
            self.division = 2
        elif self.clock_type == ClockDial.ClockType.MINUTE or self.clock_type == ClockDial.ClockType.SECOND:
            self.max_value = 60
            self.division = 5
        else:
            raise NotImplementedError(f'ClockDial of type {self.clock_type} is not implemented.')

        self.setRange(0, self.max_value)
        self.setNotchesVisible(False)
        self.setWrapping(True)

        if self.size is None:
            self.size = 100
        self.setMinimumSize(self.size, self.size)
        self.setPageStep(1)
        self.setValue(0)

        self.valueChanged.connect(lambda: self.clockValueChanged.emit(self.value()))

    def setValue(self, value: int):
        """Sets the value"""
        super().setValue(int(value + self.max_value / 2) % self.max_value)

    def value(self) -> int:
        """Gets the value"""
        return int(super().value() + self.max_value / 2) % self.max_value

    def paintEvent(self, event: QPaintEvent):
        """Custom paint event to draw the labels around the QDial"""

        painter_notches = QPainter(self)

        rect = self.rect()
        # somehow the center is not really the center of the QDial for whyever this might be
        center_x, center_y = rect.center().x() + 2, rect.center().y() + 2
        size = min(rect.width(), rect.height())
        radius = size / 2

        # draw notches
        for i in range(0, self.max_value):
            angle = (i / self.max_value) * 2 * np.pi

            if i % self.division == 0:
                notch_end_radius = radius
                pen = QPen(Qt.GlobalColor.black, 1.5)
            else:
                notch_end_radius = radius * 0.9
                pen = QPen(Qt.GlobalColor.darkGray, 1)

            painter_notches.setPen(pen)

            notch_end_x = int(center_x + (notch_end_radius * np.cos(angle)))
            notch_end_y = int(center_y + (notch_end_radius * np.sin(angle)))

            painter_notches.drawLine(center_x, center_y, notch_end_x, notch_end_y)

        # draw dial
        super().paintEvent(event)

        painter_label = QPainter(self)

        font = QFont()
        font_size = size // 12
        font.setPointSize(font_size)
        painter_label.setFont(font)

        radius_label = radius - font_size * 1.75

        # draw text
        divisions = self.max_value // self.division
        for i in range(0, divisions):
            angle = (i / divisions) * 2 * np.pi

            label_x = center_x - radius_label * 0.8 * np.sin(angle)
            label_y = center_y - radius_label * 0.8 * np.cos(angle)

            text_rect = QRectF(QPointF(label_x - font_size, label_y - font_size),
                               QPointF(label_x + font_size, label_y + font_size))
            painter_label.drawText(text_rect, Qt.AlignmentFlag.AlignCenter, str(self.max_value - i * self.division))


class Clock(QWidget):
    """
    Clock widget to select a time

    :param am_pm: select between am and pm OR have a 24 hour clock
    :param seconds_flag: show seconds
    :param clock_size: size of ClockDial Widget
    :param timestamp: time to be displayed
    """

    def __init__(
        self,
        *args,
        am_pm: bool = False,
        seconds_flag: bool = True,
        clock_size: int | None = None,
        timestamp: datetime | None = None,
        **kwargs
    ):
        super().__init__(*args, **kwargs)

        self.am_pm = am_pm
        self.seconds_flag = seconds_flag
        self.clock_size = clock_size

        self.main_layout = QHBoxLayout()
        self.setLayout(self.main_layout)

        if self.am_pm:
            self.hour_dial = ClockDial(ClockDial.ClockType.HOUR_12)
            self.hour_spinbox = SpinBox(input_range=(0, 11), buttons=True)

            self.am_pm_vbox = QVBoxLayout()
            self.am_pm_vbox.setAlignment(Qt.AlignmentFlag.AlignVCenter)
            self.am_button = QPushButton('AM')
            self.am_button.setToolTip('Swith to AM')
            self.am_button.setCheckable(True)
            self.am_button.setChecked(True)
            self.am_button.clicked.connect(lambda: self._amClicked(True))
            self.am_pm_vbox.addWidget(self.am_button)
            self.pm_button = QPushButton('PM')
            self.pm_button.setToolTip('Swith to PM')
            self.pm_button.setCheckable(True)
            self.pm_button.setChecked(False)
            self.pm_button.clicked.connect(lambda: self._amClicked(False))
            self.am_pm_vbox.addWidget(self.pm_button)
            self.main_layout.addLayout(self.am_pm_vbox)
        else:
            self.hour_dial = ClockDial(ClockDial.ClockType.HOUR_24)
            self.hour_spinbox = SpinBox(input_range=(0, 23), buttons=True)
        self.hour_dial.setToolTip('Select hour')
        self.hour_spinbox.setToolTip('Select hour')
        self.hour_dial.clockValueChanged.connect(self.hour_spinbox.setValue)
        self.hour_spinbox.valueChanged.connect(self.hour_dial.setValue)
        self.hour_vbox = QVBoxLayout()
        self.hour_vbox.addWidget(self.hour_dial)
        self.hour_hbox = QHBoxLayout()
        self.hour_vbox.addLayout(self.hour_hbox)
        self.hour_hbox.addWidget(QLabel('Hour:'))
        self.hour_hbox.addWidget(self.hour_spinbox)
        self.main_layout.addLayout(self.hour_vbox)

        self.minute_dial = ClockDial(ClockDial.ClockType.MINUTE)
        self.minute_spinbox = SpinBox(input_range=(0, 59), buttons=True)
        self.minute_dial.setToolTip('Select minute')
        self.minute_spinbox.setToolTip('Select minute')
        self.minute_dial.clockValueChanged.connect(self.minute_spinbox.setValue)
        self.minute_spinbox.valueChanged.connect(self.minute_dial.setValue)
        self.minute_vbox = QVBoxLayout()
        self.minute_vbox.addWidget(self.minute_dial)
        self.minute_hbox = QHBoxLayout()
        self.minute_vbox.addLayout(self.minute_hbox)
        self.minute_hbox.addWidget(QLabel('Minute:'))
        self.minute_hbox.addWidget(self.minute_spinbox)
        self.main_layout.addLayout(self.minute_vbox)

        if self.seconds_flag:
            self.second_dial = ClockDial(ClockDial.ClockType.SECOND)
            self.second_spinbox = SpinBox(input_range=(0, 59), buttons=True)
            self.second_dial.setToolTip('Select second')
            self.second_spinbox.setToolTip('Select second')
            self.second_dial.clockValueChanged.connect(self.second_spinbox.setValue)
            self.second_spinbox.valueChanged.connect(self.second_dial.setValue)
            self.second_vbox = QVBoxLayout()
            self.second_vbox.addWidget(self.second_dial)
            self.second_hbox = QHBoxLayout()
            self.second_vbox.addLayout(self.second_hbox)
            self.second_hbox.addWidget(QLabel('Second:'))
            self.second_hbox.addWidget(self.second_spinbox)
            self.main_layout.addLayout(self.second_vbox)

        if timestamp is None:
            timestamp = datetime.now()
        self.setTime(timestamp)

    def _amClicked(self, state: bool):
        """AM button is clicked"""

        self.am_button.setChecked(state)
        self.pm_button.setChecked(not state)

    def setTime(self, timestamp: datetime):
        """
        Set the time to given datetime

        :param timestamp: datetime object
        """

        if self.am_pm:
            self._amClicked(timestamp.hour < 12)

        self.hour_dial.setValue(timestamp.hour)
        self.minute_dial.setValue(timestamp.minute)

        if self.seconds_flag:
            self.second_dial.setValue(timestamp.second)

    def getTime(self) -> datetime:
        """
        Get the time of clock widget

        :returns: datetime object
        """

        hour = self.hour_dial.value()
        if self.am_pm and self.pm_button.isChecked():
            hour += 12

        second = 0
        if self.seconds_flag:
            second = self.second_dial.value()

        return datetime(2000, 1, 1, hour, self.minute_dial.value(), second)


class DateTimeWidget(QWidget):
    """
    Date time widget

    :param am_pm: select between am and pm OR have a 24 hour clock
    :param seconds_flag: show seconds
    :param clock_size: size of ClockDial Widget
    :param timestamp: time to be displayed
    """

    def __init__(
        self,
        *args,
        am_pm: bool = False,
        seconds_flag: bool = True,
        clock_size: int | None = None,
        timestamp: datetime | None = None,
        **kwargs
    ):
        super().__init__(*args, **kwargs)

        self.main_layout = QVBoxLayout()
        self.setLayout(self.main_layout)

        self.calendar_widget = QCalendarWidget()
        self.main_layout.addWidget(QLabel('Pick date:'), alignment=Qt.AlignmentFlag.AlignHCenter)
        self.main_layout.addWidget(self.calendar_widget)

        self.clock_widget = Clock(am_pm=am_pm, seconds_flag=seconds_flag, clock_size=clock_size)
        self.main_layout.addWidget(QLabel('Pick time:'), alignment=Qt.AlignmentFlag.AlignHCenter)
        self.main_layout.addWidget(self.clock_widget)

        self.selection_hbox = QHBoxLayout()
        self.main_layout.addLayout(self.selection_hbox)

        self.now_button = QPushButton('Set date-time to now')
        self.now_button.setToolTip('Update the date-time to current date-time')
        self.now_button.clicked.connect(self.setNow)
        self.selection_hbox.addWidget(self.now_button)

        if timestamp is None:
            timestamp = datetime.now()
        self.setTime(timestamp)

    def setNow(self):
        """Set the time to now"""
        self.setTime(datetime.now())

    def setTime(self, timestamp: datetime):
        """
        Set the time to given datetime

        :param timestamp: datetime object
        """

        self.calendar_widget.setSelectedDate(timestamp)
        self.clock_widget.setTime(timestamp)

    def getTime(self) -> datetime:
        """
        Get the time of clock widget

        :returns: datetime object
        """

        calendar = self.calendar_widget.selectedDate()
        clock = self.clock_widget.getTime()

        return datetime(
            year=calendar.year(),
            month=calendar.month(),
            day=calendar.day(),
            hour=clock.hour,
            minute=clock.minute,
            second=clock.second
        )


class DateTimeDialog(QDialog):
    """
    Dialog to select date and time

    :param title: title of widget
    :param am_pm: select between am and pm OR have a 24 hour clock
    :param seconds_flag: show seconds
    :param clock_size: size of ClockDial Widget
    :param timestamp: time to be displayed
    """

    def __init__(
        self,
        *args,
        title: str,
        am_pm: bool = False,
        seconds_flag: bool = True,
        clock_size: int | None = None,
        timestamp: datetime | None = None,
        **kwargs
    ):
        super().__init__(*args, **kwargs)

        if timestamp is None:
            timestamp = datetime.now()
        self.timestamp = timestamp

        self.setWindowTitle(title)
        self.setWindowFlag(Qt.WindowType.Dialog)

        self.main_layout = QVBoxLayout()
        self.setLayout(self.main_layout)

        self.date_time_widget = DateTimeWidget(am_pm=am_pm, seconds_flag=seconds_flag, clock_size=clock_size,
                                               timestamp=timestamp)
        self.main_layout.addWidget(self.date_time_widget)

        self.button_hbox = QHBoxLayout()
        self.main_layout.addLayout(self.button_hbox)

        self.cancel_button = QPushButton('Cancel')
        self.cancel_button.setToolTip('Cancel date-time selection')
        self.cancel_button.clicked.connect(self.accept)
        self.button_hbox.addWidget(self.cancel_button)
        self.ok_button = QPushButton('OK')
        self.ok_button.setToolTip('Apply changes')
        self.ok_button.clicked.connect(self._okButton)
        self.button_hbox.addWidget(self.ok_button)

        self.exec()

    def _okButton(self):
        """Takes the selected time and closes the dialog"""
        self.timestamp = self.date_time_widget.getTime()
        self.accept()


class DateTimeEdit(QWidget):
    """
    Select date time, like in QDateTimeEdit, but with time also selectable easily

    :param popup_title: title displayed on popup
    :param am_pm: select between am and pm OR have a 24 hour clock
    :param seconds_flag: show seconds
    :param clock_size: size of ClockDial Widget
    :param timestamp: time to be displayed
    :param now_button: show now button
    :param presets: show a menu button with presets (now, an hour ago, a day ago, ...)
    """

    # text of the preset: function of the current time
    preset_times = {
        'Now': lambda now: now,
        'An hour ago': lambda now: now.addSecs(-3600),
        'A day ago': lambda now: now.addDays(-1),
        'A week ago': lambda now: now.addDays(-7),
        'A month ago': lambda now: now.addMonths(-1),
        'A year ago': lambda now: now.addYears(-1),
    }

    def __init__(
        self,
        *args,
        popup_title: str = 'Select date and time',
        am_pm: bool = False,
        seconds_flag: bool = True,
        clock_size: int | None = None,
        timestamp: datetime | None = None,
        now_button: bool = False,
        presets: bool = False,
        **kwargs
    ):
        super().__init__(*args, **kwargs)

        self.popup_title = popup_title
        self.am_pm = am_pm
        self.seconds_flag = seconds_flag
        self.clock_size = clock_size
        if timestamp is None:
            timestamp = datetime.now()
        self.now_button = now_button

        self.main_layout = QHBoxLayout()
        self.setLayout(self.main_layout)

        self.date_time_edit = QDateTimeEdit()
        self.display_format = 'dd.MM.yyyy HH:mm'
        if self.seconds_flag:
            self.display_format += ':ss'
        self.date_time_edit.setDisplayFormat(self.display_format)
        self.date_time_edit.setDateTime(timestamp)
        self.main_layout.addWidget(self.date_time_edit, stretch=1)

        self.calendar_button = IconButton()
        self.calendar_button.setIcon(getIcon('calendar.svg'))
        self.calendar_button.setToolTip('Select Date and Time')
        self.calendar_button.clicked.connect(self._selectionPopup)
        self.main_layout.addWidget(self.calendar_button, stretch=0)

        if self.now_button:
            self.now_button = QPushButton('now')
            self.now_button.setToolTip('Select Date and Time as now')
            self.now_button.clicked.connect(lambda: self.setTime(None))
            self.main_layout.addWidget(self.now_button, stretch=0)

        self.presets_button: QToolButton | None = None
        if presets:
            self.presets_button = QToolButton()
            self.presets_button.setArrowType(Qt.ArrowType.DownArrow)
            self.presets_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
            self.presets_button.setStyleSheet('QToolButton::menu-indicator { image: none; }')
            self.presets_button.setToolTip('Presets: now, an hour ago, a day ago, a week ago, a month ago, a year ago')
            self.presets_button.setCursor(Qt.CursorShape.PointingHandCursor)
            self.presets_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
            menu = QMenu(self.presets_button)
            for text in self.preset_times:
                menu.addAction(text, lambda text=text: self.setPreset(text))
            self.presets_button.setMenu(menu)
            self.main_layout.addWidget(self.presets_button, stretch=0)

    def setPreset(self, text: str):
        """
        Sets a time relative to now

        :param text: key of <preset_times>, e.g. "A day ago"
        """

        self.date_time_edit.setDateTime(self.preset_times[text](QDateTime.currentDateTime()))

    def _selectionPopup(self):
        """Open an easier selection popup"""
        self.date_time_selection = DateTimeDialog(
            title=self.popup_title,
            am_pm=self.am_pm,
            seconds_flag=self.seconds_flag,
            clock_size=self.clock_size,
            timestamp=self.date_time_edit.dateTime().toPyDateTime()
        )
        self.date_time_edit.setDateTime(self.date_time_selection.timestamp)

    def setTime(self, timestamp: datetime | None):
        """
        Set the datetime of the widget

        :param timestamp: datetime object
        """

        if timestamp is None:
            timestamp = datetime.now()

        self.date_time_edit.setDateTime(timestamp)

    def getTime(self) -> datetime:
        """
        Get the datetime of the widget

        :returns: datetime object
        """
        return self.date_time_edit.dateTime().toPyDateTime()


class IndicatorLed(QWidget):
    """
    Indicating Led that extends the QWidget class

    :param state: initial state of indicator
    :param clickable: if indicator can be toggled via click
    :param on_color: color if indicator is on
    :param off_color: color if indicator is off
    :param size: wanted QSize
    """

    clicked = pyqtSignal()

    def __init__(
        self,
        *args,
        state: bool = False,
        clickable: bool = False,
        on_color: str = Colors.color_green,
        off_color: str = Colors.app_background,
        size: QSize | None = Styles.indicator_size,
        **kwargs
    ):
        super().__init__(*args, **kwargs)

        self.state = state
        self.clickable = clickable
        self.on_color = on_color
        self.off_color = off_color
        self.size = size

        self.pressed = False
        self.renderer = QSvgRenderer()

    def value(self) -> bool:
        """Returns its state"""

        return self.state

    def setValue(self, state: bool):
        """
        Sets its state

        :param state: new state
        """

        self.state = state
        self.update()

    def toggleValue(self):
        """Toggles state"""

        self.state = not self.state
        self.update()

    def sizeHint(self) -> QSize:
        """Returns its size hint"""

        if self.size is not None:
            return self.size
        return QSize(48, 48)

    def minimumSizeHint(self) -> QSize:
        """Returns minimum size hint"""

        return self.sizeHint()

    def paintEvent(self, event: QPaintEvent):
        """Paints widget"""

        option = QStyleOption()
        option.initFrom(self)

        h = option.rect.height()
        w = option.rect.width()
        size = min(w, h)
        x = abs(size - w) / 2.0
        y = abs(size - h) / 2.0
        bounds = QRectF(x, y, size, size)

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        color = self.on_color
        if not self.state:
            color = self.off_color

        svg = Forms.svgIndicatorLed(color)

        self.renderer.load(QByteArray(svg.encode('utf8')))
        self.renderer.render(painter, bounds)

    def mousePressEvent(self, event: QMouseEvent):
        """When mouse is pressed"""

        self.pressed = True
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent):
        """When mouse is released"""

        if self.pressed:
            self.pressed = False
            if self.clickable:
                self.toggleValue()
            self.clicked.emit()
        super().mouseReleaseEvent(event)


class IconButton(QPushButton):
    """
    Square button with only an icon, which is drawn exactly in the center
    (the Windows 11 style draws the icon at a fixed distance from the left edge)
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, self.sizePolicy().verticalPolicy())

    def sizeHint(self) -> QSize:
        """Square button with the height the style wants"""

        height = super().sizeHint().height()
        return QSize(height, height)

    def paintEvent(self, event: QPaintEvent):
        """Paints the button without its icon and then the icon in the center"""

        option = QStyleOptionButton()
        self.initStyleOption(option)
        option.icon = QIcon()

        painter = QStylePainter(self)
        painter.drawControl(QStyle.ControlElement.CE_PushButton, option)

        # even free space in device pixels, otherwise one side is a pixel wider (e.g. 150 % scale)
        ratio = self.devicePixelRatioF()
        width = ceil(self.width() * ratio)
        height = ceil(self.height() * ratio)
        size = round(self.iconSize().height() * ratio)
        size += (height - size) % 2

        mode = QIcon.Mode.Normal if self.isEnabled() else QIcon.Mode.Disabled
        state = QIcon.State.On if self.isChecked() else QIcon.State.Off
        pixmap = self.icon().pixmap(QSize(size, size), 1, mode, state)
        x = (width - pixmap.width()) // 2
        y = (height - pixmap.height()) // 2
        pixmap.setDevicePixelRatio(ratio)
        painter.drawPixmap(QPointF(x / ratio, y / ratio), pixmap)


class ConnectButton(IconButton):
    """Icon button to connect (plug) or disconnect (unplug) a device"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setConnected(False)

    def setConnected(self, connected: bool):
        """
        Shows what the button does

        :param connected: device is connected
        """

        self.setIcon(getIcon('unplug.svg' if connected else 'plug.svg'))


class LedButton(IndicatorLed):
    """
    Indicator led with a ring that is also an on/off button. <clicked> asks for the change,
    <setValue> shows the state (normally the state read back from the device)
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setFixedSize(22, 22)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.highlighted = False

    def setHighlighted(self, highlighted: bool):
        """Highlights the ring, e.g. if the mouse is over its label"""

        self.highlighted = highlighted
        self.update()

    def paintEvent(self, event: QPaintEvent):
        """Paints the led and its ring"""

        super().paintEvent(event)

        size = min(self.width(), self.height()) - 2
        ring = QRectF((self.width() - size) / 2, (self.height() - size) / 2, size, size)
        color = self.palette().color(self.foregroundRole())
        color.setAlphaF(1 if self.underMouse() or self.highlighted else 0.4)

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(QPen(color, 1.5))
        painter.drawEllipse(ring)

    def mouseReleaseEvent(self, event: QMouseEvent):
        """Only a click with the left button that ends on the led counts"""

        if event.button() != Qt.MouseButton.LeftButton or not self.rect().contains(event.position().toPoint()):
            self.pressed = False
        super().mouseReleaseEvent(event)


class IndicatorLedButton(QWidget):
    """
    On/off switch: <LedButton> with a label to the right. A click on the led or the label toggles the state and
    emits <clicked>

    :param label: label for the indicator
    :param initial_state: initial state (default: False)
    """

    clicked = pyqtSignal()

    def __init__(
        self,
        label: str,
        *args,
        initial_state: bool = False,
        **kwargs
    ):
        super().__init__(*args, **kwargs)

        self.hbox_layout = QHBoxLayout()
        self.hbox_layout.setAlignment(Qt.AlignmentFlag.AlignLeft)
        self.setLayout(self.hbox_layout)

        # clicks are handled here, so the label is clickable too
        self.indicator_led = LedButton(**kwargs, state=initial_state)
        self.hbox_layout.addWidget(self.indicator_led)

        self.label = QLabel(label)
        self.hbox_layout.addWidget(self.label)

        self.pressed = False
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)

    def value(self) -> bool:
        """Returns its state"""
        return self.indicator_led.value()

    def enterEvent(self, event: QEnterEvent):
        """Highlights the ring while the mouse is over the widget"""

        self.indicator_led.setHighlighted(True)
        super().enterEvent(event)

    def leaveEvent(self, event: QEvent):
        """Removes the highlight of the ring"""

        self.indicator_led.setHighlighted(False)
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent):
        """Press with the left button on the led or the label"""

        if event.button() == Qt.MouseButton.LeftButton:
            self.pressed = True
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent):
        """A click with the left button that ends on the widget toggles the state"""

        if event.button() == Qt.MouseButton.LeftButton and self.pressed:
            self.pressed = False
            if self.rect().contains(event.position().toPoint()):
                self.indicator_led.toggleValue()
                self.clicked.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)


class PressureWidget(QWidget):
    """
    Widget that extends the QWidget to display the pressure

    :param input_range: input range as tuple of (maximum, minimum)
    :param stack_size: size of the stack with the digit
    """

    def __init__(
        self,
        input_range: tuple[float, float] = (1E3, 5E-10),
        stack_size: QSize = QSize(100, 100),
        **kwargs
    ):
        super().__init__(**kwargs)

        self.input_range = input_range
        self.input_range_exponents = [int(log10(ir)) for ir in input_range]

        self.main_layout = QVBoxLayout()
        self.main_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.setLayout(self.main_layout)

        self.stack_widget = StackWidget(
            size=stack_size,
            color_top=Colors.color_green,
            color_bottom=Colors.color_red,
            color_grayed=Colors.app_background_event
        )
        self.main_layout.addWidget(self.stack_widget, alignment=Qt.AlignmentFlag.AlignHCenter)

        self.pressure = 0
        self.pressure_label = QLabel('', self)
        self.main_layout.addWidget(self.pressure_label, alignment=Qt.AlignmentFlag.AlignHCenter)

        # optional small graph of the last minute
        self.history: PressureSparkline | None = None

        self.setPressure(self.pressure)

    def setInputRange(self, input_range: tuple[float, float]):
        """
        Sets the input range

        :param input_range: input range as tuple of (maximum, minimum)
        """

        self.input_range = input_range
        self.input_range_exponents = [int(log10(ir)) for ir in input_range]
        self.setPressure(self.pressure, record=False)

    def setPressure(self, pressure: float, record: bool = True):
        """
        Sets the pressure

        :param pressure: pressure in mbar
        :param record: add it to the history graph (if there is one)
        """

        self.pressure = pressure
        if record and self.history is not None:
            self.history.addValue(pressure)
        percentage = 1
        label_text = 'No pressure'
        stack_widget_value = abs(self.input_range_exponents[0]) + 1

        self.stack_widget.enableDigit(bool(pressure))
        if pressure:
            pressure_string_split = f'{self.pressure:.4E}'.split('E')
            exponent = int(pressure_string_split[1])
            label_text = f'{pressure_string_split[0]} x 10<sup>{exponent}</sup> mbar'

            exponent_low, exponent_high = self.input_range_exponents
            percentage = 1 - (log10(pressure) - exponent_low) / (exponent_high - exponent_low)
            percentage = max(percentage, 0)
            percentage = min(percentage, 1)

            # the digit is the magnitude of the exponent, positive exponents (>= 10 mbar) in red
            stack_widget_value = abs(exponent)
            digit_color = Colors.color_red if exponent > 0 else None
            if pressure >= self.input_range[0]:
                stack_widget_value = 'OR'
            elif pressure <= self.input_range[1]:
                stack_widget_value = 'UR'
        else:
            digit_color = None

        self.pressure_label.setText(label_text)
        self.stack_widget.changePercentage(percentage)
        self.stack_widget.setDigitColor(digit_color)
        self.stack_widget.setValue(stack_widget_value)


class PressureSparkline(QWidget):
    """
    Small logarithmic graph of the pressure of the last minute without axes and labels.
    The line is orange while the pressure rises and green while it falls (DefaultParams.pressure_trend_...),
    missing readings are gaps. A click emits <clicked>.

    :param window: shown time span in s
    :param parent: parent widget
    """

    # smallest shown range in decades, so noise does not look like a big change
    min_decades = 0.2
    min_trend_values = 5
    click_hint = '\nClick: History tab with this gauge (last hour)'

    clicked = pyqtSignal()

    # one timer repaints all graphs, so the time axis moves on without new readings
    _instances: WeakSet = WeakSet()
    _timer: QTimer | None = None

    def __init__(
        self,
        window: float = 60.,
        parent: QWidget | None = None
    ):
        super().__init__(parent)

        self.window = window
        self.values: deque[tuple[float, float]] = deque()

        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(24)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(f'Pressure of the last minute (logarithmic, no readings yet){self.click_hint}')

        PressureSparkline._instances.add(self)
        if PressureSparkline._timer is None:
            PressureSparkline._timer = QTimer()
            PressureSparkline._timer.setInterval(1000)
            PressureSparkline._timer.timeout.connect(PressureSparkline.repaintAll)
            PressureSparkline._timer.start()

    @staticmethod
    def repaintAll():
        """Repaints all visible graphs (graphs of deleted gauges are removed)"""

        for sparkline in list(PressureSparkline._instances):
            try:
                if sparkline.isVisible():
                    sparkline.update()
            except RuntimeError:
                # the widget was deleted (deleteLater), but Python still has a reference to it
                PressureSparkline._instances.discard(sparkline)

    def sizeHint(self) -> QSize:
        """Small size hint, so the graph does not make its layout wider"""
        return QSize(40, max(self.minimumHeight(), 16))

    def minimumSizeHint(self) -> QSize:
        """Returns minimum size hint"""
        return QSize(24, max(self.minimumHeight(), 8))

    @staticmethod
    def _valid(pressure: float | None) -> float:
        """Returns the pressure or nan if it is no reading"""

        try:
            pressure = float(pressure)
        except (TypeError, ValueError):
            return float('nan')
        return pressure if isfinite(pressure) and pressure > 0 else float('nan')

    def addValue(self, pressure: float | None, timestamp: float | None = None):
        """
        Adds a reading

        :param pressure: pressure in mbar, 0/None/nan is a gap
        :param timestamp: unix time, now if None
        """

        self.values.append((time() if timestamp is None else timestamp, self._valid(pressure)))
        self._prune()
        self._updateToolTip()
        self.update()

    def addValues(self, values: list[tuple[float, float | None]]):
        """
        Adds older readings (e.g. from the database), sorted in by time

        :param values: list of (unix time, pressure in mbar)
        """

        merged = list(self.values) + [(float(timestamp), self._valid(pressure)) for timestamp, pressure in values]
        self.values = deque(sorted(merged, key=lambda value: value[0]))
        self._prune()
        self._updateToolTip()
        self.update()

    def _prune(self):
        """Removes readings older than the window"""

        oldest = time() - self.window - 5
        while self.values and self.values[0][0] < oldest:
            self.values.popleft()

    def visibleValues(self) -> list[tuple[float, float]]:
        """Returns the readings of the window (with gaps as nan)"""

        start = time() - self.window
        return [(timestamp, pressure) for timestamp, pressure in self.values if timestamp >= start]

    def trend(self) -> float | None:
        """
        Change of the pressure in % per minute from a straight line through log10(pressure) of the shown readings

        :return: trend or None if there are too few readings
        """

        values = [(timestamp, log10(pressure)) for timestamp, pressure in self.visibleValues() if pressure == pressure]
        if len(values) < self.min_trend_values:
            return None

        times = np.array([value[0] for value in values])
        logs = np.array([value[1] for value in values])
        if times[-1] - times[0] < self.window / 4:
            return None

        slope = np.polyfit(times - times[0], logs, 1)[0]
        return (10 ** (slope * 60) - 1) * 100

    @staticmethod
    def trendState(trend: float | None) -> str:
        """
        Returns 'rising', 'falling' or ''

        :param trend: trend in % per minute
        """

        if not DefaultParams.pressure_trend_color or trend is None:
            return ''
        if trend > DefaultParams.pressure_trend_rise:
            return 'rising'
        if trend < -DefaultParams.pressure_trend_fall:
            return 'falling'
        return ''

    def _updateToolTip(self):
        """Shows minimum, maximum, last reading and trend in the tooltip"""

        pressures = [pressure for _, pressure in self.visibleValues() if pressure == pressure]
        if not pressures:
            self.setToolTip(f'Pressure of the last minute (logarithmic, no readings){self.click_hint}')
            return

        trend = self.trend()
        trend_text = ''
        if trend is not None:
            trend_text = f', trend {trend:+.1f} %/min'
            if state := self.trendState(trend):
                trend_text += f' ({state})'

        self.setToolTip(
            f'Pressure of the last minute (logarithmic): min {min(pressures):.2E} mbar, max {max(pressures):.2E} mbar, last {pressures[-1]:.2E} mbar{trend_text}{self.click_hint}'
        )

    def mouseReleaseEvent(self, event: QMouseEvent):
        """A click with the left button emits <clicked>"""

        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(event)

    def paintEvent(self, event: QPaintEvent):
        """Paints frame, line and the latest reading as dot"""

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)

        frame = QColor(self.palette().color(QPalette.ColorRole.WindowText))
        frame.setAlpha(40)
        painter.setPen(QPen(frame, 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(rect, 2, 2)

        now = time()
        values = self.visibleValues()
        logs = [log10(pressure) for _, pressure in values if pressure == pressure]
        if not logs:
            painter.end()
            return

        low, high = min(logs), max(logs)
        if high - low < self.min_decades:
            middle = (high + low) / 2
            low, high = middle - self.min_decades / 2, middle + self.min_decades / 2
        area = rect.adjusted(3, 3, -3, -3)

        def point(timestamp: float, pressure: float) -> QPointF:
            """Position of a reading in the graph"""

            x = area.left() + (timestamp - (now - self.window)) / self.window * area.width()
            y = area.bottom() - (log10(pressure) - low) / (high - low) * area.height()
            return QPointF(x, y)

        state = self.trendState(self.trend())
        if state == 'rising':
            line = QColor(Colors.color_orange)
        elif state == 'falling':
            line = QColor(Colors.color_green)
        else:
            line = QColor(Colors.color_blue_light)

        painter.setPen(QPen(line, 1.5))
        path = QPainterPath()
        drawing = False
        last = None
        for timestamp, pressure in values:
            if pressure != pressure:
                drawing = False
                continue
            last = point(timestamp, pressure)
            if drawing:
                path.lineTo(last)
            else:
                path.moveTo(last)
                drawing = True
        painter.drawPath(path)

        # latest reading as dot, also visible if there is only one reading
        if last is not None:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(line))
            painter.drawEllipse(last, 2, 2)
        painter.end()


class ConnectionStatusLabel(QLabel):
    """
    Status text of a connection row, only shown if it says more than the LED (e.g. "Connecting...", "No driver").
    text() still returns the last status

    :param text: initial status
    """

    hidden_texts = ('Connected', 'Not connected', '')

    def __init__(
        self,
        text: str = 'Not connected',
        *args,
        **kwargs
    ):
        super().__init__(text, *args, **kwargs)
        self.setText(text)

    def setText(self, text: str):
        """Sets the status, hidden for "Connected" and "Not connected\""""

        super().setText(text)
        self.setVisible(text not in self.hidden_texts)


class ReadingAgeLabel(QLabel):
    """
    Age of the last reading of a device, orange if older than <warn_time>, red if older than <error_time>

    :param warn_time: age in seconds from which the label is shown in orange
    :param error_time: age in seconds from which the label is shown in red
    """

    def __init__(
        self,
        *args,
        warn_time: float = 3,
        error_time: float = 10,
        **kwargs
    ):
        super().__init__(*args, **kwargs)

        self.warn_time = warn_time
        self.error_time = error_time
        self.setToolTip('Time since the last successful reading of the device (watchdog, orange/red if too old)')
        self.setAge(None, connected=False)

    def setAge(self, age: float | None, connected: bool = True):
        """
        Sets the age of the last reading

        :param age: age in seconds (None if there was no reading yet)
        :param connected: if the device is connected (if not, nothing is shown)
        """

        if not connected:
            self.setText('')
            self.setStyleSheet('')
            return

        if age is None:
            self.setText('no data')
            color = Colors.color_orange
        else:
            self.setText(f'{age:.1f} s' if age < 100 else f'{age:.0f} s')
            color = ''
            if age >= self.error_time:
                color = Colors.color_red
            elif age >= self.warn_time:
                color = Colors.color_orange

        self.setStyleSheet(f'color: {color};' if color else '')


class ConnectionRow:
    """
    Widgets of the connection row of a device panel, in this order: label, led, port list and its refresh button (only
    with <refresh>), connect button, settings button (only with <settings>), status and age of the last reading.
    Added to a grid with <InsertingGridLayout.addWidgets(*row.widgets())>, so other rows can use the same columns

    :param device: device in the tooltip of the led, e.g. 'the laser'
    :param connect: called when the connect button is pressed
    :param refresh: fills the port list again (None: no port list and no refresh button)
    :param settings: opens the connection settings (None: no settings button)
    :param label: text of the label
    """

    def __init__(
        self,
        device: str,
        connect: Callable[[], None],
        refresh: Callable[[], None] | None = None,
        settings: Callable[[], None] | None = None,
        label: str = 'Connection'
    ):
        self.has_ports = refresh is not None
        self.has_settings = settings is not None
        self.device = device
        # a port chosen by the user stays selected when the list is filled again (otherwise the USB adapter is selected)
        self.port_chosen = False

        self.label = QLabel(label)
        self.indicator = IndicatorLed(off_color=Colors.color_red)
        self.indicator.setToolTip(f'Green if {device} is connected')

        # always created (no None checks in the panels), only added to the grid with <refresh>
        self.combobox = ComboBox()
        self.combobox.setToolTip('Port of the device (refresh the list with the button on the right)')
        self.combobox.activated.connect(self.portChosen)
        self.button_refresh = IconButton()
        self.button_refresh.setToolTip('Refresh connections list')
        self.button_refresh.setIcon(getIcon('refresh.svg'))
        if refresh is not None:
            self.button_refresh.pressed.connect(refresh)

        self.button = ConnectButton()
        self.button.setToolTip('Connect to / disconnect from the selected port' if self.has_ports else f'Connect to / disconnect from {device}')
        self.button.pressed.connect(connect)

        self.button_settings = IconButton()
        self.button_settings.setIcon(getIcon('preferences.svg'))
        self.button_settings.setToolTip('Connection settings')
        if settings is not None:
            self.button_settings.pressed.connect(settings)

        self.status = ConnectionStatusLabel('Not connected')
        self.reading_age = ReadingAgeLabel()

    def portChosen(self, *args: object):
        """The user chose a port in the list"""
        self.port_chosen = True

    def fillComports(self, adapter: USBAdapter | None = None):
        """
        Fills the port list with the comports. The USB adapter of the device is marked in the tooltip and selected,
        unless the user chose another port

        :param adapter: USB adapter of the device (None: unknown)
        """

        current = self.combobox.getValue(text=True) if self.combobox.count() else ''
        comports = getComports(not_available_entry=True)
        adapter_port = adapter.comport() if adapter is not None else ''
        entries = [port for port, _, _ in comports]
        tooltips = [
            f'{port}: {description} [{hardware_id}]' + (f'\nUSB adapter of {self.device} ({adapter.text()})' if adapter_port and port == adapter_port else '')
            for port, description, hardware_id in comports
        ]
        self.combobox.reinitialize(entries=entries, tooltips=tooltips)
        selected = current if self.port_chosen and current in entries else adapter_port or current
        if selected in entries:
            self.combobox.setCurrentIndex(entries.index(selected))

    def checkPort(self, adapter: USBAdapter | None, comport: str, messagebox: bool) -> bool:
        """
        Checks that the comport is the USB adapter of the device before it is opened (no commands to another device),
        shows why not in the status (and a message box)

        :param adapter: USB adapter of the device (None: not checked)
        :param comport: comport to connect to
        :param messagebox: show a message box if it is the wrong port
        :returns: True if the port may be opened
        """

        if adapter is None:
            return True
        reason = adapter.wrongPort(comport)
        if not reason:
            return True
        # an automatic reconnect tries it every few seconds: only logged once as a warning
        if messagebox or self.status.text() != 'Wrong port':
            GlobalConf.logger.warning(f'Not connected to {self.device}: {reason}')
        self.status.setText('Wrong port')
        self.status.setToolTip(reason)
        if messagebox:
            # Utility.Dialogs imports this module
            from Utility.Dialogs import showMessageBox
            showMessageBox(None, QMessageBox.Icon.Critical, 'Wrong port!', f'Not connected to {self.device}: {reason}')
        return False

    def widgets(self) -> list[QWidget]:
        """Returns the widgets of the row in their order"""

        widgets: list[QWidget] = [self.label, self.indicator]
        if self.has_ports:
            widgets.append(self.combobox)
        widgets.append(self.button)
        if self.has_ports:
            widgets.append(self.button_refresh)
        if self.has_settings:
            widgets.append(self.button_settings)
        widgets += [self.status, self.reading_age]
        return widgets

    def isConnected(self) -> bool:
        """True if the led shows a connection"""
        return self.indicator.value()

    def setConnected(self, connected: bool, status: str | None = None):
        """
        Shows the state of the connection: led, connect button and status. The port list and the settings can only be
        changed while the device is not connected

        :param connected: device is connected
        :param status: status text (None: "Connected" / "Not connected", which are not shown)
        """

        self.indicator.setValue(connected)
        self.button.setConnected(connected)
        if status is None:
            status = 'Connected' if connected else 'Not connected'
        self.status.setText(status)
        self.status.setToolTip('')
        self.combobox.setEnabled(not connected)
        self.button_refresh.setEnabled(not connected)
        self.button_settings.setEnabled(not connected)


class StackWidget(QLCDNumber):
    """
    Graphical widget that extends the QLCDNumber to display a LCD-styled number inside a colored stack.
    The color of the spack can be set in relation with how "good" the number is

    :param layers: number of layers
    :param antialiased: antialiasing enabled
    :param size: size of widget
    :param border_radius: radius of borders
    :param spacing: spacing between the layers
    :param color_top: top color
    :param color_bottom: bottom color
    :param color_grayed: grayed out color
    :param percentage_grey: greyed out percentage
    :param enable_digits: display digit
    """

    def __init__(
        self,
        *args,
        layers: int = 8,
        antialiased: bool = True,
        size: QSize = QSize(100, 100),
        border_radius: float = 5,
        spacing: float = 1,
        color_top: QColor | Qt.GlobalColor | str = Colors.color_green,
        color_bottom: QColor | Qt.GlobalColor | str = Colors.color_red,
        color_grayed: QColor | Qt.GlobalColor | str = Colors.app_background_event,
        percentage_grey: float = 0,
        enable_digits: bool = True,
        **kwargs
    ):
        super().__init__(*args, **kwargs)

        self.layers = layers
        self.antialiased = antialiased
        self.size = size
        self.border_radius = border_radius
        self.spacing = spacing
        self.color_top = QColor(color_top)
        self.color_bottom = QColor(color_bottom)
        self.color_grayed = QColor(color_grayed)
        self.enable_digits = enable_digits

        self.layer_height = (self.size.height() - (self.layers - 1) * self.spacing) / self.layers
        self.percentage_grey = 0
        self.percentage_offset = 0.001
        self.color_middle = self.color_top
        self.changePercentage(percentage_grey)

        self.setAutoFillBackground(True)
        self.default_palette = QPalette(self.palette())
        self.digit_color: QColor | None = None

    def sizeHint(self) -> QSize:
        """Returns the optimal size of the widget"""

        return self.size

    def minimumSizeHint(self) -> QSize:
        """Returns the minimum size of the widget"""

        return self.size

    def setValue(self, value: int | str):
        """
        Sets its own value

        :param value: value to be displayed
        """

        self.setDigitCount(len(str(value)))
        self.display(value)

    def setDigitColor(self, color: QColor | Qt.GlobalColor | str | None = None):
        """
        Sets the color of the digits

        :param color: color of the digits (None: default color of the application)
        """

        color = QColor(color) if color is not None else None
        if color == self.digit_color:
            return
        self.digit_color = color
        palette = QPalette(self.default_palette)
        if color is not None:
            for role in (QPalette.ColorRole.WindowText, QPalette.ColorRole.Light, QPalette.ColorRole.Dark):
                palette.setColor(role, color)
        self.setPalette(palette)
        self.update()

    def enableDigit(self, enable_digits: bool):
        """
        Enables digits to be displayed

        :param enable_digits: if digits should be displayed
        """

        self.enable_digits = enable_digits

    def changePercentage(self, percentage_grey: float):
        """
        Changes the greyed out percentage level

        :param percentage_grey: greyed out percentage
        """

        self.color_middle = linearInterpolateColor(self.color_top, self.color_bottom, percentage_grey)
        self.percentage_grey = percentage_grey

    def paintEvent(self, event: QPaintEvent):
        """
        Called when Widget is drawn

        :param event: draw event
        """

        painter = QPainter(self)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, self.antialiased)

        gradient = QLinearGradient(0, 0, 0, self.size.height())
        gradient.setColorAt(0, self.color_grayed)
        gradient.setColorAt(self.percentage_grey - self.percentage_offset, self.color_grayed)
        gradient.setColorAt(self.percentage_grey, self.color_middle)
        gradient.setColorAt(1, self.color_bottom)

        brush = QBrush(gradient)
        painter.setBrush(brush)

        for i in range(self.layers):
            path = QPainterPath()
            path.addRoundedRect(
                QRectF(0, i * (self.layer_height + self.spacing), self.size.width(), self.layer_height),
                self.border_radius,
                self.border_radius
            )
            painter.drawPath(path)

        if self.enable_digits:
            super().paintEvent(event)


class DisplayLabel(QLabel):
    """
    Extends the QLabel to display a value, colored by how far it is away from the target value

    :param value: current value
    :param target_value: target value
    :param target_value_sign: if sign of target_value matters
    :param deviation: deviation value
    :param deviation_percent: deviation in percentage
    :param unit: unit to be displayed
    :param decimals: decimals to be shown
    :param enable_prefix: enable prefixing
    :param alignment_flag: alignment flag
    :param antialiased: antialiasing enabled
    :param color_good: top color
    :param color_bad: bottom color
    :param color_grayed: grayed out color
    :param tooltip: set target value as tooltip
    """

    def __init__(
        self,
        *args,
        value: float | None = 0,
        target_value: float = 1,
        target_value_sign: bool = False,
        deviation: float = 1,
        deviation_percent: bool = False,
        unit: str = '',
        decimals: int = 2,
        enable_prefix: bool = False,
        alignment_flag: Qt.AlignmentFlag = Qt.AlignmentFlag.AlignRight,
        antialiased: bool = True,
        color_good: QColor | Qt.GlobalColor | str = Colors.color_green,
        color_bad: QColor | Qt.GlobalColor | str = Colors.color_red,
        color_grayed: QColor | Qt.GlobalColor | str = Colors.app_background_event,
        tooltip: bool = True,
        **kwargs
    ):
        super().__init__(*args, **kwargs)

        self.value = value
        self.target_value = target_value
        self.target_value_sign = target_value_sign
        self.deviation = deviation
        self.deviation_percent = deviation_percent
        self.unit = unit
        self.decimals = decimals
        self.enable_prefix = enable_prefix
        self.antialiased = antialiased
        self.color_good = QColor(color_good)
        self.color_bad = QColor(color_bad)
        self.color_grayed = QColor(color_grayed)
        self.tooltip = tooltip
        self.description = ''

        self.setAlignment(alignment_flag)
        self.setContentsMargins(5, 5, 5, 5)
        self._writeOwnText()

    def setToolTip(self, text: str):
        """
        Sets a description that is shown in the tooltip (the target value is appended if enabled)

        :param text: description
        """

        self.description = text
        self._writeOwnText()

    def _writeOwnText(self):
        """Writes its own text"""

        text = 'xxx'
        value = self.value
        addon = self.unit

        if addon.lower() == 'min' and not self.enable_prefix:
            text = f'{int(value)}:{int(value * 60) % 60:02d}'

        elif addon.lower() == 'h' and not self.enable_prefix:
            text = f'{int(value)}:{int(value * 60) % 60:02d}:{int(value * 3600) % 60:02d}'

        else:
            if value is not None and (isinstance(value, float) or isinstance(value, int)):
                if self.enable_prefix:
                    value, prefix = getPrefix(value)
                    addon = prefix + addon
                text = f'{value:.{self.decimals}f}'
            if addon:
                text += ' ' + addon

        self.setText(text)

        if self.tooltip:
            tooltip = 'No tooltip available'
            target_value = self.target_value
            addon = self.unit

            if addon.lower() == 'min' and not self.enable_prefix:
                tooltip = f'{int(value)}:{round((value * 60) % 60)}'

            elif addon.lower() == 'h' and not self.enable_prefix:
                tooltip = f'{int(value)}:{int((value * 60) % 60)}:{round((value * 3600) % 60)}'

            else:
                if target_value is not None and (isinstance(target_value, float) or isinstance(target_value, int)):
                    if self.enable_prefix:
                        target_value, prefix = getPrefix(target_value)
                        addon = prefix + addon
                    tooltip = f'{target_value:.{self.decimals}f}'
                if addon:
                    tooltip += ' ' + addon

            tooltip = f'Target value: {tooltip}'
            if self.description:
                tooltip = f'{self.description}\n{tooltip}'
            super().setToolTip(tooltip)

        elif self.description:
            super().setToolTip(self.description)

        # setText only repaints the text area, the colored margins would keep the old color
        self.update()

    def setValue(self, value: float):
        """
        Set a new value

        :param value: new value
        """

        if not isinstance(value, float) and not isinstance(value, int):
            GlobalConf.logger.warning(f'Error during setValue() in DisplayLabel. Argument must be of type <float> or <int>, got "{type(value)}"')
            return

        self.value = value
        self._writeOwnText()

    def setTargetValue(self, target_value: float):
        """
        Set a new target value

        :param target_value: new target value
        """

        self.target_value = target_value
        self._writeOwnText()

    def setTargetValueSign(self, target_value_sign: bool):
        """
        Set a new target value

        :param target_value_sign: if target_value sign matters
        """

        self.target_value_sign = target_value_sign
        self._writeOwnText()

    def setDeviation(self, deviation: float):
        """
        Set a new deviation

        :param deviation: new deviation
        """

        self.deviation = deviation
        self._writeOwnText()

    def setUnit(self, unit: str, enable_prefix: bool | None = None):
        """
        Set a new deviation

        :param unit: unit to be displayed
        :param enable_prefix: enable prefixing
        """

        self.unit = unit
        if isinstance(enable_prefix, bool):
            self.enable_prefix = enable_prefix
        self._writeOwnText()

    def paintEvent(self, event: QPaintEvent):
        """
        Called when Widget is drawn

        :param event: draw event
        """

        painter = QPainter(self)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, self.antialiased)

        brush = QBrush(self.color_grayed)
        if self.value is not None:
            if self.target_value_sign:
                difference = self.value - self.target_value
            else:
                difference = abs(self.value) - abs(self.target_value)
            percentage = 0
            deviation = self.deviation
            if self.deviation_percent:
                deviation = deviation * abs(self.value)
            if deviation != 0:
                percentage = min(abs(difference) / deviation, 1)
            new_color = linearInterpolateColor(self.color_good, self.color_bad, percentage)
            new_color.setAlpha(90)
            brush.setColor(new_color)
        painter.setBrush(brush)

        painter.drawRect(QRectF(0, 0, self.width(), self.height()))

        super().paintEvent(event)


class FitTextLabel(QLabel):
    """
    Label whose font size fills the width of the label. The size is chosen for a reference text (the widest expected
    text), so it does not jump with every new value.

    :param reference_text: widest expected text
    :param maximum_point_size: largest font size in pt
    :param minimum_point_size: smallest font size in pt
    """

    def __init__(
        self,
        reference_text: str,
        maximum_point_size: float = 200,
        minimum_point_size: float = 8,
        *args,
        **kwargs
    ):
        super().__init__(*args, **kwargs)
        self.reference_text = reference_text
        self.maximum_point_size = maximum_point_size
        self.minimum_point_size = minimum_point_size
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(50)
        self.fitFont()

    def setReferenceText(self, reference_text: str):
        """Sets the widest expected text and fits the font"""
        self.reference_text = reference_text
        self.fitFont()

    def fitFont(self):
        """Font size so that the reference text fills the width of the label"""

        font = self.font()
        font.setPointSizeF(100)
        width = QFontMetrics(font).horizontalAdvance(self.reference_text)
        margins = self.contentsMargins()
        available = self.width() - margins.left() - margins.right() - 4
        if width <= 0 or available <= 0:
            return
        point_size = min(max(100 * available / width, self.minimum_point_size), self.maximum_point_size)
        if abs(font.pointSizeF() - point_size) < 0.1 and abs(self.font().pointSizeF() - point_size) < 0.1:
            return
        font.setPointSizeF(point_size)
        self.setFont(font)
        self.setMinimumHeight(QFontMetrics(font).height())

    def resizeEvent(self, event: QResizeEvent):
        """Fits the font to the new width"""
        super().resizeEvent(event)
        self.fitFont()


class CollapsibleGroupBox(QGroupBox):
    """
    Group box whose content can be collapsed and expanded with the arrow button of its title

    :param title: title of the group box
    :param expanded: True if the content is shown at the start
    """

    def __init__(self, title: str, expanded: bool = True, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.vbox = QVBoxLayout()
        self.vbox.setContentsMargins(4, 2, 4, 4)
        self.setLayout(self.vbox)

        self.button_toggle = QToolButton()
        self.button_toggle.setText(title)
        self.button_toggle.setCheckable(True)
        self.button_toggle.setAutoRaise(True)
        self.button_toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.button_toggle.setToolTip(f'Show / hide {title}')
        self.button_toggle.toggled.connect(self.setExpanded)
        self.vbox.addWidget(self.button_toggle)

        self.content = QWidget()
        self.vbox.addWidget(self.content)

        self.button_toggle.setChecked(expanded)
        self.setExpanded(expanded)

    def setContentLayout(self, layout: QLayout):
        """Sets the layout of the collapsible content"""
        self.content.setLayout(layout)

    def isExpanded(self) -> bool:
        """True if the content is shown"""
        return self.button_toggle.isChecked()

    def setExpanded(self, expanded: bool):
        """Shows (True) or hides (False) the content"""

        self.button_toggle.blockSignals(True)
        self.button_toggle.setChecked(expanded)
        self.button_toggle.blockSignals(False)
        self.button_toggle.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)
        self.content.setVisible(expanded)


class PolarityButton(QWidget):
    """
    Combination of two Buttons for controlling positive and negative polarity

    :param color_positive: positive enabled color
    :param color_negative: negative enabled color
    :param color_grayed: grayed out color
    :param connected_buttons: buttons are connected to color change
    """

    pressed = pyqtSignal(bool)

    def __init__(
        self,
        *args,
        color_positive: QColor | Qt.GlobalColor | str = Colors.color_green,
        color_negative: QColor | Qt.GlobalColor | str = Colors.color_red,
        color_grayed: QColor | Qt.GlobalColor | str = Colors.app_background_event,
        connected_buttons: bool = True,
        **kwargs
    ):
        super().__init__(*args, **kwargs)

        self.color_positive = qColorToHex(QColor(color_positive))
        self.color_negative = qColorToHex(QColor(color_negative))
        self.color_grayed = qColorToHex(QColor(color_grayed))

        self.state = None

        self.main_layout = QHBoxLayout(self)
        self.main_layout.setAlignment(Qt.AlignmentFlag.AlignLeft)
        self.main_layout.setContentsMargins(0, 0, 0, 0)
        self.main_layout.setSpacing(2)
        self.setLayout(self.main_layout)

        self.positive_button = IconButton(self)
        self.positive_button.setIcon(getIcon('positive.svg'))
        self.main_layout.addWidget(self.positive_button)

        self.negative_button = IconButton(self)
        self.negative_button.setIcon(getIcon('negative.svg'))
        self.main_layout.addWidget(self.negative_button)

        if connected_buttons:
            self.positive_button.pressed.connect(lambda: self.polarityChange(True))
            self.negative_button.pressed.connect(lambda: self.polarityChange(False))

        self.positive_button.pressed.connect(lambda: self.pressed.emit(True))
        self.negative_button.pressed.connect(lambda: self.pressed.emit(False))

        self._setButtonColors()

    def polarityChange(self, polarity: bool):
        """
        Called when the polarity has changed

        :param polarity: polarity of button (True = positive; False = negative)
        """

        self.state = polarity
        self._setButtonColors()

    def reset(self):
        """Resets both buttons"""

        self.state = None
        self._setButtonColors()

    def _setButtonColors(self):
        """Sets colors of buttons"""

        self.positive_button.setStyleSheet(f'background-color: {self.color_grayed};')
        self.negative_button.setStyleSheet(f'background-color: {self.color_grayed};')

        if self.state is True:
            self.positive_button.setStyleSheet(f'background-color: {self.color_positive};')
        elif self.state is False:
            self.negative_button.setStyleSheet(f'background-color: {self.color_negative};')


class ErrorTable(QTableWidget):
    """
    Simple table that extends the QTableWidget.

    :param default_rows: number of rows to be displayed
    """

    def __init__(
        self,
        *args,
        default_rows: int = 3,
        **kwargs
    ):
        super().__init__(*args, **kwargs)

        self.actual_row = 0
        self.default_rows = default_rows

        self.setColumnCount(3)
        self.setRowCount(self.default_rows)
        self.verticalHeader().setVisible(False)
        self.setHorizontalHeaderLabels(['#', 'Type', 'Description'])
        char_width = QFontMetrics(QFont()).boundingRect('0').width()
        self.setColumnWidth(0, char_width * 3)
        self.setColumnWidth(1, char_width * 7)
        self.horizontalHeader().setStretchLastSection(True)
        self.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)

    def insertError(self, error_code: int, error_type: str, error_description: str):
        """
        Inserts new row into the table

        :param error_code: code of error
        :param error_type: type of error
        :param error_description: description of error
        """

        if self.rowCount() <= self.actual_row:
            self.insertRow(self.actual_row)

        error_code_widget = QTableWidgetItem(str(error_code))
        error_code_widget.setToolTip(f'Error #: {error_code}')
        self.setItem(self.actual_row, 0, error_code_widget)

        error_type_widget = QTableWidgetItem(error_type)
        error_type_widget.setToolTip(f'Error type: {error_type}')
        self.setItem(self.actual_row, 1, error_type_widget)

        error_description_widget = QTableWidgetItem(error_description)
        error_description_widget.setToolTip(f'Error description: {error_description}')
        self.setItem(self.actual_row, 2, error_description_widget)

        self.actual_row += 1

    def getErrorList(self) -> list[int]:
        """Returns list of errors"""

        errors = []
        for row_id in range(self.rowCount()):
            item = self.item(row_id, 0)
            if item is not None:
                errors.append(int(item.text()))
        return errors

    def resetTable(self):
        """Resets the table"""

        self.setRowCount(0)
        self.setRowCount(self.default_rows)
        self.actual_row = 0

    def sizeHint(self) -> QSize:
        """Returns an optimal size for itself"""

        size = super().sizeHint()
        size.setHeight(self.horizontalHeader().height() + self.rowHeight(0) * 3)
        return size

    def minimumSizeHint(self) -> QSize:
        """Returns a minimum size for itself"""

        return self.sizeHint()


class DeleteWidgetList(QListWidget):
    """
    Extends the QListWidget for deletable Items

    :param placeholder: placeholder text when nothing is displayed
    """

    checkedChanged = pyqtSignal()
    itemDeleted = pyqtSignal()

    def __init__(
        self,
        *args,
        placeholder: str = 'Noting selected',
        **kwargs
    ):
        super().__init__(*args, **kwargs)

        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setSpacing(0)

        self.info_text = placeholder
        self.addInfoItem()

    def addItem(self, aitem: DeleteWidgetListItem):
        """
        Adds DeleteWidgetListItem to list

        :param aitem: DeleteWidgetListItem to be added
        """

        if self.count() == 1 and self.item(0).text() == self.info_text:
            self.takeItem(0)

        item = QListWidgetItem(self)
        item.setSizeHint(aitem.sizeHint())
        self.setItemWidget(item, aitem)
        aitem.deleted.connect(lambda ditem=item: self.deleteItem(ditem))
        aitem.checkedChanged.connect(lambda: self.checkedChanged.emit())

        if not len(self.selectedItems()):
            self.setCurrentRow(0)

    def deleteItem(self, ditem: QListWidgetItem):
        """
        Deletes Item from list

        :param ditem: item to delete
        """

        self.takeItem(self.row(ditem))

        if not self.count():
            self.addInfoItem()

        self.itemDeleted.emit()

    def clearAll(self):
        """Clears all items in this list"""

        self.clear()
        self.addInfoItem()
        self.itemDeleted.emit()

    def checkAll(self):
        """Checks all items"""

        for row in range(self.count()):
            item = self.itemWidget(self.item(row))
            if isinstance(item, DeleteWidgetListItem):
                item.setChecked(True)

    def uncheckAll(self):
        """Unchecks all items"""

        for row in range(self.count()):
            item = self.itemWidget(self.item(row))
            if isinstance(item, DeleteWidgetListItem):
                item.setChecked(False)

    def resetColors(self):
        """Resets all colors of items"""

        for row in range(self.count()):
            item = self.itemWidget(self.item(row))
            if isinstance(item, DeleteWidgetListItem):
                item.setBackgroundColor(item.default_background_color)

    def checkedRows(self) -> list[int]:
        """Returns the checked rows"""

        checked = []
        checked_time = []
        for row in range(self.count()):
            item = self.itemWidget(self.item(row))
            if isinstance(item, DeleteWidgetListItem):
                if item.checked():
                    checked.append(row)
                    checked_time.append(item.checked())

        return [check for _, check in sorted(zip(checked_time, checked))]

    def addInfoItem(self):
        """Adds info item to the list"""

        item_info = QListWidgetItem(self.info_text, self)
        item_info.setFlags(Qt.ItemFlag.NoItemFlags)
        super().addItem(item_info)

    def containedItems(self) -> list[DeleteWidgetListItem]:
        """Returns a list of contained DeleteWidgetListItem"""

        delete_widgets = []
        for row in range(self.count()):
            widget = self.itemWidget(self.item(row))
            if isinstance(widget, DeleteWidgetListItem):
                delete_widgets.append(widget)
        return delete_widgets


class DeleteWidgetListItem(QWidget):
    """
    A Widget that acts as deletable ListWidgetItem for the list DeleteWidgetList

    :param path_str: title of Widget
    :param data: dict to store data
    :param default_background_color: background color
    :param checkbox_visible: make checkbox visible
    """

    deleted = pyqtSignal()
    checkedChanged = pyqtSignal()

    def __init__(
        self,
        path_str: str,
        *args,
        data: dict | None = None,
        default_background_color: str = '#ffffff',
        checkbox_visible: bool = False,
        **kwargs
    ):
        super().__init__(*args, **kwargs)

        self.path = path_str
        if data is None:
            data = dict()
        self.data = data
        self.checkbox_time = 0
        self.default_background_color = default_background_color

        self.setToolTip(self.path)

        self.main_layout = QHBoxLayout(self)
        self.main_layout.setAlignment(Qt.AlignmentFlag.AlignLeft)
        self.main_layout.setContentsMargins(0, 0, 0, 0)
        self.setLayout(self.main_layout)

        self.delete_button = IconButton(self)
        self.delete_button.setIcon(getIcon('delete.svg'))
        self.delete_button.setIconSize(QSize(10, 10))
        self.delete_button.setContentsMargins(0, 0, 0, 0)
        self.delete_button.clicked.connect(lambda: self.deleted.emit())
        self.main_layout.addWidget(self.delete_button, alignment=Qt.AlignmentFlag.AlignLeft)

        self.checkbox = QCheckBox()
        self.setBackgroundColor(self.default_background_color)
        self.main_layout.addWidget(self.checkbox, alignment=Qt.AlignmentFlag.AlignLeft)
        self.checkbox.stateChanged.connect(self.checkboxClicked)
        self.checkbox.setVisible(checkbox_visible)

        self.label = QLabel(self.path, self)
        self.main_layout.addWidget(self.label, alignment=Qt.AlignmentFlag.AlignLeft)

    def __str__(self) -> str:
        """Represents itself as string by returning its path"""
        return self.path

    def checkboxClicked(self):
        """Called when checkbox is clicked"""

        self.checkbox_time = 0
        if self.checkbox.isChecked():
            self.checkbox_time = time()
        else:
            self.setBackgroundColor(self.default_background_color)

        self.checkedChanged.emit()

    def checked(self) -> float:
        """Returns state of checkbox"""
        return self.checkbox_time

    def setChecked(self, state: bool):
        """Set checked state"""
        self.checkbox.setChecked(state)

    def setBackgroundColor(self, color: str):
        """Sets background color of the checkbox"""

        self.checkbox.setStyleSheet(f'''
            QCheckBox::indicator {{ background-color: {color}; }}
            QCheckBox::indicator::unchecked {{ background-color: {color}; }}
            QCheckBox::indicator::checked {{ background-color: {color}; }}
        ''')


class StackedVBoxLayout(QVBoxLayout):
    """
    Creates some sort of GridBoxLayout for DoubleSpinBoxes based on the provided labels
    Extends the QVBoxLayout

    :param labels: dictionary of {(position_row, position_column): label}
    :param click_copy: (optional) copies its contents
    """

    # descriptions of the fit parameter symbols (shown as tooltip)
    descriptions = {
        'σ': 'σ: standard deviation (Gauss) or skewness (LogNorm)',
        'μ': 'μ: center of the peak (Gauss) or logarithm of the scale (LogNorm)',
        'c': 'c: height of the peak',
        'FWHM': 'FWHM: full width at half maximum',
        'x0': 'x0: onset of the peak (LogNorm is 0 before)',
        'A': 'A: area of the peak',
        'mode': 'mode: position of the maximum',
        'Counts': 'Counts: sum of all counts in the range',
        'x₁': 'x₁: position of the first bar',
        'x₂': 'x₂: position of the second bar',
        '∆x': '∆x: distance between the bars',
    }

    def __init__(
        self,
        labels: dict[tuple[int, int], str],
        *args,
        click_copy: bool = True,
        **kwargs
    ):
        super().__init__(*args, **kwargs)

        self.setAlignment(Qt.AlignmentFlag.AlignTop)

        self.mapping = {}
        self.rows: dict[int, dict[int, tuple[str, int]]] = {}

        # add to rows dictionary
        for (row, col), label in labels.items():
            item = {label: col}
            row_list = self.rows.get(row)
            if row_list is None:
                self.rows[row] = item
                continue
            row_list.update(item)

        # sort rows
        self.rows = dict(sorted(self.rows.items()))
        for row in self.rows.values():
            hbox = QHBoxLayout()
            hbox.setAlignment(Qt.AlignmentFlag.AlignLeft)
            self.addLayout(hbox)

            for label, pos in sorted(row.items(), key=lambda v: v[1]):
                description = self.descriptions.get(label, label)
                label_widget = QLabel(label)
                label_widget.setToolTip(description)
                hbox.addWidget(label_widget)
                spinbox = DoubleSpinBox(
                    input_range=SpinBoxRange.INF_INF,
                    decimals=4,
                    click_copy=click_copy
                )
                spinbox.setToolTip(f'{description} - click to copy' if click_copy else description)
                self.mapping[pos] = spinbox
                hbox.addWidget(spinbox)

        self.mapping = list(dict(sorted(self.mapping.items())).values())

    def setValues(self, values: list[float]):
        """
        Sets values to all instanciated DoubleSpinBoxes

        :param values: list of values for DoubleSpinBoxes
        """

        for val, spinbox in zip(values, self.mapping, strict=True):
            spinbox.setValue(val)


class ButtonGridLayout(QGridLayout):
    """
    Class that creates Buttons with labels in a grid layout

    :param labels: list of strings for each button
    :param max_rows: maximum rows (-1 means no limit)
    :param max_columns: maximum columns (-1 means no limit)
    """

    buttonPressedIdx = pyqtSignal(int)
    buttonPressedName = pyqtSignal(str)

    def __init__(
        self,
        labels: list[str],
        max_rows: int = 10,
        max_columns: int = 10,
    ):
        self.labels = labels
        if max_rows <= 0:
            max_rows = inf
        self.max_rows = max_rows
        if max_columns <= 0:
            max_columns = inf
        self.max_columns = max_columns

        super().__init__()

        self.fillGrid()

    def clearGrid(self):
        """Clears the grid"""

        for i in range(self.count() - 1, -1, -1):
            self.itemAt(i).widget().deleteLater()
        
    def fillGrid(self):
        """Fills the grid with buttons of provided labels"""

        if self.max_rows != -1 and self.max_columns != -1:
            if len(self.labels) > self.max_rows * self.max_columns:
                raise ValueError(f'more labels provided ({len(self.labels):.0f}) than max number of rows ({self.max_rows:.0f}) and columns ({self.max_columns:.0f})')

        for index, label in enumerate(self.labels):
            row, column = divmod(index, self.max_columns)
            button = QPushButton(label)
            button.setToolTip(f'Tip #{index}')
            button.clicked.connect(lambda _, i=index: self.buttonPressedIdx.emit(i))
            button.clicked.connect(lambda _, i=label: self.buttonPressedName.emit(i))
            self.addWidget(button, row, column)

    def newLabels(self, labels: list[str]):
        """Resets the buttons and initializes them with the provided new labels"""

        self.labels = labels
        self.clearGrid()
        self.fillGrid()


class FilesList(QListWidget):
    """
    List of files in a given folder, files can be renamed and deleted

    :param folder: folder for displaying files
    :param extensions: file extension or list of file extensions
    """

    def __init__(self, folder: str, extensions: str | list[str] ):
        super().__init__()

        if not path.isdir(folder):
            raise OSError(f'Provided folder "{folder}" is not a folder')

        self.folder = folder
        if not isinstance(extensions, list):
            extensions = [extensions]
        self.extensions = extensions
        self.setSelectionMode(QListWidget.SelectionMode.SingleSelection)

        self.currentRowChanged.connect(self._setSelectedFile)

        self.selected_file = None
        self.listFiles()

    def _setSelectedFile(self, row_idx: int):
        """Set selected file based on row index"""
        if row_idx < 0 or row_idx >= self.count():
            return
        self.selected_file = self.item(row_idx).text()

    def listFiles(self):
        """Reload view and list all files"""

        self.clear()
        one_selected = False

        for file in listdir(self.folder):
            if not file.split('.')[-1] in self.extensions:
                continue

            item = QListWidgetItem()

            layout = QHBoxLayout()
            layout.setAlignment(Qt.AlignmentFlag.AlignLeft)

            widget = QWidget()
            widget.setLayout(layout)

            item.setData(100, file)
            item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)

            button_delete = IconButton()
            button_delete.setToolTip('Delete Script')
            button_delete.setIcon(getIcon('delete.svg'))
            button_delete.setIconSize(QSize(10, 10))
            button_delete.setContentsMargins(0, 0, 0, 0)
            layout.addWidget(button_delete, alignment=Qt.AlignmentFlag.AlignLeft)
            button_delete.clicked.connect(lambda _, i=item: self._deleteFile(i))

            button_rename = IconButton()
            button_rename.setToolTip('Rename Script')
            button_rename.setIcon(getIcon('rename.svg'))
            button_rename.setIconSize(QSize(10, 10))
            button_rename.setContentsMargins(0, 0, 0, 0)
            layout.addWidget(button_rename, alignment=Qt.AlignmentFlag.AlignLeft)
            button_rename.clicked.connect(lambda _, i=item: self._renameFile(i))

            layout.addWidget(QLabel(file))

            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(5)

            self.addItem(item)
            self.setItemWidget(item, widget)

            if file == self.selected_file:
                one_selected = True
                self.setCurrentItem(item)

        if not one_selected:
            if self.count():
                self.selected_file = self.item(0).text()
                self.setCurrentRow(0)
            else:
                self.selected_file = None

    def _renameFile(self, item: QListWidgetItem):
        """
        Prompt user for new file name and rename the file.

        :param item: item of file to be modified
        """

        self.setCurrentItem(item)
        old_name = item.data(100)
        new_name, ok = QInputDialog.getText(self, f'Rename Script "{old_name}"', 'New name:', text=old_name)
        if ok and new_name:
            old_path = path.join(self.folder, old_name)

            if not new_name.split('.')[-1] in self.extensions:
                new_name += f'.{self.extensions[0]}'

            new_path = path.join(self.folder, new_name)

            if path.exists(new_path):
                QMessageBox.warning(self, 'Error', 'File with this name already exists!')
                return

            os_rename(old_path, new_path)
            self.selected_file = new_name
            self.listFiles()

    def _deleteFile(self, item: QListWidgetItem):
        """
        Delete the selected file

        :param item: item of file to be deleted
        """
        self.setCurrentItem(item)
        name = item.data(100)
        confirm = QMessageBox.question(
            self,
            'Confirm Delete',
            f'Delete "{name}"?',
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        if confirm == QMessageBox.StandardButton.Yes:
            os_remove(path.join(self.folder, name))
            self.listFiles()


class TextEdit(QWidget):
    """
    Text editor, which is a QTextEdit with a menu bar

    :param menu: display menu
    :parm image_directors: directory of images
    :param save_button: if save button should be displayed
    :param load_button: if load button should be displayed
    :param file_extensions: list of possible file extensions
    :param encoding: encoding of file
    :param html_save: read and write as html files
    """

    def __init__(
        self,
        menu: bool = True,
        image_directory: str | None = None,
        save_button: bool = True,
        load_button: bool = True,
        file_extensions: list[str] | None = None,
        encoding: str = 'utf-8',
        html_save: bool = True,
        **kwargs
    ):
        super().__init__(**kwargs)

        self.main_layout = QVBoxLayout(self)
        self.setLayout(self.main_layout)

        self.image_directory = image_directory
        if file_extensions is None or not file_extensions:
            self.file_filter = 'All Files (*)'
        else:
            self.file_filter = 'Text Files (' + ', '.join([f'.{file_extension}' for file_extension in file_extensions]) + ')'
        self.encoding = encoding
        self.html_save = html_save

        # add menu bar
        if menu:
            self.menu = QMenuBar(self)
            self.main_layout.setMenuBar(self.menu)

            self.menu_file = self.menu.addMenu('File')
            self.menu_file.setToolTipsVisible(True)

            if save_button:
                self.menu_file_save = QAction('Save', self)
                self.menu_file_save.setShortcut('Ctrl+S')
                self.menu_file_save.setToolTip('Save the tip (Ctrl+S)')
                self.menu_file_save.triggered.connect(self.saveFile)
                self.menu_file.addAction(self.menu_file_save)

            if load_button:
                self.menu_file_load = QAction('Open', self)
                self.menu_file_load.setShortcut('Ctrl+O')
                self.menu_file_load.setToolTip('Open a tip file (Ctrl+O)')
                self.menu_file_load.triggered.connect(self.openFile)
                self.menu_file.addAction(self.menu_file_load)

            self.menu_file_insert_image = QAction('Insert Image', self)
            self.menu_file_insert_image.setShortcut('Ctrl+G')
            self.menu_file_insert_image.setToolTip('Insert an image at the cursor (Ctrl+G)')
            self.menu_file_insert_image.triggered.connect(self.insertImage)
            self.menu_file.addAction(self.menu_file_insert_image)

            self.menu_format = self.menu.addMenu('Format')
            self.menu_format.setToolTipsVisible(True)

            self.menu_format_bold = QAction('Bold', self)
            self.menu_format_bold.setShortcut('Ctrl+B')
            self.menu_format_bold.setToolTip('Selected text bold (Ctrl+B)')
            self.menu_format_bold.triggered.connect(self.setBold)
            self.menu_format.addAction(self.menu_format_bold)

            self.menu_format_italic = QAction('Italic', self)
            self.menu_format_italic.setShortcut('Ctrl+I')
            self.menu_format_italic.setToolTip('Selected text italic (Ctrl+I)')
            self.menu_format_italic.triggered.connect(self.setItalic)
            self.menu_format.addAction(self.menu_format_italic)

            self.menu_format_underline = QAction('Underline', self)
            self.menu_format_underline.setShortcut('Ctrl+U')
            self.menu_format_underline.setToolTip('Selected text underlined (Ctrl+U)')
            self.menu_format_underline.triggered.connect(self.setUnderline)
            self.menu_format.addAction(self.menu_format_underline)

            self.menu_format_increase_font = QAction('Increase Font', self)
            self.menu_format_increase_font.setShortcut('Ctrl++')
            self.menu_format_increase_font.setToolTip('Increase font size of the selected text (Ctrl++)')
            self.menu_format_increase_font.triggered.connect(lambda: self.increaseFontSize(1))
            self.menu_format.addAction(self.menu_format_increase_font)

            self.menu_format_decrease_font = QAction('Decrease Font', self)
            self.menu_format_decrease_font.setShortcut('Ctrl+-')
            self.menu_format_decrease_font.setToolTip('Decrease font size of the selected text (Ctrl+-)')
            self.menu_format_decrease_font.triggered.connect(lambda: self.increaseFontSize(-1))
            self.menu_format.addAction(self.menu_format_decrease_font)

            self.menu_format_red = QAction('Change Color', self)
            self.menu_format_red.setShortcut('Ctrl+Q')
            self.menu_format_red.setToolTip('Change the color of the selected text (Ctrl+Q)')
            self.menu_format_red.triggered.connect(self.changeColor)
            self.menu_format.addAction(self.menu_format_red)

        # actual text editor
        self.text_editor = QTextEdit(self)
        self.text_editor.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.text_editor.customContextMenuRequested.connect(self.showContextMenu)
        self.main_layout.addWidget(self.text_editor)

    def clearContents(self):
        """Clears contents"""
        self.text_editor.setHtml('')

    def saveFile(self, file_name: str = '') -> int:
        """
        Save the file

        :parm file_name: if provided, this will be used for saving, otherwise file dialog will appear
        """

        if not file_name:
            file_name = selectFileDialog(self, True, 'Save File', '', self.file_filter)

        if not file_name:
            return 1

        try:
            with open(file_name, 'w', encoding=self.encoding, errors='ignore') as file:
                if self.html_save:
                    file.write(self.text_editor.toHtml())
                else:
                    file.write(self.text_editor.toPlainText())
        except (OSError, FileNotFoundError, FileExistsError) as e:
            QMessageBox.warning(self, 'Error', f'Failed to save file: {e}')
            return 2

        return 0

    def openFile(self, file_name: str = '') -> int:
        """
        Opens a file

        :parm file_name: if provided, this will be used for opening, otherwise file dialog will appear
        """

        if not file_name:
            file_name = selectFileDialog(self, False, 'Open File', '', self.file_filter)

        if not file_name:
            return 1

        try:
            with open(file_name, 'r', encoding=self.encoding, errors='ignore') as file:
                if self.html_save:
                    self.text_editor.setHtml(file.read())
                else:
                    self.text_editor.setText(file.read())
        except (OSError, FileNotFoundError, FileExistsError) as e:
            QMessageBox.warning(self, 'Error', f'Failed to open file: {e}')
            return 2

        return 0

    def insertImage(self):
        """Insert an image"""

        file_name = selectFileDialog(self, False, 'Open Image File', '', 'Image Files (*.png *.jpg *.bmp *.gif)')

        if not file_name:
            return

        # get width and heights
        width, ok = QInputDialog.getInt(self, 'Image Width', 'Enter width:', value=500, min=1)
        if not ok:
            return
        height, ok = QInputDialog.getInt(self, 'Image Height', 'Enter height:', value=500, min=1)
        if not ok:
            return

        # copy image if needed
        image_path = file_name
        if self.image_directory is not None:
            image_path = path.join(self.image_directory, f'{time()}_{path.basename(file_name)}')
            copy(file_name, image_path)
            image_path = path.relpath(image_path)

        cursor = self.text_editor.textCursor()
        cursor.insertHtml(f'<img src="{image_path}" width="{width}" height="{height}" />')

    def setBold(self):
        """Sets text to bold"""

        if self.text_editor.fontWeight() != QFont.Weight.Bold:
            self.text_editor.setFontWeight(QFont.Weight.Bold)
        else:
            self.text_editor.setFontWeight(QFont.Weight.Normal)

    def setItalic(self):
        """Sets text to italic"""
        self.text_editor.setFontItalic(not self.text_editor.fontItalic())

    def setUnderline(self):
        """Sets text to underline"""
        self.text_editor.setFontUnderline(not self.text_editor.fontUnderline())

    def increaseFontSize(self, increment: int):
        """Increase font size"""

        font = self.text_editor.currentFont()
        size = font.pointSize() + increment
        if size < 1:
            size = 1
        font.setPointSize(size)
        self.text_editor.setCurrentFont(font)

    def changeColor(self):
        """Change font color"""

        color = QColorDialog.getColor()
        if color.isValid():
            self.text_editor.setTextColor(color)

    def showContextMenu(self, position: QPoint):
        """Shows a context menu"""

        cursor = self.text_editor.textCursor()
        cursor.select(QTextCursor.SelectionType.WordUnderCursor)

        menu = QMenu(self)
        if '<img ' in cursor.selection().toHtml():
            resize_image = QAction('Resize Image', self)
            resize_image.triggered.connect(self.resizeImage)
            menu.addAction(resize_image)
        menu.exec(self.text_editor.viewport().mapToGlobal(position))

    def resizeImage(self):
        """Asks for a new width and height of the image under the cursor"""

        cursor = self.text_editor.textCursor()
        cursor.select(QTextCursor.SelectionType.WordUnderCursor)
        html = cursor.selection().toHtml()

        if '<img ' not in html:
            return

        # Find the width attribute in the HTML
        width_start = html.find('width="') + 7
        width_end = html.find('"', width_start)
        width = html[width_start:width_end]
        try:
            width = int(width)
        except ValueError:
            width = 500

        # Find the height attribute in the HTML
        height_start = html.find('height="') + 8
        height_end = html.find('"', height_start)
        height = html[height_start:height_end]
        try:
            height = int(height)
        except ValueError:
            height = 500

        width, ok = QInputDialog.getInt(self, 'Image Width', 'Enter new width:', value=width, min=1)
        if not ok:
            return
        height, ok = QInputDialog.getInt(self, 'Image Height', 'Enter new height:', value=height, min=1)
        if not ok:
            return

        # Find the src attribute in the HTML
        src_start = html.find('src="') + 5
        src_end = html.find('"', src_start)
        src = html[src_start:src_end]

        # Replace the existing image HTML with new dimensions
        new_img_html = f'<img src="{src}" width="{width}" height="{height}" />'
        cursor.insertHtml(new_img_html)


class LineNumberArea(QWidget):
    """
    Line number area of FileEditor

    :param editor: FileEditor
    """

    def __init__(self, editor: FileEditor):
        super().__init__(editor)
        self.editor = editor

    def sizeHint(self) -> QSize:
        """Returns size of line number area"""
        return QSize(self.editor.lineNumberAreaWidth(), 0)

    def paintEvent(self, event: QPaintEvent):
        """Called when a paint event happens"""
        self.editor.lineNumberAreaPaintEvent(event)


class FileEditor(QPlainTextEdit):
    """
    QPlainTextEdit with line numbers and marks current line when clicked

    :param parent: parent widget
    :param line_numbering: (optional) if textbox should have line numbering
    :param readonly: (optional) if textbox should be readonly
    :param mono: (optional) if textbox should have mono font
    :param offset: (optional) offset for line numbers
    :param highlighting: (optional) enables highlighting of current selected line
    :param color_line_number: (optional) color of line number area
    :param color_highlight: (optional) color of highlighting line
    """

    def __init__(
        self,
        parent: QWidget | None = None,
        line_numbering: bool = True,
        readonly: bool = True,
        mono: bool = True,
        offset: int = 0,
        highlighting: bool = True,
        color_line_number: str | None = None,
        color_highlight: str | None = None,
    ):
        super().__init__(parent)
        self.line_numbering = line_numbering
        self.offset = offset

        palette = self.palette()

        self.pen_color = palette.color(QPalette.ColorRole.Text)

        # None: tint of the background, see highlightColor()
        self.color_highlight = QColor(color_highlight) if color_highlight is not None else None

        if color_line_number is None:
            self.color_line_number = palette.color(QPalette.ColorRole.Light)
        else:
            self.color_line_number = QColor(color_line_number)

        self.line_number_area = LineNumberArea(self)

        self.updateLineNumberAreaWidth()

        self.blockCountChanged.connect(lambda _: self.updateLineNumberAreaWidth())
        self.updateRequest.connect(self.updateLineNumberArea)
        if highlighting:
            self.cursorPositionChanged.connect(self.highlightCurrentLine)

        if readonly:
            self.setReadOnly(True)

        if mono:
            mono_font = QFont('Courier New')
            mono_font.setStyleHint(QFont.StyleHint.TypeWriter)
            self.setFont(mono_font)

    def updateOffset(self, offset: int):
        """Updates the offset of the line numbers"""
        self.offset = offset

    def lineNumberAreaWidth(self) -> int:
        """Returns the width of the line number area"""
        digits = len(str(self.blockCount() + self.offset))
        space = 5 + self.fontMetrics().horizontalAdvance('9') * digits
        return space

    def updateLineNumberAreaWidth(self):
        """Updates width of line number area"""
        if not self.line_numbering:
            return

        self.setViewportMargins(self.lineNumberAreaWidth() + 5, 0, 0, 0)

    def updateLineNumberArea(self, rect: QRect, dy: int):
        """Updates line number area"""
        if dy:
            self.line_number_area.scroll(0, dy)
        else:
            self.line_number_area.update(0, rect.y(), self.line_number_area.width(), rect.height())

        if rect.contains(self.viewport().rect()):
            self.updateLineNumberAreaWidth()

    def resizeEvent(self, event: QResizeEvent):
        """On resize"""
        super().resizeEvent(event)

        cr = self.contentsRect()
        self.line_number_area.setGeometry(QRect(cr.left(), cr.top(), self.lineNumberAreaWidth(), cr.height()))

    def lineNumberAreaPaintEvent(self, event: QPaintEvent):
        """Called when a paint event happens"""
        if not self.line_numbering:
            return

        painter = QPainter(self.line_number_area)
        painter.fillRect(event.rect(), self.color_line_number)

        block = self.firstVisibleBlock()
        block_number = block.blockNumber()
        top = self.blockBoundingGeometry(block).translated(self.contentOffset()).top()
        bottom = top + self.blockBoundingRect(block).height()

        # make sure to use the right font
        height = self.fontMetrics().height()
        while block.isValid() and (top <= event.rect().bottom()):
            if block.isVisible() and (bottom >= event.rect().top()):
                painter.setPen(self.pen_color)
                painter.drawText(
                    0,
                    int(top),
                    int(self.line_number_area.width()),
                    int(height),
                    Qt.AlignmentFlag.AlignRight,
                    str(block_number + 1 + self.offset)
                )

            block = block.next()
            top = bottom
            bottom = top + self.blockBoundingRect(block).height()
            block_number += 1

    def highlightColor(self) -> QColor:
        """
        Color of the highlighted line: the given color, or 20 % of the highlight color mixed into the background,
        so the text stays readable in light and dark mode
        """

        if self.color_highlight is not None:
            return self.color_highlight

        palette = self.palette()
        background = palette.color(QPalette.ColorRole.Base)
        highlight = palette.color(QPalette.ColorRole.Highlight)
        return linearInterpolateColor(background, highlight, 0.2)

    def highlightCurrentLine(self):
        """Highlight current line"""
        selections = []

        text_cursor = self.textCursor()
        block = text_cursor.block()
        cursor_position = block.position()
        while True:
            new_text_cursor = QTextCursor(text_cursor)
            new_text_cursor.setPosition(cursor_position)
            cursor_position += 1
            if new_text_cursor.atBlockEnd():
                break

            selection = QTextEdit.ExtraSelection()
            selection.cursor = new_text_cursor
            selections.append(selection)

        color_highlight = self.highlightColor()
        for selection in selections:
            selection.format.setBackground(color_highlight)
            selection.format.setProperty(QTextFormat.Property.FullWidthSelection, True)

        self.setExtraSelections(selections)


class FittingWidget(QWidget):
    """
    Creates some sort of GridBoxLayout for DoubleSpinBoxes based on the provided labels
    Extends the QVBoxLayout

    :param labels: dictionary of {(position_row, position_column): label}
    :param click_copy: (optional) copies its contents
    """

    def __init__(
        self,
        labels: dict[tuple[int, int], str],
        *args,
        click_copy: bool = True,
        **kwargs
    ):
        super().__init__(*args, **kwargs)

        # the arguments (parent) are for the widget only: the layout is set below
        self.main_layout = StackedVBoxLayout(labels, click_copy=click_copy)
        self.setLayout(self.main_layout)
        self.setContentsMargins(0, 0, 0, 0)

    def setValues(self, values: list[float]):
        """
        Sets values to all instanciated DoubleSpinBoxes

        :param values: list of values for DoubleSpinBoxes
        """

        self.main_layout.setValues(values)


def ndarrayToQImage(array: np.ndarray, image_format: QImage.Format) -> QImage:
    """
    Replacement of pyqtgraph.functions.ndarray_to_qimage: pyqtgraph passes the address of the array as int, then PyQt
    6.12 (sip 6.17) leaks one OverflowError object per QImage (it tries an overload with int arguments first). The live
    image of the camera leaked ~30 per second (~36 MB per hour); a sip.voidptr selects the same constructor without it.

    :param array: C-contiguous image data (kept as attribute of the QImage, which does not copy it)
    :param image_format: format of the QImage
    """

    height, width = array.shape[:2]
    qimage = QImage(sip.voidptr(array), width, height, array.strides[0], image_format)
    qimage.data = array
    return qimage


# all pyqtgraph items look the function up in the module at every call (ImageItem, ColorBarItem, makeQImage, ...)
pyqtgraph.functions.ndarray_to_qimage = ndarrayToQImage


def applyPlotTheme():
    """
    Plots of pyqtgraph in the colors of the application (dark or light theme of Windows) instead of always black:
    background of the text fields, axes and texts in the text color. Must be called before the first plot is created
    """

    palette = QApplication.palette()
    pg.setConfigOptions(
        background=palette.color(QPalette.ColorRole.Base),
        foreground=palette.color(QPalette.ColorRole.WindowText)
    )


def plotBackground(alpha: int = 255) -> QColor:
    """Background color of the plots (<applyPlotTheme>), e.g. for the boxes of labels in a plot"""

    color = pg.mkColor(pg.getConfigOption('background'))
    color.setAlpha(alpha)
    return color


class Canvas(pg.PlotWidget):
    """
    Extends the PlotWidget of pyqtgraph

    :param data: data of plot
    :param grid: show grid
    :param legend: show legend
    """

    def __init__(
        self,
        data: list[tuple[np.ndarray, np.ndarray]],
        grid: bool = False,
        legend: bool | tuple[int, int] = True,
        *args,
        **kwargs
    ):
        super().__init__(*args, **kwargs)
        self.data = data
        self.grid = grid

        self.plotItem.getViewBox().setMouseMode(pg.ViewBox.RectMode)
        self.setMouseEnabled(x=True, y=False)

        self.graph_curves: list[pg.PlotDataItem] = []
        self.graph_colors = CyclicList(Colors.colors)

        if self.grid:
            '''
            GRID CAUSES DISPLACEMENT OF SELECTED ZOOM AREA AND IS A KNOWN BUG BY THE DEVELOPERS:
            https://github.com/pyqtgraph/pyqtgraph/pull/2034
            (Solution: https://github.com/pyqtgraph/pyqtgraph/pull/2034/commits/530a5913c414bb0217188b7828a768c68e47865f)
            -> 'pyqtgraph/graphicsItems/ViewBox/ViewBox.py' HAS TO BE UPDATED TO GET RIGHT RESULTS
            '''
            self.showGrid(y=True, x=True)

        if legend is True:
            legend = (-10, 10)
        if legend is not False:
            self.addLegend(offset=legend)

    def plot(self, x: np.ndarray, y: np.ndarray, label: str | None = None, plot_params: dict | None = None):
        """
        Plots data (x, y) with given label

        :param x: numpy array of x values
        :param y: numpy array of y values
        :param label: label of data
        :param plot_params: additional plot parameters
        """

        if plot_params is None:
            plot_params = dict()
        plot_params.update({
            'pen': pg.mkPen(color=self.graph_colors[len(self.data)], width=1)
        })
        if label is not None:
            plot_params.update({
                'name': label
            })
        self.data.append((x, y))
        self.graph_curves.append(self.plotItem.plot(x, y, **plot_params))

    def clean(self):
        """Clears whole plot"""

        self.data = []
        for graph_curve in self.graph_curves:
            graph_curve.clear()
            self.plotItem.removeItem(graph_curve)
        self.graph_curves = []

    def setLogX(self, state: bool):
        """
        Sets the x-axis to logarithmic or normal

        :param state: True: logarithmic; False: normal
        """

        view_range: list[list[float, float]] = self.getViewBox().viewRange()
        self.plotItem.setLogMode(x=state)
        self.setYRange(view_range[1][0], view_range[1][1], padding=0)

    def setLogY(self, state: bool):
        """
        Sets the y-axis to logarithmic or normal

        :param state: True: logarithmic; False: normal
        """

        view_range: list[list[float, float]] = self.getViewBox().viewRange()
        self.plotItem.setLogMode(y=state)
        self.setXRange(view_range[0][0], view_range[0][1], padding=0)


class TOFCanvas(Canvas):
    """
    Extends the PlotWidget of pyqtgraph for a TOF display

    :param data: data of plot
    :param fit_class: fitting method
    """

    def __init__(
        self,
        data: list[tuple[np.ndarray, np.ndarray]],
        fit_class: FitMethod,
        *args,
        **kwargs
    ):
        super().__init__(data, *args, **kwargs)

        self.setLabel('left', 'Counts')
        self.setLabel('bottom', 'TOF [ns]')

        self.fit_class = fit_class

        self.sigRangeChanged.connect(self.updateLimits)

        self.graph_curve_fit: pg.PlotDataItem = self.plotItem.plot(pen=pg.mkPen(color=Colors.color_orange, width=2))
        self.setLimits(yMin=0, xMin=0)

        self.bars: list[pg.InfiniteLine] = []

    def updateFitClass(self, fit_class: FitMethod):
        """Updates the fitting method"""
        self.fit_class = fit_class
        self.setBars(self.fit_class.bars)

    def plotTOF(self, data: list[tuple[np.ndarray, np.ndarray]], view_all: bool = False, fill_histogram: bool = True):
        """
        Plots data if available

        :param data: data as tuple of x and y data in np.array form
        :param view_all: force all x axes to be shown
        :param fill_histogram: fills the histogram
        """

        view_range: list[list[float, float]] = self.getViewBox().viewRange()
        self.clean()
        self.data = data

        for i, d in enumerate(data):
            data_dict = {
                'x': d[0],
                'y': d[1],
                'stepMode': 'left',
                'fillLevel': None
            }
            if fill_histogram:
                data_dict.update({
                    'connect': 'all',
                    'fillLevel': 0,
                    'brush': (*hexToRgb(self.graph_colors[i]), 80)
                })
            graph_curve = self.plotItem.plot(pen=pg.mkPen(color=self.graph_colors[i], width=1))
            graph_curve.setData(**data_dict)
            self.graph_curves.append(graph_curve)
        self.graph_curve_fit.setData(x=[], y=[])

        xdata = [d[0] for d in self.data]

        if not any([len(xd) for xd in xdata]):
            return

        minx = min([np.min(x) for x in xdata])
        maxx = max([np.max(x) for x in xdata])

        self.setLimits(
            xMin=minx,
            xMax=maxx
        )

        # update if y range in selection would be too big and update x range if needed
        selected_ydata_min = []
        selected_ydata_max = []
        for d in self.data:
            selected_xrange = np.logical_and(d[0] > view_range[0][0], d[0] < view_range[0][1])
            selected_ydata = d[1][selected_xrange]
            if len(selected_ydata):  # and np.max(selected_ydata) > view_range[1][1]:
                selected_ydata_min.append(np.min(selected_ydata))
                selected_ydata_max.append(np.max(selected_ydata))

        if selected_ydata_min and selected_ydata_max:
            self.setYRange(min(selected_ydata_min), max(selected_ydata_max))

        if view_all:
            self.setXRange(minx, maxx)
        else:
            self.setXRange(max(minx, view_range[0][0]), min(maxx, view_range[0][1]), padding=0)

        self.limitBars()

    def limitBars(self, in_visible_range: bool = False):
        """
        Limits the bars to the possible range

        :param in_visible_range: distributes bars in visible range
        """

        if in_visible_range:
            view_range: list[list[float, float]] = self.getViewBox().viewRange()
            distance = (view_range[0][1] - view_range[0][0]) / (len(self.bars) + 1)
            for i, bar in enumerate(self.bars):
                bar.setValue(view_range[0][0] + (i + 1) * distance)

        xdata = [d[0] for d in self.data]

        if not any([len(xd) for xd in xdata]):
            return

        minx = min([np.min(x) for x in xdata])
        maxx = max([np.max(x) for x in xdata])
        xspan = maxx - minx

        for bar in self.bars:
            if bar.value() > maxx:
                bar.setValue(maxx - 0.1 * xspan)
            elif bar.value() < minx:
                bar.setValue(minx + 0.1 * xspan)

        self.draggedBar()

    def setBars(self, bars: list[pg.InfiniteLine]):
        """
        Sets bars to the plot

        :param bars: list of InfiniteLines
        """

        while len(self.bars):
            self.removeItem(self.bars.pop())

        for bar in bars:
            self.bars.append(bar)
            self.addItem(bar)
            bar.sigDragged.connect(self.draggedBar)

        self.limitBars(in_visible_range=True)

    def draggedBar(self):
        """Bar is dragged; Adapt bar boundaries, fit to data and display fit"""

        view_range: list[list[float, float]] = self.getViewBox().viewRange()

        xdata = [d[0] for d in self.data]

        if any([len(xd) for xd in xdata]):
            self.fit_class.setBarBounds((
                min([np.min(x) for x in xdata]),
                max([np.max(x) for x in xdata])
            ))
        else:
            self.fit_class.setBarBounds((view_range[0][0], view_range[0][1]))

        # only do fitting if we have one data set available
        if len(self.data) == 1:
            self.fit_class.fitting([bar.value() for bar in self.bars], self.data[0], view_range)

            if self.fit_class.parameters:
                self.graph_curve_fit.setData(
                    x=self.data[0][0],
                    y=self.fit_class.fitFunction(self.data[0][0], *self.fit_class.parameter[0:self.fit_class.parameters])
                )
            else:
                self.graph_curve_fit.setData(x=[], y=[])
        else:
            self.graph_curve_fit.setData(x=[], y=[])

    def updateLimits(self, plot_widget: pg.PlotWidget | None = None, view_range: list[list[float, float]] | None = None):
        """
        Updates the y limit of the plot depending on the selected x range

        :param plot_widget: PlotWidget from where this is called
        :param view_range: ranges for x and y: [[x_min, x_max], [y_min, y_max]]
        """

        self.draggedBar()

        # default plot widget
        if plot_widget is None:
            plot_widget = self

        # default view range
        if view_range is None:
            view_range = plot_widget.getViewBox().viewRange()

        selected_ydata_min = []
        selected_ydata_max = []
        for d in self.data:
            selected_xrange = np.logical_and(d[0] > view_range[0][0], d[0] < view_range[0][1])
            selected_ydata = d[1][selected_xrange]
            if len(selected_ydata):  # and np.max(selected_ydata) > view_range[1][1]:
                selected_ydata_min.append(np.min(selected_ydata))
                selected_ydata_max.append(np.max(selected_ydata))

        if not selected_ydata_min or not selected_ydata_max:
            return

        selected_ydata_min = min(selected_ydata_min)
        selected_ydata_max = max(selected_ydata_max)

        # check if logY is selected... this is stupidly implemented in pyqtgraph
        if self.plotItem.ctrl.logYCheck.isChecked():
            if selected_ydata_min != 0:
                selected_ydata_min = np.log10(selected_ydata_min)
            selected_ydata_max = np.log10(selected_ydata_max)

        plot_widget.setYRange(selected_ydata_min, selected_ydata_max)


class TimeCanvas(Canvas):
    """
    Extends the PlotWidget of pyqtgraph for a Time display

    :param data: data of plot
    :param time_fmt: format of time axis
    """

    def __init__(
        self,
        data: list[tuple[np.ndarray, np.ndarray]],
        *args,
        time_fmt: str = '%Y-%m-%d\n%H:%M:%S',
        **kwargs
    ):
        self.time_fmt = time_fmt
        self.time_axis = TimeAxisItem(fmt=self.time_fmt, orientation='bottom')
        self.value_axis = ValueAxisItem(orientation='left')

        super().__init__(data=data, *args, axisItems={'bottom': self.time_axis, 'left': self.value_axis}, **kwargs)


def niceTicks(low: float, high: float, minimum: int = 2) -> tuple[float, list[float]]:
    """
    Returns ticks at round values (1, 2, 5 x 10^n apart) with at least <minimum> ticks between low and high

    :param low: lower end
    :param high: upper end
    :param minimum: minimal number of ticks
    :returns: (spacing, values)
    """

    span = high - low
    if not (isfinite(low) and isfinite(high)) or span <= 0:
        return 0., []

    maximum_step = span / minimum
    exponent = np.floor(np.log10(maximum_step))
    step = 10. ** exponent
    for factor in (5, 2, 1):
        if factor * 10. ** exponent <= maximum_step:
            step = factor * 10. ** exponent
            break

    first = np.ceil(low / step) * step
    values = [value for value in np.arange(first, high + step * 1e-9, step) if low <= value <= high]
    return step, values


class ValueAxisItem(pg.AxisItem):
    """
    Value axis that always shows at least <minimum_ticks> labeled ticks
    (pyqtgraph shows no label on a logarithmic axis zoomed into less than a 2..9 x decade step)
    """

    minimum_ticks = 2

    def tickValues(self, minVal: float, maxVal: float, size: float) -> list[tuple[float | None, list[float]]]:
        """Ticks of pyqtgraph, plus round values in between if fewer than <minimum_ticks> are visible"""

        ticks = super().tickValues(minVal, maxVal, size)
        low, high = sorted((minVal, maxVal))
        if not (isfinite(low) and isfinite(high)) or high <= low:
            return ticks

        existing = [value for _, values in ticks for value in values if low <= value <= high]
        if len(existing) >= self.minimum_ticks:
            return ticks

        if self.logMode:
            if high > 300 or low < -300:
                return ticks
            _, real_values = niceTicks(10. ** low, 10. ** high, self.minimum_ticks)
            values = [float(np.log10(value)) for value in real_values if value > 0]
            spacing = None
        else:
            spacing, values = niceTicks(low, high, self.minimum_ticks)

        tolerance = (high - low) * 1e-6
        values = [value for value in values if not any(abs(value - other) <= tolerance for other in existing)]
        if values:
            ticks = list(ticks) + [(spacing, values)]
        return ticks

    def logTickStrings(self, values: list[float], scale: float, spacing: float) -> list[str]:
        """Like pyqtgraph (e.g. 2·10⁻⁸), but with as many digits as needed (e.g. 2.35·10⁻⁸)"""

        real_values = 10 ** np.array(values).astype(float) * np.array(scale)
        digits = 1
        for digits in range(1, 8):
            strings = [f'{value:.{digits}g}' for value in real_values]
            if all(abs(float(text) - value) <= abs(value) * 1e-6 for text, value in zip(strings, real_values)):
                break

        superscripts = str.maketrans('0123456789-', '⁰¹²³⁴⁵⁶⁷⁸⁹⁻')
        labels = []
        for value in real_values:
            text = f'{value:.{digits}g}'
            if 'e' in text:
                mantissa, exponent = text.split('e')
                exponent = str(int(exponent)).translate(superscripts)
                text = f'10{exponent}' if mantissa == '1' else f'{mantissa}·10{exponent}'
            labels.append(text)
        return labels


class TimeAxisItem(pg.AxisItem):
    """
    Extension of the AxisItem for the PlotWidget of pyqtgraph to display values as time

    :param fmt: format string
    """

    def __init__(
        self,
        *args,
        fmt: str = '%H:%M:%S',
        **kwargs
    ):
        super().__init__(*args, **kwargs)

        self.fmt = fmt
        self.setHeight(self.height() * (self.fmt.count('\n') + 1))

    def tickStrings(self, values: list[float], scale: float, spacing: float) -> list[str]:
        """Convert UNIX timestamps into given format"""

        ticks = []

        for value in values:
            try:
                ticks.append(datetime.fromtimestamp(value).strftime(self.fmt))
            except (OverflowError, ValueError, OSError):
                ticks.append('infinity')

        return ticks


class FittingBar(pg.InfiniteLine):
    """
    Acts as Fitting bar; Extends the InfiniteLine

    :param name: name of fitting bar
    :param pos: position of fitting bar
    :param label_position: position of label
    """

    def __init__(
        self,
        name: str,
        pos: float,
        *args,
        label_position: float = 0.9,
        **kwargs
    ):
        super_dict = {
            'pos': pos,
            'movable': True,
            'label': name,
            'labelOpts': {'color': Colors.color_green, 'position': label_position},
            'pen': pg.mkPen(color=Colors.color_green, width=2),
            'hoverPen': pg.mkPen(color=Colors.color_red, width=3),
        }
        super_dict.update(kwargs)

        super().__init__(*args, **super_dict)


def createFittingBars(names: list[str]) -> list[FittingBar]:
    """
    Creates fitting bars with specified names

    :param names: list of names for fitting bars
    """

    bars = []
    for i, name in enumerate(names):
        bar = FittingBar(name, i * 10, label_position=(0.9 - i * 0.05))
        bars.append(bar)
    return bars
