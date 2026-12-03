#include "bridge.h"

namespace {
    constexpr uint32_t SETTINGS_MAGIC = 0x58504252UL; // "XPBR"
    constexpr uint16_t SETTINGS_VERSION = 1U;
    constexpr int SETTINGS_EEPROM_ADDR = 0;

    struct StoredSettingsBlob {
        uint32_t magic;
        uint16_t version;
        SettingsPacket settings;
    };

    void applySettingsFromJson(const JsonVariantConst& src, SettingsPacket& dst) {
        if (src.isNull()) return;

        if (!src["target_temp"].isNull())       dst.target_temp = src["target_temp"].as<float>();
        if (!src["target_ph"].isNull())         dst.target_ph = src["target_ph"].as<float>();
        if (!src["volume_ml"].isNull())         dst.volume_ml = src["volume_ml"].as<uint16_t>();
        if (!src["solution_heat_cap"].isNull()) dst.solution_heat_cap = src["solution_heat_cap"].as<float>();
        if (!src["harvest_amount_ml"].isNull()) dst.harvest_amount_ml = src["harvest_amount_ml"].as<uint16_t>();

        if (!src["aeration_force"].isNull())    dst.aeration_force = src["aeration_force"].as<uint8_t>();
        if (!src["heater_max_force"].isNull())  dst.heater_max_force = src["heater_max_force"].as<uint8_t>();
        if (!src["lb_brightness"].isNull())     dst.lb_brightness = src["lb_brightness"].as<uint8_t>();
        if (!src["ls_brightness"].isNull())     dst.ls_brightness = src["ls_brightness"].as<uint8_t>();
        if (!src["lu_brightness"].isNull())     dst.lu_brightness = src["lu_brightness"].as<uint8_t>();

        if (!src["hours_active"].isNull())      dst.hours_active = src["hours_active"].as<uint8_t>();
        if (!src["light_fade_sec"].isNull())    dst.light_fade_sec = src["light_fade_sec"].as<uint8_t>();
        if (!src["heater_fade_sec"].isNull())   dst.heater_fade_sec = src["heater_fade_sec"].as<uint8_t>();
        if (!src["aeration_force_n"].isNull())  dst.aeration_force_n = src["aeration_force_n"].as<uint16_t>();
    }
} // namespace

DataBridge::DataBridge(SettingsPacket& setts,
                       Stream& serial_port,
                       uint32_t baudrate)
    : _pbr_setts(setts),
      _port(serial_port),
      _baudrate(baudrate),
      _rx_index(0),
      _initialized(false),
      _on_command(nullptr) {
    std::memset(_rx_buffer, 0, sizeof(_rx_buffer));
}

bool DataBridge::init() {
    if (&_port == &Serial) {
        Serial.begin(_baudrate);
    } else {
        static_cast<HardwareSerial&>(_port).begin(_baudrate);
    }

    _rx_index = 0;
    std::memset(_rx_buffer, 0, sizeof(_rx_buffer));
    _initialized = true;

    loadSettings();

    sendLog("BRIDGE", "INFO", "xiPBR initialized.");
    return true;
}

void DataBridge::tick() {
    if (!_initialized) return;
    readIncomingLines();
}

// Senders

bool DataBridge::writeJsonLine(const JsonDocument& doc) {
    if (!_initialized) return false;

    char buf[256];
    const size_t len = serializeJson(doc, buf, sizeof(buf));
    if (len == 0) return false;

    return send(reinterpret_cast<const uint8_t*>(buf), len, DEFAULT_HEADER);
}

bool DataBridge::send(const uint8_t* data, size_t len, uint8_t header) {
    if (!_initialized) return false;
    if (data == nullptr && len > 0) return false;

    if (_port.write(header) != 1) return false;

    if (len > 0) {
        const size_t written = _port.write(data, len);
        if (written != len) return false;
    }

    return _port.println() > 0;
}

bool DataBridge::sendLog(const char* script, const char* level, const char* log) {
    if (!_initialized || log == nullptr) return false;

    const char* scr = (script != nullptr && script[0] != '\0') ? script : "SYSTEM";
    const char* lvl = (level != nullptr && level[0] != '\0') ? level : "INFO";

    char formatted[384];
    const int n = std::snprintf(formatted, sizeof(formatted), "(STM) [%s | %s] %s", scr, lvl, log);
    if (n <= 0) return false;

    const size_t len = (static_cast<size_t>(n) < sizeof(formatted))
                           ? static_cast<size_t>(n)
                           : (sizeof(formatted) - 1U);

    return send(reinterpret_cast<const uint8_t*>(formatted), len, DEFAULT_HEADER);
}

bool DataBridge::sendTelemetry(const TelemetryPacket& packet) {
    if (!_initialized) return false;

    JsonDocument doc;
    doc["type"] = "telemetry";
    doc["temp"] = packet.temp;
    doc["ph"] = packet.ph;
    doc["turbidity_ntu"] = packet.turbidity_ntu;
    doc["water_level_ok"] = packet.water_level_ok;
    doc["uptime_sec"] = packet.uptime_sec;
    doc["state_code"] = packet.state_code;

    char buf[256];
    const size_t len = serializeJson(doc, buf, sizeof(buf));
    if (len == 0) return false;

    return send(reinterpret_cast<const uint8_t*>(buf), len, DEFAULT_HEADER);
}

void DataBridge::setCommandCallback(CommandCallback cb) {
    _on_command = std::move(cb);
}

// Recievers

void DataBridge::readIncomingLines() {
    while (_port.available() > 0) {
        const int raw = _port.read();
        if (raw < 0) break;

        const char ch = static_cast<char>(raw);

        if (ch == '\r') {
            continue;
        }

        if (ch == '\n') {
            _rx_buffer[_rx_index] = '\0';
            if (_rx_index > 0) {
                handleLine(_rx_buffer);
            }
            _rx_index = 0;
            continue;
        }

        if (_rx_index < (RX_BUFFER_SIZE - 1)) {
            _rx_buffer[_rx_index++] = ch;
        } else {
            _rx_index = 0;
            std::memset(_rx_buffer, 0, sizeof(_rx_buffer));
        }
    }
}

void DataBridge::handleLine(const char* line) {
    // STM can recieve ONLY settings JSON
    if (line == nullptr || line[0] == '\0') return;

    const char* json_start = std::strchr(line, '{');
    if (json_start == nullptr) return;

    JsonDocument doc;
    const DeserializationError err = deserializeJson(doc, json_start);
    if (err) {
        sendLog("BRIDGE", "WARN", "Invalid JSON line received");
        return;
    }

    const char* msg_type = doc["type"] | "";
    if (std::strcmp(msg_type, "settings") == 0) {
        JsonVariantConst payload = doc["payload"].is<JsonObjectConst>()
                                   ? doc["payload"].as<JsonVariantConst>()
                                   : doc.as<JsonVariantConst>();
        applySettingsFromJson(payload, _pbr_setts);
        sendLog("BRIDGE", "INFO", "Settings received.");

        if (saveSettings()) {
            sendLog("BRIDGE", "INFO", "Settings saved to EEPROM.");
        } else {
            sendLog("BRIDGE", "ERROR", "Failed to save settings to EEPROM.");
        }
    }

    if (_on_command) _on_command(doc);
}

// Settings storage

bool DataBridge::saveSettings() {
    if (!_initialized) return false;
    return writeSettingsStorage(_pbr_setts);
}

bool DataBridge::loadSettings() {
    if (!_initialized) return false;

    SettingsPacket loaded{};
    if (!readSettingsStorage(loaded)) return false;

    _pbr_setts = loaded;
    return true;
}

bool DataBridge::writeSettingsStorage(const SettingsPacket& data) {
    StoredSettingsBlob blob{};
    blob.magic = SETTINGS_MAGIC;
    blob.version = SETTINGS_VERSION;
    blob.settings = data;

    EEPROM.put(SETTINGS_EEPROM_ADDR, blob);
    return true;
}

bool DataBridge::readSettingsStorage(SettingsPacket& out_data) {
    StoredSettingsBlob blob{};
    EEPROM.get(SETTINGS_EEPROM_ADDR, blob);

    if (blob.magic != SETTINGS_MAGIC || blob.version != SETTINGS_VERSION) {
        return false;
    }

    out_data = blob.settings;
    return true;
}
