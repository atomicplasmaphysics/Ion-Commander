# Ion Commander
Quick and dirty python code for commanding our Ions in the LaserLab 💡⚔

## Installation
The GUI needs [Python ≥ 3.11](https://www.python.org/downloads/) with following packages installed:

```
Package     min. Version
----------- ------------
PyQt6       6.5.2
pyqtgraph   0.13.3
numpy       1.24.3
scipy       1.10.1
matplotlib  3.8.3
pyserial    3.5
duckdb      1.3.2
```
`pip install -r requirements.txt` installs all of them.
**Close Ion Commander before updating packages**: Windows cannot replace files of packages that are loaded by a running
program, pip then leaves half-installed packages behind (e.g. `No module named 'matplotlib.backends.registry'`).
Repair: delete the broken package folder and the `~...` folders in `venv/Lib/site-packages` and install the package again.
At every start `main.py` checks the packages of `requirements.txt` (`Utility/Requirements.py`, test: start the file):
a missing or broken package stops the start with a message box that shows the `pip install` command, a wrong version or a
missing optional package is only logged as warning.

Power meter (Thorlabs): needs the TLPMX driver (`TLPMX_64.dll`, part of the Thorlabs "Optical Power Monitor" software). Without it
the Power Meter panel shows "No driver" (explained once in the log), all other devices work.

Optional (for the camera in the Monitor tab, the Spinnaker SDK/SpinView must be installed), one of:
- `spinnaker_python` (PySpin): wheel from the Teledyne website, must match the installed Spinnaker version and the Python version
- `harvesters` (`pip install harvesters`): uses the GenTL producer of the installed Spinnaker SDK (`Spinnaker_GenTL_*.cti`)

Without them no camera is available.
"Log beam" in the camera panel stores the centroid (crosshair), FWHM, maximum and saturation of the beam in the table `Camera` (History tab) at every logging interval, only while new images arrive (live image).
"Beam file" writes the beam of every image (or of every n-th image, "every" below the switch) into `Images/beam/<name>_<date>_<time>.csv` (time, frame, centroid, FWHM, maximum, saturation, image file); "Raw images" also saves the raw values of every logged image as NPY into the folder `Images/beam/<name>_<date>_<time>/` (a lot of disk space); scripts use `CAMERA:startBeamLog(name, every=1, save_images=False)` / `CAMERA:stopBeamLog()` / `CAMERA:getBeamLog()`. The live image runs while the log is active (started and stopped by the panel if it was off). `CAMERA:captureImage(name)` saves one image (PNG/NPY) and answers with the beam statistics.
"Scale" shows a yellow line: drag its ends onto something of known length in the image and enter that length (mm); the beam is then also shown and logged in µm (History columns `*_um`, beam file `x_um` ... `fwhm_y_um`, `captureImage` answers `x_um` ... `fwhm_y_um`). Off: only pixels, no line.
With `harvesters` the Blackfly S (BFS-U3-16S2M, 1440x1080) delivers ~200 fps; the live view shows ~30 fps (`DefaultParams.camera_live_interval`).
A camera that stops sending images (seen after many hours of live image) is recovered automatically: after 3 failed images the acquisition is restarted, after 6 the camera is reconnected (live continues), after 2 reconnects without an image the live image stops. All steps are events (source "Camera").

Pressure panel: every gauge has a small graph of the last minute; a click shows this gauge with the last hour in the History tab. The up/down buttons change the order.
PSU, EBIS, Electrometer and Power Meter connect in the background (the GUI does not hang while a device is opened or reconnected).
Laser: the chiller pressure (`?CHP`) is shown in psi (the Monaco manual gives no unit, the values only fit psi), green in the middle and red at the limits of the laser.

To execute the GUI, download all files from this repository and execute the `main.py` file from the console.
```bash
>> python3 main.py
```

### Alternative Installation
If one wishes to execute the GUI without calling it from the console, [PyInstaller](https://pyinstaller.org/en/stable/) can be used to compile all needed python files into one executable.
After executing the `compile\pyinstaller.py` file (same packages and package PyInstaller are needed), a `Ion Commander.exe` will be created in the main folder.
For further information read the description of the `compile\pyinstaller.py` file.

## CommandServer (control from other programs)
While the GUI runs, other programs (Python, LabVIEW, MATLAB, PowerShell, an AI assistant, ...) can use the connected devices via TCP
(`localhost:6969`): send `PSU:measureVoltage(0)`, get `0:1234.5`. **[COMMANDSERVER.md](COMMANDSERVER.md)** documents the protocol,
the answers and error states, the devices, examples in several languages and all functions of all devices.
`Socket/CommandClient.py` is a small client (standard library only, can be copied into other programs).
The tab `CommandServer` shows the state and the connected clients with their commands, restarts the server and sets the access of
external clients (full, read only, or reading for everybody and all functions after `LOGIN <password>`); commands and answers are single lines.
After adding or changing functions of a connection class, update the function reference by starting `Utility/CommandServerDoc.py`.

## Scripts
Scripts (tab `Scripts`, files `Scripts/*.lsd`) send commands to the devices via the CommandServer (`DEVICE:function(arguments)`,
the functions are the ones of the classes in `Connection/`). Devices: `PSU`, `EBIS`, `LASER`, `DELAY`, `PRESSURE`, `POWER`, `ELECTROMETER`,
`CAMERA` (`COBOLD` is not available while the Measure tab is disabled).
**`Scripts/example.lsd` shows all features.** It only reads values, so it can simply be run; its last section has scans that change something (commented out).
```
TIME 3                                         # first line: interval between the steps in seconds
PRINT Wien filter scan                         # writes the text into the output and the results (takes no time)
WAIT                                           # one step without command (one interval)
WAIT 10                                        # this step takes 10 s instead of the interval
LASER:rlSet(%) 23, 24                          # "%" is replaced by every value -> one step per value
PSU:voltageSet(0,%);PSU:voltageSet(1,-%) 0:10:0.5  # ";" = several commands in ONE step, "start:stop:step" = range (stop included)
	WAIT                                       # tab = nested loop: executed for every value of the line directly above
	ELECTROMETER:readAverage(10)               # next step: mean, std and number of 10 electrometer readings
```
Lines on the same level are executed one after another; an indented block only belongs to the line directly above it
(the first step of the block is executed together with that line).
Basic math with `%` inside the function arguments is calculated: `-%`, `%+5`, `%-5`, `%*10`, `%/2`, `(%-1)*2`, `%**2`,
`abs(%)`, `round(%,1)`, `min(%,10)`, `max(%,0)` (e.g. with 2.5: `PSU:voltageSet(1,-%*2+1)` -> `PSU:voltageSet(1,-4)`).
No spaces inside the command (the space separates the command from the values). Arguments that are no math (e.g. `'run_%.lmf'`)
are only replaced. Wien filter scan: `PSU:voltageSet(0,%);PSU:voltageSet(1,-%) 0:50:0.5` plus an electrometer reading per step
(a negative voltage needs a channel with electronic polarity (EPU), otherwise set the polarity in the PSU panel and use `%`).

Several placeholders, variables and wait times as values:
```
TIME 1
VAR umax 100                                   # VAR without block: variable for the following lines ($umax)
PSU:voltageSet(0,%) 0:$umax:10                 # variables and math also in the values and ranges
	PSU:voltageSet(1,-%1/2+%) -2:2:1           # %1, %2, ... = value of the enclosing loop line with 0, 1, ... tabs (2D scan)
		ELECTROMETER:readAverage(10)
VAR u 0:50:0.5                                 # VAR with block: loop over the values, no step of its own
	PSU:voltageSet(0,$u);PSU:voltageSet(1,-$u)
	WAIT % 1, 5                                # WAIT % <values>: wait times as loop values (also WAIT $t, WAIT %1*2)
	PRINT u = $u V                             # placeholders/variables are also replaced in PRINT texts
```
Conditions and values read from devices while the script runs:
```
TIME 1
WAIT_UNTIL PRESSURE:getPressure(0) < 1E-8 TIMEOUT 3600 EVERY 10   # reads every 10 s until true, stops the script after 1 h
WAIT_UNTIL PRESSURE:getPressure(1) < 1E-7 TIMEOUT 600 CONTINUE    # CONTINUE: goes on after the timeout instead of stopping
VAR i = ELECTROMETER:readAverage(10)          # variable from a device answer (first number), read when the line is reached
VAR p = PRESSURE:getPressure(0) FALLBACK 1000  # FALLBACK: this value if the device answers with an error (no stop)
PRINT current $i A
PSU:voltageSet(1,$i*1E12)                      # usable in commands (with math), PRINT and WAIT_UNTIL (e.g. "< $i*2")
```
`WAIT_UNTIL` compares the first number of the answer (`<`, `<=`, `>`, `>=`, `==`, `!=`, True/False = 1/0) every `EVERY`
seconds (default: `TIME`); every reading is a row in the results. An error answer (device not connected) counts as "not yet".
Without `TIMEOUT` it waits until Stop. The steps after it are planned from the end of the wait (no burst of steps).
A `VAR <name> = <call>` whose device answers with an error stops the script, unless it has `FALLBACK <value>` (a number or
text, also with `%`, variables and math): then the variable gets that value and the script goes on (logged). Such variables
cannot be loop values, ranges or `WAIT` times (those are needed before the script starts). A stopped script has a row `STOPPED` with the reason in the results.

Branches and leaving a loop, decided while the script runs:
```
TIME 2
PSU:voltageSet(0,%) 0:1000:10                  # voltage scan ...
	VAR p = PRESSURE:getPressure(0)
	IF $p > 1E-6                               # IF <DEVICE:function(...) or value> <comparison> <value>
		PRINT pressure $p too high at % V
		BREAK                                  # ... stops when the pressure rises (continues after the loop)
	ELSE                                       # optional, directly below the IF block
		ELECTROMETER:readAverage(10)
IF LASER:stGet() == 'Standby'                  # texts only with == and != (quotes optional)
	PRINT the laser is in standby
```
`IF` compares like `WAIT_UNTIL` (first number of the answer, True/False = 1/0) but only once; its device call is a row in the
results, an error answer stops the script. `IF`, `ELSE` and `BREAK` take no time of their own (the block of an `IF` starts in
the next step). `BREAK` leaves the innermost loop (line with values and an indented block). The planned duration counts every
`IF`/`ELSE` block as executed and no `BREAK` as taken.

A variable set inside a block is only valid in that block. The Scripts tab checks the script while editing and shows
the number of steps and the planned duration (or the first error with its line), the progress bar shows the step,
the time until the next step and the remaining time (planned: longer if commands take longer than the interval).

The script editor highlights comments (grey), statements, devices, functions, numbers, strings and placeholders.
While typing, statements and devices are completed at the beginning of a line, and after `DEVICE:` the functions of the device
(`Ctrl+Space` opens the list, `Enter`/`Tab` inserts, `voltS` also finds `voltageSet`); the documentation of the selected
function is shown next to the list, its signature while typing the arguments, and when hovering over a function. Unknown devices or
functions (typos), calls whose arguments do not fit the function (e.g. `PSU:voltageSet(5)` misses the voltage, `PSU:measureVoltage`
misses the brackets) and the faulty line of the syntax check are underlined in red; hovering shows the reason.
While typing a channel argument of PSU/EBIS (e.g. `PSU:voltageSet(`), the channels are listed with their names from the panels
(double-click on a channel name in the PSU/EBIS panel renames it).
`Tab`/`Shift+Tab` indent/unindent all selected lines, `Ctrl+/` (also `Ctrl+Shift+7`) comments them out or in, `Ctrl+F`
opens the find bar below the editor (`Ctrl+H`: replace; Enter = next, Shift+Enter = previous, "All" replaces all, Escape closes it).
If the open script file is changed outside of the program (other editor, git), an unchanged editor reloads it; with unsaved
changes in the editor you choose "Reload" or "Keep" (the next save overwrites the file).

**Dry run** (button next to Run): lists every step with its number, planned start time and the commands exactly as they would be
sent, without sending anything. Commands with an unknown function or wrong arguments are marked with `^` (the first 10000 steps).

Every command and its answer is written to `<output folder>/<script>_<date>_<time>.csv`
(columns `time_s, step, command, state, answer, value, unit, elements` and `value_2, value_3, ...` if needed; `value` is the
first number of the answer, e.g. the current; `PRINT` texts are rows with the command `PRINT`), the output of the run to
`<script>_<date>_<time>.log`. Functions with known data elements (`result_elements` of the connection class) fill `unit`,
`elements` and one column per element, e.g. `ELECTROMETER:readAverage(10)`: `value` = mean, `value_2` = std, `value_3` = n,
`unit` = A, `elements` = `mean [A], std [A], n` (an overflow gives `nan`). Known so far: electrometer (`readAverage`,
`readCurrent`, `getLastData`, ...), pressure (`getPressure`, `getPressureAll`) and PSU/EBIS (`measureVoltage`, `measureCurrent`, ...).
The output folder is selected in the Scripts tab (default `Scripts/results`, remembered), the button next to it opens the folder in the file explorer.
Example: `Scripts/PSU ramp electrometer.lsd` (symmetric ramp of two PSU channels, electrometer read after every step).

## Measurements with CoboldPC
**The tab `Measure` is disabled for now** (commented out in `Windows/Main.py`, also the CommandServer device `COBOLD`).

The tab `Measure` controls CoboldPC (RoentDek) with `CoboldPCCMD.exe`, which sends commands to the command line of the running CoboldPC:
1. Start CoboldPC (button `Start CoboldPC` - CoboldPC executes its `Startup.ccf`, which may already start an acquisition)
2. Select the measurement folder, enter name, duration (0 = until stopped) and comment
3. `Start measurement` sends `new hardware,<file>.lmf,ANALYSIS` and `start`; after the duration `stop` is sent

Folder and file names are built from patterns (Settings > Preferences > CoboldPC), default
`<folder>/{date}_{name}/{name}_{datetime}_{counter:03d}.lmf`, existing files are never overwritten.
Next to every list mode file a `.json` file with name, comment, start/stop time and the settings of all devices (PSU, EBIS,
pressures, laser, power meter) at start and stop is written. Start and stop are logged as events.
Scripts can use the device `COBOLD` of the CommandServer (e.g. `COBOLD:startMeasurement('D:/data/test.lmf')`, `COBOLD:stopMeasurement()`).

## Delay stage
Laser delay with a stepper motor (Arduino with a TMC2209 driver board, before an A4988) and a lead screw, panel `Delay Stage` in the Control tab, device `DELAY` in scripts
(e.g. `DELAY:moveTime(20)`, `DELAY:moveToTime(-5)`, `DELAY:getTime()`, all in ps).
- **Firmware**: `Firmware/IR_delay_stage_TMC2209/IR_delay_stage_TMC2209.ino` (needs the library `TMCStepper` by teemuatlut), the old board
  `Firmware/IR_delay_stage_A4988/IR_delay_stage_A4988.ino`. Both have the same commands and answers. The TMC2209 is configured over its UART (step size,
  motor current `RUN_CURRENT_MA`, StealthChop), the wiring is at the top of the sketch; a move is refused with `ERR driver_not_responding` if the driver
  does not answer (e.g. motor supply off), `STATUS DRIVER` shows it. On the PC of the Arduino IDE, `Documents/Arduino/<sketch>` is a directory junction to
  the folder (`New-Item -ItemType Junction -Path <sketchbook>\IR_delay_stage_TMC2209 -Target <project>\Firmware\IR_delay_stage_TMC2209`).
- **Driver board**: `StepperDriver` in `Connection/AdjustableDelayStage.py` describes a board (name, microstepping modes, position unit of its firmware). `TMC2209` is the default of
  `AdjustableDelayStage`, there is no selection in the GUI (`DelayStageVBoxLayout.driver`, `A4988` for the old board). The step size only offers the modes of the board, `setMode` refuses other ones.
- **Delay**: one rotation is 200 full steps and moves the slide by 1.5 mm (`delay_stage_lead`), the laser path changes by twice that
  (`delay_stage_path_factor`): 3 mm = 10.007 ps per rotation (speed of light in vacuum), 3.13 fs per 1/16 step, 50 fs per full step.
  The direction, lead, path factor and length of the stage are in the preferences (`Delay stage`).
- **Calibration**: `Settings > Delay stage calibration...` moves by a known number of steps (150 mm = 100 rotations by default, measurable with the
  18 cm calliper). The measured distance gives the lead, which is used immediately. Delays logged before keep the old lead.
- **Limit switches**: normally closed to GND. A disconnected wire counts as activated, so it cannot be distinguished from an activated switch. The panel shows them while the motor is on.
- **Database**: table `DelayStage` with the delay in ps. Databases from before can still have an unused column `Position` (`Tables.legacy_columns`).
- **Zero time**: only the Arduino knows the position. It is lost if the Arduino restarts (power, USB), the panel then shows that the zero time is missing.
  The port is opened without DTR, so connecting should not restart it.
- **Disconnecting or closing the GUI** stops the motor and switches it off. Connecting never switches it on.

## Changelog
All changes are listed in [CHANGELOG.md](CHANGELOG.md), which is created from the commit messages by starting `Utility/Changelog.py`.
Commit messages start with the version (e.g. `v0.1.151 Short title`) followed by a few short lines.
The version itself is set in `GlobalConf.version`.

## Icons
Icons: [Lucide](https://lucide.dev) (ISC License, Copyright (c) Lucide Contributors 2022, portions Copyright (c) Cole Bemis 2013-2022
as part of Feather (MIT)), see `icons/LICENSE-Lucide.txt`. Logo and splash screens are our own.
Icons are loaded with `Utility.Icons.getIcon('<file>')` (relative to the project folder): in a dark theme (e.g. dark mode of
Windows, checked at startup) the black of the monochrome icons is replaced by the text color, colored icons stay as they are.

## Manual
You are a big boy 🐶, there is no manual needed, you can figure it out yourself.
Maybe get some popcorn while figuring it out 🍿

## Database
All values are logged once per second into a [DuckDB](https://duckdb.org/) file (`DB/Laserlab.duckdb`).
- **Data tables** (`PSU`, `Laser`, `PowerMeter`, `EBIS`, ...): one row per second, one column per value. The column names are
  *stable ids* - never rename them, otherwise the old data does not match anymore.
- **`PressureReadings`**: the pressures of all gauges in one table, shown as "Pressure" in the History tab. One row per reading with `Time`, `Gauge` and `Pressure`, so
  there is no fixed number of gauges and a new gauge or a new kind of connection needs no change of the table. `Gauge` is a stable id that says where the gauge is
  connected (`ADC 1`, `RS485 3`), it is not the name. A reading without a pressure is stored as NULL (a gap in the History).
- **`Labels`**: the human readable name (and unit) of every column, with the time from which it is valid. If something is renamed in the
  GUI (e.g. a pressure gauge with its Rename button - only the name, not the database column), a new label row is
  written. The History tab always shows the current name and lists the previous names in the tooltip.
  Pressure gauges: every name is its own entry in the History tab and only shows the readings of the time when a gauge had this name (e.g. the same
  gauge first on "PITBUL", later on "ThoriumClock", or a chamber that moved from the ADC to the RS485 bus). With `Database > Pressure gauge names...` the
  readings can be assigned to other names or get no name (empty label, e.g. tests). This only changes `Labels`, never the readings.
- **`Events`**: things that happen once (interlock trips, lost connections, ...) with source, type, message and a value.

The first label of a column is stored as valid from the beginning (time 0), so it also describes all data logged before.

**Old pressure tables:** `Pressure` (columns `PITBUL`, `LSD`, `ESD`, `Prevac`) and `PressureRS485` (`Gauge01` ... `Gauge16`) of older versions are copied once to `PressureReadings` at
the first start, with their names: `PITBUL` to `Prevac` become `ADC 1` to `ADC 4`, `GaugeNN` becomes `RS485 N`. A pressure of 0 meant "no reading" and becomes NULL. Before that, a checked copy of the
database file is stored in `DB/backup/before_pressure_migration_<date>_<time>`. The copy is one transaction that is compared with a hash of every value, if anything is wrong nothing is
changed, a message is shown and it is tried again at the next start. `DatabaseInfo` stores that it is done. The old tables stay unchanged and are not used anymore.
`Database > Delete old pressure tables...` (only shown while they exist) compares every reading of the old tables with `PressureReadings` (time, gauge, pressure, duplicates counted; about a
minute in the background, logging continues) and deletes them only if all readings are found; the delete checks again in the same transaction, so nothing is deleted if a single reading is
missing. The names (labels) are kept, the delete is stored in `DatabaseInfo` and as event. The file does not get smaller by this (DuckDB reuses the space for new data): create a backup
(a compact copy) and restore it to make it smaller.

New tables are created automatically at startup, existing tables are never changed automatically.
Adding a new column to an existing table needs `DB.addNewColumns()` (make a copy of the database file first and close the GUI,
DuckDB allows only one process to open the file).

The size of the database is shown in the menu `Database`.

### Backups
`Database > Backups...` creates a backup in `DB/backup` while the program keeps logging, optionally as zip file (about a third smaller, takes several times longer).
Every backup is read completely and compared to the database before it appears in the list (DuckDB checks the checksums of all blocks).
`Restore...` replaces the database by the selected backup without a restart. The database in use is not deleted: it is moved to
`DB/backup/before_restore_<date>_<time>_<name>` and listed as well, so a restore can be undone. Delete old backups by hand with `Open folder`.
Do not copy the database file by hand while the program is running, such a copy can be damaged.

## Coding style and TODOs
The rules for the code are in [CODING_STYLE.md](CODING_STYLE.md), open items in [TODO.md](TODO.md).
