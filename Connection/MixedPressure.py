from typing import Callable


from Connection.LucidControl import LucidControlConnection
from Connection.Thyracont import thyracontVoltageToPressure
from Connection.TPG300 import tpg300VoltageToPressure, TPG300Type


class MixedPressureConnection(LucidControlConnection):
    """
    Different gauges with an analog output on the channels of the LucidControl ADC

    :param comport: COM Port
    :param voltage_to_pressure_fct: function that converts the voltage to the pressure in mbar for every channel
    :param timeout: Timeout [in s]
    :param baudrate: Baudrate [in Bd/s]
    :param channels: number of channels of the ADC
    """

    # data elements of the answers for the results CSV of scripts ((name, unit), ...)
    result_elements = {
        'getPressure': (('pressure', 'mbar'),),
        'getPressureAll': tuple((f'gauge_{channel}', 'mbar') for channel in range(4)),
    }

    def __init__(
        self,
        comport: str,
        voltage_to_pressure_fct: list[Callable[[float], float]],
        timeout: float = 0.05,
        baudrate: int = 9600,
        channels: int = 4
    ):
        if len(voltage_to_pressure_fct) != channels:
            raise ValueError(f'Length of voltage_to_pressure_fct ({len(voltage_to_pressure_fct)}) and number of channels ({channels}) do not match!')

        super().__init__(
            comport=comport,
            timeout=timeout,
            baudrate=baudrate,
            channels=channels
        )

        self.voltage_to_pressure_fct = voltage_to_pressure_fct

    def getPressure(self, channel: int) -> float:
        """Return pressure in mbar off one channel"""
        return self.voltage_to_pressure_fct[channel](self.ioGet(channel))

    def getPressureAll(self) -> tuple[float, ...]:
        """Return pressure in mbar off all channels"""

        voltages = self.ioGroupGet(tuple([True] * self.channels))
        return tuple([self.voltage_to_pressure_fct[channel](voltage) for channel, voltage in enumerate(voltages)])


def main():
    """Reads the pressures of all channels (three Thyracont gauges and a TPG300 Pirani)"""

    with MixedPressureConnection('COM3', [
        thyracontVoltageToPressure,
        thyracontVoltageToPressure,
        lambda voltage: tpg300VoltageToPressure(voltage, TPG300Type.Pirani),
        lambda voltage: 0
    ]) as mixed_pressure:
        print(mixed_pressure.getPressure(0))
        print(mixed_pressure.getPressure(1))
        print(mixed_pressure.getPressure(2))
        print(mixed_pressure.getPressure(3))
        print(mixed_pressure.getPressureAll())


if __name__ == '__main__':
    main()
