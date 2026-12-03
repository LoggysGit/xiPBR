#pragma once

// === PINOUT === //
// Sensors
#define TEMP_SENSOR_PIN     PB0   // Temperature (1-Wire)
#define PH_SENSOR_PIN       PA1   // pH sensor (analog input, <= 3.3V)
#define TURB_SENSOR_PIN     PA2   // Turbidity sensor (analog input, <= 3.3V)
#define WL_SENSOR_PIN       PA3   // Liquid level sensor (digital input)

// I2C bus (DS3231 RTC)
#define I2C_SDA_PIN         PB7   // I2C data line (SDA)
#define I2C_SCL_PIN         PB6   // I2C clock line (SCL)

// PWM outputs
#define HEATER_MOS_PIN      PA6   // Heater MOSFET gate PWM
#define AERATOR_MOS_PIN     PA0   // Aeration MOSFET gate PWM
#define LB_PIN              PA7   // Bottom light PWM
#define LS_PIN              PB1   // Side light PWM
#define LU_PIN              PB8   // Top light PWM

// TB6612FNG driver (pumps A and B)
#define TB6612_PWMA_PIN     PA8   // Pump A speed (PWM)
#define TB6612_AIN1_PIN     PB12  // Pump A direction 1
#define TB6612_AIN2_PIN     PB13  // Pump A direction 2

#define TB6612_PWMB_PIN     PA9   // Pump B speed (PWM)
#define TB6612_BIN1_PIN     PB14  // Pump B direction 1
#define TB6612_BIN2_PIN     PB15  // Pump B direction 2

#define TB6612_STBY_PIN     PB10  // Driver enable/standby (HIGH = active)

// pH sample pump
#define PH_MOTOR_PIN        PB4   // pH pump control (digital / PWM)

// 28BYJ-48 stepper motor
#define STEPPER_IN1_PIN     PC13  // Winding 1
#define STEPPER_IN2_PIN     PC14  // Winding 2
#define STEPPER_IN3_PIN     PC15  // Winding 3
#define STEPPER_IN4_PIN     PB3   // Winding 4

// Servo motor
#define SERVO_PIN           PA10  // Servo signal (PWM)

// === CONFIGURATION === //
#define HEATER_POWER        50                            // Heater power, W
#define TEMP_INADVANCE      1                             // Temperature lead margin, C

#define BAUDRATE            115200                        // Serial baudrate
#define PWM_MAX_DUTY        255U                          // Max PWM duty value
#define MAX_ADC             4095.0f                       // Max ADC resolution

#define MIN30_INTERVAL_MS   (30UL * 60UL * 1000UL)        // 30-minute interval in ms
#define HOUR12_INTERVAL_MS  (12UL * 60UL * 60UL * 1000UL) // 12-hour interval in ms

#define MEDIAN_MAX_SAMPLES  31                            // Median filter window size

#define HARVEST_PUMP_MLS    1.6f                          // Harvest pump flow rate, ml/s
#define HARVEST_PREPUMP_S   30                            // Prepumping duration, s

#define DEFAULT_HEADER      0x10  // Default STM header
#define LOG_HEADER          0x11  // Header for logs
#define TELEMETRY_HEADER    0x12  // Header for telemetry data