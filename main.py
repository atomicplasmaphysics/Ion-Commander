from sys import argv, exit
from platform import system
import logging
import ctypes

# check the installed packages first (only the standard library is used): a missing or broken package gives a message
# with the command to install it instead of a traceback
from Utility.Requirements import checkPackages, report

PACKAGE_PROBLEMS = checkPackages()
if not report(PACKAGE_PROBLEMS):
    exit(1)

# this line is not the hero we deserved, but the hero we needed
# don't delete plz
import duckdb

from PyQt6.QtWidgets import QApplication

from Config.GlobalConf import GlobalConf
from Config.StylesConf import Styles

from Windows.Main import MainWindow

from Utility.Layouts import createSplashScreen, NoButtonFocusFilter, applyPlotTheme
from Utility.Icons import getIcon

from Log.Logger import setupLogging, setupCrashLogging


def main():
    """
    Execute the GUI
    """

    # set up logging level
    setupLogging(logging.DEBUG)
    # uncaught exceptions and Qt messages in the log (limited), stacks of all threads in crash.log if native code crashes
    setupCrashLogging()
    # packages with a wrong version or optional packages that are missing (the program starts anyway)
    for problem in PACKAGE_PROBLEMS:
        GlobalConf.logger.warning(f'Package check: {problem.text}')

    # ctypes.windll only works in Windows
    if system() == 'Windows':
        # create unique app-id to show taskbar icon (Windows only)
        # in Linux this is not needed, the taskbar icon is set correctly
        app_id = f'TUWIEN.IAP.{GlobalConf.title.upper().replace(" ", ".")}.v1'
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)

    # start application
    app = QApplication(argv)
    app.setWindowIcon(getIcon('logo.png'))

    app.setStyleSheet(Styles.global_style_sheet)
    # plots in the colors of the dark/light theme
    applyPlotTheme()

    # no focus on any button (especially not the "disconnect"/"connect" button on popped out panels)
    no_button_focus_filter = NoButtonFocusFilter(app)
    app.installEventFilter(no_button_focus_filter)

    # show splashscreen on startup
    splash = createSplashScreen('Laser  |  Ions  |  Get shit done')
    splash.show()
    app.processEvents()

    main_window = MainWindow()
    main_window.show()
    splash.finish(main_window)
    app.exec()


if __name__ == '__main__':
    main()
