"""
The JSON every LLM answer must follow, one schema per prompt (design §10). The adapter validates each answer against
its schema, retries once, then refuses it (llm/adapter.py); nothing is repaired or guessed.

- narrative_section: sentences with the RHP pages they rest on; numbers only as {{placeholder}} IDs (the narrative
  guard checks them, s8_generate/narrative_guard.py). Sent as a strict json_schema: every object closed
  (additionalProperties false) and every property required, as OpenAI-compatible strict mode demands.
- vision_read_table: tables transcribed from a page image as printed, never computed. Sent as json_object (vision
  models do not all take a strict schema), so the adapter's validation is the check.
- The request cache key includes the schema (llm/adapter.request_key), so changing one invalidates its cached and
  recorded answers on purpose.

Inputs:   none
Outputs:  NARRATIVE_SECTION, VISION_READ_TABLE, BY_PROMPT (prompt ID -> (schema, mode)), strict_problems()
Tests:    tests/test_llm_io.py: one schema per prompt file; the strict one meets strict mode's rules
Design:   docs/design.md §10.2–10.3
Status:   done (see docs/file-ownership.md)
"""

from typing import Any

NARRATIVE_SECTION: dict[str, Any] = {
    "type": "object", "additionalProperties": False, "required": ["sentences"], "properties": {
        "sentences": {"type": "array", "maxItems": 8, "items": {
            "type": "object", "additionalProperties": False, "required": ["text", "pages"],
            "properties": {"text": {"type": "string"}, "pages": {"type": "array", "items": {"type": "integer"}}}}}}}

VISION_READ_TABLE: dict[str, Any] = {
    "type": "object", "required": ["tables"], "properties": {
        "tables": {"type": "array", "maxItems": 6, "items": {
            "type": "object", "required": ["columns", "rows"], "properties": {
                "title": {"type": "string"}, "unit_note": {"type": "string"},
                "columns": {"type": "array", "items": {"type": "array", "items": {"type": "string"}}},
                "rows": {"type": "array", "items": {
                    "type": "object", "required": ["label", "cells"], "properties": {
                        "label": {"type": "string"},
                        "cells": {"type": "array", "items": {"type": "string"}}}}}}}}}}

BY_PROMPT: dict[str, tuple[dict[str, Any], str]] = {
    "narrative_section": (NARRATIVE_SECTION, "strict"),
    "vision_read_table": (VISION_READ_TABLE, "json_object"),
}


def strict_problems(schema: dict[str, Any], path: str = "$") -> list[str]:
    """Where a schema breaks strict mode: an object left open, or a property not required."""
    out: list[str] = []
    if schema.get("type") == "object":
        props = schema.get("properties", {})
        if schema.get("additionalProperties") is not False:
            out.append(f"{path}: additionalProperties must be false")
        if set(schema.get("required", [])) != set(props):
            out.append(f"{path}: every property must be required")
        for name, sub in props.items():
            out += strict_problems(sub, f"{path}.{name}")
    if schema.get("type") == "array" and "items" in schema:
        out += strict_problems(schema["items"], f"{path}[]")
    return out
