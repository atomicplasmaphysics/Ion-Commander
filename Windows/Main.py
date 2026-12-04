from datetime import datetime, timedelta
from pathlib import Path


from PyQt6.QtCore import QCoreApplication, QPoint, QTimer, Qt, QUrl
from PyQt6.QtGui import QCloseEvent, QDesktopServices
from PyQt6.QtWidgets import QMainWindow, QTabWidget, QApplication, QLabel, QDialog, QMessageBox


from Config.GlobalConf import GlobalConf, DefaultParams

from DB.db import DB

from Socket.CommandServer import CommandServer

from Utility.Layouts import TabWidget, VBoxTitleLayout, createSplashScreen
from Utility.AutoReconnect import EventLog
from Utility.Dialogs import showMessageBox
from Utility.GuiWatchdog import GuiWatchdog
from Utility.MemoryMonitor import MemoryMonitor
# DIAGNOSTICS (Preferences > diagnostics): see Utility/Diagnostics.py
from Utility.Diagnostics import Diagnostics
from Utility.ChannelRows import VoltageChannelRow

from Windows.Control import ControlWindow
from Windows.Monitor import MonitorWindow
from Windows.MassSpec import MassSpecWindow
# Measure tab (CoboldPC) is disabled for now
# from Windows.Measure import MeasureWindow
from Windows.History import HistoryWindow
from Windows.Scripts import ScriptsWindow
from Windows.Server import ServerWindow
from Windows.Tips import TipsWindow
from Windows.Analyse import AnalyseWindow
from Windows.Simulation import SimulationWindow
from Windows.Settings import SettingsDialog
from Windows.GaugeNames import GaugeNamesDialog
from Windows.DatabaseBackups import DatabaseBackupsDialog
from Windows.LegacyPressure import LegacyPressureDialog
from Windows.DelayStageCalibration import DelayStageCalibrationDialog


class MainWindow(QMainWindow):
    """
    Class used for main layout
    """

    def __init__(self):
        super().__init__()
        GlobalConf()

        #
        # QCoreApplication Parameters
        #

        QCoreApplication.setOrganizationName('TUWien')
        QCoreApplication.setOrganizationDomain('www.tuwien.at')
        QCoreApplication.setApplicationName(GlobalConf.title)

        self.window_title = f'{GlobalConf.title} v{GlobalConf.version}'
        self.setWindowTitle(self.window_title)

        self.database = DB()

        # widgets without access to the database can log events (e.g. lost connections) via the EventLog
        EventLog.sink = self.database.insertEvent

        #
        # TABS FOR DIFFERENT SIMULATION PROGRAMS
        #

        self.tabs = QTabWidget(self)
        self.tabs.currentChanged.connect(lambda index: self.tabChanged(index))
        self.setCentralWidget(self.tabs)

        # TODO: Add measure tab TAC
        # TODO: Add measure tab NDIGO

        # Add control tab
        self.control_window = ControlWindow(self)
        self.addTab(self.control_window, 'Control', 'Control of the power supplies (PSU, EBIS), the laser and the pressure gauges')
        self.control_window.pressure_group_vbox.loadHistory(self.database)

        # Add monitor tab
        self.monitor_window = MonitorWindow(self)
        self.addTab(self.monitor_window, 'Monitor', 'Monitoring devices (power meter, electrometer, camera)')

        # Add mass spectrometer tab (ARIS), its total pressure is also shown in the pressure panel
        self.mass_spec_window = MassSpecWindow(self)
        self.addTab(self.mass_spec_window, 'Mass Spec', 'ARIS mass spectrometer: spectrum, measurement and parameters (direct connection, dis.exe must be closed)')
        pressure_vbox = self.control_window.pressure_group_vbox
        self.mass_spec_window.aris_group_vbox.pressure_changed.connect(pressure_vbox.setARISPressure)
        self.mass_spec_window.aris_group_vbox.pressures_function = pressure_vbox.currentPressures

        # Add measure tab (CoboldPC), disabled for now (the COBOLD device of the CommandServer below too)
        # self.measure_window = MeasureWindow(self, metadata_function=self.deviceSettings)
        # self.addTab(self.measure_window, 'Measure', 'Measurements with CoboldPC (fixed duration, measurement folder, device settings saved as JSON)')

        # Add history tab
        self.history_window = HistoryWindow(self, self.database)
        self.addTab(self.history_window, 'History', 'Plot and export the logged values of the database')

        # Add script tab
        self.scripts_window = ScriptsWindow(self)
        self.addTab(self.scripts_window, 'Scripts', 'Write and run scripts that control the devices via the CommandServer')

        # Add tips tab
        self.tips_window = TipsWindow(self)
        self.addTab(self.tips_window, 'Tips', 'Tips and notes for the lab')

        # Add analyse tab
        self.analyse_window = AnalyseWindow(self)
        self.addTab(self.analyse_window, 'Analyse', 'Analyse measured TOF data (histograms, fits)')

        # Add simulation tab
        self.simulation_window = SimulationWindow(self)
        self.addTab(self.simulation_window, 'Simulation', 'Mass/TOF calculators based on simulations')

        devices = {
            'PSU': self.control_window.psu_group_vbox.device_wrapper,
            'LASER': self.control_window.laser_group_vbox.device_wrapper,
            'DELAY': self.control_window.delay_stage_group_vbox.device_wrapper,
            'PRESSURE': self.control_window.pressure_group_vbox.device_wrapper,
            'POWER': self.monitor_window.power_meter_group_vbox.device_wrapper,
            'CAMERA': self.monitor_window.camera_group_vbox.device_wrapper,
            'ELECTROMETER': self.monitor_window.electrometer_group_vbox.device_wrapper,
            # 'COBOLD': self.measure_window.cobold_group_vbox.device_wrapper
        }
        if self.control_window.ebis_enabled:
            devices['EBIS'] = self.control_window.ebis_group_vbox.device_wrapper
        self.server = CommandServer(
            devices,
            access=ServerWindow.savedAccess(),
            password_hash=ServerWindow.savedPasswordHash()
        )
        self.server.startServer()
        # autocomplete and check of the device functions in the script editor
        self.scripts_window.setDevices({name: wrapper.connection_class for name, wrapper in devices.items()})

        # Add CommandServer tab (after the Scripts tab)
        self.server_window = ServerWindow(self, self.server)
        self.addTab(self.server_window, 'CommandServer', 'State, restart and access of the CommandServer, connected clients and their commands')
        self.tabs.tabBar().moveTab(self.tabs.indexOf(self.server_window), self.tabs.indexOf(self.scripts_window) + 1)
        self.tabs.setCurrentIndex(0)

        # store the current labels of the logged columns (rename-proof history)
        self.updateDatabaseLabels()
        self.control_window.pressure_group_vbox.gauges_changed.connect(self.updateDatabaseLabels)
        self.control_window.pressure_group_vbox.history_requested.connect(self.showPressureHistory)

        #
        # MENU BAR
        #

        self.menu_database = self.menuBar().addMenu('Database')
        self.menu_database.setToolTipsVisible(True)
        self.action_database_size = self.menu_database.addAction('Size: -')
        self.action_database_size.setEnabled(False)
        self.action_database_size.setToolTip('Size of the database file (including write-ahead log)')
        self.action_database_folder = self.menu_database.addAction('Open database folder')
        self.action_database_folder.setToolTip('Opens the folder of the database file in the file explorer')
        self.action_database_folder.triggered.connect(
            lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.database.database_path.parent)))
        )
        self.action_gauge_names = self.menu_database.addAction('Pressure gauge names...')
        self.action_gauge_names.setToolTip('Assign the readings of the pressure gauges to names (e.g. chambers) and delete names of tests')
        self.action_gauge_names.triggered.connect(self.editGaugeNames)
        self.database_backups: DatabaseBackupsDialog | None = None
        self.action_database_backups = self.menu_database.addAction('Backups...')
        self.action_database_backups.setToolTip('Create a backup of the database while the logging continues, or restore a backup')
        self.action_database_backups.triggered.connect(self.showDatabaseBackups)
        # only shown while the old pressure tables (one column per gauge) are still in the database
        self.legacy_pressure: LegacyPressureDialog | None = None
        self.action_legacy_pressure = self.menu_database.addAction('Delete old pressure tables...')
        self.action_legacy_pressure.setToolTip('Checks that all readings of the old pressure tables are in the new table and deletes the old tables')
        self.action_legacy_pressure.triggered.connect(self.showLegacyPressure)
        self.action_legacy_pressure.setVisible(bool(self.database.legacyPressureTables()))
        self.menu_database.aboutToShow.connect(self.updateDatabaseSize)
        self.menu_database.aboutToShow.connect(self.updateLegacyPressureAction)
        self.updateDatabaseSize()

        self.menu_settings = self.menuBar().addMenu('Settings')
        self.menu_settings.setToolTipsVisible(True)
        self.action_settings = self.menu_settings.addAction('Preferences...')
        self.action_settings.setToolTip('Change update intervals, limits, laser address, CommandServer port, ...')
        self.action_settings.triggered.connect(lambda: SettingsDialog(self).exec())
        self.delay_stage_calibration: DelayStageCalibrationDialog | None = None
        self.action_delay_stage_calibration = self.menu_settings.addAction('Delay stage calibration...')
        self.action_delay_stage_calibration.setToolTip('Moves the delay stage by a known number of steps, the measured distance gives the lead of the screw')
        self.action_delay_stage_calibration.triggered.connect(self.calibrateDelayStage)

        #
        # STATUS BAR
        #

        self.statusBar()

        # permanent CommandServer status (running, connected clients)
        self.label_server_status = QLabel()
        self.label_server_status.setToolTip(f'Status of the CommandServer that forwards commands from scripts/other programs to the devices\nDevices: {", ".join(self.server.devices.keys())}\nClick: CommandServer tab')
        self.label_server_status.setCursor(Qt.CursorShape.PointingHandCursor)
        self.label_server_status.mousePressEvent = lambda event: self.tabs.setCurrentWidget(self.server_window)
        self.statusBar().addPermanentWidget(self.label_server_status)
        self.updateServerStatus()

        #
        # Setup logging for tabs
        #

        self.logging_timer = QTimer()
        self.logging_timer.timeout.connect(self.logTabs)
        self.logging_timer.timeout.connect(self.updateServerStatus)
        self.logging_timer.setInterval(DefaultParams.update_timer_time)
        self.logging_timer.start()

        #
        # Setup window location and signals
        #

        width, height, center_x, center_y = GlobalConf.getWindowSizeCenter()
        maximized = width == height == GlobalConf.window_maximized_value
        if not maximized:
            self.resize(width, height)
        frame_geometry = self.frameGeometry()
        frame_geometry.moveCenter(QPoint(center_x, center_y))
        self.move(frame_geometry.topLeft())
        if maximized:
            self.showMaximized()

        # restore popped out panels after the main window is shown
        QTimer.singleShot(0, self.restorePopouts)
        QTimer.singleShot(0, self.showMigrationError)

        # logs if the GUI thread is blocked (frozen GUI) with the place in the code; started after the startup, which
        # takes a while on purpose (database, connections)
        self.gui_watchdog = GuiWatchdog(DefaultParams.gui_block_warning, parent=self)
        QTimer.singleShot(5000, self.gui_watchdog.start)
        # logs the memory of the process and the Python objects that grow (memory leaks)
        self.memory_monitor = MemoryMonitor(DefaultParams.memory_log_interval, parent=self)
        QTimer.singleShot(60000, self.memory_monitor.start)
        # DIAGNOSTICS (Preferences > diagnostics): stalls of the process, GUI lags, echo errors, see Utility/Diagnostics.py
        Diagnostics.start()

    def showMigrationError(self):
        """Shows if the old pressure data could not be moved to the new table"""

        if self.database.migration_error:
            showMessageBox(
                None,
                QMessageBox.Icon.Warning,
                'Old pressure data not moved!',
                'The old pressure data is not shown in the History tab, it is unchanged in the database. New readings are logged normally. It is tried again at the next start.',
                self.database.migration_error
            )

    def restorePopouts(self):
        """Pops out the panels that were popped out when the application was closed"""

        popouts = GlobalConf.getPopouts()
        for layout in VBoxTitleLayout.popout_instances:
            if layout.title_str in popouts:
                layout.restorePopout(popouts[layout.title_str])

    def savePopouts(self):
        """Stores which panels are popped out (and where)"""

        GlobalConf.updatePopouts({layout.title_str: layout.popoutGeometry() for layout in VBoxTitleLayout.popout_instances})

    def deviceSettings(self) -> dict:
        """Returns the current values of all devices (stored with every measurement)"""

        control = self.control_window
        settings: dict = {'time': datetime.now().isoformat(timespec='seconds')}

        psu = control.psu_group_vbox
        settings['PSU'] = {
            'connected': psu.connection_row.indicator.value(),
            'channels': {row.name: self.channelSettings(row) for row in psu.channel_rows}
        }

        if control.ebis_enabled:
            ebis = control.ebis_group_vbox
            settings['EBIS'] = {
                'connected': ebis.connection_row.indicator.value(),
                'high_voltage': ebis.indicator_high_voltage.value(),
                'channels': {row.name: self.channelSettings(row) for row in ebis.channel_rows},
                'heating_current_set_A': ebis.spinbox_current_6.value(),
                'heating_current_A': ebis.status_current_6.value,
                'interlock': ebis.interlock.state.text(),
            }

        pressure = control.pressure_group_vbox
        settings['Pressure_mbar'] = pressure.getPressures()
        settings['Pressure_RS485_mbar'] = pressure.rs485.getPressures()

        laser = control.laser_group_vbox
        settings['Laser'] = {
            'connected': laser.connection_row.indicator.value(),
            'shutter_open': laser.indicator_shutter.value(),
            'pulsing': laser.indicator_pulsing.value(),
            'repetition_rate_set_Hz': laser.status_repetition_rate_set.value,
            'repetition_rate_measured_Hz': laser.status_repetition_rate_measured.value,
            'rf_level_percent': laser.status_settings_rflevel.value,
            'pulse_width_fs': laser.status_settings_pulsewidth.value,
        }

        delay_stage = control.delay_stage_group_vbox
        settings['DelayStage'] = {
            'connected': delay_stage.connection_row.indicator.value(),
            'delay_ps': delay_stage.timeForLog(),
            'zero_time_set': delay_stage.zero_set,
        }

        electrometer = self.monitor_window.electrometer_group_vbox
        settings['Electrometer'] = {
            'connected': electrometer.connection_row.indicator.value(),
            'current_A': electrometer.currentForLog(),
            'range': electrometer.combobox_range.getValue(save=True),
            'nplc': electrometer.spinbox_nplc.value(),
        }

        power_meter = self.monitor_window.power_meter_group_vbox
        settings['PowerMeter'] = {
            'connected': power_meter.connection_row.indicator.value(),
            'power_W': power_meter.state_display_parameters[0],
            'wavelength_nm': power_meter.status_wavelength.value,
        }
        return settings

    def updateLegacyPressureAction(self):
        """Shows the menu entry of the old pressure tables if there are some (or if their check is running)"""

        busy = self.legacy_pressure is not None and self.legacy_pressure.isBusy()
        self.action_legacy_pressure.setVisible(bool(self.database.legacyPressureTables()) or busy)

    @staticmethod
    def channelSettings(row: VoltageChannelRow) -> dict:
        """
        Settings of a channel of the PSU or the EBIS for the metadata of a measurement

        :param row: row of the channel in the panel
        """

        return {
            'set_V': row.spinbox_voltage.value(),
            'voltage_V': row.status_voltage.value,
            'current_A': row.status_current.value if row.status_current is not None else None,
            'on': row.indicator.value()
        }

    def updateDatabaseLabels(self):
        """Stores the current labels of the logged columns in the database (only changed labels are written)"""

        pressure = self.control_window.pressure_group_vbox
        self.database.updateLabels(self.database.pressure_table.name, pressure.databaseLabels())
        self.database.updateLabels(self.database.psu_table.name, self.control_window.psu_group_vbox.databaseLabels())
        self.database.updateLabels(self.database.electrometer_table.name, {
            'Current': ('Electrometer Current', 'A'),
            'Zero_Check': ('Electrometer Zero Check', ''),
            'Zero_Check_Current': ('Electrometer Zero Check Current', 'A'),
        })
        self.database.updateLabels(self.database.delay_stage_table.name, {'Delay': ('Delay Stage Delay', 'ps')})
        self.database.updateLabels(self.database.camera_table.name, {
            'Centroid_X': ('Camera Centroid X', 'px'),
            'Centroid_Y': ('Camera Centroid Y', 'px'),
            'FWHM_X': ('Camera FWHM X', 'px'),
            'FWHM_Y': ('Camera FWHM Y', 'px'),
            'Maximum': ('Camera Maximum', ''),
            'Saturation': ('Camera Saturation', '%'),
            'Centroid_X_um': ('Camera Centroid X', 'µm'),
            'Centroid_Y_um': ('Camera Centroid Y', 'µm'),
            'FWHM_X_um': ('Camera FWHM X', 'µm'),
            'FWHM_Y_um': ('Camera FWHM Y', 'µm'),
        })
        self.history_window.updateLabels()

    def editGaugeNames(self):
        """Opens the dialog to assign the readings of the pressure gauges to names"""

        pressure = self.control_window.pressure_group_vbox
        dialog = GaugeNamesDialog(
            self.database,
            pressure.databaseGauges(self.database.getLabels(self.database.pressure_table.name))
        )
        if dialog.exec() == QDialog.DialogCode.Accepted:
            pressure.setGaugeNames(dialog.currentNames())
            self.updateDatabaseLabels()

    def showDatabaseBackups(self):
        """Opens the dialog for the backups of the database (a running backup stays in the dialog when it is closed)"""

        if self.legacy_pressure is not None and self.legacy_pressure.isBusy():
            QMessageBox.information(self, 'Check is running', 'The old pressure tables are being checked/deleted, please wait until it is finished.')
            return
        if self.database_backups is None:
            self.database_backups = DatabaseBackupsDialog(self.database, self.databaseRestored)
        self.database_backups.updateTable()
        self.database_backups.show()
        self.database_backups.raise_()

    def showPressureHistory(self, name: str):
        """Shows the last hour of a pressure gauge in the History tab (click on the small graph of the gauge)"""

        now = datetime.now()
        table_name = self.database.pressure_table.name
        if not self.history_window.showName(table_name, name, now - timedelta(hours=1), now, log_y=True):
            self.writeStatusBar(f'"{name}" has no logged pressures yet')
            return
        self.tabs.setCurrentWidget(self.history_window)
        # the panel may be popped out: bring the main window to the front
        if self.isMinimized():
            self.showNormal()
        self.raise_()
        self.activateWindow()

    def showLegacyPressure(self):
        """Opens the dialog to check and delete the old pressure tables"""

        if self.legacy_pressure is None:
            self.legacy_pressure = LegacyPressureDialog(self.database, self.showDatabaseBackups, self)
        if not self.legacy_pressure.isBusy():
            self.legacy_pressure.showTables()
        self.legacy_pressure.show()
        self.legacy_pressure.raise_()

    def databaseRestored(self, backup: Path, saved_path: Path):
        """
        The database was replaced by a backup

        :param backup: path of the backup
        :param saved_path: path of the database that was used until now
        """

        self.database.insertEvent('Database', 'restored', f'Restored backup "{backup.name}", the previous database is now "{saved_path.name}"')
        self.updateDatabaseLabels()
        self.updateDatabaseSize()
        self.showMigrationError()

    def calibrateDelayStage(self):
        """Opens the dialog to calibrate the delay stage (the panel stays usable, e.g. to switch on the motor)"""

        if self.delay_stage_calibration is None:
            self.delay_stage_calibration = DelayStageCalibrationDialog(self.control_window.delay_stage_group_vbox, self)
        self.delay_stage_calibration.updateLabels()
        self.delay_stage_calibration.show()
        self.delay_stage_calibration.raise_()

    def updateServerStatus(self):
        """Updates the CommandServer status in the status bar"""

        self.label_server_status.setText(self.server.status())

    def updateDatabaseSize(self):
        """Updates the size of the database shown in the menu"""

        size = float(self.database.getSize())
        for unit in ['B', 'kB', 'MB', 'GB', 'TB']:
            if size < 1024 or unit == 'TB':
                break
            size /= 1024
        self.action_database_size.setText(f'Size: {size:.1f} {unit}')

    def logTabs(self):
        """Loggs all tabs"""

        for index in range(self.tabs.count()):
            self.tabs.widget(index).log(self.database)

    def addTab(self, widget: TabWidget, title: str, tooltip: str = ''):
        """
        Add tab

        :param widget: TabWidget to add in new tab
        :param title: title of tab
        :param tooltip: tooltip of tab
        """

        index = self.tabs.addTab(widget, title)
        if tooltip:
            self.tabs.setTabToolTip(index, tooltip)
        self.tabs.setCurrentIndex(0)

    def tabChanged(self, index: int):
        """
        Called when tab is changed

        :param index: index of active tab
        """

        tab_widget = self.tabs.widget(index)

    def writeStatusBar(self, msg: str, visible_time: int = 3000):
        """
        Write to status bar

        :param msg: new text of status bar
        :param visible_time: (optional) time in ms until status bar is cleared again. If 0, then message will stay persistent
        """

        self.statusBar().showMessage(msg, visible_time)

    def writeWindowTitleTab(self, index: int):
        """
        Writes title to main window based on index of tab

        :param: index: index of tab
        """

        self.setWindowTitle(self.tabs.tabText(index))

    def closeEvent(self, event: QCloseEvent):
        """
        Executed when close button is pressed

        :param event: close event
        """

        if self.database_backups is not None and self.database_backups.isBusy():
            answer = QMessageBox.question(self, 'Backup is running', 'A database backup is running. Stop it and close the program?')
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            self.database_backups.cancelAndWait()
        if self.legacy_pressure is not None and self.legacy_pressure.isBusy():
            # only reads or one transaction: stopping it changes nothing
            self.legacy_pressure.cancelAndWait()

        # closing takes a while (connections, database): not a block to report
        self.gui_watchdog.stop()
        self.memory_monitor.stop()
        # DIAGNOSTICS (Preferences > diagnostics)
        Diagnostics.stop()

        # show splash screen while shutting down
        splash = createSplashScreen('shutting down...')
        splash.show()
        QApplication.processEvents()

        # must be stored before the tabs (and with them the popped out panels) are closed
        self.savePopouts()

        # send closing signal to all tabs
        for index in range(self.tabs.count()):
            self.tabs.widget(index).close()

        center = (int(self.pos().x() + self.width() / 2), int(self.pos().y() + self.height() / 2))
        dimensions = (self.width(), self.height())
        if self.isMaximized():
            dimensions = (GlobalConf.window_maximized_value, GlobalConf.window_maximized_value)

        GlobalConf.updateWindowSizeCenter(*dimensions, *center)

        if self.database_backups is not None:
            self.database_backups.close()
        if self.legacy_pressure is not None:
            self.legacy_pressure.close()

        self.database.close()
        self.server.stopServer()

        GlobalConf.logger.info('Shutting down')

        splash.close()
        event.accept()
