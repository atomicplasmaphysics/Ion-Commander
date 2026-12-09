from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QGroupBox, QMessageBox


from Config.GlobalConf import GlobalConf, DefaultParams
from Config.StylesConf import Colors

from DB.db import DB

from Socket.CommandServer import DeviceMonacoWrapper

from Utility.Layouts import (
    InsertingGridLayout, IndicatorLed, LedButton, ErrorTable, DoubleSpinBox, SpinBox, ComboBox, DisplayLabel,
    SpinBoxRange, ConnectionRow
)
from Utility.AutoReconnect import AutoReconnect, EventLog
from Utility.Dialogs import IPDialog, showMessageBox
from Utility.Functions import getPrefix, getSignificantDigits, getIntIfInt

from Connection.Telnet import TELNET_ERRORS
from Connection.Monaco import MonacoConnection
from Connection.Threaded import ThreadedDummyConnection, ThreadedConnection

from Windows.LaserHistory import LaserHistoryDialog, sessionsSummary


class LaserVBoxLayout(QVBoxLayout):
    """Panel of the Coherent Monaco laser: connection, status, chiller, faults and settings"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        # Local variables
        self.ip = DefaultParams.laser_ip
        self.port = DefaultParams.laser_port

        self.update_timer = QTimer()
        self.update_timer.timeout.connect(self.updateLoop)
        self.update_timer.setInterval(DefaultParams.update_timer_time)
        self.update_timer.start()

        self.active_message_box = False

        # automatic reconnect after a lost connection (longer interval, a failing attempt blocks up to the timeout)
        self.last_port: tuple[tuple[int, int, int, int], int] | None = None
        self.auto_reconnect = AutoReconnect('Laser', self.reconnect, interval=DefaultParams.reconnect_interval_time_laser)
        self.combobox_message_box_warning = True

        # active fault and warning codes of the last reading {code: (type, description)}, to log changes as events
        self.active_faults: dict[int, tuple[str, str]] = {}
        self.active_warnings: dict[int, tuple[str, str]] = {}
        # last known key switch, shutter, pulsing and system state, to log changes as events (empty after connecting)
        self.laser_states: dict[str, object] = {}
        # the connections of the laser (?SESSIONS) are read every <sessions_every> updates
        self.sessions_every = 10
        self.sessions_counter = 0
        self.history_dialog: LaserHistoryDialog | None = None

        self.device_wrapper = DeviceMonacoWrapper()
        self.connection: None | MonacoConnection = None
        self.device_wrapper.threaded_connection = ThreadedDummyConnection()

        self.chiller_temperature_low = DefaultParams.laser_chiller_temperature_low
        self.chiller_temperature_high = DefaultParams.laser_chiller_temperature_high
        self.chiller_flow_low = DefaultParams.laser_chiller_flow_low
        self.chiller_flow_high = DefaultParams.laser_chiller_flow_high
        self.chiller_pressure_low = DefaultParams.laser_chiller_pressure_low
        self.chiller_pressure_high = DefaultParams.laser_chiller_pressure_high
        self.baseplate_temperature_off = DefaultParams.laser_baseplate_temperature_off
        self.baseplate_temperature_on = DefaultParams.laser_baseplate_temperature_on

        self.energy_total = 40000
        self.amplifiers: list[tuple[tuple[float, int], float]] = [
            ((200, 5), 40),
            ((250, 4), 40),
            ((330, 3), 40),
            ((500, 2), 40),
            ((1000, 1), 40),
            ((1000, 5), 8),
            ((1000, 10), 4),
            ((1000, 15), 2.7),
            ((1000, 20), 2),
            ((2000, 1), 20),
            ((4000, 1), 10),
            ((10000, 1), 4),
            ((50000, 1), 0.8)
        ]
        self.amplifier_repetition_rate = 1
        # settings of the amplifier (?SET) for the database: MRR in kHz, repetition rate divisor, seeder bursts
        # (None until they are read, stored as NULL)
        self.state_mrr_setting: float | None = None
        self.state_rrd_setting: int | None = None
        self.state_sb_setting: int | None = None

        # Connection Group Box
        self.connection_group_box = QGroupBox('Connection and Status')
        self.addWidget(self.connection_group_box)

        self.connection_hbox = QHBoxLayout()
        self.connection_hbox.setAlignment(Qt.AlignmentFlag.AlignLeft)
        self.connection_group_box.setLayout(self.connection_hbox)

        self.connection_grid = InsertingGridLayout()
        self.connection_hbox.addLayout(self.connection_grid)

        # Connection
        self.connection_row = ConnectionRow('the laser', self.manualConnect, settings=self.connectionPreferences)
        self.connection_row.button_settings.setToolTip('Set IP address and port of the laser')
        # the status in the column of the states below (key switch, shutter, ...)
        self.connection_grid.addWidgets(
            self.connection_row.label,
            self.connection_row.indicator,
            self.connection_row.status,
            self.connection_row.button,
            self.connection_row.button_settings,
            self.connection_row.reading_age
        )

        # Key-switch
        self.label_key_switch = QLabel('Key-Switch')
        self.indicator_key_switch = IndicatorLed()
        self.indicator_key_switch.setToolTip('Green if the key switch of the laser is on')
        self.status_key_switch = QLabel('Key off')
        self.connection_grid.addWidgets(
            self.label_key_switch,
            self.indicator_key_switch,
            self.status_key_switch
        )

        # Shutter
        self.label_shutter = QLabel('Shutter')
        self.indicator_shutter = LedButton()
        self.indicator_shutter.setToolTip('Green if the shutter is open. Click to open/close the shutter')
        self.indicator_shutter.clicked.connect(lambda: self.setShutter(not self.indicator_shutter.value()))
        self.status_shutter = QLabel('Closed')
        self.connection_grid.addWidgets(
            self.label_shutter,
            self.indicator_shutter,
            self.status_shutter
        )

        # Pulsing
        self.label_pulsing = QLabel('Pulsing')
        self.indicator_pulsing = LedButton()
        self.indicator_pulsing.setToolTip('Green if pulsing is on. Click to switch pulsing on/off')
        self.indicator_pulsing.clicked.connect(lambda: self.setPulsing(not self.indicator_pulsing.value()))
        self.status_pulsing = QLabel('Off')
        self.connection_grid.addWidgets(
            self.label_pulsing,
            self.indicator_pulsing,
            self.status_pulsing
        )

        # System status
        self.label_system_status = QLabel('System')
        self.state_system_status = 0
        self.indicator_system_status = LedButton()
        self.indicator_system_status.setToolTip('Green if the laser is running. Click to start/stop the laser (takes a while)')
        self.indicator_system_status.clicked.connect(lambda: self.setSystem(not self.indicator_system_status.value()))
        self.status_system_status = QLabel('Standby')
        self.connection_grid.addWidgets(
            self.label_system_status,
            self.indicator_system_status,
            (self.status_system_status, 4)
        )

        # Chiller Group Box
        self.chiller_group_box = QGroupBox('Chiller')
        self.addWidget(self.chiller_group_box)

        self.chiller_hbox = QHBoxLayout()
        self.chiller_hbox.setAlignment(Qt.AlignmentFlag.AlignLeft)
        self.chiller_group_box.setLayout(self.chiller_hbox)

        self.chiller_grid = InsertingGridLayout()
        self.chiller_hbox.addLayout(self.chiller_grid)

        # Chiller Temperature
        self.label_chiller_temperature = QLabel('Temp.')
        self.indicator_chiller_temperature = IndicatorLed()
        self.indicator_chiller_temperature.setToolTip('Green if the chiller temperature is within the limits')
        self.status_chiller_temperature = DisplayLabel(
            value=0,
            target_value=0,
            deviation=0.5,
            unit='°C',
            alignment_flag=Qt.AlignmentFlag.AlignLeft
        )
        self.status_chiller_temperature.setToolTip('Chiller temperature')

        # Baseplate Temperature
        self.label_baseplate_temperature = QLabel('Baseplate')
        self.status_baseplate_temperature = DisplayLabel(
            value=0,
            target_value=0,
            deviation=0.5,
            unit='°C',
            alignment_flag=Qt.AlignmentFlag.AlignLeft
        )
        self.status_baseplate_temperature.setToolTip('Temperature of the laser baseplate')

        self.chiller_grid.addWidgets(
            self.label_chiller_temperature,
            self.indicator_chiller_temperature,
            self.status_chiller_temperature,
            self.label_baseplate_temperature,
            None,
            self.status_baseplate_temperature
        )

        # Chiller Flow
        self.label_chiller_flow = QLabel('Flow')
        self.indicator_chiller_flow = IndicatorLed()
        self.indicator_chiller_flow.setToolTip('Green if the chiller flow is within the limits')
        self.status_chiller_flow = DisplayLabel(
            value=0,
            target_value=0,
            deviation=0.3,
            unit='lpm',
            decimals=1,
            alignment_flag=Qt.AlignmentFlag.AlignLeft
        )
        self.status_chiller_flow.setToolTip('Chiller flow in liters per minute')

        # Chiller Pressure
        self.label_chiller_pressure = QLabel('Pressure')
        self.indicator_chiller_pressure = IndicatorLed()
        self.indicator_chiller_pressure.setToolTip('Green if the chiller pressure is within the limits')
        # ?CHP has no unit in the manual (1297688, table 7-2): 20 with the limits 3 and 35 only fits psi (1.4 bar)
        self.status_chiller_pressure = DisplayLabel(
            value=0,
            target_value=0,
            deviation=5,
            unit='psi',
            decimals=1,
            alignment_flag=Qt.AlignmentFlag.AlignLeft
        )
        self.status_chiller_pressure.setToolTip('Chiller pressure (?CHP, most likely psi: the unit is not given in the Monaco manual), green within the limits of the laser (?CHPL/?CHPH)')

        self.chiller_grid.addWidgets(
            self.label_chiller_flow,
            self.indicator_chiller_flow,
            self.status_chiller_flow,
            self.label_chiller_pressure,
            self.indicator_chiller_pressure,
            self.status_chiller_pressure,
        )

        # Chiller Service
        self.label_chiller_service = QLabel('Service')
        self.indicator_chiller_service = IndicatorLed()
        self.indicator_chiller_service.setToolTip('Green if the chiller service is not due')
        self.status_chiller_service = DisplayLabel(
            value=0,
            target_value=182,
            deviation=182,
            unit='days',
            decimals=0,
            alignment_flag=Qt.AlignmentFlag.AlignLeft
        )
        self.status_chiller_service.setToolTip('Days until the next chiller service')
        self.button_clear_chiller_service = QPushButton('Serviced')
        self.button_clear_chiller_service.setToolTip('Confirm that the chiller was serviced (coolant changed) - resets the service timer')
        self.button_clear_chiller_service.pressed.connect(self.setChillerServiced)
        self.chiller_grid.addWidgets(
            self.label_chiller_service,
            self.indicator_chiller_service,
            self.status_chiller_service,
            self.button_clear_chiller_service
        )

        # Faults Group Box
        self.faults_group_box = QGroupBox('Faults')
        self.addWidget(self.faults_group_box)

        self.faults_vbox = QVBoxLayout()
        self.faults_group_box.setLayout(self.faults_vbox)

        self.faults_hbox = QHBoxLayout()
        self.faults_hbox.setAlignment(Qt.AlignmentFlag.AlignLeft)
        self.faults_vbox.addLayout(self.faults_hbox)

        self.faults_grid = InsertingGridLayout()
        self.faults_hbox.addLayout(self.faults_grid)

        # System faults
        self.button_system_faults = QPushButton('Clear')
        self.button_system_faults.setToolTip('Acknowledge and clear the faults (the laser returns to ready if the cause is gone)')
        self.button_system_faults.pressed.connect(self.clearFaults)
        self.indicator_system_faults = IndicatorLed(on_color=Colors.color_red, off_color=Colors.color_green)
        self.indicator_system_faults.setToolTip('Red if there are faults or warnings')
        self.status_system_faults = QLabel('No faults')
        self.faults_grid.addWidgets(
            self.button_system_faults,
            self.indicator_system_faults,
            self.status_system_faults
        )

        # fault/warning history and connections of the laser (only read)
        self.button_history = QPushButton('History...')
        self.button_history.setToolTip('Fault history, warning history and active connections of the laser (?FH, ?WH, ?SESSIONS), only read')
        self.button_history.pressed.connect(self.showHistory)
        self.indicator_sessions = IndicatorLed(on_color=Colors.color_yellow, off_color=Colors.color_green)
        self.indicator_sessions.setToolTip('Yellow if another connection than this program has the control of the laser')
        self.status_sessions = QLabel('')
        self.status_sessions.setToolTip(f'Active connections of the laser (?SESSIONS, read every {self.sessions_every} updates).\nOnly one connection has the control: a stale session (e.g. USB of the Coherent software) with the control\ncan block commands of this program.')
        self.faults_grid.addWidgets(
            self.button_history,
            self.indicator_sessions,
            self.status_sessions
        )

        # System faults table
        self.table_system_faults = ErrorTable()
        self.faults_vbox.addWidget(self.table_system_faults)

        # Settings Group Box
        self.settings_group_box = QGroupBox('Settings')
        self.addWidget(self.settings_group_box)

        self.settings_hbox = QHBoxLayout()
        self.settings_hbox.setAlignment(Qt.AlignmentFlag.AlignLeft)
        self.settings_group_box.setLayout(self.settings_hbox)

        self.settings_grid = InsertingGridLayout()
        self.settings_hbox.addLayout(self.settings_grid)

        # Amplifier Settings
        self.combobox_settings_amplifier = ComboBox()
        self.combobox_settings_amplifier.setToolTip('Amplifier repetition rate and number of seeder bursts')
        self.combobox_settings_amplifier.currentIndexChanged.connect(self.setAmplifier)
        self.settings_grid.addWidgets(
            QLabel('Amplifier'),
            (self.combobox_settings_amplifier, 2)
        )

        # Repetition Rate Settings
        self.spinbox_repetition_rate = DoubleSpinBox(
            default=100,
            step_size=0.00001,
            input_range=SpinBoxRange.ZERO_INF,
            buttons=False
        )
        self.spinbox_repetition_rate.setToolTip('Wanted output repetition rate (is set via the repetition rate divisor)')
        self.spinbox_repetition_rate.editingFinished.connect(self.checkOutputFrequency)
        self.combobox_repetition_rate_unit = ComboBox(
            default=1,
            entries=['kHz', 'Hz', 'mHz'],
            entries_save=[1000, 1, 0.001]
        )
        self.combobox_repetition_rate_unit.setToolTip('Unit of the wanted repetition rate')
        self.combobox_repetition_rate_unit.currentIndexChanged.connect(self.checkOutputFrequency)
        self.button_repetition_rate = QPushButton('Set')
        self.button_repetition_rate.setToolTip('Set the output repetition rate')
        self.button_repetition_rate.clicked.connect(self.setOutputFrequency)
        self.settings_grid.addWidgets(
            QLabel('Rep. Rate'),
            self.spinbox_repetition_rate,
            self.combobox_repetition_rate_unit,
            self.button_repetition_rate
        )

        self.settings_grid.addWidgets(
            None,
            QLabel('Set'),
            QLabel('Divisor'),
            QLabel('Measured')
        )

        self.status_repetition_rate_set = DisplayLabel(
            value=0,
            target_value=0,
            deviation=1,
            deviation_percent=True,
            unit='Hz',
            enable_prefix=True,
            alignment_flag=Qt.AlignmentFlag.AlignLeft
        )
        self.status_repetition_rate_set.setToolTip('Output repetition rate set in the laser')
        self.status_repetition_rate_divisor = DisplayLabel(
            value=0,
            target_value=-1,
            color_bad=Colors.app_background_event,
            deviation=1,
            decimals=0,
            tooltip=False,
            alignment_flag=Qt.AlignmentFlag.AlignLeft
        )
        self.status_repetition_rate_divisor.setToolTip('Repetition rate divisor (amplifier repetition rate / output repetition rate)')
        self.status_repetition_rate_measured = DisplayLabel(
            value=0,
            target_value=0,
            deviation=1,
            deviation_percent=True,
            unit='Hz',
            enable_prefix=True,
            alignment_flag=Qt.AlignmentFlag.AlignLeft
        )
        self.status_repetition_rate_measured.setToolTip('Output repetition rate reported by the laser (?RR, 0 while the laser is not running)')

        self.settings_grid.addWidgets(
            None,
            self.status_repetition_rate_set,
            self.status_repetition_rate_divisor,
            self.status_repetition_rate_measured
        )

        # RF Level Settings
        self.spinbox_settings_rflevel = DoubleSpinBox(
            default=0,
            step_size=0.1,
            input_range=(0, 100),
            decimals=1,
            buttons=False
        )
        self.spinbox_settings_rflevel.setToolTip('RF level in % (output power, press enter to apply)')
        self.spinbox_settings_rflevel.editingFinished.connect(self.setRFLevel)
        self.status_settings_rflevel = DisplayLabel(
            value=0,
            target_value=0,
            deviation=0.1,
            decimals=1,
            unit='%',
            enable_prefix=False,
            alignment_flag=Qt.AlignmentFlag.AlignLeft
        )
        self.status_settings_rflevel.setToolTip('RF level set in the laser')
        self.settings_grid.addWidgets(
            QLabel('RF Level [%]'),
            self.spinbox_settings_rflevel,
            self.status_settings_rflevel
        )

        # Pulse Width Settings
        self.spinbox_settings_pulsewidth = SpinBox(default=276, step_size=1, input_range=(276, 10000), buttons=False)
        self.spinbox_settings_pulsewidth.setToolTip('Pulse width in fs (press enter to apply)')
        self.spinbox_settings_pulsewidth.editingFinished.connect(self.setPulseLength)
        self.status_settings_pulsewidth = DisplayLabel(
            value=0,
            target_value=0,
            deviation=1,
            decimals=0,
            unit='fs',
            enable_prefix=False,
            alignment_flag=Qt.AlignmentFlag.AlignLeft
        )
        self.status_settings_pulsewidth.setToolTip('Pulse width set in the laser')
        self.settings_grid.addWidgets(
            QLabel('Pulse Width [fs]'),
            self.spinbox_settings_pulsewidth,
            self.status_settings_pulsewidth
        )

        self.reset()

        last_connection = GlobalConf.getConnection('laser')
        if all([True if elem > 0 else False for elem in last_connection]):
            self.ip = (
                last_connection[0],
                last_connection[1],
                last_connection[2],
                last_connection[3]
            )
            self.port = last_connection[4]
            self.connect(self.ip, self.port, False)

    def updateLoop(self):
        """Called by timer; Updates actual voltages"""

        self.connection_row.reading_age.setAge(
            self.device_wrapper.threaded_connection.secondsSinceLastResult(),
            self.connection_row.indicator.value()
        )

        if not self.checkConnection(False):
            return

        def keyOn(state: int):
            """Shows the state of the key switch"""

            if not isinstance(state, int) or state == -1:
                GlobalConf.logger.error(f'State for Key must be <int> and not -1, got {type(state)} with value "{state}"')
                return

            state = bool(state)
            self.indicator_key_switch.setValue(state)
            self.status_key_switch.setText('Key on' if state else 'Key off')
            self.logStateChange('key', state, ('key_on', 'Key switch on'), ('key_off', 'Key switch off'))

        self.device_wrapper.threaded_connection.callback(
            keyOn,
            self.device_wrapper.threaded_connection.kGet()
        )

        def shutterOn(state: int):
            """Shows if the shutter is open"""

            if not isinstance(state, int) or state == -1:
                GlobalConf.logger.error(f'State for Shutter must be <int> and not -1, got {type(state)} with value "{state}"')
                return

            state = bool(state)
            self.indicator_shutter.setValue(state)
            self.status_shutter.setText('Open' if state else 'Closed')
            self.logStateChange('shutter', state, ('shutter_opened', 'Shutter opened'), ('shutter_closed', 'Shutter closed'))

        self.device_wrapper.threaded_connection.callback(
            shutterOn,
            self.device_wrapper.threaded_connection.sGet()
        )

        def pulsingOn(state: int):
            """Shows if the laser is pulsing"""

            if not isinstance(state, int) or state == -1:
                GlobalConf.logger.error(f'State for Pulsing must be <int> and not -1, got {type(state)} with value "{state}"')
                return

            state = bool(state)
            self.indicator_pulsing.setValue(state)
            self.status_pulsing.setText('On' if state else 'Off')
            self.logStateChange('pulsing', state, ('pulsing_on', 'Pulsing on'), ('pulsing_off', 'Pulsing off'))

        self.device_wrapper.threaded_connection.callback(
            pulsingOn,
            self.device_wrapper.threaded_connection.pcGet()
        )

        def systemStatus(l_info: tuple[str, bool, int]):
            """Shows the system state"""

            if not isinstance(l_info, tuple) or len(l_info) != 3:
                GlobalConf.logger.error(f'State of System must be <tuple> with length 3, got {type(l_info)} with value "{l_info}')
                return

            self.indicator_system_status.setValue(l_info[1])
            self.status_system_status.setText(l_info[0])
            self.status_baseplate_temperature.setTargetValue(self.baseplate_temperature_on if l_info[1] else self.baseplate_temperature_off)
            self.state_system_status = l_info[2]
            self.logSystemState(str(l_info[0]), l_info[2])

        self.device_wrapper.threaded_connection.callback(
            systemStatus,
            self.device_wrapper.threaded_connection.lGetInfo()
        )

        def chillerTemperature(temperature: float):
            """Shows the chiller temperature"""

            if (not isinstance(temperature, float) and not isinstance(temperature, int)) or temperature == -1:
                GlobalConf.logger.error(f'Chiller temperature must be <float> and not -1, got {type(temperature)} with value "{temperature}"')
                return

            self.status_chiller_temperature.setValue(temperature)
            self.indicator_chiller_temperature.setValue(self.chiller_temperature_low <= temperature <= self.chiller_temperature_high)

        self.device_wrapper.threaded_connection.callback(
            chillerTemperature,
            self.device_wrapper.threaded_connection.chtGet()
        )

        def chillerSetPoint(temperature: float):
            """Shows the set point of the chiller temperature"""

            if (not isinstance(temperature, float) and not isinstance(temperature, int)) or temperature == -1:
                GlobalConf.logger.error(f'Chiller temperature must be <float> and not -1, got {type(temperature)} with value "{temperature}"')
                return

            self.status_chiller_temperature.setTargetValue(temperature)

        self.device_wrapper.threaded_connection.callback(
            chillerSetPoint,
            self.device_wrapper.threaded_connection.chstGet()
        )

        def baseplateTemperature(temperature: float):
            """Shows the baseplate temperature"""

            if (not isinstance(temperature, float) and not isinstance(temperature, int)) or temperature == -1:
                GlobalConf.logger.error(f'Baseplate temperature must be <float> and not -1, got {type(temperature)} with value "{temperature}"')
                return

            self.status_baseplate_temperature.setValue(temperature)

        self.device_wrapper.threaded_connection.callback(
            baseplateTemperature,
            self.device_wrapper.threaded_connection.btGet()
        )

        def chillerFlow(flow: float):
            """Shows the chiller flow"""

            if (not isinstance(flow, float) and not isinstance(flow, int)) or flow == -1:
                GlobalConf.logger.error(f'Chiller flow must be <float> and not -1, got {type(flow)} with value "{flow}"')
                return

            self.status_chiller_flow.setValue(flow)
            self.status_chiller_flow.setTargetValue((self.chiller_flow_high + self.chiller_flow_low) / 2)
            self.indicator_chiller_flow.setValue(self.chiller_flow_low <= flow <= self.chiller_flow_high)

        self.device_wrapper.threaded_connection.callback(
            chillerFlow,
            self.device_wrapper.threaded_connection.chfGet()
        )
        
        def chillerPressure(pressure: float):
            """Shows the chiller pressure in psi"""

            if (not isinstance(pressure, float) and not isinstance(pressure, int)) or pressure == -1:
                GlobalConf.logger.error(f'Chiller pressure must be <float> and not -1, got {type(pressure)} with value "{pressure}"')
                return

            # no set point: green in the middle of the limits, red at the limits
            self.status_chiller_pressure.setDeviation(max(0., (self.chiller_pressure_high - self.chiller_pressure_low) / 2))
            self.status_chiller_pressure.setTargetValue((self.chiller_pressure_high + self.chiller_pressure_low) / 2)
            self.status_chiller_pressure.setValue(pressure)
            self.status_chiller_pressure.setToolTip(f'Chiller pressure {pressure:g} psi = {pressure * 0.0689476:.2f} bar (?CHP, the unit is not given in the Monaco manual, psi fits the values), limits of the laser {self.chiller_pressure_low:g} to {self.chiller_pressure_high:g}')
            self.indicator_chiller_pressure.setValue(self.chiller_pressure_low <= pressure <= self.chiller_pressure_high)

        self.device_wrapper.threaded_connection.callback(
            chillerPressure,
            self.device_wrapper.threaded_connection.chpGet()
        )

        def chillerService(hours: float):
            """Shows the remaining time until the chiller service"""

            if (not isinstance(hours, float) and not isinstance(hours, int)) or hours == -1:
                GlobalConf.logger.error(f'Chiller service time must be <float> and not -1, got {type(hours)} with value "{hours}"')
                return

            self.status_chiller_service.setValue(hours / 24)
            self.indicator_chiller_service.setValue(hours <= 0)

        self.device_wrapper.threaded_connection.callback(
            chillerService,
            self.device_wrapper.threaded_connection.chservicehrsremGet()
        )

        def faultsTable(faults: tuple[dict[int, tuple[str, str]], dict[int, tuple[str, str]]]):
            """Shows the active faults and warnings"""

            if not isinstance(faults, tuple) or not len(faults) == 2:
                GlobalConf.logger.error(f'Faults must be tuple of two <dict>, got {type(faults)}')
                return

            if not isinstance(faults[0], dict) or not isinstance(faults[1], dict):
                GlobalConf.logger.error(f'Faults must be tuple of two <dict>, got ({type(faults[0])}, {type(faults[1])})')
                return

            self.logFaults(faults)
            self.table_system_faults.resetTable()

            for faults_i in faults:
                for fault, fault_info in faults_i.items():
                    if not isinstance(fault, int) and not isinstance(fault_info, tuple) and len(fault_info) == 2:
                        GlobalConf.logger.error(f'Fault key must be <int>, got {type(fault)}, Fault Info must be <tuple> of length 2, got {type(fault_info)} with value "{fault_info}"')
                        return

                    self.table_system_faults.insertError(fault, fault_info[0], fault_info[1])

            if len(faults[0]) == 0:
                self.indicator_system_faults.setValue(False)
                self.status_system_faults.setText('No faults')
            else:
                self.indicator_system_faults.setValue(True)
                self.status_system_faults.setText('Faults occurred')

        self.device_wrapper.threaded_connection.callback(
            faultsTable,
            self.device_wrapper.threaded_connection.fwGetInfo()
        )

        # connections of the laser (not at every update)
        if self.sessions_counter % self.sessions_every == 0:
            self.device_wrapper.threaded_connection.callback(
                self.showSessions,
                self.device_wrapper.threaded_connection.sessionsGet()
            )
        self.sessions_counter += 1

        def settings(params: tuple[float, int, int, int]):
            """
            Shows the settings of the amplifier

            :param params: (MRR: amplifier repetition rate in kHz, PW: pulse width in fs, RRD: repetition rate divisor,
                           SB: number of seeder bursts)
            """

            if not isinstance(params, tuple) or len(params) != 4:
                GlobalConf.logger.error(f'Settings parameter must be <tuple> with length 4, got {type(params)} with value "{params}"')
                return

            self.setComboboxAmplifier(params[0], params[3])
            if params[0] != self.amplifier_repetition_rate:
                self.amplifier_repetition_rate = params[0]
            self.status_repetition_rate_divisor.setValue(params[2])
            self.status_settings_pulsewidth.setValue(int(params[1]))

            self.state_mrr_setting = params[0]
            self.state_rrd_setting = params[2]
            self.state_sb_setting = params[3]

            if params[2] < 1:
                GlobalConf.logger.error(f'Repetition rate divisor must be at least 1, got {params[2]}')
                return
            # MRR in kHz, the output repetition rate in Hz
            self.status_repetition_rate_set.setValue(params[0] * 1000 / params[2])
            self.status_repetition_rate_measured.setTargetValue(params[0] * 1000 / params[2])

        self.device_wrapper.threaded_connection.callback(
            settings,
            self.device_wrapper.threaded_connection.setGet()
        )

        def outputFrequency(frequency: float):
            """Shows the output repetition rate of the laser in Hz (?RR, 0 while the laser is not running)"""

            if (not isinstance(frequency, float) and not isinstance(frequency, int)) or frequency == -1:
                GlobalConf.logger.error(f'Output frequency must be <float> and not -1, got {type(frequency)} with value "{frequency}"')
                return

            self.status_repetition_rate_measured.setValue(frequency)

        self.device_wrapper.threaded_connection.callback(
            outputFrequency,
            self.device_wrapper.threaded_connection.rrGet()
        )

        def rfLevel(level: float):
            """Shows the RF level"""

            if (not isinstance(level, float) and not isinstance(level, int)) or level == -1:
                GlobalConf.logger.error(f'RF Level must be <float> and not -1, got {type(level)} with value "{level}"')
                return

            self.status_settings_rflevel.setValue(level)

        self.device_wrapper.threaded_connection.callback(
            rfLevel,
            self.device_wrapper.threaded_connection.rlGet()
        )

    def updateAllValues(self):
        """Updates all values"""

        if not self.checkConnection(False):
            return

        def setChillerTemperatureLow(temperature: float):
            """Takes the lower limit of the chiller temperature from the laser"""

            if (not isinstance(temperature, float) and not isinstance(temperature, int)) or temperature == -1:
                GlobalConf.logger.error(f'Chiller temperature low must be <float> and not -1, got {type(temperature)} with value "{temperature}"')
                return

            self.chiller_temperature_low = temperature

        self.device_wrapper.threaded_connection.callback(
            setChillerTemperatureLow,
            self.device_wrapper.threaded_connection.chtlGet()
        )

        def setChillerTemperatureHigh(temperature: float):
            """Takes the upper limit of the chiller temperature from the laser"""

            if (not isinstance(temperature, float) and not isinstance(temperature, int)) or temperature == -1:
                GlobalConf.logger.error(f'Chiller temperature high must be <float> and not -1, got {type(temperature)} with value "{temperature}"')
                return

            self.chiller_temperature_high = temperature

        self.device_wrapper.threaded_connection.callback(
            setChillerTemperatureHigh,
            self.device_wrapper.threaded_connection.chthGet()
        )

        def setChillerFlowLow(flow: float):
            """Takes the lower limit of the chiller flow from the laser"""

            if (not isinstance(flow, float) and not isinstance(flow, int)) or flow == -1:
                GlobalConf.logger.error(f'Chiller flow low must be <float> and not -1, got {type(flow)} with value "{flow}"')
                return

            self.chiller_flow_low = flow

        self.device_wrapper.threaded_connection.callback(
            setChillerFlowLow,
            self.device_wrapper.threaded_connection.chflGet()
        )

        def setChillerFlowHigh(flow: float):
            """Takes the upper limit of the chiller flow from the laser"""

            if (not isinstance(flow, float) and not isinstance(flow, int)) or flow == -1:
                GlobalConf.logger.error(f'Chiller flow high must be <float> and not -1, got {type(flow)} with value "{flow}"')
                return

            self.chiller_flow_high = flow

        self.device_wrapper.threaded_connection.callback(
            setChillerFlowHigh,
            self.device_wrapper.threaded_connection.chfhGet()
        )
        
        def setChillerPressureLow(pressure: float):
            """Takes the lower limit of the chiller pressure from the laser"""

            if (not isinstance(pressure, float) and not isinstance(pressure, int)) or pressure == -1:
                GlobalConf.logger.error(f'Chiller pressure low must be <float> and not -1, got {type(pressure)} with value "{pressure}"')
                return

            self.chiller_pressure_low = pressure

        self.device_wrapper.threaded_connection.callback(
            setChillerPressureLow,
            self.device_wrapper.threaded_connection.chplGet()
        )

        def setChillerPressureHigh(pressure: float):
            """Takes the upper limit of the chiller pressure from the laser"""

            if (not isinstance(pressure, float) and not isinstance(pressure, int)) or pressure == -1:
                GlobalConf.logger.error(f'Chiller pressure high must be <float> and not -1, got {type(pressure)} with value "{pressure}"')
                return

            self.chiller_pressure_high = pressure

        self.device_wrapper.threaded_connection.callback(
            setChillerPressureHigh,
            self.device_wrapper.threaded_connection.chphGet()
        )

        def rfLevel(level: float):
            """Shows the RF level"""

            if (not isinstance(level, float) and not isinstance(level, int)) or level == -1:
                GlobalConf.logger.error(f'RF Level must be <float> and not -1, got {type(level)} with value "{level}"')
                return

            self.status_settings_rflevel.setValue(level)
            self.status_settings_rflevel.setTargetValue(level)
            self.spinbox_settings_rflevel.setValue(level)

        self.device_wrapper.threaded_connection.callback(
            rfLevel,
            self.device_wrapper.threaded_connection.rlGet()
        )

        def settings(params: tuple[float, int, int, int]):
            """
            Shows the settings of the amplifier

            :param params: (MRR: amplifier repetition rate in kHz, PW: pulse width in fs, RRD: repetition rate divisor,
                           SB: number of seeder bursts)
            """

            if not isinstance(params, tuple) or len(params) != 4:
                GlobalConf.logger.error(f'Settings parameter must be <tuple> with length 4, got {type(params)} with value "{params}"')
                return

            self.setComboboxAmplifier(params[0], params[3])
            if params[0] != self.amplifier_repetition_rate:
                self.amplifier_repetition_rate = params[0]
            self.status_repetition_rate_divisor.setValue(params[2])
            self.status_settings_pulsewidth.setValue(int(params[1]))
            self.status_settings_pulsewidth.setTargetValue(int(params[1]))
            self.spinbox_settings_pulsewidth.setValue(int(params[1]))

            self.state_mrr_setting = params[0]
            self.state_rrd_setting = params[2]
            self.state_sb_setting = params[3]

            if params[2] < 1:
                GlobalConf.logger.error(f'Repetition rate divisor must be at least 1, got {params[2]}')
                return
            # MRR in kHz, the output repetition rate in Hz
            rep_rate = params[0] * 1000 / params[2]
            self.status_repetition_rate_set.setValue(rep_rate)
            self.status_repetition_rate_measured.setTargetValue(rep_rate)

            if int(rep_rate // 1000) > 0:
                self.spinbox_repetition_rate.setValue(rep_rate / 1000)
                self.combobox_repetition_rate_unit.setCurrentIndex(0)
            elif int(rep_rate) > 0:
                self.spinbox_repetition_rate.setValue(rep_rate)
                self.combobox_repetition_rate_unit.setCurrentIndex(1)
            else:
                self.spinbox_repetition_rate.setValue(rep_rate * 1000)
                self.combobox_repetition_rate_unit.setCurrentIndex(2)

            self.checkOutputFrequency()

        self.device_wrapper.threaded_connection.callback(
            settings,
            self.device_wrapper.threaded_connection.setGet()
        )

        self.updateLoop()

    def setShutter(self, state: bool):
        """
        Sets the shutter

        :param state: new state of shutter
        """

        if not self.checkConnection() or not self.checkKeySwitch():
            return

        if state:
            if self.active_message_box:
                return
            self.active_message_box = True
            _, result = showMessageBox(
                None,
                QMessageBox.Icon.Information,
                'Open shutter',
                'Are you shure you want to open the shutter?',
                standard_buttons=QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel
            )
            self.active_message_box = False
            if result == QMessageBox.StandardButton.Cancel:
                return

        self.device_wrapper.threaded_connection.sSet(state)

    def setPulsing(self, state: bool):
        """
        Sets the pulsing

        :param state: new state of pulsing
        """

        if not self.checkConnection() or not self.checkKeySwitch():
            return

        self.device_wrapper.threaded_connection.pcSet(state)

    def setSystem(self, start: bool):
        """
        Start/stop the laser

        :param start:
            True: start the laser
            False: stop the laser
        """

        if not self.checkConnection() or not self.checkKeySwitch():
            return

        self.device_wrapper.threaded_connection.lSet(start)

    def setChillerServiced(self):
        """Sets the chiller state such that it was serviced now"""

        if not self.checkConnection() or not self.checkKeySwitch():
            return

        if self.active_message_box:
            return

        self.active_message_box = True
        _, result = showMessageBox(
            None,
            QMessageBox.Icon.Information,
            'Reset Chiller Coolant Timer',
            'The laser keeps track of how much time has passed since the chiller coolant was replaced. This allows the laser to set a warning code to prompt you to change the coolant. You should press this button after changing the chiller coolant (or the chiller itself xD) to reset the timer in the laser.',
            'Have you changed the chiller coolant?',
            standard_buttons=QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        self.active_message_box = False
        if result == QMessageBox.StandardButton.No:
            return

        self.device_wrapper.threaded_connection.chservicedSet()

    def logStateChange(self, name: str, state: bool, on: tuple[str, str], off: tuple[str, str]):
        """
        Logs a change of the key switch, shutter or pulsing as event (by the user, a script or at the laser itself);
        the first reading after connecting is only remembered

        :param name: name of the state
        :param state: new state
        :param on: (event type, message) for True
        :param off: (event type, message) for False
        """

        previous = self.laser_states.get(name)
        self.laser_states[name] = state
        if previous is None or previous == state:
            return
        event_type, message = on if state else off
        GlobalConf.logger.info(f'Laser: {message}')
        EventLog.log('Laser', event_type, message, float(state))

    def logSystemState(self, text: str, state: int):
        """
        Logs a change of the system state (e.g. Standby -> Starting -> On, Error) as event "system_state" (value = state
        number of the laser); the first reading after connecting is only remembered
        """

        previous = self.laser_states.get('system')
        self.laser_states['system'] = text
        if previous is None or previous == text:
            return
        message = f'System state: {previous} -> {text}'
        GlobalConf.logger.info(f'Laser: {message}')
        EventLog.log('Laser', 'system_state', message, float(state) if isinstance(state, (int, float)) else 0.)

    def showSessions(self, sessions: list | Exception):
        """Shows the connections of the laser (?SESSIONS) in the faults group"""

        if not isinstance(sessions, list):
            self.status_sessions.setText('Connections unknown')
            return
        text, foreign = sessionsSummary(sessions)
        self.status_sessions.setText(text)
        self.indicator_sessions.setValue(foreign)
        if foreign != self.laser_states.get('foreign_control', False):
            self.laser_states['foreign_control'] = foreign
            if foreign:
                GlobalConf.logger.warning(f'Laser: another connection has the control: {text}')
                EventLog.log('Laser', 'foreign_control', f'Another connection has the control of the laser: {text}')

    def showHistory(self):
        """Opens the fault/warning history and the connections of the laser (only read)"""

        if not self.checkConnection():
            return
        if self.history_dialog is not None:
            self.history_dialog.close()
        self.history_dialog = LaserHistoryDialog(self.device_wrapper.threaded_connection, self.parentWidget())
        self.history_dialog.show()

    def clearFaults(self):
        """Clears all faults"""

        if not self.checkConnection() or not self.checkKeySwitch():
            return

        EventLog.log('Laser', 'faults_acknowledged', 'Faults acknowledged (Clear)')
        self.device_wrapper.threaded_connection.fackSet()

    def logFaults(self, faults: tuple[dict[int, tuple[str, str]], dict[int, tuple[str, str]]]):
        """
        Logs new and cleared faults and warnings of the laser as events (value = code), e.g. "Fault 16: Baseplate temperature"

        :param faults: active (faults, warnings) as {code: (type, description)} (<MonacoConnection.fwGetInfo>)
        """

        if not isinstance(faults, tuple) or len(faults) != 2 or not all(isinstance(active, dict) for active in faults):
            return

        for kind, active, known in (('fault', faults[0], self.active_faults), ('warning', faults[1], self.active_warnings)):
            for code in sorted(active.keys() - known.keys()):
                EventLog.log('Laser', kind, f'{kind.capitalize()} {code}: {active[code][1] or active[code][0]}', code)
            for code in sorted(known.keys() - active.keys()):
                EventLog.log('Laser', f'{kind}_cleared', f'{kind.capitalize()} {code} cleared: {known[code][1] or known[code][0]}', code)
            known.clear()
            known.update(active)

    def setAmplifier(self):
        """Sets amplifier"""

        if not self.checkConnection(self.combobox_message_box_warning) or not self.checkKeySwitch(self.combobox_message_box_warning):
            return

        item_data = self.combobox_settings_amplifier.itemData(self.combobox_settings_amplifier.currentIndex())
        if not isinstance(item_data, tuple) and len(item_data) != 3:
            raise ValueError(f'Expected userData of Amplifier combobox to be a <tuple> of size 3, got {type(item_data)}')

        self.device_wrapper.threaded_connection.setSet(mrr=item_data[0], pulses=item_data[1])

    def setOutputFrequency(self):
        """Sets output frequency"""

        if not self.checkConnection(self.combobox_message_box_warning) or not self.checkKeySwitch(self.combobox_message_box_warning):
            return

        req_frequency = self.spinbox_repetition_rate.value() * self.combobox_repetition_rate_unit.getValue(save=True)
        if req_frequency <= 0:
            GlobalConf.logger.warning(f'Laser: output repetition rate must be above 0 Hz, got {req_frequency} Hz')
            return
        # amplifier repetition rate in kHz, the wanted output repetition rate in Hz; at most the amplifier repetition rate
        divisor = max(1, round(self.amplifier_repetition_rate * 1000 / req_frequency))

        self.device_wrapper.threaded_connection.rrdSet(divisor)

    def checkOutputFrequency(self):
        """Checks if output frequency entered matches output frequency that is set"""

        req_frequency = self.spinbox_repetition_rate.value() * self.combobox_repetition_rate_unit.getValue(save=True)

        self.status_repetition_rate_set.setTargetValue(req_frequency)

    def setRFLevel(self):
        """Sets RF level"""

        if not self.checkConnection() or not self.checkKeySwitch():
            return

        self.device_wrapper.threaded_connection.rlSet(self.spinbox_settings_rflevel.value())
        self.status_settings_rflevel.setTargetValue(self.spinbox_settings_rflevel.value())

    def setPulseLength(self):
        """Sets pulse length"""

        if not self.checkConnection() or not self.checkKeySwitch():
            return

        self.device_wrapper.threaded_connection.setSet(pw=self.spinbox_settings_pulsewidth.value())
        self.status_settings_pulsewidth.setTargetValue(self.spinbox_settings_pulsewidth.value())

    def fillComboboxAmplifierItem(self, mrr: float, sb: int, energy: float = 0, select: bool = False):
        """
        Fills one item in combobox amplifier

        :param mrr: amplifier repetition rate in kHz
        :param sb: number of seeder bursts
        :param energy: energy per seeder burst
        :param select: selects newly added item
        """

        mrr_modified, mrr_prefix = getPrefix(mrr * 1000)
        mrr_modified = getSignificantDigits(mrr_modified, digits=3)
        mrr_modified = getIntIfInt(mrr_modified)

        if not energy:
            energy = self.energy_total / mrr / sb
        energy = getSignificantDigits(energy, digits=2)
        energy = getIntIfInt(energy)

        text = f'{mrr_modified} {mrr_prefix}Hz {sb}x{energy} μJ'
        item_data = (mrr, sb, energy)
        self.combobox_settings_amplifier.addItem(text, userData=item_data)

        if select:
            self.combobox_settings_amplifier.setCurrentIndex(self.combobox_settings_amplifier.count() - 1)

        current_width = self.combobox_settings_amplifier.view().width()
        new_width = self.combobox_settings_amplifier.fontMetrics().boundingRect(text).width() + 30
        if new_width > current_width:
            self.combobox_settings_amplifier.view().setFixedWidth(new_width)

    def fillComboboxAmplifier(self, index: int = -1, clear: bool = True):
        """
        Fills items in combobox amplifier

        :param index: index to be set
        :param clear: clears the combobox first
        """

        self.combobox_message_box_warning = False

        if clear:
            self.combobox_settings_amplifier.clear()
            self.combobox_settings_amplifier.view().setFixedWidth(0)

        for (mrr, sb), energy in self.amplifiers:
            self.fillComboboxAmplifierItem(mrr, sb, energy)

        if 0 <= index < self.combobox_settings_amplifier.count():
            self.combobox_settings_amplifier.setCurrentIndex(index)

        self.combobox_message_box_warning = True

    def setComboboxAmplifier(self, mrr: float, sb: int):
        """
        Switches to the given item in the combobox or adds new item and selects it

        :param mrr: amplifier repetition rate in kHz
        :param sb: number of seeder bursts
        """

        self.combobox_message_box_warning = False

        for i in range(self.combobox_settings_amplifier.count()):
            item_data = self.combobox_settings_amplifier.itemData(i)
            if not isinstance(item_data, tuple) and len(item_data) != 3:
                raise ValueError(f'Expected userData of Amplifier combobox to be a <tuple> of size 3, got {type(item_data)}')
            if sb == item_data[1] and abs(mrr - item_data[0]) < item_data[0] * 0.01:
                self.combobox_settings_amplifier.setCurrentIndex(i)
                self.combobox_message_box_warning = True
                return

        self.fillComboboxAmplifierItem(mrr, sb, select=True)

        self.combobox_message_box_warning = True


    def connectionPreferences(self):
        """Open dialog to get user input on IP address and port number of laser"""

        ip_dialog = IPDialog(ip=self.ip, port=self.port, info='Monaco Laser')
        ip_dialog.exec()
        self.ip = ip_dialog.getIP()
        self.port = ip_dialog.getPort()

    def checkKeySwitch(self, messagebox: bool = True) -> bool:
        """
        Checks if the key position is set to on

        :param messagebox: enable popup of infobox
        """

        if self.indicator_key_switch.value():
            return True

        if messagebox and not self.active_message_box:
            self.active_message_box = True
            showMessageBox(
                None,
                QMessageBox.Icon.Warning,
                'Key Switch warning!',
                'Monaco Laser key is turned off, please turn key on first!'
            )
            self.active_message_box = False

        return False

    def checkConnection(self, messagebox: bool = True) -> bool:
        """
        Checks if connection is established and pops up messagebox if it does not

        :param messagebox: enable popup of infobox
        """

        if self.device_wrapper.threaded_connection.isDummy() and self.connection_row.indicator.value():
            self.unconnect()
            return False

        if self.connection_row.indicator.value():
            return True

        if messagebox and not self.active_message_box:
            self.active_message_box = True
            showMessageBox(
                None,
                QMessageBox.Icon.Warning,
                'Connection warning!',
                'Monaco Laser is not connected, please connect first!'
            )
            self.active_message_box = False

        return False

    def connect(
        self,
        ip: tuple[int, int, int, int] | None = None,
        port: int | None = None,
        messagebox: bool = True,
        clear_faults: bool = True
    ):
        """
        Connects to laser with given IP address and port number. If those are not provided, the current values are used.

        :param ip: IP address to connect to
        :param port: port number to connect to
        :param messagebox: show messagebox if failed
        :param clear_faults: acknowledge faults after connecting to initialize the fault table (not done on automatic reconnects)
        """

        if ip is None or port is None:
            ip = self.ip
            port = self.port

        connect = self.device_wrapper.threaded_connection.isDummy()

        self.unconnect()

        if connect:
            self.connection = MonacoConnection(
                host='.'.join(str(ip_i) for ip_i in ip),
                port=port,
                timeout=1
            )
            try:
                self.connection.open()
                self.device_wrapper.threaded_connection = ThreadedConnection(
                    self.connection,
                    self.connectionLost
                )
                self.connection_row.setConnected(True)
                self.last_port = (tuple(ip), port)

                # clear faults to initialize fault table (logged before, they would be gone afterwards)
                if clear_faults:
                    self.active_faults.clear()
                    self.active_warnings.clear()
                    self.device_wrapper.threaded_connection.callback(
                        self.logFaults,
                        self.device_wrapper.threaded_connection.fwGetInfo()
                    )
                    self.device_wrapper.threaded_connection.fackSet()

            # e.g. ConnectionRefusedError, socket.timeout, socket.gaierror (wrong host), EOFError, invalid answers
            except TELNET_ERRORS as error:
                try:
                    self.connection.close()
                except TELNET_ERRORS:
                    pass
                self.connection = None
                self.reset()

                GlobalConf.logger.info(
                    f'Connection error! Could not connect to Monaco Laser with IP "{ip}" and port "{port}", because of: {error}')

                if messagebox:
                    showMessageBox(
                        None,
                        QMessageBox.Icon.Critical,
                        'Connection error!',
                        f'Could not connect to Monaco Laser with IP "{ip}" and port "{port}"!',
                        f'<strong>Encountered Error:</strong><br>{error}',
                        expand_details=False
                    )
        else:
            self.connection_row.setConnected(False)

        self.updateAllValues()

    def manualConnect(self):
        """Connect/disconnect button pressed by the user (stops automatic reconnecting, logged as event)"""

        was_connected = self.connection_row.indicator.value()
        self.auto_reconnect.stop()
        self.connect()
        self.auto_reconnect.logManual(was_connected, self.connection_row.indicator.value())

    def connectionLost(self):
        """Called if the connection to the device was lost: disconnects and tries to reconnect periodically"""

        GlobalConf.logger.warning('Laser: Connection lost')
        self.unconnect()
        if self.last_port is not None:
            self.auto_reconnect.start()

    def reconnect(self) -> bool:
        """Tries to reconnect silently to the last port, returns True if connected"""

        if not self.device_wrapper.threaded_connection.isDummy():
            return True
        self.connect(self.last_port[0], self.last_port[1], False, clear_faults=False)
        return self.connection_row.indicator.value()

    def unconnect(self):
        """Disconnect from any port"""

        if not self.device_wrapper.threaded_connection.isDummy():
            self.device_wrapper.threaded_connection.close()

        self.device_wrapper.threaded_connection = ThreadedDummyConnection()
        if self.connection is not None:
            try:
                self.connection.close()
            except TELNET_ERRORS:
                pass
            self.connection = None

        self.reset()

    def reset(self):
        """Resets everything to default"""

        self.device_wrapper.threaded_connection.close()
        if self.connection is not None:
            self.connection.close()

        self.connection_row.setConnected(False)

        self.indicator_key_switch.setValue(False)
        self.status_key_switch.setText('Key off')

        self.indicator_shutter.setValue(False)
        self.status_shutter.setText('Closed')

        self.indicator_pulsing.setValue(False)
        self.status_pulsing.setText('Off')

        self.indicator_system_status.setValue(False)
        self.status_system_status.setText('Standby')

        self.indicator_chiller_temperature.setValue(False)
        self.status_chiller_temperature.setValue(0)
        self.status_chiller_temperature.setTargetValue(0)

        self.status_baseplate_temperature.setValue(0)
        self.status_baseplate_temperature.setTargetValue(0)

        self.indicator_chiller_flow.setValue(False)
        self.status_chiller_flow.setValue(0)
        self.status_chiller_flow.setTargetValue(0)

        self.indicator_system_faults.setValue(False)
        self.status_system_faults.setText('No faults')
        self.table_system_faults.resetTable()

        # the states after the next connect are not changes
        self.laser_states.clear()
        self.sessions_counter = 0
        self.indicator_sessions.setValue(False)
        self.status_sessions.setText('')

        self.fillComboboxAmplifier(4)
        self.state_mrr_setting = None
        self.state_rrd_setting = None
        self.state_sb_setting = None
        self.spinbox_repetition_rate.reset()
        self.combobox_repetition_rate_unit.reset()
        self.status_repetition_rate_set.setValue(0)
        self.status_repetition_rate_set.setTargetValue(0)
        self.status_repetition_rate_divisor.setValue(0)
        self.status_repetition_rate_measured.setValue(0)
        self.status_repetition_rate_measured.setTargetValue(0)
        self.spinbox_settings_rflevel.reset()
        self.status_settings_rflevel.setValue(0)
        self.status_settings_rflevel.setTargetValue(0)
        self.status_settings_rflevel.setDeviation(0.1)
        self.spinbox_settings_pulsewidth.reset()
        self.status_settings_pulsewidth.setValue(0)
        self.status_settings_pulsewidth.setTargetValue(0)
        self.status_settings_pulsewidth.setDeviation(1)

    def closeEvent(self):
        """Must be called when application is closed"""

        if self.history_dialog is not None:
            self.history_dialog.close()
        self.device_wrapper.threaded_connection.close()
        # remember the address if connected or if the connection was lost (not if the user disconnected)
        last_connection = [-1, -1, -1, -1, -1]
        if self.connection is not None or self.auto_reconnect.active:
            ip, port = self.last_port if self.last_port is not None else (self.ip, self.port)
            last_connection[0] = ip[0]
            last_connection[1] = ip[1]
            last_connection[2] = ip[2]
            last_connection[3] = ip[3]
            last_connection[4] = port
        self.auto_reconnect.stop()
        if self.connection is not None:
            self.connection.close()

        GlobalConf.updateConnections(laser=last_connection)

    def log(self, db: DB):
        """
        Called to log all important value

        :param db: database class
        """

        if not self.checkConnection(False):
            return

        db.insertLaser(
            s = self.indicator_shutter.value(),
            pc = self.indicator_pulsing.value(),
            l = self.state_system_status,
            cht = self.status_chiller_temperature.value,
            chst = self.status_chiller_temperature.target_value,
            bt = self.status_baseplate_temperature.value,
            chf = self.status_chiller_flow.value,
            chp = self.status_chiller_pressure.value,
            mrr = self.state_mrr_setting,
            pw = int(self.status_settings_pulsewidth.value),
            rrd = self.state_rrd_setting,
            sb = self.state_sb_setting,
            rl = self.status_settings_rflevel.value,
        )
