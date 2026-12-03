#include "cultivator.h"

#include <cmath>
#include <cstring>

Cultivator::Cultivator(TelemetryPacket& telemetry, SettingsPacket& setts, DataBridge& dataBridge)
    : telemetry_(telemetry),
      setts_(setts),
      bridgeObjRef_(dataBridge),

      initialized_(false),
      current_daynight_mode_(1),

      last_30m_ms_(0),
      last_12h_ms_(0),
      light_fading_(false),
      light_fade_target_on_(false),
      light_fade_start_ms_(0),

      heater_active_(false),
      heater_start_ms_(0),
      heater_duration_ms_(0),
      current_heater_duty_(0) {}

bool Cultivator::init() {
    /* Set pins */
    pinMode(TEMP_SENSOR_PIN, INPUT_PULLUP);
    pinMode(PH_SENSOR_PIN, INPUT);
    pinMode(WL_SENSOR_PIN, INPUT);

    pinMode(HEATER_MOS_PIN, OUTPUT);
    pinMode(LB_PIN, OUTPUT);
    pinMode(LS_PIN, OUTPUT);
    pinMode(LU_PIN, OUTPUT);
    pinMode(PH_MOTOR_PIN, OUTPUT);

    pinMode(TB6612_PWMA_PIN, OUTPUT);
    pinMode(TB6612_AIN1_PIN, OUTPUT);
    pinMode(TB6612_AIN2_PIN, OUTPUT);
    pinMode(TB6612_PWMB_PIN, OUTPUT);
    pinMode(TB6612_BIN1_PIN, OUTPUT);
    pinMode(TB6612_BIN2_PIN, OUTPUT);
    pinMode(TB6612_STBY_PIN, OUTPUT);

    digitalWrite(TB6612_STBY_PIN, LOW);
    digitalWrite(TB6612_AIN1_PIN, LOW);
    digitalWrite(TB6612_AIN2_PIN, LOW);
    digitalWrite(TB6612_BIN1_PIN, LOW);
    digitalWrite(TB6612_BIN2_PIN, LOW);
    analogWrite(TB6612_PWMA_PIN, 0);
    analogWrite(TB6612_PWMB_PIN, 0);

    digitalWrite(HEATER_MOS_PIN, LOW);
    digitalWrite(PH_MOTOR_PIN, LOW);
    analogWrite(HEATER_MOS_PIN, 0);

    /* Init telemetry defaults */
    telemetry_.temp = 0.0f;
    telemetry_.ph = 0.0f;
    telemetry_.turbidity_ntu = 0.0f;
    telemetry_.water_level_ok = false;
    telemetry_.uptime_sec = 0;
    telemetry_.state_code = 0;

    /* Init timers */
    const uint32_t now_ms = millis();
    last_30m_ms_ = now_ms;
    last_12h_ms_ = now_ms;
    initialized_ = true;

    /* Init sensors and wires */
    tempSensor_.begin();
    tempSensor_.setResolution(12);

    return true;
}

void Cultivator::tick() {
    if (!initialized_) return;

    const uint32_t now_ms = millis();

    // Update non-blocking PWM transitions
    updateLightFade(now_ms);
    updateHeaterCurve(now_ms);

    // Execute 12h cycle tick
    if (static_cast<uint32_t>(now_ms - last_12h_ms_) >= HOUR12_INTERVAL_MS) {
        last_12h_ms_ = now_ms;
        runTwelveHourTasks(now_ms);
    }

    // Execute 30m cycle tick
    if (static_cast<uint32_t>(now_ms - last_30m_ms_) >= MIN30_INTERVAL_MS) {
        last_30m_ms_ = now_ms;
        runThirtyMinuteTasks(now_ms);
    }

    // Read real time
    // - [not used yet]
}

bool Cultivator::harvest() {
    if (!initialized_ || harvest_running_ || HARVEST_PUMP_MLS <= 0.0f) return false;

    const float sec_per_vol = static_cast<float>(setts_.harvest_amount_ml) /
                              static_cast<float>(HARVEST_PUMP_MLS);
    const float forward_s = sec_per_vol + static_cast<float>(HARVEST_PREPUMP_S);
    if (forward_s <= 0.0f) return false;

    harvest_forward_ms_ = static_cast<uint32_t>(forward_s * 1000.0f);
    harvest_reverse_ms_ = static_cast<uint32_t>(HARVEST_PREPUMP_S) * 1000UL;
    harvest_start_ms_ = millis();
    harvest_reversing_ = false;
    harvest_running_ = true;

    digitalWrite(TB6612_STBY_PIN, HIGH);

    // Turn on both A and B
    digitalWrite(TB6612_AIN1_PIN, HIGH);
    digitalWrite(TB6612_AIN2_PIN, LOW);
    analogWrite(TB6612_PWMA_PIN, PWM_MAX_DUTY);

    digitalWrite(TB6612_BIN1_PIN, HIGH);
    digitalWrite(TB6612_BIN2_PIN, LOW);
    analogWrite(TB6612_PWMB_PIN, PWM_MAX_DUTY);

    return true;
}

void Cultivator::updateHarvest(uint32_t now_ms) {
    if (!harvest_running_) return;

    const uint32_t elapsed = static_cast<uint32_t>(now_ms - harvest_start_ms_);

    if (!harvest_reversing_) {
        if (elapsed < harvest_forward_ms_) return;

        // Turn off B
        digitalWrite(TB6612_BIN1_PIN, LOW);
        digitalWrite(TB6612_BIN2_PIN, LOW);
        analogWrite(TB6612_PWMB_PIN, 0);

        if (harvest_reverse_ms_ > 0) {
            // Reverse A
            harvest_reversing_ = true;
            harvest_start_ms_ = now_ms;
            digitalWrite(TB6612_AIN1_PIN, LOW);
            digitalWrite(TB6612_AIN2_PIN, HIGH);
            analogWrite(TB6612_PWMA_PIN, PWM_MAX_DUTY);
            return;
        }
    } else if (elapsed < harvest_reverse_ms_) {
        return;
    }

    digitalWrite(TB6612_AIN1_PIN, LOW);
    digitalWrite(TB6612_AIN2_PIN, LOW);
    analogWrite(TB6612_PWMA_PIN, 0);
    digitalWrite(TB6612_STBY_PIN, LOW);

    harvest_running_ = false;
    harvest_reversing_ = false;
}

void Cultivator::runThirtyMinuteTasks(uint32_t now_ms) {
    // Process water level first
    const bool water_ok = readWaterLevel();
    telemetry_.water_level_ok = water_ok;

    // Control temperature
    const float temp_c = readTemperatureC();
    telemetry_.temp = temp_c;

    if (!water_ok) {
        stopHeater();
    } else {
        const float kp = static_cast<float>(setts_.heater_max_force) / 100.0f;
        const float power_eff = static_cast<float>(HEATER_POWER) * kp;

        if (temp_c < setts_.target_temp && power_eff > 0.0f) {
            // t = (c * m * delta_T) / (P * kp) [m ~= V for density ~ 1 g/ml]
            const float delta_t = (setts_.target_temp - temp_c) + static_cast<float>(TEMP_INADVANCE);
            if (delta_t > 0.0f) {
                const float joules = setts_.solution_heat_cap *
                                     static_cast<float>(setts_.volume_ml) *
                                     delta_t;
                const float raw_sec = joules / power_eff;
                const uint32_t heater_sec = raw_sec > 0.0f ? static_cast<uint32_t>(raw_sec) : 0U;
                startHeaterCurve(heater_sec, now_ms);
            } else {
                stopHeater();
            }
        } else {
            stopHeater();
        }
    }

    triggerTelemetry();
}

void Cultivator::runTwelveHourTasks(uint32_t now_ms) {
    // Read turbidity
    telemetry_.turbidity_ntu = readRawTurbidity();

    // Read pH
    telemetry_.ph = readPH();
}

/* --- SENSOR READ FUNCTIONS --- */
float Cultivator::readRawTurbidity() {
    // TODO
    return 0.0f;
}

float Cultivator::readPH() {
    // TODO
    return 0.0f;
}

float Cultivator::readTemperatureC() {
    uint16_t samples_x100[MEDIAN_MAX_SAMPLES] = {0};
    size_t valid_count = 0;

    for (size_t i = 0; i < MEDIAN_MAX_SAMPLES; ++i) {
        tempSensor_.requestTemperatures();
        const float raw_c = tempSensor_.getTempCByIndex(0);

        // Remove errors and corrupted values
        if (raw_c > -55.0f && raw_c < 125.0f) {
            const int32_t scaled = static_cast<int32_t>(std::lround(raw_c * 100.0f));
            if (scaled >= 0 && scaled <= 65535) {
                samples_x100[valid_count++] = static_cast<uint16_t>(scaled);
            }
        }
    }

    if (valid_count == 0) return 0.0f;

    const uint16_t filtered_x100 = medianFilter(samples_x100, valid_count);
    return static_cast<float>(filtered_x100) / 100.0f;
}

bool Cultivator::readWaterLevel() {
    // TODO
    return false;
}

/* --- HEATER CONTROL FUNCTIONS --- */
void Cultivator::setHeaterState(bool enabled) {
    if (!enabled) {
        stopHeater();
        return;
    }
    const uint16_t peak_duty = static_cast<uint16_t>(
        (static_cast<uint32_t>(PWM_MAX_DUTY) * setts_.heater_max_force) / 100U
    );
    current_heater_duty_ = peak_duty;
    analogWrite(HEATER_MOS_PIN, current_heater_duty_);
}

void Cultivator::startHeaterCurve(uint32_t duration_sec, uint32_t now_ms) {
    if (duration_sec == 0) {
        stopHeater();
        return;
    }
    heater_active_ = true;
    heater_start_ms_ = now_ms;
    heater_duration_ms_ = duration_sec * 1000UL;
}

void Cultivator::stopHeater() {
    heater_active_ = false;
    heater_duration_ms_ = 0;
    current_heater_duty_ = 0;
    analogWrite(HEATER_MOS_PIN, 0);
}

void Cultivator::updateHeaterCurve(uint32_t now_ms) {
    if (!heater_active_) return;

    const uint32_t elapsed = static_cast<uint32_t>(now_ms - heater_start_ms_);
    if (heater_duration_ms_ == 0 || elapsed >= heater_duration_ms_) {
        stopHeater();
        return;
    }

    const uint16_t peak_duty = static_cast<uint16_t>(
        (static_cast<uint32_t>(PWM_MAX_DUTY) * setts_.heater_max_force) / 100U
    );

    const uint32_t ramp_ms = static_cast<uint32_t>(setts_.heater_fade_sec) * 1000UL;
    const uint32_t half_window_ms = heater_duration_ms_ / 2U;
    const uint32_t effective_ramp_ms = (ramp_ms < half_window_ms) ? ramp_ms : half_window_ms;

    uint16_t duty = peak_duty;
    if (effective_ramp_ms > 0) {
        const uint32_t down_start_ms = heater_duration_ms_ - effective_ramp_ms;
        if (elapsed < effective_ramp_ms) {
            const float up_ratio = static_cast<float>(elapsed) / static_cast<float>(effective_ramp_ms);
            duty = static_cast<uint16_t>(static_cast<float>(peak_duty) * up_ratio);
        } else if (elapsed > down_start_ms) {
            const uint32_t remaining = heater_duration_ms_ - elapsed;
            const float down_ratio = static_cast<float>(remaining) / static_cast<float>(effective_ramp_ms);
            duty = static_cast<uint16_t>(static_cast<float>(peak_duty) * down_ratio);
        }
    }

    current_heater_duty_ = duty;
    analogWrite(HEATER_MOS_PIN, current_heater_duty_);
}

/* --- BUBBLING CONTROL FUNCTIONS --- */
void Cultivator::setBubblingLevel(uint8_t level_percent) {
    // TODO
    (void)level_percent;
}

/* --- LIGHT CONTROL FUNCTIONS --- */
void Cultivator::smoothLightTransition(bool turn_on) {
    light_fade_target_on_ = turn_on;
    light_fade_start_ms_ = millis();
    light_fading_ = true;
}

void Cultivator::updateLightFade(uint32_t now_ms) {
    if (!light_fading_) return;

    const uint32_t duration_ms = static_cast<uint32_t>(setts_.light_fade_sec) * 1000UL;

    if (duration_ms == 0) {
        const float mult = light_fade_target_on_ ? 1.0f : 0.0f;
        const float max_duty = static_cast<float>(PWM_MAX_DUTY);

        const uint16_t lb = static_cast<uint16_t>(max_duty * (static_cast<float>(setts_.lb_brightness) / 100.0f) * mult);
        const uint16_t ls = static_cast<uint16_t>(max_duty * (static_cast<float>(setts_.ls_brightness) / 100.0f) * mult);
        const uint16_t lu = static_cast<uint16_t>(max_duty * (static_cast<float>(setts_.lu_brightness) / 100.0f) * mult);

        analogWrite(LB_PIN, lb);
        analogWrite(LS_PIN, ls);
        analogWrite(LU_PIN, lu);
        light_fading_ = false;
        return;
    }

    const uint32_t elapsed = static_cast<uint32_t>(now_ms - light_fade_start_ms_);
    float ratio = 0.0f;

    if (elapsed >= duration_ms) {
        ratio = light_fade_target_on_ ? 1.0f : 0.0f;
        light_fading_ = false;
    } else {
        const float raw_progress = static_cast<float>(elapsed) / static_cast<float>(duration_ms);
        ratio = light_fade_target_on_ ? raw_progress : (1.0f - raw_progress);
    }

    const float max_duty = static_cast<float>(PWM_MAX_DUTY);
    const uint16_t lb = static_cast<uint16_t>(max_duty * (static_cast<float>(setts_.lb_brightness) / 100.0f) * ratio);
    const uint16_t ls = static_cast<uint16_t>(max_duty * (static_cast<float>(setts_.ls_brightness) / 100.0f) * ratio);
    const uint16_t lu = static_cast<uint16_t>(max_duty * (static_cast<float>(setts_.lu_brightness) / 100.0f) * ratio);

    analogWrite(LB_PIN, lb);
    analogWrite(LS_PIN, ls);
    analogWrite(LU_PIN, lu);
}

/* --- TELEMETRY SENDING --- */
void Cultivator::triggerTelemetry() {
    telemetry_.uptime_sec = millis() / 1000UL;
    bridgeObjRef_.sendTelemetryData(telemetry_);
}

/* --- INNER MATH & PROCESSING FUNCTIONS --- */
uint16_t Cultivator::medianFilter(const uint16_t* values, size_t count) {
    if (values == nullptr || count == 0) return 0;

    const size_t n = (count > MEDIAN_MAX_SAMPLES) ? MEDIAN_MAX_SAMPLES : count;
    uint16_t buf[MEDIAN_MAX_SAMPLES] = {0};
    std::memcpy(buf, values, n * sizeof(uint16_t));

    for (size_t i = 1; i < n; ++i) {
        const uint16_t key = buf[i];
        size_t j = i;
        while (j > 0 && buf[j - 1] > key) {
            buf[j] = buf[j - 1];
            --j;
        }
        buf[j] = key;
    }

    if (n % 2 == 1) return buf[n / 2];
    return static_cast<uint16_t>((static_cast<uint32_t>(buf[n / 2 - 1]) + static_cast<uint32_t>(buf[n / 2])) / 2U);
}
