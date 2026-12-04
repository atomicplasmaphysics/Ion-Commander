import os
import re
import sys
import tempfile
from contextlib import contextmanager
from datetime import datetime
from glob import glob
from pathlib import Path
from time import monotonic, sleep, time
import csv


import numpy as np
from scipy import ndimage


from PyQt6.QtGui import QImage


from Config.GlobalConf import GlobalConf, DefaultParams


# folder of the saved images (independent of the working directory)
IMAGE_FOLDER = Path(__file__).resolve().parents[1] / DefaultParams.camera_folder


def saveImageFiles(image: np.ndarray, base: Path) -> Path:
    """
    Saves an image as NPY (raw values) and PNG (8 bit, scaled to the maximum, for viewing), also outside of the GUI thread

    :param image: 2D image
    :param base: path without suffix
    :returns: path of the PNG file
    """

    # not with_suffix: a name like "rl_23.5_..." would lose its end
    base = Path(base)
    base.parent.mkdir(parents=True, exist_ok=True)
    png = base.parent / f'{base.name}.png'
    np.save(base.parent / f'{base.name}.npy', image)

    scaled = np.clip(image.astype(float) / max(float(image.max()), 1) * 255, 0, 255).astype(np.uint8)
    scaled = np.ascontiguousarray(scaled)
    height, width = scaled.shape
    QImage(scaled.data, width, height, width, QImage.Format.Format_Grayscale8).save(str(png))
    return png


try:
    import PySpin
except ImportError:
    PySpin = None

try:
    from harvesters.core import Harvester
except ImportError:
    Harvester = None


# possible locations of the Spinnaker GenTL producer (used by harvesters)
SPINNAKER_CTI_PATTERNS = [
    'C:/Program Files/Teledyne/Spinnaker/cti64/*/Spinnaker_GenTL*.cti',
    'C:/Program Files/FLIR Systems/Spinnaker/cti64/*/Spinnaker_GenTL*.cti',
    'C:/Program Files/Point Grey Research/Spinnaker/cti64/*/Spinnaker_GenTL*.cti',
]


def findSpinnakerCTI() -> str:
    """Returns the path of the Spinnaker GenTL producer ('' if not found)"""

    for pattern in SPINNAKER_CTI_PATTERNS:
        files = sorted(glob(pattern))
        if files:
            return files[-1]
    return ''


# lines that the genicam module writes directly to the stderr of the process when the Spinnaker GenTL producer is opened
PRODUCER_MESSAGE = 'GenTL producer does not implement'


@contextmanager
def hiddenProducerMessages():
    """
    Hides the messages "GenTL producer does not implement DSAnnounceCompositeBuffer/DSGetNumFlows/..." while harvesters
    opens the GenTL producer. The genicam module writes them directly to the stderr of the process (not via Python, so
    they can not be filtered with logging or warnings) every time the producer is opened. They only say that the
    Spinnaker producer has no optional GenTL 1.6 functions (multi-part buffers), which are not used here.
    The messages are logged at debug level instead, any other output is written to stderr again.
    """

    try:
        if sys.stderr is not None:
            sys.stderr.flush()
        saved_stderr = os.dup(2)
    except (OSError, ValueError):
        # no stderr (e.g. started with pythonw)
        yield
        return

    with tempfile.TemporaryFile() as capture:
        os.dup2(capture.fileno(), 2)
        try:
            yield
        finally:
            os.dup2(saved_stderr, 2)
            os.close(saved_stderr)
            capture.seek(0)
            output = capture.read()

    lines = output.decode(errors='replace').splitlines(keepends=True)
    hidden = [line.strip() for line in lines if line.startswith(PRODUCER_MESSAGE)]
    if hidden:
        functions = ', '.join(line.split()[-1] for line in hidden)
        GlobalConf.logger.debug(f'Camera: {PRODUCER_MESSAGE} (optional functions, not needed): {functions}')
    other = ''.join(line for line in lines if not line.startswith(PRODUCER_MESSAGE))
    if other:
        os.write(2, other.encode())


def availableBackend() -> str:
    """Returns the name of the camera backend that can be used ('pyspin', 'harvesters' or '' if none)"""

    if PySpin is not None:
        return 'pyspin'
    if Harvester is not None and findSpinnakerCTI():
        return 'harvesters'
    return ''


def backendHelp() -> str:
    """Explains how to make real cameras available"""

    if availableBackend():
        return f'Camera backend: {availableBackend()}'
    cti = findSpinnakerCTI()
    text = 'No camera backend installed. Install either\n'
    text += '- the Spinnaker Python wrapper "spinnaker_python" (wheel from the Teledyne website, must match the Spinnaker and Python version) or\n'
    text += '- "pip install harvesters"'
    text += f' (uses the installed Spinnaker GenTL producer: {cti})' if cti else ' together with the Spinnaker SDK'
    return text


def listCameras() -> list[tuple[str, str]]:
    """
    Returns the connected cameras as list of (camera id, description), an entry without id if there is none.
    The camera id is the serial number (PySpin) or the index (harvesters).
    """

    cameras = []
    backend = availableBackend()
    try:
        if backend == 'pyspin':
            system = PySpin.System.GetInstance()
            camera_list = system.GetCameras()
            try:
                for i in range(camera_list.GetSize()):
                    camera = camera_list.GetByIndex(i)
                    node_map = camera.GetTLDeviceNodeMap()
                    serial = PySpin.CStringPtr(node_map.GetNode('DeviceSerialNumber')).GetValue()
                    model = PySpin.CStringPtr(node_map.GetNode('DeviceModelName')).GetValue()
                    cameras.append((str(serial), f'{model} (S/N {serial})'))
                    del camera
            finally:
                camera_list.Clear()
                system.ReleaseInstance()

        elif backend == 'harvesters':
            harvester = Harvester()
            harvester.add_file(findSpinnakerCTI())
            with hiddenProducerMessages():
                harvester.update()
            for i, info in enumerate(harvester.device_info_list):
                model = getattr(info, 'model', 'Camera')
                serial = getattr(info, 'serial_number', str(i))
                cameras.append((str(i), f'{model} (S/N {serial})'))
            harvester.reset()

    except Exception as error:
        GlobalConf.logger.error(f'Camera: listing cameras with backend "{backend}" failed: {error}')

    return cameras or [('', 'None')]


class CameraConnection:
    """
    Connection to one camera

    :param camera_id: serial number (PySpin) or index (harvesters)
    :param timeout: minimum timeout for grabbing an image in ms (longer for long exposure times)
    """

    # time between two checks for a new image in s (the GIL is released in between)
    poll_interval = 0.005
    # number of image buffers of the stream (harvesters announces only 3 by default, None: default of the backend);
    # with 3 buffers the stream stalled about every 3.4 h (soak test 2026-11-06), with 10 buffers and 35 fps not once in 24 h
    num_buffers: int | None = 10
    # maximum frame rate of the camera in fps (None: as fast as the exposure allows); the live image takes one every
    # 30 ms, so more images are only dropped and load the USB (98 fps: 153 MB/s, 35 fps: 54 MB/s)
    frame_rate_limit: float | None = 35.

    def __init__(self, camera_id: str, timeout: int = 2000):
        self.camera_id = str(camera_id)
        self.minimum_timeout = timeout
        self.timeout = timeout
        self.backend = availableBackend()

        self.acquiring = False
        # last image of captureImage (shown in the camera panel)
        self.last_capture: np.ndarray | None = None
        # region of interest for the beam statistics (x, y, width, height in pixels), None: whole image; set by the
        # camera panel, used for captureImage and the beam log as well
        self.roi: tuple[int, int, int, int] | None = None
        # scale of the image [in µm/px] from the scale line of the camera panel, None: only pixels
        self.scale: float | None = None

        # beam of every image into a CSV file (<startBeamLog>): open file, its writer, path and number of rows
        self._beam_file = None
        self._beam_writer = None
        self.beam_log_path: Path | None = None
        self.beam_log_images = 0
        # only every n-th image is logged; images seen since the start (also the skipped ones)
        self.beam_log_every = 1
        self.beam_log_seen = 0
        # folder of the raw images of the log (None: images are not saved)
        self.beam_log_image_folder: Path | None = None

        # PySpin
        self._system = None
        self._camera_list = None
        self._camera = None

        # harvesters
        self._harvester = None
        self._acquirer = None

    def __enter__(self) -> 'CameraConnection':
        """Opens the connection"""
        return self.open()

    def __exit__(self, exception_type: type | None, exception_value: Exception | None, exception_traceback: object):
        """Closes the connection"""
        self.close()

    def open(self) -> 'CameraConnection':
        """Opens the connection (raises ConnectionError if not possible)"""

        if not self.backend:
            raise ConnectionError(backendHelp())

        if not self.camera_id:
            raise ConnectionError('There is no camera available')

        try:
            if self.backend == 'pyspin':
                self._system = PySpin.System.GetInstance()
                self._camera_list = self._system.GetCameras()
                camera = self._camera_list.GetBySerial(self.camera_id)
                if camera is None or not camera.IsValid():
                    raise ConnectionError(f'Camera with serial number "{self.camera_id}" not found')
                self._camera = camera
                self._camera.Init()
                self._camera.AcquisitionMode.SetValue(PySpin.AcquisitionMode_Continuous)
                # manual exposure and gain, so the values of the GUI are used
                self._camera.ExposureAuto.SetValue(PySpin.ExposureAuto_Off)
                self._camera.GainAuto.SetValue(PySpin.GainAuto_Off)
                # 8/16 bit mono images if possible
                try:
                    self._camera.PixelFormat.SetValue(PySpin.PixelFormat_Mono16)
                except PySpin.SpinnakerException:
                    pass
                # always the newest image (default "OldestFirst" returns old buffered images -> lag)
                try:
                    handling = PySpin.CEnumerationPtr(self._camera.GetTLStreamNodeMap().GetNode('StreamBufferHandlingMode'))
                    handling.SetIntValue(handling.GetEntryByName('NewestOnly').GetValue())
                except PySpin.SpinnakerException:
                    pass

            elif self.backend == 'harvesters':
                self._harvester = Harvester()
                self._harvester.add_file(findSpinnakerCTI())
                with hiddenProducerMessages():
                    self._harvester.update()
                index = int(self.camera_id)
                create = getattr(self._harvester, 'create', None) or getattr(self._harvester, 'create_image_acquirer')
                self._acquirer = create(index)
                node_map = self._acquirer.remote_device.node_map
                for name, value in [('ExposureAuto', 'Off'), ('GainAuto', 'Off'), ('AcquisitionMode', 'Continuous')]:
                    try:
                        getattr(node_map, name).value = value
                    except Exception:
                        pass
                # always the newest image (default "OldestFirst" returns old buffered images -> lag)
                try:
                    self._acquirer.data_streams[0].node_map.StreamBufferHandlingMode.value = 'NewestOnly'
                except Exception as error:
                    GlobalConf.logger.info(f'Camera: could not set the stream buffer handling mode: {error}')
                if self.num_buffers is not None:
                    try:
                        self._acquirer.num_buffers = self.num_buffers
                    except Exception as error:
                        GlobalConf.logger.info(f'Camera: could not set the number of buffers: {error}')
                self.setFrameRateLimit(self.frame_rate_limit)

        except ConnectionError:
            self.close()
            raise
        except Exception as error:
            self.close()
            raise ConnectionError(f'Could not open camera "{self.camera_id}" ({self.backend}): {error}')

        return self

    def close(self):
        """Closes the connection"""

        self.stopBeamLog()
        try:
            self.stopAcquisition()
        except Exception:
            pass

        if self.backend == 'pyspin':
            try:
                if self._camera is not None:
                    self._camera.DeInit()
            except Exception:
                pass
            self._camera = None
            if self._camera_list is not None:
                self._camera_list.Clear()
                self._camera_list = None
            if self._system is not None:
                self._system.ReleaseInstance()
                self._system = None

        elif self.backend == 'harvesters':
            try:
                if self._acquirer is not None:
                    self._acquirer.destroy()
            except Exception:
                pass
            self._acquirer = None
            if self._harvester is not None:
                self._harvester.reset()
                self._harvester = None

    def identification(self) -> str:
        """Returns model and serial number"""

        if self.backend == 'pyspin' and self._camera is not None:
            device = self._camera.TLDevice
            return f'{device.DeviceModelName.GetValue()} (S/N {device.DeviceSerialNumber.GetValue()})'
        if self.backend == 'harvesters' and self._acquirer is not None:
            info = self._acquirer.remote_device.node_map
            return f'{info.DeviceModelName.value} (S/N {info.DeviceSerialNumber.value})'
        return self.camera_id

    def _node(self, name: str) -> object:
        """Returns node of the harvesters node map"""
        return getattr(self._acquirer.remote_device.node_map, name)

    def setExposure(self, exposure: float):
        """Sets the exposure time in µs (clipped to the allowed range)"""

        minimum, maximum = self.getExposureRange()
        exposure = float(np.clip(exposure, minimum, maximum))
        # the frame rate limit also limits the exposure time (1/35 fps = 28 ms): lift it, set the exposure and limit
        # the frame rate again (capped at what the exposure allows)
        if self.frame_rate_limit is not None:
            self.setFrameRateLimit(None)
        try:
            if self.backend == 'pyspin':
                self._camera.ExposureTime.SetValue(exposure)
            elif self.backend == 'harvesters':
                self._node('ExposureTime').value = exposure
        finally:
            if self.frame_rate_limit is not None:
                self.setFrameRateLimit(self.frame_rate_limit)
        # a long exposure is no timeout
        self.timeout = max(self.minimum_timeout, int(2 * exposure / 1000 + 1000))

    def getExposure(self) -> float:
        """Returns the exposure time in µs"""

        if self.backend == 'pyspin':
            return float(self._camera.ExposureTime.GetValue())
        return float(self._node('ExposureTime').value)

    def getExposureRange(self) -> tuple[float, float]:
        """Returns (minimum, maximum) of the exposure time in µs"""

        # without the frame rate limit, which would also limit the maximum exposure time
        if self.frame_rate_limit is not None:
            self.setFrameRateLimit(None)
        try:
            if self.backend == 'pyspin':
                return float(self._camera.ExposureTime.GetMin()), float(self._camera.ExposureTime.GetMax())
            node = self._node('ExposureTime')
            return float(node.min), float(node.max)
        finally:
            if self.frame_rate_limit is not None:
                self.setFrameRateLimit(self.frame_rate_limit)

    def setGain(self, gain: float):
        """Sets the gain in dB (clipped to the allowed range)"""

        minimum, maximum = self.getGainRange()
        gain = float(np.clip(gain, minimum, maximum))
        if self.backend == 'pyspin':
            self._camera.Gain.SetValue(gain)
        elif self.backend == 'harvesters':
            self._node('Gain').value = gain

    def getGain(self) -> float:
        """Returns the gain in dB"""

        if self.backend == 'pyspin':
            return float(self._camera.Gain.GetValue())
        return float(self._node('Gain').value)

    def getGainRange(self) -> tuple[float, float]:
        """Returns (minimum, maximum) of the gain in dB"""

        if self.backend == 'pyspin':
            return float(self._camera.Gain.GetMin()), float(self._camera.Gain.GetMax())
        node = self._node('Gain')
        return float(node.min), float(node.max)

    def setFrameRateLimit(self, frame_rate: float | None):
        """
        Limits the frame rate of the camera (fewer images that are dropped anyway, less load on the USB)

        :param frame_rate: maximum frame rate in fps (None: no limit)
        """

        try:
            if self.backend == 'pyspin':
                self._camera.AcquisitionFrameRateEnable.SetValue(frame_rate is not None)
                if frame_rate is not None:
                    self._camera.AcquisitionFrameRate.SetValue(min(frame_rate, self._camera.AcquisitionFrameRate.GetMax()))
            elif self.backend == 'harvesters':
                node_map = self._acquirer.remote_device.node_map
                node_map.AcquisitionFrameRateEnable.value = frame_rate is not None
                if frame_rate is not None:
                    node_map.AcquisitionFrameRate.value = min(frame_rate, node_map.AcquisitionFrameRate.max)
        except Exception as error:
            GlobalConf.logger.info(f'Camera: could not set the frame rate limit {frame_rate}: {error}')

    def getMaximumValue(self) -> int:
        """Returns the maximum pixel value (saturation) of the current pixel format"""

        if self.backend == 'pyspin':
            try:
                return 65535 if 'Mono16' in self._camera.PixelFormat.GetCurrentEntry().GetSymbolic() else 255
            except Exception:
                return 65535
        if self.backend == 'harvesters':
            try:
                return 65535 if '16' in str(self._node('PixelFormat').value) else 255
            except Exception:
                return 65535
        return 4095

    def startAcquisition(self):
        """Starts the continuous acquisition"""

        if self.acquiring:
            return
        if self.backend == 'pyspin':
            self._camera.BeginAcquisition()
        elif self.backend == 'harvesters':
            self._acquirer.start()
        self.acquiring = True

    def stopAcquisition(self):
        """Stops the acquisition"""

        if not self.acquiring:
            return
        self.acquiring = False
        if self.backend == 'pyspin' and self._camera is not None:
            self._camera.EndAcquisition()
        elif self.backend == 'harvesters' and self._acquirer is not None:
            self._acquirer.stop()

    def restartAcquisition(self):
        """Stops and starts the acquisition again (recovers a camera that stopped sending images)"""

        try:
            self.stopAcquisition()
        except Exception as error:
            GlobalConf.logger.info(f'Camera: stopping the acquisition failed: {error}')
        self.acquiring = False
        self.startAcquisition()

    def _tryGrab(self) -> np.ndarray | None:
        """Returns an image if one is ready within about 1 ms, otherwise None"""

        if self.backend == 'pyspin':
            try:
                image = self._camera.GetNextImage(1)
            except PySpin.SpinnakerException as error:
                if getattr(error, 'errorcode', None) == getattr(PySpin, 'SPINNAKER_ERR_TIMEOUT', -1011):
                    return None
                raise
            try:
                if image.IsIncomplete():
                    raise ConnectionError(f'Incomplete image (status {image.GetImageStatus()})')
                return np.array(image.GetNDArray(), copy=True)
            finally:
                image.Release()

        # try_fetch returns None if there is no complete image yet (internally it waits 1 ms per call)
        buffer = self._acquirer.try_fetch(timeout=0.001)
        if buffer is None:
            return None
        with buffer:
            component = buffer.payload.components[0]
            return np.array(component.data, copy=True).reshape(component.height, component.width)

    def _hangTime(self, name: str, args: tuple, kwargs: dict) -> float | None:
        """Expected maximum duration of a call in s for the detection of a hanging device (None: the default)"""

        if name in ('grabImage', 'captureImage'):
            # captureImage takes up to two images, each with the timeout (scales with the exposure)
            return 2 * self.timeout / 1000 + 10
        return None

    def grabImage(self) -> np.ndarray:
        """
        Returns the next image as 2D numpy array (starts the acquisition if needed), TimeoutError if there is none.
        The camera libraries keep the GIL while they wait, so the waiting is done in short steps with a sleep in between
        (a long wait inside them froze the GUI).
        """

        self.startAcquisition()

        deadline = monotonic() + self.timeout / 1000
        while True:
            image = self._tryGrab()
            if image is not None:
                if self._beam_writer is not None:
                    self._logBeam(image)
                return image
            if monotonic() > deadline:
                raise TimeoutError(f'No image within {self.timeout / 1000:g} s')
            sleep(self.poll_interval)

    def captureImage(self, name: str = 'script', fresh: bool = True, folder: str = '') -> dict:
        """
        Takes one image, saves it as PNG and NPY (raw values) and returns the beam statistics, for scripts, e.g.
        CAMERA:captureImage('rl_%'). The image is also shown in the camera panel (if the live image is not running).

        :param name: start of the file name, the date and time are added: <name>_<YYYYmmdd_HHMMSS_fff>.png/.npy
        :param fresh: discard an image that was already waiting in the camera (taken before this command), if the
            acquisition is running (e.g. live image)
        :param folder: folder of the files, empty: the image folder of the camera panel ("Images")
        :returns: {'x', 'y': centroid in px, 'fwhm_x', 'fwhm_y': FWHM in px (nan without beam), 'maximum',
            'saturation': saturated pixels in %, 'file': path of the PNG}; with the ROI of the camera panel switched on,
            the statistics are only taken inside the ROI (centroid still in pixels of the whole image); with the scale
            of the camera panel switched on also 'x_um', 'y_um', 'fwhm_x_um', 'fwhm_y_um' (in µm)
        """

        if fresh and self.acquiring:
            self.grabImage()
        image = self.grabImage()
        self.last_capture = image

        name = re.sub(r'[^\w.+-]+', '_', str(name)).strip('_') or 'script'
        base = Path(folder) if folder else IMAGE_FOLDER
        path = saveImageFiles(image, base / f'{name}_{datetime.now():%Y%m%d_%H%M%S_%f}'[:-3])

        statistics = beamStatistics(image, self.getMaximumValue(), self.roi)
        result = {
            'x': round(statistics['x'], 2),
            'y': round(statistics['y'], 2),
            'fwhm_x': round(2.355 * statistics['sigma_x'], 2),
            'fwhm_y': round(2.355 * statistics['sigma_y'], 2),
            'maximum': statistics['maximum'],
            'saturation': round(statistics['saturation'] * 100, 4),
            'file': str(path),
        }
        scale = self.scale
        if scale:
            for key in ['x', 'y', 'fwhm_x', 'fwhm_y']:
                result[f'{key}_um'] = round(result[key] * scale, 2)
        return result


    beam_log_header = [
        'time', 'datetime', 'frame', 'x_px', 'y_px', 'fwhm_x_px', 'fwhm_y_px', 'maximum', 'saturation_percent', 'image',
        'x_um', 'y_um', 'fwhm_x_um', 'fwhm_y_um'
    ]

    def startBeamLog(self, name: str = 'beam', folder: str = '', every: int = 1, save_images: bool = False) -> str:
        """
        Writes the beam of every image (or every n-th image) of the live image, single images and captureImage into a
        CSV file until <stopBeamLog>, e.g. during a script or a measurement (the database only gets one value per
        logging interval with "Log beam"). The camera panel starts its live image if it is not running (and stops it
        again with stopBeamLog). A running beam log is stopped first.

        :param name: start of the file name, the date and time are added: <name>_<YYYYmmdd_HHMMSS>.csv
        :param folder: folder of the file, empty: "beam" in the image folder of the camera panel (Images/beam)
        :param every: log only every n-th image (1: every image), e.g. 10 with the live image (about 30 images/s) gives
            about 3 rows per second
        :param save_images: also save the raw values of every logged image as NPY into the folder <name>_<date>_<time>
            next to the CSV (file <frame>.npy, the name is in the column "image"); needs a lot of disk space
            (a 1.3 MP 16 bit image is 2.6 MB)
        :returns: path of the file. Columns: time (unix), datetime, frame (number of the image since the start, also
            counts skipped images), x_px, y_px (centroid), fwhm_x_px, fwhm_y_px (empty without beam), maximum,
            saturation_percent, image (file of the raw image, empty if not saved), x_um, y_um, fwhm_x_um, fwhm_y_um
            (the same in µm with the scale of the camera panel, empty without scale or beam)
        """

        self.stopBeamLog()
        every = int(every)
        if every < 1:
            raise ValueError(f'every must be at least 1, got {every}')
        name = re.sub(r'[^\w.+-]+', '_', str(name)).strip('_') or 'beam'
        base = Path(folder) if folder else IMAGE_FOLDER / 'beam'
        base.mkdir(parents=True, exist_ok=True)
        path = base / f'{name}_{datetime.now():%Y%m%d_%H%M%S}.csv'
        image_folder = None
        if save_images:
            image_folder = path.parent / path.stem
            image_folder.mkdir(parents=True, exist_ok=True)
        self._beam_file = open(path, 'w', newline='', encoding='utf-8')
        self._beam_writer = csv.writer(self._beam_file)
        self._beam_writer.writerow(self.beam_log_header)
        self._beam_file.flush()
        self.beam_log_path = path
        self.beam_log_images = 0
        self.beam_log_seen = 0
        self.beam_log_every = every
        self.beam_log_image_folder = image_folder
        images_text = f', raw images into {image_folder}' if image_folder else ''
        GlobalConf.logger.info(f'Camera: beam log started: {path} (every {every}. image{images_text})')
        return str(path)

    def stopBeamLog(self) -> dict:
        """
        Stops the beam log of <startBeamLog>

        :returns: {'file': path ('' if no log was running), 'images': number of logged images}
        """

        path = str(self.beam_log_path) if self.beam_log_path is not None else ''
        result = {'file': path, 'images': self.beam_log_images}
        if self._beam_file is not None:
            try:
                self._beam_file.close()
            except OSError as error:
                GlobalConf.logger.error(f'Camera: closing the beam log failed: {error}')
            GlobalConf.logger.info(f'Camera: beam log stopped after {self.beam_log_images} images: {self.beam_log_path}')
        self._beam_file = None
        self._beam_writer = None
        return result

    def getBeamLog(self) -> dict:
        """
        State of the beam log

        :returns: {'active': bool, 'file': path of the current/last file ('' if none), 'images': number of logged images,
            'seen': images since the start (also the skipped ones), 'every': n of "every n-th image",
            'image_folder': folder of the raw images ('' if they are not saved)}
        """

        return {
            'active': self._beam_writer is not None,
            'file': str(self.beam_log_path) if self.beam_log_path is not None else '',
            'images': self.beam_log_images,
            'seen': self.beam_log_seen,
            'every': self.beam_log_every,
            'image_folder': str(self.beam_log_image_folder) if self.beam_log_image_folder is not None else '',
        }

    def isBeamLogging(self) -> bool:
        """True while the beam of every image is written into a file"""
        return self._beam_writer is not None

    def _logBeam(self, image: np.ndarray):
        """Writes the beam of one image into the beam log, only every n-th image (errors stop the log)"""

        frame = self.beam_log_seen
        self.beam_log_seen += 1
        if frame % self.beam_log_every:
            return

        now = time()
        statistics = beamStatistics(image, self.getMaximumValue(), self.roi)
        beam = bool(np.isfinite(statistics['x']))

        scale = self.scale

        def number(value: float, digits: int = 2) -> str:
            """Value as text for the CSV, empty without a beam"""
            return f'{value:.{digits}f}' if beam else ''

        def micrometers(value: float) -> str:
            """Value in µm as text for the CSV, empty without a beam or a scale"""
            return number(value * scale) if scale else ''

        try:
            image_name = ''
            if self.beam_log_image_folder is not None:
                image_name = f'{frame:07d}.npy'
                np.save(self.beam_log_image_folder / image_name, image)
            self._beam_writer.writerow([
                f'{now:.3f}', f'{datetime.fromtimestamp(now):%Y-%m-%d %H:%M:%S.%f}'[:-3], frame,
                number(statistics['x']), number(statistics['y']),
                number(2.355 * statistics['sigma_x']), number(2.355 * statistics['sigma_y']),
                f'{statistics["maximum"]:.0f}', f'{statistics["saturation"] * 100:.4f}', image_name,
                micrometers(statistics['x']), micrometers(statistics['y']),
                micrometers(2.355 * statistics['sigma_x']), micrometers(2.355 * statistics['sigma_y']),
            ])
            self._beam_file.flush()
            self.beam_log_images += 1
        except (OSError, ValueError) as error:
            GlobalConf.logger.error(f'Camera: writing the beam log failed, it is stopped: {error}')
            self.stopBeamLog()


def beamStatistics(
    image: np.ndarray,
    maximum_value: int,
    roi: tuple[int, int, int, int] | None = None,
    smoothing: int = 5
) -> dict[str, float]:
    """
    Simple beam profile statistics of an image: the spot is the connected area above half of its maximum around the
    brightest point (smoothed, so single hot pixels and speckle do not count). Everything else (a lit target, stray
    light, reflections below half the maximum) is ignored, so the whole image works without a ROI as well.

    :param image: 2D image
    :param maximum_value: saturation value of the camera
    :param roi: only this region of the image (x, y, width, height in pixels, clipped to the image), None: whole image
    :param smoothing: size of the smoothing filter for finding the spot [in pixels]
    :returns: dictionary with maximum, saturation (fraction of saturated pixels), centroid x/y (pixels of the whole
        image, also with a ROI) and width x/y as sigma = FWHM / 2.355 (from the half-maximum area, a Gaussian beam
        gives its sigma; a saturated spot looks wider than it is)
    """

    image = np.asarray(image)
    offset_x, offset_y = 0, 0
    if roi is not None:
        offset_x = min(max(int(roi[0]), 0), image.shape[1] - 1)
        offset_y = min(max(int(roi[1]), 0), image.shape[0] - 1)
        width = max(1, min(int(roi[2]), image.shape[1] - offset_x))
        height = max(1, min(int(roi[3]), image.shape[0] - offset_y))
        image = image[offset_y:offset_y + height, offset_x:offset_x + width]
    maximum = float(image.max())
    saturation = float(np.count_nonzero(image >= maximum_value)) / image.size

    statistics = {
        'maximum': maximum,
        'saturation': saturation,
        'x': float('nan'),
        'y': float('nan'),
        'sigma_x': float('nan'),
        'sigma_y': float('nan'),
    }

    # background and noise from the border of the image (5 % on every side), where usually no beam is
    border = max(1, int(min(image.shape) * 0.05))
    borders = [image[:border].ravel(), image[-border:].ravel(), image[:, :border].ravel(), image[:, -border:].ravel()]
    frame = np.concatenate(borders).astype(np.float32)
    background = float(np.median(frame))
    noise = float(np.std(frame))

    signal = image.astype(np.float32)
    signal -= background

    # find the spot on a binned image first (live view: ~30 ms -> ~12 ms for 1440x1080) ...
    binning = max(1, min(image.shape) // 270)
    height, width = image.shape[0] // binning * binning, image.shape[1] // binning * binning
    binned = signal[:height, :width].reshape(height // binning, binning, width // binning, binning).mean(axis=(1, 3))
    coarse = ndimage.uniform_filter(binned, size=max(1, min(smoothing // binning, *binned.shape)))
    peak_index = np.unravel_index(int(np.argmax(coarse)), coarse.shape)
    peak = float(coarse[peak_index])
    # no spot: nothing clearly above the noise of the border
    if peak <= 3 * noise or peak <= 0:
        return statistics
    labels, _ = ndimage.label(coarse >= peak / 2)
    ys, xs = np.nonzero(labels == labels[peak_index])
    margin = 2 + smoothing // binning
    y0, x0 = max(0, (ys.min() - margin) * binning), max(0, (xs.min() - margin) * binning)
    y1 = min(image.shape[0], (ys.max() + 1 + margin) * binning)
    x1 = min(image.shape[1], (xs.max() + 1 + margin) * binning)

    # ... and measure it in full resolution: the connected area above half the maximum that contains the maximum
    crop = signal[y0:y1, x0:x1]
    smoothed = ndimage.uniform_filter(crop, size=min(smoothing, *crop.shape))
    peak_index = np.unravel_index(int(np.argmax(smoothed)), smoothed.shape)
    peak = float(smoothed[peak_index])
    labels, _ = ndimage.label(smoothed >= peak / 2)
    spot = labels == labels[peak_index]
    # a single hot pixel is smoothed into a small spot as well, but it has only one bright pixel
    if np.count_nonzero(crop[spot] >= peak / 2) < 5:
        return statistics
    ys, xs = np.nonzero(spot)
    weights = np.clip(crop[ys, xs], 0, None).astype(np.float64)
    total = float(weights.sum())
    if total <= 0:
        return statistics
    offset_x += int(x0)
    offset_y += int(y0)

    # centroid weighted with the intensity; the width from the area: the half-maximum contour of a Gaussian is an
    # ellipse with the FWHM as diameters and a filled ellipse has a standard deviation of a quarter of its diameter
    cx = float((weights * xs).sum() / total)
    cy = float((weights * ys).sum() / total)
    statistics.update({
        'x': cx + offset_x,
        'y': cy + offset_y,
        'sigma_x': 4 * float(np.std(xs)) / 2.355,
        'sigma_y': 4 * float(np.std(ys)) / 2.355,
    })
    return statistics


def main():
    """Lists the cameras and grabs one image of the first one"""

    print(backendHelp())
    print('Cameras:', listCameras())
    with CameraConnection(listCameras()[0][0]) as camera:
        camera.setExposure(20000)
        image = camera.grabImage()
        print(camera.identification(), image.shape, image.dtype, beamStatistics(image, camera.getMaximumValue()))


if __name__ == '__main__':
    main()
