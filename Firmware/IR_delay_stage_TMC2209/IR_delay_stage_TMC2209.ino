#include <math.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>

#include <TMCStepper.h>  // library "TMCStepper" by teemuatlut (Arduino library manager)


// Same serial commands and answers as Firmware/IR_delay_stage_A4988 (the GUI works with both), but with a TMC2209.
// The TMC2209 is configured over its UART (PDN_UART pin): microstepping, motor current and StealthChop are set here
// in the code, so the potentiometer (Vref) and the pins MS1/MS2 do not select the step size or the current.
//
// Wiring of the TMC2209 module (e.g. BIGTREETECH/FYSETC, R_SENSE = 0.11 Ohm):
//   DIR  -> D2, STEP -> D3, EN -> D8 (active LOW like the A4988)
//   PDN_UART -> D4 (RX) directly and -> D5 (TX) through a 1 kOhm resistor (one-wire UART)
//   MS1, MS2 -> GND (UART address 0)
//   VM 12-24 V with a capacitor (>= 100 uF) close to the module, VIO 5 V of the Arduino, GND of both connected
//   Limit switches NC to GND on D9 (LIMIT1, top) and D10 (LIMIT2) like for the A4988
//
// Motor current (RMS, about 0.7-0.8 of the rated current):
// NEMA   (Model. Nr  )  Rated   RUN_CURRENT_MA
// NEMA8  (8HS11-0204S)  0.2 A   150
// NEMA11 (11HS20-0674S) 0.67 A  500
// NEMA14 (14HS20-1504S) 1.5 A   1000 (1.5 A gets hot, as for the A4988 1 A is enough)

// ---------- Pin assignment ----------
const uint8_t PIN_DIR     = 2;
const uint8_t PIN_STEP    = 3;
const uint8_t PIN_UART_RX = 4;
const uint8_t PIN_UART_TX = 5;
const uint8_t PIN_ENABLE  = 8;
const uint8_t PIN_LIMIT1  = 9;
const uint8_t PIN_LIMIT2  = 10;

// NC switches to GND (INPUT_PULLUP):
// LOW = normal, HIGH = limit activated / wire disconnected.
// Positive direction = upward, toward TOP.

// ---------- Driver settings ----------
const float R_SENSE = 0.11f;              // sense resistor of the module in Ohm (BIGTREETECH/FYSETC: 0.11)
const uint8_t DRIVER_ADDRESS = 0;         // MS1 and MS2 at GND
const uint16_t RUN_CURRENT_MA = 1000;     // RMS current while moving, see the table above
const float HOLD_MULTIPLIER = 0.5f;       // current at standstill as part of the run current
const uint32_t UART_BAUD = 57600;         // SoftwareSerial is not reliable at 115200 on a 16 MHz Arduino

TMC2209Stepper driver(PIN_UART_RX, PIN_UART_TX, R_SENSE, DRIVER_ADDRESS);

const long MAX_POSITION = 2147483647L;
const long MIN_POSITION = (-2147483647L - 1L);

char lineBuffer[100];
uint8_t lineLength = 0;

enum Mode { FULL, HALF, QUARTER, EIGHTH, SIXTEENTH };
Mode mode = SIXTEENTH;

// Position unit is always 1/16 of a full step.
long position = 0;
long targetPosition = 0;

bool enabled = false;
bool moving = false;
int8_t motionDirection = 0;
bool zeroSet = false;          // ZERO was called since the start of the Arduino (position is lost on a restart)
bool driverOk = false;         // the TMC2209 answers on the UART and has the settings of this firmware

// Speed and acceleration are in 1/16 steps in every mode, so changing the mode does not change the speed.
uint32_t maxSpeed = 10000;     // 1/16 steps/s
uint32_t acceleration = 0;     // 1/16 steps/s^2 (0 means instant acceleration/deceleration)
float velocity = 0.0f;         // 1/16 steps/s

uint32_t lastUpdateUs = 0;
uint32_t lastStepUs = 0;

// ---------- Utility functions ----------

long stepSize() {
  switch (mode) {
    case FULL:      return 16;
    case HALF:      return 8;
    case QUARTER:   return 4;
    case EIGHTH:    return 2;
    case SIXTEENTH: return 1;
  }
  return 1;
}

const char* modeName() {
  switch (mode) {
    case FULL:      return "FULL";
    case HALF:      return "HALF";
    case QUARTER:   return "QUARTER";
    case EIGHTH:    return "EIGHTH";
    case SIXTEENTH: return "SIXTEENTH";
  }
  return "?";
}

// MRES of the TMC2209: 8 = full step, 7 = 1/2, 6 = 1/4, 5 = 1/8, 4 = 1/16 (0 = 1/256)
uint8_t modeMres() {
  switch (mode) {
    case FULL:      return 8;
    case HALF:      return 7;
    case QUARTER:   return 6;
    case EIGHTH:    return 5;
    case SIXTEENTH: return 4;
  }
  return 4;
}

bool limit1Hit() {
  return digitalRead(PIN_LIMIT1) == HIGH;
}
bool limit2Hit() {
  return digitalRead(PIN_LIMIT2) == HIGH;
}

// Writes all settings into the TMC2209 and reads the step size back. The driver forgets them when its motor supply
// (VM) is switched off, so checkDriver() calls this again after a reset of the driver.
void configureDriver() {
  driver.GSTAT(0b111);              // clear reset/error flags (reset is set again by the next power-up of the driver)
  driver.pdn_disable(true);         // PDN_UART pin is the UART, not power down
  driver.mstep_reg_select(true);    // step size from MRES, not from the pins MS1/MS2
  driver.I_scale_analog(false);     // current from the register, not from the potentiometer (Vref)
  driver.toff(4);                   // enables the driver stage (0 would switch it off)
  driver.blank_time(24);
  driver.rms_current(RUN_CURRENT_MA, HOLD_MULTIPLIER);
  driver.iholddelay(10);            // slowly down to the hold current after a move
  driver.TPOWERDOWN(20);            // about 0.4 s after the last step
  driver.en_spreadCycle(false);     // StealthChop: quiet, no vibrations of the delay line
  driver.pwm_autoscale(true);
  driver.pwm_autograd(true);
  driver.intpol(true);              // steps interpolated to 1/256 inside the driver (smoother, same position)
  driver.mres(modeMres());

  driverOk = driver.mres() == modeMres();
}

// True if the TMC2209 answers and has the settings of this firmware (configured again after a reset of the driver).
// Takes a few milliseconds, so it is not called while moving.
bool checkDriver() {
  if (driver.test_connection() != 0) {
    driverOk = false;
    return false;
  }
  if (!driverOk || (driver.GSTAT() & 0x01)) configureDriver();
  return driverOk;
}

void reportStatus(const char* arg) {
  if (!strcmp(arg, "MODE"))        Serial.println(modeName());
  else if (!strcmp(arg, "ENABLE")) Serial.println(enabled ? 1 : 0);
  else if (!strcmp(arg, "SPEED"))  Serial.println(maxSpeed);
  else if (!strcmp(arg, "ACCEL"))  Serial.println(acceleration);
  else if (!strcmp(arg, "POS"))    Serial.println(position);  // Integer 1/16-step units
  else if (!strcmp(arg, "TARGET")) Serial.println(targetPosition);
  else if (!strcmp(arg, "MOVING")) Serial.println(moving ? 1 : 0);
  else if (!strcmp(arg, "LIMIT"))  Serial.println((limit1Hit() ? 1 : 0) | (limit2Hit() ? 2 : 0)); // Bit 0 = LIMIT1; bit 1 = LIMIT2
  else if (!strcmp(arg, "ZEROED")) Serial.println(zeroSet ? 1 : 0);
  // only in this firmware: 1 if the TMC2209 answers on the UART and is configured (not while moving, takes a few ms)
  else if (!strcmp(arg, "DRIVER")) Serial.println(moving ? (driverOk ? 1 : 0) : (checkDriver() ? 1 : 0));
  else                             Serial.println("ERR unknown_argument");
}

void stopImmediately() {
  moving = false;
  velocity = 0.0f;
  targetPosition = position;
  motionDirection = 0;
  digitalWrite(PIN_STEP, LOW);
}

bool parseLongArg(const char* text, long &value) {
  if (text == NULL || *text == '\0') return false;

  char* endPtr;
  value = strtol(text, &endPtr, 10);
  return *endPtr == '\0' && endPtr != text;
}

void startMove(long steps) {
  if (!enabled) {
    Serial.println("ERR motor_disabled");
    return;
  }

  if (moving) {
    Serial.println("ERR already_moving");
    return;
  }

  if (steps == 0) {
    Serial.println("OK");
    return;
  }

  // Check limits before starting.
  if (steps > 0 && limit1Hit()) {
    Serial.println("ERR limit1_active");
    return;
  }

  if (steps < 0 && limit2Hit()) {
    Serial.println("ERR limit2_active");
    return;
  }

  // Without the driver (no motor supply, UART wire) the position would be counted although the motor does not move,
  // and after a reset of the driver the step size would be wrong.
  if (!checkDriver()) {
    Serial.println("ERR driver_not_responding");
    return;
  }

  // Convert driver steps into fixed 1/16-step position units.
  const int64_t newTarget = (int64_t)position + (int64_t)steps;

  if (newTarget > MAX_POSITION || newTarget < MIN_POSITION) {
    Serial.println("ERR position_overflow");
    return;
  }

  targetPosition = (long)newTarget;
  motionDirection = steps > 0 ? 1 : -1;
  velocity = 0.0f;
  moving = true;

  digitalWrite(PIN_DIR, motionDirection > 0 ? HIGH : LOW);
  delayMicroseconds(5);

  lastUpdateUs = micros();
  lastStepUs = lastUpdateUs;

  Serial.println("OK");
}

// ---------- Serial command processing ----------

void printHelp() {
  Serial.println("Commands:");
  Serial.println("IDN?");
  Serial.println("STATUS MODE|ENABLE|SPEED|ACCEL|POS|TARGET|MOVING|LIMIT|ZEROED|DRIVER");
  Serial.println("MODE FULL|HALF|QUARTER|EIGHTH|SIXTEENTH");
  Serial.println("ENABLE 0|1");
  Serial.println("MOVE <signed_steps (in_current_mode)>|ZERO");
  Serial.println("SPEED <16th_steps_per_second (1_to_100000)>");
  Serial.println("ACCEL <16th_steps_per_second_squared (0_to_100000)>");
  Serial.println("HALT");
  Serial.println("ZERO");
  Serial.println("HELP");
}

void processCommand(char* line) {
  char original[100];
  strncpy(original, line, sizeof(original) - 1);
  original[sizeof(original) - 1] = '\0';

  char* cmd = strtok(line, " \t");
  char* arg = strtok(NULL, " \t");
  char* extra = strtok(NULL, " \t");

  Serial.println(original);

  if (cmd == NULL) return;

  if (extra != NULL) {
    Serial.println("ERR too_many_arguments");
    return;
  }

  if (!strcmp(cmd, "IDN?")) {
    if (arg != NULL) {
      Serial.println("ERR unexpected_argument");
      return;
    }
    // same identification as the A4988 firmware: the GUI checks it when connecting
    Serial.println("AdjustableDelayStage by Alexander Redl");
    return;
  }

  if (!strcmp(cmd, "STATUS")) {
    if (arg == NULL) {
      Serial.println("ERR missing_status");
      return;
    }
    reportStatus(arg);
    return;
  }

  if (!strcmp(cmd, "HELP")) {
    printHelp();
    return;
  }

  if (!strcmp(cmd, "ENABLE")) {
    long value;
    if (!parseLongArg(arg, value) || (value != 0 && value != 1)) {
      Serial.println("ERR use_ENABLE_0_or_1");
      return;
    }

    if (!value && moving) stopImmediately();
    // the settings are written again if the driver was reset (motor supply switched on after the Arduino)
    if (value) checkDriver();
    enabled = value;
    digitalWrite(PIN_ENABLE, enabled ? LOW : HIGH); // TMC2209 EN is active LOW

    Serial.println("OK");
    return;
  }

  if (!strcmp(cmd, "MODE")) {
    if (moving) {
      Serial.println("ERR stop_before_changing_mode");
      return;
    }

    if (arg == NULL) {
      Serial.println("ERR missing_mode");
      return;
    }

    Mode newMode;
    if (!strcmp(arg, "FULL"))           newMode = FULL;
    else if (!strcmp(arg, "HALF"))      newMode = HALF;
    else if (!strcmp(arg, "QUARTER"))   newMode = QUARTER;
    else if (!strcmp(arg, "EIGHTH"))    newMode = EIGHTH;
    else if (!strcmp(arg, "SIXTEENTH")) newMode = SIXTEENTH;
    else {
      Serial.println("ERR invalid_mode");
      return;
    }

    // the mode is kept also without the driver, it is written with the other settings once the driver answers
    mode = newMode;
    if (driver.test_connection() == 0) {
      driver.mres(modeMres());
      driverOk = driver.mres() == modeMres();
    } else {
      driverOk = false;
    }

    Serial.println("OK");
    return;
  }

  if (!strcmp(cmd, "SPEED") || !strcmp(cmd, "ACCEL")) {
    if (moving) {
      Serial.println("ERR stop_before_changing_speed_or_accel");
      return;
    }

    long value;
    if (!parseLongArg(arg, value) || value < 0 || value > 100000) {
      Serial.println("ERR value_must_be_0_to_100000");
      return;
    }

    // No speed would divide by zero when calculating the step interval.
    if (!strcmp(cmd, "SPEED") && value == 0) {
      Serial.println("ERR speed_must_not_be_0");
      return;
    }

    if (!strcmp(cmd, "SPEED")) maxSpeed = value;
    else acceleration = value;

    Serial.println("OK");
    return;
  }

  if (!strcmp(cmd, "MOVE")) {
    if (arg == NULL) {
      Serial.println("ERR missing_step_count");
      return;
    }

    if (!strcmp(arg, "ZERO")) {
      startMove(-position);
      return;
    }

    long steps;
    if (!parseLongArg(arg, steps)) {
      Serial.println("ERR invalid_step_count");
      return;
    }
    startMove(steps * stepSize());
    return;
  }

  if (!strcmp(cmd, "ZERO")) {
    if (moving) {
      Serial.println("ERR stop_before_zero");
      return;
    }

    position = 0;
    targetPosition = 0;
    zeroSet = true;

    Serial.println("OK");
    return;
  }

  if (!strcmp(cmd, "HALT")) {
    stopImmediately();

    Serial.println("OK");
    return;
  }

  Serial.println("ERR unknown_command");
}

// ---------- Motion control ----------

void updateMotion() {
    if (!moving || !enabled) return;

    const uint32_t now = micros();

    // The target can be between two steps of the current mode (e.g. MOVE ZERO after changing the mode): the
    // position would jump around it forever, so closer than one step is reached.
    if (labs(targetPosition - position) < stepSize()) {
        stopImmediately();
        return;
    }

    // No acceleration/deceleration ramp: run at max speed and stop abruptly.
    if (acceleration == 0) {
        velocity = maxSpeed;
    } else {
        // Determine movement direction.
        const int direction = (targetPosition > position) ? 1 : (targetPosition < position) ? -1 : 0;

        if (direction == 0) {
            stopImmediately();
            return;
        }

        // Remaining distance in 1/16 steps, the unit of the speed.
        const int64_t remainingUnits = (int64_t)targetPosition - position;
        const float remainingSteps = (float)(remainingUnits >= 0 ? remainingUnits : -remainingUnits);

        // Calculate braking speed from remaining distance.
        const float brakingSpeed = sqrtf(2.0f * acceleration * remainingSteps);

        const float desiredSpeed = (brakingSpeed < maxSpeed) ? brakingSpeed : maxSpeed;

        // Update velocity based on elapsed time (lastUpdateUs is set at the start of a move).
        const float dt = (uint32_t)(now - lastUpdateUs) / 1000000.0f;
        lastUpdateUs = now;

        if (velocity < desiredSpeed) {
            velocity += acceleration * dt;
            if (velocity > desiredSpeed) velocity = desiredSpeed;
        } else if (velocity > desiredSpeed) {
            velocity -= acceleration * dt;
            if (velocity < desiredSpeed) velocity = desiredSpeed;
        }

        if (velocity < 1.0f) velocity = 1.0f;
    }

    // Enforce the relevant limit switch.
    const int direction = (targetPosition > position) ? 1 : -1;

    if ((direction > 0 && limit1Hit()) || (direction < 0 && limit2Hit())) {
        stopImmediately();
        return;
    }

    // Generate the next step when its interval has elapsed.
    const uint32_t intervalUs = (uint32_t)(1000000.0f / velocity * stepSize());

    if ((uint32_t)(now - lastStepUs) >= intervalUs) {
        lastStepUs = now;

        digitalWrite(PIN_DIR, direction > 0 ? HIGH : LOW);
        digitalWrite(PIN_STEP, HIGH);
        delayMicroseconds(3);       // TMC2209 needs at least 100 ns
        digitalWrite(PIN_STEP, LOW);

        position += direction * stepSize();
    }
}

void setup() {
  pinMode(PIN_DIR,    OUTPUT);
  pinMode(PIN_STEP,   OUTPUT);
  pinMode(PIN_ENABLE, OUTPUT);

  pinMode(PIN_LIMIT1, INPUT_PULLUP);
  pinMode(PIN_LIMIT2, INPUT_PULLUP);

  digitalWrite(PIN_STEP,   LOW);
  digitalWrite(PIN_ENABLE, HIGH);   // motor off until ENABLE 1

  Serial.begin(115200);

  driver.beginSerial(UART_BAUD);
  // the driver may not answer yet (motor supply off): then it is configured with the next ENABLE 1, MOVE or STATUS DRIVER
  checkDriver();
}

void loop() {
  // Read complete newline-terminated commands.
  while (Serial.available() > 0) {
    const char c = Serial.read();

    if (c == '\r') continue;

    if (c == '\n') {
      lineBuffer[lineLength] = '\0';
      processCommand(lineBuffer);
      lineLength = 0;
    } else if (lineLength < sizeof(lineBuffer) - 1) {
      lineBuffer[lineLength++] = c;
    } else {
      lineLength = 0;
      Serial.println("ERR command_too_long");
    }
  }

  updateMotion();
}
