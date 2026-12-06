from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    DATABASE_URL: str = "postgresql+asyncpg://d5_user:d5_password@postgres:5432/d5_energy_db"
    MQTT_BROKER_HOST: str = "mosquitto"
    MQTT_BROKER_PORT: int = 1883
    MQTT_TOPIC: str = "kbeacon/publish/#"

    HARDWARE_MODE: str = "synthetic"
    SERIAL_PORT: str = "/dev/ttyACM0"
    SERIAL_BAUD: int = 115200

    # Identity & Versioning Contract
    SCHEMA_VERSION: str = "1.0.0"
    DEMO_ID: str = "D5"
    ASSET_ID: str = "station_5_microgrid"
    TARGET_CONTROLLER: str = "esp32s3_station5_ctrl"
    MODEL_VERSION: str = "d5_ridge_v1.2.0"
    FEATURE_VERSION: str = "d5_feat_v1.0.0"
    POLICY_VERSION: str = "d5_policy_v1.1.0"

    # D5 Timing & Safety Envelope
    SAMPLE_RATE_HZ: float = 5.0
    DECISION_CADENCE_HZ: float = 1.0
    STALE_TIMEOUT_SEC: float = 2.0
    COMMAND_TTL_SEC: float = 0.9
    DEFAULT_BUDGET_WATTS: float = 8.0
    MIN_BUDGET_WATTS: float = 2.0
    MAX_BUDGET_WATTS: float = 15.0
    SAFETY_MARGIN_WATTS: float = 0.38

    # Commissioning Allowlist: Dynamic BLE MAC -> Stable Application Sensor ID
    ALLOWED_SENSOR_MACS: str = (
        "AA:BB:CC:DD:EE:01=node_5_ch1_essential,"
        "AA:BB:CC:DD:EE:02=node_5_ch2_flexible,"
        "AA:BB:CC:DD:EE:03=node_5_ch3_aux"
    )

    def mac_to_sensor_map(self) -> dict[str, str]:
        mapping: dict[str, str] = {}
        for pair in self.ALLOWED_SENSOR_MACS.split(","):
            if "=" in pair:
                mac, sensor_id = pair.strip().split("=", 1)
                mapping[mac.upper()] = sensor_id.strip()
        return mapping


settings = Settings()