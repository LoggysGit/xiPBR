#include <Arduino.h>

#include "config.h"
#include "packets.h"
#include "bridge.h"
#include "cultivator.h"

TelemetryPacket actualTelemetry;
SettingsPacket pbrSettings;

DataBridge dataBridge(pbrSettings);
Cultivator cultivator(actualTelemetry, pbrSettings, dataBridge);

void setup() {
  dataBridge.init();
  if (!cultivator.init()) dataBridge.sendLog("MAIN", "ERROR", "Cultivator core cannot start.");
}

void loop() {
  cultivator.tick();
  dataBridge.tick();
}
