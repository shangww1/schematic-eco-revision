# -*- coding: utf-8 -*-
"""真正加载并校验 rules/eco-schema.json（此前只是摆设）。"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

SCHEMA_PATH = Path(__file__).resolve().parents[1] / "rules" / "eco-schema.json"


def load_schema() -> dict[str, Any]:
    if not SCHEMA_PATH.is_file():
        raise FileNotFoundError(SCHEMA_PATH)
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def validator() -> Draft202012Validator:
    return Draft202012Validator(load_schema())


def validate_record(record: dict[str, Any]) -> list[str]:
    """返回错误消息列表；空列表代表合规。"""
    errors = sorted(validator().iter_errors(record), key=lambda e: list(e.path))
    return [
        "%s: %s" % (".".join(str(p) for p in e.path) or "<root>", e.message)
        for e in errors
    ]
