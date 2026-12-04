# Ion Commander CommandServer

The CommandServer lets other programs (Python, LabVIEW, MATLAB, PowerShell, an AI assistant, ...) use the devices
that are connected in the Ion Commander GUI. It is a plain TCP text protocol: send `DEVICE:function(arguments)`, get
`STATE:answer` back. The scripts of the Scripts tab use the same server.

**For an AI assistant or a quick start:** read [Quick start](#quick-start), [Protocol](#protocol) and
[Rules and pitfalls](#rules-and-pitfalls); then look up functions in the [Function reference](#function-reference).
Only use reading functions unless the user asked you to change something on a device.

## Contents
- [Quick start](#quick-start)
- [Connection](#connection)
- [Protocol](#protocol)
- [Arguments](#arguments)
- [Devices](#devices)
- [Common commands](#common-commands)
- [Clients](#clients)
- [Access and password](#access-and-password)
- [CommandServer tab](#commandserver-tab)
- [Rules and pitfalls](#rules-and-pitfalls)
- [Scripts or direct commands?](#scripts-or-direct-commands)
- [Function reference](#function-reference)

## Quick start

The GUI must be running (the server starts with it). The status bar of the GUI (bottom right) shows
`CommandServer on localhost:6969, 0 clients`, the tab `CommandServer` shows the clients and their commands.

```python
import socket

with socket.create_connection(('127.0.0.1', 6969), timeout=10) as s:
    s.sendall(b'PSU:measureVoltage(0)\n')   # one command per line ...
    print(s.makefile().readline())          # ... the answer is one line: "0:1234.5"
```

Or with the client of this repository (`Socket/CommandClient.py`, standard library only, can be copied):

```python
from Socket.CommandClient import CommandClient

with CommandClient() as client:
    print(client.query('PRESSURE'))                 # (0, 'Ok') if the pressure gauges are connected
    print(client.value('PRESSURE:getPressure(0)'))  # 2.3e-08 (mbar, as float)
    print(client.value('PSU:measureVoltage([0, 1])'))  # [1234.5, -20.1]
```

A one-liner for a terminal (PowerShell, `python` of the venv):

```powershell
venv\Scripts\python.exe -c "from Socket.CommandClient import CommandClient; print(CommandClient().value('PRESSURE:getPressureAll()'))"
```

## Connection

| | |
|---|---|
| Transport | TCP, one connection per client, it can stay open for many commands |
| Host | `localhost` (only programs on the same PC can connect) |
| Port | `6969` |
| Encoding | UTF-8 |
| Clients | up to 10 at the same time (plus the Scripts tab) |
| Messages | one command per line, one answer line per command (`\n` at the end) |
| Authentication | optional: read only, or a password for all functions (see [Access and password](#access-and-password)) |

Host, port and the number of clients are set in the GUI under `Settings > Preferences... > CommandServer`
(`cs_host`, `cs_port`, `cs_max_connections`, applied with `Restart` in the CommandServer tab or after a restart of the GUI).
To allow other PCs, set the host to the IP address of this PC or to `0.0.0.0`. With full access anybody who can reach the
port can switch high voltages and the laser: use "Read only" or "Password" and a protected lab network.

If the port is used by another program (e.g. a second Ion Commander), the GUI still runs without the server and the
status bar shows `CommandServer not running (port 6969: ...)`.

Every connection is logged as event in the database (`client_connected` with the address, `client_disconnected` with
the duration and the number of commands) and marked in the History plots. Connections of the Scripts tab are not logged
(the script start and end are). So keep one connection open for many commands instead of connecting for every command.

## Protocol

**Request:** one command per line, terminated by `\n` (`\r\n` works too):

| Request | Meaning |
|---|---|
| `DEVICE` | Is the device connected in the GUI? |
| `DEVICE:function(arguments)` | Calls the function of the device (Python syntax, see [Arguments](#arguments)) |
| `ACCESS` | Access of this connection: `Full access` or `Read only` |
| `LOGIN <password>` | All functions for this connection (access "Password", see [Access and password](#access-and-password)) |
| `help` (also `?`, `-h`, `--help`) | Short help text |

**Answer:** one line `STATE:text\n`. `text` is `str()` of the return value of the function, e.g.
`0:1234.5`, `0:[1.0, 2.0]`, `0:(1.2e-09, 3e-12, 10)`, `0:None` (function without return value, e.g. a set
function), `0:Ok` (device connected). Line breaks inside the text are sent as the two characters `\n`.

| State | Meaning | Example answer |
|---|---|---|
| `0` | No error | `0:1234.5` |
| `1` | The device or the function raised an error: unknown device, unknown function, wrong arguments, device error | `1:'ISEGConnection' object has no attribute 'nothing'`, `1:ISEGConnection.voltageSet() missing 1 required positional argument: 'voltage'` |
| `2` | The device is not connected in the GUI | `2:Device connection is not established` |
| `3` | The command could not be parsed (not a function call, arguments are not literals) | `3:Got error while parsing function call "PSU:measureVoltage" with error: The provided string is not a function call` |
| `4` | The function could not be started (e.g. the queue of the device is full) | `4:Got error while calling function ...` |
| `5` | Not allowed: functions of the connection itself (`open`, `close`, `read`, ...) or, with read-only access, a function that changes something | `5:"voltageSet" is not allowed: this connection can only read ...` |
| `6` | `LOGIN` failed (wrong password or no password set in the GUI) | `6:Wrong password, access: read only` |

Unknown devices answer `1:Device XYZ not in device list dict_keys(['PSU', ...])`.

**Timing:** the command is put into the queue of the device (the same queue the GUI uses for its regular readings)
and answered when the device has executed it, typically within 10-200 ms. Some functions take longer, e.g.
`ELECTROMETER:readAverage(100)` or `DELAY` moves that wait for the motor.

**Framing:** commands and answers are lines. Read the answer until `\n` (it can arrive in several network packets).
Several commands can be sent at once (one per line), the answers come in the same order for the commands of one device;
commands for different devices can be answered in another order (every device has its own queue), so it is simplest to
send one command and wait for its answer. For commands in parallel, open several connections.
Clients written before the framing (no `\n`) still work: a text without `\n` is taken as one command if nothing follows
within 0.3 s (the answer then has a `\n` at the end).

## Arguments

Arguments are **Python literals**, parsed with `ast.literal_eval`:

| Type | Examples |
|---|---|
| Numbers | `5`, `-3.5`, `1e-8` |
| Strings (quoted) | `'AUTO'`, `"D:/data/run1.lmf"` |
| Booleans / None | `True`, `False`, `None` |
| Lists, tuples, dicts | `[0, 1, 2]`, `(1, 1)` |
| Keyword arguments | `PSU:voltageSet(channel=0, voltage=100)` |

**No math, no variables, no placeholders:** `PSU:voltageSet(0, 50*2)` fails with state 3. Calculate the value in
your program. (Math, `%` and `$variables` only exist in the script language of the Scripts tab, which sends the
calculated values.)

Arguments typed as enums in the reference can not be sent as enum. Integer enums are given as their number (e.g.
`attribute` of the power meter: `0` set value, `1` minimum, `2` maximum, `3` default, so `POWER:getWavelength(0)`),
others only if the function also accepts a number or string, e.g. `ELECTROMETER:setCurrentRange('AUTO')` or
`ELECTROMETER:setCurrentRange(2e-9)`. The values of an enum are in the source file of the class.

The PSU/EBIS `channel` argument accepts `0`, `[0, 2]`, `'0-3'` or `'0,2,5-7'`; with several channels the answer is a
list (one value per channel).

## Devices

| Device | Panel | Connection class (functions) |
|---|---|---|
| `PSU` | Control tab, PSU (ISEG crate power supply) | `ISEGConnection` (`Connection/ISEG.py`) |
| `EBIS` | Control tab, EBIS (ISEG power supply of the EBIS), only if the EBIS panel is enabled | `ISEGConnection` (`Connection/ISEG.py`) |
| `LASER` | Control tab, Laser (Coherent Monaco) | `MonacoConnection` (`Connection/Monaco.py`) |
| `DELAY` | Control tab, Delay Stage (stepper motor, Arduino) | `AdjustableDelayStage` (`Connection/AdjustableDelayStage.py`) |
| `PRESSURE` | Control tab, Pressure (LucidControl ADC, 4 gauges on channels 0-3) | `MixedPressureConnection` (`Connection/MixedPressure.py`) |
| `POWER` | Monitor tab, Power Meter (Thorlabs) | `TLPMxConnection` (`Connection/TLPMx.py`) |
| `CAMERA` | Monitor tab, Camera (FLIR/Teledyne) | `CameraConnection` (`Connection/Camera.py`) |
| `ELECTROMETER` | Monitor tab, Electrometer (Keithley 6514) | `KeithleyPAmeterConnection` (`Connection/KeithleyPAmeter.py`) |
| `COBOLD` | Measure tab (CoboldPC); **not available** while the Measure tab is disabled | `CoboldConnection` (`Connection/Cobold.py`) |

The devices are connected and disconnected in the GUI (connection button of the panel), not via the server. Check a
device with the plain device name: `PSU` answers `0:Ok` or `2:Device connection is not established`.
The pressure gauges on the RS485 bus are not available via the server (only the 4 LucidControl channels).

## Common commands

Reading (safe):

| Command | Answer |
|---|---|
| `PSU:measureVoltage(0)` | measured voltage of channel 0 in V, e.g. `0:1234.5` |
| `PSU:measureCurrent('0-3')` | measured currents of channels 0-3 in A (list) |
| `PSU:readVoltage(0)` | voltage set value of channel 0 in V |
| `PSU:readVoltageOn(0)` | output of channel 0 on? |
| `EBIS:measureVoltage(1)` | same functions as the PSU |
| `PRESSURE:getPressure(0)` | pressure of gauge 0 in mbar |
| `PRESSURE:getPressureAll()` | pressures of all 4 gauges in mbar (tuple) |
| `ELECTROMETER:getLastData()` | latest reading (no new measurement) |
| `ELECTROMETER:readCurrent()` | one new current reading in A |
| `ELECTROMETER:readAverage(10)` | `(mean, standard deviation, number of valid readings)` of 10 readings |
| `POWER:measurePower()` | laser power (in W, the unit set in the power meter) |
| `POWER:getWavelength(0)` | wavelength set in the power meter in nm (0 = set value) |
| `DELAY:getTime()` | delay in ps relative to the zero position |
| `DELAY:getStatus()` | position, moving, enabled, limit switches |
| `CAMERA:getExposure()` / `CAMERA:getGain()` | exposure in µs / gain in dB |
| `CAMERA:captureImage('scan_1')` | takes one image, saves it as `Images/scan_1_<date>_<time>.png/.npy`, answers `{'x', 'y', 'fwhm_x', 'fwhm_y'` (px)`, 'maximum', 'saturation'` (%)`, 'file'}`, with "Scale" in the camera panel also `'x_um', 'y_um', 'fwhm_x_um', 'fwhm_y_um'` |
| `LASER:lGet()` | laser state: 0 standby, 1 fault, 2 ready, 3-22 starting, 24 on, 27-30 stopping |
| `LASER:sGet()` | shutter state (0 closed, 1 open) |
| `LASER:rlGet()` / `LASER:rrGet()` / `LASER:mrrGet()` | output AOM level in % / output repetition rate / amplifier repetition rate in kHz |
| `LASER:pwGet()` | pulse width in fs |
| `LASER:chtGet()` | chiller temperature |
| `LASER:dafGet()` | descriptions of the active faults (empty if none) |

Changing something (only on purpose, check the panel limits yourself):

| Command | Effect |
|---|---|
| `PSU:voltageSet(0, 100)` | sets the voltage of channel 0 to 100 V (ramps with the configured speed if the output is on) |
| `PSU:voltageOn(0)` / `PSU:voltageOff(0)` | switches the high voltage of channel 0 on/off |
| `PSU:currentSet(0, 1e-4)` | sets the current set value (Iset) of channel 0 in A |
| `DELAY:moveToTime(12.5)` | moves the delay stage to 12.5 ps (answers `OK` or `ERR ...`) |
| `POWER:setWavelength(1030)` | sets the wavelength of the power meter in nm |
| `CAMERA:setExposure(20000)` | exposure in µs |
| `ELECTROMETER:setZeroCheck(False)` | zero check off |
| `LASER:rlSet(23)` / `LASER:rrSet(10)` / `LASER:pwSet(300)` | output AOM level in %, repetition rate, pulse width in fs |
| `LASER:sSet(1)`, `LASER:lSet(1)` | **opens the shutter / starts the laser: only if a person in the lab asked for it** |

The checks of the GUI are **not** applied to server commands: the limits of the input fields and the allowed EBIS
potential differences are not checked (the EBIS pressure interlock still checks the measured heating current).

## Clients

### Python (recommended): `Socket/CommandClient.py`

```python
from Socket.CommandClient import CommandClient, CommandError

with CommandClient(host='localhost', port=6969, timeout=10) as client:
    if not client.isConnected('ELECTROMETER'):
        raise SystemExit('Connect the electrometer in the GUI first')

    state, answer = client.query('ELECTROMETER:readAverage(10)')   # raw: (0, '(1.2e-09, 3e-12, 10)')
    mean, std, n = client.value('ELECTROMETER:readAverage(10)')     # parsed Python value

    # a voltage scan: set, wait, read
    import time
    for voltage in range(0, 101, 10):
        client.value(f'PSU:voltageSet(2, {voltage})')
        time.sleep(2)
        print(voltage, client.value('PSU:measureVoltage(2)'), client.value('ELECTROMETER:readCurrent()'))
    client.value('PSU:voltageSet(2, 0)')
```

`value()` raises `CommandError` (with `.state` and `.answer`) if the state is not 0, `query()` returns the state.
The file only uses the standard library: copy it into another project to use it there.

### Python without the client

```python
import socket

def query(sock: socket.socket, reader, command: str) -> tuple[int, str]:
    sock.sendall(f'{command}\n'.encode('utf-8'))
    state, _, answer = reader.readline().rstrip('\n').partition(':')
    return int(state), answer

with socket.create_connection(('127.0.0.1', 6969), timeout=10) as sock:
    reader = sock.makefile('r', encoding='utf-8')
    print(query(sock, reader, 'PRESSURE:getPressureAll()'))
```

### PowerShell

```powershell
$client = New-Object System.Net.Sockets.TcpClient('127.0.0.1', 6969)
$stream = $client.GetStream()
$writer = New-Object System.IO.StreamWriter($stream); $writer.AutoFlush = $true
$reader = New-Object System.IO.StreamReader($stream)
$writer.WriteLine('PRESSURE:getPressure(0)')
$reader.ReadLine()    # 0:2.3e-08
$client.Close()
```

### Other languages

Any language with TCP sockets works the same way (LabVIEW: TCP Open/Write/Read in CRLF mode, MATLAB: `tcpclient` with
`writeline`/`readline`): connect, write the command as one UTF-8 line, read one line, split it at the first `:`.
Connect to `127.0.0.1` instead of `localhost`: the server only listens on IPv4 and Windows first tries IPv6 for
`localhost`, which takes about 2 s (`CommandClient` does this by itself).

## Access and password

The access of external clients is set in the CommandServer tab (stored, applied immediately, also to connected clients).
The scripts of the Scripts tab always have full access.

| Access | External clients can call |
|---|---|
| Full access | every function (default) |
| Read only | only functions that read: names starting with `get`, `is`, `has`, `read`, `measure`, `identification` and the laser functions ending with `Get` (e.g. `PSU:measureVoltage(0)`, `LASER:rlGet()`); everything else is answered with state 5 |
| Password | like "Read only"; after `LOGIN <password>` all functions for this connection (`CommandClient.login(password)`) |

The password is set with `Set password...` in the tab; only a salted hash is stored. A wrong password is answered after
1 s (state 6) and logged as event `login_failed`, a successful login as `login`. Functions of the connection itself
(`open`, `close`, `read`, `readline`, `write`, `query`, ...) are never allowed (state 5).

```python
with CommandClient() as client:
    client.login('secret')                  # only needed with the access "Password"
    print(client.access())                  # "Full access"
    client.value('PSU:voltageSet(0, 100)')
```

## CommandServer tab

- State (running, address, start time, devices) and `Restart`: stops the server, closes all connections (running scripts
  stop) and starts it again with host, port and number of clients of the preferences. Restarts are logged as events.
- Access of external clients and the password (see above).
- Connected clients: address, script or external, connect time, number of commands, access, last command.
- The last 1000 commands and answers; commands of scripts only with "Show the commands of scripts".
- "Log commands of external clients": every command and answer of external clients into `log/logs/commandserver_<date>.log`.
- The status bar (bottom right) shows the state too, a click on it opens the tab.

## Rules and pitfalls

- **One command per line**, read the answer until the line end (see [Framing](#protocol)).
- **Keep the connection open** for many commands: every connect/disconnect is logged as event (see [Connection](#connection)).
- **Always use a timeout.** If a device loses its connection while executing a command, the GUI starts reconnecting
  and this command is never answered.
- **Never call `open` or `close`** (or other functions of the connection itself like `read`, `write`, `query`): they
  open/close or confuse the connection of the GUI. Connect/disconnect devices with the buttons of the GUI.
- The GUI polls the devices in the same queue: very frequent commands (many per second) slow down the GUI readings.
- `CAMERA:grabImage()` is not useful via the server (the answer is the text of a numpy array, shortened by numpy):
  use `CAMERA:captureImage('name')`, it saves the image and answers the beam statistics and the file.
- Answers are text: `nan`, `inf`, enums and objects (e.g. `DELAY:getStatus()`) are their Python `str()`.
- Functions that do not exist on the device are only found when they are called (state 1); the
  [Function reference](#function-reference) lists all functions.
- The laser and the high voltages are dangerous: do not start the laser, open the shutter or switch on high voltages
  unless a person in the lab asked for it.

## Scripts or direct commands?

The Scripts tab (`Scripts/*.lsd`, documented in the README and in `Scripts/example.lsd`) sends exactly these commands
with a fixed time per step, loops, ranges, math and a results CSV, and it checks the functions and their arguments
while editing. Scripts can also wait for a condition (`WAIT_UNTIL PRESSURE:getPressure(0) < 1E-8 TIMEOUT 3600`), use
values read from a device (`VAR i = ELECTROMETER:readAverage(10)`, then `$i` in the following commands; with
`FALLBACK <value>` the script goes on with that value if the device answers with an error) and branch
(`IF $i > 1E-9` with an indented block, `ELSE`, `BREAK` to leave a loop). Use a script for scans that are written by hand;
use the CommandServer directly from your own program when you need more logic (fits, combining with other instruments).

## Function reference

All public functions of the connection classes can be called. The arguments are the ones of the Python function
(without `self`); the descriptions are the first lines of the docstrings, the full documentation is in the source
files (and shown as tooltip in the script editor). Set functions return `None` unless written otherwise.

<!-- BEGIN FUNCTION REFERENCE (generated by Utility/CommandServerDoc.py, do not edit by hand) -->

### PSU

PSU panel (Control tab), ISEG crate power supply. Class `ISEGConnection` in `Connection/ISEG.py`, 156 functions.

| Function | Arguments | Description |
|---|---|---|
| `clean` | `()` | **Do not call** (low level, used by the GUI itself). Clean connection |
| `clearStatus` | `()` | Clear the Module Event Status and all Channel Event Status registers |
| `close` | `()` | **Do not call** (low level, used by the GUI itself). Closes the connection |
| `configureAdjustGet` | `()` | Query the fine adjustment state |
| `configureAdjustSet` | `(adjust: bool \| int)` | Set the fine adjustment function on (1) or off (0). Factory default is adjustment on. |
| `configureAverageGet` | `()` | Query the digital filter averaging steps |
| `configureAverageSet` | `(average: int)` | Set the number of digital filter averaging steps. Factory default is 64. |
| `configureCanAddressGet` | `()` | Query the modules CAN bus address |
| `configureCanAddressSet` | `(address: int)` | Set the modules CAN bus address (0…63). Can only be set in configuration mode. |
| `configureCanBitrateGet` | `()` | Query the modules CAN bus bit rate |
| `configureCanBitrateSet` | `(bitrate: int)` | Set the CAN bus bit rate to 125 kBit/s or 250 kBit/s. Can only be set in configuration mode. |
| `configureEventChannelMaskGet` | `()` | Query the Module Event Channel Mask register |
| `configureEventChannelMaskSet` | `(word: int)` | Set the Module Event Channel Mask register |
| `configureEventClear` | `()` | Reset the Module Event Status register |
| `configureEventMaskGet` | `()` | Query the Module Event Mask register |
| `configureEventMaskSet` | `(word: int)` | Set the Module Event Mask register |
| `configureEventResetMask` | `(event: int)` | Clears single bits or bit combinations in the Module Event Status register by writing a one to the corresponding bit position. |
| `configureInhibitActionGet` | `(channel: int \| str \| list)` | Query the action that should happen when an External Inhibit for the channel occurs |
| `configureInhibitActionSet` | `(channel: int, action: int)` | Set the action that should happen when an External Inhibit for the channel occurs Action: 0 – no action, status flag External Inhibit will be set 1 – turn off the channel with ramp 2 – shut down the channel without ramp 3 – shut down the whole module without |
| `configureKillGet` | `()` | Query the current value for the kill enable function |
| `configureKillSet` | `(kill: bool \| int)` | Set function kill enable (1) or kill disable (0). Factory default is Kill Disable. |
| `configureMiccGet` | `()` | Query the current state of the user calibration confirmation |
| `configureMiccSet` | `(state: bool \| int)` | Set the current state of the user calibration confirmation |
| `configureOutputModeGet` | `(channel: int \| str \| list)` | Query the configured channel output mode |
| `configureOutputModeList` | `(channel: int)` | Query the available channel output modes as list |
| `configureOutputModeSet` | `(channel: int, mode: int)` | Set the channel output mode. Only values that are contained in output mode list are allowed. |
| `configureOutputPolarityGet` | `(channel: int \| str \| list)` | Query the current output polarity |
| `configureOutputPolarityList` | `(channel: int)` | Query the available channel output polarities |
| `configureOutputPolaritySet` | `(channel: int, positive: bool)` | Set output polarity (positive = p, negative = n) |
| `configureRampCurrentDownGet` | `(channel: int \| str \| list)` | Query the channel current ramp down speed in Ampere/second |
| `configureRampCurrentDownSet` | `(channel: int, speed: float)` | Set the channel current ramp down speed in Ampere/second |
| `configureRampCurrentGet` | `()` | Query the module current ramp speed in percent/second |
| `configureRampCurrentSet` | `(speed: float)` | Set the module current ramp speed in percent/second |
| `configureRampCurrentSetChannel` | `(channel: int, speed: float)` | Set the channel current ramp speed for up and down direction in Ampere/second |
| `configureRampCurrentUpGet` | `(channel: int \| str \| list)` | Set the channel current ramp up speed in Ampere/second |
| `configureRampCurrentUpSet` | `(channel: int, speed: float)` | Set the channel current ramp up speed in Ampere/second |
| `configureRampVoltageDownGet` | `(channel: int \| str \| list)` | Query the channel voltage ramp down speed in Volt/second |
| `configureRampVoltageDownSet` | `(channel: int, speed: float)` | Set the channel voltage ramp down speed in Volt/second |
| `configureRampVoltageGet` | `()` | Query the module voltage ramp speed in percent/second |
| `configureRampVoltageSet` | `(speed: float)` | Set the module voltage ramp speed in percent/second |
| `configureRampVoltageSetChannel` | `(channel: int, speed: float)` | Set the channel voltage ramp up speed in Volt/second |
| `configureRampVoltageUpGet` | `(channel: int \| str \| list)` | Set the channel voltage ramp up speed in Volt/second |
| `configureRampVoltageUpSet` | `(channel: int, speed: float)` | Set the channel voltage ramp up speed in Volt/second |
| `configureSerialBaudrateGet` | `()` | Query the devices serial baud rate |
| `configureSerialBaudrateSet` | `(word: int)` | Dynamically switches the serial connection to 115200 Baud. If the devices supports baud rate switches, it answers with 115200 and uses this new baudrate afterwards. Therefore, the recommended command to change to the higher baud rate is: ':CONF:SERIAL:BAUD 115200;BAUD?' Note: The device switches back to 9600 baud after 10 seconds without serial communication or after any power cycle. |
| `configureSerialEchoGet` | `()` | Query if there is serial echo is enabled (1) or disabled (0) |
| `configureSerialEchoSet` | `(echo: bool \| int)` | Sets the serial echo: 1: The device echos all characters received on the serial interface (factory default) 0: The device does not echo received characters on the serial interface. |
| `configureTripActionGet` | `(channel: int \| str \| list)` | Query the action that should happen when a current trip for the channel occurs |
| `configureTripActionSet` | `(channel: int, action: int)` | Set the action that should happen when a current trip for the channel occurs Action: 0 – no action, status flag Trip will be set after timeout 1 – turn off the channel with ramp 2 – shut down the channel without ramp 3 – shut down the whole module without ramp 4 – disable the Delayed Trip function |
| `configureTripTimeGet` | `(channel: int \| str \| list)` | Query the programmed trip timeout in milliseconds |
| `configureTripTimeSet` | `(channel: int, time: int)` | Set the trip timeout with one millisecond resolution |
| `crateEventClear` | `()` | Clears the Crate Controller Event Status register |
| `crateEventMaskQuery` | `()` | Queries the Crate Controller Event Mask register |
| `crateEventMaskSet` | `(mask: int)` | Sets the Crate Controllers Event Mask register |
| `crateEventResetMask` | `(reset_mask: int)` | Clears the given bits in the ResetMask |
| `crateEventStatus` | `()` | Queries the Crate Controller Event Status register |
| `crateFanSpeed` | `()` | Returns the crates fan speed in percent |
| `cratePowerQuery` | `()` | Returns 0 if the crate backplane is powered off, or 1 if the backplane is powered on |
| `cratePowerSet` | `(on: bool \| int)` | CC24: Turn the crate backplane off (0) resp. on (1) |
| `crateStatus` | `()` | Returns the CC24 Crate Controller Status register |
| `crateSupply` | `(x: int)` | Query the crate controller supply voltage x, for x = 0: +24 V High voltage backplane 2: +5 V High voltage backplane 5: +5 V CC24 intern 6: +3.3 V CC24 intern 7: 230 V AC line power 8: +24 V UPS Battery 9: Safety Loop Voltage |
| `crateTemperature` | `(y: int)` | Queries the crate controllers temperatures that effect fan regulation. y = 0, y = 1: CC24 internal temperature sensors, y = 2: highest module temperature in the crate |
| `currentBoundarySet` | `(channel: int, current: float)` | Set the channel current bounds Ibounds in Ampere |
| `currentSet` | `(channel: int, current: float)` | Set the channel current set Iset in Ampere |
| `eventClear` | `(channel: int \| str \| list)` | Clear the Channel Event Status register |
| `eventMask` | `(channel: int, word: int)` | Set the Channel Event Mask register |
| `eventResetMask` | `(channel: int, word: int)` | Clears single bits or bit combinations in the Channel Event Status register by writing a one to the corresponding bit position |
| `gotoLocal` | `()` | Goto Local: Front panel buttons and rotary encoders are enabled |
| `identification` | `()` | Query the module identification |
| `instructionSetGet` | `()` | Query the currently selected instruction set. All devices support the EDCP command set. Some devices (HPS, EHQ) support further command sets, refer to the devices manual for them. |
| `instructionSetSet` | `(instruction_set: str)` | Switch the device to the EDCP command set. Only for devices that support other command sets beside EDCP. For HPS and EHQ with other command sets, refer to the devices manual. This setting is permanent. |
| `localLockout` | `()` | Local Lockout: Front panel buttons and rotary encoders are disabled. The device can only be controlled remotely. |
| `measureCurrent` | `(channel: int \| str \| list)` | Query the measured channel current in Ampere |
| `measureVoltage` | `(channel: int \| str \| list)` | Query the measured channel voltage in Volt |
| `open` | `()` | **Do not call** (low level, used by the GUI itself). Opens the connection |
| `operationComplete` | `()` | Query the operation complete status, "1" when all commands before this query have been processed |
| `read` | `(count: int = 1024)` | **Do not call** (low level, used by the GUI itself). Read defined length of output bytes |
| `readChannelControl` | `(channel: int \| str \| list)` | Query the Channel Control register |
| `readChannelEventMask` | `(channel: int \| str \| list)` | Query the Channel Event Mask register |
| `readChannelEventStatus` | `(channel: int \| str \| list)` | Query the Channel Event Status register |
| `readChannelStatus` | `(channel: int \| str \| list)` | Query the Channel Status register |
| `readCurrent` | `(channel: int \| str \| list)` | Query the current set Iset in Ampere |
| `readCurrentBoundaries` | `(channel: int \| str \| list)` | Query the channel current bounds Ibounds in Ampere |
| `readCurrentLimit` | `(channel: int \| str \| list)` | Query the current limit Ilim in Ampere |
| `readCurrentLimitModule` | `()` | Query the module current limit in percent |
| `readCurrentMode` | `(channel: int \| str \| list)` | Query the configured channel current mode in Ampere |
| `readCurrentModeList` | `(channel: int \| str \| list)` | Query the available channel current modes as list which corresponds to the request configureOutputModeList() |
| `readCurrentNominal` | `(channel: int \| str \| list)` | Query the channel current nominal in Ampere, answer is absolute value |
| `readFirmwareName` | `()` | Query the modules firmware name |
| `readFirmwareRelease` | `()` | Query the firmware release version |
| `readline` | `()` | **Do not call** (low level, used by the GUI itself). Reads output line |
| `readModelNumberOfChannels` | `()` | Query the number of channels in the module |
| `readModelSetvalueChanges` | `()` | Query the setvalue changes counter. This counter is incremented each time a set value (like voltage set or a ramp speed) is changed by interface, front panel or an internal event. |
| `readModelSupplyNegative12V` | `()` | Query the module supply voltage -12 Volt |
| `readModelSupplyNegative24V` | `()` | Query the module supply voltage -24 Volt |
| `readModelSupplyPositive12V` | `()` | Query the module supply voltage +12 Volt |
| `readModelSupplyPositive24V` | `()` | Query the module supply voltage +24 Volt |
| `readModelSupplyPositive3V` | `()` | Query the module supply voltage +3 Volt |
| `readModelSupplyPositive5V` | `()` | Query the module supply voltage +5 Volt |
| `readModelTemperature` | `()` | Query the module temperature in degree Celsius |
| `readModuleControl` | `()` | Query the Module Control register |
| `readModuleEventChannelMask` | `()` | Query the Module Event Channel Mask register |
| `readModuleEventChannelStatus` | `()` | Query the Module Event Channel Status register |
| `readModuleEventMask` | `()` | Query the Module Event Mask register |
| `readModuleEventStatus` | `()` | Query the Module Event Status register |
| `readModuleIdentification` | `(slot: int)` | Read the module identification for a specific slot |
| `readModuleList` | `()` | Query which slots are available and returns a comma separated list. |
| `readModuleStatus` | `()` | Query the Module Status register |
| `readModuleSupply` | `(index: int)` | Query one of the module supplies specified by Index: 0: +24 V external supply 1: -24 V external supply 2: +5 V external supply 3: +15 V internal supply 4: -15 V internal supply 5: +5.0 V internal supply 6: +3.3 V intern supply |
| `readRampCurrent` | `(channel: int \| str \| list)` | Query channel current ramp speed in Ampere/second |
| `readRampCurrentMax` | `(channel: int \| str \| list)` | Query channel current ramp speed maximum in Ampere/second |
| `readRampCurrentMin` | `(channel: int \| str \| list)` | Query channel current ramp speed minimum in Ampere/second |
| `readRampCurrentSpeedModule` | `()` | Query the module current ramp speed in percent/second |
| `readRampVoltage` | `(channel: int \| str \| list)` | Query the channel voltage ramp speed in Volt/second |
| `readRampVoltageMax` | `(channel: int \| str \| list)` | Query channel voltage ramp speed maximum in Volt/second |
| `readRampVoltageMin` | `(channel: int \| str \| list)` | Query channel voltage ramp speed minimum in Volt/second |
| `readRampVoltageSpeedModule` | `()` | Query the module voltage ramp speed in percent/second |
| `readVoltage` | `(channel: int \| str \| list)` | Query the voltage set Vset in Volt |
| `readVoltageBoundaries` | `(channel: int \| str \| list)` | Query the channel voltage bounds Vbounds in Volt |
| `readVoltageEmergency` | `(channel: int \| str \| list)` | Query the channel control bit Set Emergency Off |
| `readVoltageLimit` | `(channel: int \| str \| list)` | Query the voltage limit Vlim in Volt |
| `readVoltageLimitModule` | `()` | Query the module voltage limit in percent |
| `readVoltageMode` | `(channel: int \| str \| list)` | Query the configured channel voltage mode with polarity sign in Volt |
| `readVoltageModeList` | `(channel: int \| str \| list)` | Query the available channel voltage modes as list which corresponds to the request configureOutputModeList() |
| `readVoltageNominal` | `(channel: int \| str \| list)` | Query the channel voltage nominal Vnom in Volt |
| `readVoltageOn` | `(channel: int \| str \| list)` | Query the channel control bit Set On |
| `resetDevice` | `()` | Reset the device to save values: • turn high voltage off with ramp for all channel • set voltage set Vset to zero for all channels • set current set Iset to the current nominal for all channels |
| `systemUserCalibrationActiveGet` | `(channel: int \| str \| list)` | MICC user calibration: True if the user calibration of the channel is active |
| `systemUserCalibrationActiveSet` | `(channel: int, state: bool \| int)` | MICC user calibration: activates/deactivates the user calibration of the channel (only in configuration mode) |
| `systemUserCalibrationLoad` | `(channel: int)` | MICC user calibration: reads back the stored configuration of the channel, discards all changes since the last WRITE (only in configuration mode) |
| `systemUserCalibrationWrite` | `(channel: int)` | MICC user calibration: performs the user calibration of the channel and stores all configured and calculated values PERMANENTLY in the flash memory of the device (only in configuration mode) |
| `systemUserConfigurationGet` | `()` | Returns 1 in configuration mode, otherwise 0 |
| `systemUserConfigurationReset` | `()` | Set the device back to normal mode |
| `systemUserConfigurationSave` | `()` | SHR: Saves the changed output mode or polarity to icsConfig.xml |
| `systemUserConfigurationSet` | `(serial_number: int)` | Set the device to configuration mode to change the CAN bitrate or address. Only possible if all channels are off. As parameter, the device serial number must be given. For MICC, this also switches the device in a mode where user calibration is possible. |
| `systemUserCurrentLimitGet` | `(channel: int \| str \| list)` | MICC user calibration: software current limit of the channel in Ampere (appears as nominal current in normal operation) |
| `systemUserCurrentLimitSet` | `(channel: int, limit: float)` | MICC user calibration: sets the software current limit of the channel in Ampere (0 ... Inom,hw; only in configuration mode, stored with <systemUserCalibrationWrite>) |
| `systemUserCurrentNominalGet` | `(channel: int \| str \| list)` | MICC user calibration: hardware nominal current Inom,hw of the channel in Ampere |
| `systemUserCurrentNominalSet` | `(channel: int, nominal: float)` | MICC user calibration: sets the hardware nominal current Inom,hw of the channel in Ampere (must match the hardware of the module; only in configuration mode, stored with <systemUserCalibrationWrite>) |
| `systemUserEPUGet` | `(channel: int \| str \| list)` | MICC user calibration: True if the channel is configured as EPU (electronic polarity switch by the sign of Vset) |
| `systemUserEPUSet` | `(channel: int, state: bool \| int)` | MICC user calibration: configures the channel as EPU or not (only in configuration mode, stored with <systemUserCalibrationWrite>) |
| `systemUserIdentificationGet` | `(channel: int)` | MICC user calibration: chip ID of the module of the channel, e.g. 123456ABCDEF |
| `systemUserSerialGet` | `(channel: int)` | MICC user calibration: serial number of the module of the channel (user information) |
| `systemUserSerialSet` | `(channel: int, serial_number: int)` | MICC user calibration: sets the serial number of the module of the channel (user information, only in configuration mode) |
| `systemUserVoltageLimitGet` | `(channel: int \| str \| list)` | MICC user calibration: software voltage limit of the channel in Volt (appears as nominal voltage in normal operation) |
| `systemUserVoltageLimitSet` | `(channel: int, limit: float)` | MICC user calibration: sets the software voltage limit of the channel in Volt (0 ... Vnom,hw; only in configuration mode, stored with <systemUserCalibrationWrite>) |
| `systemUserVoltageNominalGet` | `(channel: int \| str \| list)` | MICC user calibration: hardware nominal voltage Vnom,hw of the channel in Volt |
| `systemUserVoltageNominalSet` | `(channel: int, nominal: float)` | MICC user calibration: sets the hardware nominal voltage Vnom,hw of the channel in Volt (must match the hardware of the module; only in configuration mode, stored with <systemUserCalibrationWrite>) |
| `voltageBoundarySet` | `(channel: int, voltage: float)` | Set the channel voltage bounds Vbounds in Volt |
| `voltageEmergencyClear` | `(channel: int \| str \| list)` | Clear the channel from state emergency off. The channel goes to state off. |
| `voltageEmergencyOff` | `(channel: int \| str \| list)` | Shut down the channel High Voltage (without ramp). The channel stays in Emergency Off until the command EMCY˽CLR is given. |
| `voltageOff` | `(channel: int \| str \| list)` | Switch off High Voltage with the configured ramp speed |
| `voltageOn` | `(channel: int \| str \| list)` | Switch on High Voltage with the configured ramp speed |
| `voltageSet` | `(channel: int, voltage: float)` | Set the channel voltage set Vset in Volt. MICC: If the channel is configured with EPU, the voltage sign defines the polarity of the output voltage. |
| `write` | `(cmd: str)` | **Do not call** (low level, used by the GUI itself). Write command string to connection |
| `writeBytes` | `(cmd: bytes)` | **Do not call** (low level, used by the GUI itself). Writes command in bytes to connection |

### EBIS

EBIS panel (Control tab), ISEG power supply of the EBIS, only if the EBIS panel is enabled. Same class `ISEGConnection` and functions as [PSU](#psu).

### LASER

Laser panel (Control tab), Coherent Monaco. Class `MonacoConnection` in `Connection/Monaco.py`, 208 functions.

| Function | Arguments | Description |
|---|---|---|
| `altmodGet` | `()` | Gets the pulse energy modulation mode |
| `altmodSet` | `(mode: int \| bool)` | Sets the pulse energy modulation mode: n=0 sets control to Extended Interface pin 15 n=1 sets control to EXT MOD mini BNC connector |
| `amp3hGet` | `()` | Returns the laser amplifier hours |
| `amp3snGet` | `()` | Returns the laser amplifier serial number |
| `autoipGet` | `()` | Returns the AUTOIP function status |
| `autoipSet` | `(mode: int \| bool)` | Sets Enable flag to scan for an available IP address: n = 0 disabled n = 1 enabled |
| `batGet` | `()` | Returns battery voltage, nominal 3V |
| `boot` | `()` | Entering this command will reboot the firmware |
| `bpGet` | `()` | Returns the number of pulses in a burst |
| `bpSet` | `(burst: int)` | Sets the number of pulses in a burst. Allowed range is 1 to 4,294,967,295 pulses. |
| `btGet` | `()` | Returns laser head baseplate measured temperature in °C |
| `chenGet` | `()` | Returns status of chiller enable |
| `chenSet` | `(mode: int \| bool)` | Set chiller enable: n = 0 turns off the chiller n = 1 turns on the chiller |
| `chfaultGet` | `()` | Returns list of active chiller faults (empty if there are none) |
| `chfGet` | `()` | Returns chiller flow |
| `chfhGet` | `()` | Returns chiller high flow rate warning limit |
| `chflfGet` | `()` | Returns chiller low flow rate fault limit |
| `chflGet` | `()` | Returns chiller low flow rate warning limit |
| `chpGet` | `()` | Returns chiller pressure |
| `chphGet` | `()` | Returns chiller maximum pressure |
| `chplGet` | `()` | Returns chiller minimum pressure |
| `chservenGet` | `()` | Get chiller service warning enable |
| `chservicedSet` | `()` | Will clear the chiller service warning, and resets the service start time |
| `chservicehrsremGet` | `()` | Displays the remaining hours before chiller service is required. |
| `chservoperiodGet` | `()` | Returns light loop period |
| `chservstartGet` | `()` | Get start chiller service timer |
| `chsnGet` | `()` | Returns chiller serial number |
| `chstGet` | `()` | Returns chiller set point |
| `chtGet` | `()` | Returns chiller temperature |
| `chthGet` | `()` | Returns chiller high temperature limit |
| `chtlGet` | `()` | Returns chiller low temperature limit |
| `close` | `()` | **Do not call** (low level, used by the GUI itself). Closes Monaco connection |
| `cpumtGet` | `()` | Returns CPU package temperature |
| `cputGet` | `()` | Returns CPU chip temperature |
| `crrGet` | `()` | Returns the output repetition rate in Hz calculated from the current amplifier repetition rate (?MRR in kHz, 0 while the laser is not running) and the divisor (?RRD), -1 if one of them could not be read. ?RR returns the output repetition rate of the laser itself |
| `d1hGet` | `()` | Returns the number of operating hours on laser diode 1 |
| `d1rcGet` | `()` | Returns the set maximum current of diode 1 in Amps |
| `d1snGet` | `()` | Returns serial number of the diode 1 |
| `d2hGet` | `()` | Returns the number of operating hours on laser diode 2 |
| `d2rcGet` | `()` | Returns the set maximum current of diode 2 in Amps |
| `d2snGet` | `()` | Returns serial number of the diode 2 |
| `d3hGet` | `()` | Returns the number of operating hours on laser diode 3 |
| `d3llenGet` | `()` | Returns the D3 light loop enable |
| `d3rcGet` | `()` | Returns the set maximum current of diode 3 in Amps |
| `d3rcllGet` | `()` | Returns the D3 rated current before light loop |
| `d3snGet` | `()` | Returns serial number of the diode 3 |
| `dafGet` | `()` | Returns descriptions of active faults (empty if "SYSTEM OK", the laser answers "SYSTEM OK-") |
| `dataGet` | `(param: str, rows: int \| None = None, old_rows: int \| None = None, days: float \| None = None, hours: float \| None = None, minutes: float \| None = None, seconds: float \| None = None, time_from: str \| datetime.datetime \| None = None, time_to: str \| datetime.datetime \| None = None, no_duplicates: bool = False)` | Returns data from the datalogger (?DATA PARAM <OPTIONS>), e.g. dataGet('F', days=10) for the faults of the last 10 days (example of the manual) or dataGet('CHT', rows=100) for the last 100 chiller temperatures |
| `dataRawGet` | `(cmd: str)` | Returns data from the datalogger as text (?DATA <cmd>, e.g. "F DAYS=10") |
| `datasheetGet` | `()` | Returns name of datasheet |
| `dhcpGet` | `()` | Returns the status of DHCP |
| `dhcpSet` | `(mode: int \| bool)` | Enables or disables the dynamic host configuration protocol (DHCP): n = 0 DHCP is disabled n = 1 DHCP is enabled |
| `dnsGet` | `()` | Returns the DNS server address |
| `dnsSet` | `(dns: str)` | Sets the DNS address when DHCP is disabled |
| `dshGet` | `()` | Returns the hours of DS |
| `dsllenGet` | `()` | Returns DS light loop enable |
| `dsrcGet` | `()` | Returns the DS rated current |
| `dssnGet` | `()` | Returns the serial number for DS |
| `echoGet` | `()` | Returns echo mode |
| `echoSet` | `(mode: int \| bool)` | Turns the Characters transmitted to the laser (echoed) on or off n = 0 turns off echo n = 1 turns on echo |
| `egGet` | `()` | Returns the status of DHCP |
| `egSet` | `(mode: int \| bool)` | Enable the external gate: n = 0 disables PulseEQ external gate (default) n = 1 turns on PulseEQ external gate |
| `emGet` | `()` | Returns external modulation status |
| `emSet` | `(mode: int \| bool)` | Sets external modulation |
| `enGet` | `()` | Returns enhanced notifications status |
| `enSet` | `(mode: int \| bool)` | Enable enhanced notifications |
| `epGet` | `()` | Returns enhanced serial protocol |
| `epSet` | `(mode: int)` | Enhanced serial protocol |
| `exitSet` | `()` | Closes an Ethernet connection |
| `fackSet` | `()` | Acknowledge faults and return the laser to a ready state if the fault condition is lifted |
| `faultsGet` | `()` | Returns all fault/warning codes the laser knows as {code: (type, description)} (not only the active ones) |
| `fGet` | `()` | Displays a list of faults, if present. Use ?FNAME command to show a description of a particular fault. If a fault is present, it will turn off the laser. |
| `fGetInfo` | `()` | Displays a list of fault ids and their type and description |
| `fhcSet` | `()` | Clears the fault history |
| `fhGet` | `()` | Returns the fault history (newest first, empty if "SYSTEM OK"). Faults are recorded in chronological order since last AC power up or last FHC command. Fault history is limited to the last 20 faults. |
| `fnameGet` | `(code: int)` | Returns the description of fault code or warning code nn |
| `fvGet` | `()` | Returns the version number of the FPGA firmware of the laser |
| `fwGetInfo` | `()` | Displays a list of faults and warning ids and their type and description |
| `gatewayGet` | `()` | Returns the Ethernet gateway |
| `gatewaySet` | `(gateway: str)` | Set the gateway when DHCP is disabled |
| `grrenGet` | `()` | Returns the status of the internal repetition rate gate |
| `grrenSet` | `(mode: int \| bool)` | Enables the internal repetition rate gate: n = 0 disables PulseEQ Internal triggering n = 1 enables PulseEQ Internal triggering |
| `grrGet` | `()` | Returns the Ethernet gateway |
| `grrSet` | `(rate: float)` | Sets the PulseEQ internal repetition rate to {rate}kHz |
| `guiGet` | `()` | Returns the status of the internal repetition rate gate |
| `hbGet` | `()` | Returns the heartbeat timeout in seconds (0=disabled) |
| `hbSet` | `(time: int)` | Sets the heartbeat timeout in secs, 0 or 5-300 (0=disabled) |
| `helpGet` | `(search: str = '')` | Query commands, with optional filter. Query commands start with "?". |
| `hhGet` | `()` | Returns the number of operating hours on the system head |
| `hhlGet` | `()` | Returns the laser head humidity warning limit |
| `hostnameGet` | `()` | Returns host name of Ethernet connection |
| `hostnameSet` | `(hostname: str)` | Sets host name for Ethernet connection |
| `hsnGet` | `()` | Returns serial number of the laser head |
| `hsvGet` | `()` | Returns firmware version of the laser head as HEAD rev x.xx, date |
| `hvGet` | `()` | Displays the internal revision level of major hardware components |
| `identification` | `()` | Get the laser identification |
| `ipGet` | `()` | Returns the IP address for Ethernet |
| `ipmaxGet` | `()` | Returns end of range for AutoIP scan |
| `ipmaxSet` | `(ip: str)` | Sets end of range for AutoIP scan |
| `ipminGet` | `()` | Returns start of range for AutoIP scan |
| `ipminSet` | `(ip: str)` | Sets start of range for AutoIP scan |
| `ipSet` | `(ip: str)` | Sets the static IP address |
| `irecGet` | `()` | Returns the IR count |
| `ireGet` | `()` | Returns the IR energy |
| `irep1Set` | `(value: float)` | Sets the IR point 1 calibration |
| `irep2Set` | `(value: float)` | Sets the IR point 2 calibration |
| `kGet` | `()` | Returns laser enable keyswitch state: 0 = laser in Standby (laser diodes cannot be turned on) 1 = laser enabled |
| `lGet` | `()` | Returns laser state: 0 = if the laser is in STANDBY, key-switch is off 1 = a fault is active and the system has been shut down 2 = if the laser is READY, key-switch is on but the diodes are off 3-"22" = starting: 3: 0%, 22: 100%; but 22 is not in range anymore 22 = waiting for baseplate temperature 24 = if the laser is ON, all the diodes are on and the laser is ready to produce output pulses 27-30 = stopping |
| `lGetInfo` | `()` | Returns laser state info |
| `lipGet` | `()` | Returns last used static IP address as tuple of 4 integers (None if not available) |
| `lmGet` | `()` | Returns the laser model |
| `lnameGet` | `(state: int)` | Returns name of the specified laser state |
| `lockGet` | `()` | Returns locked commands |
| `lockoutGet` | `()` | Returns LOCKOUT state of laser control as text (manual: 0 = unlocked, 1 = only the current connection has the control, the laser answers e.g. "A connection from USB has exclusive control of the laser") |
| `lockoutSet` | `(mode: int \| bool)` | Sets laser LOCKOUT control state (only one connection can have exclusive control of laser at any given time): n = 0 unlocks laser to release control to other remote control device. The next remote device issuing a command will have exclusive control, which sets LOCKOUT=1 for that device. n = 1 locks out other remote devices from controlling laser; only current control device has exclusive control of laser (default) |
| `lookupRepratesNamesGet` | `()` | Returns a list of the available laser repetition rates (in kHz), seeder burst lengths and names |
| `lpssnGet` | `()` | Returns low power stage serial number |
| `lSet` | `(state: int \| bool)` | Sets the laser state: 0 = turns off laser 1 = turns on laser |
| `macGet` | `()` | Returns the MAC address of the Ethernet interface |
| `manualGet` | `()` | Returns the operator's manual filename |
| `mrrGet` | `()` | Returns the laser amplifier repetition rate (in kHz) |
| `mscGet` | `()` | Get machine safe shutter count |
| `msiGet` | `()` | Get machine safe shutter installed |
| `newGet` | `()` | Returns every parameter that has changed as {parameter: value} |
| `open` | `()` | **Do not call** (low level, used by the GUI itself). Enters Monaco connection |
| `parseRead` | `(count: int = 1024, max_size: int = 16777216)` | **Do not call** (low level, used by the GUI itself). Reads the output until the cursor for the next input and strips the cursor. Long answers (?HELP, ?TIMEZONES, ?NEW, ?DATA) come in several packets and can be longer than <count>, so it is read until the cursor arrives (at most <timeout> seconds and <max_size> bytes). The bytes are decoded at the end (a character with several bytes, e.g. "°", can be split into two packets). |
| `passwordSet` | `(password: str)` | Sets up or changes the user password |
| `pcGet` | `()` | Returns the status of pulse control |
| `pcSet` | `(mode: int \| bool)` | Sets pulse control: n = 0 is pulse control off n = 1 is pulse control on |
| `pd3tGet` | `()` | Returns the status of pulse control |
| `pd4optenGet` | `()` | Returns PD4 optimization enable status: 0 = PD4 optimization off 1 = PD4 optimization on |
| `pdsvGet` | `()` | Returns seed photodiode voltage |
| `penrgvGet` | `()` | Returns the external pulse energy control voltage |
| `pepGet` | `()` | Returns the current pulse energy percentage |
| `pepSet` | `(percentage: float)` | Sets the output pulse energy as percentage of maximum, 0 to 100 |
| `periodGet` | `()` | Return how often to report new data |
| `periodSet` | `(period: float)` | Set how often to report new data |
| `pmGet` | `()` | Returns the pulse mode |
| `pmSet` | `(mode: int)` | Sets the pulse mode: n = 0 for Continuous pulsing n = 1 for Gated mode n = 2 for Divided mode n = 3 for Divided and Gated mode n = 4 for Burst mode n = 5 for Burst and Divided mode |
| `promptGet` | `()` | Return the mode of prompt |
| `promptSet` | `(mode: int \| bool)` | Sets the mode of prompt: n = 0 turns off “Monaco Laser >” prompt n = 1 turns on “Monaco Laser >” prompt |
| `pscodeGet` | `()` | Return the power supply family code |
| `psidGet` | `()` | Return the power supply ID |
| `pssnGet` | `()` | Returns the power supply serial number |
| `pwfineGet` | `()` | Returns the pulse width fine tuning in % |
| `pwfineSet` | `(tuning: float)` | Sets the pulse width fine tuning in %, range of -100 to 100. This works in conjunction with the Peak Power Optimizer. |
| `pwGet` | `()` | Return the pulse width in femtoseconds |
| `pwSet` | `(width: float)` | Sets the pulse width in femtoseconds |
| `pwsGet` | `()` | Returns the pulse width set point |
| `quitSet` | `()` | Closes an Ethernet connection |
| `read` | `(count: int = 1024)` | **Do not call** (low level, used by the GUI itself). Read defined length of output bytes |
| `readBytes` | `(count: int = 1024)` | **Do not call** (low level, used by the GUI itself). Read up to count bytes (one packet, an answer can be split into several packets) |
| `readInit` | `(settle_time: float = 0.3)` | **Do not call** (low level, used by the GUI itself). Reads the welcome message up to the first cursor, then everything that arrives within <settle_time> seconds (the welcome message and the cursor can come in one or in several packets, maybe with a second cursor - a cursor left in the buffer would shift all following answers by one) |
| `readline` | `()` | **Do not call** (low level, used by the GUI itself). Reads until linebreak |
| `readyGet` | `()` | Returns laser ready status |
| `relhGet` | `()` | Returns the relative humidity |
| `relhoGet` | `()` | Returns the relative humidity offset |
| `renGet` | `()` | Returns recirculator control status |
| `renSet` | `(mode: int \| bool)` | Enables or disables the air recirculator inside the laser head: n = 0 disables the recirculator n = 1 enables the recirculator |
| `rlGet` | `()` | Returns the Output AOM voltage as percentage of maximum |
| `rlSet` | `(percentage: float)` | Sets the Output AOM voltage as percentage of maximum, from 0 to 100 |
| `rrdGet` | `()` | Returns the laser pulse repetition rate divisor |
| `rrdSet` | `(divisor: int)` | Allows the amplifier laser pulse repetition rate to be divided by an integer |
| `rrGet` | `()` | Returns the laser pulse or seeder burst output repetition rate in Hz |
| `rrSet` | `(repetition_rate: float)` | Sets the output repetition rate in Hz |
| `scGet` | `()` | Returns the shutter cycle counter value |
| `sciGet` | `()` | Returns inversion of shutter control input value |
| `sciSet` | `(mode: int \| bool)` | Shutter control inversion: n = 0 disables inversion (default) n = 1 enables inversion |
| `scoiGet` | `()` | Returns inversion of shutter control output inversion |
| `scoiSet` | `(mode: int \| bool)` | Shutter control output inversion: n = 0 disables output inversion (default) n = 1 enables output inversion |
| `seGet` | `()` | Returns the shutter control (pin 17) state: 0 = pin 17 at GND and S = 0 (both are off) 1 = pin 17 at GND and S = 1 2 = pin 17 is high and S = 0 3 = pin 17 is high and S = 1 (both are on) |
| `sessionsGet` | `()` | Lists the active connections |
| `setGet` | `()` | Returns the current values for the laser parameters: MRR: amplifier repetition rate in kHz PW: pulse width in femtoseconds RRD: repetition rate divisor SB: number of seeder bursts |
| `setSet` | `(mrr: float = -1, pw: float = -1, rrd: int = -1, pulses: int = -1, name: str = '', grr: float = -1, eg: int \| bool = -1)` | Sets several laser parameters simultaneously including: MRR: amplifier repetition rate PW: pulse width RRD: repetition rate divisor PULSES: number of pulses per seeder burst NAME: named operation modes GRR: internal triggering rate EG: enable external gating Unset values will not be set |
| `sGet` | `()` | Returns the shutter state |
| `sisGet` | `()` | Returns the status of the shutter interlock sense: 0 = shutter interlock closed 1 = shutter interlock open |
| `srrGet` | `()` | Returns the seed laser pulse repetition rate |
| `sSet` | `(mode: int \| bool)` | Sets the shutter state: n = 0 closes external shutter n = 1 opens external shutter |
| `ssiGet` | `()` | Returns the status of the shutter installation: 0 = Shutter not installed 1 = Shutter installed |
| `ssnGet` | `()` | Get Seed serial number |
| `sspcGet` | `()` | Returns the SESAM spot transition count |
| `sspGet` | `()` | Returns current SESAM spot position |
| `ssphGet` | `()` | Returns current SESAM spot hours |
| `sspSet` | `(position: str)` | Sets the SESAM spot position |
| `sspsGet` | `()` | Returns SESAM spot status |
| `stGet` | `()` | Returns the name of the current laser state |
| `subnetGet` | `()` | Returns the Ethernet subnet |
| `subnetSet` | `(subnet: str)` | Sets the subnet when DHCP is disabled |
| `svGet` | `()` | Displays the revision level of major software components |
| `sync1Get` | `()` | Returns the output setting from the Sync 1 HD-BNC connector |
| `sync1Set` | `(mode: int \| bool)` | Sets the output from the Sync 1 HD-BNC connector on the back of the laser head: n = 0 provides a representation of the drive signal for AOM1 (if shutter closed/pulsing off then output is the amplifier rep rate) n = 1 provides a representation of the seeder pulses |
| `sync2Get` | `()` | Returns the output setting from the Sync 2 HD-BNC connector |
| `sync2Set` | `(mode: int \| bool)` | Sets the output from the Sync 2 HD-BNC connector on the back of the laser head: n = 0 provides a representation of the drive signal for AOM2 (if shutter closed/pulsing off then output is the amplifier rep rate) n = 1 provides a representation of the seeder pulses |
| `timeGet` | `()` | Returns local time on the laser clock |
| `timeSet` | `(date_time: datetime.datetime \| None)` | Sets local time on the laser clock. If left empty the current time will be used. |
| `timezoneGet` | `()` | Returns local time zone on the laser clock |
| `timezoneSet` | `(timezone: str)` | Sets local time zone on the laser clock |
| `timezonesGet` | `()` | Returns available time zones for this laser |
| `tstlGet` | `()` | Checks if all temperature servos are tight locked |
| `tstlsGet` | `()` | Returns the temperature servos tight locked status |
| `usbGet` | `()` | Returns the USB connection mode |
| `usbSet` | `(connection: str)` | Set the mode for the USB connection |
| `wGet` | `()` | Displays a list of warning ids |
| `wGetInfo` | `()` | Displays a list of warning ids and their type and description |
| `whcSet` | `()` | Clears the warning history |
| `whGet` | `()` | Returns the warning history (newest first, empty if "SYSTEM OK") |
| `wnameGet` | `(code: int)` | Returns the description of a warning code |
| `write` | `(cmd: str)` | **Do not call** (low level, used by the GUI itself). Write command string to connection |

### DELAY

Delay Stage panel (Control tab), stepper motor delay stage (Arduino). Class `AdjustableDelayStage` in `Connection/AdjustableDelayStage.py`, 31 functions.

| Function | Arguments | Description |
|---|---|---|
| `clean` | `()` | **Do not call** (low level, used by the GUI itself). Clean connection |
| `close` | `()` | **Do not call** (low level, used by the GUI itself). Stops the motor, switches it off and closes the connection |
| `getAccel` | `()` | Return the current acceleration [in position units of the driver/sec²] |
| `getEnable` | `()` | Return the current enabling status |
| `getLimit` | `()` | Return what limit switch is active: the NC switch is activated or its wire is disconnected (not distinguishable). An invalid answer counts as both active, the same as both wires disconnected. |
| `getMode` | `()` | Return the current microstepping mode |
| `getMoving` | `()` | Return the current moving status |
| `getPos` | `()` | Return the current position [in position units of the driver] |
| `getSpeed` | `()` | Return the current speed [in position units of the driver/sec] |
| `getStatus` | `()` | Return position, moving status, enabling status and active limit switches |
| `getTarget` | `()` | Return the current target position [in position units of the driver] |
| `getTime` | `()` | Return the current delay relative to the zero-position [in ps] |
| `getZeroed` | `()` | Return if the zero-position was set since the start of the Arduino (the position is lost on a restart) |
| `halt` | `()` | Halts the motor immediately, returns the answer ("OK" or "ERR ...") |
| `help` | `()` | Returns the firmware command list |
| `identification` | `()` | Returns identification |
| `move` | `(steps: int)` | Moves by a step count [in steps of the current mode], returns the answer ("OK" or "ERR ...") |
| `moveTime` | `(time: float)` | Moves by a delay [in ps] rounded to steps of the current mode, returns the answer ("OK" or "ERR ...") |
| `moveToTime` | `(time: float)` | Moves to a delay relative to the zero-position [in ps], returns the answer ("OK" or "ERR ...") |
| `moveZero` | `()` | Return to home position, returns the answer ("OK" or "ERR ...") |
| `open` | `()` | **Do not call** (low level, used by the GUI itself). Opens the connection |
| `read` | `(count: int = 1024)` | **Do not call** (low level, used by the GUI itself). Read defined length of output bytes |
| `readline` | `()` | **Do not call** (low level, used by the GUI itself). Reads output line |
| `setAccel` | `(accel: int)` | Sets the acceleration [in position units of the driver/sec², 0: no ramp], returns the answer ("OK" or "ERR ...") |
| `setDisable` | `(disable: bool = True)` | Sets the current disabling status, returns the answer ("OK" or "ERR ...") |
| `setEnable` | `(enable: bool = True)` | Sets the current enabling status, returns the answer ("OK" or "ERR ...") |
| `setMode` | `(mode: Connection.AdjustableDelayStage.MicrostepMode \| str)` | Sets the current microstepping mode |
| `setSpeed` | `(speed: int)` | Sets the speed [in position units of the driver/sec], returns the answer ("OK" or "ERR ...") |
| `setZero` | `()` | Sets current position as zero-position, returns the answer ("OK" or "ERR ...") |
| `write` | `(cmd: str)` | **Do not call** (low level, used by the GUI itself). Write command string to connection |
| `writeBytes` | `(cmd: bytes)` | **Do not call** (low level, used by the GUI itself). Writes command in bytes to connection |

### PRESSURE

Pressure panel (Control tab), LucidControl ADC with 4 gauges (channels 0-3). Class `MixedPressureConnection` in `Connection/MixedPressure.py`, 28 functions.

| Function | Arguments | Description |
|---|---|---|
| `close` | `()` | **Do not call** (low level, used by the GUI itself). Clean possible outputs and close connection |
| `deviceClassGet` | `()` | Returns name of device class |
| `deviceTypeGet` | `()` | Returns name of device type |
| `flagsSetDefault` | `(channel: int, persistent: bool = False)` | Resets the flags for one channel |
| `getPressure` | `(channel: int)` | Return pressure in mbar off one channel |
| `getPressureAll` | `()` | Return pressure in mbar off all channels |
| `identify` | `(options: int = 0)` | Identifies the lucid control |
| `ioGet` | `(channel: int)` | Return voltage on one channel |
| `ioGroupGet` | `(channels: tuple[bool, ...])` | Return voltage for multiple channels |
| `modeGet` | `(channel: int)` | Returns the mode for one channel |
| `modeSet` | `(channel: int, mode: int, persistent: bool = False)` | Sets the mode for one channel |
| `modeSetDefault` | `(channel: int, persistent: bool = False)` | Resets the mode for one channel |
| `offsetGet` | `(channel: int)` | Returns the offset for one channel |
| `offsetSet` | `(channel: int, offset: int, persistent: bool = False)` | Sets the offset for one channel |
| `offsetSetDefault` | `(channel: int, persistent: bool = False)` | Resets the offset to default for one channel |
| `open` | `()` | **Do not call** (low level, used by the GUI itself). Opens the connection |
| `parameterGet` | `(p_addr: Connection.LucidControl.LucidControlConnection.ParamAddress, channel: int)` | Returns parameter |
| `parameterSet` | `(p_addr: Connection.LucidControl.LucidControlConnection.ParamAddress, channel: int, persistent: bool, data: bytearray \| None = None, default: bool = False)` | Sets parameter |
| `query` | `(opc: Connection.LucidControl.LucidControlConnection.OpCode, p1: int, p2: int, p1a: int \| None = None, data: bytearray \| None = None)` | **Do not call** (low level, used by the GUI itself). Querries bytes from lucid control |
| `read` | `()` | **Do not call** (low level, used by the GUI itself). Reads output and returns bytearray. Returned bytearray will be empty if the response was a simple OK. If errors occur a ConnectionError will be raised. |
| `revisionFirmwareGet` | `()` | Returns the firmware revision number |
| `revisionHardwareGet` | `()` | Returns the hardware revision number |
| `sampleNumberGet` | `(channel: int)` | Returns the number of samples for one channel |
| `sampleNumberSet` | `(channel: int, sample_number: int, persistent: bool = False)` | Sets the number of samples for one channel |
| `sampleNumberSetDefault` | `(channel: int, persistent: bool = False)` | Resets the number of samples to default for one channel |
| `serialNumberGet` | `()` | Returns serial number of device |
| `valueGet` | `(channel: int)` | Returns the configuration parameter 'Value' for one channel |
| `write` | `(opc: Connection.LucidControl.LucidControlConnection.OpCode, p1: int, p2: int, p1a: int \| None = None, data: bytearray \| None = None)` | **Do not call** (low level, used by the GUI itself). Writes bytes to lucid control |

### POWER

Power Meter panel (Monitor tab), Thorlabs power meter. Class `TLPMxConnection` in `Connection/TLPMx.py`, 258 functions.

| Function | Arguments | Description |
|---|---|---|
| `beep` | `()` | Plays a beep sound |
| `cancelDarkAdjust` | `(channel: int = 1)` | Cancels a running dark current/zero offset adjustment procedure |
| `checkError` | `(status: int)` | Raises the error message of the driver if the status is an error |
| `close` | `()` | **Do not call** (low level, used by the GUI itself). Closes the connection |
| `configureBurstArrayMeasurementChannel` | `(channel: int = 1)` | Configure the burst array measurement of each channel. |
| `configureBurstArrayMeasurementCurrentTrigger` | `(init_delay: int, burst_count: int, averaging: int)` | Configure the burst array measurement with current trigger |
| `configureBurstArrayMeasurementPowerTrigger` | `(init_delay: int, burst_count: int, averaging: int)` | Configure the burst array measurement with power trigger |
| `configureCurrentFastArrayMeasurement` | `(channel: int = 1)` | Configure the fast array measurement of current values |
| `configureCurrentMeasurementSequence` | `(base_time: int, channel: int = 1)` | Configure the current measurement sequence |
| `configureCurrentMeasurementSequenceHWTrigger` | `(trig_src: int, base_time: int, h_pos: int, channel: int = 1)` | Configure the current measurement sequence with HW trigger |
| `configureEDensityFastArrayMeasurement` | `(channel: int = 1)` | Configure the fast array measurement of E density values |
| `configureEnergyFastArrayMeasurement` | `(channel: int = 1)` | Configure the fast array measurement of energy values |
| `configurePDensityFastArrayMeasurement` | `(channel: int = 1)` | Configure the fast array measurement of P density values |
| `configurePowerFastArrayMeasurement` | `(channel: int = 1)` | Configure the fast array measurement of power values |
| `configurePowerMeasurementSequence` | `(base_time: int, channel: int = 1)` | Configure the power measurement sequence |
| `configurePowerMeasurementSequenceHWTrigger` | `(trig_src: int, base_time: int, h_pos: int, channel: int = 1)` | Configure the power measurement sequence with HW trigger |
| `configureVoltageFastArrayMeasurement` | `(channel: int = 1)` | Configure the fast array measurement of voltage values |
| `configureVoltageMeasurementSequence` | `(base_time: int, channel: int = 1)` | Configure the voltage measurement sequence |
| `configureVoltageMeasurementSequenceHWTrigger` | `(trig_src: int, base_time: int, h_pos: int, channel: int = 1)` | Configure the voltage measurement sequence with HW trigger |
| `errorCount` | `()` | Returns the number of errors in the queue |
| `errorMessage` | `(status_code: int)` | Takes the error code returned by the instrument driver functions interprets it and returns it as an user readable string |
| `errorQuery` | `()` | Queries the instrument's error queue manually |
| `errorQueryMode` | `(mode: int)` | Selects the driver's error query mode |
| `findResources` | `()` | Returns the number of resources found |
| `getAccelerationAutoMode` | `(channel: int = 1)` | Returns the thermopile acceleration mode |
| `getAccelerationState` | `(channel: int = 1)` | Returns the thermopile acceleration state |
| `getAccelerationTimeConstant` | `(attribute: Connection.TLPMx.TLPMxValues.Attribute, channel: int = 1)` | Returns the thermopile acceleration time constant in seconds [s] |
| `getActualFanRpm` | `(channel: int = 1)` | Get actual fan RPM |
| `getAnalogOutputGainRange` | `(channel: int = 1)` | Returns the analog output hub in Volt [V] |
| `getAnalogOutputRoute` | `(channel: int = 1)` | Returns the analog output hub in Volt [V] |
| `getAnalogOutputSlope` | `(attribute: Connection.TLPMx.TLPMxValues.Attribute, channel: int = 1)` | Returns the responsivity in volts per watt [V/W] for the analog output |
| `getAnalogOutputSlopeRange` | `(channel: int = 1)` | Returns range of the responsivity in volts per watt [V/W] for the analog output (min, max) |
| `getAnalogOutputVoltage` | `(attribute: Connection.TLPMx.TLPMxValues.Attribute, channel: int = 1)` | Returns the analog output in Volt [V] |
| `getAnalogOutputVoltageRange` | `(channel: int = 1)` | Returns the range in Volt [V] of the analog output (min, max) |
| `getAttenuation` | `(attribute: Connection.TLPMx.TLPMxValues.Attribute, channel: int = 1)` | Returns the input attenuation |
| `getAutoRange` | `(channel: int = 1)` | Gets auto ranges for (Power, Current) |
| `getAverageCount` | `(channel: int = 1)` | Returns the average count for measurement value generation |
| `getAverageTime` | `(attribute: Connection.TLPMx.TLPMxValues.Attribute, channel: int = 1)` | Returns the average time for measurement value generation |
| `getBatteryVoltage` | `()` | Return the battery voltage readings from the instrument |
| `getBeamDiameter` | `(attribute: Connection.TLPMx.TLPMxValues.Attribute, channel: int = 1)` | Returns the users beam diameter in millimeter [mm] |
| `getBurstArraySamples` | `(start_index: int, sample_count: int, time_stamps: _ctypes.Array, values_1: _ctypes.Array, values_2: _ctypes.Array)` | Read scope buffer content at index |
| `getBurstArraySamplesCount` | `()` | Read the amount of samples in the burst array buffer |
| `getCalibrationMessage` | `(channel: int = 1)` | Gets a calibration message |
| `getCalibrationMsg` | `(channel: int = 1)` | Returns a human-readable calibration message |
| `getChannels` | `()` | Returns the number of supported sensor channels |
| `getCurrentAutoRange` | `(channel: int = 1)` | Returns the current auto range mode |
| `getCurrentRange` | `(attribute: Connection.TLPMx.TLPMxValues.Attribute, channel: int = 1)` | Returns the actual current range value |
| `getCurrentRanges` | `(current_value: _ctypes.Array, channel: int = 1)` | Returns the actual voltage range value |
| `getCurrentReference` | `(attribute: Connection.TLPMx.TLPMxValues.Attribute, channel: int = 1)` | Returns the current reference value |
| `getCurrentReferenceState` | `(channel: int = 1)` | Returns the current reference state |
| `getDarkAdjustState` | `(channel: int = 1)` | Returns the state of a dark current/zero offset adjustment procedure previously initiated by <Start Dark Adjust> |
| `getDarkOffset` | `(channel: int = 1)` | Returns the dark/zero offset |
| `getDeviceBaudrate` | `()` | Gets device baudrate [in Bd/s] |
| `getDFUPort` | `()` | Gets DFU port |
| `getDHCP` | `()` | Gets which IP address the device has to communicate with |
| `getDigIoDirection` | `()` | Returns the digital I/O port direction (0 - in; 1 - out) |
| `getDigIoOutput` | `()` | Returns the digital I/O output settings |
| `getDigIoOutput2` | `()` | Gets digital I/O output settings |
| `getDigIoPinInput` | `()` | Returns the actual digital I/O port level |
| `getDigIoPinMode` | `(pin_number: int)` | Returns the digital I/O port direction (0 - in; 1 - out, 2 - alternative in; 3 - alternative out) |
| `getDigIoPort` | `()` | Returns the actual digital I/O port level |
| `getDispBrightness` | `()` | Returns the display brightness |
| `getDispContrast` | `()` | Returns the display contrast of a PM100D |
| `getDisplayName` | `()` | Gets display name |
| `getDriverBaudrate` | `()` | Gets driver baudrate [in Bd/s] |
| `getEnergyRange` | `(attribute: Connection.TLPMx.TLPMxValues.Attribute, channel: int = 1)` | Returns the pyro sensor's energy range |
| `getEnergyReference` | `(attribute: Connection.TLPMx.TLPMxValues.Attribute, channel: int = 1)` | Returns the specified pyro sensor's energy reference value |
| `getEnergyReferenceState` | `(channel: int = 1)` | Returns the instrument's energy reference state |
| `getExternalNtcParameter` | `(attribute: Connection.TLPMx.TLPMxValues.Attribute, channel: int = 1)` | Gets the temperature calculation coefficients for the NTC sensor externally connected to the instrument (NTC IN) |
| `getFanAdjustParameters` | `(channel: int = 1)` | Gets fan parameters (voltage_min, voltage_max, temperature_min, temperature_max) |
| `getFanMode` | `(channel: int = 1)` | Fets the state of the fan |
| `getFanRpm` | `(channel: int = 1)` | Gets fan RPM (max, target) |
| `getFanState` | `(channel: int = 1)` | Returns if the fan is running |
| `getFanTemperatureSource` | `(channel: int = 1)` | Fets the source for the fan temperature control |
| `getFanVoltage` | `(channel: int = 1)` | Gets the fan voltage |
| `getFastMaxSamplerate` | `(channel: int = 1)` | Obtain the maximal possible sample rate [Hz] |
| `getFetchState` | `(channel: int = 1)` | Fet the measurement state information before doing a fetch |
| `getFilterAutoMode` | `()` | Returns if the automatic filter position detection is used |
| `getFilterPosition` | `()` | Returns the current filter position |
| `getFrequencyMode` | `(channel: int = 1)` | Returns the instruments frequency measurement mode |
| `getFrequencyRange` | `(channel: int = 1)` | Returns the instruments frequency measurement range |
| `getHostname` | `()` | Gets hostname |
| `getI2CMode` | `()` | Queries the I2C speed and operating mode |
| `getInputAdapterType` | `(channel: int = 1)` | Returns the assumed sensor type for custom sensors without calibration data memory connected to the instrument |
| `getInputFilterState` | `(channel: int = 1)` | Returns the instrument's photodiode input filter state |
| `getIPAddress` | `()` | Get which IP address the device has to communicate with |
| `getIPMask` | `()` | Gets IP mask |
| `getLineFrequency` | `()` | Returns the selected line frequency |
| `getMACAddress` | `()` | Gets MAC address |
| `getMeasurementPinEnergyLevel` | `(channel: int = 1)` | Returns the meas pin energy level in [J] |
| `getMeasurementPinMode` | `(channel: int = 1)` | Returns the meas pin state (analog output hub in Volt [V]) |
| `getMeasurementPinPowerLevel` | `(channel: int = 1)` | Returns the meas pin power level in [W] |
| `getMeasurementSequence` | `(base_time: int, time_stamps: _ctypes.Array, values_1: _ctypes.Array, values_2: _ctypes.Array, channel: int = 1)` | Get measurement sequence |
| `getMeasurementSequenceHWTrigger` | `(base_time: int, time_stamps: _ctypes.Array, values_1: _ctypes.Array, values_2: _ctypes.Array, channel: int = 1)` | Get measurement sequence with HW trigger |
| `getNextFastArrayMeasurement` | `(timestamps: _ctypes.Array, values_1: _ctypes.Array, values_2: _ctypes.Array, channel: int = 1)` | Obtain measurements from the instrument |
| `getPeakFilter` | `(channel: int = 1)` | Gets peak filter |
| `getPeakThreshold` | `(attribute: Connection.TLPMx.TLPMxValues.Attribute, channel: int = 1)` | Returns the peak detector threshold |
| `getPhotodiodeResponsivity` | `(attribute: Connection.TLPMx.TLPMxValues.Attribute, channel: int = 1)` | Returns the photodiode responsivity in ampere per watt [A/W] |
| `getPositionAnalogOutputSlope` | `(attribute: Connection.TLPMx.TLPMxValues.Attribute, channel: int = 1)` | Returns the responsivity in volts per µm [V/µm] for the analog output channels |
| `getPositionAnalogOutputSlopeRange` | `(channel: int = 1)` | Returns range of the responsivity in volts per µm [V/µm] for the analog output (min, max) |
| `getPositionAnalogOutputVoltage` | `(attribute: Connection.TLPMx.TLPMxValues.Attribute, channel: int = 1)` | Returns the analog output in Volt [V] (x, y)-direction |
| `getPositionAnalogOutputVoltageRange` | `(channel: int = 1)` | Returns the range in Volt [V] of the analog output (min, max) |
| `getPowerAutoRange` | `(channel: int = 1)` | Returns the power auto range mode |
| `getPowerCalibrationPoints` | `(index: int, point_counts: int, wavelengths: _ctypes.Array, power_correction_factors: _ctypes.Array, sensor_position: int, channel: int = 1)` | Returns the author of wavelength and the corresponding power correction factor |
| `getPowerCalibrationPointsInformation` | `(index: int, channel: int = 1)` | Queries the customer adjustment header (serial number, calibration date, calibration points count, author, sensor position) |
| `getPowerCalibrationPointsState` | `(index: int, channel: int = 1)` | Queries the state if the power calibration of this sensor is activated |
| `getPowerRange` | `(attribute: Connection.TLPMx.TLPMxValues.Attribute, channel: int = 1)` | Returns the actual power range value |
| `getPowerReference` | `(attribute: Connection.TLPMx.TLPMxValues.Attribute, channel: int = 1)` | Returns the power reference value |
| `getPowerReferenceState` | `(channel: int = 1)` | Returns the power reference state |
| `getPowerUnit` | `(channel: int = 1)` | Returns the unit of the power value |
| `getPyrosensorResponsivity` | `(attribute: Connection.TLPMx.TLPMxValues.Attribute, channel: int = 1)` | Returns the pyrosensor responsivity in volt per joule [V/J] |
| `getRange` | `(attribute: Connection.TLPMx.TLPMxValues.Attribute, channel: int = 1)` | Gets ranges for (Power, Current) |
| `getResourceInfo` | `(index: int)` | Returns info about the provided resource id |
| `getResourceName` | `(index: int)` | Returns the name of the provided resource id |
| `getSCPIPort` | `()` | Gets SCPI port |
| `getSensorInfo` | `(channel: int = 1)` | Obtain information from the connected sensor (sensor name, serial number, calibration message, sensor type, sensor subtype and sensor flags) |
| `getShutterInterlock` | `()` | Gets the shutter interlock state |
| `getShutterPosition` | `()` | Get the shutter position |
| `getSummertime` | `()` | Returns if the device uses the summertime |
| `getThermopileResponsivity` | `(attribute: Connection.TLPMx.TLPMxValues.Attribute, channel: int = 1)` | Returns the thermopile responsivity in volt per watt [V/W] |
| `getTime` | `()` | Returns the system date and time of the powermeter (year, month, day, hour, minute, second) |
| `getTimeoutValue` | `()` | Fets the interface communication timeout value |
| `getVoltageAutoRange` | `(channel: int = 1)` | Returns the voltage auto range mode |
| `getVoltageRange` | `(attribute: Connection.TLPMx.TLPMxValues.Attribute, channel: int = 1)` | Returns the actual voltage range value |
| `getVoltageRanges` | `(voltage_ranges: _ctypes.Array, channel: int = 1)` | Returns the actual voltage range value |
| `getVoltageReference` | `(attribute: Connection.TLPMx.TLPMxValues.Attribute, channel: int = 1)` | Returns the voltage reference value |
| `getVoltageReferenceState` | `(channel: int = 1)` | Returns the voltage reference state |
| `getWavelength` | `(attribute: Connection.TLPMx.TLPMxValues.Attribute, channel: int = 1)` | Returns the users wavelength in nanometer [nm] |
| `getWebPort` | `()` | Gets web port |
| `I2CRead` | `(address: int, count: int)` | Receives data from slave with given address |
| `I2CWrite` | `(address: int, hex_data: str)` | Writes hex_data to slave with given address |
| `I2CWriteRead` | `(address: int, hex_send_data: str, count: int)` | Transmits given data to slave with given address following a bus reception from same device if transmission was successful |
| `identificationQuery` | `()` | Returns the device identification information (manufacturer name, device name, serial number, firmware revision) |
| `isPeakDetectorRunning` | `(channel: int = 1)` | Tests if peak finder is active at the moment |
| `meas4QVoltages` | `(channel: int = 1)` | Returns the voltage of each sector of a 4q sensor (V1, V2, V3, V4) in [V] |
| `measure` | `(channel: int = 1)` | Obtain (Power, Current) |
| `measure4QPositions` | `(channel: int = 1)` | Returns the x and y position of a 4q sensor (x, y) |
| `measureAuxiliaryAD0` | `(channel: int = 1)` | Obtain voltage readings from the instrument's auxiliary AD0 input in [V] |
| `measureAuxiliaryAD1` | `(channel: int = 1)` | Obtain voltage readings from the instrument's auxiliary AD1 input in [V] |
| `measureCurrent` | `(channel: int = 1)` | Obtain current readings from the instrument in [A] |
| `measureCurrentMeasurementSequence` | `(base_time: int, channel: int = 1)` | Set up current measurement sequence |
| `measureCurrentMeasurementSequenceHWTrigger` | `(base_time: int, h_pos: int, channel: int = 1)` | Set up current measurement sequence with HW trigger |
| `measureEmmHumidity` | `(channel: int = 1)` | Obtain relative humidity readings from the Environment Monitor Module (EMM) connected to the instrument in [%] |
| `measureEmmTemperature` | `(channel: int = 1)` | Obtain temperature readings from the Environment Monitor Module (EMM) connected to the instrument  in [°C] |
| `measureEnergy` | `(channel: int = 1)` | Obtain energy readings from the instrument in [J] |
| `measureEnergyDensity` | `(channel: int = 1)` | This function is used to obtain energy density readings from the instrument in [J/cm²] |
| `measureExternalNtcResistance` | `(channel: int = 1)` | Gets resistance readings from the external thermistor sensor connected to the instrument (NTC IN) in [Ohm] |
| `measureExternalNtcTemperature` | `(channel: int = 1)` | Gets temperature readings from the external thermistor sensor connected to the instrument (NTC IN)  in [°C] |
| `measureFrequency` | `(channel: int = 1)` | Obtain frequency readings from the instrument |
| `measureHeadResistance` | `(channel: int = 1)` | Returns the head resistance in [Ohm] |
| `measureHeadTemperature` | `(channel: int = 1)` | Returns the head temperature in [°C] |
| `measureNegDutyCycle` | `(channel: int = 1)` | Returns the negative duty cycle in [%] |
| `measureNegPulseWidth` | `(channel: int = 1)` | Returns the negative pulse width in [us] |
| `measurePosDutyCycle` | `(channel: int = 1)` | Returns the positive duty cycle in [%] |
| `measurePosPulseWidth` | `(channel: int = 1)` | Returns the positive pulse width in [us] |
| `measurePower` | `(channel: int = 1)` | Obtain power readings from the instrument |
| `measurePowerDensity` | `(channel: int = 1)` | Obtain power density readings from the instrument in [W/cm²] |
| `measurePowerMeasurementSequence` | `(base_time: int, channel: int = 1)` | Set up power measurement sequence |
| `measurePowerMeasurementSequenceHWTrigger` | `(base_time: int, h_pos: int, channel: int = 1)` | Set up power measurement sequence with HW trigger |
| `measureVoltage` | `(channel: int = 1)` | Obtain voltage readings from the instrument in [V] |
| `measureVoltageMeasurementSequence` | `(base_time: int, channel: int = 1)` | Set up voltage measurement sequence |
| `measureVoltageMeasurementSequenceHWTrigger` | `(base_time: int, h_pos: int, channel: int = 1)` | Set up voltage measurement sequence with HW trigger |
| `open` | `()` | **Do not call** (low level, used by the GUI itself). Opens the connection |
| `presetRegister` | `()` | Presets all status registers to default |
| `queryRaw` | `(command: str, size: int = 1024)` | Directly queries the instrument |
| `readRaw` | `(size: int = 1024)` | Reads directly from the instrument |
| `readRegister` | `(register: Connection.TLPMx.TLPMxValues.Registers \| int)` | Reads the content of any readable instrument register |
| `reinitSensor` | `(channel: int = 1)` | Reinitialize the sensor |
| `reset` | `()` | Places the instrument in a default state |
| `resetFastArrayMeasurement` | `(channel: int = 1)` | Resets the array measurement. |
| `revisionQuery` | `()` | Returns the revision numbers of the instrument driver and the device firmware |
| `selfTest` | `()` | Runs the device self test routine and returns the test result |
| `sendNTPRequest` | `(time_mode: int, time_zone: int)` | Set the system date and time of the powermeter |
| `setAccelerationAutoMode` | `(acceleration_auto_mode: int, channel: int = 1)` | Sets the thermopile acceleration auto mode |
| `setAccelerationState` | `(acceleration_state: int, channel: int = 1)` | Sets the thermopile acceleration state |
| `setAccelerationTimeConstant` | `(acceleration_time_constant: float, channel: int = 1)` | Set the thermopile acceleration time constant in seconds [s] |
| `setAnalogOutputGainRange` | `(gain_range_index: int, channel: int = 1)` | Sets the analog output hub in Volt [V] |
| `setAnalogOutputRoute` | `(route_strategy: Connection.TLPMx.TLPMxValues.AnalogRoute, channel: int = 1)` | Sets the analog output hub in Volt [V] |
| `setAnalogOutputSlope` | `(slope: float, channel: int = 1)` | Sets the responsivity in volts per watt [V/W] for the analog output |
| `setAttenuation` | `(attenuation: float, channel: int = 1)` | Set the input attenuation |
| `setAutoRange` | `(ranges: tuple[int, int], channel: int = 1)` | Sets auto ranges for (Power, Current) |
| `setAverageCount` | `(average_count: int, channel: int = 1)` | Set the average count for measurement value generation |
| `setAverageTime` | `(average_time: float, channel: int = 1)` | Set the average time for measurement value generation |
| `setBeamDiameter` | `(beam_diameter: float, channel: int = 1)` | Sets the users beam diameter in millimeter [mm] |
| `setCurrentAutoRange` | `(current_auto_range_mode: int, channel: int = 1)` | Sets the current auto range mode |
| `setCurrentRange` | `(current_to_measure: float, channel: int = 1)` | Sets the sensor's current range |
| `setCurrentRangeSearch` | `(channel: int = 1)` | Sets the actual voltage range value |
| `setCurrentReference` | `(current_reference_value: float, channel: int = 1)` | Sets the current reference value |
| `setCurrentReferenceState` | `(current_reference_state: int, channel: int = 1)` | Sets the current reference state |
| `setDarkOffset` | `(dark_offset: float, channel: int = 1)` | Set the dark/zero offset |
| `setDeviceBaudrate` | `(baudrate: int)` | Sets device baudrate [in Bd/s] |
| `setDFUPort` | `(port: int)` | Sets DFU port |
| `setDHCP` | `()` | Sets which IP address the device has to communicate with |
| `setDigIoDirection` | `(io_0: int, io_1: int, io_2: int, io_3: int)` | Sets the digital I/O port direction (0 - in; 1 - out) |
| `setDigIoOutput` | `(io_0: int, io_1: int, io_2: int, io_3: int)` | Sets the digital I/O outputs |
| `setDigIoOutput2` | `(io_0: int, io_1: int, io_2: int, io_3: int)` | Sets digital I/O outputs |
| `setDigIoPinMode` | `(pin_number: int, pin_mode: int)` | Sets the digital I/O port direction (0 - in; 1 - out; 2 - alternative) |
| `setDispBrightness` | `(value: float)` | Set the display brightness |
| `setDispContrast` | `(value: float)` | Set the display contrast of a PM100D |
| `setDisplayName` | `()` | Sets display name |
| `setDriverBaudrate` | `(baudrate: int)` | Sets driver baudrate [in Bd/s] |
| `setEnergyRange` | `(energy: float, channel: int = 1)` | Sets the pyro sensor's energy range |
| `setEnergyReference` | `(energy_reference_value: float, channel: int = 1)` | Sets the pyro sensor's energy reference value |
| `setEnergyReferenceState` | `(energy_reference_state: int, channel: int = 1)` | Sets the instrument's energy reference state |
| `setExternalNtcParameter` | `(r0_coefficient: float, beta_coefficient: float, channel: int = 1)` | Sets the temperature calculation coefficients for the NTC sensor externally connected to the instrument (NTC IN) |
| `setFanAdjustParameters` | `(voltage_min: float, voltage_max: float, temperature_min: float, temperature_max: float, channel: int = 1)` | Sets fan parameters |
| `setFanMode` | `(mode: Connection.TLPMx.TLPMxValues.FanMode, channel: int = 1)` | Sets the state of the fan |
| `setFanRpm` | `(max_rpm: float, target_rpm: float, channel: int = 1)` | Sets fan RPM |
| `setFanTemperatureSource` | `(source: Connection.TLPMx.TLPMxValues.FanTemperatureSource, channel: int = 1)` | Sets the source for the fan temperature control |
| `setFanVoltage` | `(voltage: float, channel: int = 1)` | Sets the fan voltage |
| `setFilterAutoMode` | `(filter_auto_position_detection: int)` | Enables / disables the automatic filter position detection |
| `setFilterPosition` | `(filter_position: int)` | Sets the current filter position |
| `setFrequencyMode` | `(frequency_mode: Connection.TLPMx.TLPMxValues.FrequencyMode, channel: int = 1)` | Sets the instruments frequency measurement mode. Only for photodiodes |
| `setHostname` | `()` | Sets hostname |
| `setI2CMode` | `(mode: Connection.TLPMx.TLPMxValues.I2C)` | Changes the I2C speed and operating mode |
| `setInputAdapterType` | `(adapter_type: Connection.TLPMx.TLPMxValues.AdapterTypes, channel: int = 1)` | Set the sensor type to assume for custom sensors without calibration data memory connected to the instrument |
| `setInputFilterState` | `(input_filter_state: int, channel: int = 1)` | Set the instrument's photodiode input filter state |
| `setIPAddress` | `()` | Set which IP address the device has to communicate with |
| `setIPMask` | `()` | Sets IP mask |
| `setLineFrequency` | `(line_frequency: Connection.TLPMx.TLPMxValues.LineFrequency)` | Selects the line frequency |
| `setMeasurementPinEnergyLevel` | `(level: float, channel: int = 1)` | Sets the meas pin energy level in [J] |
| `setMeasurementPinPowerLevel` | `(level: float, channel: int = 1)` | Sets the meas pin power level in [W] |
| `setNegativeDutyCycle` | `(duty_cycle: float, channel: int = 1)` | Sets the low duty cycle in [%] |
| `setNegativePulseWidth` | `(pulse_duration: float, channel: int = 1)` | Sets the low pulse duration in [s] |
| `setPeakFilter` | `(peak_filter: int, channel: int = 1)` | Sets peak filter |
| `setPeakThreshold` | `(peak_threshold: float, channel: int = 1)` | Sets the peak detector threshold |
| `setPhotodiodeResponsivity` | `(responsivity: float, channel: int = 1)` | Sets the photodiode responsivity in ampere per watt [A/W] |
| `setPositionAnalogOutputSlope` | `(slope: float, channel: int = 1)` | Sets the responsivity in volts per µm [V/µm] for the analog output |
| `setPositiveDutyCycle` | `(duty_cycle: float, channel: int = 1)` | Sets the high duty cycle in [%] |
| `setPositivePulseWidth` | `(pulse_duration: float, channel: int = 1)` | Sets the high pulse duration in [s] |
| `setPowerAutoRange` | `(power_auto_range_mode: int, channel: int = 1)` | Sets the power auto range mode |
| `setPowerCalibrationPoints` | `(index: int, point_counts: int, wavelengths: _ctypes.Array, power_correction_factors: _ctypes.Array, channel: int = 1)` | Sets a list of wavelength and the corresponding power correction factor |
| `setPowerCalibrationPointsState` | `(index: int, state: int, channel: int = 1)` | Activates/inactivates the power calibration of this sensor |
| `setPowerRange` | `(power_range: float, channel: int = 1)` | Sets the sensor's power range |
| `setPowerReference` | `(power_reference_value: float, channel: int = 1)` | Sets the power reference value |
| `setPowerReferenceState` | `(power_reference_state: int, channel: int = 1)` | Sets the power reference state |
| `setPowerUnit` | `(power_unit: Connection.TLPMx.TLPMxValues.PowerUnit, channel: int = 1)` | Sets the unit of the power value |
| `setPyrosensorResponsivity` | `(responsivity: float, channel: int = 1)` | Sets the pyrosensor responsivity in volt per joule [V/J] |
| `setRange` | `(ranges: tuple[float, float], channel: int = 1)` | Sets ranges for (Power, Current) |
| `setSCPIPort` | `(port: int)` | Sets SCPI port |
| `setShutterPosition` | `(position: int)` | Sets the shutter position |
| `setSummertime` | `(time_mode: int)` | Set the clock to summertime |
| `setThermopileResponsivity` | `(responsivity: float, channel: int = 1)` | Sets the thermopile responsivity in volt per watt [V/W] |
| `setTime` | `(year: int, month: int, day: int, hour: int, minute: int, second: int)` | Set the system date and time of the powermeter |
| `setTimeoutValue` | `(value: int)` | Sets the interface communication timeout value |
| `setVoltageAutoRange` | `(voltage_auto_range_mode: int, channel: int = 1)` | Sets the voltage auto range mode |
| `setVoltageRange` | `(voltage_range: float, channel: int = 1)` | Sets the sensor's voltage range |
| `setVoltageRangeSearch` | `(channel: int = 1)` | Sets the voltage range search |
| `setVoltageReference` | `(voltage_reference_value: float, channel: int = 1)` | Sets the voltage reference value |
| `setVoltageReferenceState` | `(voltage_reference_state: int, channel: int = 1)` | Sets the voltage reference state |
| `setWavelength` | `(wavelength: float, channel: int = 1)` | Sets the users wavelength in nanometer [nm] |
| `setWebPort` | `(port: int)` | Sets web port |
| `startBurstArrayMeasurement` | `()` | Starts a burst array measurement |
| `startDarkAdjust` | `(channel: int = 1)` | Starts the dark current/zero offset adjustment procedure |
| `startMeasurementSequence` | `(auto_trigger_delay: int, channel: int = 1)` | Starts the measurement sequence |
| `startPeakDetector` | `(channel: int = 1)` | Starts peak finder |
| `writeRaw` | `(command: str)` | Writes directly to the instrument |
| `writeRegister` | `(register: Connection.TLPMx.TLPMxValues.Registers \| int, value: int)` | Writes the content of any writable instrument register |

### CAMERA

Camera panel (Monitor tab), FLIR/Teledyne camera. Class `CameraConnection` in `Connection/Camera.py`, 20 functions.

| Function | Arguments | Description |
|---|---|---|
| `captureImage` | `(name: str = 'script', fresh: bool = True, folder: str = '')` | Takes one image, saves it as PNG and NPY (raw values) and returns the beam statistics, for scripts, e.g. CAMERA:captureImage('rl_%'). The image is also shown in the camera panel (if the live image is not running). |
| `close` | `()` | **Do not call** (low level, used by the GUI itself). Closes the connection |
| `getBeamLog` | `()` | State of the beam log |
| `getExposure` | `()` | Returns the exposure time in µs |
| `getExposureRange` | `()` | Returns (minimum, maximum) of the exposure time in µs |
| `getGain` | `()` | Returns the gain in dB |
| `getGainRange` | `()` | Returns (minimum, maximum) of the gain in dB |
| `getMaximumValue` | `()` | Returns the maximum pixel value (saturation) of the current pixel format |
| `grabImage` | `()` | Returns the next image as 2D numpy array (starts the acquisition if needed), TimeoutError if there is none. The camera libraries keep the GIL while they wait, so the waiting is done in short steps with a sleep in between (a long wait inside them froze the GUI). |
| `identification` | `()` | Returns model and serial number |
| `isBeamLogging` | `()` | True while the beam of every image is written into a file |
| `open` | `()` | **Do not call** (low level, used by the GUI itself). Opens the connection (raises ConnectionError if not possible) |
| `restartAcquisition` | `()` | Stops and starts the acquisition again (recovers a camera that stopped sending images) |
| `setExposure` | `(exposure: float)` | Sets the exposure time in µs (clipped to the allowed range) |
| `setFrameRateLimit` | `(frame_rate: float \| None)` | Limits the frame rate of the camera (fewer images that are dropped anyway, less load on the USB) |
| `setGain` | `(gain: float)` | Sets the gain in dB (clipped to the allowed range) |
| `startAcquisition` | `()` | Starts the continuous acquisition |
| `startBeamLog` | `(name: str = 'beam', folder: str = '', every: int = 1, save_images: bool = False)` | Writes the beam of every image (or every n-th image) of the live image, single images and captureImage into a CSV file until <stopBeamLog>, e.g. during a script or a measurement (the database only gets one value per logging interval with "Log beam"). The camera panel starts its live image if it is not running (and stops it again with stopBeamLog). A running beam log is stopped first. |
| `stopAcquisition` | `()` | Stops the acquisition |
| `stopBeamLog` | `()` | Stops the beam log of <startBeamLog> |

### ELECTROMETER

Electrometer panel (Monitor tab), Keithley 6514. Class `KeithleyPAmeterConnection` in `Connection/KeithleyPAmeter.py`, 59 functions.

| Function | Arguments | Description |
|---|---|---|
| `acquireZeroCorrect` | `()` | Acquire a new zero correct value |
| `breakOperation` | `()` | Sends ^C: clears any pending operation and output (the instrument answers "DCL"). Recovers an instrument that does not answer anymore, e.g. after INIT with an infinite arm count. |
| `calibrateCurrentOffset` | `()` | Input bias current calibration |
| `calibrateVoltageOffset` | `()` | Offset voltage calibration |
| `clean` | `()` | **Do not call** (low level, used by the GUI itself). Clean connection |
| `clearStatus` | `()` | Clears all event registers and error queue |
| `close` | `()` | **Do not call** (low level, used by the GUI itself). Puts the instrument back into local mode (front panel usable) and closes the connection |
| `configureCurrent` | `(current_range: Connection.KeithleyPAmeter.KeithleyPAmeterConnection.CurrentRange \| float \| str = 'AUTO', nplc: float = 1, damping: bool = False, zero_check: bool = False)` | Configures the instrument for current measurements |
| `getCurrentAutoRange` | `()` | Returns if auto range is enabled for current |
| `getCurrentRange` | `()` | Returns the current range in A |
| `getError` | `()` | Returns the oldest error of the error queue as (code, message); (0, 'No error') if empty |
| `getErrors` | `()` | Returns (and clears) all errors of the error queue |
| `getFunction` | `()` | Returns the sensing function (VOLT, CURR, RES or CHAR) |
| `getLastData` | `()` | Return latest 'raw' reading (does not trigger a new reading) |
| `getLineFrequency` | `()` | Read present line frequency setting |
| `getNPLC` | `()` | Returns the integration rate in power line cycles |
| `getZeroCheck` | `()` | Returns if zero check is enabled |
| `getZeroCorrect` | `()` | Returns if zero correct is enabled |
| `identification` | `()` | Returns the manufacturer, model number, serial number, and firmware revision levels of the unit |
| `initiate` | `()` | Trigger readings (they can be requested with getLastData/FETC?) |
| `loadState` | `(location: Connection.KeithleyPAmeter.KeithleyPAmeterConnection.MemoryLocation)` | "Returns into to the user-saved setup |
| `open` | `()` | **Do not call** (low level, used by the GUI itself). Opens the connection, checks the identification and sets the data format |
| `operationComplete` | `()` | Waits until all pending operations are finished (*OPC?) |
| `presetFrontPanel` | `()` | Front panel defaults like after power on (SYST:PRES): continuous readings, zero check on, auto range. Do not use INIT with an infinite arm count instead, the RS-232 parser is blocked then (only ^C helps). |
| `read` | `()` | **Do not call** (low level, used by the GUI itself). Trigger and return one reading with timestamp and status |
| `readAll` | `()` | Trigger and return all readings of one READ? (trigger count readings) |
| `readAverage` | `(count: int = 10)` | Takes <count> readings (one READ? with trigger count) and returns (mean, standard deviation, number of valid readings) |
| `readCurrent` | `()` | Trigger and return one current reading in A (nan if overflowed). Switches to the current function if needed. |
| `readData` | `()` | Trigger and return reading(s) (only the values) |
| `readline` | `()` | **Do not call** (low level, used by the GUI itself). Reads output line |
| `readValue` | `()` | Trigger and return one reading of the selected function (nan if overflowed) |
| `resetDevice` | `()` | Reset the device to default condition (the data format is set again) |
| `saveState` | `(location: Connection.KeithleyPAmeter.KeithleyPAmeterConnection.MemoryLocation)` | Saves the present setup as the user-saved setup |
| `selectFunction` | `(function: Connection.KeithleyPAmeter.KeithleyPAmeterConnection.Functions \| str)` | Select sensing function |
| `setAutoZero` | `(state: bool \| int)` | Enable or disable autozero |
| `setAverageFilter` | `(state: bool \| int, count: int = 10, moving: bool = False)` | Digital (average) filter over 2 to 100 readings, repeating or moving |
| `setChargeAutoDischarge` | `(state: bool \| int)` | Enable or disable auto discharge |
| `setChargeAutoDischargeLevel` | `(level: float)` | Set auto discharge level; -2.1e-5 to 2.1e-5 |
| `setChargeRange` | `(input_range: Connection.KeithleyPAmeter.KeithleyPAmeterConnection.ChargeRange \| float \| str)` | Sets charge range (enum, value in C or 'AUTO') |
| `setCurrentDamping` | `(state: bool \| int)` | Enable or disable damping |
| `setCurrentRange` | `(input_range: Connection.KeithleyPAmeter.KeithleyPAmeterConnection.CurrentRange \| float \| str)` | Sets current range (enum, value in A or 'AUTO') |
| `setDisplay` | `(state: bool \| int)` | Turns the front panel display on or off (off is a bit faster) |
| `setFormatElements` | `(reading: bool = True, time: bool = True, status: bool = True)` | Selects the data elements of the readings (the read functions expect all three) |
| `setLineFrequency` | `(frequency: Connection.KeithleyPAmeter.KeithleyPAmeterConnection.LineFrequency)` | Select power line frequency (in Hz); 50 or 60 |
| `setLocal` | `()` | Takes the instrument out of remote, the front panel can be used again (RS-232 only) |
| `setMedianFilter` | `(state: bool \| int, rank: int = 1)` | Median filter of rank 1 to 5 |
| `setNPLC` | `(nplc: float)` | Sets the integration rate in power line cycles (0.01 to 10, global for all functions, 1 PLC = 20 ms at 50 Hz) |
| `setRemote` | `()` | Puts the instrument into remote (RS-232 only) |
| `setResistanceGuard` | `(state: bool \| int)` | Enable or disable guard |
| `setResistanceRange` | `(input_range: Connection.KeithleyPAmeter.KeithleyPAmeterConnection.ResistanceRange \| float \| str)` | Sets resistance range (enum, value in Ohm or 'AUTO') |
| `setTriggerCount` | `(count: int)` | Number of readings per READ? (1 to 2500) |
| `setupTrigger` | `()` | Single readings on request: aborts a running (continuous) measurement, sets arm and trigger count to 1 and clears old errors. READ? is invalid with an infinite arm count (error 830, e.g. after using the front panel). |
| `setVoltageGuard` | `(state: bool \| int)` | Enable or disable guard |
| `setVoltageRange` | `(input_range: Connection.KeithleyPAmeter.KeithleyPAmeterConnection.VoltageRange \| float \| str)` | Sets voltage range (enum, value in V or 'AUTO') |
| `setZeroCheck` | `(state: bool \| int)` | Enable or disable zero check (input is shunted, readings are not the input signal) |
| `setZeroCorrect` | `(state: bool \| int)` | Enable or disable zero correct |
| `write` | `(cmd: str)` | **Do not call** (low level, used by the GUI itself). Write command string to connection |
| `writeBytes` | `(cmd: bytes)` | **Do not call** (low level, used by the GUI itself). Writes command in bytes to connection |
| `zeroCorrect` | `(function: Connection.KeithleyPAmeter.KeithleyPAmeterConnection.Functions = <Functions.CURRENT: 'CURR'>)` | Zero correction as in the manual (programming example amps): zero check on, lowest range, zero correct on, auto range on, zero check off. Nothing should change at the input during this procedure. |

### COBOLD

Measure tab, CoboldPC (currently disabled: not registered in the CommandServer). Class `CoboldConnection` in `Connection/Cobold.py`, 9 functions.

| Function | Arguments | Description |
|---|---|---|
| `close` | `()` | **Do not call** (low level, used by the GUI itself). Nothing to close (CoboldPC keeps running) |
| `command` | `(command: str)` | Sends a command to the command line of CoboldPC |
| `daqState` | `()` | Returns the DAq state (see <DAqState>), DAqState.UNKNOWN if CoboldPC is not running |
| `identification` | `()` | Returns the installation folder |
| `isRunning` | `()` | Returns if a CoboldPC process is running |
| `open` | `()` | **Do not call** (low level, used by the GUI itself). Checks the installation (raises ConnectionError if CoboldPC is not installed) |
| `startCobold` | `()` | Starts CoboldPC if it is not running (it executes its Startup.ccf) |
| `startMeasurement` | `(lmf_file: str \| pathlib.Path, comment: str = '')` | Starts a measurement from the hardware that is written into the given list mode file |
| `stopMeasurement` | `()` | Stops the measurement (closes the list mode file) and executes the optional save command |

<!-- END FUNCTION REFERENCE -->
