"""Configuration loaders for LLM settings and mission YAML files."""

from __future__ import annotations

import os
from pathlib import Path

import yaml

from audit_agent.schemas import LLMConfig, MissionConfig


def load_llm_config(config_path: Path | None = None) -> LLMConfig:
    data: dict = {}
    if config_path and config_path.exists():
        with config_path.open("r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}

    if env_provider := os.getenv("AUDIT_LLM_PROVIDER"):
        data["provider"] = env_provider
    if env_reasoning := os.getenv("AUDIT_REASONING_MODEL"):
        data["reasoning_model"] = env_reasoning
    if env_vision := os.getenv("AUDIT_VISION_MODEL"):
        data["vision_model"] = env_vision

    return LLMConfig(**data)


def load_mission_config(config_path: Path) -> MissionConfig:
    with config_path.open("r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    return MissionConfig(**data)


def discover_mission_configs(missions_dir: Path) -> list[MissionConfig]:
    configs: list[MissionConfig] = []
    if not missions_dir.exists():
        return configs
    for path in sorted(missions_dir.glob("*.yaml")):
        configs.append(load_mission_config(path))
    return configs
