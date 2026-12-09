"""
Draft color themes (not used by the program yet, see TODO.md "Look / colors"): renders the Control tab and a plot
strip with a theme of themes.json. Nothing is connected and no setting is written, so it can run next to the program.

Usage: venv/Scripts/python.exe Themes/drafts/render_theme.py <theme> <out_folder>
"""
import os, sys, json
PROJECT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
sys.path.insert(0, PROJECT)
os.chdir(PROJECT)
theme_name, out = sys.argv[1], os.path.abspath(sys.argv[2])
theme = json.load(open(os.path.join(os.path.dirname(__file__), 'themes.json'), encoding='utf-8'))[theme_name]

from Config.StylesConf import Colors
for key, value in theme.get('colors', {}).items():
    setattr(Colors, key, value)
Colors.colors = theme.get('series', Colors.colors)

from PyQt6.QtWidgets import QApplication, QWidget, QVBoxLayout, QHBoxLayout, QLabel, QTabWidget
from PyQt6.QtGui import QPalette, QColor
from PyQt6.QtCore import Qt
app = QApplication(sys.argv)
app.styleHints().setColorScheme(Qt.ColorScheme.Light if theme_name == 'light' else Qt.ColorScheme.Dark)
if 'palette' in theme:
    p = theme['palette']
    pal = QPalette()
    roles = {'window': QPalette.ColorRole.Window, 'text': QPalette.ColorRole.WindowText, 'base': QPalette.ColorRole.Base,
             'alt': QPalette.ColorRole.AlternateBase, 'button': QPalette.ColorRole.Button,
             'button_text': QPalette.ColorRole.ButtonText, 'highlight': QPalette.ColorRole.Highlight,
             'highlight_text': QPalette.ColorRole.HighlightedText, 'mid': QPalette.ColorRole.Mid,
             'dark': QPalette.ColorRole.Dark, 'light': QPalette.ColorRole.Light}
    for k, role in roles.items():
        if k in p:
            pal.setColor(role, QColor(p[k]))
    pal.setColor(QPalette.ColorRole.Text, QColor(p['text']))
    pal.setColor(QPalette.ColorRole.PlaceholderText, QColor(p.get('disabled', '#888888')))
    pal.setColor(QPalette.ColorRole.ToolTipBase, QColor(p['base']))
    pal.setColor(QPalette.ColorRole.ToolTipText, QColor(p['text']))
    for role in (QPalette.ColorRole.WindowText, QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText):
        pal.setColor(QPalette.ColorGroup.Disabled, role, QColor(p.get('disabled', '#888888')))
    app.setPalette(pal)

from Config.GlobalConf import GlobalConf
GlobalConf.getConnection = staticmethod(lambda connection_type: (0, 0, 0, 0, 0) if connection_type == 'laser' else '')
GlobalConf.updateConnections = staticmethod(lambda *a, **k: None)


class ReadOnlySettings:
    # settings are only read, never written (the running program keeps its settings)
    def __init__(self, settings):
        self._settings = settings

    def setValue(self, *args, **kwargs):
        pass

    def remove(self, *args, **kwargs):
        pass

    def sync(self):
        pass

    def __getattr__(self, name):
        return getattr(self._settings, name)


GlobalConf.settings = ReadOnlySettings(GlobalConf.settings)
from Utility.Layouts import applyPlotTheme, PolarityButton, IndicatorLed
applyPlotTheme()
import numpy as np
import pyqtgraph as pg
from Windows.Control import ControlWindow

holder = QWidget()
control = ControlWindow(holder)
control.setParent(None)
control.resize(1700, 760)
control.show()
from Utility.Layouts import PolarityButton as PB, IndicatorLed as IL
for i, button in enumerate(control.findChildren(PB)):
    button.color_positive, button.color_negative, button.color_grayed = theme['polarity']
    button.polarityChange(i % 2 == 0)
for i, led in enumerate(control.findChildren(IL)):
    if i % 3 == 0:
        led.setValue(True)
for _ in range(20):
    app.processEvents()
control.grab().save(os.path.join(out, f'{theme_name}_control.png'))

# legend strip: plot with the series colors, LEDs and polarity buttons
strip = QWidget()
strip.resize(1700, 330)
lay = QHBoxLayout(strip)
plot = pg.PlotWidget()
plot.addLegend()
x = np.linspace(0, 10, 300)
for i, c in enumerate(Colors.colors):
    plot.plot(x, np.sin(x + i * 0.6) + i * 0.4, pen=pg.mkPen(c, width=2), name=f'series {i + 1}')
plot.showGrid(True, True, 0.3)
lay.addWidget(plot, 3)
side = QVBoxLayout()
lay.addLayout(side, 1)
for text, color in theme['status'].items():
    row = QHBoxLayout()
    led = IndicatorLed(on_color=color)
    led.setValue(True)
    row.addWidget(led)
    lab = QLabel(f'{text}  {color}')
    lab.setStyleSheet(f'color: {color}; font-weight: bold;')
    row.addWidget(lab)
    row.addStretch()
    side.addLayout(row)
for state in (True, False, None):
    row = QHBoxLayout()
    pb = PolarityButton(color_positive=theme['polarity'][0], color_negative=theme['polarity'][1],
                        color_grayed=theme['polarity'][2])
    pb.polarityChange(state) if state is not None else pb.reset()
    row.addWidget(pb)
    row.addWidget(QLabel({True: 'polarity +', False: 'polarity -', None: 'not set'}[state]))
    row.addStretch()
    side.addLayout(row)
side.addStretch()
strip.show()
for _ in range(20):
    app.processEvents()
strip.grab().save(os.path.join(out, f'{theme_name}_strip.png'))
print('done', theme_name)
os._exit(0)
