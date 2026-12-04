from datetime import datetime
from pathlib import Path
from time import monotonic


import numpy as np

import pyqtgraph as pg


from PyQt6.QtCore import Qt, QTimer, QRectF
from PyQt6.QtWidgets import (
    QVBoxLayout, QHBoxLayout, QBoxLayout, QLabel, QPushButton, QGroupBox, QMessageBox, QWidget, QComboBox, QListView
)


from Config.GlobalConf import GlobalConf, DefaultParams
from Config.StylesConf import Colors

from DB.db import DB

from Socket.CommandServer import DeviceCameraWrapper

from Utility.Layouts import InsertingGridLayout, DoubleSpinBox, SpinBox, IndicatorLedButton, ConnectionRow
from Utility.AutoReconnect import AutoReconnect, EventLog
from Utility.Dialogs import showMessageBox
from Utility.Icons import getIcon

from Connection.Camera import CameraConnection, listCameras, backendHelp, availableBackend, beamStatistics, saveImageFiles, IMAGE_FOLDER
from Connection.Threaded import ThreadedCameraConnection, ThreadedDummyConnection


class CameraVBoxLayout(QVBoxLayout):
    """
    Panel for a FLIR/Teledyne camera (as used with SpinView): live image, exposure, gain, beam statistics, saving images
    """

    # failed images in a row after which the acquisition is restarted / the camera is reconnected
    restart_after = 3
    reconnect_after = 6
    max_recovers = 2

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.active_message_box = False

        # automatic reconnect after a lost connection
        self.last_port = ''
        self.auto_reconnect = AutoReconnect('Camera', self.reconnect)

        self.device_wrapper = DeviceCameraWrapper()
        self.connection: None | CameraConnection = None

        self.image: np.ndarray | None = None
        self.maximum_value = 4095
        self.grab_pending = False
        self.frame_times: list[float] = []
        # failed images in a row (a camera that stopped sending images is restarted and then reconnected)
        self.failed_grabs = 0
        # the live image was running when the connection was lost, it is started again after the reconnect
        self.resume_live = False
        # reconnects without an image in between (the live image is stopped after <max_recovers>)
        self.recover_count = 0
        # statistics of the latest image and when it arrived (monotonic), for the logging
        self.beam_statistics: dict | None = None
        self.beam_time = 0.
        self.image_folder = IMAGE_FOLDER

        self.live_timer = QTimer()
        self.live_timer.setInterval(DefaultParams.camera_live_interval)
        self.live_timer.timeout.connect(self.grabImage)

        # beam log into a file (also started by scripts): the panel shows it and runs the live image meanwhile
        self.beam_log_active = False
        # the live image was started for the beam log (it is stopped with the log)
        self.live_for_beam_log = False
        self.beam_log_timer = QTimer()
        self.beam_log_timer.setInterval(500)
        self.beam_log_timer.timeout.connect(self.checkBeamLog)
        self.beam_log_timer.start()

        # connection, settings and beam: above the image, next to it when the panel is popped out (<setPoppedOut>)
        self.controls_widget = QWidget()
        self.controls_vbox = QVBoxLayout(self.controls_widget)
        self.controls_vbox.setContentsMargins(0, 0, 0, 0)
        self.controls_vbox.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.addWidget(self.controls_widget)

        # Connection Group Box
        self.connection_group_box = QGroupBox('Connection')
        self.controls_vbox.addWidget(self.connection_group_box)
        self.connection_vbox = QVBoxLayout()
        self.connection_group_box.setLayout(self.connection_vbox)

        # one row like the panels of the Control tab (left aligned, no gaps)
        self.connection_hbox = QHBoxLayout()
        self.connection_hbox.setAlignment(Qt.AlignmentFlag.AlignLeft)
        self.connection_vbox.addLayout(self.connection_hbox)
        self.connection_grid = InsertingGridLayout()
        self.connection_hbox.addLayout(self.connection_grid)

        self.connection_row = ConnectionRow('the camera', self.manualConnect, self.setCamerasComboBox)
        self.connection_row.combobox.setToolTip('Camera')
        self.connection_row.button.setToolTip('Connect to / disconnect from the selected camera')
        self.connection_row.button_refresh.setToolTip('Refresh camera list')
        # the long camera names would make the controls (popped out next to the image) wide: the box is cut, the
        # list shows the whole names
        combobox = self.connection_row.combobox
        combobox.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        combobox.setMinimumContentsLength(24)
        combobox.setView(QListView())
        combobox.view().setTextElideMode(Qt.TextElideMode.ElideNone)
        combobox.view().setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.connection_grid.addWidgets(*self.connection_row.widgets())

        # the backend is only shown as line if none is installed (with the installation hint), else as tooltip
        self.label_backend = QLabel(backendHelp())
        self.label_backend.setWordWrap(True)
        self.label_backend.setToolTip('Library that is used to talk to the cameras')
        self.connection_vbox.addWidget(self.label_backend)
        if availableBackend():
            self.label_backend.hide()
            self.connection_row.label.setToolTip(backendHelp())
            self.connection_row.combobox.setToolTip(f'Camera ({backendHelp()})')

        # Settings Group Box
        self.settings_group_box = QGroupBox('Settings')
        self.controls_vbox.addWidget(self.settings_group_box)
        self.settings_hbox = QHBoxLayout()
        self.settings_hbox.setAlignment(Qt.AlignmentFlag.AlignLeft)
        self.settings_group_box.setLayout(self.settings_hbox)
        self.settings_grid = InsertingGridLayout()
        self.settings_hbox.addLayout(self.settings_grid)

        self.label_exposure = QLabel('Exposure [µs]')
        self.spinbox_exposure = DoubleSpinBox(default=10000, step_size=100, input_range=(1, 3E7), decimals=0, buttons=False)
        self.spinbox_exposure.setToolTip('Exposure time in µs (press enter to apply, clipped to the range of the camera)')
        self.spinbox_exposure.editingFinished.connect(self.setExposure)
        self.status_exposure = QLabel('')
        self.status_exposure.setToolTip('Exposure time set in the camera')
        self.settings_grid.addWidgets(self.label_exposure, self.spinbox_exposure, self.status_exposure)

        self.label_gain = QLabel('Gain [dB]')
        self.spinbox_gain = DoubleSpinBox(default=0, step_size=1, input_range=(0, 48), decimals=1, buttons=False)
        self.spinbox_gain.setToolTip('Gain in dB (press enter to apply, clipped to the range of the camera)')
        self.spinbox_gain.editingFinished.connect(self.setGain)
        self.status_gain = QLabel('')
        self.status_gain.setToolTip('Gain set in the camera')
        self.settings_grid.addWidgets(self.label_gain, self.spinbox_gain, self.status_gain)

        # the live button changes its icon, text and color, so it is clear at a glance if the live image is running
        self.button_live = QPushButton('Start live')
        self.button_live.setIcon(getIcon('play.svg'))
        self.button_live.setToolTip('Start the live image')
        self.button_live.pressed.connect(self.toggleLive)
        self.button_single = QPushButton('Single image')
        self.button_single.setIcon(getIcon('camera.svg'))
        self.button_single.setToolTip('Take one image (not available while the live image is running)')
        self.button_single.pressed.connect(self.grabImage)
        self.button_save = QPushButton('Save image')
        self.button_save.setIcon(getIcon('save.svg'))
        self.button_save.setToolTip(f'Save the current image as PNG (8 bit, for viewing) and NPY (raw values) into "{self.image_folder}"')
        self.button_save.pressed.connect(self.saveImage)
        self.settings_grid.addWidgets(self.button_live, self.button_single, self.button_save)

        self.button_auto_levels = IndicatorLedButton('Auto levels', initial_state=False)
        self.button_auto_levels.setToolTip('Adjust the color scale to every image (otherwise use the histogram on the right)')
        self.button_crosshair = IndicatorLedButton('Crosshair', initial_state=True)
        self.button_crosshair.setToolTip('Show the centroid of the beam')
        self.button_crosshair.clicked.connect(self.updateCrosshair)
        self.button_roi = IndicatorLedButton(
            'ROI',
            initial_state=GlobalConf.settings.value(GlobalConf.camera_roi_active_name, defaultValue=False, type=bool)
        )
        self.button_roi.setToolTip('Only use the pixels inside the green rectangle for the beam (crosshair, FWHM, maximum, saturation),\ne.g. to ignore reflections. Move the rectangle by dragging it, resize it with the handles at the corners.\nLeave some space around the beam: the background is taken from the border of the ROI.\nAlso used for "Log beam", the beam file and CAMERA:captureImage.')
        self.button_roi.clicked.connect(self.roiToggled)
        self.button_log = IndicatorLedButton('Log beam', initial_state=False)
        self.button_log.setToolTip('Store the centroid (crosshair), FWHM, maximum and saturation of the beam in the database at every logging interval\n(History tab, table "Camera"). Only new images are logged, so the live image must run. Off after a restart.')
        self.button_log.clicked.connect(self.logToggled)
        self.button_beam_file = IndicatorLedButton('Beam file', initial_state=False)
        self.button_beam_file.setToolTip(self.beamFileToolTip())
        self.button_beam_file.clicked.connect(self.beamFileToggled)
        # at most 3 widgets per row: narrow, so the image gets the space when the panel is popped out
        self.settings_grid.addWidgets(self.button_auto_levels, self.button_crosshair, self.button_roi)

        # options of the beam file (used when it is started in the panel, scripts pass their own)
        self.label_beam_every = QLabel('Beam file: every')
        self.spinbox_beam_every = SpinBox(
            default=GlobalConf.settings.value(GlobalConf.camera_beam_every_name, defaultValue=1, type=int),
            step_size=1,
            input_range=(1, 10000),
            buttons=True
        )
        images_per_second = 1000 / max(DefaultParams.camera_live_interval, 1)
        self.spinbox_beam_every.setToolTip(f'Only every n-th image is written into the beam file (1: every image).\nThe live image runs with about {images_per_second:.0f} images/s (or slower with a long exposure),\ne.g. 10 gives about 3 rows per second. Scripts: CAMERA:startBeamLog(name, every=10)')
        self.spinbox_beam_every.valueChanged.connect(self.saveBeamFileOptions)
        self.label_beam_every_unit = QLabel('. image')
        self.button_beam_images = IndicatorLedButton(
            'Raw images',
            initial_state=GlobalConf.settings.value(GlobalConf.camera_beam_images_name, defaultValue=False, type=bool)
        )
        self.button_beam_images.setToolTip(
            'Also save the raw values of every logged image as NPY into a folder next to the beam file\n'
            '(Images/beam/<name>_<date>_<time>/<frame>.npy, the file name is in the column "image").\n'
            'Needs a lot of disk space: a 1.3 MP image is 2.6 MB, 30 images/s are 4.7 GB per minute; use "every" to reduce it.\n'
            'Scripts: CAMERA:startBeamLog(name, every=10, save_images=True)'
        )
        self.button_beam_images.clicked.connect(self.saveBeamFileOptions)
        self.settings_grid.addWidgets(self.button_log, self.button_beam_file, self.button_beam_images)
        self.settings_grid.addWidgets(self.label_beam_every, self.spinbox_beam_every, self.label_beam_every_unit)

        # scale line: a line of known length in the image gives the beam in µm as well
        self.button_scale = IndicatorLedButton(
            'Scale',
            initial_state=GlobalConf.settings.value(GlobalConf.camera_scale_active_name, defaultValue=False, type=bool)
        )
        self.button_scale.setToolTip(
            'Show the beam in µm as well (panel, "Log beam", beam file, CAMERA:captureImage).\n'
            'Place the yellow line on something of known length in the image (drag its ends or the whole line)\n'
            'and enter that length. The scale is the same in x and y (square pixels, target facing the camera).'
        )
        self.button_scale.clicked.connect(self.scaleToggled)
        self.spinbox_scale_length = DoubleSpinBox(
            default=GlobalConf.settings.value(GlobalConf.camera_scale_length_name, defaultValue=1., type=float),
            step_size=0.1,
            input_range=(0.001, 10000),
            decimals=3,
            buttons=False
        )
        self.spinbox_scale_length.setSuffix(' mm')
        self.spinbox_scale_length.setToolTip('Real length of the yellow scale line in mm (press enter to apply)')
        self.spinbox_scale_length.editingFinished.connect(self.scaleChanged)
        self.status_scale = QLabel('')
        self.status_scale.setToolTip('Scale from the length of the scale line')
        self.settings_grid.addWidgets(self.button_scale, self.spinbox_scale_length, self.status_scale)

        # Beam statistics
        self.statistics_group_box = QGroupBox('Beam')
        self.controls_vbox.addWidget(self.statistics_group_box)
        self.statistics_hbox = QHBoxLayout()
        self.statistics_hbox.setAlignment(Qt.AlignmentFlag.AlignLeft)
        self.statistics_group_box.setLayout(self.statistics_hbox)
        self.statistics_grid = InsertingGridLayout()
        self.statistics_hbox.addLayout(self.statistics_grid)

        self.status_maximum = QLabel('-')
        self.status_maximum.setToolTip('Maximum pixel value and fraction of saturated pixels (red if saturated: reduce exposure/gain)')
        self.status_centroid = QLabel('-')
        self.status_centroid.setToolTip('Centroid of the beam (x, y) in pixels (and µm with "Scale")')
        self.status_width = QLabel('-')
        self.status_width.setToolTip('FWHM of the beam (x, y; area above half the maximum) in px (and µm with "Scale")')
        self.status_fps = QLabel('-')
        self.status_fps.setToolTip('Displayed images per second')
        # one value per row: narrow, so the image gets the space when the panel is popped out
        self.statistics_grid.addWidgets(QLabel('Maximum'), self.status_maximum)
        self.statistics_grid.addWidgets(QLabel('Centroid'), self.status_centroid)
        self.statistics_grid.addWidgets(QLabel('FWHM'), self.status_width)
        self.statistics_grid.addWidgets(QLabel('Frame rate'), self.status_fps)

        # Image
        self.image_view = pg.ImageView()
        self.image_view.setMinimumSize(400, 300)
        self.image_view.ui.roiBtn.hide()
        self.image_view.ui.menuBtn.hide()
        self.image_view.setToolTip('Camera image (zoom with the mouse wheel, color scale with the histogram on the right)')
        self.crosshair_x = pg.InfiniteLine(angle=90, movable=False, pen=pg.mkPen(Colors.color_red, width=1))
        self.crosshair_y = pg.InfiniteLine(angle=0, movable=False, pen=pg.mkPen(Colors.color_red, width=1))
        self.image_view.getView().addItem(self.crosshair_x)
        self.image_view.getView().addItem(self.crosshair_y)
        self.addWidget(self.image_view, stretch=1)

        # region of interest for the beam statistics (whole pixels, handles at all corners)
        roi_x, roi_y, roi_width, roi_height = self.savedRoi()
        self.roi = pg.RectROI(
            (roi_x, roi_y),
            (roi_width, roi_height),
            pen=pg.mkPen(Colors.color_green, width=2),
            translateSnap=True,
            scaleSnap=True,
            snapSize=1
        )
        self.roi.addScaleHandle([0, 0], [1, 1])
        self.roi.addScaleHandle([1, 0], [0, 1])
        self.roi.addScaleHandle([0, 1], [1, 0])
        self.roi.setZValue(10)
        self.roi.sigRegionChangeFinished.connect(self.roiChanged)
        self.image_view.getView().addItem(self.roi)
        self.roi.setVisible(self.button_roi.value())

        # scale line (drag the ends or the whole line)
        self.scale_line = pg.LineSegmentROI(self.savedScaleLine(), pen=pg.mkPen(Colors.color_yellow, width=2))
        self.scale_line.setZValue(11)
        self.scale_line.sigRegionChanged.connect(self.showScale)
        self.scale_line.sigRegionChangeFinished.connect(self.scaleChanged)
        self.image_view.getView().addItem(self.scale_line)
        self.scale_line.setVisible(self.button_scale.value())
        self.showScale()

        # the labels with changing text get a fixed width (after the style sheet is applied)
        QTimer.singleShot(0, self.fixLabelWidths)

        self.reset()

        last_connection = GlobalConf.getConnection('camera')
        if last_connection and last_connection in (self.connection_row.combobox.entries_save or []):
            self.connect(last_connection, False)

    def setPoppedOut(self, popped_out: bool):
        """
        Layout of the panel: popped out (a whole monitor) the image is on the left and takes all the space, the
        settings are a column on the right; in the Monitor tab the settings are above the image

        :param popped_out: the panel is popped out
        """

        self.setDirection(QBoxLayout.Direction.RightToLeft if popped_out else QBoxLayout.Direction.TopToBottom)
        # popped out the image takes the whole height of the window, in the tab the panel is aligned at the top
        self.setAlignment(Qt.AlignmentFlag(0) if popped_out else Qt.AlignmentFlag.AlignTop)
        self.fixLabelWidths()
        # the image fills the new space (after the new layout is applied)
        if self.image is not None:
            QTimer.singleShot(0, lambda: self.image_view.getView().autoRange())

    def fixLabelWidths(self):
        """
        Gives the labels with changing values the width of their longest text (and the beam labels two lines with the
        scale), so the controls (popped out next to the image) and thereby the image do not change their size with
        every new image
        """

        longest_texts = {
            self.status_exposure: '30000000 µs',
            self.status_gain: '48.0 dB',
            self.status_scale: '00000.000 µm/px',
            self.status_maximum: '65535 / 65535 (100.00 % sat.)',
            self.status_centroid: '000000.0, 000000.0 µm',
            self.status_width: '000000.0, 000000.0 µm',
            self.status_fps: '000.0 fps',
        }
        for label, text in longest_texts.items():
            label.setMinimumWidth(label.fontMetrics().horizontalAdvance(text) + 4)
        lines = 2 if self.button_scale.value() else 1
        for label in [self.status_centroid, self.status_width]:
            label.setMinimumHeight(label.fontMetrics().lineSpacing() * lines)

    def manualConnect(self):
        """Connect/disconnect button pressed by the user (stops automatic reconnecting, logged as event)"""

        was_connected = self.connection_row.indicator.value()
        self.auto_reconnect.stop()
        self.resume_live = False
        self.connect()
        self.auto_reconnect.logManual(was_connected, self.connection_row.indicator.value())

    def connectionLost(self):
        """Called if the connection to the camera was lost: disconnects and tries to reconnect periodically"""

        GlobalConf.logger.warning('Camera: Connection lost')
        self.resume_live = self.resume_live or self.live_timer.isActive()
        self.unconnect()
        if self.last_port:
            self.auto_reconnect.start()

    def reconnect(self) -> bool:
        """Tries to reconnect silently to the last camera (and starts a running live image again), True if connected"""

        if not self.device_wrapper.threaded_connection.isDummy():
            return True
        self.connect(self.last_port, False)
        if not self.connection_row.indicator.value():
            return False
        if self.resume_live:
            self.resume_live = False
            self.startLive()
        return True

    def recover(self):
        """Reconnects to a camera that sends no images anymore (keeps the live image running)"""

        if self.recover_count >= self.max_recovers:
            GlobalConf.logger.error(f'Camera: still no image after {self.recover_count} reconnects, live image stopped')
            EventLog.log(
                'Camera',
                'live_stopped',
                f'Still no image after {self.recover_count} reconnects, live image stopped (check the camera/USB)',
                self.recover_count
            )
            self.stopLive()
            self.failed_grabs = 0
            self.recover_count = 0
            return
        self.recover_count += 1
        GlobalConf.logger.warning(f'Camera: still no image after restarting the acquisition, reconnecting')
        EventLog.log(
            'Camera',
            'reconnect',
            f'Still no image after restarting the acquisition ({self.failed_grabs} failed images), reconnecting',
            self.failed_grabs
        )

        self.resume_live = self.resume_live or self.live_timer.isActive()
        camera_id = self.last_port
        self.unconnect()
        if camera_id and self.reconnect():
            GlobalConf.logger.info('Camera: reconnected')
            return
        GlobalConf.logger.warning('Camera: reconnect failed, trying again periodically')
        if camera_id:
            self.auto_reconnect.start()

    def connect(self, camera_id: str = '', messagebox: bool = True):
        """
        Connect to given camera. If no camera is given, the selected camera will be connected to

        :param camera_id: id of camera (serial number or index)
        :param messagebox: show messagebox if failed
        """

        if not camera_id:
            camera_id = self.connection_row.combobox.getValue(save=True)
        self.setCamera(camera_id)

        connect = self.device_wrapper.threaded_connection.isDummy()

        self.unconnect()

        if not connect:
            return

        self.connection = CameraConnection(camera_id)
        try:
            self.connection.open()
            self.device_wrapper.threaded_connection = ThreadedCameraConnection(self.connection, self.connectionLost)
            # images of CAMERA:captureImage (scripts) are shown too
            self.device_wrapper.threaded_connection.worker.signal.result.connect(self.showCapturedImage)
            self.last_port = camera_id
            self.connection_row.setConnected(True)
            self.maximum_value = self.connection.getMaximumValue()
            self.connection.roi = self.roiValue()
            self.connection.scale = self.scaleValue()
            # without auto levels the color scale covers the full range of the camera
            self.image_view.setLevels(0, self.maximum_value)
            self.image_view.getHistogramWidget().setHistogramRange(0, self.maximum_value)
            self.setExposure()
            self.setGain()

        except ConnectionError as error:
            self.connection = None
            self.reset()
            GlobalConf.logger.info(f'Connection error! Could not connect to camera "{camera_id}", because of: {error}')
            if messagebox:
                showMessageBox(
                    None,
                    QMessageBox.Icon.Critical,
                    'Connection error!',
                    f'Could not connect to camera "{camera_id}"!',
                    f'<strong>Encountered Error:</strong><br>{error}',
                    expand_details=False
                )

    def unconnect(self):
        """Disconnect from the camera"""

        self.live_timer.stop()
        self.device_wrapper.threaded_connection.close()
        self.device_wrapper.threaded_connection = ThreadedDummyConnection()
        if self.connection is not None:
            self.connection.close()
            self.connection = None

        camera_id = self.connection_row.combobox.getValue(save=True)
        self.reset()
        self.setCamera(camera_id)

    def setCamera(self, camera_id: str):
        """Selects the camera in the list"""

        if self.connection_row.combobox.entries_save and camera_id in self.connection_row.combobox.entries_save:
            self.connection_row.combobox.setCurrentIndex(self.connection_row.combobox.entries_save.index(camera_id))

    def setCamerasComboBox(self):
        """Sets the available cameras in the combobox"""

        cameras = listCameras()
        self.connection_row.combobox.reinitialize(
            entries=[description for _, description in cameras],
            entries_save=[camera_id for camera_id, _ in cameras],
            tooltips=[f'Camera id: {camera_id}' if camera_id else 'There is no camera available' for camera_id, _ in cameras]
        )
        # the box is narrower than the names (see __init__): the list is as wide as the longest name
        view = self.connection_row.combobox.view()
        view.setMinimumWidth(view.sizeHintForColumn(0) + 2 * view.frameWidth() + 4)

    def reset(self):
        """Resets everything to default"""

        self.live_timer.stop()
        self.grab_pending = False
        self.failed_grabs = 0
        self.frame_times = []
        self.connection_row.setConnected(False)
        self.showLiveState(False)
        self.status_exposure.setText('')
        self.status_gain.setText('')
        self.status_fps.setText('-')
        self.setCamerasComboBox()

    def checkConnection(self, messagebox: bool = True) -> bool:
        """Checks if the camera is connected"""

        if self.connection_row.indicator.value():
            return True
        if messagebox and not self.active_message_box:
            self.active_message_box = True
            showMessageBox(
                None,
                QMessageBox.Icon.Warning,
                'Connection warning!',
                'Camera is not connected, please connect first!'
            )
            self.active_message_box = False
        return False

    def setExposure(self):
        """Sets the exposure time of the input field"""

        if not self.checkConnection(False):
            return
        threaded = self.device_wrapper.threaded_connection
        threaded.setExposure(self.spinbox_exposure.value())
        threaded.callback(
            lambda value: self.status_exposure.setText(f'{value:.0f} µs') if isinstance(value, float) else None,
            threaded.getExposure()
        )

    def setGain(self):
        """Sets the gain of the input field"""

        if not self.checkConnection(False):
            return
        threaded = self.device_wrapper.threaded_connection
        threaded.setGain(self.spinbox_gain.value())
        threaded.callback(
            lambda value: self.status_gain.setText(f'{value:.1f} dB') if isinstance(value, float) else None,
            threaded.getGain()
        )

    def toggleLive(self):
        """Starts/stops the live image"""

        if self.live_timer.isActive():
            self.stopLive()
            return
        self.startLive()

    def startLive(self):
        """Starts the live image"""

        if not self.checkConnection():
            return
        self.frame_times = []
        self.failed_grabs = 0
        self.live_timer.start()
        self.showLiveState(True)

    def stopLive(self):
        """Stops the live image"""

        self.resume_live = False
        self.live_timer.stop()
        self.showLiveState(False)

    def showLiveState(self, live: bool):
        """Shows if the live image is running: icon (green play / red stop) and text of the live button, single image button"""

        self.button_live.setText('Stop live' if live else 'Start live')
        self.button_live.setIcon(getIcon('abort.svg' if live else 'play.svg'))
        self.button_live.setToolTip('Stop the live image' if live else 'Start the live image')
        self.button_single.setEnabled(not live)

    def grabImage(self):
        """Requests one image (only one request at a time, so slow cameras do not fill the queue)"""

        self.connection_row.reading_age.setAge(
            self.device_wrapper.threaded_connection.secondsSinceLastResult(),
            self.connection_row.indicator.value()
        )
        if self.grab_pending or not self.checkConnection(not self.live_timer.isActive()):
            return
        self.grab_pending = True
        threaded = self.device_wrapper.threaded_connection
        threaded.callback(self.showImage, threaded.grabImage())

    def showImage(self, image: np.ndarray | Exception):
        """Shows an image and its statistics"""

        self.grab_pending = False
        if not isinstance(image, np.ndarray) or image.ndim != 2:
            self.grabFailed(image)
            return

        if self.failed_grabs >= self.restart_after:
            GlobalConf.logger.info(f'Camera: images again after {self.failed_grabs} failed images')
            EventLog.log('Camera', 'recovered', f'The camera sends images again after {self.failed_grabs} failed images', self.failed_grabs)
        self.failed_grabs = 0
        self.recover_count = 0

        if self.image is None or self.image.shape != image.shape:
            self.roi.maxBounds = QRectF(0, 0, image.shape[1], image.shape[0])
        self.image = image
        # pyqtgraph expects (x, y) axis order
        self.image_view.setImage(
            image.T,
            autoLevels=self.button_auto_levels.value(),
            autoRange=self.image_view.image is None,
            autoHistogramRange=self.button_auto_levels.value()
        )

        self.beam_time = monotonic()
        self.showStatistics()

        now = monotonic()
        self.frame_times = [t for t in self.frame_times if now - t < 2] + [now]
        # the clock of Windows ticks every ~15 ms: two images can have the same time
        if len(self.frame_times) > 1 and self.frame_times[-1] > self.frame_times[0]:
            fps = (len(self.frame_times) - 1) / (self.frame_times[-1] - self.frame_times[0])
            self.status_fps.setText(f'{fps:.1f} fps')

    def showStatistics(self):
        """Calculates and shows the beam statistics of the current image (inside the ROI if it is on)"""

        if self.image is None:
            return
        statistics = beamStatistics(self.image, self.maximum_value, self.roiValue())
        self.beam_statistics = statistics
        saturated = statistics['saturation'] > 0
        saturation = statistics['saturation'] * 100
        self.status_maximum.setText(f'{statistics["maximum"]:.0f} / {self.maximum_value} ({saturation:.2f} % sat.)')
        self.status_maximum.setStyleSheet(f'color: {Colors.color_red};' if saturated else '')
        if np.isfinite(statistics['x']):
            x, y = statistics['x'], statistics['y']
            fwhm_x, fwhm_y = 2.355 * statistics['sigma_x'], 2.355 * statistics['sigma_y']
            centroid = f'{x:.1f}, {y:.1f} px'
            width = f'{fwhm_x:.1f}, {fwhm_y:.1f} px'
            scale = self.scaleValue()
            if scale:
                centroid += f'\n{x * scale:.1f}, {y * scale:.1f} µm'
                width += f'\n{fwhm_x * scale:.1f}, {fwhm_y * scale:.1f} µm'
            self.status_centroid.setText(centroid)
            self.status_width.setText(width)
            self.crosshair_x.setValue(statistics['x'])
            self.crosshair_y.setValue(statistics['y'])
        else:
            self.status_centroid.setText('no beam')
            self.status_width.setText('-')
        self.updateCrosshair()

    def grabFailed(self, error: Exception | object):
        """
        No image (usually a timeout): the acquisition is restarted and if that does not help, the camera is reconnected
        (a camera that stopped sending images does not recover by itself)

        :param error: exception (or invalid result) instead of the image
        """

        self.failed_grabs += 1
        if self.failed_grabs == 1:
            GlobalConf.logger.error(f'Camera: invalid image: {error}')

        if self.failed_grabs == self.restart_after:
            GlobalConf.logger.warning(f'Camera: no image {self.failed_grabs} times in a row, restarting the acquisition')
            EventLog.log(
                'Camera',
                'stalled',
                f'No image {self.failed_grabs} times in a row ({error}), restarting the acquisition',
                self.failed_grabs
            )
            self.device_wrapper.threaded_connection.restartAcquisition()

        elif self.failed_grabs >= self.reconnect_after:
            self.recover()

    def updateCrosshair(self):
        """Shows/hides the crosshair"""

        visible = self.button_crosshair.value() and self.image is not None and self.status_centroid.text() not in ['-', 'no beam']
        self.crosshair_x.setVisible(visible)
        self.crosshair_y.setVisible(visible)

    @staticmethod
    def savedRoi() -> tuple[int, int, int, int]:
        """Returns the stored ROI (x, y, width, height in pixels), a default one if none is stored"""

        text = GlobalConf.settings.value(GlobalConf.camera_roi_name, defaultValue='', type=str)
        try:
            roi_x, roi_y, roi_width, roi_height = (int(value) for value in text.split(','))
        except ValueError:
            return 100, 100, 400, 300
        return roi_x, roi_y, max(roi_width, 1), max(roi_height, 1)

    def roiValue(self) -> tuple[int, int, int, int] | None:
        """Returns the ROI (x, y, width, height in pixels), None if it is off"""

        if not self.button_roi.value():
            return None
        position = self.roi.pos()
        size = self.roi.size()
        return round(position.x()), round(position.y()), max(round(size.x()), 1), max(round(size.y()), 1)

    def roiToggled(self):
        """ROI switched on/off: shows the rectangle (moved into the image if it lies outside) and calculates the beam again"""

        active = self.button_roi.value()
        GlobalConf.settings.setValue(GlobalConf.camera_roi_active_name, active)
        GlobalConf.settings.sync()
        if active and self.image is not None:
            height, width = self.image.shape
            position = self.roi.pos()
            size = self.roi.size()
            if position.x() + size.x() > width or position.y() + size.y() > height:
                # the middle half of the image
                self.roi.setPos((width // 4, height // 4), finish=False)
                self.roi.setSize((width // 2, height // 2), finish=False)
        self.roi.setVisible(active)
        self.roiChanged()

    def roiChanged(self):
        """ROI moved or resized: stores it, passes it to the camera (beam log, captureImage) and shows the new beam"""

        roi = self.roiValue()
        if roi is not None:
            GlobalConf.settings.setValue(GlobalConf.camera_roi_name, ','.join(str(value) for value in roi))
            GlobalConf.settings.sync()
        if self.connection is not None:
            self.connection.roi = roi
        self.showStatistics()

    @staticmethod
    def savedScaleLine() -> list[tuple[float, float]]:
        """Returns the stored ends of the scale line [in pixels], a default line if none is stored"""

        text = GlobalConf.settings.value(GlobalConf.camera_scale_line_name, defaultValue='', type=str)
        try:
            x1, y1, x2, y2 = (float(value) for value in text.split(','))
        except ValueError:
            return [(100., 100.), (300., 100.)]
        return [(x1, y1), (x2, y2)]

    def scaleLineEnds(self) -> tuple[float, float, float, float]:
        """Returns the ends of the scale line (x1, y1, x2, y2 in pixels of the image)"""

        start, end = (self.scale_line.mapToParent(point) for point in self.scale_line.listPoints())
        return start.x(), start.y(), end.x(), end.y()

    def scaleLinePixels(self) -> float:
        """Returns the length of the scale line [in pixels]"""

        x1, y1, x2, y2 = self.scaleLineEnds()
        return float(np.hypot(x2 - x1, y2 - y1))

    def scaleValue(self) -> float | None:
        """Returns the scale [in µm/px], None if it is off or the line is shorter than a pixel"""

        if not self.button_scale.value():
            return None
        pixels = self.scaleLinePixels()
        if pixels < 1:
            return None
        return self.spinbox_scale_length.value() * 1000 / pixels

    def showScale(self):
        """Shows the length of the scale line and the scale (also while the line is dragged)"""

        pixels = self.scaleLinePixels()
        if pixels < 1:
            self.status_scale.setText('line too short')
            return
        scale = self.spinbox_scale_length.value() * 1000 / pixels
        self.status_scale.setText(f'{scale:.3f} µm/px')
        self.status_scale.setToolTip(f'Scale from the length of the scale line ({pixels:.1f} px)')

    def scaleToggled(self):
        """Scale switched on/off: shows/hides the line (moved into the image if it lies outside)"""

        active = self.button_scale.value()
        GlobalConf.settings.setValue(GlobalConf.camera_scale_active_name, active)
        if active and self.image is not None:
            height, width = self.image.shape
            x1, y1, x2, y2 = self.scaleLineEnds()
            if not all(0 <= x <= width for x in (x1, x2)) or not all(0 <= y <= height for y in (y1, y2)):
                self.scale_line.setPos((0, 0), finish=False)
                handles = self.scale_line.getHandles()
                self.scale_line.movePoint(handles[0], (width / 4, height / 2), finish=False)
                self.scale_line.movePoint(handles[1], (3 * width / 4, height / 2), finish=False)
        self.scale_line.setVisible(active)
        self.fixLabelWidths()
        self.scaleChanged()

    def scaleChanged(self):
        """Scale line moved or its length changed: stores it, passes the scale to the camera and shows the new beam"""

        ends = ','.join(f'{value:.1f}' for value in self.scaleLineEnds())
        GlobalConf.settings.setValue(GlobalConf.camera_scale_line_name, ends)
        GlobalConf.settings.setValue(GlobalConf.camera_scale_length_name, self.spinbox_scale_length.value())
        GlobalConf.settings.sync()
        if self.connection is not None:
            self.connection.scale = self.scaleValue()
        self.showScale()
        self.showStatistics()

    def saveImage(self) -> Path | None:
        """Saves the current image as PNG (8 bit, scaled to the maximum) and NPY (raw values)"""

        if self.image is None:
            showMessageBox(None, QMessageBox.Icon.Information, 'No image', 'There is no image to save yet.')
            return None

        base = self.image_folder / f'camera_{datetime.now():%Y%m%d_%H%M%S}'
        path = saveImageFiles(self.image, base)
        GlobalConf.logger.info(f'Camera image saved as {base}.png/.npy')
        return path

    def showCapturedImage(self, callback_id: int, result: dict | Exception):
        """Shows the image of CAMERA:captureImage (script) if the live image is not running"""

        if not isinstance(result, dict) or 'file' not in result or self.connection is None:
            return
        if self.live_timer.isActive() or self.grab_pending or self.connection.last_capture is None:
            return
        self.showImage(self.connection.last_capture)

    def closeEvent(self):
        """Must be called when application is closed"""

        self.live_timer.stop()
        self.beam_log_timer.stop()
        self.device_wrapper.threaded_connection.close()

        last_connection = ''
        if self.connection is not None or self.auto_reconnect.active:
            last_connection = self.last_port
        self.auto_reconnect.stop()
        if self.connection is not None:
            self.connection.close()

        GlobalConf.updateConnections(camera=last_connection)

    @staticmethod
    def beamFileToolTip(
        path: Path | None = None,
        images: int = 0,
        seen: int = 0,
        every: int = 1,
        image_folder: Path | None = None
    ) -> str:
        """
        Tooltip of the beam file switch

        :param path: file of a running log (None: not running)
        :param images: logged images
        :param seen: images since the start of the log
        :param every: every n-th image is logged
        :param image_folder: folder of the raw images
        """

        text = 'Write the beam of every image or of every n-th image (centroid, FWHM, maximum, saturation) into a CSV file in\n"Images/beam", e.g. during a measurement (scripts: CAMERA:startBeamLog(name, every, save_images) / CAMERA:stopBeamLog()).\nThe live image is started for it and stopped again afterwards (if it was not running before).\nThe options below are used when it is switched on here.'
        if path is not None:
            text += f'\n\nRunning: "{path}"\n{images} images logged of {seen} (every {every}. image)'
            if image_folder:
                text += f'\nRaw images in "{image_folder}"'
        return text

    def saveBeamFileOptions(self):
        """Stores the options of the beam file of the panel"""

        GlobalConf.settings.setValue(GlobalConf.camera_beam_every_name, self.spinbox_beam_every.value())
        GlobalConf.settings.setValue(GlobalConf.camera_beam_images_name, self.button_beam_images.value())
        GlobalConf.settings.sync()

    def beamFileToggled(self):
        """Beam file switched on/off in the panel"""

        if not self.checkConnection():
            self.button_beam_file.indicator_led.setValue(False)
            return
        threaded = self.device_wrapper.threaded_connection
        if self.beam_log_active:
            threaded.callback(lambda _: self.checkBeamLog(), threaded.stopBeamLog())
        else:
            threaded.callback(
                lambda _: self.checkBeamLog(),
                threaded.startBeamLog('beam', '', self.spinbox_beam_every.value(), self.button_beam_images.value())
            )

    def checkBeamLog(self):
        """
        Shows the state of the beam log (started in the panel or by a script)
        and runs the live image while it is active, so the file gets every image
        """

        connection = self.connection
        active = connection is not None and connection.isBeamLogging()
        if active:
            self.button_beam_file.setToolTip(self.beamFileToolTip(
                connection.beam_log_path,
                connection.beam_log_images,
                connection.beam_log_seen,
                connection.beam_log_every,
                connection.beam_log_image_folder
            ))
        if active == self.beam_log_active:
            self.button_beam_file.indicator_led.setValue(active)
            return

        self.beam_log_active = active
        self.button_beam_file.indicator_led.setValue(active)
        if not active:
            self.button_beam_file.setToolTip(self.beamFileToolTip())
        if active:
            message = f'Beam of every {connection.beam_log_every}. image into "{connection.beam_log_path}"'
            if connection.beam_log_image_folder is not None:
                message += f', raw images into "{connection.beam_log_image_folder}"'
            EventLog.log('Camera', 'beam_log_started', message)
            if not self.live_timer.isActive():
                self.live_for_beam_log = True
                self.startLive()
        else:
            path = connection.beam_log_path if connection is not None else None
            images = connection.beam_log_images if connection is not None else 0
            EventLog.log('Camera', 'beam_log_stopped', f'Beam log stopped after {images} images ("{path}")', images)
            if self.live_for_beam_log and self.live_timer.isActive():
                self.stopLive()
            self.live_for_beam_log = False

    def logToggled(self):
        """Logging of the beam switched on/off (logged as event)"""

        if self.button_log.value():
            EventLog.log('Camera', 'logging_started', 'Logging of the beam started')
        else:
            EventLog.log('Camera', 'logging_stopped', 'Logging of the beam stopped')

    def log(self, db: DB):
        """Logs the beam of the latest image if "Log beam" is on (an old image is not logged again)"""

        if not self.button_log.value() or not self.checkConnection(False) or self.beam_statistics is None:
            return
        # at least one image per logging interval is needed (slow cameras: a bit more)
        if monotonic() - self.beam_time > max(2., 2 * DefaultParams.update_timer_time / 1000):
            return

        statistics = self.beam_statistics
        beam = bool(np.isfinite(statistics['x']))
        db.insertCamera(
            float(statistics['x']) if beam else None,
            float(statistics['y']) if beam else None,
            float(2.355 * statistics['sigma_x']) if beam else None,
            float(2.355 * statistics['sigma_y']) if beam else None,
            float(statistics['maximum']),
            float(statistics['saturation'] * 100),
            self.scaleValue()
        )
