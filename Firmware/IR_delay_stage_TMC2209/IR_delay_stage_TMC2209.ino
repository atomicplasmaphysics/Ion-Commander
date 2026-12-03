#include <ctype.h>
#include <math.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>

// using the TMC2209 over UART (library TMCStepper): PDN_UART to RX directly and to TX via 1k, MS1/MS2 to GND
#include <TMCStepper.h>


// using the TMC2209 with 11R testing-resistors.
// !MAKE SURE TO SET THE "RUN_CURRENT_MA" VARIABLE MOTOR-SPECIFIC AND TO ADJUST THE POTI!
// NEMA   (Model. Nr  )  Rated   RUN_CURRENT_MA  Pot Vref
// NEMA8  (8HS11-0204S)  0.20 A  150             0.21 V
// NEMA11 (11HS20-0674S) 0.67 A  500             0.71 V
// NEMA14 (14HS20-1504S) 1.50 A  1000            1.41 V

// ---------- Serial ----------
const uint32_t SERIAL_BAUD = 115200;    // USB serial to the PC

// ---------- Pin assignment ----------
const uint8_t PIN_DIR     = 2;
const uint8_t PIN_STEP    = 3;
const uint8_t PIN_UART_RX = 4;
const uint8_t PIN_UART_TX = 5;
const uint8_t PIN_ENABLE  = 8;
const uint8_t PIN_LIMIT1  = 9;
const uint8_t PIN_LIMIT2  = 10;
const uint8_t PIN_LED_LIMIT1 = 11;
const uint8_t PIN_LED_LIMIT2 = 12;

// NC switches to GND (INPUT_PULLUP):
// LOW = normal, HIGH = limit activated / wire disconnected.
// The limit LEDs (pin -> resistor -> LED -> GND) light while their switch reads HIGH.
// Positive direction = upward, toward TOP.

// ---------- Driver ----------
const float R_SENSE = 0.11f;            // Ohm
const uint8_t DRIVER_ADDRESS = 0;       // MS1 and MS2 at GND
const uint16_t RUN_CURRENT_MA = 1000;   // RMS
const float HOLD_MULTIPLIER = 0.5f;     // hold current / run current
const uint32_t UART_BAUD = 57600;       // SoftwareSerial is not reliable at 115200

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
bool driverOk = false;         // driver answers and has the settings of configureDriver()
int8_t tempInternal = 0;       // last temperature flags of the driver (see reportTempInternal())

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

void configureDriver() {
  driver.GSTAT(0b111);              // clear reset flag
  driver.pdn_disable(true);         // PDN_UART is UART
  driver.mstep_reg_select(true);    // step size from MRES, not MS1/MS2
  driver.I_scale_analog(false);     // current from RUN_CURRENT_MA, not Vref
  driver.toff(4);
  driver.blank_time(24);
  driver.rms_current(RUN_CURRENT_MA, HOLD_MULTIPLIER);
  driver.iholddelay(10);
  driver.TPOWERDOWN(20);
  driver.en_spreadCycle(false);     // StealthChop
  driver.pwm_autoscale(true);
  driver.pwm_autograd(true);
  driver.intpol(true);
  driver.mres(modeMres());

  driverOk = driver.mres() == modeMres();
}

// The driver loses its settings when VM is switched off (reset flag set). Takes a few ms, not while moving.
bool checkDriver() {
  if (driver.test_connection() != 0) {
    driverOk = false;
    return false;
  }
  if (!driverOk || (driver.GSTAT() & 0x01)) configureDriver();
  return driverOk;
}

// Temperature flags of the driver chip: 0 = OK, 1 = above 120 °C (pre-warning), 2 = overtemperature shutdown (the
// driver switches the motor off until it cooled down). Read over UART (a few ms), so while moving the last value.
void reportTempInternal() {
  if (!moving) {
    if (!checkDriver()) {
      Serial.println("ERR driver_not_responding");
      return;
    }
    const uint32_t status = driver.DRV_STATUS();   // bit 0 = otpw, bit 1 = ot
    tempInternal = (status & 0x02) ? 2 : (status & 0x01) ? 1 : 0;
  }
  Serial.println(tempInternal);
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
  else if (!strcmp(arg, "DRIVER")) Serial.println((moving ? driverOk : checkDriver()) ? 1 : 0);
  else if (!strcmp(arg, "TEMPI"))  reportTempInternal();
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
  Serial.println("STATUS MODE|ENABLE|SPEED|ACCEL|POS|TARGET|MOVING|LIMIT|ZEROED|DRIVER|TEMPI");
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

  // Commands are case-insensitive: parse in uppercase, but echo the line as received.
  for (char* p = line; *p; ++p) *p = toupper((unsigned char)*p);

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
    Serial.println("AdjustableDelayStage by Alexander Redl");
    return;
  }

  if (!strcmp(cmd, "STATUS")) {
    if (arg == NULL) {
      Serial.println("ERR missing_status");
      return;
    }
    if (extra != NULL) {
      Serial.println("ERR unexpected_extra");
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
    if (value) checkDriver();
    enabled = value;
    digitalWrite(PIN_ENABLE, enabled ? LOW : HIGH); // TMC2209 ENABLE is active LOW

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
        delayMicroseconds(3);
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
  pinMode(PIN_LED_LIMIT1, OUTPUT);
  pinMode(PIN_LED_LIMIT2, OUTPUT);

  digitalWrite(PIN_STEP,   LOW);
  digitalWrite(PIN_ENABLE, HIGH);

  Serial.begin(SERIAL_BAUD);

  driver.beginSerial(UART_BAUD);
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

  digitalWrite(PIN_LED_LIMIT1, limit1Hit() ? HIGH : LOW);
  digitalWrite(PIN_LED_LIMIT2, limit2Hit() ? HIGH : LOW);
}
