/*
 * ESP32 BLE Telemetry Sketch for CDTP Robot Evaluator
 * 
 * Sends JSON telemetry {"tilt": float, "charging": bool} over BLE
 * at 1 Hz using notifications.
 *
 * The Android Chrome app connects via Web Bluetooth using these UUIDs.
 * 
 * Wiring:
 *   - Connect your IMU (e.g. MPU6050) for tilt angle
 *   - Connect a digital pin to detect charging state
 *   - Or replace with your actual sensor code
 *
 * Board: ESP32 Dev Module
 * Partition: Default 4MB with SPIFFS
 */

#include <BLEDevice.h>
#include <BLEServer.h>
#include <BLEUtils.h>
#include <BLE2902.h>

// ── These UUIDs must match the frontend constants ──
#define SERVICE_UUID        "4fafc201-1fb5-459e-8fcc-c5c9c331914b"
#define CHARACTERISTIC_UUID "beb5483e-36e1-4688-b7f5-ea07361b26a8"

BLEServer* pServer = NULL;
BLECharacteristic* pCharacteristic = NULL;
bool deviceConnected = false;
bool oldDeviceConnected = false;

// ── Replace these with your actual sensor readings ──
float readTiltAngle() {
  // TODO: Replace with real IMU reading (MPU6050, BNO055, etc.)
  // Example: return degrees from vertical
  return random(-50, 50) / 10.0;  // Dummy: -5.0 to +5.0 degrees
}

bool readChargingStatus() {
  // TODO: Replace with real charging detection
  // Example: digitalRead(CHARGING_PIN)
  return false;  // Dummy: not charging
}

// ── BLE Callbacks ──
class MyServerCallbacks : public BLEServerCallbacks {
  void onConnect(BLEServer* pServer) {
    deviceConnected = true;
    Serial.println("📱 Phone connected via BLE");
  }

  void onDisconnect(BLEServer* pServer) {
    deviceConnected = false;
    Serial.println("📱 Phone disconnected");
  }
};

void setup() {
  Serial.begin(115200);
  Serial.println("CDTP Robot - BLE Telemetry Starting...");

  // Initialize BLE
  BLEDevice::init("CDTP_Robot");
  pServer = BLEDevice::createServer();
  pServer->setCallbacks(new MyServerCallbacks());

  // Create BLE Service
  BLEService* pService = pServer->createService(SERVICE_UUID);

  // Create BLE Characteristic with NOTIFY property
  pCharacteristic = pService->createCharacteristic(
    CHARACTERISTIC_UUID,
    BLECharacteristic::PROPERTY_READ |
    BLECharacteristic::PROPERTY_NOTIFY
  );

  // Add the BLE2902 descriptor (required for notifications)
  pCharacteristic->addDescriptor(new BLE2902());

  // Start service and advertising
  pService->start();

  BLEAdvertising* pAdvertising = BLEDevice::getAdvertising();
  pAdvertising->addServiceUUID(SERVICE_UUID);
  pAdvertising->setScanResponse(true);
  pAdvertising->setMinPreferred(0x06);
  pAdvertising->setMinPreferred(0x12);
  BLEDevice::startAdvertising();

  Serial.println("✅ BLE advertising as 'CDTP_Robot'");
  Serial.println("   Waiting for phone connection...");
}

void loop() {
  // Send telemetry at 1 Hz when connected
  if (deviceConnected) {
    float tilt = readTiltAngle();
    bool charging = readChargingStatus();

    // Build JSON string
    String json = "{\"tilt\":";
    json += String(tilt, 1);
    json += ",\"charging\":";
    json += charging ? "true" : "false";
    json += "}";

    // Send as BLE notification
    pCharacteristic->setValue(json.c_str());
    pCharacteristic->notify();

    Serial.println("TX: " + json);
  }

  // Handle reconnection: restart advertising when phone disconnects
  if (!deviceConnected && oldDeviceConnected) {
    delay(500);
    pServer->startAdvertising();
    Serial.println("🔄 Restarted advertising");
  }
  oldDeviceConnected = deviceConnected;

  delay(1000);  // 1 Hz
}
