from datetime import datetime


from serial import SerialException


from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QGroupBox, QMessageBox


from Config.GlobalConf import GlobalConf, DefaultParams
from Config.StylesConf import Colors

from DB.db import DB

from Socket.CommandServer import DeviceISEGWrapper

from Utility.Layouts import (
    ConnectButton, IconButton, InsertingGridLayout, IndicatorLed, DoubleSpinBox, DisplayLabel, SpinBox, ComboBox,
    ReadingAgeLabel
)
from Utility.AutoReconnect import AutoReconnect
from Utility.BackgroundConnect import BackgroundConnect
from Utility.Dialogs import showMessageBox
from Utility.ChannelRows import askChannelName, nominalMaxima, VoltageChannelRow, CurrentLimitRow
from Utility.Icons import getIcon

from Connection.USBPorts import getComports
from Connection.ISEG import ISEGConnection
from Connection.Threaded import ThreadedISEGConnection, ThreadedDummyConnection


class PSUVBoxLayout(QVBoxLayout, BackgroundConnect):
    """Panel of the ISEG crate power supply: potentials, current limits and a slow software voltage ramp"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        # local variables
        self.update_timer = QTimer()
        self.update_timer.timeout.connect(self.updateLoop)
        self.update_timer.setInterval(DefaultParams.update_timer_time)
        self.update_timer.start()

        self.ramp_timer = QTimer()
        self.ramp_timer.timeout.connect(self.updateRamp)
        self.ramp_timer.setInterval(DefaultParams.ramp_timer_time)
        self.ramp_start_time = datetime.now()
        self.ramp_channel = 0
        self.ramp_start_voltage = 0

        self.active_message_box = False

        # automatic reconnect after a lost connection, opened in the background
        self.last_port = ''
        self.initBackgroundConnect()
        self.auto_reconnect = AutoReconnect('PSU', self.reconnect)

        self.device_wrapper = DeviceISEGWrapper()
        self.connection: None | ISEGConnection = None
        self.device_wrapper.threaded_connection = ThreadedDummyConnection()

        self.voltage_deviation = DefaultParams.psu_voltage_deviation
        self.voltage_maximum = DefaultParams.psu_voltage_maximum
        self.current_maximum = DefaultParams.psu_current_maximum
        self.time_ramp_default = DefaultParams.psu_time_ramp_default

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

        # Control Group Box
        self.control_group_box = QGroupBox('Potentials')
        self.addWidget(self.control_group_box)

        self.control_vbox = QVBoxLayout()
        self.control_vbox.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.control_group_box.setLayout(self.control_vbox)

        self.ramp_speed_hbox = QHBoxLayout()
        self.ramp_speed_hbox.setAlignment(Qt.AlignmentFlag.AlignLeft)
        self.control_vbox.addLayout(self.ramp_speed_hbox)

        # Speed (:CONF:RAMP:VOLT of the ISEG crate in % of the nominal voltage per second)
        self.label_ramp_speed = QLabel('Ramp speed [%/s]')
        self.spinbox_advanced_settings_ramp = DoubleSpinBox(
            default=0,
            step_size=0.01,
            input_range=(0, DefaultParams.psu_ramp_speed_maximum),
            decimals=3,
            buttons=False
        )
        self.spinbox_advanced_settings_ramp.setToolTip(f'Voltage ramp speed of the ISEG crate in % of the nominal voltage per second (applies to all channels, press enter to apply),\ne.g. 1 %/s = 10 V/s for a 1 kV channel (range 0 ... {DefaultParams.psu_ramp_speed_maximum:g} %/s)')
        self.spinbox_advanced_settings_ramp.editingFinished.connect(lambda: self.setRampSpeed(self.spinbox_advanced_settings_ramp.value()))
        self.ramp_speed_hbox.addWidget(self.label_ramp_speed)
        self.ramp_speed_hbox.addWidget(self.spinbox_advanced_settings_ramp)

        self.control_hbox = QHBoxLayout()
        self.control_hbox.setAlignment(Qt.AlignmentFlag.AlignLeft)
        self.control_vbox.addLayout(self.control_hbox)

        self.control_grid = InsertingGridLayout()
        self.control_hbox.addLayout(self.control_grid)

        # Labels
        self.control_grid.addWidgets(
            None,
            QLabel('Polarity'),
            QLabel('Set [V]'),
            QLabel('Voltage'),
            QLabel('Current'),
            QLabel('On'),
            (QLabel('Limit [mA]'), 2)
        )

        # one row per channel (channel of the device and of scripts), the names can be changed by double-clicking them
        self.channel_names = GlobalConf.getChannelNames('PSU', DefaultParams.psu_channel_names)
        limit_range = (DefaultParams.psu_current_limit_minimum, DefaultParams.psu_current_limit_maximum)
        self.limit_rows = []
        for channel, name in enumerate(self.channel_names):
            self.limit_rows.append(CurrentLimitRow(name, channel, self.setCurrentLimit, input_range=limit_range))
        self.channel_rows = [
            VoltageChannelRow(
                self.control_grid,
                name,
                channel,
                set_voltage=self.setVoltage,
                set_output=self.setOutput,
                set_polarity=self.setPolarity,
                limit_row=self.limit_rows[channel],
                voltage_maximum=self.voltage_maximum,
                voltage_deviation=self.voltage_deviation,
                current_maximum=self.current_maximum,
                voltage_decimals=DefaultParams.psu_voltage_decimals,
                voltage_step=10 ** -DefaultParams.psu_voltage_decimals,
                rename=self.renameChannel
            )
            for channel, name in enumerate(self.channel_names)
        ]
        self.publishChannelNames()

        # Ramp Group Box
        self.ramp_group_box = QGroupBox('Ramp')
        self.addWidget(self.ramp_group_box)

        self.ramp_hbox = QHBoxLayout()
        self.ramp_hbox.setAlignment(Qt.AlignmentFlag.AlignLeft)
        self.ramp_group_box.setLayout(self.ramp_hbox)

        self.ramp_grid = InsertingGridLayout()
        self.ramp_hbox.addLayout(self.ramp_grid)

        # Time
        self.label_ramp_time = QLabel('Time [min]')
        self.spinbox_ramp_time = SpinBox(
            default=self.time_ramp_default,
            step_size=1,
            input_range=(0, DefaultParams.psu_time_ramp_maximum),
            buttons=False
        )
        self.spinbox_ramp_time.setToolTip('Duration of the software voltage ramp in minutes')
        self.ramp_grid.addWidgets(
            self.label_ramp_time,
            self.spinbox_ramp_time
        )

        # Final Value
        self.label_ramp_final = QLabel('Target Voltage [V]')
        self.spinbox_ramp_voltage = DoubleSpinBox(
            default=0,
            step_size=10 ** -DefaultParams.psu_voltage_decimals,
            input_range=(0, self.voltage_maximum),
            decimals=DefaultParams.psu_voltage_decimals,
            buttons=False
        )
        self.spinbox_ramp_voltage.setToolTip('Final voltage of the software voltage ramp')
        self.ramp_grid.addWidgets(
            self.label_ramp_final,
            self.spinbox_ramp_voltage
        )

        # Channel
        self.label_ramp_channel = QLabel('Channel')
        self.combobox_ramp_channel = ComboBox(default=0, entries=[row.name for row in self.channel_rows])
        self.combobox_ramp_channel.setToolTip('Channel that is ramped')
        self.ramp_grid.addWidgets(
            self.label_ramp_channel,
            self.combobox_ramp_channel
        )

        # Start
        self.status_ramp = QLabel('Remaining time:')
        self.status_remaining_ramp = DisplayLabel(value=0, target_value=0, deviation=1, unit='min')
        self.status_remaining_ramp.setToolTip('Remaining time of the voltage ramp')
        self.indicator_ramp = IndicatorLed()
        self.indicator_ramp.setToolTip('Green while a voltage ramp is running')
        self.button_ramp = QPushButton('Start ramp')
        self.button_ramp.setToolTip('Start/stop the slow voltage ramp of the selected channel (voltage is changed step by step)')
        self.button_ramp.clicked.connect(self.startRampVoltage)
        self.ramp_grid.addWidgets(
            self.status_ramp,
            self.status_remaining_ramp,
            self.indicator_ramp,
            self.button_ramp
        )

        # grouped lists for the device callbacks
        self.all_channels_selector = '0-3'
        self.indicators = [row.indicator for row in self.channel_rows]
        self.status_voltages = [row.status_voltage for row in self.channel_rows]
        self.status_currents = [row.status_current for row in self.channel_rows]
        self.button_polarities = [row.button_polarity for row in self.channel_rows]
        self.spinbox_voltages = [row.spinbox_voltage for row in self.channel_rows]
        self.indicator_limits = [row.indicator_limit for row in self.limit_rows]
        self.spinbox_limit_currents = [row.spinbox_limit for row in self.limit_rows]

        self.reset()

        last_connection = GlobalConf.getConnection('psu')
        if last_connection:
            self.connect(last_connection, False)

    def updateLoop(self):
        """Called by timer; Updates actual voltages"""

        reading_age = self.device_wrapper.threaded_connection.secondsSinceLastResult()
        self.status_reading_age.setAge(reading_age, self.indicator_connection.value())

        if not self.checkConnection(False):
            return

        def checkVoltageOn(states: list[float]):
            """Shows which outputs are on"""

            if len(states) != len(self.indicators) != len(self.status_voltages):
                GlobalConf.logger.error(f'High voltage indicators cannot be set, expected {len(self.indicators)} values, got {len(states)}')
                return

            for indicator, status_voltage, state in zip(self.indicators, self.status_voltages, states):
                state = bool(state)
                indicator.setValue(state)

                if not state:
                    status_voltage.setTargetValue(0)

        self.device_wrapper.threaded_connection.callback(
            checkVoltageOn,
            self.device_wrapper.threaded_connection.readVoltageOn(self.all_channels_selector)
        )

        def measureVoltage(voltages: list[float]):
            """Shows the measured voltages"""

            if len(voltages) != len(self.status_voltages):
                GlobalConf.logger.error(f'Measured voltages cannot be set, expected {len(self.status_voltages)} values, got {len(voltages)}')
                return

            if not all(isinstance(voltage, float) for voltage in voltages):
                GlobalConf.logger.error(f'Measured voltages cannot be set, types of voltages are: {[type(voltage) for voltage in voltages]}, expected only <float>s')
                return

            for status_voltage, voltage in zip(self.status_voltages, voltages):
                status_voltage.setValue(voltage)

        self.device_wrapper.threaded_connection.callback(
            measureVoltage,
            self.device_wrapper.threaded_connection.measureVoltage(self.all_channels_selector)
        )

        def measureCurrent(currents: list[float]):
            """Shows the measured currents and if a current limit is reached"""

            if len(currents) != len(self.status_currents):
                GlobalConf.logger.error(f'Measured currents cannot be set, expected {len(self.status_currents)} values, got {len(currents)}')
                return

            if not all(isinstance(current, float) for current in currents):
                GlobalConf.logger.error(f'Measured currents cannot be set, types of currents are: {[type(current) for current in currents]}, expected only <float>s')
                return

            rows = zip(self.status_currents, self.indicator_limits, self.spinbox_limit_currents, currents)
            for status_current, indicator_limit, spinbox_limit_current, current in rows:
                status_current.setValue(current)
                indicator_limit.setValue(current >= spinbox_limit_current.value() / 1000)

        self.device_wrapper.threaded_connection.callback(
            measureCurrent,
            self.device_wrapper.threaded_connection.measureCurrent(self.all_channels_selector)
        )

        def checkPolarity(polarities: list[bool]):
            """Shows the polarities of the channels"""

            if len(polarities) != len(self.button_polarities):
                GlobalConf.logger.error(f'Measured polarities cannot be set, expected {len(self.button_polarities)} values, got {len(polarities)}')
                return

            for button_polarity, polarity in zip(self.button_polarities, polarities):
                button_polarity.polarityChange(polarity)

        self.device_wrapper.threaded_connection.callback(
            checkPolarity,
            self.device_wrapper.threaded_connection.configureOutputPolarityGet(self.all_channels_selector)
        )

    def updateAllValues(self):
        """Updates all values"""

        if not self.checkConnection(False):
            return

        self.updateLoop()

        # input fields limited to the nominal values of the channels (before the set values are read)
        def nominalVoltages(voltages: list[float]):
            """Limits the voltage fields to the nominal voltages"""

            maxima = nominalMaxima(voltages, len(self.channel_rows), [self.voltage_maximum] * len(self.channel_rows))
            if maxima is None:
                return
            for row, maximum in zip(self.channel_rows, maxima):
                row.setVoltageMaximum(maximum)
            self.spinbox_ramp_voltage.setMaximum(max(maxima))

        self.device_wrapper.threaded_connection.callback(
            nominalVoltages,
            self.device_wrapper.threaded_connection.readVoltageNominal(self.all_channels_selector)
        )

        def nominalCurrents(currents: list[float]):
            """Limits the current limit fields to the nominal currents"""

            preferences = [DefaultParams.psu_current_limit_maximum] * len(self.limit_rows)
            maxima = nominalMaxima(currents, len(self.limit_rows), preferences, 1000)
            if maxima is None:
                return
            for row, maximum in zip(self.limit_rows, maxima):
                row.setLimitMaximum(maximum)

        self.device_wrapper.threaded_connection.callback(
            nominalCurrents,
            self.device_wrapper.threaded_connection.readCurrentNominal(self.all_channels_selector)
        )

        def readVoltage(voltages: list[float]):
            """Shows the set voltages of the device"""

            if len(voltages) != len(self.spinbox_voltages) != len(self.status_voltages):
                GlobalConf.logger.error(f'Set voltages cannot be set, expected {len(self.spinbox_voltages)} values, got {len(voltages)}')
                return

            for spinbox_voltage, status_voltage, voltage in zip(self.spinbox_voltages, self.status_voltages, voltages):
                voltage = abs(voltage)
                spinbox_voltage.setValue(voltage)
                status_voltage.setTargetValue(voltage)

        self.device_wrapper.threaded_connection.callback(
            readVoltage,
            self.device_wrapper.threaded_connection.readVoltage(self.all_channels_selector)
        )

        def readCurrentLimit(currents: list[float]):
            """Shows the current limits of the device in mA"""

            if len(currents) != len(self.spinbox_limit_currents):
                GlobalConf.logger.error(f'Set currents cannot be set, expected {len(self.spinbox_limit_currents)} values, got {len(currents)}')
                return

            for (spinbox_limit_current, current) in zip(self.spinbox_limit_currents, currents):
                spinbox_limit_current.setValue(current * 1000)

        self.device_wrapper.threaded_connection.callback(
            readCurrentLimit,
            self.device_wrapper.threaded_connection.readCurrent(self.all_channels_selector)
        )

        self.device_wrapper.threaded_connection.callback(
            self.spinbox_advanced_settings_ramp.setValue,
            self.device_wrapper.threaded_connection.configureRampVoltageGet()
        )

    def setVoltage(self, channel: int, voltage: float):
        """
        Sets voltage to specified channel

        :param channel: channel to be set
        :param voltage: voltage to be set
        """

        if not self.checkConnection():
            return

        self.status_voltages[channel].setTargetValue(voltage)
        self.device_wrapper.threaded_connection.voltageSet(channel, voltage)

    def setCurrentLimit(self, channel: int, current: float):
        """
        Sets current limit to specified channel

        :param channel: channel to be set
        :param current: current to be set
        """

        if not self.checkConnection():
            return

        self.device_wrapper.threaded_connection.currentSet(channel, current / 1000)

    def setOutput(self, channel: int, state: bool):
        """
        Sets output state to specified channel

        :param channel: channel to be set
        :param state: state of output to be set
        """

        if not self.checkConnection():
            return

        if state:
            self.device_wrapper.threaded_connection.voltageOn(channel)
            self.status_voltages[channel].setTargetValue(self.spinbox_voltages[channel].value())
        else:
            self.device_wrapper.threaded_connection.voltageOff(channel)
            self.status_voltages[channel].setTargetValue(0)

    def setRampSpeed(self, speed: float):
        """
        Sets the voltage ramp speed of the crate (all channels)

        :param speed: ramp speed in % of the nominal voltage per second
        """

        if not self.checkConnection():
            return

        self.device_wrapper.threaded_connection.configureRampVoltageSet(speed)

    def setPolarity(self, channel: int, polarity: bool):
        """
        Sets the polarity of a channel (only if its output is off)

        :param channel: channel to be set
        :param polarity: polarity (True: positive, False: negative) to be set
        """

        if not self.checkConnection():
            return

        if self.button_polarities[channel].state == polarity:
            return

        if self.indicators[channel].value() and not self.active_message_box:
            self.active_message_box = True
            showMessageBox(
                None,
                QMessageBox.Icon.Information,
                'Polarity switch',
                'Polarity can only be switched if high voltage of the same channel is turned off'
            )
            self.active_message_box = False
            return

        self.device_wrapper.threaded_connection.configureOutputPolaritySet(channel, polarity)

        # TODO: set all other channels on again - do we need to do this??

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
                'ISEG crate power supply is not connected, please connect first!'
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

        connect = self.device_wrapper.threaded_connection.isDummy()

        self.unconnect()

        if connect:
            # opening (serial port, echo detection, identification) runs in the background, the GUI does not hang
            connection = ISEGConnection(
                comport,
                echo=ISEGConnection.EchoMode.ECHO_AUTO,
                cleaning=True,
                strict='iseg Spezialelektronik GmbH,NR040060r4050000200,8200005,1.74'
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
        self.device_wrapper.threaded_connection = ThreadedISEGConnection(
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

        GlobalConf.logger.info(f'Connection error! Could not connect to ISEG crate power supply on port "{comport}", because of: {error}')

        if messagebox:
            showMessageBox(
                None,
                QMessageBox.Icon.Critical,
                'Connection error!',
                f'Could not connect to ISEG crate power supply on port "{comport}"!',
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

    def publishChannelNames(self):
        """Channel numbers of scripts -> names, for the script editor"""
        GlobalConf.device_channels['PSU'] = dict(enumerate(self.channel_names))

    def renameChannel(self, channel: int):
        """Asks for a new name of a channel (double-click on its name), stored in the settings"""

        default = DefaultParams.psu_channel_names[channel]
        name = askChannelName(self.parentWidget(), 'PSU', channel, self.channel_names[channel], default)
        if name is None:
            return
        GlobalConf.setChannelName('PSU', channel, name)
        self.channel_names[channel] = name or default
        self.channel_rows[channel].setName(self.channel_names[channel])
        self.publishChannelNames()
        GlobalConf.logger.info(f'PSU: channel {channel} renamed to "{self.channel_names[channel]}"')

    def connectionLost(self):
        """Called if the connection to the device was lost: disconnects and tries to reconnect periodically"""

        GlobalConf.logger.warning('PSU: Connection lost')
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

        self.device_wrapper.threaded_connection.close()
        self.device_wrapper.threaded_connection = ThreadedDummyConnection()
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

    def startRampVoltage(self):
        """Starts the voltage ramp with defined parameters"""

        if self.ramp_timer.isActive():
            self.stopRampVoltage()
            return

        self.ramp_timer.start()
        self.ramp_start_time = datetime.now()
        self.ramp_channel = self.combobox_ramp_channel.currentIndex()
        self.ramp_start_voltage = abs(self.status_voltages[self.ramp_channel].value)

        # disable input fields
        self.spinbox_ramp_time.setEnabled(False)
        self.spinbox_ramp_voltage.setEnabled(False)
        self.combobox_ramp_channel.setEnabled(False)
        self.indicator_ramp.setValue(True)
        self.button_ramp.setText('Stop Ramp')
        self.spinbox_voltages[self.ramp_channel].setEnabled(False)

        self.status_remaining_ramp.setValue(self.spinbox_ramp_time.value())

    def stopRampVoltage(self):
        """Stops the voltage ramp"""

        self.ramp_timer.stop()

        # enable input fields
        self.spinbox_ramp_time.setEnabled(True)
        self.spinbox_ramp_voltage.setEnabled(True)
        self.combobox_ramp_channel.setEnabled(True)
        self.indicator_ramp.setValue(False)
        self.button_ramp.setText('Start Ramp')
        self.spinbox_voltages[self.ramp_channel].setEnabled(True)

        # reset input values
        self.spinbox_ramp_time.setValue(self.time_ramp_default)
        self.spinbox_ramp_voltage.reset()
        self.combobox_ramp_channel.setCurrentIndex(0)
        self.status_remaining_ramp.setDeviation(1)
        self.status_remaining_ramp.setValue(0)

    def updateRamp(self):
        """Called periodically to update the voltage ramp"""

        time_available = self.spinbox_ramp_time.value() * 60
        time_spent = (datetime.now() - self.ramp_start_time).total_seconds()
        time_remaining = time_available - time_spent

        if time_remaining > 0:
            self.status_remaining_ramp.setValue(time_remaining / 60)
            voltage_change = self.ramp_start_voltage - self.spinbox_ramp_voltage.value()
            new_voltage = self.ramp_start_voltage - voltage_change * time_spent / time_available
        else:
            new_voltage = self.spinbox_ramp_voltage.value()
            self.stopRampVoltage()

        self.spinbox_voltages[self.ramp_channel].setValue(new_voltage)
        self.setVoltage(self.ramp_channel, new_voltage)

    def reset(self):
        """Resets everything to default"""

        self.device_wrapper.threaded_connection.close()
        if self.connection is not None:
            self.connection.close()

        self.indicator_connection.setValue(False)
        self.button_connection.setConnected(False)

        for row in self.channel_rows + self.limit_rows:
            row.reset()

        self.spinbox_advanced_settings_ramp.reset()
        self.stopRampVoltage()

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
        self.device_wrapper.threaded_connection.close()

        # remember the port if connected or if the connection was lost (not if the user disconnected)
        last_connection = ''
        if self.connection is not None or self.auto_reconnect.active or was_connecting:
            last_connection = self.last_port or self.combobox_connection.getValue(text=True)
        self.auto_reconnect.stop()
        if self.connection is not None:
            self.connection.close()

        GlobalConf.updateConnections(psu=last_connection)

    def databaseLabels(self) -> dict[str, tuple[str, str]]:
        """Returns the labels of the channels for the database as {database_column: (label, unit)}"""

        labels = {}
        for row in self.channel_rows:
            labels[f'Channel{row.channel}_Voltage'] = (f'{row.name} Voltage', 'V')
            labels[f'Channel{row.channel}_Current'] = (f'{row.name} Current', 'A')
        return labels

    def log(self, db: DB):
        """
        Called to log all important value

        :param db: database class
        """

        if not self.checkConnection(False):
            return

        values = []
        for row in self.channel_rows:
            values.extend([row.status_voltage.value, row.status_current.value])
        db.insertPSU(*values)
