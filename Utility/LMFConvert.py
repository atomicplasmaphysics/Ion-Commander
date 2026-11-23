from typing import BinaryIO
from datetime import datetime
import struct
from time import time


def bitsToDec(bits: list[bool]) -> int:
    """Convert bits array to integer"""
    number = 0
    for i, bit in enumerate(bits):
        number += bit
        if i + 1 < len(bits):
            number *= 2
    return number


def decToBits(number: int, bits: int) -> list[bool]:
    """Converts integer to bits array"""
    if number < 0:
        raise ValueError('Number must be non-negative')
    if number >= 2 ** bits:
        raise ValueError(f'Number too large to fit in {bits} bits')
    return [bool((number >> i) & 1) for i in range(bits - 1, -1, -1)]


def readBits(file: BinaryIO, number_of_bytes: int) -> list[bool]:
    """Reads number of bytes and returns list of int"""
    bits_total = []
    for _ in range(number_of_bytes):
        bits_total.extend(decToBits(readBytes(file, 1), 8))
    return bits_total


def readDouble(file: BinaryIO) -> float:
    """Reads double from file"""
    return struct.unpack('d', file.read(8))[0]


def readBool(file: BinaryIO) -> bool:
    """Reads bool from file"""
    return bool(struct.unpack('B', file.read(1))[0])


def readBytes(file: BinaryIO, number_of_bytes: int, byte_char: str = '') -> int:
    """Reads bytes from file"""

    byte_chars = {
        1: 'B',
        4: 'L',
        8: 'Q'
    }

    if not byte_char:
        try:
            byte_char = byte_chars[number_of_bytes]
        except KeyError:
            raise ValueError(f'Reading of {number_of_bytes} bytes is not defined')

    return struct.unpack(byte_char, file.read(number_of_bytes))[0]


def readChar(file: BinaryIO, errors: str = 'ignore') -> str:
    """Reads character from file"""
    return file.read(1).decode(errors=errors)


def readCString(file: BinaryIO, errors: str = 'ignore') -> str:
    """Reads CString from file"""
    return readString(file, length_bits=1, errors=errors)


def readString(file: BinaryIO, length_bits: int = 4, errors: str = 'ignore') -> str:
    """Reads CString from file"""
    string = ''
    for _ in range(readBytes(file, length_bits)):
        string += readChar(file, errors=errors)
    return string


class TDC:
    """Settings of the TDC in the header of a LMF file"""

    def __init__(self):

        self._Initialized: bool = False

        self.DAQVersion: int = 0
        self.DAQID: int = 0

        self.frequency: float = 0
        self.IOAddress: int = 0
        self.timestampFormat: int = 0
        self.DAQInfo: str = ''
        self.UserHeaderVersion: int = 0
        self.LMFVersion: int = 0

        self.ignore_DAQ: bool = False
        self.DAQSourceCode_list: list[str] = []

        self.timeReference: int = 0
        self.TDCResolution: float = 0
        self.TDCDataType: int = 0
        self.NumberOfChannels: int = 0
        self.maxNumberOfHits: int = 0
        self.DataFormatUserHeader: int = 0

        self.NoConfigFileRead: bool = False
        self.RisingEnable: int = 0
        self.FallingEnable: int = 0
        self.TriggerEdge: int = 0
        self.TriggerChannel: int = 0
        self.OutputLevel: bool = False
        self.GroupingEnable: bool = False
        self.AllowOverlap: bool = False
        self.TriggerDeadTime: float = 0
        self.GroupRangeStart: float = 0
        self.GroupRangeEnd: float = 0
        self.ExternalClock: bool = False
        self.OutputRollOvers: bool = False

    def readTDC(self, file: BinaryIO, DAQ_Version: int, DAQ_ID: int, ignore_DAQ: bool = False):
        """Reads TDC data"""

        self.DAQVersion = DAQ_Version
        self.DAQID = DAQ_ID
        self.ignore_DAQ = ignore_DAQ

        if self.DAQID == 0x8 or self.DAQID == 0x10:
            self._readTDC8HP(file)
        else:
            raise NotImplementedError(f'Reading DAQ ID {self.DAQID} is not implemented yet.')

    def _readTDC8HP(self, file: BinaryIO):
        """Reads TDC data from TDC8HP"""

        self.frequency = readDouble(file)
        self.IOAddress = readBytes(file, 4)
        self.timestampFormat = readBytes(file, 4)

        self.DAQInfo = readString(file)

        if self.DAQVersion > 20080000:
            self.UserHeaderVersion = 4

        if self.UserHeaderVersion >= 1:
            self.LMFVersion = readBytes(file, 4)
            if self.LMFVersion == 8:
                self.UserHeaderVersion = 5
            elif self.LMFVersion == 9:
                self.UserHeaderVersion = 6
            elif self.LMFVersion >= 10:
                self.UserHeaderVersion = 7
            elif self.LMFVersion >= 11:
                self.UserHeaderVersion = 8

        if self.UserHeaderVersion >= 7:
            self._readTDC8HPLMFV10(file)
        else:
            raise NotImplementedError(f'Not implemented for UserHeaderVersion of {self.UserHeaderVersion} yet.')

        self._Initialized = True

    def _readTDC8HPLMFV10(self, file: BinaryIO):
        """Reads TDC data from TDC8HP for LMF Version 10"""

        if self.ignore_DAQ:
            for _ in range(readBytes(file, 4)):
                file.seek(file.tell() + 4 + readBytes(file, 4))
        else:
            for _ in range(readBytes(file, 4)):
                self.DAQSourceCode_list.append(readString(file))

        self.timeReference = readBytes(file, 4)
        self.TDCResolution = readDouble(file)
        self.TDCDataType = readBytes(file, 4)
        self.NumberOfChannels = readBytes(file, 8)
        self.maxNumberOfHits = readBytes(file, 8)
        self.DataFormatUserHeader = readBytes(file, 4)

        self.NoConfigFileRead = readBool(file)
        self.RisingEnable = readBytes(file, 8)
        self.FallingEnable = readBytes(file, 8)
        self.TriggerEdge = readBytes(file, 4)
        self.TriggerChannel = readBytes(file, 4)
        self.OutputLevel = readBool(file)
        self.GroupingEnable = readBool(file)
        self.AllowOverlap = readBool(file)
        self.TriggerDeadTime = readDouble(file)
        self.GroupRangeStart = readDouble(file)
        self.GroupRangeEnd = readDouble(file)
        self.ExternalClock = readBool(file)
        self.OutputRollOvers = readBool(file)

        # TODO: maybe also get other parameters if needed

    def __repr__(self) -> str:
        """Settings as text"""

        if not self._Initialized:
            raise RuntimeError('TDC not initialized yet')
        output_dict = {
            'Frequency': self.frequency,
            'IOAddress': self.IOAddress,
            'timestampFormat': self.timestampFormat,
            'DAQInfo': self.DAQInfo,
            'UserHeaderVersion': self.UserHeaderVersion,
            'LMFVersion': self.LMFVersion,
            'DAQSourceCode': len(self.DAQSourceCode_list),
            'timeReference': datetime.fromtimestamp(self.timeReference),
            'TDCResolution': self.TDCResolution,
            'TDCDataType': self.TDCDataType,
            'NumberOfChannels': self.NumberOfChannels,
            'maxNumberOfHits': self.maxNumberOfHits,
            'DataFormatUserHeader': self.DataFormatUserHeader,
            'NoConfigFileRead': self.NoConfigFileRead,
            'RisingEnable': self.RisingEnable,
            'FallingEnable': self.FallingEnable,
            'TriggerEdge': self.TriggerEdge,
            'TriggerChannel': self.TriggerChannel,
            'OutputLevel': self.OutputLevel,
            'GroupingEnable': self.GroupingEnable,
            'AllowOverlap': self.AllowOverlap,
            'TriggerDeadTime': self.TriggerDeadTime,
            'GroupRangeStart': self.GroupRangeStart,
            'GroupRangeEnd': self.GroupRangeEnd,
            'ExternalClock': self.ExternalClock,
            'OutputRollOvers': self.OutputRollOvers,
        }
        return 'TDC(' + ', '.join([f'{key}={value}' for key, value in output_dict.items()]) + ')'


class LM:
    """Reader of LMF files of CoboldPC (header and events)"""

    def __init__(self):

        self._Initialized: bool = False

        self._filepath: str = ''
        self._EventOffset: int = 0

        self.TDC: TDC = TDC()

        self.HeaderVersion: int = 0
        self.DataFormat: int = 0
        self.NumberOfCoordinates: int = 0
        self.HeaderSize: int = 0
        self.UserHeaderSize: int = 0
        self.NumberOfEvents: int = 0
        self.StartTime: float = 0
        self.StopTime: float = 0
        self.VersionString: str = ''
        self.FilePathName: str = ''
        self.Comment: str = ''

        self.DAQSourceCode: bool = False
        self.DANSourceCode: bool = False
        self.CCFHistory: bool = False

        self.DAQVersion: int = 0
        self.DAQID: int = 0

        self.CCFHistory_list: list[str] = []
        self.DANSourceCode_list: list[str] = []

        self.int_size: int = 0

    def reset(self):
        """Resets self"""
        self.__init__()

    def readLMF(self, filepath: str, ignore_DAN: bool = False, ignore_DAQ: bool = False):
        """Reads LMF file and fills own parameters"""

        if self._Initialized:
            raise ValueError('Was already initialized, reset first.')

        self._filepath = filepath

        try:
            with open(self._filepath, 'rb') as file:
                # get general header
                self.HeaderVersion = readBytes(file, 4)
                self._updateHeaderVersion()
                self.DataFormat = readBytes(file, 4)
                self.NumberOfCoordinates = readBytes(file, self.int_size)
                self.HeaderSize = readBytes(file, self.int_size)
                self.UserHeaderSize = readBytes(file, self.int_size)
                self.NumberOfEvents = readBytes(file, self.int_size)

                file.read(4)
                self.StartTime = readBytes(file, 4)
                file.read(4)

                file.read(4)
                self.StopTime = readBytes(file, 4)
                file.read(4)

                self.VersionString = readCString(file)
                self.FilePathName = readCString(file)
                self.Comment = readCString(file)

                # CCF history strings
                if self.CCFHistory:
                    for _ in range(readBytes(file, 4)):
                        self.CCFHistory_list.append(readString(file))

                # DAN source code strings
                if self.DANSourceCode:
                    if ignore_DAN:
                        for _ in range(readBytes(file, 4)):
                            file.seek(file.tell() + 4 + readBytes(file, 4))
                    else:
                        for _ in range(readBytes(file, 4)):
                            self.DANSourceCode_list.append(readString(file))

                # Sanity check
                if self.int_size == 8:
                    self.HeaderVersion = readBytes(file, 4)
                user_header_size_sanity = readBytes(file, self.int_size)

                if user_header_size_sanity != self.UserHeaderSize:
                    raise ValueError('Something is wrong in the user data section...')

                # DAQ information
                self.DAQVersion = readBytes(file, 4)
                self.DAQID = readBytes(file, 4)

                # TDC stuff
                self.TDC.readTDC(file, self.DAQVersion, self.DAQID, ignore_DAQ)

                # set self to initialized
                self._Initialized = True

        except (FileNotFoundError, OSError):
            raise FileNotFoundError(f'File "{self._filepath}" could not be opened or found.')

    def _readEventTDC8HPRawFormatNoGroupingNewUserHeaderLMFV11(self, file: BinaryIO) -> bool:
        """Read next event from file"""
        # TODO: not implemented fully yet - probably never needed since python would be too slow for reading anyways

        try:
            start_tell = file.tell()

            bits = readBits(file, readBytes(file, 4) * 4)
            # TODO: do something with bits

            changed_mask_read = readBytes(file, 4)
            if changed_mask_read:
                for _ in range(32):
                    readDouble(file)

            for _ in range(readBytes(file, 4)):
                file.read(1)

            self._EventOffset += file.tell() - start_tell
            return True

        except struct.error:
            return False

    def readEvent(self) -> bool:
        """Read next event from file"""
        # TODO: not implemented fully yet - probably never needed since python would be too slow for reading anyways

        if not self._Initialized:
            raise ValueError('LM was not initialized yet.')

        try:
            with open(self._filepath, 'rb') as file:
                file.seek(self.HeaderSize + self.UserHeaderSize + self._EventOffset)
                if self.TDC.GroupingEnable and self.TDC.UserHeaderVersion >= 5 and self.DAQID == 0x10 and self.TDC.LMFVersion >= 11:
                    return self._readEventTDC8HPRawFormatNoGroupingNewUserHeaderLMFV11(file)
                else:
                    raise NotImplementedError('These TDC parameters are not implemented yet.')

        except (FileNotFoundError, OSError):
            raise FileNotFoundError(f'File "{self._filepath}" could not be opened or found.')

    def readEvents(self):
        """Read all events from file"""
        # TODO: not implemented fully yet - probably never needed since python would be too slow for reading anyways

        if not self._Initialized:
            raise ValueError('LM was not initialized yet.')

        try:
            with open(self._filepath, 'rb') as file:
                file.seek(self.HeaderSize + self.UserHeaderSize)
                # TODO: self.readEvent() in a loop and return total data

        except (FileNotFoundError, OSError):
            raise FileNotFoundError(f'File "{self._filepath}" could not be opened or found.')

    def _updateHeaderVersion(self):
        """Updates the header version, should be called after setting the header version"""

        if not isinstance(self.HeaderVersion, int):
            raise ValueError('HeaderVersion has not yet been set')

        header_bits = decToBits(self.HeaderVersion, 32)

        self.DAQSourceCode = header_bits[31]
        self.DANSourceCode = header_bits[30]
        self.CCFHistory = header_bits[29]

        # get actual header version
        actual_version = bitsToDec(header_bits[3:])
        if actual_version == 0 or actual_version == 0x74656:
            self.int_size = 4
        elif actual_version == 0x74657:
            self.int_size = 8
        else:
            raise NotImplementedError(f'Unknown version with LMHeaderVersion = {hex(actual_version)}')

    def __repr__(self) -> str:
        """Settings as text"""

        if not self._Initialized:
            raise RuntimeError('LM not initialized yet')
        output_dict = {
            'HeaderVersion': hex(self.HeaderVersion),
            'IntSize': self.int_size,
            'DataFormat': hex(self.DataFormat),
            'NumberOfCoordinates': self.NumberOfCoordinates,
            'HeaderSize': self.HeaderSize,
            'UserHeadSize': self.UserHeaderSize,
            'NumberOfEvents': self.NumberOfEvents,
            'StartTime': datetime.fromtimestamp(self.StartTime),
            'StopTime': datetime.fromtimestamp(self.StopTime),
            'VersionString': self.VersionString,
            'FilePathName': self.FilePathName,
            'Comment': self.Comment,
            'DANSourceCode': len(self.DANSourceCode_list),
            'CCFHistory': len(self.CCFHistory_list),
            'DAQVersion': self.DAQVersion,
            'DAQID': self.DAQID,
            'TDC': self.TDC
        }
        return 'LM(' + ', '.join([f'{key}={value}' for key, value in output_dict.items()]) + ')'


def main():
    """Reads the header and all events of a LMF file"""

    lm = LM()
    lm.readLMF(f'C:/Users/Alex/Uni/TU/Doktorat/Laser/Messungen/240618_Equal_inputs/from_picoTimingDiscriminator_16ns_100s.lmf', ignore_DAN=True, ignore_DAQ=True)
    print(lm)

    start = time()
    i = 0
    while True:
        if i % 10000 == 0:
            print(f'Event {i}')
        if not lm.readEvent():
            break
        i += 1
    print(f'Event {i}')
    print(f'Took {time() - start} seconds to read from file')


if __name__ == '__main__':
    main()
