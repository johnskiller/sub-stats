"""
Configuration system.

Loads and validates configuration from YAML file + CLI args + defaults.
Priority: CLI > YAML > defaults.
"""

from __future__ import annotations

import dataclasses
import os
import sys
from typing import Any, Optional

import yaml


# Defaults ###############################################################

MQTT_DEFAULTS = {
    "host": "localhost",
    "port": 1883,
    "topic": "test/latency",
    "qos": 1,
    "client_id_prefix": "cm-",
    "clean_session": True,
    "connect_timeout": 10.0,
}

TEST_DEFAULTS = {
    "message_count": 1000,
    "message_size": 128,
    "publish_interval": 0.01,
    "warmup_count": 10,
    "test_timeout": 120.0,
}

OUTPUT_DEFAULTS = {
    "mode": "term",
    "csv_path": "results/latencies.csv",
    "json_path": "results/report.json",
    "md_path": "results/report.md",
    "verbose": False,
}

EVENT_WINDOW_DEFAULTS = {
    "enabled": False,
    "before_duration": 30.0,
    "during_duration": 30.0,
    "after_duration": 30.0,
    "uncertainty_buffer_ms": 100.0,
    "event_trigger_time": None,
}

COMPARISON_DEFAULTS = {
    "noise_threshold_ms": 0.0,
}


# Dataclasses ############################################################

@dataclasses.dataclass
class MqttConfig:
    host: str = MQTT_DEFAULTS["host"]
    port: int = MQTT_DEFAULTS["port"]
    topic: str = MQTT_DEFAULTS["topic"]
    qos: int = MQTT_DEFAULTS["qos"]
    client_id_prefix: str = MQTT_DEFAULTS["client_id_prefix"]
    clean_session: bool = MQTT_DEFAULTS["clean_session"]
    username: Optional[str] = None
    password: Optional[str] = None
    connect_timeout: float = MQTT_DEFAULTS["connect_timeout"]


@dataclasses.dataclass
class TestConfig:
    message_count: int = TEST_DEFAULTS["message_count"]
    message_size: int = TEST_DEFAULTS["message_size"]
    publish_interval: float = TEST_DEFAULTS["publish_interval"]
    warmup_count: int = TEST_DEFAULTS["warmup_count"]
    test_timeout: float = TEST_DEFAULTS["test_timeout"]


@dataclasses.dataclass
class OutputConfig:
    mode: str = OUTPUT_DEFAULTS["mode"]
    csv_path: str = OUTPUT_DEFAULTS["csv_path"]
    json_path: str = OUTPUT_DEFAULTS["json_path"]
    md_path: str = OUTPUT_DEFAULTS["md_path"]
    verbose: bool = OUTPUT_DEFAULTS["verbose"]


@dataclasses.dataclass
class EventWindowConfig:
    enabled: bool = EVENT_WINDOW_DEFAULTS["enabled"]
    before_duration: float = EVENT_WINDOW_DEFAULTS["before_duration"]
    during_duration: float = EVENT_WINDOW_DEFAULTS["during_duration"]
    after_duration: float = EVENT_WINDOW_DEFAULTS["after_duration"]
    uncertainty_buffer_ms: float = EVENT_WINDOW_DEFAULTS["uncertainty_buffer_ms"]
    event_trigger_time: Optional[float] = None


@dataclasses.dataclass
class ComparisonConfig:
    enabled: bool = False
    baseline_path: str = ""
    experiment_path: str = ""
    noise_threshold_ms: float = COMPARISON_DEFAULTS["noise_threshold_ms"]


@dataclasses.dataclass
class Config:
    mqtt: MqttConfig = dataclasses.field(default_factory=MqttConfig)
    test: TestConfig = dataclasses.field(default_factory=TestConfig)
    output: OutputConfig = dataclasses.field(default_factory=OutputConfig)
    event_window: EventWindowConfig = dataclasses.field(default_factory=EventWindowConfig)
    comparison: ComparisonConfig = dataclasses.field(default_factory=ComparisonConfig)
    mode: str = "subscriber"  # subscriber | compare


# Validation #############################################################

def validate(cfg: Config) -> None:
    errors: list[str] = []

    if not (1 <= cfg.mqtt.port <= 65535):
        errors.append(f"mqtt.port must be 1-65535, got {cfg.mqtt.port}")
    if cfg.mqtt.qos not in (0, 1, 2):
        errors.append(f"mqtt.qos must be 0/1/2, got {cfg.mqtt.qos}")
    if cfg.test.message_size < 28:
        errors.append(f"test.message_size must be >= 28, got {cfg.test.message_size}")
    if cfg.test.message_size > 262144:
        errors.append(f"test.message_size must be <= 262144, got {cfg.test.message_size}")
    if cfg.test.warmup_count > cfg.test.message_count / 2:
        cfg.test.warmup_count = max(0, cfg.test.message_count // 4)
    if cfg.test.test_timeout <= 0:
        errors.append("test.test_timeout must be > 0")
    if cfg.output.mode not in ("term", "csv", "json", "md"):
        errors.append(f"output.mode must be term/csv/json/md, got {cfg.output.mode}")

    if errors:
        print("Configuration errors:", file=sys.stderr)
        for e in errors:
            print(f"  - {e}", file=sys.stderr)
        sys.exit(3)


# Loader #################################################################

def _merge(base: dict, override: dict) -> dict:
    """Deep merge override into base."""
    result = dict(base)
    for k, v in override.items():
        if k in result and isinstance(result[k], dict) and isinstance(v, dict):
            result[k] = _merge(result[k], v)
        else:
            result[k] = v
    return result


def load(path: Optional[str] = None, cli_args: Optional[dict] = None) -> Config:
    """Load config from YAML + CLI overrides."""

    # Start with defaults
    raw: dict[str, Any] = {
        "mqtt": dict(MQTT_DEFAULTS),
        "test": dict(TEST_DEFAULTS),
        "output": dict(OUTPUT_DEFAULTS),
        "event_window": dict(EVENT_WINDOW_DEFAULTS),
    }

    # Override with YAML
    if path and os.path.exists(path):
        with open(path) as f:
            yaml_data = yaml.safe_load(f)
        if yaml_data:
            raw = _merge(raw, yaml_data)

    # Override with CLI
    if cli_args:
        cli_flat = {k: v for k, v in cli_args.items() if v is not None}
        # Map CLI -> config sections
        mapping = {
            "broker": ("mqtt", "host"),
            "port": ("mqtt", "port"),
            "topic": ("mqtt", "topic"),
            "qos": ("mqtt", "qos"),
            "count": ("test", "message_count"),
            "size": ("test", "message_size"),
            "interval": ("test", "publish_interval"),
            "warmup": ("test", "warmup_count"),
            "timeout": ("test", "test_timeout"),
            "output": ("output", "mode"),
            "verbose": ("output", "verbose"),
            "event_time": ("event_window", "event_trigger_time"),
        }
        for cli_key, (section, field) in mapping.items():
            if cli_key in cli_flat:
                raw[section][field] = cli_flat[cli_key]

    cfg = Config(
        mqtt=MqttConfig(**raw["mqtt"]),
        test=TestConfig(**raw["test"]),
        output=OutputConfig(**raw["output"]),
        event_window=EventWindowConfig(**raw["event_window"]),
    )

    # Detect mode and auto-enable event window
    if cli_args and cli_args.get("compare"):
        cfg.mode = "compare"
        cfg.comparison.enabled = True
        paths = cli_args["compare"]
        if isinstance(paths, (list, tuple)) and len(paths) >= 2:
            cfg.comparison.baseline_path = paths[0]
            cfg.comparison.experiment_path = paths[1]
        if cli_args.get("noise_threshold"):
            cfg.comparison.noise_threshold_ms = cli_args["noise_threshold"]

    # Auto-enable event window if event_trigger_time is set
    if cfg.event_window.event_trigger_time is not None:
        cfg.event_window.enabled = True

    validate(cfg)
    return cfg