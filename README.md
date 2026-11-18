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
duckdb      1.3.2 (< 2, see requirements.txt)
```
`pip install -r requirements.txt` installs all of them.
**Close Ion Commander before updating packages**: Windows cannot replace files of packages that are loaded by a running
program, pip then leaves half-installed packages behind (e.g. `No module named 'matplotlib.backends.registry'`).
Repair: delete the broken package folder and the `~...` folders in `venv/Lib/site-packages` and install the package again.
At every start `main.py` checks the packages of `requirements.txt` (`Utility/Requirements.py`, test: `python -m Utility.Requirements`):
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
After adding or changing functions of a connection class, update the function reference with `python -m Utility.CommandServerDoc`.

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
PRINT current $i A
PSU:voltageSet(1,$i*1E12)                      # usable in commands (with math), PRINT and WAIT_UNTIL (e.g. "< $i*2")
```
`WAIT_UNTIL` compares the first number of the answer (`<`, `<=`, `>`, `>=`, `==`, `!=`, True/False = 1/0) every `EVERY`
seconds (default: `TIME`); every reading is a row in the results. An error answer (device not connected) counts as "not yet".
Without `TIMEOUT` it waits until Stop. The steps after it are planned from the end of the wait (no burst of steps).
A `VAR <name> = <call>` whose device answers with an error stops the script; such variables cannot be loop values, ranges or
`WAIT` times (those are needed before the script starts). A stopped script has a row `STOPPED` with the reason in the results.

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
Laser delay with a stepper motor (Arduino with an A4988 driver board) and a lead screw, panel `Delay Stage` in the Control tab, device `DELAY` in scripts
(e.g. `DELAY:moveTime(20)`, `DELAY:moveToTime(-5)`, `DELAY:getTime()`, all in ps).
- **Firmware**: `Firmware/IR_delay_stage_A4988/IR_delay_stage_A4988.ino`. On the PC of the Arduino IDE, `Documents/Arduino/IR_delay_stage_A4988` is a directory
  junction to this folder (`New-Item -ItemType Junction -Path <sketchbook>\IR_delay_stage_A4988 -Target <project>\Firmware\IR_delay_stage_A4988`).
- **Driver board**: `StepperDriver` in `Connection/AdjustableDelayStage.py` describes a board (name, microstepping modes, position unit of its firmware). `A4988` is the default of
  `AdjustableDelayStage`, there is no selection in the GUI (`DelayStageVBoxLayout.driver`). The step size only offers the modes of the board, `setMode` refuses other ones.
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
All changes are listed in [CHANGELOG.md](CHANGELOG.md), which is created from the commit messages with
```bash
>> python -m Utility.Changelog
```
Commit messages should start with the version (e.g. `v0.1.64 Short description`) followed by a detailed description.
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

## TODOs
- [x] Make LogNorm stuff working
- [x] Better fitting routine and better starting parameters
- [x] Make the current Data-Analysis application as a subtab
- [x] Build a control subtab (Pressure, Voltage, Laser)
- [x] Logg everything in the control-tab
- [ ] Build a measure subtab (for TAC, `# TODO` in `Windows/Main.py`)
- [x] Build a measure subtab (for TDC) - tab `Measure` with CoboldPC
- [ ] Test the CoboldPC interface and make it functional with CCF-files
- [ ] Build a measure subtab (for NDIGO - if NDIGO is built, `# TODO` in `Windows/Main.py`)
- [x] Build a laser subtab
- [x] Make better logo and splash screen
- [x] Start TDC software automatic with a button press and safe it automatically (CoboldPC: start, timed measurement, naming format)
- [ ] Enable the `Measure` tab again (CoboldPC, currently commented out in `Windows/Main.py`)
- [ ] CoboldPC: test with the real TDC (only tested with a simulated CoboldPC) and check the return value of `CoboldPCCMD -DAqState`
- [ ] Remove simulated CoboldPC shit
- [ ] CoboldPC: save the Cobold document (.dcf) after a measurement (command not documented for the command line, configurable in the preferences)
- [x] No focus on any button (especially not the "connect"/"disconnect" button on popped out panels)

### Safety (EBIS interlock)
- [x] Make the pressure interlock fail-safe: if the pressure gauge is disconnected or not updating (pressure is reset to `0`), lower the heating current instead of silently passing (`Utility/Interlock.py`, tested with `python -m Utility.Interlock`)
- [x] Add a watchdog for stale readings (timestamp of last successful read per device), shown in the GUI; lower the heating current if there is no valid reading for too long ("No reading timeout")
- [x] Show interlock state (armed / tripped soft / tripped hard / tripped no reading) and log every trip to the database (`Events` table)
- [x] Persist interlock limits in `QSettings` and keep them in one unit (mbar, `ScientificDoubleSpinBox`)
- [x] Latch trips until "Re-arm" is pressed, refuse higher heating currents while tripped and also catch current changes from scripts (measured current is checked)
- [x] Show the age of the last reading for Laser and Power Meter as well (PSU, EBIS, Pressure, Electrometer and Camera done)
- [x] EBIS: allowed potential differences between Cathode, DT1-3 and Repeller (table at the bottom of the EBIS panel, was in the preferences; stored immediately, invalid cells are not stored; can be switched off); a voltage that exceeds a difference asks to set anyway, abort or edit the limits (small dialog with the same table)
- [x] EBIS: tooltips of the interlock limits explain the soft limit (median over the soft duration = above the limit for more than half of the time, spikes are ignored, example) and the difference to the hard limit
- [x] Ramp the heating current up slowly instead of jumping (cathode lifetime) - "Ramp [A/min]"; lowering/switching off and the interlock are immediate

### Hardware / Devices
- [x] Integrate the Adjustable Delay Stage (`Threaded` wrapper, `DeviceWrapper`, GUI panel, CommandServer entry, DB logging, position in mm/ps instead of steps)
- [x] Delay stage: firmware in the project (`Firmware/`), limit switches normally closed, panel with delay in ps, zero time, fixed moves, move by, go to, speed, acceleration, step size
- [x] Delay stage firmware: no ramp at the start of a move, braking too early in coarse step sizes, endless move around a target between two steps (`MOVE ZERO` after changing the step size), crash on `MOVE` without argument, `SPEED 0`, `STATUS ZEROED`
- [ ] Delay stage: test with the real stage (only tested with a simulated firmware): limit switches, restart of the Arduino when connecting, direction (`delay_stage_invert`), highest step rate of the Arduino
- [ ] Delay stage: measure the lead with `Settings > Delay stage calibration...` (1.5 mm per rotation is the nominal value)
- [x] Delay stage: driver board in the code (`StepperDriver`, `A4988` by default), only its microstepping modes can be selected
- [ ] Delay stage: second driver board (own firmware in `Firmware/`, `StepperDriver` with its modes, new modes in `MicrostepMode`)
- [ ] Delay stage: reference run to a limit switch, so the position is not lost if the Arduino restarts (and the usable range is known)
- [ ] Delay stage: scripts wait until a move is finished (`WAIT` needs the duration of the move), delay scans with the results in the CSV
- [x] Implement Keithley PicoAmp meter in the Monitor tab (panel "Electrometer", DB table `Electrometer`, CommandServer `ELECTROMETER`)
- [x] Keithley PicoAmp meter: set instrument back to local mode on close (`KeithleyPAmeter.py`)
- [x] Keithley PicoAmp meter: check return values of `setCurrentRange`/`getLastData` (`KeithleyPAmeter.py`, rewritten after the manual, test: `python -m Connection.KeithleyPAmeter`, port `TEST_COMPORT` and `BAUDRATE` (9600) in the source code)
- [x] Keithley 6514: run the device test routine with the real instrument (COM6, 9600 baud; READ? needs arm count 1, ^C recovers a blocked instrument, front panel defaults on close)
- [ ] Keithley 6514: measure with a real current source (only the open input, ~1E-13 A, was measured) and check the zero correct procedure
- [x] Keithley 6514: data elements/units in the CSV of the scripts: new columns `unit`, `elements` and `value_2, value_3, ...` (only as many as the functions of the script need), filled from `result_elements` of the connection class (electrometer: readAverage = mean/std/n, readCurrent, getLastData, ...; also pressure and PSU/EBIS measure functions), nan of an overflow is kept
- [ ] Results CSV: data elements (`result_elements`) for the other devices as well (laser, power meter, camera beam, delay stage)
- [x] Implement camera in the Monitor tab (FLIR/Teledyne via PySpin or harvesters, beam statistics, CommandServer `CAMERA`)
- [x] Camera: test with the real camera (Blackfly S via harvesters; live view lagged: old buffered images, slow beam statistics, 0.1 s worker polling)
- [x] Camera: virtual camera removed, auto levels off by default (the color scale covers the range of the camera)
- [x] Camera: log the beam (centroid/crosshair, FWHM, maximum, saturation) to the database table `Camera` with the switch "Log beam" (off at start, only new images, History tab)
- [ ] Camera: ROI selection (smaller images = higher frame rate), exposure/gain limits from the camera
- [x] Camera: beam of every image into a CSV file (`Images/beam`), switch "Beam file" in the panel and `CAMERA:startBeamLog(name, folder)` / `stopBeamLog()` / `getBeamLog()` for scripts; the panel runs the live image while the log is active (and stops it again if it started it); in `Scripts/example.lsd`
- [x] Camera: beam log of every n-th image (`every`, spin box "Beam file: every" in the panel, remembered) and option to also save the raw images (NPY per logged row in a folder next to the CSV, switch "Raw images"); new CSV columns `frame` (number of the image since the start) and `image`; getBeamLog also has seen/every/image_folder
- [ ] Camera: beam log with a time interval instead of every n-th image (e.g. one row per second, independent of the frame rate) and a disk space check before raw images are saved
- [x] Camera: `CAMERA:captureImage(name, fresh, folder)` for scripts: one image saved as PNG/NPY, answer with centroid, FWHM, maximum, saturation and file, shown in the panel; in `Scripts/example.lsd`
- [ ] Camera: `CAMERA:captureImage` with averaging of several images and an optional ROI, files of a script run in its results folder by default
- [ ] Camera: warning/event if the beam moves more than a set number of pixels away from a reference position (pointing drift)
- [ ] Camera: compute the beam statistics in the worker thread and optionally on a downsampled image
- [x] Camera: hide the messages "GenTL producer does not implement DS..." of the Spinnaker producer at startup (logged at debug level)
- [ ] Camera: show the producer version in the tooltip of the connection row (the backend is there since v0.1.114)
- [x] Camera: GUI lagged for hours when the camera stopped sending images (genicam keeps the GIL while it waits for an image, 2 s timeouts in a row): waiting in 1 ms steps with sleeps, timeout scales with the exposure, automatic restart/reconnect
- [x] Camera: live state visible at a glance: live button with green play / red stop icon (badge on the image and red frame removed again: too much), single image button disabled while live, icons for single image and save
- [x] Camera: find the cause of the stalls (seen 2026-10-28 12:00, 10-29 19:49 for 13 h, 11-05 07:51): check USB selective suspend / power saving of the USB controller and the Windows power plan, the camera temperature and the Spinnaker driver version
- [x] Camera: soak test outside of the GUI (`python -m Utility.CameraSoak`, window with running time, frames, fps, stalls and recoveries; same CameraConnection and 30 ms interval as the live image; stall recovery restart -> reconnect -> reconnect after a pause -> retries every 30 s; files in `Log/camera_soak`: events.jsonl, stats.csv every minute with temperature/supply/stream counters, status.json heartbeat, tracebacks if a call or the window hangs). Started 2026-11-06 09:34
- [x] Camera: soak results: with 3 buffers (harvesters default) and 98 fps 2 stalls in 6.7 h (87 s and 4 h 21 min; camera still answers, stream counters frozen, all buffers queued, restart of the acquisition recovered within 6 s); with 10 buffers and a 35 fps limit 0 stalls in 24 h (2.77 million images, none lost, 54 instead of 153 MB/s on the USB) -> both are the defaults of `CameraConnection` since v0.1.140; the exposure time can still be set up to 30 s (the frame rate limit is lifted while it is set)
- [x] Camera: soak run 4 with the new defaults: 6 d 21 h (2026-11-10 11:19 to 11-17 08:50), 19.2 million images, 0 stalls, none lost
- [ ] Camera: check the GUI with live image for a few days (v0.1.140 running since 2026-11-17): automatic restarts/stalls in the log?
- [ ] Camera: find out which of the two changes fixed the stalls (soak with only 10 buffers / only the 35 fps limit), only if there is a reason to change them
- [ ] Camera: frame rate limit and number of buffers in the preferences (now class attributes of `CameraConnection`); a frame rate limit that follows the live image interval
- [ ] Camera: the soak stats showed a huge `incomplete` counter (2.8e12) in the first minute of run 4 (uninitialized counter of the producer?): ignore such values in the soak window
- [ ] Camera: the PySpin path sets Mono16, harvesters leaves Mono8 (the GUI shows 8 bit with the harvesters backend), make it the same
- [x] Threaded connections: TLPMx (ctypes `cdll`) and LucidControl (pyserial, waits with `WaitForSingleObject` via ctypes `WinDLL`) release the GIL in blocking calls (tested: the GUI timer keeps running during a 1.5 s blocking call in a worker); GUI watchdog (`Utility/GuiWatchdog.py`) logs a blocked GUI thread (> 0.5 s, preferences "General", 0 = off) with the place in the code, or says that a library kept the GIL; summary at the end
- [ ] GUI watchdog: check the log of the lab PC for blocks and move the blocking calls it finds into the worker threads
- [x] EBIS: use a `DeviceWrapper` like the PSU so it can be controlled via CommandServer/Scripts
- [x] Add EBIS to the CommandServer (device name `EBIS`, the pressure interlock still limits the heating current)
- [ ] EBIS via CommandServer: map logical channels (Cathode, DT1, ...) to the physical MICC channels, like the GUI does
- [x] Automatic reconnect on lost connection and remember/auto-connect last used ports on startup (all devices, also the power meter)
- [x] Detect hanging devices (no answer for a long time, but no exception) and reconnect them: a call that runs longer than 60 s (preferences "General", 0 = off; connections can expect longer calls with `_hangTime`, e.g. electrometer readAverage, camera images) abandons the worker, closes the port in the background, logs the event `device_hanging` and reconnects like a lost connection; `ThreadedConnection.close()` waits at most 5 s (it waited forever for a hanging call and froze the GUI); late results of abandoned workers are ignored
- [ ] Hanging devices: the event source is the connection class (`ISEG` for PSU and EBIS), pass the panel name to the threaded connection
- [x] Monaco: cleaner return types for faults/IP/help (lists of codes/texts, `parseIP`, `MonacoCommand`, `MonacoSettings`, `MonacoReprate`)
- [x] Monaco: answers are read until the `Monaco> ` prompt (long answers like `?HELP`, `?TIMEZONES`, `?NEW`, `?DATA` came in several packets and failed)
- [x] Monaco: parse `?DATA` (datalogger) output (`dataGet('F', days=10)` -> list of `MonacoDatalogEntry(time, text, value)`, format of the manual)
- [x] Monaco: verify the parsing of `?NEW`, `?SESSIONS`, `?TIMEZONES` and `?DAF` with the real laser (read-only test); fault/warning history (`?FH`, `?WH`) and the fault table (`?FAULTS`) were always empty before, `?LOCKOUT` is a text
- [x] Monaco: `python -m Connection.Monaco` reads the status of the laser (only queries, no laser/shutter/pulsing changes)
- [x] Monaco: fault/warning history and connections in the Laser panel: button "History..." (Faults group) opens a dialog with the fault history (`?FH`), warning history (`?WH`) and connections (`?SESSIONS`), only queries; the panel shows the connections every 10 updates with a red LED and the event `foreign_control` if another connection (e.g. a stale USB session) has the control
- [ ] Monaco: show the datalogger (e.g. chiller temperature, faults of the last days) in the Laser panel or the History tab
- [x] ISEG: MICC user calibration commands (programmers guide table 20) in `Connection/ISEG.py`: systemUserVoltage/CurrentNominal/Limit Get/Set, EPU, CalibrationActive, Serial, Identification, CalibrationWrite/Load; Set/Write/Load are refused before sending if the MICC is not in configuration mode; not used by the GUI (only CommandServer/scripts)
- [x] Include the device name in error messages of `ThreadedConnection.handleError`
- [x] Startup check of the packages (`Utility/Requirements.py`, from `requirements.txt`): a missing or broken package stops with a message box and the pip command instead of a traceback, wrong versions and missing optional packages (harvesters) are logged as warnings (test: `python -m Utility.Requirements`)
- [x] Add the optional camera packages (harvesters, PySpin) and the Thorlabs/Spinnaker drivers to the installation notes in the README
- [ ] README: a short overview of all tabs and panels (one paragraph each) with a screenshot
- [x] Get limits, units and decimals of PSU/EBIS spinboxes right, and move the input ranges to `DefaultParams` (editable in the preferences)
- [x] PSU/EBIS: limit the voltage/current fields to the nominal values reported by the ISEG (`:READ:VOLT:NOM?`, `:READ:CURR:NOM?`) after connecting (smaller one of nominal value and preference)
- [x] Power Meter: searching (~6 s), connecting (~1.3 s) and disconnecting (~2 s) in the background (the GUI hung, the search ran on every connect/disconnect)
- [x] Power Meter: presets IR, Green (518 nm) and UV below each other in the column "Preset"
- [x] Monitor tab: connection rows like the Control tab (one line: Connection, LED, device, connect, refresh, reading age; status text only for "Connecting..."/"No driver", camera backend as tooltip unless none is installed)
- [ ] Laser and Oscilloscope rows: same `ConnectionStatusLabel` (show the IDN as tooltip instead of text) if a uniform look is wanted there as well
- [x] Power Meter: missing Thorlabs driver (`TLPMX_64.dll`) explained once in the log (what it means: no search/connect in this panel, all other devices work, how to install), panel shows "No driver" with the explanation as tooltip, no error per search/connect attempt, refresh tries again
- [x] Connect PSU, EBIS and Electrometer in the background (was only done for the power meter): `Utility/BackgroundConnect.py` (mixin), button disabled while connecting, results/events/reconnects like the power meter, closing the program waits for a connection that is being opened and closes it
- [ ] Connect the pressure gauges (LucidControl, RS485), the delay stage, the camera and the laser in the background as well (same mixin)
- [x] Laser: unit of the chiller pressure: the Monaco operator's manual (1297688) gives no unit for `?CHP`; 20 with limits 3/35 rules out bar (Termotek/SMC coolant pumps give a few bar), psi fits (1.4 bar) -> shown in psi with bar in the tooltip; no set point exists: green in the middle, red at the limits of the laser (`?CHPL`/`?CHPH`)
- [ ] Laser: confirm the chiller pressure unit with Coherent support or the display of the chiller (psi assumed)
- [ ] Laser: verify the RF level / output frequency calculation
- [ ] Laser: also log `mrr`, `rrd` and `sb` (commented out in `Laser.log`, bare `# TODO` there; `state_rrd_setting` is never set)
- [x] Laser: catch more socket errors on connect (`TELNET_ERRORS`)
- [x] Laser: log faults and warnings as events (`fault`/`warning` with code and description, `fault_cleared`/`warning_cleared`, `faults_acknowledged`; faults present at connect are logged before the automatic FACK), faults are red lines in the History
- [x] Monaco: `rrSet` docstring says Hz (the divisor is MRR [kHz] * 1000 / rate, `?RR` is in Hz as well)
- [x] Laser: changes of the system state (`system_state`, e.g. "Standby -> Starting"), shutter (`shutter_opened`/`shutter_closed`), pulsing (`pulsing_on`/`pulsing_off`) and key switch (`key_on`/`key_off`) are logged as events, by the user, scripts or at the laser itself (the first reading after connecting is only remembered)
- [x] Power meter: handle values outside of the valid range (shown as "Out of range", logged as NULL)
- [x] Pressure: show 5 significant digits
- [x] Pressure: small buttons to move the gauges up and down in the panel, the order is stored and can mix ADC and RS485 gauges
- [ ] Pressure: also use the order of the panel in the gauge list of the EBIS interlock
- [x] Pressure: small graph of the last minute in every gauge box (fixed time axis, logarithmic, no labels, min/max in the tooltip, prefilled from the database at start), size of the box and font unchanged
- [x] Pressure: move up/down buttons in the line of the pressure (the graph below gets the free width; minimum box width +21 px, height unchanged)
- [x] Scripts: the Scripts tab overwrote `Scripts/example.lsd` with its old copy when the GUI was closed (saved also unchanged scripts): only edited scripts are saved now
- [x] Preferences: IP addresses (laser) with 4 fields like the IP dialog of the laser instead of a text field
- [x] Scripts: a script file changed outside of the GUI while it is open (checked every second): an unchanged editor reloads it (status bar), with unsaved changes the user chooses Reload/Keep (asked once per change, only touched files are ignored)
- [x] Script editor: a tab (indentation) is as wide as two spaces (was the Qt default of 80 px)
- [x] Script editor: Tab/Shift+Tab indent/unindent all selected lines (one undo step, empty lines stay empty), Ctrl+/ comments/uncomments them, find/replace bar (Ctrl+F/Ctrl+H, wraps around, number of matches, match case, replace all)
- [x] Pressure: click on the small graph opens the History tab with only this gauge, the last hour and log-y; line orange while the pressure rises (trend of the shown minute > 10 %/min, both in the preferences, group "Pressure"), trend in the tooltip
- [x] ARIS (D.I.S residual gas analyzer): direct UDP connection without dis.exe (`Connection/ARIS.py`, protocol from the sources embedded in dis.exe 2.6.16: GET_PARA/GET_SPECTRUM/START/STOP/CLEAR/INIT/SHUTDOWN/CHANGE_EMISSION, big-endian, port 12888), init values from the manufacturer's config and pressure range (identical to what dis.exe sent), single/continuous measurement, pressure from the count rate, mass axis, partial pressures; test window `python -m Utility.ARISTest` (read only, `--control` for commands, Init/Shutdown ask first); offline self test `python -m Connection.ARIS`
- [x] ARIS: tested with the real device (2026-11-18): replies come from 192.168.15.7:12888 to the PC's port 12888, read only values and spectrum, 10 s single measurement (Clear/Start/Stop) on the initialized device in Medium pressure: ~600 counts/s, 9E-8 mbar, peaks at 28/18/17/16/44 u
- [ ] ARIS: Init/Shutdown with the real device (only with the user's OK and the vacuum below 1E-4 mbar), range change while online (CHANGE_EMISSION)
- [ ] ARIS: does the device also answer to another local port than 12888 (then dis.exe and this program could at least read at the same time)?
- [x] ARIS: one-to-one port of the dis.exe server (session/model/device/udpClient/config validation): saved files identical in format to dis.exe (same keys and order, JavaScript number formatting, `<prefix><UTC time>.json`, same file overwritten until the next start, autosave saves the state before the stop), all modes of dis.exe (raw/single/continuous/temporal), limits (limitMessage InRange/UnderRange/OverRange), server messages; checked against 119 files saved by dis.exe (JSON writer byte-identical, config, state keys, mass axis, relative spectra, pressures); the test window builds the parameters from the config like the web page (user levels, modes, editable inputs) and shows its charts
- [ ] ARIS: test the ported model with the real device (single measurement + save, compare with a dis.exe file of the same conditions), temporal mode and spectrum history (`saveHistory`, the time zone name in the csv is not verified yet) with the real device
- [ ] ARIS: gas correction: dis.exe 2.6.16 does not use it (only the type `IGasCorrectionMap` {massId: a, b, c, d} exists, neither the server nor the web frontend reads `gasCorrection`; dis.exe only loads the pressure maps), the `gas_correction_*.csv` files are not delivered; ask D.I.S for the files and the formula if gas specific pressures are needed
- [ ] ARIS: the 4th firmware byte changes between replies (113, 102): find out what it is (build/counter?)
- [ ] ARIS: pressure only while counting (the count rate comes from totalValids, which does not change while idle): a continuous background measurement for a pressure reading in the GUI
- [ ] ARIS: if worth it: device in the GUI (threaded connection, panel with state/monitors/buttons, spectrum tab), total and partial pressures in the database/History, CommandServer/script commands (`ARIS:start()` ...), shutdown by the EBIS/pressure interlock when a gauge is above 1E-4 mbar
- [ ] ARIS: unit of the Pirani reading (`piraniPressure`, raw value 440 at UHV)

### Scripts / CommandServer
- [x] Documentation of the CommandServer for other programs (`COMMANDSERVER.md`: protocol, states, examples, generated reference of all functions) and a client `Socket/CommandClient.py`
- [x] CommandServer: an answer for a client that is already gone (timeout, aborted script) terminated the GUI, now it is logged
- [x] CommandServer: connections of clients are logged as events (`client_connected`/`client_disconnected` with duration and number of commands, not the Scripts tab)
- [ ] CommandServer: show the connected clients (address, since, commands) in a dialog/tooltip of the status bar
- [ ] CommandServer: optionally log every command of external clients (not only the connection) into a file, for tracing what another program did
- [ ] CommandServer: answer with an error if the device loses its connection during a command (now the command is never answered, clients need a timeout)
- [ ] CommandServer: allowlist/read-only mode for remote clients and a password if the host is not `localhost`
- [ ] CommandServer: a `list` command that returns the devices and their functions (so clients can discover them without the documentation)
- [x] Example script with all features (`Scripts/example.lsd`), only reads values
- [x] Scripts tab: button to open the output folder
- [ ] Add message framing to the socket protocol (e.g. newline-terminated), so multiple commands sent quickly are not merged into one `recv`
- [ ] Add a timeout for answers in the ScriptServer, so a non-answering device does not block the script forever
- [x] Ranges for scans in scripts (`start:stop:step`) and results of every command saved as CSV
- [x] Basic math with the placeholder in scripts (`-%`, `%+5`, `%*10`, `abs(%)`, ...)
- [x] Several placeholders per line (`%1`, `%2` = values of the enclosing loops for 2D scans) and named variables (`VAR`, `$name`)
- [x] `WAIT <seconds>` and `PRINT <text>` in scripts, selectable output folder (results CSV and log)
- [x] Script loops: an indented block only belongs to the line directly above it (before, all lines of the same level got the block)
- [x] `WAIT %` (wait times as loop values) and a total duration estimate before starting a script
- [x] Conditions in scripts: `WAIT_UNTIL PRESSURE:getPressure(0) < 1E-8 TIMEOUT 3600 EVERY 10 [CONTINUE]` reads the device again and again until the condition is true (every reading in the results, timeout stops the script or continues), variables from device answers `VAR i = ELECTROMETER:readAverage(10)` (read when the script runs, usable in commands with math, PRINT and WAIT_UNTIL); editor highlighting/checks/tooltips, dry run, example section 9/10
- [ ] Scripts: `IF <condition>` blocks (e.g. skip a step if a value is out of range) and `BREAK` out of a loop when a condition is true
- [ ] Scripts: `VAR <name> = <call>` with a fallback value (e.g. `DEFAULT 0`) instead of stopping if the device answers with an error
- [x] Syntax check of scripts while editing (steps, planned duration or the first error with its line number)
- [x] Highlight the faulty line in the script editor (red wavy underline, error as tooltip; line numbers are right also with empty lines at the beginning)
- [x] Script editor: syntax highlighting (comments grey, statements, devices, functions, numbers, strings, placeholders) for the light and the dark theme
- [x] Script editor: autocomplete of statements, devices and their functions (from the connection classes), documentation next to the list, signature while typing the arguments, tooltip when hovering
- [x] Script check: unknown devices/functions are underlined and listed in the info label (found `LASER:rfSet` in `example.lsd`/README, correct is `LASER:rlSet`)
- [x] Script check: compare the number of arguments with the signature of the function (e.g. `PSU:voltageSet(5)` misses the voltage, also unknown keywords and missing brackets)
- [ ] Script check: also check the types/ranges of constant arguments (e.g. channel numbers of the PSU, voltage limits of the panels)
- [x] Script editor: channel names of PSU/EBIS while typing a channel argument (list "0  MCP Front/Back", ...; EBIS with the MICC channel numbers of scripts incl. 10 = cathode heating); the channel names of PSU and EBIS can be changed in the panels (double-click on the name, empty = default, stored in the settings, also in the EBIS potential difference table)
- [ ] Channel names: show them in the History tab (column names of the PSU/EBIS tables are fixed) and in the PSU ramp
- [x] Dry-run of a script that lists all steps without sending them (button "Dry run", with planned start times and the check of every command)
- [x] Progress bar with the time until the next step and the remaining time
- [ ] Script steps that take longer than the interval: warn and show the real remaining time (the plan assumes commands take no time)
- [x] Allow multiple commands at each timestep (`A;B`)
- [x] Write a short documentation of the script language (README section "Scripts")
- [ ] Documentation of the CommandServer protocol with a small python client example
- [ ] Optional access control for the CommandServer (it currently accepts every local client and can switch high voltages)
- [ ] Restart button for the CommandServer if it could not be started (e.g. port in use)

### Measurement / Analysis
- [ ] Combine Scripts + Delay Stage + TDC into automated pump-probe scans (move stage, acquire, save with metadata)
- [x] Save measurement metadata (laser, PSU/EBIS voltages, pressure) automatically next to measured files (JSON next to the .lmf)
- [x] Improve LogNorm fitting and finish `FitLogNormRange` (shifted log-normal, several start values, copy button)
- [x] Better limiting of fit parameters (`Fitting.py`: `estimateGauss`, `gaussBounds`, adaptive window for Gauss (center))
- [ ] LogNorm/Gauss fits with constant background (offset) as additional parameter
- [x] Check for sane numbers (no `inf`/`nan`) in `Functions.py` (`isSaneNumber`, `saneOrDefault`)
- [ ] LMF reader: read more header parameters if needed (`# TODO` in `LMFConvert.py`)
- [ ] LMF reader: full event data (`# TODO`s in `LMFConvert.py`, probably never needed because python is too slow for it): use the bits of an event, `readEvents` has no loop yet, `readEvent` only knows one format
- [ ] LMF reader: check the condition in `readEvent`: the "NoGrouping" reader is only used if `GroupingEnable` is true, this looks inverted
- [ ] Export of fit results (CSV) and plots (PNG/PDF) in the Analyse tab
- [ ] Mass axis calibration in the Analyse tab using the Simulation calculators

### History / Database
- [x] Downsample data for long time ranges in the History tab (faster plots), but show the full density when zooming in (~2 points per pixel, averaged in the database, reloaded on zoom/pan)
- [x] History: optionally show min/max envelopes instead of averages for downsampled data (toggle "Min/Max")
- [x] Show the database size (menu `Database`)
- [x] Rename-proof logging: stable column ids plus a `Labels` table, so renaming e.g. a pressure gauge does not break the history
- [ ] Use the label valid at the time of the data for exports (pressure gauges do this already, all other columns use the latest label)
- [x] `Events` table for one-time events (interlock trips, lost connections, ...)
- [x] Log lost connections and reconnects as events
- [x] Mark the events in the History plots (toggle "Events")
- [x] History: the labels of the event lines ran upwards out of the plot (only 2-3 letters visible), now they run downwards from the top
- [ ] History: overlapping event labels (many events close together) are hard to read: group them or show only the lines with a tooltip
- [x] History: switches look like the Laser panel (ring, highlighted under the mouse, hand cursor; the label is clickable too, all `IndicatorLedButton`s)
- [x] History: the y-axis always shows at least two labeled ticks (log-y zoomed into less than a 2..9 x decade step showed no label at all)
- [x] History: auto update shows the current value of every curve at its right end, time span of the auto update selectable ("last ... min", remembered)
- [x] History: selection of the curves can be hidden ("Curves", shown at start) for a bigger plot; "Select all"/"Deselect all" commented out; less space around the switch rows
- [x] History: presets for start/end time (now, an hour/day/week/month/year ago)
- [ ] History: remember whether the curve selection is hidden and the selected curves between sessions
- [ ] History: value labels of the auto update also in the legend (name + value) as an option, when many curves overlap
- [x] Log more events: manual connect/disconnect/failed connect of every panel, script start/finish/abort/failed start
- [x] Make the splitter of the History tab work as intended (stretch factors, sizes are remembered)
- [x] History: exponential fit of the pressure to predict the final pressure (also power law for outgassing, `Utility/PressureFit.py`)
- [x] History: fit on/off button ("Fit"), the fit stays on with auto update/zoom; models exponential, power law, linear, Gaussian, log-normal
- [x] Pressure: line of the small graph green while the pressure falls (trend < -`pressure_trend_fall` %/min, default 10, Preferences > Pressure), orange while it rises, blue otherwise
- [x] History: fits did hang the GUI with many points or data the model does not describe (power law on a week of noisy 2 s data: 466 s and failed): curves are reduced to at most 2000 points (means of equal time bins, `PressureFit.MAX_FIT_POINTS`, now 0.9 s and correct) and the fit runs in a thread (only one at a time, the newest request waits, the last fit stays drawn until the new one is done, results of another curve/model are dropped)
- [ ] History: time limit for a fit (stop trying further start values after a few seconds) and a "fitting..." indicator next to the last result while a newer fit runs
- [ ] Analyse: run the TOF histogram fits (`Utility/Fitting.py`, fitted on every bar drag/zoom in the GUI thread) in a thread with the same reduction, they can block with large histograms
- [ ] History: several fits at the same time (one per curve) and fit results as CSV
- [ ] Electrometer: log values with zero check on as well (with a flag), so the History shows that the instrument was connected
- [ ] History: store prediction fits as events/notes and show the predicted curve after a restart
- [x] Database no fixed names of Pressure gauges and no fixed length → one table `PressureReadings` for LucidControl & RS485 bus, old data is moved automatically
- [x] Database: option to delete the old tables `Pressure` and `PressureRS485` after checking the migration (`Database > Delete old pressure tables...`, every reading compared, delete checked again in the same transaction; tested on a copy of the backup before the migration: 66 M rows found, a missing/changed reading refuses the delete, backup + restore makes the file about 0.7 GB smaller)
- [ ] Database: "Compact" button (backup + restore in one step) to make the file smaller after deleting data
- [ ] Pressure panel: add gauges of other devices (e.g. TPG300 directly) now that the table does not depend on the connection
- [x] History: Min/Max band works with the logarithmic y-axis, has gaps where the data has gaps and handles values <= 0
- [x] Database backups and restores: menu `Database > Backups...`, made while logging, optionally zipped, checked after copying; a restore keeps the previous database in the backup folder
- [ ] Backups: automatic backup at a selectable interval, and delete old ones automatically (keep the last N)
- [ ] Backups: option to store them on another disk or network drive (currently `DB/backup` on the same disk as the database)

### GUI
- [x] Add tooltips to everything (all device panels, History, Analyse, tabs, menus, settings)
- [x] Tooltips for the Scripts/Tips/Simulation tabs and the fit parameter widgets
- [x] Reduce code duplication of the channel rows in `PSU.py`/`EBIS.py` (`Utility/ChannelRows.py`: `VoltageChannelRow`, `CurrentLimitRow`)
- [x] Settings dialog for `DefaultParams` (update interval, limits, laser IP, server port) instead of editing the code (menu `Settings > Preferences...`)
- [ ] Apply changed preferences without restarting the application
- [x] Scrollbars for panels that are larger than the screen (only shown if needed, also in popped out windows)
- [x] Pressure panel never scrolls horizontally (always full width, vertical scrolling if needed), short reading age ("1.2 s")
- [x] Pressure digit: only the magnitude of the exponent, positive exponents (>= 10 mbar) in red
- [x] Thyracont VSH89DL gauges on RS-485 (`Connection/ThyracontRS485.py`), one pressure panel for the ADC and the RS-485 gauges (add, rename, remove, type, degas)
- [ ] Test the pressure panel with the real LucidControl ADC, the real degas and all gauges on the bus
- [x] Control tab fits on one screen: current limits in the channel rows, leds as on/off buttons (`LedButton`), icon buttons on the gauges
- [x] History per gauge name (chamber), menu `Database > Pressure gauge names...` to reassign and delete names
- [ ] Test on the lab PC with real data and devices: gauge names dialog, connect icons (`ConnectButton`), leds as buttons (laser shutter/pulsing, PSU/EBIS outputs)
- [x] Connect/Disconnect as icons, icon-only buttons with a centered icon and square (`IconButton`, the Windows 11 style draws the icon at a fixed distance from the left edge)
- [x] `IconButton`: checked in the dark theme
- [x] Port lists of all panels show "None" if nothing is available (also Delay Stage, Power Meter, Electrometer, Camera)
- [x] Panel widths of the Control tab: never wider than their content (except PSU, which gets the free space), Pressure has a fixed width, fitted on startup and resize until a divider is dragged
- [x] Colored value fields (`DisplayLabel`): margins kept the old color (only the text area was repainted)
- [x] Script editor: line highlight is a light tint of the background (readable in dark mode)
- [x] History: auto update button after the end time ("Now")
- [x] Electrometer: fixed baud rate 9600 (no setting), live plot of the last minute
- [x] Icons from Lucide (SVG, sharp at every size)
- [x] Icons for a dark theme (detected at startup from the palette, the black icons get the text color, `Utility/Icons.py`)
- [ ] Plots (pyqtgraph/matplotlib) in the colors of the dark theme
- [x] Show CommandServer status (running, connected clients) in the status bar
- [x] Start CoboldPC from the GUI
- [x] Remember popped out panels and their positions (move back to default if they would appear outside of the screen)

### Code quality / Project
- [x] Single source for the version number (`GlobalConf.version`)
- [x] Add `__pycache__/`, `.vs/` and `.mcp.json` to `.gitignore`
- [x] Threaded workers wake up immediately on new work (no 0.1 s polling, faster camera, scripts and GUI updates)
- [x] Replace `print` statements with the logger (remaining `print`s are only in the demo/test functions of the drivers)
- [ ] Shared widget for the connection rows (label, led, port combobox, connect, refresh are built separately in every device panel)
- [ ] Command-line arguments (log level, virtual devices, no CommandServer)
- [x] Broken package update (matplotlib half-installed because the GUI was running), DuckDB pinned to < 2 (nanobind leak warnings on exit), `DB.close()` closes the connection
- [ ] DuckDB 2.0: check again if a later release does not print the nanobind leak warnings on exit (known issue of DuckDB 2.0, harmless, the database file stays readable with 1.x, tested)
- [x] Warn on startup if a package is missing or broken (instead of a traceback), e.g. a check in `main.py`
- [ ] Write a short manual (sorry big boy 🐶)
- [x] Automatic changelog from the commit messages (`python -m Utility.Changelog` writes `CHANGELOG.md`)


## BUGs
- [x] Laser: `TelnetConnection.readline()` looped forever when the laser closed the connection
- [x] Values `nan`/`inf` broke the SQL insert of the logging (now stored as `NULL`)
- [ ] Pack images in executable - otherwise not shown (the icons are resolved relative to the project folder now, the splash screens and `Tips` still use paths relative to the working directory)
- [x] EBIS interlock: `hard_pmax_val`/`soft_pmax_val` start at `10` (= 10 mbar) and are only converted to `10 * 10^-8 mbar` after the spinbox was edited - the interlock is effectively off until then
- [x] `ConnectionWorker.execute` (`Threaded.py`): `work.append(work)` in the queue overflow branch should be `self.work.append(work)`
- [x] `ThreadedConnection.callback` (`Threaded.py`): after deleting a list of callback ids it raises `ValueError`, because the list is not an `int`
- [x] EBIS: current limits were sent to the logical channel index instead of the physical MICC channel (e.g. the limit of Drift Tube 1 was set on the Repeller)
- [x] Devices forget their last port if the connection was lost before closing the app (`closeEvent` only stores the port if still connected)
- [x] Unplugged USB devices (`SerialException`) were not detected as lost connection - the panel stayed "connected" and logged an error every second
