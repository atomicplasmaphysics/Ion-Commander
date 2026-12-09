# TODOs

Done items are in [TODONE.md](TODONE.md).

## General
- [ ] Build a measure subtab (for TAC)
- [ ] Build a measure subtab (for NDIGO - if NDIGO is built)
- [ ] Write a short manual (sorry big boy 🐶)
- [ ] README: short overview of all tabs and panels with a screenshot

## Look / colors (later, nothing implemented yet)
- [ ] Color theme: drafts in `Themes/drafts` (`themes.json`, screenshots `sheet_*.png`, `render_theme.py` renders the Control tab with a theme without connecting): 0 current, A amber dark, B light lab, C neutral dark (Okabe-Ito), D goggle mode (black, warm white/amber/red). Favorite for the laser goggles (1035 nm + SHG 517 nm + FHG 259 nm, blue is not seen): B light
- [ ] Check the themes through the real goggles: camera with the goggles in front, pointed at the monitor (the simulated goggle view was wrong, don't use it)
- [ ] PSU/EBIS polarity buttons: colors that are distinct with the goggles (suggested: + amber `#FFC400`, - magenta `#FF2BD6`, or + warm white, - red)
- [ ] Value boxes (`DisplayLabel`) in the "ok" color of the theme instead of always green
- [ ] Idea: goggle mode as a switch, colors remapped into what passes the goggles (the blocked light itself can't be brought back, only the information moved to other colors/brightness)

## Clean-up (coding style, branch `cleanup`)

## Pressure
- [ ] Test with the real LucidControl ADC, the real degas and all gauges on the bus
- [ ] Use the panel order in the gauge list of the EBIS interlock
- [ ] Gauges of other devices (e.g. TPG300 directly)

## Laser (Monaco)
- [ ] Confirm the chiller pressure unit (psi assumed)
- [ ] Check "Measured" (`?RR`) with the laser running (0 in standby)
- [ ] Show the datalogger in the panel or the History

## PSU / EBIS (ISEG)
- [ ] EBIS via CommandServer: map logical to physical MICC channels
- [ ] Channel names in the History and the PSU ramp

## Delay stage
- [ ] Test with the real stage (limit switches, Arduino restart, direction, max step rate)
- [ ] Measure the lead (`Settings > Delay stage calibration...`)
- [ ] Reference run to a limit switch
- [ ] Scripts wait until a move is finished, delay scans
- [ ] Optional: TMC2209 stall detection (StallGuard4, only while moving in StealthChop) by reading `SG_RESULT` over the existing UART - each read blocks the step generation for a few ms, so only at a low rate or with a timer-driven STEP; a wire from DIAG to a free pin would avoid that
- [ ] TMC2209 temperature: sensor (DS18B20 or NTC) on the heatsink, `STATUS TEMP` answers °C (the chip flags are `STATUS TEMPI`; the heatsink reads lower than the chip)

## Electrometer (Keithley 6514)
- [ ] Measure with a real current source, check zero correct

## Camera
- [ ] Check the GUI with live image for a few days (log: 1 automatic restart on 2026-11-18, none since)
- [ ] Exposure/gain limits from the camera
- [ ] Beam log with a time interval, disk space check before raw images
- [ ] `captureImage` with averaging
- [ ] Warning if the beam drifts away from a reference position
- [ ] Beam statistics in the worker thread
- [ ] Frame rate limit and number of buffers in the preferences
- [ ] Same pixel format for PySpin and harvesters
- [ ] Producer version in the tooltip

## ARIS (mass spectrometer)
- [ ] ARIS pressure (~5E-8 mbar) vs. LSD gauge (1.1E-8 mbar): compare at a few pressures
- [ ] Another local port than 12888?
- [ ] Gas correction: ask D.I.S for the files and the formula
- [ ] Pressure only while counting: background measurement for a pressure reading
- [ ] Pressures in the database, CommandServer commands, interlock shutdown
- [ ] Check the leak rates of the "Saved spectra" tab with a known leak (sensitivities and fractions are literature values)

## Connections
- [ ] Connect pressure gauges, delay stage, camera and laser in the background
- [ ] Hanging device events with the panel name
- [ ] Database commit in the GUI thread (blocked it for ~1 s twice on 2026-11-28); 2026-12-02 also single inserts blocked it (0.6-1.2 s): inserts and commits in a thread
- [ ] ISEG echo errors: check the log after the restart (2026-12-02: ~8/min in the GUI, 0 in a test with the same queries, also under CPU load and GIL blocks). Why does the device answer later than the 50 ms timeout in the GUI? Longer timeout?
- [ ] ISEG echo errors come every 15 s at the same phase (seconds :05, :20, :35, :50), a quarter of them on COM4 and COM5 at the same time: something in the GUI process or on the PC stalls the reads every 15 s (not the laser reconnect, it was connected). Find it (stack of all threads at these times, USB hub/driver, other program)
- [ ] ISEG echo errors: read the "Diagnostics" lines after the restart (`Utility/Diagnostics.py`: stalls of the process with the stacks, GUI lags, bytes waiting at an echo error, summary per second of the 15 s cycle every 10 min)
- [ ] "Failed to create a precise timer with interval 20 ms" at the start (Qt animations, harmless): find the source if it matters
- [ ] RS485: after a failed scan on a wrong port the automatic reconnect tries this port again: stop it if no gauge ever answered?
- [ ] RS485: "lots of watchdog errors" when a gauge is unplugged (2026-12-02, not in the log file: console output?) - find out which messages
- [ ] Process did not end after closing (2026-12-02, PID 15492): stuck in the driver of COM9 (FTDI) after a write timeout and "access denied" on the RS485 port, not even taskkill /F worked; unplugging the adapter freed it. Check if a broken port can still block the exit with the new `close()`
- [ ] ISEG echo errors: no errors from 10:21 to 10:29 after replugging the COM9 adapter (before ~8/min). Watch if they come back
- [ ] GUI crashed twice (2026-12-02 11:27 and 11:32, exit code 0xC0000005 access violation, RS485/COM9 connected), each after a stall of 4.4 s / 8.8 s with the PC at 99-100 % CPU and this process at 0 %. Without the GUI the PC is idle (1-2 %), with the GUI PyCharm used 5-6 cores. Check: crash.log (faulthandler, now on), uncaught exceptions in the log (now logged), run the GUI outside PyCharm, with and without COM9
- [ ] Outside PyCharm (2026-12-02 11:38-11:57, RS485/COM9 connected most of the time): no crash, ISEG echo errors 0-3/min single ones (in PyCharm ~10/min in runs), PC idle (3 %), GUI ~0.1 core. Remaining short stalls (50-700 ms), the last ones every 30 s (:25/:55): find the source. Run the GUI outside PyCharm in the lab (start script?)
- [ ] ISEG echo errors come with the PC at 95-100 % CPU (this process 0-25 %): the process does not get the CPU (11:26, diagnostics); they disappear when COM9 is unplugged (user)
- [ ] ISEG echo errors 10:32-10:44 (~10/min, 538 stalls up to 570 ms, all seconds of the cycle, no 15 s pattern), stopped without a log entry; echo errors with 0 bytes waiting and with bytes waiting. PyCharm used ~3.4 cores at times (PC up to 70-98 %): the stall lines now show the CPU of the PC and of the process, check if the stalls come with a busy PC

## Scripts / CommandServer
- [ ] Check types and ranges of constant arguments
- [ ] Warn if steps take longer than the interval
- [ ] Data elements for laser, power meter, camera and delay stage
- [ ] Error answer if the device is lost during a command
- [ ] `list` command for the devices and functions
- [ ] Check external clients of the lab (LabVIEW, MATLAB, ...) with the newline answers
- [ ] Answer timeout in the ScriptServer

## Measurement / Analysis
- [ ] Test CoboldPC with the real TDC and CCF files, enable the `Measure` tab again
- [ ] CoboldPC: save the document (.dcf) after a measurement
- [ ] Remove the simulated CoboldPC
- [ ] Automated pump-probe scans (scripts + delay stage + TDC)
- [ ] LogNorm/Gauss fits with constant background
- [ ] LMF reader: more header parameters, full event data, check the `readEvent` condition
- [ ] Export of fit results and plots in the Analyse tab
- [ ] Mass axis calibration with the Simulation calculators
- [ ] TOF histogram fits in a thread

## History / Database
- [ ] Label valid at the time of the data for exports
- [ ] Remember the curve selection
- [ ] Values of the auto update in the legend
- [ ] Time limit and indicator for fits, several fits, fit results as CSV
- [ ] Store prediction fits
- [ ] "Compact" button for the database
- [ ] Automatic backups, delete old ones, other disk
- [ ] Check the dynamic loading with the live database (speed when zooming out to months)

## Project
- [ ] Command line arguments (log level, no CommandServer)
- [ ] Rearange all panels/tabs as one wishes -> probably needs huge redesign

## Bugs
- [ ] Laser connection lost since 2026-12-07 ~12:30 (laser left on): the USB network adapter of the laser (RNDIS, 169.254.21.151) is gone, at its USB port (hub `VID_0BDA&PID_5411`, port 4) Windows shows "Unknown USB device (device descriptor request failed)" since 13:07, so the app gets WinError 10051. Not a software problem: replug the laser USB cable (best directly into the PC, not the hub); if it stays unknown, power cycle the laser controller. Check afterwards that the laser connects again
- [ ] Memory: the check found ~30 leaked OverflowError objects per second with the camera live image (~36 MB/h; pyqtgraph passes the image address as int, PyQt 6.12/sip 6.17 leaks one exception per QImage), fixed (`ndarrayToQImage` in Layouts). Check the "Memory:" lines again after a day with live image (no `OverflowError` in "grown"), then set `memory_log_interval` to 60 min
- [ ] Pack images in executable (splash screens and `Tips` use paths relative to the working directory)
