from time import monotonic


from serial import SerialException


from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QGroupBox, QMessageBox


from Config.GlobalConf import GlobalConf, DefaultParams
from Config.StylesConf import Colors

from DB.db import DB

from Socket.CommandServer import DeviceISEGWrapper

from Utility.Layouts import (
    ConnectButton, IconButton, InsertingGridLayout, IndicatorLed, LedButton, DoubleSpinBox, DisplayLabel, ComboBox,
    ScientificDoubleSpinBox, ReadingAgeLabel
)
from Utility.AutoReconnect import AutoReconnect
from Utility.BackgroundConnect import BackgroundConnect
from Utility.Dialogs import showMessageBox
from Utility.ChannelRows import askChannelName, nominalMaxima, VoltageChannelRow, CurrentLimitRow
from Utility.Interlock import PressureInterlock, InterlockLimits, InterlockResult
from Utility.Icons import getIcon
from Utility.PotentialDifferences import (
    checkDifferences, askDifferenceViolation, DifferenceAnswer, PotentialDifferenceTable, PotentialDifferenceDialog
)

from Connection.USBPorts import getComports
from Connection.ISEG import ISEGConnection
from Connection.Threaded import ThreadedISEGConnection, ThreadedDummyConnection

from Windows.Pressure import PressureVBoxLayout


class EBISVBoxLayout(QVBoxLayout, BackgroundConnect):
    """Panel of the EBIS power supply (ISEG MICC): potentials, cathode heating, pressure interlock and potential differences"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        # local variables
        self.update_timer = QTimer()
        self.update_timer.timeout.connect(self.updateLoop)
        self.update_timer.setInterval(DefaultParams.update_timer_time)
        self.update_timer.start()

        self.active_message_box = False

        # applied set voltages (index = logical channel, 5 is the heating) for the check of the potential differences
        self.set_voltages = [0.] * 6
        # sign of the potential of the channels (-1: negative module, e.g. the cathode)
        self.channel_polarities = [1] * len(DefaultParams.ebis_channel_names)
        # warning of the potential differences is open (the spin box emits editingFinished again on focus loss)
        self.difference_warning_active = False

        # automatic reconnect after a lost connection, opened in the background
        self.last_port = ''
        self.initBackgroundConnect()
        self.auto_reconnect = AutoReconnect('EBIS', self.reconnect)

        # device wrapper for the CommandServer and scripts (device name "EBIS")
        self.device_wrapper = DeviceISEGWrapper()
        self.connection: None | ISEGConnection = None
        self.threaded_connection = ThreadedDummyConnection()

        # logical channel (GUI row) -> physical channel of the MICC crate
        self.channel_dict = {
            0: 0,   # Cathode
            1: 2,   # Drift Tube 1
            2: 3,   # Drift Tube 2
            3: 4,   # Drift Tube 3
            4: 1,   # Repeller
            5: 10   # Cathode heating
        }

        self.voltage_deviation = DefaultParams.ebis_voltage_deviation
        self.voltage_maximum = DefaultParams.ebis_voltage_maximum
        self.current_maximum = DefaultParams.ebis_current_maximum
        self.current_deviation = DefaultParams.ebis_current_deviation

        # Connection Group Box
        self.connection_group_box = QGroupBox('Connection')
        self.addWidget(self.connection_group_box)

        self.connection_hbox = QHBoxLayout()
        self.connection_hbox.setAlignment(Qt.AlignmentFlag.AlignLeft)
        self.connection_group_box.setLayout(self.connection_hbox)

        self.connection_grid = InsertingGridLayout()
        self.connection_hbox.addLayout(self.connection_grid)

        # Connection
        self.label_connection = QLabel('Connection')
        self.indicator_connection = IndicatorLed(off_color=Colors.color_red)
        self.indicator_connection.setToolTip('Green if the device is connected')
        self.combobox_connection = ComboBox()
        self.combobox_connection.setToolTip('Port of the device (refresh the list with the button on the right)')
        self.button_connection = ConnectButton()
        self.button_connection.setToolTip('Connect to / disconnect from the selected port')
        self.button_connection.pressed.connect(self.manualConnect)
        self.button_connection_refresh = IconButton()
        self.button_connection_refresh.setToolTip('Refresh connections list')
        self.button_connection_refresh.setIcon(getIcon('refresh.svg'))
        self.button_connection_refresh.pressed.connect(self.setComportsComboBox)
        self.status_reading_age = ReadingAgeLabel()
        self.connection_grid.addWidgets(
            self.label_connection,
            self.indicator_connection,
            self.combobox_connection,
            self.button_connection,
            self.button_connection_refresh,
            self.status_reading_age
        )

        # Potentials Group Box
        self.potential_group_box = QGroupBox('Potentials')
        self.addWidget(self.potential_group_box)

        self.potential_vbox = QVBoxLayout()
        self.potential_vbox.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.potential_group_box.setLayout(self.potential_vbox)

        self.highvoltage_hbox = QHBoxLayout()
        self.highvoltage_hbox.setAlignment(Qt.AlignmentFlag.AlignLeft)
        self.potential_vbox.addLayout(self.highvoltage_hbox)

        # High Voltage
        self.label_high_voltage = QLabel('High Voltage')
        self.indicator_high_voltage = LedButton()
        self.indicator_high_voltage.setToolTip('Green if the general high voltage of the EBIS power supply is enabled. Click to enable or disable it')
        self.indicator_high_voltage.clicked.connect(lambda: self.setGlobalOutput(not self.indicator_high_voltage.value()))
        self.status_high_voltage = QLabel('Disabled')
        self.highvoltage_hbox.addWidget(self.label_high_voltage)
        self.highvoltage_hbox.addWidget(self.indicator_high_voltage)
        self.highvoltage_hbox.addWidget(self.status_high_voltage)
        self.highvoltage_hbox.addSpacing(20)

        # Speed (:CONF:RAMP:VOLT of the MICC in % of the nominal voltage per second)
        self.label_ramp_speed = QLabel('Ramp speed [%/s]')
        self.spinbox_advanced_settings_ramp = DoubleSpinBox(
            default=0,
            step_size=0.01,
            input_range=(0, DefaultParams.ebis_ramp_speed_maximum),
            decimals=3,
            buttons=False
        )
        self.spinbox_advanced_settings_ramp.setToolTip(f'Voltage ramp speed of the MICC in % of the nominal voltage per second (applies to all channels, press enter to apply),\ne.g. 1 %/s = 10 V/s for a 1 kV channel (range 0 ... {DefaultParams.ebis_ramp_speed_maximum:g} %/s)')
        self.spinbox_advanced_settings_ramp.editingFinished.connect(lambda: self.setRampSpeed(self.spinbox_advanced_settings_ramp.value()))
        self.highvoltage_hbox.addWidget(self.label_ramp_speed)
        self.highvoltage_hbox.addWidget(self.spinbox_advanced_settings_ramp)

        self.potential_hbox = QHBoxLayout()
        self.potential_hbox.setAlignment(Qt.AlignmentFlag.AlignLeft)
        self.potential_vbox.addLayout(self.potential_hbox)

        self.potential_grid = InsertingGridLayout()
        self.potential_hbox.addLayout(self.potential_grid)

        # Labels
        self.potential_grid.addWidgets(
            None,
            QLabel('Set [V]'),
            QLabel('Voltage'),
            QLabel('Current'),
            QLabel('On'),
            (QLabel('Limit [mA]'), 2)
        )

        # one row per channel (index = logical channel), the names can be changed by double-clicking them
        self.channel_names = GlobalConf.getChannelNames('EBIS', DefaultParams.ebis_channel_names)
        # the cathode allows a higher current limit than the drift tubes and the repeller
        self.limit_rows = []
        for channel, name in enumerate(self.channel_names):
            if channel == 0:
                limit_maximum = DefaultParams.ebis_cathode_current_limit_maximum
            else:
                limit_maximum = DefaultParams.ebis_current_limit_maximum
            limit_range = (DefaultParams.ebis_current_limit_minimum, limit_maximum)
            self.limit_rows.append(CurrentLimitRow(name, channel, self.setCurrentLimit, input_range=limit_range))
        self.channel_rows = [
            VoltageChannelRow(
                self.potential_grid,
                name,
                channel,
                set_voltage=self.setVoltage,
                set_output=self.setOutput,
                limit_row=self.limit_rows[channel],
                voltage_maximum=self.voltage_maximum,
                voltage_deviation=self.voltage_deviation,
                current_maximum=self.current_maximum,
                voltage_decimals=DefaultParams.ebis_voltage_decimals,
                voltage_step=10 ** -DefaultParams.ebis_voltage_decimals,
                rename=self.renameChannel
            )
            for channel, name in enumerate(self.channel_names)
        ]

        # Heating Group Box
        self.heating_group_box = QGroupBox('Heating')
        self.addWidget(self.heating_group_box)

        self.heating_hbox = QHBoxLayout()
        self.heating_hbox.setAlignment(Qt.AlignmentFlag.AlignLeft)
        self.heating_group_box.setLayout(self.heating_hbox)

        self.heating_grid = InsertingGridLayout()
        self.heating_hbox.addLayout(self.heating_grid)

        # Labels
        self.heating_grid.addWidgets(
            None,
            QLabel('Set Value'),
            QLabel('Actual Value'),
            None,
            QLabel('On')
        )

        # Cathode Heating Voltage (no current column, the heating current is set in the next row)
        self.channel_rows.append(VoltageChannelRow(
            self.heating_grid,
            'Voltage [V]',
            5,
            set_voltage=self.setVoltage,
            set_output=self.setOutput,
            voltage_maximum=DefaultParams.ebis_heating_voltage_maximum,
            voltage_deviation=self.voltage_deviation,
            voltage_decimals=2,
            voltage_step=0.01,
            show_current=False
        ))

        # Cathode Heating Current
        self.label_current_6 = QLabel('Current [A]')
        # TODO: enable button here, but it will be stuck on the editingFinished if the warning label overtakes!
        self.spinbox_current_6 = DoubleSpinBox(
            default=0,
            step_size=0.01,
            input_range=(0, DefaultParams.ebis_heating_current_maximum),
            decimals=2,
            buttons=False
        )
        self.spinbox_current_6.setToolTip('Set current of the cathode heating in A (press enter to apply). Limited while the pressure interlock is tripped.')
        self.spinbox_current_6.editingFinished.connect(lambda: self.setCurrent(5, self.spinbox_current_6.value()))
        self.status_current_6 = DisplayLabel(value=0, unit='A', target_value=0, deviation=self.current_deviation, decimals=4)
        self.status_current_6.setToolTip('Measured current of the cathode heating')
        self.heating_grid.addWidgets(
            self.label_current_6,
            self.spinbox_current_6,
            self.status_current_6,
        )

        # Heating current ramp (changing the heating current slowly is better for the lifetime of the cathode)
        self.label_heating_ramp = QLabel('Ramp [A/min]')
        self.spinbox_heating_ramp = DoubleSpinBox(
            default=GlobalConf.settings.value(GlobalConf.ebis_heating_ramp_name, defaultValue=0.1, type=float),
            step_size=0.01,
            input_range=(0, DefaultParams.ebis_heating_ramp_maximum),
            decimals=2,
            buttons=False
        )
        self.spinbox_heating_ramp.setToolTip('Speed of the heating current ramp in A/min when the current is increased (0: set immediately).\nLowering the current (and the pressure interlock) is always immediate.')
        self.spinbox_heating_ramp.editingFinished.connect(self.saveHeatingRamp)
        self.status_heating_ramp = QLabel('')
        self.status_heating_ramp.setToolTip('State of the heating current ramp')
        self.button_heating_ramp_stop = QPushButton('Stop')
        self.button_heating_ramp_stop.setToolTip('Stop the heating current ramp at the current value')
        self.button_heating_ramp_stop.pressed.connect(lambda: self.stopHeatingRamp(hold=True))
        self.heating_grid.addWidgets(
            self.label_heating_ramp,
            self.spinbox_heating_ramp,
            (self.status_heating_ramp, 2),
            self.button_heating_ramp_stop
        )

        # heating current that is set in the device (changes step by step while ramping) and the final target
        self.heating_setpoint: float | None = None
        self.heating_target: float | None = None
        self.heating_ramp_last_time = monotonic()
        self.heating_ramp_timer = QTimer()
        self.heating_ramp_timer.setInterval(500)
        self.heating_ramp_timer.timeout.connect(self.updateHeatingRamp)

        # Pressure interlock
        self.pressure_group_box = QGroupBox('Pressure Interlock')
        self.pressure_group_box.setToolTip('Lowers the cathode heating current if the pressure is too high or if there is no valid pressure reading.\nA trip is latched until "Re-arm" is pressed.')
        self.addWidget(self.pressure_group_box)

        self.pressure_vbox = QVBoxLayout()
        self.pressure_group_box.setLayout(self.pressure_vbox)

        self.pressure_hbox = QHBoxLayout()
        self.pressure_hbox.setAlignment(Qt.AlignmentFlag.AlignLeft)
        self.pressure_vbox.addLayout(self.pressure_hbox)

        self.pressure_grid = InsertingGridLayout()
        self.pressure_hbox.addLayout(self.pressure_grid)

        stored_limits, stored_gauge = GlobalConf.getEBISInterlock()
        self.interlock = PressureInterlock(
            InterlockLimits.fromDict(stored_limits),
            check_interval=DefaultParams.update_timer_time / 1000
        )
        limits = self.interlock.limits

        # Interlock state
        self.label_interlock_state = QLabel('State')
        self.indicator_interlock_state = IndicatorLed(on_color=Colors.color_red, off_color=Colors.color_green)
        self.indicator_interlock_state.setToolTip('Green: armed, red: tripped')
        self.status_interlock_state = QLabel(self.interlock.state.text())
        self.button_interlock_reset = QPushButton('Re-arm')
        self.button_interlock_reset.setToolTip('Re-arms the interlock after a trip. It trips again immediately if the cause is still present.')
        self.button_interlock_reset.pressed.connect(self.resetInterlock)
        self.pressure_grid.addWidgets(
            self.label_interlock_state,
            self.indicator_interlock_state,
            (self.status_interlock_state, 2),
            self.button_interlock_reset
        )
        self.status_interlock_state.setWordWrap(True)

        # Pressure gauge selection
        self.label_pressure_gauge = QLabel('Pressure Gauge')
        pressure_gauge_names = PressureVBoxLayout.gaugeNames()
        self.combobox_pressure_gauge = ComboBox(
            entries=pressure_gauge_names,
            default=pressure_gauge_names.index(stored_gauge) if stored_gauge in pressure_gauge_names else 0
        )
        self.combobox_pressure_gauge.setToolTip('Pressure gauge used by the interlock')
        self.combobox_pressure_gauge.currentIndexChanged.connect(self.saveInterlockSettings)
        self.status_interlock_pressure = QLabel('')
        self.status_interlock_pressure.setToolTip('Last pressure of the selected gauge and age of the reading')
        self.pressure_grid.addWidgets(
            self.label_pressure_gauge,
            None,
            (self.combobox_pressure_gauge, 2)
        )
        self.pressure_grid.addWidgets(
            None,
            None,
            (self.status_interlock_pressure, 3)
        )

        # Hard pressure limit (lowers current immediately)
        self.label_hard_pmax = QLabel('Hard limit [mbar]')
        self.spinbox_hard_pmax = ScientificDoubleSpinBox(default=limits.hard_pressure, input_range=(1E-11, 1E3))
        self.spinbox_hard_pmax.setMaximumWidth(85)
        self.spinbox_hard_pmax.setToolTip('Hard limit: the first single pressure reading above this value lowers the heating current immediately\nto the hard current on the right (e.g. 1E-7 mbar). Use the soft limit below for a lower pressure that may be\nexceeded for a short time.')
        self.spinbox_hard_pmax.editingFinished.connect(self.saveInterlockSettings)
        self.label_hard_current = QLabel('Current [A]')
        self.spinbox_hard_current = DoubleSpinBox(
            default=limits.hard_current,
            step_size=0.1,
            input_range=(0, DefaultParams.ebis_interlock_current_maximum),
            decimals=2,
            buttons=False
        )
        self.spinbox_hard_current.setToolTip('Heating current after a hard trip or if there is no valid pressure reading')
        self.spinbox_hard_current.editingFinished.connect(self.saveInterlockSettings)
        self.pressure_grid.addWidgets(
            self.label_hard_pmax,
            None,
            self.spinbox_hard_pmax,
            self.label_hard_current,
            self.spinbox_hard_current
        )

        # Soft pressure limit (lowers current if median pressure is over limit for too long)
        self.label_soft_pmax = QLabel('Soft limit [mbar]')
        self.spinbox_soft_pmax = ScientificDoubleSpinBox(default=limits.soft_pressure, input_range=(1E-11, 1E3))
        self.spinbox_soft_pmax.setMaximumWidth(85)
        interval = DefaultParams.update_timer_time / 1000
        self.spinbox_soft_pmax.setToolTip(
            'Soft limit: lowers the heating current only if the pressure stays above this value for a while,\n'
            'short pressure spikes (a valve, a short outgassing burst) are ignored.\n'
            '\n'
            f'At every check (every {interval:g} s) the median of the readings of the last "Soft duration" seconds is\n'
            'compared with this value: it trips if more than half of these readings are above it.\n'
            'Then the heating current is lowered to the soft current on the right and stays there until "Re-arm".\n'
            '\n'
            'Example: soft limit 5E-8 mbar, duration 10 s: a spike to 1E-7 mbar for 3 s does not trip,\n'
            'a pressure above 5E-8 mbar for more than 5 of the last 10 s does.\n'
            'Usually lower than the hard limit (which trips at the first reading above it) and with a higher current.'
        )
        self.spinbox_soft_pmax.editingFinished.connect(self.saveInterlockSettings)
        self.label_soft_current = QLabel('Current [A]')
        self.spinbox_soft_current = DoubleSpinBox(
            default=limits.soft_current,
            step_size=0.1,
            input_range=(0, DefaultParams.ebis_interlock_current_maximum),
            decimals=2,
            buttons=False
        )
        self.spinbox_soft_current.setToolTip('Heating current after a soft trip (usually higher than the hard current: the cathode stays warm)')
        self.spinbox_soft_current.editingFinished.connect(self.saveInterlockSettings)
        self.pressure_grid.addWidgets(
            self.label_soft_pmax,
            None,
            self.spinbox_soft_pmax,
            self.label_soft_current,
            self.spinbox_soft_current
        )

        # Soft pressure limit time
        self.label_soft_pmax_time = QLabel('Soft duration [s]')
        self.spinbox_soft_time = DoubleSpinBox(
            default=limits.soft_time,
            step_size=1,
            input_range=(0, 1000),
            decimals=1,
            buttons=False
        )
        self.spinbox_soft_time.setToolTip('Window of the soft limit in s: the median of the pressure readings of this duration is compared with the soft limit,\ni.e. the pressure must be above the soft limit for more than half of this time to trip.\nThe check starts after a full window of readings (also after a reconnect or "Re-arm").')
        self.spinbox_soft_time.editingFinished.connect(self.saveInterlockSettings)
        self.pressure_grid.addWidgets(
            self.label_soft_pmax_time,
            None,
            self.spinbox_soft_time
        )

        # Watchdog time
        self.label_watchdog_time = QLabel('No reading [s]')
        self.spinbox_watchdog_time = DoubleSpinBox(
            default=limits.watchdog_time,
            step_size=1,
            input_range=(2, 600),
            decimals=1,
            buttons=False
        )
        self.spinbox_watchdog_time.setToolTip('If there is no valid pressure reading for this time (gauge/ADC disconnected, pressure 0 or not updating),\nthe heating current is lowered to the hard limit current')
        self.spinbox_watchdog_time.editingFinished.connect(self.saveInterlockSettings)
        self.pressure_grid.addWidgets(
            self.label_watchdog_time,
            None,
            self.spinbox_watchdog_time
        )

        # Allowed potential differences between the channels
        self.differences_group_box = QGroupBox('Potential Differences')
        self.differences_group_box.setToolTip('A voltage set in this panel that would exceed an allowed difference to another channel asks first\n(set anyway, abort or edit the limits). Changes are stored and used immediately.')
        self.addWidget(self.differences_group_box)
        self.differences_vbox = QVBoxLayout()
        self.differences_group_box.setLayout(self.differences_vbox)
        differences_enabled, difference_limits = GlobalConf.getEBISDifferences()
        self.table_differences = PotentialDifferenceTable(
            self.channel_names,
            differences_enabled,
            difference_limits,
            applied='Stored and used immediately.'
        )
        self.table_differences.edited.connect(self.saveDifferences)
        self.differences_vbox.addWidget(self.table_differences)
        self.status_differences = QLabel('')
        self.status_differences.setWordWrap(True)
        self.status_differences.setToolTip('Result of the last change of the table')
        self.differences_vbox.addWidget(self.status_differences)

        self.all_channels_selector = [channel for _, channel in self.channel_dict.items()]
        self.publishChannelNames()

        # grouped lists for the device callbacks, index 5 is the cathode heating
        self.spinbox_voltages = [row.spinbox_voltage for row in self.channel_rows]
        self.status_voltages = [row.status_voltage for row in self.channel_rows]
        self.status_currents = [row.status_current for row in self.channel_rows[:5]] + [self.status_current_6]
        self.indicators_voltage = [row.indicator for row in self.channel_rows]
        self.spinbox_limit_currents = [row.spinbox_limit for row in self.limit_rows] + [None]
        self.indicator_current_limits = [row.indicator_limit for row in self.limit_rows] + [None]

        self.reset()
        self.updateInterlockDisplay()

        last_connection = GlobalConf.getConnection('ebis')
        if last_connection:
            self.connect(last_connection, False)

    @property
    def threaded_connection(self) -> ThreadedDummyConnection | ThreadedISEGConnection:
        """Threaded connection of the device wrapper (shared with the CommandServer)"""
        return self.device_wrapper.threaded_connection

    @threaded_connection.setter
    def threaded_connection(self, threaded_connection: ThreadedDummyConnection | ThreadedISEGConnection):
        """Sets the threaded connection of the device wrapper"""
        self.device_wrapper.threaded_connection = threaded_connection

    def updateLoop(self):
        """Called by timer; Updates actual voltages"""

        reading_age = self.threaded_connection.secondsSinceLastResult()
        self.status_reading_age.setAge(reading_age, self.indicator_connection.value())

        if not self.checkConnection(False):
            return

        def checkHighVoltageOn(state: int):
            """Shows if the general high voltage is enabled"""

            if not isinstance(state, int) or state == -1:
                GlobalConf.logger.error(f'State must be int and not -1, got <{type(state)}> with value {state}')
                return

            state = bool(state)
            self.indicator_high_voltage.setValue(state)
            self.status_high_voltage.setText('Enabled' if state else 'Disabled')

        self.threaded_connection.callback(checkHighVoltageOn, self.threaded_connection.configureMiccGet())

        def checkVoltageOn(states: list[float]):
            """Shows which outputs are on"""

            if len(states) != len(self.indicators_voltage) != len(self.status_voltages):
                GlobalConf.logger.error(f'High voltage indicators cannot be set, expected {len(self.indicators_voltage)} values, got {len(states)}')
                return

            for indicator, status_voltage, state in zip(self.indicators_voltage, self.status_voltages, states):
                state = bool(state)
                indicator.setValue(state)

                if not state:
                    status_voltage.setTargetValue(0)

        self.threaded_connection.callback(
            checkVoltageOn,
            self.threaded_connection.readVoltageOn(self.all_channels_selector)
        )

        def measureVoltage(voltages: list[float]):
            """Shows the measured voltages"""

            if len(voltages) != len(self.status_voltages):
                GlobalConf.logger.error(f'Measured voltages cannot be set, expected {len(self.status_voltages)} values, got {len(voltages)}')
                return

            for status_voltage, voltage in zip(self.status_voltages, voltages):
                status_voltage.setValue(voltage)

        self.threaded_connection.callback(
            measureVoltage,
            self.threaded_connection.measureVoltage(self.all_channels_selector)
        )

        def measureCurrent(currents: list[float]):
            """Shows the measured currents and if a current limit is reached"""

            if len(currents) != len(self.status_currents):
                GlobalConf.logger.error(f'Measured currents cannot be set, expected {len(self.status_currents)} values, got {len(currents)}')
                return

            if not all(isinstance(current, float) for current in currents):
                GlobalConf.logger.error(f'Measured currents cannot be set, types of currents are: {[type(current) for current in currents]}, expected only <float>s')
                return

            rows = zip(self.status_currents, self.indicator_current_limits, self.spinbox_limit_currents, currents)
            for status_current, indicator_limit, spinbox_limit_current, current in rows:
                status_current.setValue(current)
                if indicator_limit is not None and spinbox_limit_current is not None:
                    indicator_limit.setValue(current >= spinbox_limit_current.value() / 1000)

        self.threaded_connection.callback(
            measureCurrent,
            self.threaded_connection.measureCurrent(self.all_channels_selector)
        )

    def updateAllValues(self):
        """Updates all values"""

        if not self.checkConnection(False):
            return

        self.updateLoop()

        # input fields limited to the nominal values (before the set values are read), the last channel is the heating
        def nominalVoltages(voltages: list[float]):
            """Limits the voltage fields to the nominal voltages, negative modules (cathode) have a negative potential"""

            if isinstance(voltages, list) and len(voltages) == len(self.channel_rows):
                self.channel_polarities = [-1 if voltage < 0 else 1 for voltage in voltages[:len(self.channel_names)]]
            maxima = [self.voltage_maximum] * (len(self.channel_rows) - 1) + [DefaultParams.ebis_heating_voltage_maximum]
            maxima = nominalMaxima(voltages, len(self.channel_rows), maxima)
            if maxima is None:
                return
            for row, maximum in zip(self.channel_rows, maxima):
                row.setVoltageMaximum(maximum)

        self.threaded_connection.callback(
            nominalVoltages,
            self.threaded_connection.readVoltageNominal(self.all_channels_selector)
        )

        def nominalCurrents(currents: list[float]):
            """Limits the current limit fields and the heating current to the nominal currents"""

            if not isinstance(currents, list) or len(currents) != len(self.limit_rows) + 1:
                GlobalConf.logger.error(f'Nominal currents cannot be used, got {currents!r}')
                return
            maxima = [DefaultParams.ebis_cathode_current_limit_maximum]
            maxima += [DefaultParams.ebis_current_limit_maximum] * (len(self.limit_rows) - 1)
            maxima = nominalMaxima(currents[:-1], len(self.limit_rows), maxima, 1000)
            for row, maximum in zip(self.limit_rows, maxima):
                row.setLimitMaximum(maximum)
            heating_maximum = nominalMaxima(currents[-1:], 1, [DefaultParams.ebis_heating_current_maximum])[0]
            self.spinbox_current_6.setMaximum(heating_maximum)
            self.spinbox_current_6.setToolTip(f'Set current of the cathode heating in A (press enter to apply, maximum {heating_maximum:g} A). Limited while the pressure interlock is tripped.')

        self.threaded_connection.callback(
            nominalCurrents,
            self.threaded_connection.readCurrentNominal(self.all_channels_selector)
        )

        def readVoltage(voltages: list[float]):
            """Shows the set voltages of the device"""

            if len(voltages) != len(self.spinbox_voltages) != len(self.status_voltages):
                GlobalConf.logger.error(f'Set voltages cannot be set, expected {len(self.spinbox_voltages)} values, got {len(voltages)}')
                return

            for spinbox_voltage, status_voltage, voltage in zip(self.spinbox_voltages, self.status_voltages, voltages):
                spinbox_voltage.setValue(voltage)
                status_voltage.setTargetValue(voltage)
            self.set_voltages = [abs(voltage) for voltage in voltages]

        self.threaded_connection.callback(readVoltage, self.threaded_connection.readVoltage(self.all_channels_selector))

        def readCurrent(current: float):
            """Shows the set heating current of the device"""

            if not isinstance(current, float):
                GlobalConf.logger.error(f'Set current cannot be set: expected <float> type, got {type(current)}')
                return

            self.spinbox_current_6.setValue(current)
            self.status_current_6.setTargetValue(current)
            self.heating_setpoint = current

        self.threaded_connection.callback(readCurrent, self.threaded_connection.readCurrent(10))

        def readCurrentLimit(currents: list[float]):
            """Shows the current limits of the device in mA"""

            if len(currents) != len(self.spinbox_limit_currents):
                GlobalConf.logger.error(f'Set currents cannot be set, expected {len(self.spinbox_limit_currents)} values, got {len(currents)}')
                return

            for (spinbox_limit_current, current) in zip(self.spinbox_limit_currents, currents):
                if spinbox_limit_current is not None:
                    spinbox_limit_current.setValue(current * 1000)

        self.threaded_connection.callback(
            readCurrentLimit,
            self.threaded_connection.readCurrent(self.all_channels_selector)
        )

        self.threaded_connection.callback(
            self.spinbox_advanced_settings_ramp.setValue,
            self.threaded_connection.configureRampVoltageGet()
        )

    def setVoltage(self, channel: int, voltage: float):
        """
        Sets voltage to specified channel

        :param channel: channel to be set
        :param voltage: voltage to be set
        """

        if not self.checkConnection():
            return

        # editingFinished of the spin box while the warning is open (focus lost): the warning decides
        if self.difference_warning_active:
            return

        if not self.confirmPotentialDifferences(channel, voltage):
            # aborted: the field shows the applied value again
            self.spinbox_voltages[channel].setValue(self.set_voltages[channel])
            return

        self.set_voltages[channel] = voltage
        self.status_voltages[channel].setTargetValue(voltage)
        phys_channel = self.channel_dict[channel]
        self.threaded_connection.voltageSet(phys_channel, voltage)

    def potentials(self) -> list[float]:
        """Potentials of the channels (without the heating) from the applied set voltages, negative modules are negative"""
        return [polarity * abs(voltage) for polarity, voltage in zip(self.channel_polarities, self.set_voltages)]

    def confirmPotentialDifferences(self, channel: int, voltage: float) -> bool:
        """
        Checks the allowed potential differences (preferences) before a voltage is set. If a difference is too large,
        a warning asks to set the voltage anyway, to abort or to edit the limits (checked again afterwards).

        :param channel: logical channel that is set
        :param voltage: new set voltage
        :returns: True if the voltage may be set
        """

        if channel >= len(self.channel_names):
            return True

        while True:
            enabled, limits = GlobalConf.getEBISDifferences()
            if not enabled or not limits:
                return True

            potential = self.channel_polarities[channel] * abs(voltage)
            violations = checkDifferences(channel, potential, self.potentials(), limits)
            if not violations:
                return True

            self.difference_warning_active = True
            try:
                answer = askDifferenceViolation(self.parentWidget(), self.channel_names, violations)
                if answer == DifferenceAnswer.edit_limits:
                    dialog = PotentialDifferenceDialog(self.parentWidget(), self.channel_names, enabled, limits)
                    if dialog.exec() and dialog.result_values is not None:
                        self.storeDifferences(*dialog.result_values)
                        self.table_differences.setValues(*dialog.result_values)
            finally:
                self.difference_warning_active = False

            if answer == DifferenceAnswer.set_anyway:
                exceeded = []
                for violation in violations:
                    exceeded.append(f'{self.channel_names[violation.other]} {violation.difference:g} V > {violation.limit:g} V')
                GlobalConf.logger.warning(f'EBIS: {self.channel_names[channel]} set to {voltage} V although the allowed potential difference is exceeded: {", ".join(exceeded)}')
                return True
            if answer == DifferenceAnswer.abort:
                return False

    def publishChannelNames(self):
        """Channel numbers of scripts (physical MICC channels) -> names, for the script editor"""

        names = {self.channel_dict[channel]: name for channel, name in enumerate(self.channel_names)}
        names[self.channel_dict[5]] = 'Cathode heating'
        GlobalConf.device_channels['EBIS'] = dict(sorted(names.items()))

    def renameChannel(self, channel: int):
        """Asks for a new name of a channel (double-click on its name), stored in the settings"""

        default = DefaultParams.ebis_channel_names[channel]
        name = askChannelName(
            self.parentWidget(),
            'EBIS',
            self.channel_dict[channel],
            self.channel_names[channel],
            default
        )
        if name is None:
            return
        GlobalConf.setChannelName('EBIS', channel, name)
        self.channel_names[channel] = name or default
        self.channel_rows[channel].setName(self.channel_names[channel])
        self.table_differences.setNames(self.channel_names)
        self.publishChannelNames()
        GlobalConf.logger.info(f'EBIS: channel {channel} (MICC channel {self.channel_dict[channel]}) renamed to "{self.channel_names[channel]}"')

    def saveDifferences(self):
        """The table of the allowed potential differences was edited: valid values are stored immediately"""

        limits, errors = self.table_differences.limits()
        if errors:
            # nothing is stored, otherwise the pair of an invalid cell would have no limit at all
            self.status_differences.setText(f'<span style="color: red;">Not saved (the stored limits stay in use): {"; ".join(errors)}</span>')
            return
        self.storeDifferences(self.table_differences.enabled(), limits)
        self.status_differences.setText('')

    @staticmethod
    def storeDifferences(enabled: bool, limits: dict[tuple[int, int], float]):
        """Stores the allowed potential differences (used immediately) and logs them"""

        GlobalConf.updateEBISDifferences(enabled, limits)
        GlobalConf.logger.info(f'EBIS potential differences saved: check {"on" if enabled else "off"}, limits {limits}')

    def setCurrent(self, channel: int, current: float):
        """
        Sets current to specified channel

        :param channel: channel to be set
        :param current: current to be set
        """

        if not self.checkConnection():
            return

        # heating current is limited while the pressure interlock is tripped
        trip_current = self.interlock.tripCurrent()
        if channel == 5 and trip_current is not None and current > trip_current:
            GlobalConf.logger.warning(f'EBIS: Heating current {current} A refused, pressure interlock is tripped (max. {trip_current} A)')
            self.spinbox_current_6.setValue(trip_current)
            if not self.active_message_box:
                self.active_message_box = True
                showMessageBox(
                    None,
                    QMessageBox.Icon.Warning,
                    'Pressure interlock tripped!',
                    f'The heating current is limited to {trip_current} A, because the pressure interlock is tripped:<br>{self.interlock.trip_message}',
                    'Re-arm the interlock first (EBIS panel: Pressure Interlock: Re-arm).'
                )
                self.active_message_box = False
            current = trip_current

        # only increasing the heating current is ramped, lowering and switching off is immediate
        ramp_enabled = self.spinbox_heating_ramp.value() > 0 and self.heating_setpoint is not None
        if channel == 5 and ramp_enabled and current > self.heating_setpoint:
            self.startHeatingRamp(current)
            return

        if channel == 5:
            self.stopHeatingRamp()
            self.heating_setpoint = current

        self.status_currents[channel].setTargetValue(current)
        phys_channel = self.channel_dict[channel]
        self.threaded_connection.currentSet(phys_channel, current)

    def saveHeatingRamp(self):
        """Stores the speed of the heating current ramp"""

        GlobalConf.settings.setValue(GlobalConf.ebis_heating_ramp_name, self.spinbox_heating_ramp.value())
        GlobalConf.settings.sync()

    def startHeatingRamp(self, target: float):
        """
        Starts (or retargets) the heating current ramp

        :param target: final heating current in A
        """

        self.heating_target = target
        self.heating_ramp_last_time = monotonic()
        if abs(target - self.heating_setpoint) < 1E-6:
            self.stopHeatingRamp()
            return

        GlobalConf.logger.info(f'EBIS: Ramping heating current from {self.heating_setpoint:.3f} A to {target:.3f} A with {self.spinbox_heating_ramp.value()} A/min')
        if not self.heating_ramp_timer.isActive():
            self.heating_ramp_timer.start()
        self.updateHeatingRampStatus()

    def stopHeatingRamp(self, hold: bool = False):
        """
        Stops the heating current ramp

        :param hold: keep the current value as new target (shown in the input field)
        """

        self.heating_ramp_timer.stop()
        ramping = self.heating_setpoint is not None and self.heating_target is not None
        if hold and ramping and abs(self.heating_target - self.heating_setpoint) > 1E-6:
            GlobalConf.logger.info(f'EBIS: Heating current ramp stopped at {self.heating_setpoint:.3f} A')
            self.spinbox_current_6.setValue(self.heating_setpoint)
        self.heating_target = None
        self.updateHeatingRampStatus()

    def updateHeatingRamp(self):
        """Called by the ramp timer: moves the heating current one step towards the target"""

        if self.heating_target is None or self.heating_setpoint is None or not self.indicator_connection.value():
            self.stopHeatingRamp()
            return

        now = monotonic()
        step = self.spinbox_heating_ramp.value() / 60 * (now - self.heating_ramp_last_time)
        self.heating_ramp_last_time = now

        difference = self.heating_target - self.heating_setpoint
        if step <= 0 or abs(difference) <= step:
            new_current = self.heating_target
        else:
            new_current = self.heating_setpoint + step * (1 if difference > 0 else -1)

        self.heating_setpoint = new_current
        self.status_current_6.setTargetValue(new_current)
        self.threaded_connection.currentSet(self.channel_dict[5], new_current)

        if new_current == self.heating_target:
            GlobalConf.logger.info(f'EBIS: Heating current ramp finished at {new_current:.3f} A')
            self.stopHeatingRamp()
        else:
            self.updateHeatingRampStatus()

    def updateHeatingRampStatus(self):
        """Shows the state of the heating current ramp"""

        ramping = self.heating_target is not None and self.heating_ramp_timer.isActive()
        self.button_heating_ramp_stop.setEnabled(ramping)
        if ramping:
            self.status_heating_ramp.setText(f'Ramping: {self.heating_setpoint:.3f} A \u2192 {self.heating_target:.2f} A')
        else:
            self.status_heating_ramp.setText('')

    def setPressureGauges(self, names: list[str], selected: str):
        """
        Sets the pressure gauges that can be used by the interlock

        :param names: names of the pressure gauges
        :param selected: name of the gauge used by the interlock
        """

        self.combobox_pressure_gauge.blockSignals(True)
        default = names.index(selected) if selected in names else 0
        self.combobox_pressure_gauge.reinitialize(entries=names, default=default)
        self.combobox_pressure_gauge.blockSignals(False)
        self.saveInterlockSettings()

    def saveInterlockSettings(self):
        """Takes the interlock limits from the input fields and stores them persistently"""

        self.interlock.limits = InterlockLimits(
            hard_pressure=self.spinbox_hard_pmax.value(),
            hard_current=self.spinbox_hard_current.value(),
            soft_pressure=self.spinbox_soft_pmax.value(),
            soft_time=self.spinbox_soft_time.value(),
            soft_current=self.spinbox_soft_current.value(),
            watchdog_time=self.spinbox_watchdog_time.value()
        )
        GlobalConf.updateEBISInterlock(
            self.interlock.limits.toDict(),
            self.combobox_pressure_gauge.getValue(text=True)
        )

    def resetInterlock(self):
        """Re-arms the interlock after a trip"""

        if self.interlock.isTripped():
            GlobalConf.logger.info(f'EBIS: Pressure interlock re-armed by user (was: {self.interlock.state.text()}: {self.interlock.trip_message})')
        self.interlock.reset()
        if not self.indicator_connection.value():
            self.interlock.disable()
        self.updateInterlockDisplay()

    def checkInterlock(self, pressure: float | None, reading_age: float | None) -> InterlockResult | None:
        """
        Checks the pressure interlock and lowers the heating current if needed. Should be called periodically.

        :param pressure: last pressure of the selected gauge in mbar (0 or None if not available)
        :param reading_age: seconds since the last successful pressure reading (None if there was none)
        :returns: result of the check (None if the EBIS is not connected)
        """

        if not self.indicator_connection.value():
            self.interlock.disable()
            self.updateInterlockDisplay(pressure, reading_age)
            return None

        result = self.interlock.check(pressure, reading_age, monotonic())

        if result.target_current is not None:
            # also the measured current, so changes from scripts are caught as well
            set_current = self.spinbox_current_6.value()
            measured_current = self.status_current_6.value
            too_high = measured_current > result.target_current + self.current_deviation
            if set_current > result.target_current or too_high:
                GlobalConf.logger.warning(f'EBIS: Pressure interlock lowers heating current to {result.target_current} A ({result.message})')
                # safety first: no ramp, the current is lowered immediately
                self.stopHeatingRamp()
                self.heating_setpoint = result.target_current
                self.spinbox_current_6.setValue(result.target_current)
                self.status_current_6.setTargetValue(result.target_current)
                self.threaded_connection.currentSet(self.channel_dict[5], result.target_current)

        if result.new_trip:
            GlobalConf.logger.error(f'EBIS: Pressure interlock {result.state.text()}: {result.message}')

        self.updateInterlockDisplay(pressure, reading_age)
        return result

    def updateInterlockDisplay(self, pressure: float | None = None, reading_age: float | None = None):
        """
        Updates the interlock state in the GUI

        :param pressure: last pressure of the selected gauge in mbar
        :param reading_age: seconds since the last successful pressure reading
        """

        state = self.interlock.state
        self.indicator_interlock_state.setValue(state.isTripped())
        text = state.text()
        if state.isTripped():
            text = f'{text}, max. {self.interlock.tripCurrent()} A'
        self.status_interlock_state.setText(text)
        self.status_interlock_state.setToolTip(self.interlock.trip_message)
        self.status_interlock_state.setStyleSheet(f'color: {Colors.color_red};' if state.isTripped() else '')

        if PressureInterlock.isValidPressure(pressure):
            age_text = 'no reading' if reading_age is None else f'{reading_age:.1f} s ago'
            self.status_interlock_pressure.setText(f'{pressure:.4E} mbar ({age_text})')
        else:
            self.status_interlock_pressure.setText('No valid pressure')

    def setCurrentLimit(self, channel: int, current: float):
        """
        Sets current limit to specified channel

        :param channel: channel to be set
        :param current: current to be set
        """

        if not self.checkConnection():
            return

        self.threaded_connection.currentSet(self.channel_dict[channel], current / 1000)

    def setOutput(self, channel: int, state: bool):
        """
        Sets output state to specified channel

        :param channel: channel to be set
        :param state: state of output to be set
        """

        if not self.checkConnection():
            return

        if channel != 5 and not self.indicator_high_voltage.state and not self.active_message_box:
            self.active_message_box = True
            showMessageBox(
                None,
                QMessageBox.Icon.Information,
                'Enable high voltage warning!',
                'General high voltage of EBIS power supply is not enabled, please enable it first!'
            )
            self.active_message_box = False

        phys_channel = self.channel_dict[channel]

        if state:
            self.threaded_connection.voltageOn(phys_channel)
        else:
            self.threaded_connection.voltageOff(phys_channel)

    def setGlobalOutput(self, state: bool):
        """
        Sets global output state

        :param state: state of global output to be set
        """

        if not self.checkConnection():
            return

        self.threaded_connection.configureMiccSet(state)

    def setRampSpeed(self, speed: float):
        """
        Sets the voltage ramp speed of the MICC (all channels)

        :param speed: ramp speed in % of the nominal voltage per second
        """

        if not self.checkConnection():
            return

        self.threaded_connection.configureRampVoltageSet(speed)

    def checkConnection(self, messagebox: bool = True) -> bool:
        """
        Checks if connection is established and pops up messagebox if it does not

        :param messagebox: enable popup of infobox
        """

        if self.indicator_connection.value():
            return True

        if messagebox and not self.active_message_box:
            self.active_message_box = True
            showMessageBox(
                None,
                QMessageBox.Icon.Warning,
                'Connection warning!',
                'EBIS power supply is not connected, please connect first!'
            )
            self.active_message_box = False

        return False

    def connect(self, comport: str = '', messagebox: bool = True):
        """
        Connect to given comport. If no comport is given, the current selected comport will be connected to

        :param comport: comport to connect to
        :param messagebox: show messagebox if failed
        """

        if self.connecting:
            return
        if not comport:
            comport = self.combobox_connection.getValue(text=True)
        self.setComport(comport)

        connect = self.threaded_connection.isDummy()

        self.unconnect()

        if connect:
            # opening (serial port, echo detection, identification) runs in the background, the GUI does not hang
            connection = ISEGConnection(
                comport,
                echo=ISEGConnection.EchoMode.ECHO_AUTO,
                cleaning=True,
                strict='iseg Spezialelektronik GmbH,MICCETH,5200180,4.28'
            )
            self.openInBackground(connection, comport, messagebox, self.connectFinished, self.connectFailed)
            return

        self.combobox_connection.setEnabled(True)
        self.button_connection_refresh.setEnabled(True)
        self.button_connection.setConnected(False)
        self.updateAllValues()

    def connectFinished(self, connection: ISEGConnection, comport: str):
        """Called in the GUI thread when the connection was opened in the background"""

        self.connection = connection
        self.threaded_connection = ThreadedISEGConnection(
            self.connection,
            self.connectionLost
        )
        self.indicator_connection.setValue(True)
        self.last_port = comport
        self.combobox_connection.setEnabled(False)
        self.button_connection_refresh.setEnabled(False)
        self.button_connection.setConnected(True)
        self.auto_reconnect.reconnected()
        self.auto_reconnect.logManualResult(True)
        self.updateAllValues()

    def connectFailed(self, error: Exception, comport: str, messagebox: bool):
        """Called in the GUI thread when the connection could not be opened in the background (it is closed already)"""

        self.connection = None
        self.reset()
        self.setComport(comport)
        self.combobox_connection.setEnabled(True)
        self.button_connection_refresh.setEnabled(True)
        self.button_connection.setConnected(False)
        self.auto_reconnect.logManualResult(False)

        GlobalConf.logger.info(f'Connection error! Could not connect to EBIS power supply on port "{comport}", because of: {error}')

        if messagebox:
            showMessageBox(
                None,
                QMessageBox.Icon.Critical,
                'Connection error!',
                f'Could not connect to EBIS power supply on port "{comport}"!',
                f'<strong>Encountered Error:</strong><br>{error}',
                expand_details=False
            )
        self.updateAllValues()

    def manualConnect(self):
        """Connect/disconnect button pressed by the user (stops automatic reconnecting, logged as event)"""

        was_connected = self.indicator_connection.value()
        self.auto_reconnect.stop()
        self.connect()
        # connecting runs in the background: the result is logged by connectFinished/connectFailed
        self.auto_reconnect.logManual(was_connected, None if self.connecting else self.indicator_connection.value())

    def connectionLost(self):
        """Called if the connection to the device was lost: disconnects and tries to reconnect periodically"""

        GlobalConf.logger.warning('EBIS: Connection lost')
        self.unconnect()
        if self.last_port:
            self.auto_reconnect.start()

    def reconnect(self) -> bool:
        """Tries to reconnect silently to the last port, returns True if connected"""

        if not self.device_wrapper.threaded_connection.isDummy():
            return True
        # the connection is opened in the background, a successful attempt calls auto_reconnect.reconnected()
        if not self.connecting:
            self.connect(self.last_port, False)
        return False

    def unconnect(self):
        """Disconnect from any port"""

        self.threaded_connection.close()
        self.threaded_connection = ThreadedDummyConnection()
        if self.connection is not None:
            self.connection.close()
            self.connection = None

        comport = self.combobox_connection.getValue(text=True)
        self.reset()
        self.setComport(comport)

    def setComport(self, comport: str):
        """
        Selects the comport in the list of comports

        :param comport: comport to be selected
        """

        comport = comport.lower()

        entries = {port.lower(): i for i, port in enumerate(self.combobox_connection.entries)}
        if comport in entries.keys():
            self.combobox_connection.setCurrentIndex(entries[comport])

    def reset(self):
        """Resets everything to default"""

        self.threaded_connection.close()
        if self.connection is not None:
            self.connection.close()

        self.indicator_connection.setValue(False)
        self.button_connection.setConnected(False)

        self.indicator_high_voltage.setValue(False)
        self.status_high_voltage.setText('Disabled')

        for row in self.channel_rows + self.limit_rows:
            row.reset()
        self.set_voltages = [0.] * len(self.set_voltages)

        self.spinbox_current_6.reset()
        if hasattr(self, 'heating_ramp_timer'):
            self.stopHeatingRamp()
            self.heating_setpoint = None
        self.status_current_6.setValue(0)
        self.status_current_6.setTargetValue(0)

        self.spinbox_advanced_settings_ramp.reset()

        self.combobox_connection.setEnabled(True)
        self.button_connection_refresh.setEnabled(True)
        self.setComportsComboBox()

    def setComportsComboBox(self):
        """Sets available ports in the comports combobox"""

        comports = getComports(not_available_entry=True)
        comport_ports = [port for port, description, hardware_id in comports]
        comport_description = [f'{port}: {description} [{hardware_id}]' for port, description, hardware_id in comports]

        self.combobox_connection.reinitialize(
            entries=comport_ports,
            tooltips=comport_description
        )

    def closeEvent(self):
        """Must be called when application is closed"""

        # a connection that is opened in the background at the moment is waited for and closed
        was_connecting = self.connecting
        self.finishBackgroundConnect()
        self.threaded_connection.close()
        # remember the port if connected or if the connection was lost (not if the user disconnected)
        last_connection = ''
        if self.connection is not None or self.auto_reconnect.active or was_connecting:
            last_connection = self.last_port or self.combobox_connection.getValue(text=True)
        self.auto_reconnect.stop()
        if self.connection is not None:
            self.connection.close()

        GlobalConf.updateConnections(ebis=last_connection)

    def log(self, db: DB):
        """
        Called to log all important value

        :param db: database class
        """

        if self.connection is not None:
            cathode, drift_tube_1, drift_tube_2, drift_tube_3, repeller, heating = self.channel_rows
            db.insertEBIS(
                abs(cathode.status_voltage.value),  # CatV, negative
                abs(cathode.status_current.value),  # CatI, negative
                drift_tube_1.status_voltage.value,  # DT1V
                drift_tube_1.status_current.value,  # DT1I
                drift_tube_2.status_voltage.value,  # DT2V
                drift_tube_2.status_current.value,  # DT2I
                drift_tube_3.status_voltage.value,  # DT3V
                drift_tube_3.status_current.value,  # DT3I
                abs(repeller.status_voltage.value),  # RepV, negative
                abs(repeller.status_current.value),  # RepI, negative
                heating.status_voltage.value,  # HeatV
                self.status_current_6.value   # HeatI
            )