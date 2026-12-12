# -*- coding: utf-8 -*-
"""真正加载并校验 rules/eco-schema.json（此前只是摆设）。"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

RULES_DIR = Path(__file__).resolve().parents[1] / "rules"
SCHEMA_PATH = RULES_DIR / "eco-schema.json"
GEN_SCHEMA_PATH = RULES_DIR / "gen-schema.json"


def _resolve_schema(path: str | Path | None) -> Path:
    """默认仍是 ECO schema；生成式调用显式传 GEN_SCHEMA_PATH。"""
    return Path(path) if path is not None else SCHEMA_PATH


def load_schema(path: str | Path | None = None) -> dict[str, Any]:
    resolved = _resolve_schema(path)
    if not resolved.is_file():
        raise FileNotFoundError(resolved)
    return json.loads(resolved.read_text(encoding="utf-8"))


def validator(path: str | Path | None = None) -> Draft202012Validator:
    return Draft202012Validator(load_schema(path))


def validate_record(record: dict[str, Any], path: str | Path | None = None) -> list[str]:
    """返回错误消息列表；空列表代表合规。"""
    errors = sorted(validator(path).iter_errors(record), key=lambda e: list(e.path))
    return [
        "%s: %s" % (".".join(str(p) for p in e.path) or "<root>", e.message)
        for e in errors
    ]
