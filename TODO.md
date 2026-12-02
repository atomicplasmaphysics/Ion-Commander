# TODOs

## General
- [x] Make LogNorm stuff working
- [x] Better fitting routine and better starting parameters
- [x] Make the current Data-Analysis application as a subtab
- [x] Build a control subtab (Pressure, Voltage, Laser)
- [x] Logg everything in the control-tab
- [ ] Build a measure subtab (for TAC)
- [x] Build a measure subtab (for TDC) - tab `Measure` with CoboldPC
- [ ] Build a measure subtab (for NDIGO - if NDIGO is built)
- [x] Build a laser subtab
- [x] Make better logo and splash screen
- [x] Start TDC software automatic with a button press and safe it automatically
- [x] No focus on any button (especially not the "connect"/"disconnect" button on popped out panels)
- [ ] Write a short manual (sorry big boy 🐶)
- [ ] README: short overview of all tabs and panels with a screenshot

## Clean-up (coding style, branch `cleanup`)
- [x] Coding rules in `CODING_STYLE.md`, TODOs in `TODO.md`
- [x] `Utility/Layouts.py` (stays one file)
- [x] Config / `DefaultParams`
- [x] Database (`DB/db.py`, `DB/backup.py`)
- [x] Pressure (RS-485 gauges, pressure fit, gauge names, legacy pressure)
- [x] EBIS and interlock
- [x] PSU, channel rows, potential differences
- [x] Laser and Monaco
- [x] Delay stage and calibration
- [x] Electrometer, power meter, camera
- [x] ScriptServer, script editor, Scripts tab
- [x] History, Measure/Cobold, Main and the rest
- [x] ARIS
- [x] Test tools (`ARISTest`, `CameraSoak`, `Interlock`, `Requirements`, `Changelog`) as `main()` blocks, no `python -m`
- [x] Review every file together in PyCharm
- [x] Merged into `main` (fast-forward, v0.1.175)
- [ ] Lab test of the cleaned-up code

## Safety (EBIS interlock)
- [x] Fail-safe pressure interlock (no or stale reading lowers the heating current)
- [x] Watchdog for stale readings, reading age shown in every panel
- [x] Interlock states (armed, tripped soft/hard/no reading), trips logged as events
- [x] Interlock limits in `QSettings`, in mbar (`ScientificDoubleSpinBox`)
- [x] Trips latched until "Re-arm", also catches current changes from scripts
- [x] Allowed potential differences between Cathode, DT1-3 and Repeller
- [x] Tooltips explain the soft and the hard limit
- [x] Heating current ramps up slowly ("Ramp [A/min]")

## Pressure
- [x] Thyracont VSH89DL gauges on RS-485, one panel for ADC and RS-485 gauges
- [x] 5 significant digits, exponent magnitude only, >= 10 mbar in red
- [x] Gauges can be reordered in the panel
- [x] Small graph of the last minute per gauge (green falling, orange rising), click opens the History
- [x] History per gauge name, `Database > Pressure gauge names...`
- [x] Distribution box for up to 6 VSH89DL: 24 V supply with at least 3 A (e.g. Mean Well GST90A24-P1M) and a switch
- [ ] Test with the real LucidControl ADC, the real degas and all gauges on the bus
- [ ] Use the panel order in the gauge list of the EBIS interlock
- [ ] Gauges of other devices (e.g. TPG300 directly)

## Laser (Monaco)
- [x] Answers read until the prompt, cleaner return types, `?DATA` parsed
- [x] Faults, warnings, state, shutter, pulsing and key switch logged as events
- [x] Fault/warning history and connections dialog, warning on foreign control
- [x] Chiller pressure shown in psi
- [ ] Confirm the chiller pressure unit (psi assumed)
- [x] RF level / output frequency checked: "Measured" showed MRR/RRD in kHz as Hz (now `?RR` in Hz), divisor at least 1
- [x] Also log `mrr`, `rrd` and `sb`
- [ ] Check "Measured" (`?RR`) with the laser running (0 in standby)
- [ ] Show the datalogger in the panel or the History
- [x] Same `ConnectionStatusLabel` as the other panels

## PSU / EBIS (ISEG)
- [x] EBIS with `DeviceWrapper` and in the CommandServer
- [x] Voltage/current limits from the nominal values of the ISEG
- [x] Channel names can be changed in the panels
- [x] MICC user calibration commands (scripts only)
- [ ] EBIS via CommandServer: map logical to physical MICC channels
- [ ] Channel names in the History and the PSU ramp

## Delay stage
- [x] Panel, firmware in `Firmware/`, CommandServer, DB logging, delay in ps
- [x] Driver board in the code (`TMC2209` by default, `A4988` for the old board)
- [x] Firmware for the TMC2209 (same commands, configured over UART, `ERR driver_not_responding`)
- [ ] Test the TMC2209 firmware with the real board (wiring, `RUN_CURRENT_MA`, StealthChop, `STATUS DRIVER`)
- [ ] Test with the real stage (limit switches, Arduino restart, direction, max step rate)
- [ ] Measure the lead (`Settings > Delay stage calibration...`)
- [ ] Second driver board
- [ ] Reference run to a limit switch
- [ ] Scripts wait until a move is finished, delay scans

## Electrometer (Keithley 6514)
- [x] Panel in the Monitor tab, DB logging, CommandServer
- [x] Driver rewritten after the manual, tested with the real instrument
- [x] Data elements and units in the results CSV
- [ ] Measure with a real current source, check zero correct
- [ ] Log values with zero check on as well (with a flag)

## Power meter
- [x] Search, connect and disconnect in the background
- [x] Presets IR, Green, UV; out of range values; missing driver explained once
- [x] Display as plain text that fills the width (no matplotlib), min/max half as large without boxes, reset by wavelength/attenuation/beam diameter/display parameter
- [ ] Check the new display and the min/max reset with the real power meter (IR/Green/UV, attenuation)

## Camera
- [x] Panel in the Monitor tab, tested with the Blackfly S
- [x] Beam logged to the database and to CSV files, raw images, `captureImage` for scripts
- [x] Stalls solved: 10 buffers and 35 fps limit (soak test: 6 d 21 h without a stall)
- [ ] Check the GUI with live image for a few days (log: 1 automatic restart on 2026-11-18, none since)
- [x] ROI for the beam (crosshair, FWHM, log, beam file, `captureImage`)
- [x] ROI tested with the real camera (no laser spot: crop, clipping, centroid in image pixels, `captureImage`, beam log)
- [ ] ROI with a laser spot on the camera, moving the rectangle in the GUI
- [ ] Exposure/gain limits from the camera
- [ ] Beam log with a time interval, disk space check before raw images
- [ ] `captureImage` with averaging
- [ ] Warning if the beam drifts away from a reference position
- [ ] Beam statistics in the worker thread
- [ ] Frame rate limit and number of buffers in the preferences
- [ ] Same pixel format for PySpin and harvesters
- [ ] Producer version in the tooltip
- [x] Popped out: image next to the settings (almost the whole window for the image)
- [x] Popped out: whole monitor by default (another one than the main window if there is one)
- [x] Popped out on the lab PC: maximized on the other monitor, restored maximized after a restart

## ARIS (mass spectrometer)
- [x] Direct UDP connection without dis.exe, tested with the real device
- [x] One-to-one port of the dis.exe server, save files identical to dis.exe
- [x] Mass Spec tab and a total pressure row in the pressure panel
- [x] Mass Spec tab with the real device: read only sends only `GET_PARA`, then Init, measurements, Shutdown
- [x] `Utility/ARISTest.py` moved into `main()` of `Connection/ARIS.py` (self test, then the Mass Spec window)
- [x] Ported model with the real device: single measurement + save, same structure and values as the dis.exe saves
- [x] Temporal mode and spectrum history with the real device (3 measurements, history CSV)
- [x] Init/Shutdown with the real device (Medium pressure, 1.1E-8 mbar)
- [x] Reference run with dis.exe (Medium, 60 s): same spectrum (correlation 0.993, same peaks), same Pirani value
- [x] Low pressure: "Regulation Error" fixed with the config of D.I.S (`maxRegulationTime` 120 s, High 235 s; old config in `ARIS\devcfg_backup`), Medium → Low online works (~3.5 min)
- [x] All modes (raw, single, continuous, temporal) and High pressure compared with dis.exe: same file structure, states and spectra
- [x] Own species list (`Utility/ARISAnalysis.py`, ~90 masses) on the detected peaks, leak gases He/N₂/IPA in their color with their share
- [ ] ARIS pressure (~5E-8 mbar) vs. LSD gauge (1.1E-8 mbar): compare at a few pressures
- [ ] Another local port than 12888?
- [ ] Gas correction: ask D.I.S for the files and the formula
- [x] 4th firmware byte: a counter (changes in dis.exe too), not part of the version
- [ ] Pressure only while counting: background measurement for a pressure reading
- [ ] Pressures in the database, CommandServer commands, interlock shutdown
- [x] Unit of the Pirani reading: raw value without unit, not mbar (~440-700 at 1E-8 to 1E-5 mbar, dis.exe shows the same)
- [x] No read only mode, IP address and port in the panel (standard 192.168.15.7:12888, `aris_ip`/`aris_port`)
- [x] Init dialog with the pressures of all gauges, plot from 0, zoom only x (y follows), log y connected, green switches
- [x] Parameters always in the admin user level (no user level selection)
- [x] "Saved spectra" tab: spectra of a folder, difference to a baseline, partial pressures, leak rates with a pump (HiPace 300 H, own pumps)
- [ ] Check the leak rates of the "Saved spectra" tab with a known leak (sensitivities and fractions are literature values)
- [x] Species labels without overlap: the highest peaks first, overlapping labels hidden, zooming in shows more (live and saved spectra)
- [x] Layout: parameters and messages below the measurement (scrollable), device collapsed, spectrum 75 % of the width, sortable file list, wide baseline list
- [ ] Check the new layout on the lab PC (monitor size, splitter, saved spectra plot height)

## Connections
- [x] Automatic reconnect, last ports remembered
- [x] Hanging devices detected and reconnected
- [x] PSU, EBIS, electrometer, power meter connect in the background
- [x] GIL released in blocking calls, GUI watchdog
- [ ] Connect pressure gauges, delay stage, camera and laser in the background
- [x] Shared widget for the connection rows (`ConnectionRow`)
- [ ] Hanging device events with the panel name
- [x] GUI watchdog log on the lab PC: since 2026-11-28 only short blocks (< 2 s) when connecting/closing
- [ ] Database commit in the GUI thread (blocked it for ~1 s twice on 2026-11-28); 2026-12-02 also single inserts blocked it (0.6-1.2 s): inserts and commits in a thread
- [x] ISEG echo errors in a row: `clean()` read only until the first empty line, the rest of a late answer stayed in the input (new: waits until the device is quiet, drops the input; test with cut off reads: 0/200 instead of 2/200 not recovered)
- [ ] ISEG echo errors: check the log after the restart (2026-12-02: ~8/min in the GUI, 0 in a test with the same queries, also under CPU load and GIL blocks). Why does the device answer later than the 50 ms timeout in the GUI? Longer timeout?
- [ ] ISEG echo errors come every 15 s at the same phase (seconds :05, :20, :35, :50), a quarter of them on COM4 and COM5 at the same time: something in the GUI process or on the PC stalls the reads every 15 s (not the laser reconnect, it was connected). Find it (stack of all threads at these times, USB hub/driver, other program)
- [ ] ISEG echo errors: read the "Diagnostics" lines after the restart (`Utility/Diagnostics.py`: stalls of the process with the stacks, GUI lags, bytes waiting at an echo error, summary per second of the 15 s cycle every 10 min)
- [x] Qt warnings in the console ("Could not parse stylesheet", "QLayout: Attempting to add QLayout"): the style sheets used "#" as comment and were never applied (emptied, the look stays the same), layouts got a parent that already had a layout. Qt messages are logged now (PyCharm does not show them)
- [ ] "Failed to create a precise timer with interval 20 ms" at the start (Qt animations, harmless): find the source if it matters
- [x] Diagnostics off by default, switched on in Preferences > General > diagnostics (after a restart), not removed
- [x] RS485 scan on a wrong port: "Scanning..." forever (cleaning before closing raised on the broken port, the scan callback never got the error). Now the port is always closed, the caller gets the error, the scan shows "Scan failed (wrong port?)" or "No gauge answered (wrong port?)"
- [ ] RS485: after a failed scan on a wrong port the automatic reconnect tries this port again: stop it if no gauge ever answered?
- [x] RS485: only its USB adapter (A50285BIA) can be connected, other ports are refused before they are opened ("Wrong port"); the other devices stay as they are (identified by their answer, e.g. `*IDN?`)
- [x] RS485: serial number of the USB adapter fixed in the code (`ThyracontRS485Connection.adapter_serial_number = 'A50285BIA'`), automatic connects use its current comport, the port list marks it (the chip type is the same for all FTDI cables); scan result disappears after 30 s
- [ ] RS485: "lots of watchdog errors" when a gauge is unplugged (2026-12-02, not in the log file: console output?) - find out which messages
- [ ] Process did not end after closing (2026-12-02, PID 15492): stuck in the driver of COM9 (FTDI) after a write timeout and "access denied" on the RS485 port, not even taskkill /F worked; unplugging the adapter freed it. Check if a broken port can still block the exit with the new `close()`
- [x] ISEG echo errors: first diagnostic hit (10:29:56): read gave up after 140 ms (timeout 50 ms) with 28 of 29 characters, 16 bytes already waiting, process stalled 99 ms at the same time -> the device answers in time, the Python process stalls (no stack: probably garbage collection, now also measured)
- [ ] ISEG echo errors: no errors from 10:21 to 10:29 after replugging the COM9 adapter (before ~8/min). Watch if they come back
- [ ] GUI crashed twice (2026-12-02 11:27 and 11:32, exit code 0xC0000005 access violation, RS485/COM9 connected), each after a stall of 4.4 s / 8.8 s with the PC at 99-100 % CPU and this process at 0 %. Without the GUI the PC is idle (1-2 %), with the GUI PyCharm used 5-6 cores. Check: crash.log (faulthandler, now on), uncaught exceptions in the log (now logged), run the GUI outside PyCharm, with and without COM9
- [ ] Outside PyCharm (2026-12-02 11:38-11:57, RS485/COM9 connected most of the time): no crash, ISEG echo errors 0-3/min single ones (in PyCharm ~10/min in runs), PC idle (3 %), GUI ~0.1 core. Remaining short stalls (50-700 ms), the last ones every 30 s (:25/:55): find the source. Run the GUI outside PyCharm in the lab (start script?)
- [ ] ISEG echo errors come with the PC at 95-100 % CPU (this process 0-25 %): the process does not get the CPU (11:26, diagnostics); they disappear when COM9 is unplugged (user)
- [ ] ISEG echo errors 10:32-10:44 (~10/min, 538 stalls up to 570 ms, all seconds of the cycle, no 15 s pattern), stopped without a log entry; echo errors with 0 bytes waiting and with bytes waiting. PyCharm used ~3.4 cores at times (PC up to 70-98 %): the stall lines now show the CPU of the PC and of the process, check if the stalls come with a busy PC

## Scripts / CommandServer
- [x] `COMMANDSERVER.md` and `Socket/CommandClient.py`
- [x] Client connections logged as events
- [x] Example script `Scripts/example.lsd`
- [x] Ranges, math, several placeholders, variables, `WAIT`, `PRINT`, `WAIT_UNTIL`
- [x] Results CSV, output folder, dry run, progress bar, duration estimate
- [x] Editor: highlighting, autocomplete, syntax check, find/replace, indent, comments
- [x] Reload of scripts changed outside of the GUI
- [x] `IF` blocks (with `ELSE`) and `BREAK`
- [ ] `VAR` with a fallback value
- [ ] Check types and ranges of constant arguments
- [ ] Warn if steps take longer than the interval
- [ ] Data elements for laser, power meter, camera and delay stage
- [x] Show the connected clients (CommandServer tab)
- [x] Optionally log every command of external clients (`log/logs/commandserver_<date>.log`)
- [ ] Error answer if the device is lost during a command
- [x] Access control: full, read only, password (`LOGIN`), functions of the connection itself never allowed
- [ ] `list` command for the devices and functions
- [x] Message framing (newline terminated, old clients without newline still work)
- [ ] Check external clients of the lab (LabVIEW, MATLAB, ...) with the newline answers
- [ ] Answer timeout in the ScriptServer
- [x] Restart button for the CommandServer (applies host/port of the preferences)

## Measurement / Analysis
- [x] Metadata JSON next to measured files
- [x] LogNorm fit range, better Gauss bounds, sane number checks
- [ ] Test CoboldPC with the real TDC and CCF files, enable the `Measure` tab again
- [ ] CoboldPC: save the document (.dcf) after a measurement
- [ ] Remove the simulated CoboldPC
- [ ] Automated pump-probe scans (scripts + delay stage + TDC)
- [ ] LogNorm/Gauss fits with constant background
- [ ] LMF reader: more header parameters, full event data, check the `readEvent` condition
- [ ] Export of fit results and plots in the Analyse tab
- [ ] Mass axis calibration with the Simulation calculators
- [ ] TOF histogram fits in a thread
- [x] Binning in the Analyse tab (combines bins of the files)

## History / Database
- [x] Downsampling with min/max envelopes, reloaded on zoom
- [x] Rename-proof logging (`Labels` table), `Events` table, events in the plots
- [x] One `PressureReadings` table, old tables can be deleted after a check
- [x] Backups and restore (`Database > Backups...`)
- [x] Fits of the pressure (exponential, power law, ...) in a thread
- [x] Switches, presets, auto update values, hideable curve selection
- [ ] Label valid at the time of the data for exports
- [x] Overlapping event labels (one label for events that are too close)
- [ ] Remember the curve selection
- [ ] Values of the auto update in the legend
- [ ] Time limit and indicator for fits, several fits, fit results as CSV
- [ ] Store prediction fits
- [ ] "Compact" button for the database
- [ ] Automatic backups, delete old ones, other disk
- [x] No line between points more than 10 s apart (`history_gap`, Preferences > History)
- [x] Events unchecked at the start
- [x] Checked curves shown at once in the visible range, data loaded while zooming out/panning, start/end time follow the view, "Show range" button
- [ ] Check the dynamic loading with the live database (speed when zooming out to months)

## GUI
- [x] Tooltips everywhere
- [x] Preferences dialog for `DefaultParams`
- [x] Scrollbars, panel widths, popped out panels remembered
- [x] Icons from Lucide, dark theme icons
- [x] CommandServer status in the status bar
- [x] Plots in the colors of the dark theme (palette of the application)
- [x] New splash screen (TOF design), subtitle, version and signature drawn by the code (`GlobalConf.splash_signature`)
- [ ] Test on the lab PC: gauge names dialog, connect icons, leds as buttons

## Project
- [x] Single version source, `.gitignore`, logger instead of `print`
- [x] Package check at startup
- [x] Changelog from the commit messages
- [ ] Command line arguments (log level, no CommandServer)
- [x] DuckDB 2.0: nanobind leak warnings on exit (duckdb 2.0.1, pin removed)

## Bugs
- [x] Deleting a pressure gauge: "wrapped C/C++ object of type PressureSparkline has been deleted" in the repaint timer
- [x] Memory leak: the GUI grew ~45 MB/min (52 GB private and minutes long GUI blocks after 20 h, 2026-12-02): every power meter reading created a pyplot figure in LatexLabel that was never freed -> plain matplotlib Figure without pyplot, then plain text (LatexLabel removed)
- [ ] Memory after the fix: stable at 1365 MB over 40 min (2026-12-02). Check the "Memory:" lines after a day, then set `memory_log_interval` to 60 min or leave it
- [x] GUI did not close: freeing the 52 GB of the leak took minutes (closes in ~5 s now)
- [x] Laser: `readline()` looped forever when the laser closed the connection
- [x] `nan`/`inf` broke the SQL insert (now `NULL`)
- [ ] Pack images in executable (splash screens and `Tips` use paths relative to the working directory)
- [x] EBIS interlock limits were off until the spinbox was edited
- [x] `work.append(work)` in `ConnectionWorker.execute`
- [x] `ThreadedConnection.callback` raised `ValueError` for a list of ids
- [x] EBIS current limits sent to the wrong MICC channel
- [x] Devices forgot their last port after a lost connection
- [x] Unplugged USB devices not detected as lost connection
