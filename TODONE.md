# TODONE

Done items from [TODO.md](TODO.md), grouped by the same topics.

## General
- [x] Make LogNorm stuff working
- [x] Better fitting routine and better starting parameters
- [x] Make the current Data-Analysis application as a subtab
- [x] Build a control subtab (Pressure, Voltage, Laser)
- [x] Logg everything in the control-tab
- [x] Build a measure subtab (for TDC) - tab `Measure` with CoboldPC
- [x] Build a laser subtab
- [x] Make better logo and splash screen
- [x] Start TDC software automatic with a button press and safe it automatically
- [x] No focus on any button (especially not the "connect"/"disconnect" button on popped out panels)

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
- [x] Lab test of the cleaned-up code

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
- [x] RS485 gauges selectable in the EBIS interlock, reading age per gauge (other gauges answering do not count)
- [x] Gauge list of the EBIS interlock in the panel order
- [x] Test with the real LucidControl ADC, the real degas and all gauges on the bus

## Laser (Monaco)
- [x] Answers read until the prompt, cleaner return types, `?DATA` parsed
- [x] Faults, warnings, state, shutter, pulsing and key switch logged as events
- [x] Fault/warning history and connections dialog, warning on foreign control
- [x] Chiller pressure shown in psi
- [x] RF level / output frequency checked: "Measured" showed MRR/RRD in kHz as Hz (now `?RR` in Hz), divisor at least 1
- [x] Also log `mrr`, `rrd` and `sb`
- [x] Same `ConnectionStatusLabel` as the other panels

## PSU / EBIS (ISEG)
- [x] EBIS with `DeviceWrapper` and in the CommandServer
- [x] Voltage/current limits from the nominal values of the ISEG
- [x] Channel names can be changed in the panels
- [x] MICC user calibration commands (scripts only)

## Delay stage
- [x] TMC2209: `ENABLE 1` freezes the USB serial on the lab PC (worked on the laptop) - check echo/OK, VM off, common GND, ground loop - resolved by itself
- [x] Panel, firmware in `Firmware/`, CommandServer, DB logging, delay in ps
- [x] Driver board in the code (`TMC2209` by default, `A4988` for the old board)
- [x] Firmware for the TMC2209 (same commands, configured over UART, `ERR driver_not_responding`)
- [x] Test the TMC2209 firmware with the real board (wiring, `RUN_CURRENT_MA`, StealthChop, `STATUS DRIVER`)
- [x] Second driver board

## Electrometer (Keithley 6514)
- [x] Panel in the Monitor tab, DB logging, CommandServer
- [x] Driver rewritten after the manual, tested with the real instrument
- [x] Data elements and units in the results CSV
- [x] Zero check flag: readings with zero check on are logged as well (`Zero_Check` = 1, value in `Zero_Check_Current`, `Current` stays empty)

## Power meter
- [x] Search, connect and disconnect in the background
- [x] Presets IR, Green, UV; out of range values; missing driver explained once
- [x] Display as plain text that fills the width (no matplotlib), min/max half as large without boxes, reset by wavelength/attenuation/beam diameter/display parameter
- [x] Check the new display and the min/max reset with the real power meter (IR/Green/UV, attenuation)

## Camera
- [x] Panel in the Monitor tab, tested with the Blackfly S
- [x] Beam logged to the database and to CSV files, raw images, `captureImage` for scripts
- [x] Stalls solved: 10 buffers and 35 fps limit (soak test: 6 d 21 h without a stall)
- [x] ROI for the beam (crosshair, FWHM, log, beam file, `captureImage`)
- [x] ROI tested with the real camera (no laser spot: crop, clipping, centroid in image pixels, `captureImage`, beam log)
- [x] Popped out: image next to the settings (almost the whole window for the image)
- [x] Popped out: whole monitor by default (another one than the main window if there is one)
- [x] Popped out on the lab PC: maximized on the other monitor, restored maximized after a restart
- [x] ROI with a laser spot on the camera, moving the rectangle in the GUI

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
- [x] 4th firmware byte: a counter (changes in dis.exe too), not part of the version
- [x] Unit of the Pirani reading: raw value without unit, not mbar (~440-700 at 1E-8 to 1E-5 mbar, dis.exe shows the same)
- [x] No read only mode, IP address and port in the panel (standard 192.168.15.7:12888, `aris_ip`/`aris_port`)
- [x] Init dialog with the pressures of all gauges, plot from 0, zoom only x (y follows), log y connected, green switches
- [x] Parameters always in the admin user level (no user level selection)
- [x] "Saved spectra" tab: spectra of a folder, difference to a baseline, partial pressures, leak rates with a pump (HiPace 300 H, own pumps)
- [x] Species labels without overlap: the highest peaks first, overlapping labels hidden, zooming in shows more (live and saved spectra)
- [x] Layout: parameters and messages below the measurement (scrollable), device collapsed, spectrum 75 % of the width, sortable file list, wide baseline list
- [x] Check the new layout on the lab PC (monitor size, splitter, saved spectra plot height)

## Connections
- [x] Automatic reconnect, last ports remembered
- [x] Hanging devices detected and reconnected
- [x] PSU, EBIS, electrometer, power meter connect in the background
- [x] GIL released in blocking calls, GUI watchdog
- [x] Shared widget for the connection rows (`ConnectionRow`)
- [x] GUI watchdog log on the lab PC: since 2026-11-28 only short blocks (< 2 s) when connecting/closing
- [x] ISEG echo errors in a row: `clean()` read only until the first empty line, the rest of a late answer stayed in the input (new: waits until the device is quiet, drops the input; test with cut off reads: 0/200 instead of 2/200 not recovered)
- [x] Qt warnings in the console ("Could not parse stylesheet", "QLayout: Attempting to add QLayout"): the style sheets used "#" as comment and were never applied (emptied, the look stays the same), layouts got a parent that already had a layout. Qt messages are logged now (PyCharm does not show them)
- [x] Diagnostics off by default, switched on in Preferences > General > diagnostics (after a restart), not removed
- [x] RS485 scan on a wrong port: "Scanning..." forever (cleaning before closing raised on the broken port, the scan callback never got the error). Now the port is always closed, the caller gets the error, the scan shows "Scan failed (wrong port?)" or "No gauge answered (wrong port?)"
- [x] RS485: only its USB adapter (A50285BIA) can be connected, other ports are refused before they are opened ("Wrong port"); the other devices stay as they are (identified by their answer, e.g. `*IDN?`)
- [x] RS485: serial number of the USB adapter fixed in the code (`ThyracontRS485Connection.adapter_serial_number = 'A50285BIA'`), automatic connects use its current comport, the port list marks it (the chip type is the same for all FTDI cables); scan result disappears after 30 s
- [x] ISEG echo errors: first diagnostic hit (10:29:56): read gave up after 140 ms (timeout 50 ms) with 28 of 29 characters, 16 bytes already waiting, process stalled 99 ms at the same time -> the device answers in time, the Python process stalls (no stack: probably garbage collection, now also measured)

## Scripts / CommandServer
- [x] `COMMANDSERVER.md` and `Socket/CommandClient.py`
- [x] Client connections logged as events
- [x] Example script `Scripts/example.lsd`
- [x] Ranges, math, several placeholders, variables, `WAIT`, `PRINT`, `WAIT_UNTIL`
- [x] Results CSV, output folder, dry run, progress bar, duration estimate
- [x] Editor: highlighting, autocomplete, syntax check, find/replace, indent, comments
- [x] Reload of scripts changed outside of the GUI
- [x] `IF` blocks (with `ELSE`) and `BREAK`
- [x] Show the connected clients (CommandServer tab)
- [x] Optionally log every command of external clients (`log/logs/commandserver_<date>.log`)
- [x] Access control: full, read only, password (`LOGIN`), functions of the connection itself never allowed
- [x] Message framing (newline terminated, old clients without newline still work)
- [x] Restart button for the CommandServer (applies host/port of the preferences)
- [x] `VAR` with a fallback value (`VAR p = PRESSURE:getPressure(0) FALLBACK 1000`)

## Measurement / Analysis
- [x] Metadata JSON next to measured files
- [x] LogNorm fit range, better Gauss bounds, sane number checks
- [x] Binning in the Analyse tab (combines bins of the files)

## History / Database
- [x] Downsampling with min/max envelopes, reloaded on zoom
- [x] Rename-proof logging (`Labels` table), `Events` table, events in the plots
- [x] One `PressureReadings` table, old tables can be deleted after a check
- [x] Backups and restore (`Database > Backups...`)
- [x] Fits of the pressure (exponential, power law, ...) in a thread
- [x] Switches, presets, auto update values, hideable curve selection
- [x] Overlapping event labels (one label for events that are too close)
- [x] No line between points more than 10 s apart (`history_gap`, Preferences > History)
- [x] Events unchecked at the start
- [x] Checked curves shown at once in the visible range, data loaded while zooming out/panning, start/end time follow the view, "Show range" button

## GUI
- [x] Tooltips everywhere
- [x] Preferences dialog for `DefaultParams`
- [x] Scrollbars, panel widths, popped out panels remembered
- [x] Icons from Lucide, dark theme icons
- [x] CommandServer status in the status bar
- [x] Plots in the colors of the dark theme (palette of the application)
- [x] New splash screen (TOF design), subtitle, version and signature drawn by the code (`GlobalConf.splash_signature`)
- [x] Test on the lab PC: gauge names dialog, connect icons, leds as buttons

## Project
- [x] Single version source, `.gitignore`, logger instead of `print`
- [x] Package check at startup
- [x] Changelog from the commit messages
- [x] DuckDB 2.0: nanobind leak warnings on exit (duckdb 2.0.1, pin removed)

## Bugs
- [x] Deleting a pressure gauge: "wrapped C/C++ object of type PressureSparkline has been deleted" in the repaint timer
- [x] Memory leak: the GUI grew ~45 MB/min (52 GB private and minutes long GUI blocks after 20 h, 2026-12-02): every power meter reading created a pyplot figure in LatexLabel that was never freed -> plain matplotlib Figure without pyplot, then plain text (LatexLabel removed)
- [x] GUI did not close: freeing the 52 GB of the leak took minutes (closes in ~5 s now)
- [x] Laser: `readline()` looped forever when the laser closed the connection
- [x] `nan`/`inf` broke the SQL insert (now `NULL`)
- [x] EBIS interlock limits were off until the spinbox was edited
- [x] `work.append(work)` in `ConnectionWorker.execute`
- [x] `ThreadedConnection.callback` raised `ValueError` for a list of ids
- [x] EBIS current limits sent to the wrong MICC channel
- [x] Devices forgot their last port after a lost connection
- [x] Unplugged USB devices not detected as lost connection
- [x] Memory after the fix: stable at 1365 MB over 40 min (2026-12-02); checked over two days (2026-12-04): flat overnight (1277 -> 1366 MB in 22 h; one step of +240 MB from History plots, then flat)
