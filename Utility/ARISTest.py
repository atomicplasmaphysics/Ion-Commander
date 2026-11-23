# TODO: move this launcher into Connection/ARIS.py (main() there) once the ARIS work is finished, then delete this file
import sys
import traceback
from types import TracebackType


from PyQt6.QtWidgets import QApplication


from Windows.MassSpec import MassSpecWindow


def printException(kind: type, error: BaseException, trace: TracebackType | None):
    """Prints uncaught exceptions instead of closing the window"""
    print(''.join(traceback.format_exception(kind, error, trace)), file=sys.stderr)


def main(control: bool = False) -> int:
    """
    Opens the Mass Spec tab in its own window and connects to the ARIS (dis.exe must be closed)

    :param control: send commands and parameters (Init, Start, Stop, ...), otherwise read only
    """

    app = QApplication(sys.argv)
    sys.excepthook = printException
    window = MassSpecWindow(None)
    window.setWindowTitle('ARIS test')
    window.resize(1600, 900)
    aris = window.aris_group_vbox
    aris.setReadOnly(not control)
    if not aris.connected:
        aris.connect()
    window.show()
    return app.exec()


if __name__ == '__main__':
    sys.exit(main())
