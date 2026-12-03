#include "cultivator.h"

namespace {
    constexpr uint8_t DS3231_ADDR = 0x68U;
    constexpr uint8_t DS3231_REG_HOURS = 0x02U;

    uint8_t bcdToDec(uint8_t val) {
        return static_cast<uint8_t>(((val >> 4) * 10U) + (val & 0x0FU));
    }
} // namespace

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
    analogReadResolution(12);

    /* Set pins */
    pinMode(TEMP_SENSOR_PIN, INPUT_PULLUP);
    pinMode(PH_SENSOR_PIN, INPUT);
    pinMode(WL_SENSOR_PIN, INPUT);
    pinMode(TURB_SENSOR_PIN, INPUT_ANALOG);

    pinMode(HEATER_MOS_PIN, OUTPUT);
    pinMode(AERATOR_MOS_PIN, OUTPUT);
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

    digitalWrite(HEATER_MOS_PIN, LOW);
    analogWrite(HEATER_MOS_PIN, 0);
    digitalWrite(AERATOR_MOS_PIN, LOW);
    analogWrite(AERATOR_MOS_PIN, 0);
    digitalWrite(PH_MOTOR_PIN, LOW);

    digitalWrite(TB6612_STBY_PIN, LOW);
    digitalWrite(TB6612_AIN1_PIN, LOW);
    digitalWrite(TB6612_AIN2_PIN, LOW);
    digitalWrite(TB6612_BIN1_PIN, LOW);
    digitalWrite(TB6612_BIN2_PIN, LOW);
    analogWrite(TB6612_PWMA_PIN, 0);
    analogWrite(TB6612_PWMB_PIN, 0);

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
    last_rtc_ms_ = now_ms;
    initialized_ = true;

    /* Init I2C & sensors */
    Wire.setSDA(I2C_SDA_PIN);
    Wire.setSCL(I2C_SCL_PIN);
    Wire.begin();

    tempSensor_.begin();
    tempSensor_.setResolution(12);

    uint8_t hour = 0;
    if (readRtcHour(hour)) {
        const uint8_t mode = (hour < setts_.hours_active) ? 1U : 0U;
        current_daynight_mode_ = mode;
        applyDayNightMode(mode);
    } else {
        setBubblingLevel(setts_.aeration_force);
    }

    return true;
}

void Cultivator::tick() {
    if (!initialized_) return;

    const uint32_t now_ms = millis();

    // Update PWM transitions
    updateLightFade(now_ms);
    updateHeaterCurve(now_ms);
    updateHarvest(now_ms);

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

    // Read time (for daycycle)
    if (static_cast<uint32_t>(now_ms - last_rtc_ms_) >= 1000UL) {
        last_rtc_ms_ = now_ms;
        updateDayNightCycle(now_ms);
    }
}

/* --- Daycycle functions --- */
bool Cultivator::readRtcHour(uint8_t& out_hour) {
    Wire.beginTransmission(DS3231_ADDR);
    Wire.write(DS3231_REG_HOURS);
    if (Wire.endTransmission(false) != 0) {
        return false;
    }

    if (Wire.requestFrom(DS3231_ADDR, static_cast<uint8_t>(1U)) != 1U || Wire.available() < 1) {
        return false;
    }

    uint8_t raw = static_cast<uint8_t>(Wire.read());
    if (raw & 0x40U) {
        // 12-hour format
        const bool is_pm = (raw & 0x20U) != 0;
        uint8_t hr12 = bcdToDec(static_cast<uint8_t>(raw & 0x1FU));
        if (hr12 == 12U) hr12 = 0U;
        out_hour = static_cast<uint8_t>(hr12 + (is_pm ? 12U : 0U));
    } else {
        // 24-hour format
        out_hour = bcdToDec(static_cast<uint8_t>(raw & 0x3FU));
    }

    return out_hour < 24U;
}

void Cultivator::updateDayNightCycle(uint32_t now_ms) {
    (void)now_ms;

    uint8_t hour = 0;
    if (!readRtcHour(hour)) return;

    const uint8_t target_mode = (hour < setts_.hours_active) ? 1U : 0U;
    if (target_mode != current_daynight_mode_) {
        current_daynight_mode_ = target_mode;
        applyDayNightMode(target_mode);
    }
}

void Cultivator::applyDayNightMode(uint8_t mode) {
    if (mode == 1U) {
        smoothLightTransition(true);
        const uint8_t day_aeration = (setts_.aeration_force > 100U) ? 100U : setts_.aeration_force;
        setBubblingLevel(day_aeration);
    } else {
        smoothLightTransition(false);
        const uint8_t night_aeration = (setts_.aeration_force_n > 100U)
                                           ? 100U
                                           : static_cast<uint8_t>(setts_.aeration_force_n);
        setBubblingLevel(night_aeration);
    }
}

/* --- Harvesting --- */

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

/* --- Timers --- */

void Cultivator::runThirtyMinuteTasks(uint32_t now_ms) {
    // Process water level first
    const bool water_ok = readWaterLevel();
    telemetry_.water_level_ok = water_ok;

    // Control temperature
    const float temp_c = readTemperatureC();
    telemetry_.temp = temp_c;

    if (!water_ok) {
        stopHeater();
    }
    else {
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

/* --- Sensors --- */
float Cultivator::readRawTurbidity() {
    if (!initialized_) return 0.0f;

    const bool keep_driver_awake = harvest_running_;
    const uint32_t forward_ms = static_cast<uint32_t>(
        (static_cast<float>(HARVEST_PREPUMP_S) * 0.5f) * 1000.0f
    );
    const uint32_t reverse_ms = static_cast<uint32_t>(
        static_cast<float>(HARVEST_PREPUMP_S) * 1000.0f
    );

    auto stopPumpA = [keep_driver_awake]() {
        digitalWrite(TB6612_AIN1_PIN, LOW);
        digitalWrite(TB6612_AIN2_PIN, LOW);
        analogWrite(TB6612_PWMA_PIN, 0);
        if (!keep_driver_awake) {
            digitalWrite(TB6612_STBY_PIN, LOW);
        }
    };

    // Prime liquid up
    if (forward_ms > 0U) {
        digitalWrite(TB6612_STBY_PIN, HIGH);
        digitalWrite(TB6612_AIN1_PIN, HIGH);
        digitalWrite(TB6612_AIN2_PIN, LOW);
        analogWrite(TB6612_PWMA_PIN, PWM_MAX_DUTY);

        const uint32_t start_fwd = millis();
        while (static_cast<uint32_t>(millis() - start_fwd) < forward_ms) { }
    }

    // Get samples
    uint16_t samples[MEDIAN_MAX_SAMPLES] = {0};
    size_t valid_count = 0;

    for (size_t i = 0; i < MEDIAN_MAX_SAMPLES; ++i) {
        const int raw_adc = analogRead(TURB_SENSOR_PIN);
        if (raw_adc >= 0 && raw_adc <= 4095) {
            samples[valid_count++] = static_cast<uint16_t>(raw_adc);
        }
    }

    // Return liquid
    if (reverse_ms > 0U) {
        digitalWrite(TB6612_STBY_PIN, HIGH);
        digitalWrite(TB6612_AIN1_PIN, LOW);
        digitalWrite(TB6612_AIN2_PIN, HIGH);
        analogWrite(TB6612_PWMA_PIN, PWM_MAX_DUTY);

        const uint32_t start_rev = millis();
        while (static_cast<uint32_t>(millis() - start_rev) < reverse_ms) { }
    }
    stopPumpA();

    if (valid_count == 0) return 0.0f;

    const uint16_t filtered_adc = medianFilter(samples, valid_count);

    // Convert 12-bit ADC
    constexpr float kPinVref = 3.3f;
    constexpr float kDividerGain = 1.5f;

    const float voltage = (static_cast<float>(filtered_adc) / MAX_ADC) * kPinVref * kDividerGain;

    // Approximate turbidity curve
    float ntu = -1120.4f * voltage * voltage + 5742.3f * voltage - 4352.9f;
    if (ntu < 0.0f) ntu = 0.0f;
    if (ntu > 3000.0f) ntu = 3000.0f;

    return ntu;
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

        // Remove errors/corrupted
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
    if (!initialized_) return false;

    uint8_t high_count = 0;
    constexpr uint8_t kSamples = 7;

    for (uint8_t i = 0; i < kSamples; ++i) {
        if (digitalRead(WL_SENSOR_PIN) == HIGH) {
            ++high_count;
        }
    }

    return high_count > (kSamples / 2U);
}

/* --- Heater --- */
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

/* --- Bubbling --- */
void Cultivator::setBubblingLevel(uint8_t level_percent) {
    if (!initialized_) return;

    const uint8_t clamped_pct = (level_percent > 100U) ? 100U : level_percent;

    uint16_t duty = 0;
    if (clamped_pct > 0U && PWM_MAX_DUTY > 0U) {
        const uint32_t scaled = (static_cast<uint32_t>(PWM_MAX_DUTY) * clamped_pct) / 100U;
        duty = (scaled > PWM_MAX_DUTY) ? static_cast<uint16_t>(PWM_MAX_DUTY) : static_cast<uint16_t>(scaled);
    }

    analogWrite(AERATOR_MOS_PIN, duty);
}

/* --- Light --- */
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

/* --- pH --- */
void Cultivator::doseAcid(float volume_ml){
    // TODO
}
void Cultivator::doseBase(float volume_ml){
    // TODO
}

/* --- Telemetry transmit --- */
void Cultivator::triggerTelemetry() {
    telemetry_.uptime_sec = millis() / 1000UL;
    bridgeObjRef_.sendTelemetry(telemetry_);
}

/* --- Math & Processing --- */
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

uint16_t calculateRequiredABDose(){
    // TODO
    return 0;
}
