import json
import re
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path


import numpy as np
from scipy.signal import find_peaks, peak_widths


from Config.GlobalConf import GlobalConf
from Config.StylesConf import Colors


# nominal mass -> (short label, all candidates); assignment by nominal mass only (the ARIS can not tell N₂⁺ from CO⁺)
SPECIES: dict[int, tuple[str, str]] = {
    1: ('H⁺', 'H⁺'),
    2: ('H₂⁺', 'H₂⁺, D⁺'),
    3: ('H₃⁺', 'H₃⁺, HD⁺'),
    4: ('He⁺', 'He⁺, D₂⁺'),
    6: ('C²⁺', 'C²⁺'),
    7: ('N²⁺', 'N²⁺'),
    8: ('O²⁺', 'O²⁺'),
    10: ('Ne²⁺', 'Ne²⁺, B⁺'),
    12: ('C⁺', 'C⁺ (CO, CO₂, CH₄, hydrocarbons)'),
    13: ('CH⁺', 'CH⁺'),
    14: ('N⁺/CH₂⁺', 'N⁺, CH₂⁺, N₂²⁺, CO²⁺'),
    15: ('CH₃⁺', 'CH₃⁺ (CH₄, hydrocarbons, IPA), NH⁺'),
    16: ('O⁺/CH₄⁺', 'O⁺, CH₄⁺, NH₂⁺, O₂²⁺'),
    17: ('OH⁺', 'OH⁺ (H₂O), NH₃⁺'),
    18: ('H₂O⁺', 'H₂O⁺, NH₄⁺'),
    19: ('H₃O⁺/F⁺', 'H₃O⁺, F⁺, HDO⁺ (IPA fragment)'),
    20: ('Ar²⁺/HF⁺', 'Ar²⁺, HF⁺, Ne⁺, D₂O⁺'),
    22: ('CO₂²⁺/Ne⁺', 'CO₂²⁺, ²²Ne⁺'),
    24: ('C₂⁺', 'C₂⁺, Mg⁺'),
    25: ('C₂H⁺', 'C₂H⁺'),
    26: ('C₂H₂⁺', 'C₂H₂⁺, CN⁺'),
    27: ('C₂H₃⁺', 'C₂H₃⁺ (hydrocarbons, IPA), HCN⁺, Al⁺'),
    28: ('N₂⁺/CO⁺', 'N₂⁺, CO⁺, C₂H₄⁺, Si⁺'),
    29: ('C₂H₅⁺/CHO⁺', 'C₂H₅⁺, CHO⁺ (IPA, alcohols), ¹⁵N¹⁴N⁺, ¹³CO⁺'),
    30: ('NO⁺/C₂H₆⁺', 'NO⁺, C₂H₆⁺, CH₂O⁺, ¹⁵N₂⁺'),
    31: ('CH₂OH⁺', 'CH₂OH⁺/CH₃O⁺ (IPA, alcohols), CF⁺, P⁺'),
    32: ('O₂⁺', 'O₂⁺, CH₃OH⁺, S⁺'),
    33: ('HS⁺', 'HS⁺, CH₃OH₂⁺'),
    34: ('H₂S⁺', 'H₂S⁺, ¹⁸O¹⁶O⁺'),
    35: ('Cl⁺', 'Cl⁺'),
    36: ('HCl⁺/³⁶Ar⁺', 'HCl⁺, ³⁶Ar⁺'),
    37: ('³⁷Cl⁺', '³⁷Cl⁺, C₃H⁺'),
    38: ('C₃H₂⁺', 'C₃H₂⁺, ³⁸Ar⁺, H³⁷Cl⁺, F₂⁺'),
    39: ('C₃H₃⁺', 'C₃H₃⁺ (hydrocarbons), K⁺'),
    40: ('Ar⁺', 'Ar⁺, C₃H₄⁺'),
    41: ('C₃H₅⁺', 'C₃H₅⁺ (hydrocarbons, IPA)'),
    42: ('C₃H₆⁺/C₂H₂O⁺', 'C₃H₆⁺, C₂H₂O⁺ (IPA, acetone)'),
    43: ('C₃H₇⁺/C₂H₃O⁺', 'C₃H₇⁺, C₂H₃O⁺ (IPA, acetone, hydrocarbons)'),
    44: ('CO₂⁺', 'CO₂⁺, C₃H₈⁺, N₂O⁺, C₂H₄O⁺'),
    45: ('C₂H₅O⁺', 'C₂H₅O⁺ = CH₃CHOH⁺ (IPA base peak), CHO₂⁺, ¹³CO₂⁺'),
    46: ('C₂H₆O⁺/NO₂⁺', 'C₂H₅OH⁺ (ethanol), NO₂⁺, HCOOH⁺'),
    47: ('CFO⁺', 'CFO⁺ (PFPE), CH₃O₂⁺, PO⁺'),
    48: ('SO⁺', 'SO⁺, Ti⁺, O₃⁺'),
    50: ('CF₂⁺', 'CF₂⁺ (PFPE, fluorocarbons), C₄H₂⁺'),
    51: ('CHF₂⁺', 'CHF₂⁺, C₄H₃⁺'),
    52: ('C₄H₄⁺', 'C₄H₄⁺, Cr⁺'),
    53: ('C₄H₅⁺', 'C₄H₅⁺'),
    54: ('C₄H₆⁺', 'C₄H₆⁺, Fe⁺ (54)'),
    55: ('C₄H₇⁺', 'C₄H₇⁺ (hydrocarbons, oil)'),
    56: ('C₄H₈⁺', 'C₄H₈⁺, Fe⁺'),
    57: ('C₄H₉⁺', 'C₄H₉⁺ (hydrocarbons, oil)'),
    58: ('C₃H₆O⁺', 'C₃H₆O⁺ (acetone), C₄H₁₀⁺, Ni⁺'),
    59: ('C₃H₇O⁺', 'C₃H₇O⁺ (IPA M−H)'),
    60: ('C₃H₈O⁺', 'C₃H₈O⁺ (IPA molecular ion), CH₃COOH⁺'),
    61: ('C₂H₅O₂⁺', 'C₂H₅O₂⁺ (acetates)'),
    63: ('Cu⁺', '⁶³Cu⁺, CH₃SO⁺'),
    64: ('SO₂⁺/S₂⁺', 'SO₂⁺, S₂⁺, Zn⁺'),
    65: ('⁶⁵Cu⁺', '⁶⁵Cu⁺, C₅H₅⁺'),
    67: ('C₅H₇⁺', 'C₅H₇⁺'),
    69: ('CF₃⁺', 'CF₃⁺ (PFPE/Fomblin, fluorocarbons), C₅H₉⁺'),
    70: ('C₅H₁₀⁺', 'C₅H₁₀⁺, Cl₂⁺'),
    71: ('C₅H₁₁⁺', 'C₅H₁₁⁺ (oil)'),
    73: ('C₃H₉Si⁺', 'Si(CH₃)₃⁺ (siloxanes, silicone)'),
    77: ('C₆H₅⁺', 'C₆H₅⁺ (aromatics)'),
    78: ('C₆H₆⁺', 'C₆H₆⁺ (benzene)'),
    79: ('C₆H₇⁺', 'C₆H₇⁺, Br⁺'),
    81: ('C₆H₉⁺', 'C₆H₉⁺, ⁸¹Br⁺'),
    83: ('C₆H₁₁⁺', 'C₆H₁₁⁺ (oil)'),
    84: ('Kr⁺', 'Kr⁺, C₆H₁₂⁺'),
    85: ('C₆H₁₃⁺', 'C₆H₁₃⁺ (oil), CClF₂⁺'),
    91: ('C₇H₇⁺', 'C₇H₇⁺ (toluene, aromatics)'),
    92: ('C₇H₈⁺', 'C₇H₈⁺ (toluene)'),
    97: ('C₂F₃O⁺', 'C₂F₃O⁺ (PFPE)'),
    100: ('C₂F₄⁺', 'C₂F₄⁺ (PFPE, PTFE)'),
    105: ('C₈H₉⁺', 'C₈H₉⁺ (xylene), C₇H₅O⁺'),
    119: ('C₂F₅⁺', 'C₂F₅⁺ (PFPE)'),
    129: ('Xe⁺ (129)', '¹²⁹Xe⁺'),
    131: ('Xe⁺', '¹³¹Xe⁺'),
    132: ('Xe⁺ (132)', '¹³²Xe⁺'),
    147: ('C₅H₁₅OSi₂⁺', 'siloxane fragment'),
    149: ('C₈H₅O₃⁺', 'C₈H₅O₃⁺ (phthalates, plasticizer)'),
    169: ('C₃F₇⁺', 'C₃F₇⁺ (PFPE)'),
    207: ('C₅H₁₅O₃Si₃⁺', 'cyclic siloxane D3 fragment'),
}


@dataclass(frozen=True)
class GasProperties:
    """
    Data of a gas for partial pressures and leak rates

    :param name: name of the gas
    :param mass: main mass
    :param fraction: share of the ions of the gas at the main mass (70 eV electron impact, NIST-like)
    :param sensitivity: sensitivity relative to N₂ (literature ranges, rough)
    :param pump_key: key of the pumping speed in a <Pump> (gases without own value use N2)
    """

    name: str
    mass: int
    fraction: float
    sensitivity: float
    pump_key: str = 'N2'


class Gas(Enum):
    """Gases of the partial pressures and the leak rates (rough numbers, adjust to the setup)"""

    HE = GasProperties('He', 4, 1.0, 0.18, 'He')
    H2 = GasProperties('H₂', 2, 0.98, 0.46, 'H2')
    H2O = GasProperties('H₂O', 18, 0.77, 1.0)
    N2 = GasProperties('N₂', 28, 0.90, 1.0)
    O2 = GasProperties('O₂', 32, 0.88, 0.9)
    AR = GasProperties('Ar', 40, 0.88, 1.25, 'Ar')
    CO2 = GasProperties('CO₂', 44, 0.75, 1.4)
    IPA = GasProperties('IPA', 45, 0.53, 3.0)


class LeakGas(Enum):
    """
    Gases used for leak tests: masses of their fingerprint and the color of their labels. A peak at one of the masses is
    labelled in the color of the gas, the gas counts as present if its fingerprint is found (<detectLeakGases>)
    """

    HELIUM = ('Helium', (4,), Colors.color_pink)
    NITROGEN = ('Nitrogen', (7, 14, 28), Colors.color_blue_light)
    ISOPROPANOL = ('Isopropanol', (15, 19, 27, 29, 31, 41, 42, 43, 45, 59, 60), Colors.color_red)

    @property
    def title(self) -> str:
        """Name of the gas"""
        return self.value[0]

    @property
    def masses(self) -> tuple[int, ...]:
        """Masses of the fingerprint"""
        return self.value[1]

    @property
    def color(self) -> str:
        """Color of the labels"""
        return self.value[2]

    @staticmethod
    def ofMass(mass: int) -> 'LeakGas | None':
        """Leak gas whose fingerprint contains this mass (IPA before nitrogen), None if there is none"""

        for gas in (LeakGas.ISOPROPANOL, LeakGas.HELIUM, LeakGas.NITROGEN):
            if mass in gas.masses:
                return gas
        return None


@dataclass
class Peak:
    """
    Peak of a mass spectrum

    :param mass: mass at the maximum in u
    :param height: dp/dm at the maximum
    :param prominence: prominence in decades
    :param certain: the mass is close enough to an integer for an assignment
    """

    mass: float
    height: float
    prominence: float
    certain: bool

    @property
    def nominal(self) -> int:
        """Nearest integer mass"""
        return int(round(self.mass))

    @property
    def label(self) -> str:
        """Mass and short species label, e.g. "28 N₂⁺/CO⁺" ("?" if not assigned)"""
        if not self.certain or self.nominal not in SPECIES:
            return f'{self.mass:.1f} ?'
        return f'{self.nominal} {SPECIES[self.nominal][0]}'

    @property
    def candidates(self) -> str:
        """All candidate ions"""
        return SPECIES.get(self.nominal, ('', 'unassigned'))[1] if self.certain else 'off-integer mass'

    @property
    def leak_gas(self) -> LeakGas | None:
        """Leak gas whose fingerprint contains the peak"""
        return LeakGas.ofMass(self.nominal) if self.certain else None


# peak detection (like aris_extract.py of the outgassing measurements 2026-11)
PEAK_MIN_PROMINENCE = 0.18
PEAK_MAX_RELATIVE_WIDTH = 0.08
PEAK_MIN_ABSOLUTE_WIDTH = 0.3
PEAK_MAX_MASS_DEVIATION = 0.35
PEAK_MIN_MASS = 0.8
PEAK_MIN_RELATIVE_HEIGHT = 1E-3


def findPeaks(masses: np.ndarray, values: np.ndarray) -> list[Peak]:
    """
    Finds the mass peaks of a spectrum (prominence in decades of the log, broad humps are left out)

    :param masses: mass axis in u (windowFn2)
    :param values: dp/dm (mappedRelative or absolute)
    """

    masses = np.asarray(masses, float)
    values = np.asarray(values, float)
    if masses.size != values.size or masses.size < 3 or not np.any(values > 0):
        return []
    log_values = np.log10(np.clip(values, np.nanmax(values) * 1E-9, None))
    indices, properties = find_peaks(log_values, prominence=PEAK_MIN_PROMINENCE)
    if not indices.size:
        return []
    _, _, left, right = peak_widths(values, indices, rel_height=0.5)
    channels = np.arange(masses.size)
    peaks = []
    for index, prominence, left_edge, right_edge in zip(indices, properties['prominences'], left, right):
        mass = masses[index]
        if mass < PEAK_MIN_MASS:
            continue
        width = np.interp(right_edge, channels, masses) - np.interp(left_edge, channels, masses)
        if width > max(PEAK_MIN_ABSOLUTE_WIDTH, PEAK_MAX_RELATIVE_WIDTH * mass):
            continue
        certain = abs(mass - round(mass)) <= PEAK_MAX_MASS_DEVIATION
        peaks.append(Peak(float(mass), float(values[index]), float(prominence), certain))
    if not peaks:
        return []

    # low masses have many channels per u: only the highest peak per nominal mass, none in the noise far below the top
    highest: dict[int, Peak] = {}
    minimum_height = PEAK_MIN_RELATIVE_HEIGHT * max(peak.height for peak in peaks)
    for peak in peaks:
        if peak.height >= minimum_height and (peak.nominal not in highest or peak.height > highest[peak.nominal].height):
            highest[peak.nominal] = peak
    return sorted(highest.values(), key=lambda peak: peak.mass)


def gasShare(masses: np.ndarray, values: np.ndarray, gas: Gas) -> float:
    """
    Share of a gas in the total pressure (main mass ± 0.5 u, corrected by the fraction there and the sensitivity)

    :param masses: mass axis in u
    :param values: dp/dm (relative or absolute, the share does not depend on it)
    :param gas: gas
    """

    masses = np.asarray(masses, float)
    values = np.asarray(values, float)
    total = np.trapezoid(values, masses)
    inside = (masses >= gas.value.mass - 0.5) & (masses <= gas.value.mass + 0.5)
    if total <= 0 or inside.sum() < 2:
        return 0.
    return float(np.trapezoid(values[inside], masses[inside]) / total / gas.value.fraction / gas.value.sensitivity)


# gas of the partial pressure of each leak gas
LEAK_GAS_PRESSURE = {LeakGas.HELIUM: Gas.HE, LeakGas.NITROGEN: Gas.N2, LeakGas.ISOPROPANOL: Gas.IPA}


def detectLeakGases(peaks: list[Peak], masses: np.ndarray, values: np.ndarray) -> dict[LeakGas, float]:
    """
    Leak gases whose fingerprint is in the peaks, with their share of the total pressure. There is always some helium
    and nitrogen in a vacuum system: a leak shows up as an increase of the share (compare with a baseline)

    - Helium: peak at 4 (D₂ is also at 4, rare in a UHV system)
    - Nitrogen: peaks at 28 and 14 with 28/14 between 4 and 30 (N₂: ~14, CO alone has almost nothing at 14)
    - Isopropanol: peak at 45 (base peak), higher than 31, 41, 43, 59 with at least two of them present (27 and 29 also
      come from hydrocarbons and ¹⁵N¹⁴N)

    :param peaks: peaks of <findPeaks>
    :param masses: mass axis in u
    :param values: dp/dm of the peaks
    """

    heights = {peak.nominal: peak.height for peak in peaks if peak.certain}
    found = []
    if 4 in heights:
        found.append(LeakGas.HELIUM)
    if 28 in heights and 14 in heights and 4 <= heights[28] / heights[14] <= 30:
        found.append(LeakGas.NITROGEN)
    ipa_others = [mass for mass in (31, 41, 43, 59) if mass in heights]
    if 45 in heights and len(ipa_others) >= 2 and all(heights[45] >= heights[mass] for mass in ipa_others):
        found.append(LeakGas.ISOPROPANOL)
    return {gas: gasShare(masses, values, LEAK_GAS_PRESSURE[gas]) for gas in found}


def labelsWithoutOverlap(masses: list[float], heights: list[float], label_width: float) -> list[bool]:
    """
    Which labels of the peaks are shown: the highest peaks first, a label is hidden if a shown label is closer than its
    width (zooming in shows more labels, zooming out only the highest)

    :param masses: masses of the labels (x positions)
    :param heights: heights of the peaks (absolute values are compared, e.g. differences)
    :param label_width: width of a label in mass units (the labels are rotated: height of the text)
    :returns: True for every shown label
    """

    shown = [False] * len(masses)
    placed: list[float] = []
    for index in sorted(range(len(masses)), key=lambda index: -abs(heights[index])):
        if all(abs(masses[index] - mass) >= label_width for mass in placed):
            shown[index] = True
            placed.append(masses[index])
    return shown


def leakGasText(found: dict[LeakGas, float]) -> str:
    """Found leak gases with their share, e.g. "He 0.9 %, N₂ 23 %" ("none" if none)"""

    names = {LeakGas.HELIUM: 'He', LeakGas.NITROGEN: 'N₂', LeakGas.ISOPROPANOL: 'IPA'}
    return ', '.join(f'{names[gas]} {share * 100:.2g} %' for gas, share in found.items()) or 'none'


# file names of the outgassing measurements: <sample>_<gas>_<phase>_<YYYY-MM-DDTHH-MM-SS>.json (time in UTC)
NAME_PATTERN = re.compile(r'(?P<ts>\d{4}-\d\d-\d\dT\d\d-\d\d-\d\d)$')
# warn if there are more counts per valid event (detector pile-up)
PILEUP_WARNING = 1.5


class ARISMeasurement:
    """
    Saved ARIS session (save file of dis.exe or Ion Commander) with the absolute spectrum:
    dp/dm [mbar/u] = total pressure * mappedRelative / integral(mappedRelative), N₂ equivalent

    :param path: save file (.json)
    """

    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.state: dict = json.loads(self.path.read_text(encoding='utf-8'))['state']
        state = self.state
        self.masses = np.asarray(state['windowFn2'], float)
        self.raw = np.asarray(state['raw'], float)
        mapped = np.asarray(state['mappedRelative'], float)
        self.pressure = float(state.get('avgCoarsePressure') or 0)
        area = np.trapezoid(mapped, self.masses)
        self.dpdm = self.pressure * mapped / area if area > 0 else np.zeros_like(mapped)
        valids = state.get('totalValids') or 0
        self.pileup = float(self.raw.sum() / valids) if valids else float('nan')
        self.range_mode = str(state.get('rangeMode', '?'))
        self.time = self.measurementTime()
        self.mapped = mapped
        self.peaks = findPeaks(self.masses, mapped)
        self.leak_gases = detectLeakGases(self.peaks, self.masses, mapped)

    def measurementTime(self) -> datetime:
        """Time of the measurement (from the file name, otherwise from the state), local"""

        match = NAME_PATTERN.search(self.path.stem)
        if match:
            moment = datetime.strptime(match['ts'], '%Y-%m-%dT%H-%M-%S').replace(tzinfo=timezone.utc)
            return moment.astimezone()
        return datetime.fromtimestamp(float(self.state.get('time', 0)) / 1000, tz=timezone.utc).astimezone()

    def partialPressure(self, mass: int) -> float:
        """Partial pressure (N₂ equivalent) in the window mass ± 0.5 u in mbar"""

        inside = (self.masses >= mass - 0.5) & (self.masses <= mass + 0.5)
        return float(np.trapezoid(self.dpdm[inside], self.masses[inside])) if inside.sum() > 1 else 0.

    def gasPressure(self, gas: Gas) -> float:
        """Partial pressure of a gas: main mass, corrected by its fraction there and its sensitivity, in mbar"""
        return self.pressure * gasShare(self.masses, self.mapped, gas)

    def dpdmAt(self, masses: np.ndarray) -> np.ndarray:
        """dp/dm interpolated at other masses (for differences between measurements)"""
        return np.interp(masses, self.masses, self.dpdm)


@dataclass
class Pump:
    """
    Turbo pump with its pumping speeds in l/s at the flange; gases without own value use N2

    :param name: name of the pump
    :param speeds: pumping speed per gas key (N2, He, H2, Ar)
    """

    name: str
    speeds: dict[str, float] = field(default_factory=dict)

    def speed(self, gas: Gas, conductance: float = 0) -> float:
        """
        Effective pumping speed for a gas in l/s

        :param gas: gas
        :param conductance: conductance of the line between chamber and pump in l/s (0: none, the speed at the flange)
        """

        speed = self.speeds.get(gas.value.pump_key, self.speeds.get('N2', 0))
        if conductance > 0 and speed > 0:
            return 1 / (1 / speed + 1 / conductance)
        return speed


# Pfeiffer HiPace 300 H datasheet: N2 260, Ar 255, He 255, H2 220 l/s at the flange
DEFAULT_PUMP = Pump('HiPace 300 H', {'N2': 260, 'He': 255, 'H2': 220, 'Ar': 255})
PUMP_KEYS = ('N2', 'He', 'H2', 'Ar')
# air: N₂ and O₂ fractions, to split a N₂ increase into an air part and excess N₂
AIR_N2 = 0.781
AIR_O2 = 0.209


def loadPumps() -> list[Pump]:
    """Pumps of the settings, the default pump first if it was not changed"""

    text = GlobalConf.settings.value(GlobalConf.aris_pumps_name, defaultValue='', type=str)
    try:
        pumps = [Pump(item['name'], {key: float(value) for key, value in item['speeds'].items()}) for item in json.loads(text)]
    except (ValueError, KeyError, TypeError):
        pumps = []
    if not any(pump.name == DEFAULT_PUMP.name for pump in pumps):
        pumps.insert(0, Pump(DEFAULT_PUMP.name, dict(DEFAULT_PUMP.speeds)))
    return pumps


def savePumps(pumps: list[Pump]):
    """Stores the pumps in the settings"""
    GlobalConf.settings.setValue(GlobalConf.aris_pumps_name, json.dumps([asdict(pump) for pump in pumps]))


def listMeasurements(folder: Path | str) -> list[Path]:
    """Save files (.json) of a folder, newest first"""

    folder = Path(folder)
    if not folder.is_dir():
        return []
    return sorted(folder.glob('*.json'), key=lambda path: path.stat().st_mtime, reverse=True)


def main():
    """Analysis of the outgassing measurements of 2026-11 (only reads): peaks, leak gases, partial pressures"""

    folder = Path(r'D:\Messungen\261109_outgassing_LN2\mass_spectrometer')
    for path in listMeasurements(folder)[:8]:
        measurement = ARISMeasurement(path)
        print(f'{path.name}: p = {measurement.pressure:.2E} mbar, {len(measurement.peaks)} peaks, leak gases: {leakGasText(measurement.leak_gases)}')
        print('   ' + ', '.join(peak.label for peak in measurement.peaks))
        print('   ' + '  '.join(f'{gas.value.name}={measurement.gasPressure(gas):.2E}' for gas in Gas))


if __name__ == '__main__':
    main()
