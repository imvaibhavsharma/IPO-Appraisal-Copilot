"""One output schema per prompt; the strict one meets OpenAI-compatible strict mode (llm_io.py)."""

from pathlib import Path

from app.schemas import llm_io

PROMPTS = Path(__file__).resolve().parents[1] / "app" / "llm" / "prompts"


def test_every_prompt_file_has_its_schema_and_every_schema_a_prompt():
    assert {p.name.split(".")[0] for p in PROMPTS.glob("*.md")} == set(llm_io.BY_PROMPT)


def test_a_schema_sent_as_strict_is_closed_and_requires_every_property():
    for prompt, (schema, mode) in llm_io.BY_PROMPT.items():
        assert mode in {"strict", "json_object"}, prompt
        if mode == "strict":
            assert llm_io.strict_problems(schema) == [], prompt
    assert llm_io.strict_problems({"type": "object", "properties": {"a": {"type": "string"}}}) == [
        "$: additionalProperties must be false", "$: every property must be required"]


def test_the_pipeline_sends_these_schemas():
    from app.pipeline.s4_extract import vision_reader
    from app.pipeline.s8_generate import narrative

    assert narrative.SCHEMA is llm_io.NARRATIVE_SECTION and vision_reader.SCHEMA is llm_io.VISION_READ_TABLE
