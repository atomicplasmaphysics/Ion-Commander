# Coding Style
Rules for all code in this project. The goal: code that can be read and maintained without its author.

## Naming
- Functions and methods: `camelCase` (`getPressure`, `updateLoop`)
- Variables and attributes: `snake_case` (`chiller_flow_low`)
- Classes: `PascalCase` (`LaserVBoxLayout`)
- `UPPER_CASE` only for real module constants and `Enum` members (`FitModel.POWER_LAW`)
- Widgets: `<kind>_<thing>`, e.g. `label_shutter`, `indicator_shutter`, `status_shutter`, `button_shutter`, `spinbox_ramp`, `combobox_gauge`

## Comments and docstrings
- The code should speak for itself
- Comments are short and lowercase: section headers in long blocks (UI building) and notes on tricky implementations
- Every function and class has a docstring; reST with `:param:` and `:return:` where it helps, one line for trivial functions
- No module docstrings at the top of a file, the classes and functions have their own docstrings

```python
def getPrefix(number: float | int, use_latex: bool = False) -> tuple[float | int, str]:
    """
    Gets the prefix of a number and returns the converted number and the prefix

    :param number: input number
    :param use_latex: use latex prefixes
    :return: tuple of converted number and prefix
    """

    ...


def thyracontPressureToVoltage(pressure: float) -> float:
    """Convert pressure in mbar to voltage"""
    return 0.6 * log(pressure, 10) + 6.8
```

## Type hints
- Every argument and return value is annotated, `X | None` for optional values

## Line length
- Aim for 120 characters, longer lines are fine
- Never break inside a string: a text up to about 350 characters stays on one line, only longer texts are split
  (at sentence boundaries)
- If arguments are broken, every argument gets its own line

```python
self.connection_grid.addWidgets(
    self.label_shutter,
    self.indicator_shutter,
    self.status_shutter,
    self.button_shutter
)
```

## Imports
Standard library and third-party packages first, two blank lines, then the project packages in the order
`Config`, `DB`, `Socket`, `Utility`, `Connection`. One line per module up to about 150 characters, longer
import lists are wrapped in brackets over several lines. No unused imports.

```python
from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QGroupBox
from PyQt6.QtGui import (
    QIcon, QPainter, QPixmap, QColor, QBrush, QLinearGradient, QPainterPath, QAction, QFont, QFontMetrics, QTextCursor,
    QPen, QTextFormat, QPalette
)


from Config.GlobalConf import GlobalConf, DefaultParams

from DB.db import DB

from Utility.Layouts import InsertingGridLayout, IndicatorLed

from Connection.Monaco import MonacoConnection
```

## Strings and numbers
- Strings in single quotes ('text'), docstrings in double quotes ("""Text"""), f-strings
- Double quotes only if the string contains a single quote or inside an f-string (`f'{info["rows"]}'`)
- Exponents as `1E-4`

## Structure
- Write it out if it appears 2-3 times; a helper or a loop only beyond that or for really identical logic
- No generic frameworks or spec tables for a single use
- A file with one topic stays one file, also if it is big (e.g. all widgets in `Utility/Layouts.py`)
- Allowed: `dataclass`, `Enum`, nested callback functions, comprehensions, lambdas, `match`, `:=`
- Fixed sets of choices are an `Enum` instead of a dict or strings (autocomplete), functions as values with `enum.member()`

## Constants and settings
- Defaults and limits belong to `DefaultParams` in `Config/GlobalConf.py`, grouped per device
- Values the user can change are stored with `QSettings`, with the `DefaultParams` value as default

## Errors
- Values from devices and threads are checked in the callback, logged and ignored:

```python
def chillerFlow(flow: float):
    if (not isinstance(flow, float) and not isinstance(flow, int)) or flow == -1:
        GlobalConf.logger.error(f'Chiller flow must be <float> and not -1, got {type(flow)} with value "{flow}"')
        return
```

- Exceptions only at the device and IO boundaries

## Testing
- No command line arguments: every device module ends with a `main()` that tries the device, so the file can be started directly from PyCharm

```python
def main():
    with ThyracontConnection('COM3') as thyracont:
        print(thyracont.getPressureAll())


if __name__ == '__main__':
    main()
```

## Commits
- Every commit increases the version by one (`GlobalConf.version`): `v0.1.151 Short title`
- A few short bullet lines below the title
- Open items go to [TODO.md](TODO.md) as short lines, grouped by topic; done items move to [TODONE.md](TODONE.md) under the same topic
