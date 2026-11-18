# Changelog

*Automatically created from the commit messages with `python -m Utility.Changelog` - do not edit by hand.*

## v0.1.150 (2026-11-18)

**ARIS: one-to-one port of the dis.exe server, save files identical in format to dis.exe** (042af18)

The saved files differed from the ones of dis.exe (own summary format). dis.exe saves
its complete session state: {name, sessionId, config: {...session config, parameters,
device}, state: {~90 keys}} with JSON.stringify(…, null, 2). To get exactly the same
files, the server of dis.exe 2.6.16 is now ported one-to-one (Connection/ARIS.py):

- ARISConfig.sessionConfig(): config normalized like the zod schema of dis.exe
  (validate.config.ts: defaults, key order, optional keys left out) plus
  localDirectory/localFile/startId/species like session.config.ts.
- ARISDevice: port of Device + udpClient (hardware/display values, device state
  unknown/not_initialized/online/error/shutdown, hwSp values only taken when non-zero,
  SET_PARA for hwWr and CHANGE_EMISSION for hwPid changes while online, connection
  timeout). read_only drops every command except GET_PARA/GET_SPECTRUM.
- ARISModel: port of Session + createSession (model.ts): the 0.5 s state graph with
  setValuesFromSelect, triggers, timer, raw/single/continuous/temporal modes, limits
  (limitMessage, server messages), count rates, coarse pressures with sliding averages,
  window functions (mass axis), rawRelative/mappedRelative, histories, autosave (saves
  the state of the tick before the stop, like dis.exe), manual save, spectrum history
  csv. Shared array references (spectrum, messages, histories) behave like in JS.
- JavaScript semantics helpers: Number toString (e.g. 1.06e-7 -> "1.06e-7", 535.0 ->
  "535"), JSON.stringify with 2 spaces and the JS key order, toFixed rounding,
  ToInt32/Int16/Uint8, division by zero, Math.round/ceil/floor/min/max with NaN,
  parseFloat/parseInt, toISOString (file names in UTC like dis.exe).

Checked against 119 files saved by dis.exe (D:\Messungen\…\mass_spectrometer and
ARIS\saves): the JSON writer re-creates every file byte for byte, the normalized config
is identical, the state keys and their order are identical, and windowFn/windowFn2,
mappedRelative and both coarse pressures recomputed from the saved values are equal.
Self test: python -m Connection.ARIS [file saved by dis.exe].

Test window (Utility/ARISTest.py) rebuilt on the model: parameters generated from the
config like the web page (user level user/advanced/admin, modes, editable inputs,
disableOnActiveMeasurement, formats and units), top bar values (ready, status, error,
limit message, firmware, device error), server messages, the charts of the config
(count_channel, rel_count_channel, rel_count_mass with species, relativeHistory),
save folder (default: saves folder of dis.exe), partial pressures as an extra.
The earlier extra spectrum request at the start was removed (not in dis.exe).

Not yet tested with the real device (the old test window was still open).

## v0.1.148 (2026-11-18)

**ARIS: tested with the real device; test window shows the held spectrum; gas correction is unused by dis.exe** (eb45e04)

Real device test (dis.exe closed):
- Read only: GET_PARA replies come from 192.168.15.7:12888 (to the PC's port 12888),
  firmware 2.7.0.x, hw rev 1, mcHash matches the config, state online / Regulate
  Emission / Normal, emission 50 uA, CEM 2487 V, drift tube 310 V, extraction 930 V.
- 10 s single measurement on the already initialized ARIS (Clear/Start/Stop only,
  Medium pressure, no Init, no emission change): ~600 counts/s, ~9E-8 mbar, peaks at
  28, 18, 17, 16 and 44 u, no artefacts at the packet borders (channel 349/350).
- The read-only test window sends only GET_PARA and one GET_SPECTRUM.

Driver (Connection/ARIS.py):
- The running state reported in spectrum packet 3 sets connection.running, so the
  spectrum is also polled when the device was started before this program.
- validCounts() falls back to the sum of the held spectrum when nothing was measured
  in this session, so the relative spectrum of an earlier measurement is shown.

Test window (Utility/ARISTest.py):
- Requests the spectrum held by the device once when it opens (read only).
- Species labels only on peaks that are there (no pile-up at y = 0 without data).
- Shutdown is only red while enabled (looked clickable in read-only mode).

Gas correction: dis.exe 2.6.16 was started briefly to check. It only loads the
pressure maps; neither the server sources nor the web frontend
(assets/index-*.js) read the gasCorrection entries, only an unused type
IGasCorrectionMap {massId: a, b, c, d} exists. The csv files are not delivered.

README TODOs: real-device test done, Init/Shutdown/range change still open,
other local ports, gas correction (ask D.I.S), 4th firmware byte, pressure only
while counting.

## v0.1.146 (2026-11-18)

**ARIS: direct UDP connection without dis.exe (driver + test window, not in the GUI yet)** (eb9dbc5)

The protocol of the D.I.S ARIS residual gas analyzer was taken from the TypeScript sources embedded in dis.exe 2.6.16
(udpClient.ts, device.ts, model.ts, window.ts, pressure.ts): UDP to 192.168.15.7:12888, local port 12888, big-endian,
replies start with 20 and the command byte. The firmware ramps the voltages, regulates the emission and shuts down on
Pirani over pressure itself; the host only sends the targets.

Connection/ARIS.py:
- ARISConfig: reads the manufacturer's device config (devcfg/ARIS_<serial>.json, not modified): device parameters with
  their factors, defaults, pressure range presets, pressure maps, species, mass calibration, config hash
- ARISConnection: non-blocking UDP (poll()), GET_PARA (monitors, status, error, counters; the hash of the device must
  match the config), GET_SPECTRUM (3 packets, 1024 channels), START (0,0,0,0,1 like dis.exe), STOP, CLEAR, INIT (13
  values in the order of the config), CHANGE_EMISSION (range change while initialized), SHUTDOWN (stop + shutdown);
  commands only in the states where dis.exe sends them; a clear error if the port is held by dis.exe
- ARISSession: measurement logic of dis.exe: single (stop after the duration) and continuous (spectrum averaged over the
  last seconds), count rate -> total pressure (pressure map of the range), averaged pressure, mass axis
  a*(t-b)^2+c, relative spectrum per mass unit, partial pressures (share of the counts in mass +-0.5 times the
  pressure), save as JSON
- selfTest(): init values for "Medium pressure" identical to the ones dis.exe logged on 2026-11-18 09:39, packet parsing,
  mass axis (channel 0 -> 0.376 u like windowFn2 of dis.exe)

Utility/ARISTest.py: test window like the web page: state, status/error texts, monitors (drift tube, extraction, CEM,
heating, emission, Pirani), count rates, pressure, range check, partial pressures, messages, spectrum per mass (species
labels) or per channel, log y. Read only by default (only GET_PARA, GET_SPECTRUM while counting), --control enables the
buttons, Init and Shutdown ask for confirmation (Init shows the SEM/drift tube voltages, emission and Pirani reading).
Closing it does not shut the ARIS down.

Tested against a fake ARIS on localhost (scratch): init/start arguments, emission change, single 3 s measurement, peak
at mass 28, partial pressures, save, continuous, stop, shutdown; the read-only window sent only GET_PARA. Not tested with
the real device yet (dis.exe was running and holds the port; nothing was sent to the ARIS).

README: ARIS TODOs; .gitignore: Log/aris/.

## v0.1.144 (2026-11-18)

**Pressure graphs green while the pressure falls; History fits reduced to 2000 points and run in a thread** (9fc1c9e)

Pressure panel (Utility/Layouts.py PressureSparkline, Config/GlobalConf.py):
- the small graph of the last minute is green while the pressure falls by more than pressure_trend_fall %/min
  (new preference, default 10, Preferences > Pressure), orange while it rises, blue otherwise; the tooltip says
  "(falling)"/"(rising)"; trendState() computes the trend once for the color and the tooltip; switched off together
  with pressure_trend_color

History fits hung the GUI with many points or data that the model does not describe: the fits try several start
values with up to 20 000 iterations each over all visible points, in the GUI thread, again with every auto update.
A power law on a week of noisy 2 s data (302 400 points) took 466 s and still failed.

Utility/PressureFit.py:
- reducePoints(): curves with more than MAX_FIT_POINTS = 2000 points are reduced to the means of equal time bins
  (empty bins left out) before all fits; the same case now takes 0.9 s and gives the right result (p_inf 1.00E-9, n 1.00)
- test(): long noisy curve, must take < 5 s

Windows/History.py:
- the fit runs in a daemon thread, the result comes back with the signal fitFinished
- only one fit at a time; a request during a running fit waits (only the newest, e.g. 3 auto updates -> 2 fits)
- the last fit stays drawn until the new one is done; another curve or model removes it right away and shows "fitting..."
- results of another curve/model and results after the fit was switched off are dropped
- tested offscreen with a 1.5 s fake model (updateFit returns at once, GUI timer kept running) and the power law on
  302 400 points (2.6 s in the background)

README: falling color, fit fix, TODOs for a fit time limit and threaded TOF histogram fits in the Analyse tab; the
removed ISEG TODO (by the user) is kept removed.

## v0.1.142 (2026-11-18)

**README: camera stalls solved (soak run 4: 6 d 21 h without a stall), TODO updates** (956e535)

Soak run 4 with the defaults of v0.1.140 (10 stream buffers, 35 fps limit) ran from 2026-11-10 11:19 to 11-17 08:50:
19.2 million images, 0 stalls, none lost. Together with run 3 about 8 days without a stall, compared to one every
~3.4 h with 3 buffers at 98 fps.

README TODOs:
- cause of the camera stalls found, findings of the lab PC removed (USB power saving / low supply voltage were not the cause)
- soak run 4 done; new: check the GUI live image for a few days, optionally find out which of the two changes fixed it
- new: remove the simulated CoboldPC

## v0.1.140 (2026-11-10)

**Camera: 10 stream buffers and a 35 fps frame rate limit by default (no stalls in the 24 h soak test)** (1cdbd2b)

Soak test results (Utility/CameraSoak.py, same CameraConnection and 30 ms interval as the live image):
- 3 buffers (harvesters default), camera at 98 fps: 2 stalls in 6.7 h (after 87 s and 4 h 21 min). The camera kept
  answering, but the stream counters froze with all buffers queued to the driver; a restart of the acquisition
  recovered within 6 s.
- 10 buffers, 35 fps limit: 0 stalls in 24 h (2.77 million images, none lost or incomplete, 54 instead of 153 MB/s on
  the USB, about 170 instead of 4000 dropped images per minute).

Connection/Camera.py:
- CameraConnection.num_buffers = 10 and frame_rate_limit = 35 fps by default (None restores the backend behaviour)
- setExposure()/getExposureRange() lift the frame rate limit while they set/read the exposure, since the limit also caps
  the exposure time at 1/35 s; tested on the camera while streaming: range 4 us..30 s, 50 ms and 200 ms set
  correctly (resulting 20 and 5 fps), the limit is 35 fps again afterwards

README: soak results, run 4 with the new defaults, preferences for buffers/frame rate, odd incomplete counter.

## v0.1.138 (2026-11-06)

**Camera: options for the number of stream buffers and a frame rate limit; soak test does not crash anymore** (f97c0e7)

First soak result: a stall after 87 s of live image. The camera still answers (temperature, uptime readable), but the
stream stops: started/delivered frame counters frozen, all 3 announced buffers queued to the driver, none delivered,
no lost or incomplete frames; a restart of the acquisition recovered it within 6 s. harvesters announces only 3
buffers (the minimum) while the camera runs at 98 fps and 2/3 of the frames are dropped (NewestOnly), so both are
tested next.

Connection/Camera.py: CameraConnection.num_buffers (stream buffers, None = backend default: harvesters 3) and
CameraConnection.frame_rate_limit (AcquisitionFrameRateEnable/AcquisitionFrameRate, None = no limit), setFrameRateLimit()
for both backends. Defaults unchanged until the soak test shows what helps.

Utility/CameraSoak.py:
- --buffers N and --frame-rate F (0 = no limit) for the experiments, shown in the window title and the start event
- the soak process crashed after 18 min (Windows Error Reporting: Qt6Core.dll c0000409 = PyQt aborts on an exception in
  a slot): status.json could not be replaced while the watcher read it (PermissionError on Windows) -> ignored, written
  again 2 s later; exceptions in slots and threads are logged as events instead of aborting; faulthandler writes the
  stacks of all threads to crash.txt on crashes in C code

README: TODO with the first results.

Tested: fake camera stalls (restart/reconnect/retries), stuck detection: ALL OK; soak restarted 2026-11-06 09:54.

## v0.1.136 (2026-11-06)

**Camera soak test outside of the GUI to find the cause of the stalls** (8fd691d)

The camera stopped sending images after many hours of live image (2026-10-28, 10-29 for 13 h, 11-05); the automatic
restart/reconnect of v0.1.101 was never tested with a real stall. A small separate program runs the live image for
days and records everything around a stall.

Utility/CameraSoak.py (python -m Utility.CameraSoak [--interval 0.03] [--folder Log/camera_soak] [--camera id]):
- the same CameraConnection as the GUI, one image every 30 ms (DefaultParams.camera_live_interval) in a thread
- window: image, running time, LIVE/NO IMAGE, frames, fps, age of the last image, stalls, which recovery worked,
  last stall, camera state, running camera call, events
- stall = 3 failed images in a row: logged with the error, traceback, camera state at the first failure and now
  (temperature, supply voltage/current, link speed/throughput, device uptime, stream counters delivered/dropped/lost/
  incomplete/buffers) and the process state (memory, threads); recovery steps restart acquisition (3), reconnect (6),
  reconnect after 5 s pause (10), then reconnect every 30 s; "recovered" says after how long and by which step
- files: soak.log, events.jsonl, stats.csv (state every minute), status.json (every 2 s, heartbeat for a watcher),
  stall_<n>.flag, stuck_<t>.flag + tracebacks.txt (a camera call longer than 30 s: stacks of all threads; the window
  blocked for 20 s: faulthandler dump)

.gitignore: Log/camera_soak/.
README: TODOs (findings on the lab PC: USB selective suspend on, hub power saving on, 4.60-4.66 V supply at the camera,
driver/firmware versions; Mono8/Mono16 difference between the backends).

Tested: fake camera with stalls cured by reconnect, by restart and only by the retries, stall flags, status.json,
stuck call detection with tracebacks: ALL OK. Real camera: running since 2026-11-06 09:34 (33.7 fps).

## v0.1.134 (2026-11-06)

**History: Laser-style switches, at least two y labels, values at the right with auto update, collapsible selection, time presets** (178f740)

Utility/Layouts.py:
- IndicatorLedButton (all on/off switches with a label, e.g. History, Camera, Electrometer, Analyse, Oscilloscope)
  now uses the LedButton of the Laser panel: ring that is highlighted when the mouse is over the led or the label,
  pointing hand cursor. Clicks are handled by the widget, so a click on the label toggles too (exactly once; the led
  itself ignores the click).
- LedButton.setHighlighted() for the ring highlight from the parent.
- ValueAxisItem (left axis of every TimeCanvas): pyqtgraph only shows decades and 2..9 x decade ticks on a log axis,
  so zoomed into less than such a step there was no label at all. If fewer than two ticks are visible, round values
  (1/2/5 x 10^n apart, niceTicks()) are added and labeled with as many digits as needed (e.g. 2.4·10⁻⁸); decades keep
  the pyqtgraph notation. Same for the (rare) linear case.
- DateTimeEdit(presets=True): small menu button with Now, An hour ago, A day ago, A week ago, A month ago, A year ago
  (calendar month/year).

Windows/History.py:
- Auto update: "last ... min" field (1 min .. 1 week, remembered in the settings, applied immediately while running);
  the current value of every curve (with unit, color of the curve) is shown at its right end inside the plot, labels
  that would overlap are moved apart; removed when the auto update is switched off.
- "Curves" button hides/shows the selection (shown at start), hidden the plot gets the space; the splitter sizes are
  only stored while the selection is shown.
- "Select all"/"Deselect all" commented out (space, hardly used).
- Less space: switch rows and time fields without inner margins, small layout spacing/margins (between the update and
  fit rows and below the file path).
- Start/end time with presets; the "now" button of the end time is replaced by the presets (Now).

README: TODOs.

Tested (offscreen, scratch database, no device): niceTicks, log axis 2.1e-8..2.9e-8 gives 4 labels 2.2·10⁻⁸..2.8·10⁻⁸,
decade labels unchanged, wide ranges unchanged; led switch toggles once on led and on label click, hand cursor;
presets (week, year); screenshots of the History tab (log-y zoomed, auto update with value label and hidden
selection); GUI startup test: ALL OK.

## v0.1.132 (2026-11-06)

**PSU/EBIS: channels can be renamed in the panels, the script editor lists them for channel arguments** (1bd2834)

The channel names of the PSU (MCP Front/Back, Anode, Cathode LSD, Focus LSD) were hardcoded, the EBIS names came from
DefaultParams; scripts only use numbers, and for the EBIS the numbers of scripts are the physical MICC channels
(Cathode 0, Repeller 1, DT1 2, DT2 3, DT3 4, heating 10), which is easy to get wrong.

Config/GlobalConf.py: getChannelNames(device, defaults) / setChannelName(device, index, name) (settings group
channel_names/<device>/<index>, empty = default again); GlobalConf.device_channels = {device: {script channel: name}},
filled by the panels.

Utility/ChannelRows.py: VoltageChannelRow(rename=callback): double-click on the name calls it (tooltip says so);
setName() changes label and all tooltips (also of the current limit row, CurrentLimitRow.setName);
askChannelName() dialog (shows the channel number of scripts and the default).

Windows/PSU.py, Windows/EBIS.py: names from the settings, renameChannel() (double-click), stored, rows updated,
device_channels updated (EBIS mapped to the MICC channels + "Cathode heating"); EBIS also renames the headers of the
potential difference table and uses the names in its warnings. The database columns do not depend on the names.

Utility/ScriptEditor.py: inside "DEVICE:function(" at a parameter whose name contains "channel" (e.g. voltageSet,
measureVoltage) the list of the channels with names is shown (also right after choosing the function from the
completion, after "," and while typing digits, filtered by the typed digits); other parameters and devices without
names show nothing.

README: Scripts section (channel list), TODOs.

Tested (no device): rename PSU channel (label, tooltips, limit row, registry), cancel, double-click, empty = default,
stored for a new panel; EBIS registry with MICC numbers, rename updates the difference table; editor lists 4 PSU
channels after "PSU:voltageSet(", nothing for the voltage argument, EBIS list incl. 10, filter by "1", insertion;
background connect, EBIS differences, editor, script, hang tests and GUI startup test: ALL OK.

## v0.1.131 (2026-11-06)

**Script editor: Tab/Shift+Tab for selected lines, Ctrl+/ comments, find/replace; file changed outside is noticed** (15a6de6)

Utility/ScriptEditor.py (ScriptEditor):
- Tab with a selection over several lines indents all of them by one tab, Shift+Tab removes one level (a tab or up
  to two spaces) of the selected lines or of the current line; empty lines stay empty, one undo step, the lines stay
  selected; a selection that ends at the start of a line does not include that line; Tab inside one line still
  inserts a tab
- Ctrl+/ (also Ctrl+Shift+7 and Ctrl+# for keyboard layouts where "/" is Shift+7) comments the selected lines out
  ("#" after the indentation, like the commented scans of the example) or removes the "#" if all non-empty selected
  lines are comments
- Ctrl+F / Ctrl+H emit find_requested(selected text, replace)
- new FindReplaceBar: find field (Enter next, Shift+Enter previous, the first match is selected while typing), match
  case, replace field, Replace (current match, then the next), All (one undo step, number replaced), number of
  matches (field red without match), wraps around, Escape/x closes it and gives the focus back to the editor

Windows/Scripts.py:
- the find bar below the editor
- the open script file is checked every second (modification time, then content): changed outside of the program
  and the editor has no unsaved changes -> reloaded (cursor line and scroll position kept, status bar, log); with
  unsaved changes a dialog asks: Reload (changes in the editor are lost) or Keep (default; the next save, e.g. Run,
  overwrites the file; not asked again for this change); a file that was only touched (same content) or deleted is
  ignored; the program's own saves are not changes outside

README: editor paragraph in the Scripts section, TODOs.

Tested: indent/unindent with tabs and spaces, selection ending at a line start, undo, Tab without selection, comment
in/out/mixed, Ctrl+Shift+7; find from the selection, match counts with/without case, replace all + undo, replace,
no match; file changed outside with unchanged editor (reloaded), touched only, Keep (kept, not asked again, save
overwrites), Reload, own save, deleted file; screenshot; script tests of v0.1.106/116 (step count of the example 72),
example script: ALL OK.

## v0.1.130 (2026-11-06)

**ISEG: MICC user calibration commands (connection only, no GUI)** (b64552e)

Connection/ISEG.py, the "# TODO: implement MICC user calibration commands" is done after the iseg SCPI Programmers
Guide (2023-10-12, table 20 "SCPI commands for MICC user calibration", MICC firmware 4.xx):
- Get (also for several channels like the other read functions): systemUserVoltageNominalGet, systemUserVoltageLimitGet,
  systemUserCurrentNominalGet, systemUserCurrentLimitGet (units removed), systemUserEPUGet,
  systemUserCalibrationActiveGet (bool), systemUserSerialGet, systemUserIdentificationGet (chip ID)
- Set (one channel): systemUserVoltageNominalSet, systemUserVoltageLimitSet, systemUserCurrentNominalSet,
  systemUserCurrentLimitSet, systemUserEPUSet, systemUserCalibrationActiveSet, systemUserSerialSet,
  systemUserCalibrationWrite (stores PERMANENTLY in the flash), systemUserCalibrationLoad (discards changes)
- the device only accepts Set/Write/Load in configuration mode (systemUserConfigurationSet(<serial number>)), so they
  query :SYSTEM:USER:CONFIG? first and raise ValueError without sending anything if the mode is off
- iseg recommends its tool "iseg Micc Config"; nothing of this is used by the GUI (as requested), the functions are
  available via CommandServer/scripts (function reference regenerated)

Scripts/example.lsd: commented read-only line EBIS:systemUserVoltageNominalGet(0);EBIS:systemUserCalibrationActiveGet(0).
README: TODOs.

Tested with a fake serial layer (no device): every command string as in the guide (values in the format of the
other set commands), answers with units parsed, several channels, outside configuration mode only the query of the
mode is sent and ValueError raised; example script test: ALL OK.

## v0.1.129 (2026-11-06)

**Laser: state changes as events, fault/warning history and connections in the panel** (cd4ee09)

Windows/Laser.py:
- changes of the system state, shutter, pulsing and key switch are logged as events (History tab, log):
  system_state ("System state: Standby -> Starting", value = state number), shutter_opened/shutter_closed,
  pulsing_on/pulsing_off, key_on/key_off; all changes are seen (GUI, scripts, CommandServer or at the laser itself)
  because the polled readings are compared; the first reading after connecting is only remembered (reset() clears
  the known states)
- Faults group: new row "History..." button + LED + text of the connections of the laser (?SESSIONS, read every 10
  updates): e.g. "2 connections, control: USB"; the LED is red and the event foreign_control is logged once if
  another connection than this program has the control (a stale USB session of the Coherent software can block
  commands)

New Windows/LaserHistory.py:
- LaserHistoryDialog: tabs "Fault history" (?FH), "Warning history" (?WH) and "Connections" (?SESSIONS) with the
  number of entries, read via the threaded connection (only queries, nothing is changed), Refresh button, errors
  are shown below the tables
- sessionsSummary(sessions): text and "another connection has the control"

Scripts/example.lsd: LASER:fhGet();LASER:sessionsGet() (read only).
README: TODOs.

Tested with a fake Monaco (no telnet, no laser, only queries; FACK of the connect is the only command): first
reading without events, shutter/pulsing/system state/key changes give the events in the right order, system state
texts, foreign control LED/event once, history dialog shows 2 faults, 0 warnings, 2 connections, "Read at"; after
reconnecting no change events; screenshots of dialog and panel; laser fault test, example script, GUI startup
test: ALL OK.

## v0.1.128 (2026-11-06)

**Hanging devices are detected and reconnected, closing a connection never freezes the GUI** (ffc76fc)

A device that stops answering without an error (a read that blocks, a driver that never returns) was not noticed: the
panel showed an old reading age, but the connection stayed "connected" and nothing reconnected it. Worse,
ThreadedConnection.close() waited in a loop without a limit for the worker, so disconnecting such a device froze the
GUI.

Connection/Threaded.py:
- ConnectionWorker: busy_since/busy_call of the running call; an abandoned worker that returns after all does not
  emit its result (the ThreadedConnection and its signals may be deleted: this raised RuntimeError in the thread)
- ThreadedConnection: a timer (1 s, GUI thread) checks the running call: longer than hangTime() =
  DefaultParams.device_hang_time (60 s, preferences "General", 0 = off) or longer if the connection expects it
  (method _hangTime(name, args, kwargs) of the connection class) -> error in the log, event `device_hanging` with the
  call and its duration, the worker is abandoned (ends when the call returns, result ignored), the connection is
  closed in a background thread (closing the port usually ends the blocked read), connection_aborted_function is
  called = the panel reconnects like after a lost connection (all panels with auto reconnect)
- without connection_aborted_function (Cobold): only reported once per call, the worker keeps waiting
- close() waits at most close_timeout = 5 s, then the worker is abandoned and an error says which call is running
- the global thread pool gets one more thread for every abandoned worker and when a new worker would find no free
  thread (workers run as long as their connection, a full pool only queued them)
- errors/results of an abandoned worker are ignored (debug log)

Connection classes: KeithleyPAmeterConnection._hangTime (readAverage/readAll: reading timeout + 10 s, e.g. 2500
readings at NPLC 10), CameraConnection._hangTime (grabImage/captureImage: 2 x image timeout + 10 s, scales with the
exposure). With "_" they are not CommandServer functions.

Config: DefaultParams.device_hang_time = 60 s (editable). README: TODOs.

Tested with fake connections (no device): a call that blocks until the port is closed is detected after 1-2 s
(limit 1 s), the connection is closed, the aborted function called, the event logged, the late result ignored and
close() returns at once; a call that the connection expects to take 3 s is not a hang; close() of a worker in a 4 s
call returns after the close timeout; without aborted function only reported once and the late result arrives; PSU
panel with a fake ISEG whose measureVoltage hangs: event, connection lost, auto reconnect starts, GUI timer gaps
< 0.07 s; background connect, camera stall, beam log, laser fault, power meter driver tests, GUI startup test: ALL OK.

## v0.1.127 (2026-11-06)

**GUI watchdog: logs a blocked GUI thread with the place in the code; TLPMx/LucidControl release the GIL** (b1bbb5f)

The camera library (genicam) kept the Python GIL while it waited for an image, which froze the GUI for hours. The other
libraries of the threaded connections were checked, and blocks of the GUI thread are now logged.

Check of the libraries:
- TLPMx (Thorlabs power meter): ctypes `cdll` functions release the GIL during the call (only `PyDLL` keeps it)
- LucidControl (pressure ADC): pyserial on Windows waits with ReadFile/GetOverlappedResult/WaitForSingleObject via
  ctypes `WinDLL`, which releases the GIL as well
- tested: a blocking ctypes call (kernel32 Sleep 1.5 s) and a WaitForSingleObject on an event that is never set (what
  serialwin32 does while it waits for data) in a worker thread: the 20 ms timer of the GUI kept running (max gap
  32 ms); no device or serial port was opened

New Utility/GuiWatchdog.py (GuiWatchdog):
- a QTimer in the GUI thread sets a heartbeat every 100 ms, a background thread checks it; if the GUI thread did not
  run its events for longer than the limit, the stack of the GUI thread is taken while it is blocked
- when the block is over one warning is logged: duration and the last 8 frames of the GUI thread ("GUI thread was
  at: ..."); if the watchdog thread could not run during the block (a library kept the GIL) the warning says so
- stop() logs a summary (number of blocks, longest)
- DefaultParams.gui_block_warning = 0.5 s (preferences, group "General", 0 = off)

Windows/Main.py: the watchdog starts 5 s after the window (the startup is slow on purpose: database, connections)
and is stopped at the start of closing (closing takes a while, not a block to report).

README: TODOs.

Tested: block of 0.8 s in the GUI thread logged once with the blocking function in the stack, 0.3 s not logged;
the two blocking calls in worker threads above do not block the GUI; a C call that keeps the GIL (PyDLL Sleep 0.9 s
in a worker) is logged without stack and with the hint; summary; limit 0 = off; GUI startup test: ALL OK.

## v0.1.126 (2026-11-06)

**Camera: beam file of every n-th image and optional raw images** (3b37be1)

The beam file wrote one row per image (about 30 rows/s with the live image). For long measurements a lower rate is
wanted, and sometimes the images themselves.

Connection/Camera.py:
- startBeamLog(name='beam', folder='', every=1, save_images=False): every = only every n-th image is logged (images
  are counted from the start, also the skipped ones; every < 1 is refused); save_images = the raw values of every
  logged image are saved as NPY into the folder <name>_<date>_<time> next to the CSV (file <frame>.npy, 7 digits)
- new CSV columns: frame (number of the image since the start) and image (file name of the raw image, empty if not
  saved): time, datetime, frame, x_px, y_px, fwhm_x_px, fwhm_y_px, maximum, saturation_percent, image
- getBeamLog() also returns seen, every and image_folder

Windows/Camera.py:
- new row below the switches: "Beam file: every" spin box (1 ... 10000, with the expected rows/s in the tooltip),
  ". image" and switch "Raw images" (disk space warning in the tooltip: 2.6 MB per 1.3 MP image); both are remembered
  (settings camera_beam_every / camera_beam_images) and used when the beam file is switched on in the panel, scripts
  pass their own
- the tooltip of "Beam file" shows the running log: file, logged/seen images, every n, folder of the raw images;
  the event beam_log_started says every n and the raw image folder

Scripts/example.lsd: CAMERA:startBeamLog('example',every=2) with the explanation of every/save_images.
README: camera paragraph, TODOs. COMMANDSERVER.md: reference regenerated.

Tested with the simulated camera (real CameraConnection, only the hardware access replaced): every=3 with raw
images logs frames 0, 3, 6, 9 of 10, NPY files have the shape/dtype/values of the images, every=0 is refused;
panel: options stored, switch with every 2 + raw images starts the log with these options and shows them in the
tooltip; the tests of v0.1.120 (script starts/stops the live image, closing stops the log), example script, GUI
startup test: ALL OK.

## v0.1.125 (2026-11-06)

**Scripts: data elements and units of the answers in the results CSV (Keithley mean, std, n as columns)** (45ccc20)

The results CSV of a script had one number per answer (`value` = first number). For ELECTROMETER:readAverage the
standard deviation and the number of readings were only in the answer text "(mean, std, n)".

Connection classes can describe their answers with a class attribute
`result_elements = {function: ((name, unit), ...)}`:
- KeithleyPAmeterConnection: readAverage (mean A, std A, n), readCurrent / getLastData (current A), readValue,
  getCurrentRange (A), getNPLC (PLC)
- MixedPressureConnection: getPressure (pressure mbar), getPressureAll (gauge_0..3 mbar)
- ISEGConnection (PSU/EBIS): measureVoltage (V), measureCurrent (A), readVoltage / readCurrent (set values)

Utility/ScriptEditor.py: ScriptCatalog.resultElements(device, function) reads them from the connection class.

Socket/ScriptServer.py:
- new argument result_elements (callable (device, function) -> elements or None)
- columns: time_s, step, command, state, answer, value, unit, elements and value_2, value_3, ... only as many as the
  functions of the script need (found when the script is parsed, also calls in VAR/WAIT_UNTIL)
- known answers: value = first element, unit of the first element, elements = e.g. "mean [A], std [A], n", every
  further element in value_2, value_3; numbers are taken with nan/inf (an overflowed average "(nan, nan, 0)" gives
  nan, nan, 0 instead of value = 0 as before for the value column); error answers stay empty
- resultColumns(elements, answer_text) as a function (tested without socket)

Windows/Scripts.py passes the catalog of the editor, so runs from the Scripts tab get the columns.

Scripts/example.lsd: ELECTROMETER:readAverage(5) in section 3 with the explanation of the columns, section 11
(results) describes the new columns. README: script results paragraph and TODOs.

Tested: resultColumns (nan, namedtuple text, unknown), catalog lookup, runs against a fake CommandServer with/without
elements (header with value_2/value_3 only when needed, mean/std/n columns, pressure unit, commands without elements
empty, VAR call, overflow with nan); script tests of v0.1.106/116 (conditions, editor, save) and the example script
(72 steps, readAverage added to the allowed read functions): ALL OK.

## v0.1.124 (2026-11-06)

**EBIS: potential differences table in the EBIS panel, soft limit explained, README TODOs cleaned up** (91859fc)

The table of the allowed potential differences between Cathode, Drift Tube 1-3 and Repeller was only reachable in
Settings > Preferences. It is now the last group box of the EBIS panel ("Potential Differences", below the pressure
interlock; the panel scrolls).

Utility/PotentialDifferences.py:
- PotentialDifferenceTable: signal `edited` (checkbox switched or a cell edited by the user, not when the program
  fills the cells), setValues(enabled, limits) to show other values, setNames(names) for the headers/tooltips (for
  renamed channels later), the explanation text ends with a configurable sentence (when the values are used);
  limits() does not emit edited while it colors invalid cells, inf/nan are invalid
- new PotentialDifferenceDialog: the same table with Cancel/Save, opened by "Edit limits..." of the warning when a
  voltage exceeds a limit (the voltage is checked again afterwards, as before)

Windows/EBIS.py:
- group "Potential Differences": every change is stored immediately (GlobalConf.updateEBISDifferences, logged); if a
  cell is invalid nothing is stored (otherwise that pair would have no limit at all) and a red text below the table
  says so, the stored limits stay in use
- "Edit limits..." opens PotentialDifferenceDialog instead of the preferences, its result is stored and shown in the
  panel table
- tooltips of the pressure interlock: the soft limit is explained (median of the readings of the last "Soft duration"
  seconds, checked every update interval = trips if the pressure is above the limit for more than half of that time,
  spikes are ignored, latched until Re-arm, example with numbers, usually lower than the hard limit with a higher
  current), the hard limit (first single reading above it), soft current and soft duration (the check starts after a
  full window, also after a reconnect or Re-arm)

Windows/Settings.py: the EBIS table, the `section` argument and the texts about it removed; the info text says where
the table is now.

README: TODOs cleaned up by the user (removed items), the EBIS item updated, soft limit tooltip added.

Tested (no device): table in the panel shows the stored limits, an edited cell is stored at once, an invalid cell
stores nothing and shows the red text, emptying it clears the text, switching the check off is stored and greys out
the table, setValues stores nothing, renaming the headers; warning -> Edit limits -> dialog -> stored, shown in the
panel and checked again; preferences dialog without the table; screenshot of the panel; GUI startup test: ALL OK.

## v0.1.122 (2026-11-05)

**README: descriptions of the features of v0.1.111 - v0.1.120** (518f7e9)

(v0.1.121 is the merge on the branch "oscilloscope".)

The TODO list was up to date, but the descriptive part of the README did not mention several new features yet.
Added to the installation section:
- package check at every start (message box with the pip command, warnings for wrong versions)
- Thorlabs TLPMX driver needed for the power meter, "No driver" without it
- camera: "Beam file" / CAMERA:startBeamLog, stopBeamLog, getBeamLog, and CAMERA:captureImage
- pressure panel: small graph of the last minute (orange while rising, preferences), click shows the History
- background connect of PSU, EBIS, Electrometer and Power Meter
- laser chiller pressure in psi (no unit in the Monaco manual)
(Scripts, Database and the TODOs were updated with the features already.)

README: TODOs updated.

## v0.1.120 (2026-11-05)

**Camera: beam of every image into a file, CAMERA commands for scripts** (1d82830)

"Log beam" stores one value per logging interval in the database. For measurements the beam of every image is
needed, switched on and off by scripts.

Connection/Camera.py (CameraConnection):
- startBeamLog(name='beam', folder=''): opens <folder or Images/beam>/<name>_<date>_<time>.csv (columns time,
  datetime, x_px, y_px, fwhm_x_px, fwhm_y_px (empty without beam), maximum, saturation_percent), returns the path;
  a running log is stopped first
- every image of grabImage (live image, single images, captureImage) is written while the log runs (beam statistics
  in the worker thread, the row is flushed; a write error stops the log)
- stopBeamLog() -> {'file', 'images'}, getBeamLog() -> {'active', 'file', 'images'}, isBeamLogging(); close() stops
  the log
- all of them are available as CAMERA:... commands for scripts and the CommandServer (reference regenerated)

Windows/Camera.py: switch "Beam file" (starts/stops the log, the tooltip shows the file and the number of images);
a timer shows the state of the log also if a script started it, starts the live image while the log is active (only
if it was not running) and stops it again with the log; events beam_log_started / beam_log_stopped.

Scripts/example.lsd: startBeamLog('example'), WAIT 2, getBeamLog(), stopBeamLog() in section 3.

Tested with a simulated camera (the real CameraConnection, only the hardware access replaced, spot moving 1 px per
image): 6 rows for 5 images + captureImage, centroid steps of 1 px, nothing written after the stop; panel: a log
started via the threaded connection (like a script) starts the live image (about 30 images in 1.5 s), stop stops it,
events; the panel switch with live already running leaves it running; camera stall/capture tests, example script
(70 steps, run against a fake server), Scripts tab test, GUI startup test: ALL OK.

README: TODOs updated. COMMANDSERVER.md: function reference regenerated.

## v0.1.119 (2026-11-05)

**PSU, EBIS and Electrometer connect in the background** (ef29d91)

Only the power meter connected in the background so far. PSU and EBIS (ISEG: serial port, echo detection,
identification) and the Electrometer (Keithley: serial port, identification) opened the port in the GUI thread, so the
GUI hung while connecting, at startup and at every reconnect attempt of a missing device.

New Utility/BackgroundConnect.py: mixin BackgroundConnect for device panels:
- openInBackground(connection, port, messagebox, finished, failed): connection.open() in a background thread,
  connect button, port list and refresh disabled meanwhile ("Connecting..." if the panel has a status label); the
  result goes to finished/failed in the GUI thread, a failed connection is closed
- finishBackgroundConnect(): for closeEvent: waits for a connection that is being opened (max. 15 s) and closes it;
  a late result after closing only closes the connection (no access to deleted widgets)

Windows/PSU.py, Windows/EBIS.py, Windows/Electrometer.py: connect() starts the background open (ignored while one is
running); connectFinished/connectFailed contain the former success/error code; manualConnect logs the result when it
arrives (logManualResult); reconnect() only starts an attempt and returns False, a success stops the reconnecting
(auto_reconnect.reconnected(), like the power meter); closing during connecting remembers the port.

Tested with fake connections that take 1 s to open (no device, no serial port): the button returns at once and the
GUI keeps running (timer ticks during the open), connected/connect_failed events, message box on failure, connection
closed after failure/disconnect, reconnect attempt returns at once and connects later, closing while connecting closes
the new connection; interlock self-test and GUI startup test: ALL OK.

README: TODOs updated.

## v0.1.118 (2026-11-05)

**Laser: chiller pressure in psi, colour from the limits of the laser** (b43b45d)

The chiller pressure was shown in bar with the target "middle of the limits" and a fixed deviation of 5 (two TODOs).

Checked the Coherent Monaco IR operator's manual (1297688, downloaded to the scratchpad, table 7-2 RS-232 commands):
?CHP/?CHPH/?CHPL are only described as "chiller pressure / maximum / minimum pressure", without a unit, and there is
no pressure set point. The laser reports 20 with the limits 3 and 35. Bar is impossible for the coolant loop of the
approved chillers (Termotek P307 / SMC HRR012, pumps of a few bar); psi fits (20 psi = 1.4 bar).

Windows/Laser.py: unit psi, the tooltip shows the value in psi and bar, the note that the unit is not documented and
the limits of the laser; the colour uses the middle of the limits of the laser as reference and half of the range as
deviation (green in the middle, red at the limits; before: red already 5 away from the middle while the LED was
still green). The TODOs are removed.
DB/db.py (docstring) and the preferences texts of the chiller pressure limits say psi.

Tested: GUI startup test, DisplayLabel with the new deviation.

README: TODOs updated.

## v0.1.117 (2026-11-05)

**Pressure: click on the small graph shows the gauge in the History tab, orange line while rising** (bd17725)

Utility/Layouts.py, PressureSparkline:
- clicked signal (left click), pointing hand cursor, hint in the tooltip
- trend(): change in % per minute from a straight line through log10(pressure) over the shown readings (robust
  against noise; None with less than 5 readings or less than a quarter of the minute)
- the line (and the dot of the last reading) is orange while the trend is above DefaultParams.pressure_trend_rise,
  if DefaultParams.pressure_trend_color is on; the tooltip shows the trend and "(rising)"

Config/GlobalConf.py: pressure_trend_color (true) and pressure_trend_rise (10 %/min), editable in the preferences
(new group "Pressure").

Windows/Pressure.py: PressureVBoxLayout.history_requested(name), emitted by the graph of every gauge (ADC and RS485).
Windows/History.py: showName(table, name, start, end, log_y): selects only this curve (all others deselected), stops
the auto update, sets the range and the log-y axis and updates the preview; False if the name is not in the list.
Windows/Main.py: showPressureHistory(): last hour of the gauge with log-y in the History tab, brings the main window to
the front (the pressure panel may be popped out); a gauge without logged pressures only gives a status bar message.

Tested: trend of a rising (+12.7 %/min, orange pixels), a noisy flat, a falling and a too short series, switching the
color off, click signal; main window on a scratch DB: click on the PITBUL graph selects only PITBUL in the History
tab with one hour and log-y, an unknown name changes nothing; sparkline, preferences and GUI startup tests: ALL OK.

README: TODOs updated.

## v0.1.116 (2026-11-05)

**Scripts: WAIT_UNTIL conditions and variables from device answers** (60e4eea)

Until now every value of a script was known before the start (the steps are built when the script is parsed), so a
script could not wait for a pressure or use a measured value. Both work now; the waiting is done by reading the
device again and again.

Socket/ScriptServer.py:
- WAIT_UNTIL DEVICE:function(...) <comparison> <value> [TIMEOUT <s>] [EVERY <s>] [CONTINUE] (options in any order):
  the worker sends the call every EVERY seconds (default: TIME, at least 0.1 s) and compares the first number of the
  answer (< <= > >= == !=, True/False = 1/0) with the value (placeholders, variables and math allowed). Every
  reading is a row in the results CSV. An error answer counts as "not yet". After TIMEOUT the script stops (row
  STOPPED with the reason, event script_stopped), with CONTINUE it goes on. Without TIMEOUT it waits until Stop.
  The steps after the wait are planned from its end (no burst of steps to catch up). A WAIT_UNTIL step takes no
  planned time; the planned duration says "+ n WAIT_UNTIL".
- VAR <name> = DEVICE:function(...): a step that sends the call when the script runs and stores the first number of
  the answer (or the text) as $name. It can be used in later commands (math in the arguments is calculated when they
  are sent, e.g. PSU:voltageSet(1,$i*1E12)), in PRINT and in WAIT_UNTIL. An error answer stops the script (the
  variable would have no value). Using it as loop value, range or WAIT time, before it is defined or with an
  indented block gives a clear error while editing.
- dry run checks the calls of WAIT_UNTIL/VAR = as well (variables from devices as numbers)
- error messages mention WAIT_UNTIL and "VAR <name> = DEVICE:function(...)"

Utility/ScriptEditor.py: statement WAIT_UNTIL with documentation (completion, tooltip), VAR documentation extended;
the device call in WAIT_UNTIL and "VAR <name> = <call>" lines is highlighted, checked (unknown functions/wrong
arguments underlined, listed below the editor) and has the function tooltip; TIMEOUT/EVERY/CONTINUE highlighted.

Windows/Scripts.py: info "... + n WAIT_UNTIL", a script that stopped by itself shows "Stopped (see output)" with the
reason as tooltip and logs the event script_stopped instead of script_finished.

Scripts/example.lsd: new section 9 (WAIT_UNTIL with CONTINUE, true at once with gauges, goes on after 3 s without)
and 10 (VAR p = PRESSURE:getPressure(0), PRINT and WAIT_UNTIL with $p*10; stops there if the gauges are not
connected, it is the last active part), commented scans with a voltage from a measured value and waiting for the
vacuum before a ramp; section numbers of results/scans updated.

README (script language, TODOs) and COMMANDSERVER.md ("Scripts or direct commands?") updated.

Tested: parser (conditions, options, errors, loops with WAIT_UNTIL, runtime variables), runs against a fake
CommandServer (pressure below the limit at the 3rd reading every 0.2 s, variable math 2.5e-12*1E12+1 = 3.5, timeout
stops before the next command, CONTINUE goes on, error answer of VAR stops), editor checks/underline, example script
(parser, catalog, run against a fake server, 66 steps), Scripts tab tests, GUI startup test: ALL OK.

## v0.1.115 (2026-11-05)

**Database: delete the old pressure tables after checking every reading** (f8de91e)

The old tables Pressure and PressureRS485 (one column per gauge) were copied to PressureReadings at the migration
(v0.1.85) and are not used anymore, but they stayed in the file.

DB/db.py:
- legacyPressureTables(): old pressure tables that still exist
- checkLegacyPressure(): read-only check that every reading of the old tables is in PressureReadings: per column
  (gauge) the (time, pressure) pairs of the old table (0 = NULL, columns without a name only rows with a reading,
  exactly like the migration) are counted against the rows of that gauge in the time range of the old table,
  duplicates included; the report lists the missing readings per column; without the migration entry in
  DatabaseInfo nothing is compared and the check fails
- deleteLegacyPressure(): BEGIN, the same check with the transaction's cursor, DROP TABLE only if nothing is missing,
  entry legacy_pressure_deleted in DatabaseInfo, COMMIT; any problem rolls back (nothing deleted); event
  "legacy_pressure_deleted" with the row counts; the labels of the old tables are kept
- interruptLegacyPressure(): stops a running check/delete from another thread (a delete is rolled back)

New Windows/LegacyPressure.py: dialog "Delete old pressure tables": explanation, copy from before the migration
(backup folder), Check (background, about a minute, logging continues), Delete only after a passed check and a
question (default No), result with the hint that the file only gets smaller with a backup + restore (button
"Backups..." opens the backups dialog).

Windows/Main.py: menu Database > "Delete old pressure tables..." (only visible while the tables exist); closing the
program stops a running check/delete, the backups dialog waits until it is finished.

Tested only on scratch copies of DB/backup/Laserlab_before_pressure_migration_2026-11-02 (unpacked into the
scratchpad, the live database was not opened):
- migration, check: 66,076,697 rows of Pressure, 0 of PressureRS485, nothing missing (about 45 s)
- one deleted reading and one changed value in PressureReadings are found (1 missing), deleteLegacyPressure refuses
  and the tables stay; after putting the reading back the delete works, DatabaseInfo/Events entries written
- a thread inserting every 0.5 s during check + drop + commit waited at most 0.13 s (GUI logging not blocked)
- after the delete the database opens normally (no migration needed); a backup is 1.35 GB instead of 2.06 GB
- dialog offscreen: stopped check, passed check, "No" deletes nothing, delete, backups button

README: database section and TODOs updated.

## v0.1.114 (2026-11-05)

**Monitor tab: connection rows like the Control tab** (b693165)

The connection rows of the Monitor tab looked different from the Control tab (PSU, EBIS, Pressure, Delay stage):
the Power Meter used two lines ("Connection and Status" with the status text, the selection below), the Electrometer
and the Camera had a "Not connected" text between the LED and the selection, the camera row was spread over the
whole width (LED in the middle, selection on the right) with an extra line "Camera backend: harvesters".

Utility/Layouts.py: new ConnectionStatusLabel: status text of a connection row that is hidden for "Connected" and
"Not connected" (the LED says that) and only shown if it says more ("Connecting...", "No driver"); text() still
returns the status, so the existing code and tests are unchanged.

Windows/PowerMeter.py, Windows/Electrometer.py, Windows/Camera.py: one left-aligned row like the Control tab:
Connection, LED, device, connect, refresh, (status), age of the last reading; group box "Connection".
The camera backend is shown as tooltip of the row; the line with the installation hint stays visible if no backend
is installed.

Tested: screenshots of the Control and the Monitor tab (scratch DB, no device connected), power meter without driver
("No driver" still shown), camera stall/recovery and captureImage tests, GUI startup test: ALL OK.

README: TODOs updated.

## v0.1.113 (2026-11-05)

**Startup check of the installed packages instead of a traceback** (e065335)

New Utility/Requirements.py (standard library only, so it works even without PyQt6):
- reads the packages and version specifiers from requirements.txt (comments, options and markers are skipped)
- imports every package (PyQt6 as PyQt6.QtWidgets, pyserial as serial; duckdb first like main.py does) and sorts the
  result into: missing (not installed), broken (installed, but the import fails, e.g. "DLL load failed") and wrong
  version (>=, <, ==, !=, ~= checked without the packaging module)
- optional packages (harvesters for the camera) are only warnings
- report(): if a required package is missing or broken, the problem and the pip command that installs it
  (with the version specifier, --force-reinstall for broken ones, with the python of the venv) are printed and shown
  in a Windows message box; returns False so the program does not start
- python -m Utility.Requirements prints the result of the installed packages

main.py: runs the check before duckdb/PyQt6/the GUI are imported and exits with code 1 if a required package is
missing; version warnings and missing optional packages are logged as warnings after the logging is set up.

Tested: parsing, version comparison, a missing package, a broken package (fake module raising "DLL load failed"),
a too old version, a missing optional package, main.py in a subprocess with a missing package (exit code 1, message
with the pip command, no traceback), main.py with the installed packages (no problem), the check takes about 0.1 s
on top of the imports that happen anyway.

README: TODOs updated.

## v0.1.112 (2026-11-05)

**Power Meter: missing Thorlabs driver explained once, panel shows "No driver"** (b343236)

Without the Thorlabs driver the startup only printed the error 'path to dll "TLPMX_64.dll" could not be found'
(once for the search and again for the connection to the last port), without saying what it means.

Connection/TLPMx.py:
- new DriverNotFoundError (subclass of FileNotFoundError, so old except clauses still catch it), raised if the dll
  is in none of the IVI folders
- DRIVER_HINT: what a missing driver means: the Power Meter panel cannot search or connect power meters, all other
  devices work normally, install the Thorlabs "Optical Power Monitor" software (contains the TLPMX driver) and press
  refresh
- getResources() passes the DriverNotFoundError to the caller instead of logging it as error

Windows/PowerMeter.py:
- showDriverMissing(): logs the explanation once as warning, status "No driver" with the explanation as tooltip,
  combobox entry "No driver", refresh button stays enabled (tries again)
- search failed / connection failed with DriverNotFoundError: no error line per attempt, automatic reconnect stopped,
  a message box only for a connection started by the user (explains the driver instead of "refresh the list first")
- a later successful search (driver installed) clears the state and logs "the Thorlabs driver was found"

Tested: panel offscreen with the dll paths redirected to an empty folder and a stored last port: one warning, status
and combobox "No driver", refresh again without a second warning, manual connect shows the driver message box.

README: TODOs updated.

## v0.1.111 (2026-11-05)

**Script editor: tabs as wide as two spaces** (e7c6b12)

(v0.1.109 and v0.1.110 are on the branch "oscilloscope".)

Utility/ScriptEditor.py: the indentation of the script blocks (tab characters) was shown with the Qt default tab
width of 80 px (about 7 characters). ScriptEditor sets the tab stop distance to the width of two spaces of its font
(class attribute tab_width = 2) and updates it when the font changes (changeEvent FontChange). The files still
contain tab characters, the script syntax is unchanged.

Tested: offscreen editor (tab = 2 x width of a space, also after a font change).

README: TODOs updated.

## v0.1.108 (2026-11-05)

**Preferences: IP address of the laser with 4 fields** (c3cdd8d)

(v0.1.107 is the merge on the branch "oscilloscope".)

Utility/Layouts.py: new IPv4Edit, four fields 0-255 like the IP dialog of the laser; text()/setText() use "a.b.c.d",
so it replaces a QLineEdit where needed.
Windows/Settings.py (Preferences): parameters that are an IPv4 address (tuple of 4 numbers, now the laser IP) are
edited with IPv4Edit instead of a text field; storing, checking and "Restore defaults" are unchanged.

Tested: preferences with a scratch settings file (laser IP shown with 4 fields, changed, saved as "169.254.21.152",
loaded again), GUI startup test: ALL OK.

README: TODOs updated.

## v0.1.106 (2026-11-05)

**Pressure move buttons next to the pressure, simpler camera live button, Scripts tab saves only edited scripts** (5c2fc87)

(v0.1.105 is the oscilloscope on the branch "oscilloscope".)

Pressure: the up/down buttons are in the line of the pressure (right of it), the small graph of the last minute gets
the free width in the button line. Height of the gauge box unchanged (126 px), minimum width +21 px (264 -> 285 px
with the real font: the label keeps the room for the widest value "8.8888 x 10^-10 mbar").

Camera (wish of the user, too much): the "LIVE" badge on the image and the red frame/bold text of the live button are
removed. The live state is shown by the icon of the button only: green play "Start live" / red stop "Stop live";
the single image button stays disabled while live.

Scripts tab (bug): the editor saved its script on every close/switch/run, also if it was not edited. The GUI that ran
since 2026-11-04 overwrote Scripts/example.lsd at its shutdown (09:01:30) with its old copy and removed the
CAMERA:captureImage lines of v0.1.103 (restored from git). Now only edited scripts are saved (QTextDocument
isModified, reset after loading and saving).

Tested: script save (unchanged editor keeps a file changed outside, edited script saved), screenshots of the gauge box
with the real font, camera stall/capture tests, example script test, Scripts tab test (step count 62 since
v0.1.103), GUI startup test: ALL OK.

README: TODOs updated and extended.

## v0.1.104 (2026-11-05)

**Pressure: small graph of the last minute in every gauge box** (62f2f41)

Utility/Layouts.py: new PressureSparkline widget
- time axis fixed to now - 60 s .. now (moves on with a shared 1 s repaint timer, also without new readings), so a
  gauge that stops answering is visible as a line that runs out to the left
- logarithmic pressure axis scaled to the values of the minute, at least 0.2 decades (noise is not blown up), no axes
  and no labels; the latest reading is a dot; readings 0/None/nan are gaps
- tooltip: min, max and last pressure of the minute
- expanding width with a small size hint (40 px), so it only takes the free space
PressureWidget: optional history graph, every setPressure adds the reading (setInputRange does not add a point).

Windows/Pressure.py: the graph sits in the free space between the buttons (rename, remove, degas) and the move
buttons, as high as the buttons (instead of the stretch). The size of the gauge box and the font of the pressure are
unchanged (checked: sizeHint/minimumSizeHint 407x127 with and without the graph). PressureVBoxLayout.loadHistory(db)
fills the graphs at start with the readings of the last minute from the database (read only, errors only logged);
called in Windows/Main.py after the Control tab is created.

Tested (no devices): gauge box size unchanged, 60 readings with 2 gaps, tooltip min/max, old readings drop out of the
window, screenshot, prefill from a scratch copy of a scratch database (not the real one), broken database only
logged. GUI startup test: ALL OK.

README: TODOs updated and extended.

## v0.1.103 (2026-11-05)

**Camera: capture a single image in scripts (CAMERA:captureImage)** (c307459)

Connection/Camera.py:
- captureImage(name='script', fresh=True, folder=''): takes one image, saves it as
  <folder or Images>/<name>_<YYYYmmdd_HHMMSS_fff>.png (8 bit, for viewing) and .npy (raw values) and answers
  {'x', 'y', 'fwhm_x', 'fwhm_y' (px, nan without beam), 'maximum', 'saturation' (%), 'file'}; the value of the
  script results (first number) is the centroid x. fresh discards an image that was already waiting in the camera
  (live image running), so the image is taken after the command. Unsafe characters of the name become "_", so e.g.
  'rl_%1_rr_%2' of a scan works.
- saveImageFiles(image, base): shared by the Save button and captureImage (QImage works outside the GUI thread); a
  dot in the name (rl_23.5) no longer cuts the file name (no with_suffix)
- IMAGE_FOLDER: the image folder independent of the working directory

Windows/Camera.py: images of captureImage are shown in the panel (result signal of the worker), unless the live image
runs (it shows the next image anyway).

Scripts/example.lsd: CAMERA:captureImage('example') in section 3 (all devices), and the commented laser scan stores an
image per RF level/repetition rate.

COMMANDSERVER.md: captureImage in the table of reading commands, the grabImage pitfall points to captureImage,
function reference regenerated (also restartAcquisition and the grabImage docstring of v0.1.101).

Tested (no camera): captureImage with a fake image source (fresh discards one image, centroid/FWHM, PNG+NPY with a
dot in the name, unsafe name), the same through a real CommandServer on a free port (not 6969) like a script, the
panel shows the captured image (not while live, invalid results ignored); script editor check of the new lines;
example script run against fake devices (captureImage added to the allowed functions: it only writes files); stall
test and GUI startup test: ALL OK.

README: TODOs updated and extended. Memory: the example script is extended with every new device/function.

## v0.1.102 (2026-11-05)

**Camera: live state visible at a glance (icons, LIVE badge)** (9fa9916)

Camera panel:
- live button: green play icon "Start live" / red stop icon "Stop live" with a red frame and bold text while the live
  image runs
- badge in the top left corner of the image while live: red "● LIVE 28.5 fps" with a blinking dot (blinks every
  0.5 s, so a frozen GUI is visible too); orange "LIVE - no image for 5 s" if the camera sends no new image (stall)
- single image button with a camera icon, disabled while live (it would only take the next live image)
- save button with a save icon
- new Lucide icons icons/camera.svg and icons/save.svg (monochrome, follow the dark theme like the other icons)
- start/stop/reset of the live image go through showLiveState, so the button, the badge and the single image button
  always match the live timer

Tested offscreen with a fake camera class (no camera): stopped, live and stalled screenshots, single image button
disabled while live, badge hidden after stop. Stall test of v0.1.101 and GUI startup test: ALL OK.

README: TODOs updated and extended (shortcut for live, frame counter).

## v0.1.101 (2026-11-05)

**Camera: no GUI lag and automatic recovery when the camera stops sending images** (ed5da56)

Log analysis: the camera stopped sending images several times while the live image was running (2026-10-28 12:00,
2026-10-29 19:49 until the next morning = 13 h, 2026-11-05 07:51 until the manual reconnect at 08:02). It never
recovered by itself: every ~2 s "Camera: TimeoutException" + "invalid image" (27,000 lines). Only a manual
disconnect/connect helped.

Cause of the GUI lag: harvesters' fetch() loops over genicam's update_event_data(1 ms), and the genicam module
(_gentl.pyd) never releases the GIL (no PyEval_SaveThread in it). So while the worker waits for an image the GUI
thread hardly gets the GIL; a stalled camera did this for 2 s, again and again (the next request starts right after
the timeout). Long exposures had the same effect in normal live mode.

Connection/Camera.py:
- grabImage polls with try_fetch(timeout=1 ms) (PySpin: GetNextImage(1)) and sleeps 5 ms in between, which releases
  the GIL; raises TimeoutError after the timeout
- the timeout scales with the exposure (2 x exposure + 1 s, at least 2 s), a long exposure is no timeout anymore
- restartAcquisition(): stop + start of the acquisition

Windows/Camera.py: failed images in a row are counted
- 3: the acquisition is restarted (event "stalled")
- 6: the camera is reconnected, the live image continues (event "reconnect")
- after 2 reconnects without an image in between: the live image is stopped (event "live_stopped"), no endless
  reconnects
- an image after a stall: event "recovered"; a lost connection also resumes the live image after the auto reconnect
- "invalid image" is only logged for the first failed image of a series
- toggleLive split into startLive/stopLive

Tested with a fake camera class (no camera): polling releases the GIL (another thread keeps running during a 0.3 s
timeout), timeout from exposure, restart heals -> stalled + recovered, restart does not help -> reconnect with live
continuing, permanent stall -> 2 reconnects then live stopped, live restartable.

README: recovery described, TODOs (find the cause of the stalls: USB power saving etc., other libraries holding the
GIL, GUI-blocked watchdog).

## v0.1.100 (2026-11-04)

**Laser faults and warnings as events, rrSet unit in Hz** (013c78a)

Laser panel: the active faults and warnings (read every update interval for the fault table) are compared with the
previous reading, new and cleared codes are logged as events (source "Laser", value = code):
- fault: "Fault 16: Baseplate temperature", warning: "Warning 500: Relative humidity"
- fault_cleared / warning_cleared: "Fault 16 cleared: Baseplate temperature"
- faults_acknowledged: the Clear button was pressed
A manual connect acknowledges the faults (FACK) to initialize the fault table, so they would be gone before the first
reading: now the faults are read and logged right before the FACK (same worker queue, so the order is kept). After a
lost connection the known faults are kept, so a fault that is still there is not logged again and one that is gone
meanwhile is logged as cleared. Faults are red lines in the History (warnings and other events orange).

Monaco: rrSet docstring "Sets the output repetition rate in Hz" (change by the user, checked): rrSet computes the
divisor RRD = MRR * 1000 / repetition_rate, MRR of ?SET is in kHz, so repetition_rate is in Hz; ?RR (rrGet) is in Hz too
and the Laser panel shows the set rate as MRR * 1000 / RRD in Hz. The function reference in COMMANDSERVER.md is
regenerated.

Tested with a fake Monaco class (no telnet, no laser; only queries and FACK, any other command would be recorded and
fail the test): fault at connect logged before FACK, cleared afterwards, new fault + warning, unchanged reading -> no
event, warning cleared, Clear button, invalid answers ignored. GUI startup test: ALL OK.

README: TODOs updated and extended.

## v0.1.99 (2026-11-04)

**Events for CommandServer clients, event labels in the History are no longer cut off** (8e4e778)

CommandServer: every client connection is logged as event (source "CommandServer"):
- client_connected: "Client 127.0.0.1:50312 connected (1 connected)", value = connected clients
- client_disconnected: "... disconnected after 0.3 s and 2 commands", value = number of commands
The events are emitted in the thread of the client and logged in the GUI thread (Qt signal), because the database is
used there. Connections of the Scripts tab are not logged (the Scripts tab logs start/end of the script): the
ScriptServer binds its socket before connecting and registers its local port in ScriptServer.client_ports, so the
CommandServer knows it already when it accepts the connection (no race). The port is removed when the socket is closed
(finish, stop, failed connect).

History: the labels of the event lines started at 95 % of the height and ran upwards out of the plot, only 2-3 letters
were visible (e.g. "Scri", "EBI"). Now the end of the label is at the top and the text runs downwards inside the plot.
Checked with a screenshot of a scratch database: all labels are inside the plot (before: all cut).

COMMANDSERVER.md: connections are logged, keep one connection open for many commands.
README: TODOs updated and extended.

Tested with a real CommandServer and a fake device on a free port (not the one of the running GUI), events to a list:
external client -> connected/disconnected with 2 commands, logged in the GUI thread; a script of the ScriptServer -> no
client events; failed script connect -> port removed; plain socket without commands -> logged. Earlier tests and the
GUI startup test: ALL OK.

## v0.1.98 (2026-11-03)

**Camera: logging of the beam position (crosshair) with the switch "Log beam"** (2c0fe3d)

Camera panel: new switch "Log beam" next to "Crosshair" (off at every start, so nothing is logged by default).
While it is on, the beam of the latest image is stored in the database at every logging interval:
centroid x/y (the position of the crosshair), FWHM x/y in pixels, maximum pixel value and saturated pixels in %.
- Only new images are logged: if no image arrived within 2 logging intervals (at least 2 s), e.g. live image stopped,
  the old image is not stored again. Without a beam the centroid and FWHM are NULL (a gap in the History).
- Switching it on/off is logged as event (logging_started/logging_stopped), so it is marked in the History plots.

Database: new table "Camera" (Time, Centroid_X, Centroid_Y, FWHM_X, FWHM_Y, Maximum, Saturation) with labels
("Camera Centroid X" [px], ...). Additive only: it is created at the next start, the other tables are not changed.
It is the last table, so the History tab shows it as new group "Camera".

Tested with a copy of an old scratch database (not the live database) and synthetic images (no camera): table created,
all other tables unchanged (checksums), centroid/FWHM of a Gaussian correct, no beam -> NULL, logging off/stale image ->
nothing, events, History query. GUI startup test and earlier tests: ALL OK.

README: camera logging described, TODOs updated and extended.

## v0.1.97 (2026-11-03)

**CommandServer documentation for other programs, client, fix of a GUI crash** (eb81243)

COMMANDSERVER.md (new): complete documentation of the CommandServer, so other programs (and an AI assistant) can use
the devices without reading the code:
- quick start, connection (host/port/preferences, no authentication, other PCs), protocol (request, answer
  "STATE:text", the states 0-4 with real example answers, timing, framing: one command at a time, no end marker),
  arguments (Python literals only, no math, keyword arguments, enums as numbers, PSU channel notations),
  devices and their panels, common reading commands and commands that change something (laser start/shutter only
  if a person asks), the GUI checks that are not applied, clients in Python/PowerShell/other languages, rules and
  pitfalls (timeouts, never call open/close/read/write, grabImage), scripts vs. direct commands.
- Function reference of all 745 functions (signature and description of every device, the EBIS refers to the PSU),
  generated from the connection classes by "python -m Utility.CommandServerDoc" between two markers, low level
  functions (open, close, read, write, query, ...) are marked "Do not call".

Socket/CommandClient.py (new, standard library only, can be copied): CommandClient with query() -> (state, answer),
value() -> parsed Python value (also tuples with nan/inf) or CommandError, isConnected(), timeout (the connection is
closed after a timeout, so a late answer is not taken as the next one), long answers in several packets.

Socket/CommandServer.py:
- Fix: the answer of a device comes later in the GUI thread. If the client was already gone (timeout, aborted script),
  sendall raised an exception in a Qt slot and PyQt terminated the whole GUI. Now it is logged as a warning.
- The parse error (state 3) showed the text "function_call" instead of the command.

Tested with a real CommandServer and fake devices on a free port (no device, not the server of the running GUI):
all states and the example answers of the documentation, list/tuple/nan/None answers, keyword arguments, math and
missing brackets (state 3), "PSU\n", wrong arguments, a 100 kB answer, timeout and reconnect, the plain socket example
and the PowerShell example of the documentation. Before the fix the test process died at the late answer, now ALL OK.
The generator is idempotent. Earlier tests and the GUI startup test: ALL OK.

Correction of v0.1.95: wrong arguments were not silent before, the CommandServer answers them with state 1; the
editor check finds them before the run.

README: section "CommandServer" with the link, TODOs updated and extended.

## v0.1.96 (2026-11-03)

**Events for manual connects and scripts, Scripts tab keeps its file after a run** (88971f8)

Events (table Events, marked in the History plots):
- Connection button of every panel (PSU, EBIS, Laser, Pressure, Power Meter, Electrometer, Delay stage, Camera):
  "connected" (Connected by the user), "disconnected" (Disconnected by the user), "connect_failed" (Connecting
  failed, started by the user). Source is the name of the panel like for the lost connections.
  Utility/AutoReconnect.py: logManual(was_connected, connected) and logManualResult(connected) for the power meter,
  which connects in the background (only logged if the user started it, not for reconnect attempts).
- Scripts: "script_start" (name, steps, planned duration, results file; value = steps), "script_finished" and
  "script_aborted" (with the real duration as value, the abort with the step), "script_start_failed" (e.g. the
  CommandServer is not reachable).

Fix in the Scripts tab (Windows/Scripts.py, since v0.1.35): saveScript() also cleared the file of the editor. Run saves
the script first, so every results file was named "script_<date>_<time>.csv" instead of "<script>_..." and changes
made in the editor after a run were not saved anymore when another script was selected or the GUI was closed.
Now the editor keeps its file; editScript() clears it only after saving (so a script that can not be loaded does
not overwrite the previous file with the empty editor).

Tested without devices and without database (events go to a list): logManual/logManualResult, manualConnect of the
PSU and the Power Meter panel with replaced connect functions (nothing was opened), script start/finish, abort, failed
start against a fake CommandServer on an own port (the CommandServer of the GUI was not used). Results file named
after the script, editing after a run is saved when switching, a deleted script does not overwrite the previous one.
Older tests (argument check/dry run, example run) and the GUI startup test: ALL OK.

README: TODOs updated and extended.

## v0.1.95 (2026-11-03)

**Scripts: check of the arguments and dry run** (44a8521)

Argument check (Utility/ScriptEditor.py):
- The arguments of every call are compared with the signature of the function (without self), like Python would do it
  when the CommandServer calls the function: missing arguments (PSU:voltageSet(5) misses the voltage), too many
  arguments, unknown keyword arguments, missing brackets (PSU:measureVoltage). Placeholders and variables (%, %1, $u)
  and math count as one value. Calls that can not be parsed are left to the parser/CommandServer as before.
- Before, such a command was sent and failed in the worker thread of the device; the script did not see the error.
- The call is underlined in red in the editor, hovering shows the reason and the documentation of the function, the
  info label next to Run shows the first problem (all in its tooltip).
- New: CommandPart, splitCommand() (";" inside brackets or strings is kept, like the parser), commandParts(),
  argumentError(), ScriptCatalog.checkCall() for a command as it is sent; ScriptFunction has the signature object.

Dry run (Windows/Scripts.py, Socket/ScriptServer.py):
- New button "Dry run" (icon list-checks, tooltip) next to Run: lists every step with its number, planned start time
  (h:mm:ss.s) and the commands exactly as they would be sent, nothing is sent. Every command is checked with
  checkCall(), problems are marked with "^" and counted; at the end the planned end and the number of problems.
- Only the first 10000 steps are listed and checked (a script can have up to a million steps).
- If the script has a syntax error, the error is shown instead. Disabled while a script runs.
- dryRun() and formatClock() in Socket/ScriptServer.py (no GUI needed).

Tested in scratch folders (nothing sent, no device): 17 cases of the check (missing/too many/unknown keyword/brackets,
placeholders, variables, math, several commands, strings with ";" and ":"), the example has no problems (also the
commented scans except the disabled COBOLD), dry run of the example (61 steps, 1:02) and of a faulty script
(3 problems), 20000 steps with the limit, underline position, tooltip, button states, screenshot. Example run test
and GUI startup test: ALL OK.

README: argument check and dry run documented, TODOs updated and extended.

## v0.1.94 (2026-11-03)

**Camera: no more "GenTL producer does not implement ..." messages at startup** (ef3cd55)

Every time harvesters opens the Spinnaker GenTL producer (listing the cameras at startup, connecting), the genicam module
wrote 5 red lines to the console: "GenTL producer does not implement DSAnnounceCompositeBuffer / DSGetNumFlows /
DSGetFlowInfo / DSGetNumBufferSegments / DSGetBufferSegmentInfo". They are harmless: the Spinnaker producer has no
optional GenTL 1.6 functions for multi-part buffers, which are not used here.

They are written directly to the stderr of the process by the C++ code of genicam (_gentl.pyd), not via Python, so
they can not be filtered with logging or warnings.

Connection/Camera.py: new context manager hiddenProducerMessages(): while harvesters opens the producer
(Harvester.update() in listCameras() and CameraConnection.open()) the stderr of the process (file descriptor 2)
is redirected to a temporary file. Afterwards these lines are logged once at debug level, any other output is
written to stderr again (nothing else is lost). Without stderr (e.g. pythonw) nothing is changed.

Tested: only the GenTL producer was opened (no camera): the 5 lines are not shown anymore and are in the debug log,
another message on stderr in the same time is still shown. GUI startup test with scratch settings and database: ALL OK.

README: TODOs updated.

## v0.1.93 (2026-11-02)

**Scripts: new example with all features, button to open the output folder** (d89235d)

Scripts/example.lsd rewritten, it shows all features of the script language in numbered sections:
PRINT, WAIT (one step, seconds, values, variables, math), commands, several commands in one step, value lists, ranges (also downwards), math in the arguments,
nested loops with %1 and %2, ranges that depend on the outer loop, VAR as variable and as loop, results files.
- All active lines only read values (61 steps, about 1 min), so it can simply be run. A device that is not connected only answers with an error.
- The last section has scans that change something, commented out: PSU ramp with electrometer, 2D scan, EBIS with power meter, laser RF level and
  repetition rate, delay scan with one list mode file per delay. No shutter, laser start or output on commands. It says that the EBIS potential differences are not checked for scripts.

Scripts tab (Windows/Scripts.py): icon button next to the output folder, with tooltip. It opens the output folder in the file explorer and creates it
if it does not exist yet (before the first run). It also works while a script runs.

Socket/ScriptServer.py: the sample in main() still used the nonexistent LASER:rfSet, now rlSet.

Tested in a scratch folder: the example parses, all functions exist in the device catalog, only an explicit list of reading functions is sent, and every step was compared with the comments of the example.
A complete run against a fake server on its own port sent exactly the expected commands and wrote CSV and log (the CommandServer of the running GUI was not used, no device was used). With
the "#" removed, all scans parse and all functions exist (only COBOLD is reported, it is disabled). Button: default folder, other folder, folder that can not be created, enabled during a run.

README: example and button documented, DELAY added to the devices, TODOs updated and extended.

## v0.1.92 (2026-11-02)

**Pressure: small buttons to move the gauges up and down in the panel** (8d33a7e)

Windows/Pressure.py:
- Every gauge has two small stacked arrow buttons at the right end of its row of buttons. They are half as high as the other buttons, so the group box
  does not get higher or wider (measured: 260 x 122 with and without them, the panel has the same size).
- The list is one order over all gauges, so ADC and RS485 gauges can be mixed. With several columns the gauges follow the same order.
- The top gauge can not move up, the last one can not move down.
- New gauges are added at the end. A removed gauge keeps its place if it is added again and nothing was moved in between.
- Only the display order changes: database, names, EBIS interlock and logging are not affected.

Config/GlobalConf.py: the order is stored as list of the gauge ids (pressure_gauge_order).
icons: chevron-up.svg, chevron-down.svg (Lucide).

Tested with the real Windows style on a scratch database and scratch settings, nothing was connected: sizes with and without the buttons, clicks across ADC and RS485
gauges, enabled state at both ends, 2 columns, remove and add, order after a restart. Startup test passes.

README: TODOs updated and extended.

## v0.1.91 (2026-11-02)

**History: Min/Max band works with the logarithmic y-axis** (8e39356)

History (Windows/History.py):
- The Min/Max band was wrong with Log-y: FillBetweenItem kept the linear values while its edges switched to the logarithm, so the band
  collapsed to y = 0, far away from the curves, both when switching to Log-y and when loading data with Log-y on.
- The band is now one path drawn in the coordinates of the plot and is drawn again when the axis changes (button or context menu of the plot).
- Gaps of the data have no band anymore (it was filled across them).
- Log-y and values <= 0 (e.g. the electrometer current): the band ends at the smallest value that can be shown, buckets without a positive value have no band.
- Invisible edges keep the band in the automatic y-range, so spikes above the curve stay visible.

Backup (DB/backup.py):
- A restore checks the free disk space next to the database, where the file is written, and not in the backup folder.

Tested on a scratch database with spikes, a gap and negative values: linear, switching to Log-y, loading with Log-y on, back to linear, Min/Max off and on,
context menu of the plot; the band has the expected values in every case and the screenshots look right. Backup and startup checks pass.

README: TODOs updated.

## v0.1.90 (2026-11-02)

**One pressure table for all gauges, no fixed names and no fixed number of gauges** (8d86024)

Database (DB/db.py):
- New table PressureReadings (Time, Gauge, Pressure), shown as "Pressure" in the History tab. One row per reading instead of one column per
  gauge, so any number of gauges and any kind of connection work without changing the table. Gauge is a stable id of where the gauge
  is connected ("ADC 1", "RS485 3"); names stay labels in the Labels table with their periods, as before.
- insertPressure(dict of id: pressure) and getPressure(id, ...) replace the functions with fixed columns. PressureRS485Table is removed.
- New table DatabaseInfo stores that the migration is done.

Migration at the first start (DB.migratePressure), the old tables Pressure and PressureRS485 are not changed:
- Before: the database is closed and copied to DB/backup/before_pressure_migration_<date>_<time>, the copy is read completely (checksums). Without a
  good copy (e.g. no disk space) there is no migration.
- PITBUL, LSD, ESD, Prevac -> ADC 1-4, GaugeNN -> RS485 N, with all names and their times. A pressure of 0 meant "no reading" and is copied as NULL.
- One transaction, every gauge is compared with a hash over time and pressure of all rows. On any error nothing is changed, a message is shown, new
  readings are logged normally, and it is tried again at the next start.
- Time for the 1.4 GB database: about 17 s including the copy. The file grows by about 0.6 GB because the old tables stay.

Behaviour:
- ADC gauges without a reading are logged as NULL instead of 0, removed gauges are not logged anymore. Averages in the History are not pulled down by
  zeros anymore and the curve shows a gap.
- The same name on an ADC gauge and an RS485 gauge is one curve in the History (e.g. a chamber whose gauge moved to the bus).
- The History has one "Pressure" group instead of two.
- Pressure gauge names dialog lists the gauges of the panel and of the database instead of a fixed list.
- The addresses 1-16 are now a property of the RS485 gauges (Windows/Pressure.py), not of the database.
- Restoring a backup from before this version moves its pressure data as well (no second copy, the backup still exists).

Tested on scratch copies of the backup of 2.11.2026 with an added RS485 table (the live database was not opened): content of every gauge
identical (hash), old tables unchanged, names and periods, gap from NULL, no disk space, error inside the transaction with rollback and retry
without duplicated labels, no second migration, unknown gauge ids, History with buckets/envelope/export (30 days in 0.06 s, as fast as before), logging from the panel,
names dialog, restore of an old backup, new empty database. Startup test passes.

README: database section rewritten, TODOs updated and extended.

## v0.1.89 (2026-11-02)

**Database backups and restore (menu Database > Backups...)** (b1e6a75)

Backup (DB/backup.py, DatabaseBackup):
- Made while the program is running and logging: DuckDB copies a consistent state into a new file (ATTACH + COPY FROM
  DATABASE) in a background thread. A plain file copy of a database in use could be damaged, so it is not used.
- Stored in DB/backup/ as <database>_<date>_<time>.duckdb, optionally as .duckdb.zip. Unfinished files end in ".part" and are
  removed on failure or cancel, so every file in the list is complete.
- Every backup is checked before it gets its final name: it is opened read-only, all data of all tables is read (DuckDB verifies
  the checksums of all blocks) and the number of rows is compared to the database.
- Refused if there is not enough free disk space.
- Time for the 1.4 GB database: 9 s plain (1.26 GB), 57 s as zip (0.80 GB).

Restore:
- First part in the background, the database in use is not touched: copies/unpacks the backup next to the database as
  ".restore" and checks it the same way (readable, checksums, contains the tables of this program).
- Second part (quick, in the GUI thread): closes the database, MOVES the current database into the backup folder as
  before_restore_<date>_<time>_<name>, puts the prepared file in place and opens it. Nothing is deleted: the previous
  database is listed like any other backup and can be restored again.
- If the restored file can not be used (e.g. wrong columns), the previous database is put back and used again.
- No restart needed: the labels are stored again and a "restored" event is logged.
- Backups in subfolders of DB/backup (e.g. the manual DB/backup/2.11.2026/laserlab.duckdb) are listed as well.

GUI (Windows/DatabaseBackups.py): list of backups, Create backup, As zip file, Restore... (asks first), Cancel, Open folder. The dialog can
be closed while a backup runs. Closing the program during a backup asks first, and the unfinished backup is removed.

DB/db.py: DB.connect() split from __init__, so the same DB object is used after a restore.
.gitignore: DB/backup/ is not committed.

Tested on scratch copies of the backup of 2.11.2026 only (the live database was not opened): backup while another thread inserts every
50 ms (all inserts worked), all tables of the copy identical (hash over all columns), cancel during copying and during unpacking,
random file / foreign database / file with damaged blocks are refused, restore from zip (row logged after the backup is gone and still in the
moved database), wrong columns put the previous database back, dialog with worker thread.

README: backups documented, TODOs updated and extended.

## v0.1.88 (2026-11-02)

**Pressure: 5 significant digits** (b7779c6)

- PressureWidget shows 5 significant digits (1.2346 x 10^-8 mbar instead of 1.23 x 10^-8 mbar). The minimum width of the
  label in the gauge box is measured with the longer text, so the box does not change its width with the pressure.
- Same for the pressure in the Degas question, the pressure line of the EBIS interlock and the measured pressure in the
  interlock trip messages (the limits stay as they are entered).
- Display only, the database already stores the full value (FLOAT).

Tested with the real Windows style on a scratch database: all gauges and the Control tab fit, nothing was connected.

README: TODO updated (also contains the new TODOs for the pressure table and the backups).

## v0.1.87 (2026-11-01)

**Delay stage: panel with delay in ps, calibration, A4988 driver and firmware in the project; virtual camera removed** (f683a46)

Delay stage panel (Windows/DelayStage.py, below the PSU in the Control tab):
- Delay relative to the zero time in ps and slide position in mm, leds for motor, moving and limit switches, Stop.
- Set zero (asks before replacing a zero time), go to zero, fixed moves +-0.01/0.1/1/10/100/1000 ps (buttons smaller than a
  step are off), move by, go to, speed, acceleration, step size. Settings are stored and sent on connecting.
- Limit switches are only shown while the motor is on. Connecting never switches the motor on, disconnecting and closing the
  GUI stop it and switch it off.
- The panel shows if the zero time is missing because the Arduino restarted.
- CommandServer device DELAY for scripts (moveTime, moveToTime, getTime, ... in ps), table DelayStage in the database with the
  delay, values in the measurement metadata. Databases with the column Position of the first version are tolerated
  (Tables.legacy_columns), the column stays untouched.

Driver (Connection/AdjustableDelayStage.py):
- StepperDriver describes a driver board (name, microstepping modes, position unit of the firmware), A4988 is the default of
  AdjustableDelayStage without a selection in the GUI. The step size only offers the modes of the board, setMode refuses others.
- Delay from the lead of the screw and the path factor (preferences): 1.5 mm per rotation, 3 mm laser path = 10.007 ps.
- Port opened without DTR so the Arduino does not restart, waits for it if it does. Wrong devices get no motor commands.
- Commands return the answer of the firmware ("OK" or "ERR ..."), help reads all lines, limit switch names LIMIT1/LIMIT2
  (normally closed switches: a disconnected wire counts as activated).

Calibration (Windows/DelayStageCalibration.py, menu Settings > Delay stage calibration...):
- Takes out the play of the screw, moves a known number of steps (150 mm = 100 rotations by default), the measured distance
  gives the lead, which is stored and used immediately. A move stopped early does not count, closing the dialog stops the move.
- DefaultParams.saveOverride stores one value without changing the others.

Firmware (Firmware/IR_delay_stage_A4988/IR_delay_stage_A4988.ino, moved into the project):
- Fixed: no acceleration ramp at the start of a move, braking too early in coarse step sizes, endless move around a target between
  two steps (MOVE ZERO after changing the step size), crash on MOVE without argument, division by zero with SPEED 0.
- New: STATUS ZEROED. Speed and acceleration are in 1/16 steps in every mode.

Others:
- Threaded connections: a worker closed before it started ended never (connect and disconnect right away).
- Camera: virtual camera removed, auto levels off by default, the color scale covers the range of the camera.
- Port lists of Delay Stage, Power Meter, Electrometer and Camera show "None" if nothing is available, like the other panels.

README: section "Delay stage", TODOs updated and extended.

Tested with a simulated firmware and a simulated camera (temporary settings and database). The firmware compiles for an Uno.
Not tested: the changed firmware and the panel on the real stage, the calibration with a real measurement, a real camera.

## v0.1.86 (2026-11-01)

**Control tab fits on one screen, icon buttons centered, history per pressure gauge name** (08ef1b6)

Control tab (Windows/Control.py, Utility/Layouts.py):
- Panels are never wider than their content (VBoxTitleLayout fit_content), except PSU, which gets the free space.
  Pressure has a fixed width. Widths are fitted on startup and on every resize until a divider is dragged.
- Overflow reduces PSU, EBIS and Laser equally, Pressure stays fixed.

PSU, EBIS, Laser (Utility/ChannelRows.py, Windows/PSU.py, EBIS.py, Laser.py):
- Current limits are part of the channel rows (no Limits groups), Advanced Settings groups removed, ramp speed in Potentials.
- LedButton: leds are the on/off buttons of channels, heating, shutter and pulsing (the state shown is read back from the device).
- PSU "Voltages" renamed to "Potentials", "Not connected" text removed in PSU/EBIS, EBIS interlock and Laser labels more compact.

Icon buttons (Utility/Layouts.py):
- ConnectButton: plug icon to connect, unplug icon to disconnect, in all device panels.
- IconButton: square button with the icon exactly in the center, for all icon-only buttons. The Windows 11 style draws
  the icon at a fixed distance from the left edge, so the button paints the icon itself; the size of the icon follows
  the free space in device pixels (also exact at 150 % display scale).

Pressure panel (Windows/Pressure.py):
- Gauge cards: digit on the left; pressure, type and icon buttons (rename, remove, degas) on the right. The pressure
  label reserves its widest text, so the width stays stable. Degas button is red while running.

History per gauge name (DB/db.py, Windows/History.py, Windows/GaugeNames.py, Windows/Main.py):
- Every name of a pressure gauge is its own entry in the History tab and only shows the readings of the time when the
  gauge had this name, also in the export.
- Menu Database > Pressure gauge names... assigns readings to other names or to no name. This only changes Labels, never
  the readings, no migration needed.

README: TODOs updated and extended: all TODO comments of the code are listed with their file, new TODOs found on the way
(laser values not logged, condition of the LMF reader, width of the Control tab on small screens).
CHANGELOG: v0.1.85 was missing, created again.

Tested without devices (temporary settings and database, Degas only on a simulated gauge). Not tested: real devices, the
gauge names dialog by hand, IconButton in the dark theme.

## v0.1.85 (2026-11-01)

**Thyracont VSH89DL gauges on RS-485, one pressure panel for the ADC and the RS-485 gauges** (2262731)

Driver (Connection/ThyracontRS485.py, new, Connection/Threaded.py):
- All commands of the VSH protocol; getReadings(addresses) returns {address: (pressure, degas)}. setDegas(True),
  setCathodeControl(True) and resetCathodeControl refuse to run unless the gauge is in vacuum.
- Tested with a real gauge on COM4 (reads and restored writes). Never sent to a real gauge: DG/CC/DL/AH/AL/OC writes,
  PM reset, permanent BR.

Pressure panel (Windows/Pressure.py, Windows/Control.py, Windows/EBIS.py, Windows/Main.py, Utility/Layouts.py):
- The ADC and the RS-485 gauges are shown together (at most 4 columns, fitted to the height of the window), gauges can
  be added, renamed and removed, the ADC gauges have a type (Thyracont, TPG300 Pirani, TPG300 Cold Cathode).
- Degas button for the RS-485 gauges.
- The EBIS interlock follows a renamed gauge, its gauge cannot be removed, a type change on it asks first. RS-485 gauges
  cannot be selected for the interlock and are not available in scripts/the CommandServer.

Database (DB/db.py, Windows/History.py, Config/GlobalConf.py):
- New table PressureRS485 (Gauge01 ... Gauge16, empty if there was no reading), names in the Labels table, columns
  without a name are hidden in the History tab.

Tested: real gauge reads, simulated ADC (also lost connection and reconnect), simulated gauge for the Degas button. Not
tested: real LucidControl ADC, real degas, the dialogs by hand, unplugging the RS-485 adapter, several real gauges.

README: database, TODOs updated and extended.

## v0.1.84 (2026-10-30)

**Script editor: syntax highlighting, autocomplete of devices and functions, faulty line underlined** (fe43e66)

Script editor (Utility/ScriptEditor.py, Windows/Scripts.py):
- ScriptHighlighter: comments (grey, italic; only at the beginning of a line like the parser), statements TIME, WAIT,
  VAR, PRINT (bold), devices (bold), functions, numbers, strings, placeholders/variables (%, %1, $name), PRINT text.
  Separate colors for the light and the dark theme (from the palette of the editor).
- Unknown devices/functions are underlined in red (wavy), the line of the syntax error as well; hovering shows the
  error message.
- Autocomplete (ScriptEditor, subclass of FileEditor): at the beginning of a line (or after ";") statements and devices,
  after "DEVICE:" the functions of the device (also opens directly after typing ":"). Ctrl+Space opens the list,
  Enter/Tab inserts (Tab without list is still the indent), Escape closes. Matching ignores case: names starting with the
  text first, then names containing it, then names containing its characters in order ("voltS" -> voltageSet first).
  A device is inserted as "PSU:" and the function list opens; a function as "name(" (or "name()" without parameters).
- Documentation of the selected function next to the list, its signature and docstring while typing the arguments
  (after "(" and ","), and as tooltip when hovering over a device/function/statement.
- ScriptCatalog: devices and their functions from the connection classes (inspect, public functions, cached).
  DeviceWrapper.connection_class (Socket/CommandServer.py) for every wrapper; Main passes the devices of the
  CommandServer to the Scripts tab (ScriptsWindow.setDevices), so the list is the same as the CommandServer's
  (EBIS only if enabled).
- The syntax check also lists unknown devices/functions in the info label (orange, all of them in the tooltip).

Fixes:
- Parser (Socket/ScriptServer.py): the line numbers of errors were too small if the script starts with empty lines
  (the script is stripped before parsing).
- Scripts/example.lsd and README used LASER:rfSet, which does not exist; the RF level is LASER:rlSet (found by the
  new check, all other scripts in Scripts/ have no unknown functions).

Tested with the real Windows style (dark theme): highlighting formats, keyboard completion (PS -> PSU: -> voltS ->
voltageSet( with call tip), Tab indent without list, Ctrl+Space, Escape, tooltips; parser and Scripts tab tests and
the startup test pass.

README: script editor documented, TODOs updated and extended.

## v0.1.83 (2026-10-30)

**EBIS: allowed potential differences between the channels with warning (set anyway, abort, edit limits)** (dc6fed5)

EBIS potential differences (Utility/PotentialDifferences.py, Windows/EBIS.py, Windows/Settings.py, Config/GlobalConf.py):
- Preferences: new group "EBIS potential differences" with a table (upper triangle, rows Cathode..Drift Tube 3,
  columns Drift Tube 1..Repeller) of the maximum absolute voltage difference between two channels in V. Empty cell =
  no limit, the lower triangle is greyed out. Checkbox "Check the potential differences when a voltage is set" switches
  the check off (the table is ignored, like before). Invalid cells are marked red and nothing is saved.
- Stored in the settings (group "ebis_potential_differences", key "<a>_<b>", and "ebis_potential_differences_enabled"),
  GlobalConf.getEBISDifferences()/updateEBISDifferences(); applied immediately (no restart needed). The "restart"
  message is only shown if a normal preference changed.
- EBIS panel: before a voltage is sent, the new set value is compared with the applied set values of the other
  channels (checkDifferences). A channel of a negative module (nominal voltage < 0, the cathode) counts as negative
  potential. If a limit is exceeded, a warning lists every violated pair (other channel, its voltage, difference,
  allowed) with the buttons:
  - "Set anyway": the voltage is sent (logged as warning),
  - "Abort" (default, Escape): nothing is sent, the field shows the applied value again,
  - "Edit limits...": opens the preferences scrolled to the table, afterwards the voltage is checked again.
  Example: DT1<->DT2 500 V, both at 0 V, DT1 set to 600 V -> warning "difference 600 V, allowed 500 V".
- The spin box emits editingFinished again when the warning takes the focus; this second call is ignored while the
  warning is open. The heating channel is not checked. Scripts/CommandServer are not checked yet (README TODO).
- DefaultParams.ebis_channel_names (used by the EBIS panel and the preferences table).

Tested offscreen with a fake connection: abort (nothing sent, field restored), set anyway, allowed value, edit limits
(new limit -> sent), check off, negative cathode; preferences table (storage, invalid input) and the warning dialog
with the real Windows style (dark theme).

README: TODOs updated and extended.

## v0.1.82 (2026-10-29)

**Monaco tested with the real laser, Power Meter in the background with IR/Green/UV presets, ISEG nominal limits** (ef3c942)

Monaco (Connection/Monaco.py), read-only test with the real laser (only "?" queries, laser/shutter/pulsing unchanged):
- ?FH and ?WH return lines like "2026-06-25 19:01.56  16 - FAULT: Baseplate temperature": fhGet/whGet read them as
  plain numbers and were always empty; now parseHistory() -> list of MonacoHistoryEntry(time, code, type, description).
- ?FAULTS returns the table of ALL fault/warning codes (code, type, description), not the active faults:
  faultsGet() -> {code: (type, description)} (parseFaultTable, 156 codes).
- ?SESSIONS is a table (SOURCE, CONTROLLING, ACCESS, ACTIVE, HB, "*" = own connection): sessionsGet() -> list of
  MonacoSession.
- ?TIMEZONES: one zone per line, names contain "&" ("Pacific Time (US & Canada)" was split before).
- ?LOCKOUT answers a text ("A connection from USB has exclusive control of the laser"), lockoutGet returns it (was -1).
- Checked with the real answers: ?NEW (KEY=VALUE per line, second call empty), ?DAF ("SYSTEM OK-"), ?DATA (also
  several codes "16&17&51" and "No data was found..."), ?FNAME/?WNAME.
- No command line arguments anymore: python -m Connection.Monaco runs main(), which only reads the status (state,
  key switch, shutter, sessions, chiller, faults, warnings, histories, datalogger). The old main() started the laser
  (sSet, pcSet, fackSet, lSet(1)) - removed; readErrorStatus is part of main(); captureRawOutputs/testParsers removed.

Power Meter (Windows/PowerMeter.py, Utility/Background.py, Utility/AutoReconnect.py):
- The GUI hung: reset() searched the power meters (getResources, ~6 s) and was called by every connect/disconnect,
  opening (~1.3 s) and closing (TLPMX_close ~2 s) ran in the GUI thread.
- New BackgroundRunner: runs blocking functions one after another in a thread pool and calls the callbacks in the GUI
  thread. Search, connect and disconnect run there (status "Connecting...", buttons disabled meanwhile); the search
  only runs at startup and with the refresh button. At startup the search runs before the automatic connect (while
  the power meter is open, the search returns it without serial number).
- AutoReconnect.reconnected(): background connections stop the reconnecting after a successful attempt.
- The saved port is text, TLPMxConnection needs bytes (the automatic connect at startup could not work); an empty
  list gave the port "-1". Both handled, setPort also compares the resource names.
- Measured with the real PM100USB: longest GUI freeze 0.24 s (search), 0.04 s (connect, disconnect).
- Presets: column "Preset" (label in the row of the display parameter) with the buttons IR, Green and UV below each
  other; new DefaultParams.laser_green_wavelength = 518 nm (editable in the preferences).

PSU/EBIS (Windows/PSU.py, Windows/EBIS.py, Utility/ChannelRows.py):
- After connecting, the voltage and current limit fields are limited to the nominal values of the channels
  (:READ:VOLT:NOM?, :READ:CURR:NOM?, absolute value): smaller one of nominal value and preference
  (nominalMaxima(), VoltageChannelRow.setVoltageMaximum(), CurrentLimitRow.setLimitMaximum(), heating current, PSU
  ramp voltage). Tested with the real crates (only queries): EBIS cathode 5000 V (nominal -5000 V) instead of
  10000 V; all other limits of the preferences are below the nominal values (PSU 6000 V/4 mA, EBIS 10000 V/1 mA,
  cathode 12 mA, heating 12.5 V/8 A).

README: TODOs updated and extended.

## v0.1.81 (2026-10-29)

**Icons for the dark theme, icons relative to the project folder, Scripts toolbar label fixed** (5fbafc1)

Icons (Utility/Icons.py, new):
- getIcon('<file>') loads icons from the icons folder of the project (before: QIcon('icons/...') relative to the
  working directory). In a dark theme (palette: window darker than the text, e.g. dark mode of Windows with the
  windows11 style, checked when the icon is created = at startup) the black (#000000) of the monochrome Lucide icons
  is replaced by the button text color and the SVG is rendered at 16 ... 128 px (cached per icon and color); colored
  icons (play, abort, delete) and PNGs are unchanged.
- All 18 QIcon('icons/...') calls replaced (Layouts, Analyse, Camera, EBIS, Electrometer, Laser, PowerMeter, Pressure,
  PSU, Scripts, main.py); unused QIcon imports removed.
- Tested: offscreen with a light and a dark palette (pixel colors of the rendered icons), from another working
  directory, and on the real Windows platform (windows11 style reports the dark mode: window #1e1e1e, text #ffffff,
  screenshot of the buttons and the Scripts tab).

Scripts tab (Windows/Scripts.py): the info label of v0.1.80 ("7 steps, about 4.5 s" / error) had width 0 in the
toolbar (size policy Ignored), now Expanding with a minimum width (a long error still does not widen the window);
progress bar at least 150 px (the windows11 style draws the text next to a thin bar).

README: icons, TODOs updated and extended.

## v0.1.80 (2026-10-29)

**Scripts: %1/%2 placeholders, VAR variables, WAIT %, syntax check with duration estimate, progress bar with timer** (7830de9)

Script parser (Socket/ScriptServer.py):
- Placeholders are now replaced when the steps are built (the values of the enclosing loops are known there), the lines
  are parsed into ScriptLine(number, indent, kind, text, values, source) first.
- %1, %2, ...: value of the enclosing loop line with 0, 1, ... tabs (2D scans, e.g. "PSU:voltageSet(1,-%1/2+%) -2:2:1"
  below a loop over channel 0); % stays the value of the line itself.
- VAR <name> <values> with an indented block: loop over the values without a step of its own ($name in the block);
  VAR <name> <value> without block: variable for the following lines of the same level and their blocks (a variable
  set inside a block is only valid there); several values without block are an error.
- Variables and placeholders with math work in commands, values and ranges ("0:$umax:0.5", "0:%1*2:1", "$u*2").
- WAIT % <values> (wait times as loop values), WAIT $t, WAIT %1*2; the seconds are checked when the step is built.
- PRINT texts: placeholders/variables with a value are replaced, everything else is kept (e.g. "50%").
- Errors carry the line number (ScriptError, CommandQueue.error_line), clear messages for undefined %n/$name, invalid
  names, VAR without values, values without "%", WAIT % without values; scripts with more than 1,000,000 steps are
  rejected.
- CommandQueue.stepDurations()/duration(): planned duration (stepDuration() and stepCommands() are module functions now,
  also used by the worker); ScriptServer.duration(), progressInfo() (executed steps, steps, seconds until the next step,
  remaining seconds), progress() is based on the planned time.
- All 9 scripts in Scripts/ give exactly the same steps as before (compared with the parser of v0.1.79).

Scripts tab (Windows/Scripts.py):
- Syntax check while editing (debounced 300 ms): "<n> steps, about <duration>" or the first error in red (the label
  does not widen the window, full text in the tooltip).
- Progress bar with a timer (200 ms): "Step 3/7, next in 0.8 s, 3.8 s left", "Finished" at the end; the planned
  duration is written into the output at the start. TODO comment removed.

Tests: parser tests (2D, VAR scopes, WAIT %, durations, 21 error cases), end-to-end run with a fake PSU and
electrometer via the CommandServer, Scripts tab offscreen (check while editing, progress text during a run).

README: script syntax (VAR, %1/%2, WAIT %), check and progress; TODOs updated and extended.

## v0.1.79 (2026-10-29)

**Reading age for Laser/Power Meter, Monaco datalogger and long answers, PSU/EBIS input ranges in DefaultParams** (79e3748)

Reading age (Windows/Laser.py, Windows/PowerMeter.py):
- Laser and Power Meter show the age of the last successful reading (ReadingAgeLabel, orange/red if too old) like
  PSU, EBIS, Pressure, Electrometer and Camera.

Monaco (Connection/Monaco.py, Connection/Telnet.py):
- parseRead read only one recv(1024): long answers (?HELP, ?TIMEZONES, ?NEW after startup, ?DATA with many rows)
  come in several packets or are longer than 1024 bytes and failed with "Expected terminating cursor" (that is why
  newGet/sessionsGet/timezonesGet/helpGet were excluded in readOutValues). Now it reads until the "Monaco> " prompt
  (at most <timeout> s and 16 MB) and decodes the bytes at the end (a "°" split into two packets does not fail).
  TelnetConnection.readBytes() added, read() uses it.
- readInit: reads the welcome message up to the first prompt and everything that arrives within 0.3 s (before it
  needed the welcome message and the prompt in two separate packets, a second prompt would shift all answers).
- ?DATA (datalogger): dataGet(param, rows=, old_rows=, days=, hours=, minutes=, seconds=, time_from=, time_to=,
  no_duplicates=) builds the options of the manual (ROWS=n, DAYS=n, FROM="...", NODUP=1, ...) and returns a list of
  MonacoDatalogEntry(time, text, value); parseDatalog() reads the format of the manual ("2019-11-06 15:53.06 310",
  "... SYSTEM OK"), also hh:mm:ss(.fff), and skips other lines. The raw text: dataRawGet(cmd).
- The manual (Monaco 1035-40-40.pdf, Table 7-2) only describes ?NEW ("every parameter that has changed"), ?SESSIONS
  ("lists the active connections"), ?TIMEZONES and ?DAF without format, so the parsers accept the likely variants:
  parseTexts drops only the "no entries" entries (e.g. "SYSTEM OK-" of ?DAF) and keeps real entries of a mixed answer;
  parseTimezones splits lines, "&" and several zones in one line (only in front of "(UTC", the names contain commas);
  parseKeyValues splits at "," only if "KEY=" follows (values like "(UTC+01:00) Amsterdam, Berlin" are kept).
- python -m Connection.Monaco --test: parser tests (example of the manual, recorded answers);
  python -m Connection.Monaco --raw: sends only queries and writes the raw answers to monaco_raw_output.txt, to check
  the undocumented formats with the real laser (not run: the laser is used by the running GUI).
- Tested with a local fake Monaco server: answers in 7-byte packets, "°" split, 56 kB ?DATA answer (2000 rows),
  missing prompt (error after the timeout), welcome message with the prompt in one packet, delayed and doubled.

PSU/EBIS input ranges (Config/GlobalConf.py, Windows/PSU.py, Windows/EBIS.py):
- New DefaultParams (editable in the preferences): psu/ebis_voltage_decimals, psu/ebis_current_limit_minimum/maximum
  (mA), ebis_cathode_current_limit_maximum, psu_ramp_speed_maximum, psu_time_ramp_maximum,
  ebis_heating_voltage_maximum, ebis_heating_current_maximum, ebis_heating_ramp_maximum,
  ebis_interlock_current_maximum, ebis_ramp_speed_maximum (defaults = the old hard-coded values).
- Ramp speed of the ISEG crate/MICC: unit %/s of the nominal voltage (SCPI guide: :CONF:RAMP:VOLT), 3 decimals
  instead of 2, tooltip with an example and the range; docstrings of setRampSpeed said %/min.
- Heating voltage with 2 decimals (0 ... 5 V), voltage step = 10^-decimals.

README: TODOs updated and extended.

## v0.1.78 (2026-10-28)

**Fix broken package update (matplotlib), DuckDB pinned to < 2, DB.close() closes the connection** (b659196)

Startup failed after updating all packages with "No module named 'matplotlib.backends.registry'":
- Cause: Ion Commander was running during the update. Windows cannot replace files of loaded packages, so pip left
  half-installed packages behind (matplotlib 3.11.2 without RECORD and with missing files, plus "~..." backup folders
  of matplotlib, pillow, numpy, scipy, kiwisolver and PyQt6-Qt6).
- venv repaired (not part of the repository): matplotlib deleted and installed again, the "~..." folders removed, all
  installed packages checked against their RECORD files (all complete), pip check ok.
- Tested with the new versions (PyQt6 6.12, numpy 2.5, scipy 1.18, matplotlib 3.11, pyqtgraph 0.14): main window,
  scripts (fake devices), History (fits, electrometer data), pressure panel - all ok.

DuckDB:
- duckdb 2.0 (now built with nanobind) prints ~20 lines "nanobind: leaked 27 instances/6 types/85 functions" when the
  GUI is closed: objects of the PyQt widgets that are not freed at interpreter exit still reference DuckDB's module
  objects (not a real leak, also with a fake database). Downgraded to 1.5.6 (latest 1.x), requirements.txt: duckdb<2.
- Compatibility checked with scratch files only (the live database was not touched, it is locked by the running
  instance): duckdb 2.0 keeps the storage version of files written by 1.2/1.5, they stay readable by 1.x afterwards,
  and 2.0 replays a WAL written by 1.5.
- DB.close() now also closes the cursor and the connection (before it only committed); all DB methods already check
  for a closed connection.

README: package update note (close the GUI first, how to repair), requirements, TODOs.
Also contains the README TODO "Test the CoboldPC interface and make it functional with CCF-files" (added by hand).

## v0.1.77 (2026-10-28)

**Script WAIT <s>/PRINT/output folder, History fit toggle, pressure digit, label colors, electrometer cleanup** (5a934a2)

Scripts (Socket/ScriptServer.py, Windows/Scripts.py):
- WAIT <seconds>: the step takes the given time instead of the interval (plain WAIT = one interval as before).
  Steps are now scheduled one after another (next step = planned time of this step + its duration, no drift).
- PRINT <text>: writes the text into the output (with the elapsed time) and as a row with the command PRINT into
  the results CSV; spaces and ";" in the text are kept; a step that only prints takes no time.
- Output folder selectable in the Scripts tab (FilePath with folder dialog, remembered in the settings, default
  Scripts/results). Every run writes <script>_<date>_<time>.csv and <script>_<date>_<time>.log (the output).
- Loops: an indented block only belongs to the line directly above it. Before, all consecutive lines of the same
  level got the block (e.g. a PRINT or WAIT line above a scan also ran the whole inner block), which also
  contradicted the documented example. New recursive builder, error for lines indented less than the first line.
- Clear errors for "WAIT x", "WAIT -1" and unknown statements like "WAITS".
- Editor: the current line is highlighted with 20 % of the highlight color mixed into the background (read from
  the palette every time) instead of a full complementary color - readable in light and dark mode.

History (Windows/History.py, Utility/PressureFit.py):
- "Fit" on/off button (LED). Only if it is on, the model and the curve can be selected; the fit stays on and is
  recalculated after every update, auto update, zoom/pan and selection change (before, every auto update cleared it).
  "Fit visible range"/"Clear fit" buttons removed.
- New fit models for any curve (also negative values): Linear (slope per hour), Gaussian (peak/dip: peak value,
  time, FWHM, background) and Log-normal (asymmetric peak); exponential/power law/linear are extrapolated, the peaks
  only drawn over the fitted range; the unit is taken from the curve label; tests in python -m Utility.PressureFit.
- Auto update button moved behind the end time ("Now" button).
- Electrometer data in the History: loading, downsampling and plotting of the Electrometer table were tested with a
  scratch database (2 days of 1E-13 A values) and work; values are only logged while zero check is off (after
  connecting, zero check is on) - see README TODO.

Pressure:
- No horizontal scrolling of the Pressure panel (minimum width = content), vertical scrolling is possible again
  (VBoxTitleLayout(scroll_horizontal=False) replaces scrollable=False of v0.1.76).
- The big digit is always the magnitude of the exponent; positive exponents (>= 10 mbar) are shown in red,
  negative ones in the default color (StackWidget.setDigitColor).

Colored value fields (DisplayLabel): QLabel.setText only repaints the contents rect (and nothing if the text did
not change), but the colored background also covers the 5 px margins, so the margins kept an old color (e.g. green
frame around a yellow text area). The whole label is repainted now.

Electrometer:
- No baud rate setting anymore, always 9600 (KeithleyPAmeter.BAUDRATE), baud rate setting removed from QSettings.
- python -m Connection.KeithleyPAmeter takes no arguments, uses TEST_COMPORT = 'COM6' from the source code.
- Live plot shows the last minute only.

Icons: old icon sources (icons/src, .ai/.svg of the replaced icons) removed; the remaining logo/splash images are our
own artwork and stay.

README: script statements (PRINT, WAIT <s>, loop rule, output folder), TODOs updated and extended.

## v0.1.76 (2026-10-28)

**Script math with %, Keithley on real hardware, faster camera, Lucide icons, pressure always visible** (0801865)

Scripts:
- Basic math with the placeholder inside the function arguments is calculated (Socket/ScriptServer.py:
  substitutePlaceholder, evaluateMath with a safe AST evaluator, splitArguments, formatNumber):
  -%, %+5, %-5, %*10, %/2, (%-1)*2, %**2, abs(%), round(%,1), min(%,10), max(%,0).
  Example: PSU:voltageSet(0,%);PSU:voltageSet(1,-%) 0:10:0.5 -> symmetric Wien filter ramp.
  Arguments that are no math (e.g. 'run_%.lmf') or non-numeric values are only replaced.
- Numbers are formatted without float noise and without losing small values (ranges like 0:3e-13:1e-13
  were rounded to 0 before, :g also cut to 6 digits).

Keithley 6514 electrometer (tested on the real instrument, COM6, 9600 baud, open input ~1E-13 A):
- Simulator (Keithley6514Simulator, port "simulation") and its tests removed, also from the GUI panel.
- READ? failed with error 830 "Invalid with INFinite ARM:COUNT" (front panel/power-on mode). open() now sets
  ABOR, ARM:SOUR IMM, ARM:COUN 1, TRIG:SOUR IMM, TRIG:COUN 1 and clears old errors (setupTrigger).
- A bus INIT with an infinite arm count blocks the RS-232 parser (no answers anymore); open() sends ^C first
  (breakOperation, the instrument answers "DCL") so a blocked instrument is recovered.
- close() restores the front panel defaults with SYST:PRES (continuous readings) if the instrument was in
  continuous mode before, then local mode.
- Reading timeout at least 10 s: the first reading after switching to current with auto range took 5.4 s.
- Device routine python -m Connection.KeithleyPAmeter [COMx] [baud] passes; the Electrometer panel, zero correct,
  DB logging (scratch DB) and the CommandServer were tested with the real instrument.

Camera (Blackfly S BFS-U3-16S2M via harvesters, measured on the real camera):
- The lag came from old buffered images (stream mode OldestFirst): now NewestOnly (harvesters and PySpin).
- beamStatistics used full coordinate grids in float64 (65-80 ms per 1440x1080 image); now float32 and
  projections, same results, ~8 ms.
- Threaded workers polled their queue every 0.1 s, which limited the live view to <10 fps. They now wake up
  immediately via a threading.Event (Connection/Threaded.py) - also faster for all devices and scripts
  (commands of one script step are now ~10 ms apart instead of ~100 ms).
- Live interval 30 ms: the GUI shows ~32 fps (was ~6-10 fps), grabbing alone reaches ~200 fps.

GUI:
- Measure tab (CoboldPC) commented out in Windows/Main.py, also the CommandServer device COBOLD.
- Icons replaced by Lucide icons (SVG, ISC License, icons/LICENSE-Lucide.txt, credit in the README); old PNG
  icons removed, logo and splash screens unchanged.
- Reading age is short now ("1.2 s" / "no data" instead of "Last reading 1.2 s ago").
- Pressure panel is never scrollable (VBoxTitleLayout(scrollable=False)), the pressures are always visible.

README: script math, Lucide credit, Measure tab disabled, camera frame rates; TODOs updated and extended
(Keithley/camera follow-ups, several placeholders, Wien filter live plot, dark theme icons); literal "\n" in
several TODO lines fixed.

## v0.1.75 (2026-10-28)

**Scripts: several commands per step, ranges, results as CSV, PSU ramp + electrometer example** (ddc41c7)

Script language (Socket/ScriptServer.py):
- "A;B" executes several commands in one step (";" inside brackets or
  quotes is kept), e.g. "PSU:voltageSet(0,%);PSU:voltageSet(1,%) 0, 10"
  sets two PSU channels to the same value in each step (symmetric ramp of
  a positive and a negative channel). Resolves the "multiple commands at
  each timestep" TODO.
- Ranges "start:stop:step" (stop included, also negative steps) in the
  argument list, e.g. "0:100:0.5" instead of 201 values.
- Errors in ranges are reported with line number before the start.

Results:
- Every sent command and its answer is written to
  Scripts/results/<script>_<date>_<time>.csv with the columns time_s,
  step, command, state, answer, value (value = first number of the answer,
  e.g. the current of ELECTROMETER:readCurrent() or the mean of
  ELECTROMETER:readAverage(10)). The Scripts tab shows the file name.

Example (local file, the Scripts folder is not versioned):
Scripts/PSU ramp electrometer.lsd - channel 0 and 1 of the PSU are ramped
0 ... 10 V in 0.5 V steps, after every step one interval is waited and the
electrometer is read (mean of 10 readings), finally both are set to 0.

README: new section "Scripts" describing the script language; TODOs
updated (Wien filter GUI linking added as open point).

Tested: parser (";", quotes, ranges), end-to-end run through a
CommandServer on a spare port with a fake PSU and the simulated
electrometer (current follows the voltage), CSV content checked.

## v0.1.74 (2026-10-28)

**Electrometer (Keithley 6514) panel in the Monitor tab, logging, CommandServer** (2c5e9a4)

GUI (new Windows/Electrometer.py, Monitor tab between power meter and
camera):
- Connection: COM port (+ "simulation" for the simulated instrument),
  baud rate (must match the RS-232 menu of the instrument), reading age;
  port and baud rate are remembered, automatic reconnect.
- Settings: current range (AUTO, 20 pA ... 20 mA), NPLC, damping, zero
  check (shows the state of the instrument), "Zero correct" (procedure
  from the manual), "Live" (continuous readings, one request at a time).
- Display: last reading with SI prefix, warnings for overflow, zero check
  on and wrong function (red), plot of the last 5 minutes.
- On connect the instrument is configured for current measurement with
  the selected range/NPLC/damping; zero check stays on (safe state) until
  the user switches it off or runs a zero correction.

Database: new table "Electrometer" (Current in A, created automatically
on the next start, existing tables unchanged); only valid readings are
logged (no overflow, no zero check). Label "Electrometer Current [A]".

CommandServer/Scripts: device "ELECTROMETER" (ThreadedKeithleyConnection,
DeviceKeithleyWrapper), e.g. "ELECTROMETER:readCurrent()" or
"ELECTROMETER:readAverage(10)" -> (mean, std, n).
Measurement metadata (CoboldPC JSON) includes the electrometer.

Tested offscreen with the simulated instrument: connect, live readings,
zero check warning, zero correction, DB logging (scratch DB), readCurrent
and readAverage through a CommandServer on a spare port.

## v0.1.73 (2026-10-28)

**Keithley 6514 electrometer driver rewritten after the manual, simulator and tests** (d192651)

Connection/KeithleyPAmeter.py (Keithley 6514, RS-232/SCPI, manual
"D:/Datasheets/Keithley 6514.pdf"):
- Set commands are only written; before, every command waited for an
  answer that never came (1 s timeout per command).
- Responses are read until CR or LF, so every terminator setting of the
  instrument (LF, CR, CRLF, LFCR) works (pyserial readline only knows LF).
  Longer timeouts for READ? depending on NPLC and number of readings.
- Data format is set on connect: FORM:ELEM READ,TIME,STAT. New
  KeithleyReading (value, timestamp, status word) with overflow,
  zero_check, zero_correct and function from the status bits; overflow
  (+9.9E37) is returned as nan.
- New: read(), readAll(), readValue(), readCurrent() (switches to the
  current function if needed, warns if zero check is on), readAverage(n)
  (one READ? with trigger count n -> mean, std, number of valid readings),
  configureCurrent(range, nplc, damping), zeroCorrect() (procedure from
  the manual), set/getNPLC, median and average filter, trigger count,
  getFunction, getCurrentRange/AutoRange, get/setZeroCheck/Correct,
  getError()/getErrors() (SYST:ERR?), *OPC?, display on/off, setRemote.
- Ranges accept the enums, a value in base units or 'AUTO'.
- close() puts the instrument back into local mode (SYST:LOC), so the
  front panel can be used again (TODO resolved).
- Baud rate is a parameter (default 9600).
- Keithley6514Simulator: simulated instrument (comport "simulation") with
  settable input current and noise, zero check, ranges with overflow,
  error queue, all terminators.
- Tests: "python -m Connection.KeithleyPAmeter" runs automatic tests with
  the simulator, "python -m Connection.KeithleyPAmeter COM6 [baud]" runs a
  test routine with the real instrument (identification, error queue,
  single reading with status, average, timing for NPLC 0.1/1/10, local).
  The previous main()/average() test functions (COM6) are replaced by it.

Tested with the simulator (all tests pass). The real instrument was not
connected (no COM6), so testDevice() has not been run yet.

## v0.1.72 (2026-10-28)

**EBIS heating off is immediate, scrollbars for large panels** (33841f7)

EBIS heating current:
- Only increasing the heating current is ramped. Lowering it (e.g.
  switching the cathode heating off) is set immediately, also while a
  ramp up is running (the ramp is stopped). The pressure interlock was
  already immediate. Tooltip of "Ramp [A/min]" updated.
- Cathode current limit input range up to 10 mA (change by Alexander).

Scrollbars (Utility/Layouts.py, VBoxTitleLayout):
- The body of every panel (PSU, EBIS, Laser, Pressure, Power Meter,
  Camera, CoboldPC) is placed in a QScrollArea without frame. Scrollbars
  only appear if the panel does not fit (e.g. the EBIS panel on a small
  screen); otherwise nothing changes.
- Popping out moves the scroll area into the popout window; the popout
  window is as large as the content but at most 90 % of the screen.

Tested offscreen with the EBIS panel: 700x400 window -> scrollbars,
1400x1600 window -> none, pop out/restore.

## v0.1.71 (2026-10-18)

**Measure tab: timed CoboldPC measurements with naming format and metadata** (591f267)

CoboldPC remote control (new Connection/Cobold.py):
- Uses CoboldPCCMD.exe of the installed CoboldPC (found automatically in
  "C:/Program Files*/RoentDek Handels GmbH/CoboldPC*"), which sends a
  command to the command line of the running CoboldPC (see CoboldPC help).
- isRunning() checks the process list first, because CoboldPCCMD blocks if
  CoboldPC is not running (tested: it did not return within 15 s); every
  command has a timeout (30 s).
- startCobold(), command(), daqState() (-DAqState: 1 stopped, 2 paused,
  3 running), startMeasurement(lmf, comment) = stop if running +
  "new hardware,<lmf>,ANALYSIS" + "start", stopMeasurement() = "stop" (+
  optional configurable save command).
- buildMeasurementPath(): folder/file patterns with {name}, {date}, {time},
  {datetime}, {counter:03d}; "," and characters not allowed in file names
  are replaced; existing files are never overwritten (counter or suffix).
- ThreadedCoboldConnection, DeviceCoboldWrapper: CommandServer device
  "COBOLD", so scripts can start/stop measurements (e.g. for scans).

Measure tab (new Windows/Measure.py):
- CoboldPC state (polled every 2 s, one request at a time), "Start CoboldPC".
- Measurement: name, duration in min (0 = until stopped), measurement
  folder (remembered), comment, preview of the next file, start/stop,
  progress bar with remaining time, open folder. The measurement is
  stopped automatically after the duration (and when the GUI is closed).
- A JSON file next to the .lmf contains name, comment, file, start/stop,
  planned/real duration, stop reason, software version and the settings of
  all devices at start and stop (MainWindow.deviceSettings(): PSU and EBIS
  channels, heating, interlock state, pressures, laser, power meter).
- Start/stop are logged as events (shown in the History plots).

Settings: naming patterns and the CoboldPC commands are editable in
Settings > Preferences > CoboldPC (save command may be empty).
README: section "Measurements with CoboldPC"; TODOs updated (measure tab
TDC, start CoboldPC, measurement metadata).

Tested: naming patterns (python -m Connection.Cobold); offscreen with the
real installation (CoboldPC not running -> "Not running", start disabled,
CoboldPCCMD not called) and with a simulated CoboldPC (command sequence
new/start/stop, automatic stop after 6 s, JSON content); full main window.
CoboldPC itself was not started (its Startup.ccf starts an acquisition).

## v0.1.70 (2026-10-18)

**Camera (SpinView/FLIR) in the Monitor tab** (68e6f56)

Connection (new Connection/Camera.py):
- CameraConnection for FLIR/Teledyne cameras with the first available
  backend: PySpin (Spinnaker Python wrapper) or harvesters with the GenTL
  producer of the installed Spinnaker SDK (found automatically, e.g.
  C:/Program Files/Teledyne/Spinnaker/cti64/vs2015/Spinnaker_GenTL_v140.cti).
  Neither is installed at the moment, the panel explains what to install.
- Virtual camera (id "virtual") with a moving, noisy Gaussian laser spot
  whose brightness follows exposure and gain - for testing without
  hardware.
- Functions: listCameras(), open/close, identification, set/get exposure
  (us) and gain (dB) incl. ranges (values are clipped), continuous
  acquisition, grabImage() -> 2D numpy array, saturation value.
- beamStatistics(): maximum, saturated fraction, centroid and rms width;
  background and noise from the image border, only pixels above 3x noise
  are used (FWHM within 0.3 % on a synthetic spot).
- ThreadedCameraConnection and DeviceCameraWrapper; the camera is
  available in the CommandServer as "CAMERA".

GUI (new Windows/Camera.py, Monitor tab):
- Camera selection (+ refresh), connect/disconnect, reading age, backend
  info; exposure and gain with the values set in the camera; live image
  (one request at a time, so a slow camera does not fill the queue),
  single image, save as PNG (8 bit) + NPY (raw) into "Images/", auto
  levels, crosshair at the centroid.
- Beam: maximum/saturation (red if saturated), centroid, FWHM, frame rate.
- Last camera is remembered (not the virtual one), automatic reconnect.
- Images/ added to .gitignore, README: optional camera packages.

Tested offscreen with the virtual camera: connect, exposure, 2 s live
(6.5 fps offscreen), statistics, saving, disconnect, Monitor tab. The real
camera could not be tested (not connected and no backend installed).

## v0.1.69 (2026-10-18)

**Tooltips for Scripts, Tips, Simulation, Analyse and fit parameters** (38ffcfe)

- Fit parameter fields (StackedVBoxLayout/FittingWidget): label and value
  explain the symbol (σ, μ, c, FWHM, x0, A, mode, Counts, x₁, x₂, ∆x),
  e.g. "x0: onset of the peak (LogNorm is 0 before) - click to copy".
- Tips editor (TextEdit): all File/Format menu actions describe what they
  do incl. shortcut, tooltips are shown in the menus.
- Scripts: script list (with folder) and output.
- Simulation: list of selected simulation folders.
- Analyse: list of selected files and the histogram plot.

Checked offscreen: every button, spinbox, combobox and list of the
Scripts, Tips, Simulation and Analyse tabs has a (possibly inherited)
tooltip; only the Qt-internal toolbar overflow button and the menu titles
have none.

## v0.1.68 (2026-10-18)

**History: pressure prediction fit, min/max envelope, working splitter** (77b83ac)

Prediction fit (new Utility/PressureFit.py, new row in the History tab):
- Fits the visible part of a selected curve (pressures are preselected)
  and draws the prediction as dashed red line until 3x the fitted time
  span into the future. Result: final value p_inf, time constant/exponent,
  relative rms and when 1.1 x p_inf is reached.
- Models (all with offset p_inf = predicted final pressure):
  Exponential p(t) = p_inf + A exp(-t/tau)  - pumping of the gas volume
  Power law   p(t) = p_inf + A (t + t1)^-n  - outgassing of the walls,
              usually the better model for long times (n ~ 1 for metals)
- Relative weights (sigma = p), because pressures span several decades;
  several start values, the best result is used; a warning is shown if a
  parameter ends at its limit (model probably not suitable).
- Self tests: python -m Utility.PressureFit

Min/Max envelope:
- New toggle "Min/Max": for downsampled data the minimum and maximum of
  every time bucket are shown as shaded band around the averaged curve,
  so short pressure spikes are not averaged away.
- DB.getData(..., envelope=True) returns avg, min and max per bucket in
  one query.

Splitter:
- Bug fix: setStretchFactor(0, ...) was called twice instead of for both
  widgets. Now selection : plot = 1 : 4, and the splitter sizes are stored
  on close and restored on startup (QSettings "history_splitter_state").

Tested offscreen with a scratch DB (6 h synthetic pump down with a 5 s
spike): envelope keeps the spike (1.03E-6 vs. 8.8E-7 average), the
exponential fit gives p_inf = 2.00E-9 mbar and tau = 60 min (true
values), the power law fit warns, splitter state is stored.

## v0.1.67 (2026-10-18)

**Fitting: finished LogNorm fit, better start values and limits** (676bc37)

Gauss fits (range, center, gauss + counts):
- Bug fix: the start value of sigma was never estimated from the data
  ("y > max" is never true), always a quarter of the range was used.
  New estimateGauss(): sigma from the width at half maximum around the
  maximum.
- New gaussBounds(): sigma between a tenth of the bin width and the range
  width (no division by zero for sigma = 0 anymore), mu inside the range,
  c between 0 and 10 x maximum; clipToBounds() keeps start values inside
  the bounds (curve_fit raised ValueError otherwise).
- At least 4 data points are needed.
- Gauss (center), "better limiting" TODO: the window is now +-3 FWHM of
  the estimated peak around the bar (min. 1/4 of the old 10 % window,
  max. half of the view), so wide peaks are not cut and neighbouring
  peaks do not disturb narrow ones. Removed the wrong
  "self.parameters = [0, 0, 0]" assignment.

LogNorm (range), "unfinished/improve" TODOs:
- Shifted log-normal with area A:
  y = A/(sigma (x-x0) sqrt(2pi)) exp(-(ln(x-x0)-mu)^2/(2 sigma^2)), 0 for x<=x0
  (computed without nan/warnings for x <= x0).
- Start values from the peak (mode, FWHM, area) for several skewness
  values sigma (0.05 ... 1.0); the result with the smallest squared
  residuals is used. Before, the start values assumed x0 = 0 and the
  bounds of mu were invalid for negative mu.
- Bounds: 0.001 < sigma < 5, mu +-10 around the start, x0 before the
  peak maximum, 0 < A < 20 x estimated area.
- Mode and FWHM as separate functions; copy button returns (mode, A, fwhm)
  (was missing).

Tested with synthetic Poisson data: Gauss mu/sigma within 0.1 of the true
values (also next to a second peak), LogNorm recovers mode 34.24 (true
34.26) for a tight range and a range with empty bins before the peak.

## v0.1.66 (2026-10-18)

**EBIS: slow ramp of the cathode heating current** (9b0b1f0)

- New row in the EBIS "Heating" group: "Ramp [A/min]" (default 0.1 A/min,
  stored in QSettings, 0 = set immediately like before), a status label
  "Ramping: 1.000 A -> 1.05 A" and a "Stop" button that holds the current
  value.
- Entering a new heating current starts a software ramp: every 0.5 s the
  current set in the MICC moves towards the target by speed * elapsed
  time. Entering another value while ramping retargets the ramp. The ramp
  starts from the current read from the device on connect (if unknown,
  the value is set directly).
- Safety first: the pressure interlock stops a running ramp and lowers the
  heating current immediately; the trip limit also caps the ramp target.
- The ramp is stopped on disconnect/reset.
- A software ramp is used instead of the MICC current ramp, because the
  hardware ramp is defined in % of the nominal value per second and it is
  not clear if it applies to the current-controlled heating channel.

Tested offscreen with a fake connection and simulated clock: ramp up
(0.01 A/s steps), finish at target, ramp down, interlock lowers to 0 A
immediately and stops the ramp, ramp speed 0 sets immediately.

## v0.1.65 (2026-10-18)

**Sane numbers, power meter out of range, robust laser telnet connection** (d30c871)

Sane numbers (Utility/Functions.py):
- New isSaneNumber() (int/float/numpy number, finite, not bool) and
  saneOrDefault().
- getPrefix() returns (value, '') for nan/inf instead of crashing
  (formatting nan with an exponent raised an IndexError), and accepts numpy
  numbers.

Database: Tables.insert() writes None, nan and inf as NULL. Before, such a
value was written as the text "nan"/"inf" into the SQL query, which made
the insert fail (e.g. for an overranged power meter).

Power meter (Windows/PowerMeter.py):
- Powers above 100 W / currents above 0.1 A (e.g. the overrange value
  9.9E37), nan and inf are treated as out of range: the display shows
  "Out of range" (with tooltip), min/max are not updated and the value is
  logged as NULL.
- Power in dBm is only calculated for positive powers (log10 of 0 or a
  negative value crashed the update callback before).
- Invalid measurement results are logged instead of raising.

Laser / telnet (Connection/Telnet.py, Windows/Laser.py):
- TELNET_ERRORS = (OSError, EOFError, ValueError, UnicodeDecodeError)
  covers refused connections, timeouts, unknown hosts (gaierror), closed
  connections and invalid answers; used for connect and disconnect.
- Bug fix: readline() looped forever (100 % CPU in the worker thread) if
  the laser closed the connection, because recv() returns b'' then. Now a
  ConnectionResetError is raised, which also triggers the automatic
  reconnect. read() does the same.
- Bug fix: a failed connect kept the unconnected socket, so a later
  open() never connected again.

Tested: sane numbers/prefixes, NULL logging in a scratch DB, power meter
display parameters for normal/negative/overrange/nan values, refused
connection and server-side close with local test sockets.

## v0.1.64 (2026-10-18)

**Automatic changelog, labels valid for old data, remove BCA-GUIDE TODO** (59aadda)

Changelog:
- New Utility/Changelog.py: "python -m Utility.Changelog" creates
  CHANGELOG.md from the git history. Subjects starting with a version
  (v0.1.52, v0.1.40b, ...) start a version entry with the commit body as
  details; commits without version are listed under the next newer
  version; merge commits and trailers (Co-Authored-By, ...) are skipped.
- "--next-message FILE" includes the commit that is about to be created,
  so CHANGELOG.md can be updated in the same commit.
- CHANGELOG.md added (93 versions), README section "Changelog".

Database (old data):
- The first label of a column is now stored with Time 0 (valid from the
  beginning), so it also describes all data that was logged before the
  Labels table existed. Renames are still stored with the current time.
- README: no migration of the old data is needed, the data tables are
  unchanged.

Other:
- Removed the "should also be implemented in the BCA-GUIDE" TODO
  (GlobalConf.py) and its README entry.

## v0.1.63 (2026-10-18)

**Logger instead of print in the virtual devices** (4480d05)

- Connection/VirtualDevice.py: VirtualSerial/VirtualSocket log their
  write/read/close calls with GlobalConf.logger.debug instead of print.
- Checked all modules (AST scan): the remaining print() calls are only in
  the demo/test functions of the drivers (main(), readErrorStatus(),
  toggleLaserAndReadStatus(), simulation_calculator_test(), ...) that are
  run from the console, which is intended.
- README TODO ticked off.

## v0.1.62 (2026-10-18)

**Tooltips for all controls of the device panels, History, Analyse and tabs** (d224caf)

- 77 new tooltips: PSU (connection, ramp), EBIS (connection, general HV,
  heating current, ramp speed), Pressure (connection), Power Meter
  (connection, display parameter, wavelength/IR/UV presets, attenuation,
  averaging, beam diameter, min/max), Laser (connection/IP settings, key
  switch, shutter, pulsing, system start/stop, chiller temperature/flow/
  pressure/service, faults, amplifier, repetition rate/divisor, RF level,
  pulse width), History (start/end time, export file), Analyse (fit
  function, reset sliders, log-y, fill histogram).
- Tooltips for the main tabs (MainWindow.addTab got a tooltip argument).
- DisplayLabel: setToolTip() now stores a description that is kept when
  the label updates its "Target value: ..." tooltip (before, every update
  replaced it). Used e.g. for the measured values of the channel rows.
- Removed the "TODO: Add tooltips to everything" in Main.py.

Checked offscreen: every button/spinbox/combobox of the PSU, EBIS,
Pressure, Laser and Power Meter panels has a tooltip (the inner +/-
buttons of the polarity widgets use the tooltip of their parent).

## v0.1.61 (2026-10-18)

**One channel row class for PSU/EBIS, fix EBIS current limit channels** (772ab89)

Refactoring (new Utility/ChannelRows.py):
- VoltageChannelRow: name | (polarity) | set voltage | measured voltage |
  (measured current) | output LED | enable button, inserted into an
  InsertingGridLayout; setOutputState()/reset(); tooltips for every widget.
- CurrentLimitRow: name | limit [mA] | limit reached LED;
  updateCurrent()/reset().
- PSU.py and EBIS.py build their rows from a list of channel names
  (PSU: MCP Front/Back, Anode, Cathode LSD, Focus LSD; EBIS: Cathode,
  Drift Tube 1-3, Repeller + heating voltage row without current column).
  The grouped lists used by the device callbacks (status_voltages,
  indicators, ...) are derived from the rows, so the device logic is
  unchanged. reset(), log() and databaseLabels() use the rows.
  -174 lines in PSU.py, -193 lines in EBIS.py.
- EBIS.channel_dict (logical -> physical MICC channel) moved to the top
  of __init__ and commented.

Bug fix (EBIS):
- setCurrentLimit() sent the limit to the logical channel index instead of
  the physical MICC channel, e.g. the limit entered for "Drift Tube 1"
  (logical 1) was set on physical channel 1 = Repeller. Reading the limits
  back used the physical order, so the GUI looked consistent. Now mapped
  via channel_dict like voltages and outputs.

Tested offscreen: grid sizes, grouped lists (incl. heating current at
index 5 and None limit), ramp channel names, DB labels, the limit of
Drift Tube 1 goes to physical channel 2 and the repeller voltage to
physical channel 1, interlock and reconnect tests still pass.

## v0.1.60 (2026-10-18)

**Settings dialog for DefaultParams** (1798673)

- New menu "Settings > Preferences..." (Windows/Settings.py) with the
  editable parameters grouped by General (update/ramp/reconnect
  intervals), PSU, EBIS (deviations, maxima), Laser (default IP/port,
  chiller/baseplate limits, wavelengths) and CommandServer (host, port,
  max. clients). Tooltips show description, default value and range.
- Values are checked (type, range, IP format); invalid fields are marked
  red and nothing is saved. "Restore defaults" fills in the original values.
- Only values that differ from the defaults are stored (QSettings group
  "default_params").
- DefaultParams.editable describes the parameters (group, description,
  unit, min, max); convert()/toString()/loadOverrides()/saveOverrides().
- The stored values are applied at the end of Config/GlobalConf.py, i.e.
  before any other module is imported - this is needed because several
  modules use DefaultParams as default arguments (evaluated at import).
  Therefore changes take effect after a restart (the dialog says so).
  Invalid stored values are ignored and logged.

Tested offscreen with an isolated settings file: conversion/validation,
invalid save rejected, save + load round trip, restore defaults.

## v0.1.59 (2026-10-18)

**Remember popped out panels and their positions** (bbce1a1)

- VBoxTitleLayout keeps a list of all panels that can be popped out
  (popout_instances) and got popoutGeometry()/restorePopout().
- On close, the main window stores which panels are popped out and their
  window geometry in QSettings (group "popouts", key = panel title, e.g.
  "EBIS"). This happens before the tabs are closed, because closing them
  also closes the popped out windows.
- On startup (after the main window is shown) these panels are popped out
  again at their old position. If the title bar of the window would not be
  on any screen (e.g. second monitor removed) or the size is invalid, the
  default position is used instead.
- GlobalConf.updatePopouts()/getPopouts().
- Clearer tooltip of the popout button.

Tested offscreen: restore at a stored position, store/load round trip,
position outside of all screens falls back to the default.

## v0.1.58 (2026-10-18)

**History: zoom-dependent downsampling and event markers** (f4e54fb)

Downsampling (Windows/History.py):
- The preview loads the data averaged in time buckets inside the database
  (DB.getData(bucket_seconds=...)), so about 2 points per pixel of the
  plot are transferred and drawn - independent of the selected time range.
- Zooming/panning (debounced 300 ms) loads the visible range again if a
  finer resolution is available (down to the raw 1 s data) or if the view
  was zoomed out a lot; 50 % margin on both sides so small pans do not
  reload. The current resolution is shown next to the plot ("Resolution:
  82 s" / "all data").
- Curves use pyqtgraph clip-to-view and peak downsampling for rendering.
- Each selected column is plotted as its own series, no more merging into
  a dense 1-row-per-second array with nan gaps for the preview.
- Export still uses the full resolution (unchanged).
- Example (test DB, 3 days of 1 Hz data): full range loads in 0.03 s with
  82 s buckets (3162 points instead of 259200), 1 h zoom -> 2 s buckets.

Events: new "Events" toggle marks the entries of the Events table
(interlock trips red, lost connections/reconnects orange) as dashed
vertical lines with label and tooltip.

Utility/Functions.py: mergeArraysFirstColumn() got a step parameter for
bucketed data (default 1 = old behaviour).

## v0.1.57 (2026-10-18)

**Monaco: structured return types instead of raw strings** (22d0f55)

Connection/Monaco.py - resolves the "better faults/errors/help/output" TODOs:
- New parser functions (usable without a laser): parseCodes, parseTexts,
  parseIP, parseHelp, parseReprates, parseKeyValues.
- New NamedTuples: MonacoCommand (?HELP entries), MonacoSettings (?SET,
  still indexable like the old tuple, so Laser.py keeps working),
  MonacoReprate (?LOOKUP REPRATES NAMES).
- faultsGet, fhGet, whGet -> list[int] (empty for "SYSTEM OK"); fGet/wGet
  use the shared parser.
- dafGet, chfaultGet -> list[str] of active faults (empty for "SYSTEM OK-"
  / "There are no active chiller faults").
- lipGet -> tuple of 4 ints or None (e.g. for "Error, bad command").
- helpGet -> list[MonacoCommand] (command, access, type, min, max,
  description); checked against the full help text in the module
  docstring (192 commands parsed).
- lookupRepratesNamesGet -> list[MonacoReprate], e.g. (200.0, 5, 'PulseEQ').
- newGet -> dict, sessionsGet/timezonesGet -> list[str] (best effort, the
  formats are not documented - listed as TODO to verify).
- dataGet stays raw (TODO: datalogger format unknown).

Only setGet() is used by the GUI and its NamedTuple is backwards
compatible. CommandServer clients get the str() of the new types.

## v0.1.56 (2026-10-18)

**Automatic reconnect after lost connections, remember ports reliably** (fcf8f53)

Lost connection detection (Connection/Threaded.py):
- SerialException (unplugged USB device) and BrokenPipeError now count as
  lost connection, not only ConnectionAborted/ResetError. Before, an
  unplugged device left the panel "connected" and logged an error every
  second.
- The lost-connection function is called only once per connection and
  not for (queued) errors of an already closed connection, so a late error
  can not disconnect a freshly reconnected device.
- Error messages include the device name (e.g. "ISEG: SerialException: ...").

Automatic reconnect (new Utility/AutoReconnect.py):
- AutoReconnect: after a lost connection, tries to connect silently every
  5 s (laser: 15 s, because a failing telnet attempt blocks up to its
  timeout). Stops on success or when the user presses Connect/Disconnect.
  Logs only the 1st and every 10th failed attempt.
- EventLog: global sink for events; the main window points it to
  DB.insertEvent, so "connection_lost" and "reconnected" end up in the
  Events table.
- Used by PSU, EBIS, Pressure, Laser and Power Meter
  (manualConnect/connectionLost/reconnect).
- Laser: automatic reconnects do NOT acknowledge laser faults (fackSet is
  only sent on a manual/startup connect), so a fault can not be cleared
  without the user noticing.

Remember ports:
- closeEvent stores the last port also if the connection was lost
  (reconnect pending); only a manual disconnect forgets it. Before, a
  device that lost its connection was not auto-connected on the next start.
- Power meter port is now stored/restored and auto-connected on startup
  (GlobalConf.updateConnections(power_meter=...), getConnection('power_meter')).
- New DefaultParams.reconnect_interval_time / reconnect_interval_time_laser.

Tested offscreen: SerialException triggers exactly one lost-connection
call, reconnect attempts, port remembered after loss, manual connect stops
reconnecting, manual disconnect forgets the port, events are logged.

## v0.1.55 (2026-10-18)

**EBIS DeviceWrapper + CommandServer entry, server status in status bar** (589e999)

EBIS (Windows/EBIS.py):
- Uses a DeviceISEGWrapper like the PSU. self.threaded_connection is now a
  property that reads/writes device_wrapper.threaded_connection, so all
  existing code keeps working and the CommandServer always sees the
  current connection.
- The threaded connection now gets self.unconnect as
  connection_aborted_function (as the PSU), so a lost connection resets
  the panel instead of leaving it in "connected" state.

CommandServer (Socket/CommandServer.py, Windows/Main.py):
- New device "EBIS" (only if the EBIS panel is enabled). Example:
  "EBIS:measureCurrent(10)". Note: the channels are the physical MICC
  channels; the pressure interlock still lowers the heating current if a
  command raises it while tripped (it checks the measured current).
- The socket is bound in startServer() instead of __init__ and errors
  (e.g. port already used by a second instance) are caught and logged:
  the GUI starts without the server instead of crashing.
- Tracks connected clients (thread-safe) and has status()/clientCount().
- Also catches ConnectionAbortedError of clients.

Main window: permanent status bar label "CommandServer on localhost:6969,
N clients" (or "not running (reason)"), updated every second; tooltip
lists the available devices.

Tested on a spare port: start, second instance on the same port (not
running, no crash), client count up/down, EBIS answer "not connected".

## v0.1.54 (2026-10-18)

**Fail-safe EBIS pressure interlock with watchdog, states and trip logging** (e313091)

Interlock logic (new Utility/Interlock.py, no GUI/hardware dependency):
- PressureInterlock with InterlockLimits (all pressures in mbar) and
  InterlockState: DISABLED, ARMED, TRIPPED_SOFT, TRIPPED_NO_READING,
  TRIPPED_HARD.
- Hard limit: pressure above limit -> heating current lowered immediately.
- Soft limit: median over the soft duration above limit -> lowered to the
  soft current. Now needs a full window of valid readings (before, a single
  value right after startup could trip it, and zeros from a disconnected
  gauge were part of the median).
- Fail-safe watchdog: if there is no valid pressure (ADC not connected,
  gauge disconnected -> pressure 0, nan, or the readings are older than the
  "No reading timeout") for longer than the timeout, the heating current is
  lowered to the hard-limit current. Before, a missing gauge silently
  passed the check.
- Trips are latched (only escalate) until the user presses "Re-arm".
- Self tests: python -m Utility.Interlock

EBIS panel (Windows/EBIS.py):
- New "Pressure Interlock" group: state LED + text (with max. current and
  trip reason as tooltip), Re-arm button, selected gauge with its last
  pressure and reading age, hard/soft limits in mbar with the new
  ScientificDoubleSpinBox (no more "10^-8 mbar" workaround), currents,
  soft duration and watchdog timeout.
- Fixes the bug that hard/soft limits started at 10 mbar until the
  spinbox was edited (interlock effectively off after every start).
- Limits and the selected gauge are stored in QSettings and restored.
- While tripped, higher heating currents are refused (message box). The
  interlock also compares the measured heating current, so changes from
  scripts/CommandServer are lowered again.

Control tab: pressureCheck() only feeds the interlock now and writes every
new trip to the Events table of the database and to the status bar.

Watchdog display: ThreadedConnection stores the time of the last answer of
the device (secondsSinceLastResult()); new ReadingAgeLabel shows
"Last reading x s ago" (orange > 3 s, red > 10 s) in the connection rows of
PSU, EBIS and Pressure.

Other: ScientificDoubleSpinBox (Layouts.py), GlobalConf.update/getEBISInterlock().

Tested offscreen without hardware (isolated QSettings, no auto connect):
armed/hard trip/refused current/watchdog trip/persistence round trip.

## v0.1.53 (2026-10-18)

**Database: Events and Labels tables, rename-proof history, DB size** (d7174b5)

Database (DB/db.py) - only additive changes, existing tables are untouched;
the new tables are created automatically on the next start:
- New table "Events" (Time, Source, Type, Message, Value) for one-time
  events like interlock trips or lost connections. DB.insertEvent() commits
  immediately and never raises (must not crash e.g. the interlock),
  DB.getEvents() reads them back.
- New table "Labels" (Time, TableName, ColumnName, Label, Unit): the column
  names of the data tables are now treated as stable ids, the human readable
  name lives here with the time it is valid from. DB.updateLabels() only
  writes changed labels, DB.getLabels()/getLabelHistory() read them (cached).
- Parameterized queries (_execute_parameterized, Tables.insert_parameterized)
  for string values.
- getData()/Tables.get() take an optional bucket_seconds argument that
  averages the data in time buckets inside the database (downsampling for
  long time ranges, used by the History tab later).
- DB.getSize() returns the size of the database file + write-ahead log.
- Fixed DB._commit(): next commit time used timedelta(days) instead of
  seconds.

Pressure (Windows/Pressure.py):
- pressure_gauges entries now carry their stable database column, so a
  gauge can be renamed without breaking the history; logging inserts by
  column instead of by position.
- Timestamp of the last successful reading (secondsSinceLastUpdate()) and
  getPressure(name) - groundwork for the interlock watchdog.

GUI:
- Main window registers the current labels of the pressure gauges and the
  PSU channels at startup, shows the version in the window title and has a
  new "Database" menu with the database size and "Open database folder".
- History tab lists the current labels (with unit) instead of the raw
  column names; the tooltip shows the database column and previous names.
  Plot legends/exports use the labels as well.
- (Also contains the already present "Shutting down" log line in Main.py.)

README: new "Database" section explaining data/Labels/Events tables and how
to rename things safely; TODOs updated.

Tested with a scratch DuckDB file (never the live database): table
creation, re-opening, events, label changes/history, bucketed queries and
the History tab offscreen.

## v0.1.52 (2026-10-18)

- Ion Commander v0.1.51 (48ef15f)
**Housekeeping: single version source, gitignore, callback bug fix** (bf8d557)

- Version number now lives only in GlobalConf.version; the splash screen
  reads it from there (no more hard-coded 'v0.1.51' in main.py)
- .gitignore: ignore __pycache__/, *.pyc, .vs/, .vscode/, .mcp.json, .claude/
- Threaded.py: ThreadedConnection.callback() no longer raises ValueError
  when the worker returns a list of deleted callback ids (queue overflow).
  The callbacks of the dropped tasks are removed (pop with default, so
  unknown ids do not raise KeyError) and the call returns early.
- README: TODO section reorganised; all TODOs found in the code are now
  listed (Keithley, Monaco, Laser, PowerMeter, Fitting, LMFConvert, ...),
  new items added (interlock self-test, heating ramp, CommandServer access
  control, DB thinning, changelog), the already fixed
  ConnectionWorker.execute work.append bug is ticked off and a new bug
  (devices forget their port after a lost connection) is listed.

## v0.1.51 (2026-09-11)

- Create LICENSE (949b8de)
**Selectable pressure gauge for EBIS PSU shutdown criteria** (da68aaf)

## v0.1.50 (2026-04-29)

**Added EBIS ramp** (a7784ee)

## v0.1.49 (2026-04-29)

**Added TODOs, corrected EBIS current limits** (199d077)

## v0.1.48 (2026-04-29)

**EBIS current limit implementation** (c270bf3)

## v0.1.47 (2025-11-30)

**Better Error handling for missing TLPMx .dll path** (8fcc41f)

## v0.1.47 (2025-11-27)

**Added ESD pressure view and logging, updated requirements.txt, README.md and .gitignore file, amd provided better example for the scripts** (ade5600)

## v0.1.46 (2025-11-04)

**Added chiller pressure (log, laser/chiller view, history) Autoupdate on history** (9e34ec5)

## v0.1.45 (2025-08-25)

**Updated database - now it magically works** (7de3d32)

## v0.1.44 (2025-08-25)

**Updated db.py for temporary working again** (d345d5b)

## v0.1.43 (2025-08-25)

**Change over from sqlite3 to duckdb** (aa32c96)

## v0.1.42 (2025-08-12)

**Pressure control only triggers if set pressure is above target** (3e3be8a)

## v0.1.42 (2025-07-07)

**Pressure Widgets showing "No pressure available" if unconnected** (4143271)

## v0.1.41 (2025-07-03)

**Different target pressure for hard and soft limits** (d2d44aa)

## v0.1.40c (2025-07-02)

**Using median instead of average for soft limit Also resets the heating current SpinBox value** (0adf90e)

## v0.1.40b (2025-07-02)

**missing line for safe current set + current input range** (ad7648f)

## v0.1.40 (2025-07-02)

**Added controls for the EBIS pressure safety hard limit : instant off if value reached soft limit : off if average pressure over time is above limit this is to survive short pressure spikes** (1daf4f6)

## v0.1.39 (2025-07-02)

- Started to add logging to EBIS (ca3386c)
- better voltage steps (6f8b19f)
- EBIS logging (e84cd98)
- absolute values cathode and repeller values are negative, so not visible when history uses a log graph (1d547d0)
**EBIS logging, pressure regulates EBIS cathode heating current** (dcf5f1c)

## v0.1.38 (2025-05-06)

**(no description)** (8b8e11b)

WAIT command for ScriptServer; also adjusted example script

More Error handling in Threaded classes, especially if the Laser unconnects

## v0.1.37 (2025-04-22)

**View .lmftxt files PowerMeter Server Script support** (eaf76b7)

## v0.1.36 (2025-02-16)

**Better closing - no errors (maybe not the best choices..)** (32afa4c)

ScriptServer now runs in own thread -> works propperly even on errors

## v0.1.35b (2025-02-15)

**Added icons to git** (ecc7e52)

## v0.1.35 (2025-02-15)

**Added Script section to run on socket server** (0c05ac6)

Added repetition rate functionality for Laser

## v0.1.34 (2025-02-13)

**better implementation of Threaded Workers (clean queue if too many)** (d6b1a5d)

Update lmf2txt.exe

Reimplement Laser Frequency better

## v0.1.33 (2025-02-07)

**Updated lmf2txt with more features** (f4668e9)

## v0.1.32b (2025-02-07)

**Re-added lmf2txt converter, but only sourcecodes and latest executable** (06a6df7)

## v0.1.32a (2025-02-07)

**Removed lmf2txt temporary** (c7181e7)

## v0.1.31b (2025-02-07)

**Included combination tool for STL files (only for Windows): STLCombine/STLCombine.exe** (c452878)

## v0.1.31a (2025-02-07)

**Included combination tool for STL files (only for Windows): STLCombine/STLCombine.exe** (3835508)

## v0.1.30 (2025-02-04)

**Laser displayed as disconnected if it is switched off while GUI is running. Same implementation for PSU.** (a486cf2)

## v0.1.29 (2025-01-05)

**Faults table for laser now working properly Better labels in Fitting routines Adjusted Pressure limits Better history plotting** (d47a770)

## v0.1.28 (2025-01-05)

**Create Tip related folders on startup to prevent crashes** (127caad)

## v0.1.27 (2025-01-05)

**Better error handling in Threaded.py** (3b24cfe)

## v0.1.26 (2024-11-13)

**Socket server extended for Laser and PSU classes.** (6031d94)

## v0.1.25 (2024-11-13)

**Socket server fully implemented (not tested yet). Call routines should correspond 1:1 to actual function calls because of ast analysis Removed str arguments in Connection classes again** (2335cc9)

## v0.1.24 (2024-11-12)

**Made socket server working (without arguments) -> will change calls to normal call routines, therefore also "str" annotations will be removed again in Connection Classes** (6e0fa7e)

## v0.1.23 (2024-11-12)

**Implemented Socket Server first draft** (3c8384c)

## v0.1.22 (2024-11-10)

**Fixed Laser Table** (b5db734)

## v0.1.21 (2024-11-10)

**Make FitRoutines accessable by non-QT calls Easier history viewing (time-now button) Added support for Keithley Ampmeter Changed Errortable for Laser (more visually work needed) Pressure in ur(under range) do now have the minimum pressure value Updated threaded connections: do not crash anymore when threads are shut down. Added more control over USB communication** (d5d75d1)

## v0.1.20 (2024-09-17)

**Updated .gitignore file to exclude logs, databases and tips Updated splash screens and logo Added splash screen at shutdown Added description of copy Fitting Parameters button Updated Tip editor functionality Updated Fitting routines for better initial guess therefore faster fitting Updated laser error table (more work probably needed) Updated file operations to encode/decode in 'utf-8'. Changed default debug in DB to False** (08152e1)

## v0.1.19 (2024-09-17)

**Included History viewing of database and exporting from history to csv files Added time selection Added datetime selection** (c478dc2)

## v0.1.18 (2024-09-16)

**Included requirements.txt file Updated colors and moved color functions in separate function class Moved everything into GlobalConf/StylesConf** (b7cdabc)

## v0.1.17b (2024-09-16)

**Deleted solved TODO comments Added some ToolTips** (37cd921)

## v0.1.17 (2024-09-14)

**GlobalConf update screen position Update debug log messages from matplotlib** (0593abd)

## v0.1.16 (2024-09-14)

**Updated ReadMe including matplotlib Minor improvements/bugfixes on layouts (VBoxTitleLayout generation) Added DB support for Laser, PSU and PowerMeter** (2019965)

## v0.1.15 (2024-09-11)

**Implemented Simulation evaluation Tab** (958246c)

## v0.1.14 (2024-09-11)

**Fully implemented PowerMeter Added Latex Label Layout Added fitting option (Gauss & Counts simultaneously) Added copy fitting parameters button** (c17d25f)

## v0.1.13 (2024-09-11)

**Implemented Popout windows for VBoxTitleLayouts** (305afd7)

## v0.1.12 (2024-08-22)

**First implementation of DB to store values permanently. For now only Pressure is supported. Improvements for PowerMeter** (7da6bef)

## v0.1.11 (2024-08-20)

**Update lmf2txt executable Support of different Presure Gauges (added TPF300 with calibration voltages to the mix)** (bddd8b6)

## v0.1.10 (2024-06-30)

**Reading LMFs now possible** (cb30f12)

## v0.1.09b (2024-06-30)

**Updated lmf2txt** (4653ca3)

## v0.1.09 (2024-06-29)

**Included lmf2txt.exe converter program** (7590ff5)

## v0.1.08 (2024-06-16)

**Improved analysis and PowerMeter** (fb72996)

## v0.1.07 (2024-06-13)

**More Power Meter stuff** (521ca90)

## v0.1.06 (2024-06-11)

**Added an editor for Tips** (2a3b077)

## v0.1.05a (2024-06-07)

**Updated plotting for multiple plots: clearing all when clear button is pressed** (29dafd0)

## v0.1.05 (2024-06-07)

**Plotting for multiple plots** (7846bbf)

## v0.1.04 (2024-06-03)

**Better timing display while ramping up PSU** (3594fcf)

## v0.1.03 (2024-06-03)

**Added counting to fit parameters in Analyse-Tab** (6bba5f5)

## v0.1.02b (2024-05-22)

**Updated .gitignore file** (5038ad9)

## v0.1.02 (2024-05-22)

**First powermeter implementation** (cae2511)

## v0.1.01 (2024-04-22)

**Relocated Log Folder** (e79f916)

## v0.1.01 (2024-04-22)

**Save and restore connection settings** (17e28da)

## v0.1.00 (2024-03-04)

**All major functionality concerning operation of connected devices is working stable (over one weekend at least)** (5ce42db)

## v0.0.13 (2024-02-22)

**Mayor update on PSU, EBIS and Pressure communication** (eee64f4)

## v0.0.12b (2024-02-12)

**Improved LogNorm Fitting** (4ce0391)

## v0.0.12 (2024-02-12)

**Improved LogNorm Fitting** (cbedccc)

## v0.0.11 (2024-01-30)

**Updated EBIS and Pressure Improved logging methods applied for all logging-instances** (264d4c4)

## v0.0.10 (2024-01-29)

**Better logging** (eaaac38)

## v0.0.9 (2024-01-17)

**Basic connection of PSU, EBIS and Pressure are done** (c3ce72a)

## v0.0.8 (2024-01-16)

**First test of pressure connection** (df65b34)

## v0.0.7 (2024-01-16)

**Threaded support for Connection Classes** (ffede86)

## v0.0.6 (2024-01-07)

**First draft of complete Control window** (a944f16)

## v0.0.5 (2024-01-05)

**Added First EBIS Control panel** (f512f9c)

## v0.0.4 (2024-01-04)

**Added pressure displays** (fb6212b)

## v0.0.3c (2024-01-04)

**Update .gitignore file** (e91b984)

## v0.0.3b (2024-01-04)

**Add .idea folder to .gitignore** (db9d908)

## v0.0.3a (2024-01-04)

**Delete .idea folder** (7d31550)

## v0.0.3 (2024-01-04)

**Updated all function names to follow CamelCase convention Better Indicator Light** (4a860ed)

## v0.0.2 (2024-01-03)

**Minor improved Splash screen class** (16ebd1a)

## v0.0.1 (2024-01-02)

- first commit (2c049f8)
- test123 (b34163d)
- Get project up to date (f25d8a9)
- Better Readme Better Colors Better Layout Comments to self-compilation file .gitignore file added (5b951f9)
- Update readme (0f473fd)
- Update readme Update styles Redo complete layout, make expendable (b6db21a)
- Forgot MainWindow lol (a844464)
- Allow drag and drop on Analyse.py window (fd4bc67)
- Update README.md (16d4a2f)
- Update readme (bc695cd)
- Update readme (07f18a2)
- blabla (e5edc7e)
- Update readme Restructure everything Add RNDIS communicaion with Monaco laser (b3537a5)
- Update and implement more functionality for Monaco Laser (6e87615)
- Introduce communication to LucidControl and therefore to Thyracont pressure gauge Update layout Small improvements (4443343)
**Improved Splash screen and logo** (175a0ae)

