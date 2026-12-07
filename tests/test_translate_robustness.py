"""Regression tests for translator robustness and glossary selection."""

from __future__ import annotations

import argparse
import json

import pytest

import translate_novel as tn
from epub_builder import ChapterData


class _FakeResponse:
    def __init__(self, payload: dict, status_code: int = 200) -> None:
        self._payload = payload
        self.status_code = status_code
        self.text = json.dumps(payload)
        self.headers: dict[str, str] = {}

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self) -> dict:
        return self._payload


class _FakeSession:
    """Minimal `requests.Session` stub that replays canned responses."""

    def __init__(self, responses: list[_FakeResponse]) -> None:
        self._responses = responses
        self.calls = 0
        self.keys_seen: list[str | None] = []

    def post(self, *args, **kwargs) -> _FakeResponse:
        headers = kwargs.get("headers") or {}
        self.keys_seen.append(headers.get("x-goog-api-key"))
        index = min(self.calls, len(self._responses) - 1)
        self.calls += 1
        return self._responses[index]


def _candidate(text: str | None, finish: str = "STOP", thought: bool = False) -> dict:
    part: dict = {}
    if text is not None:
        part["text"] = text
    if thought:
        part["thought"] = True
    return {"finishReason": finish, "content": {"parts": [part]}}


def _valid_payload(count: int = 2) -> dict:
    return {
        "translated_title": "Título",
        "translated_blocks": [f"bloque {i}" for i in range(count)],
        "chapter_summary": "Resumen.",
        "new_entities": [],
    }


def test_truncated_max_tokens_raises_finish_error_without_retrying():
    truncated = '{"translated_title": "T", "translated_blocks": ["a"'
    session = _FakeSession(
        [_FakeResponse({"candidates": [_candidate(truncated, finish="MAX_TOKENS")]})]
    )

    with pytest.raises(tn.GeminiFinishError) as excinfo:
        tn.call_gemini_translate(session, "key", "model", "prompt", expected_count=2, retries=4)

    assert excinfo.value.finish_reason == "MAX_TOKENS"
    assert session.calls == 1


def test_complete_max_tokens_payload_is_accepted():
    payload = _valid_payload(1)
    session = _FakeSession(
        [
            _FakeResponse(
                {"candidates": [_candidate(json.dumps(payload), finish="MAX_TOKENS")]}
            )
        ]
    )

    result = tn.call_gemini_translate(session, "key", "model", "prompt", expected_count=1)

    assert result["translated_blocks"] == payload["translated_blocks"]


def test_thought_parts_are_ignored_when_parsing_json():
    payload = _valid_payload(2)
    session = _FakeSession(
        [
            _FakeResponse(
                {
                    "candidates": [
                        {
                            "finishReason": "STOP",
                            "content": {
                                "parts": [
                                    {"text": "razonamiento interno", "thought": True},
                                    {"text": json.dumps(payload)},
                                ]
                            },
                        }
                    ]
                }
            )
        ]
    )

    result = tn.call_gemini_translate(session, "key", "model", "prompt", expected_count=2)

    assert result["translated_blocks"] == payload["translated_blocks"]


def test_prompt_feedback_block_reason_becomes_safety_error():
    session = _FakeSession(
        [_FakeResponse({"promptFeedback": {"blockReason": "SAFETY"}, "candidates": []})]
    )

    with pytest.raises(tn.GeminiFinishError) as excinfo:
        tn.call_gemini_translate(session, "key", "model", "prompt", expected_count=1)

    assert excinfo.value.finish_reason == "SAFETY"


def test_translate_in_chunks_shrinks_until_chunks_fit(monkeypatch):
    calls: list[int] = []

    def fake_call(
        *,
        session,
        api_key,
        model,
        prompt_text,
        expected_count,
        source_texts=None,
        temperature=0.2,
        retries=4,
    ):
        calls.append(expected_count)
        if expected_count > 1:
            raise tn.GeminiFinishError("MAX_TOKENS", "demasiado largo")
        return {
            "translated_title": "Título",
            "translated_blocks": [f"es:{source_texts[0]}"],
            "chapter_summary": "",
            "new_entities": [],
        }

    monkeypatch.setattr(tn, "call_gemini_translate", fake_call)
    monkeypatch.setattr(tn.time, "sleep", lambda *_: None)

    result = tn._translate_in_chunks(
        source_title="Título",
        block_items=[("p", f"b{i}") for i in range(5)],
        glossary_section="glosario",
        context_section="contexto",
        session=None,
        api_key="key",
        model="model",
        chunk_size=4,
    )

    assert result["translated_blocks"] == [f"es:b{i}" for i in range(5)]
    assert calls[0] == 4
    assert 1 in calls


def test_run_continues_after_a_chapter_failure(tmp_path, monkeypatch):
    glossary = tmp_path / "glossary.json"
    glossary.write_text("{}", encoding="utf-8")
    en_cache = tmp_path / "en"
    en_cache.mkdir()
    out_dir = tmp_path / "out"

    def fake_load_source(chapter_num, en_cache_dir, session):
        return ChapterData(
            number=chapter_num,
            title=f"Chapter {chapter_num}",
            blocks=[("p", "hello")],
        )

    def fake_translate(source, glossary, context_state, session, api_key, model, es_cache_dir, force=False):
        if source.number == 1:
            raise RuntimeError("fallo simulado")
        return ChapterData(
            number=source.number,
            title=f"Capítulo {source.number}",
            blocks=[("p", "hola")],
        )

    monkeypatch.setattr(tn, "load_source_chapter", fake_load_source)
    monkeypatch.setattr(tn, "translate_chapter", fake_translate)

    args = argparse.Namespace(
        start=1,
        end=2,
        title="Prueba",
        model="model",
        api_key="key",
        glossary=glossary,
        en_cache=en_cache,
        output_dir=out_dir,
        delay=0,
        include_vol0=False,
        only_vol0=False,
        no_cover=True,
        no_epub=True,
        force=False,
    )

    exit_code = tn.run(args)

    assert exit_code == 1
    txt_dir = out_dir / "Prueba" / "txt"
    assert not (txt_dir / "Capitulo_0001.txt").exists()
    assert (txt_dir / "Capitulo_0002.txt").exists()


def test_glossary_section_selects_always_include_and_matching_terms():
    glossary = {
        "terminology": {
            "Nightmare Spell": {"es": "Hechizo de Pesadilla", "always_include": True},
            "Flaw": {"es": "Defecto"},
            "Aspect": {"es": "Aspecto"},
        },
        "characters": {
            "Sunny": {"es": "Sunny", "gender": "masculino", "keep_name": True},
            "Nephis": {"es": "Nephis", "gender": "femenino", "keep_name": True},
        },
    }

    section = tn.build_glossary_prompt_section(glossary, {}, "sunny discovered a flaw")

    assert "Hechizo de Pesadilla" in section
    assert "Defecto" in section
    assert "Sunny" in section
    assert "Nephis" not in section
    assert "Aspecto" not in section


def test_load_api_keys_supports_numbered_and_list_variants(tmp_path, monkeypatch):
    for name in list(__import__("os").environ):
        if name.startswith("GEMINI_API_KEY"):
            monkeypatch.delenv(name, raising=False)

    env_file = tmp_path / ".env"
    env_file.write_text(
        "\n".join(
            [
                "GEMINI_API_KEY=one",
                "GEMINI_API_KEY2=two",
                "GEMINI_API_KEY_3=three",
                "GEMINI_API_KEYS=four,five",
                "",
            ]
        ),
        encoding="utf-8",
    )

    keys = tn.load_api_keys(None, env_file=env_file)

    assert keys == ["four", "five", "one", "two", "three"]
    assert tn.load_api_keys(["cli-a", "cli-b"], env_file=env_file)[:2] == [
        "cli-a",
        "cli-b",
    ]


def test_api_key_rotator_cycles_round_robin():
    rotator = tn.ApiKeyRotator(["a", "b"])

    assert [rotator.next() for _ in range(5)] == ["a", "b", "a", "b", "a"]


def test_api_key_rotator_skips_exhausted_keys():
    rotator = tn.ApiKeyRotator(["a", "b"])
    rotator.mark_exhausted("a")

    assert rotator.next() == "b"
    assert rotator.available() is True

    rotator.mark_exhausted("b")
    assert rotator.available() is False
    with pytest.raises(tn.AllKeysExhaustedError):
        rotator.next()


def test_daily_quota_switches_key_without_consuming_a_retry(monkeypatch):
    monkeypatch.setattr(tn.time, "sleep", lambda *_: None)
    payload = _valid_payload(1)
    daily_quota = {"error": {"message": "You exceeded the requests per day limit."}}
    session = _FakeSession(
        [
            _FakeResponse(daily_quota, status_code=429),
            _FakeResponse({"candidates": [_candidate(json.dumps(payload))]}),
        ]
    )
    rotator = tn.ApiKeyRotator(["key-1", "key-2"])

    # retries=1 would fail if the quota 429 consumed the only attempt.
    result = tn.call_gemini_translate(
        session, rotator, "model", "prompt", expected_count=1, retries=1
    )

    assert result["translated_blocks"] == payload["translated_blocks"]
    assert session.keys_seen == ["key-1", "key-2"]


def test_all_keys_with_daily_quota_raise_exhausted_error(monkeypatch):
    monkeypatch.setattr(tn.time, "sleep", lambda *_: None)
    daily_quota = {"error": {"message": "You exceeded the requests per day limit."}}
    session = _FakeSession([_FakeResponse(daily_quota, status_code=429)])
    rotator = tn.ApiKeyRotator(["key-1", "key-2"])

    with pytest.raises(tn.AllKeysExhaustedError):
        tn.call_gemini_translate(
            session, rotator, "model", "prompt", expected_count=1, retries=4
        )

    assert session.keys_seen == ["key-1", "key-2"]
    assert session.calls == 2


def test_call_gemini_translate_rotates_keys_between_attempts(monkeypatch):
    monkeypatch.setattr(tn.time, "sleep", lambda *_: None)
    payload = _valid_payload(1)
    session = _FakeSession(
        [
            _FakeResponse({}, status_code=429),
            _FakeResponse({"candidates": [_candidate(json.dumps(payload))]}),
        ]
    )
    rotator = tn.ApiKeyRotator(["key-1", "key-2"])

    result = tn.call_gemini_translate(
        session, rotator, "model", "prompt", expected_count=1, retries=2
    )

    assert result["translated_blocks"] == payload["translated_blocks"]
    assert session.keys_seen == ["key-1", "key-2"]
