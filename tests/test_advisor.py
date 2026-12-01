"""Tests for ui_auditer.advisor — LLM response parsing and fallback suggestions."""

import json

import pytest
from ui_auditer.advisor import (
    DEFAULT_LLM_MODEL,
    LLMRequestError,
    _build_fallback_suggestions,
    _parse_json,
    call_llm,
    call_llm_tools,
    resolve_model,
)
from ui_auditer.agent import TOOL_SPECS
from ui_auditer.extractor import UIProperties


class _FakeResponse:
    def __init__(self, payload, status_code: int = 200):
        self._payload = payload
        self.status_code = status_code
        self.text = json.dumps(payload)

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return self._payload


class TestCallLlmTools:
    def test_sends_the_tools_and_normalises_the_reply(self, monkeypatch):
        monkeypatch.setenv("LLM_API_KEY", "test-key")
        captured = {}

        def fake_post(url, **kwargs):
            captured.update(kwargs)
            return _FakeResponse({"choices": [{"message": {
                "content": None,
                "tool_calls": [{
                    "id": "call_1",
                    "function": {"name": "click",
                                 "arguments": '{"ref": "button:Accept#0"}'},
                }],
            }}]})

        monkeypatch.setattr("ui_auditer.advisor.requests.post", fake_post)
        reply = call_llm_tools("dismiss the banner", TOOL_SPECS)

        assert captured["json"]["tools"] == TOOL_SPECS
        assert captured["json"]["tool_choice"] == "auto"
        assert captured["json"]["messages"] == [
            {"role": "user", "content": "dismiss the banner"}
        ]
        assert reply["content"] == ""
        assert reply["tool_calls"][0]["name"] == "click"
        assert reply["tool_calls"][0]["arguments"] == {"ref": "button:Accept#0"}

    def test_unparsable_arguments_become_an_empty_dict(self, monkeypatch):
        monkeypatch.setenv("LLM_API_KEY", "test-key")
        payload = {"choices": [{"message": {"tool_calls": [{
            "function": {"name": "snapshot", "arguments": "not json"},
        }]}}]}
        monkeypatch.setattr("ui_auditer.advisor.requests.post",
                            lambda *a, **k: _FakeResponse(payload))

        assert call_llm_tools([], TOOL_SPECS)["tool_calls"][0]["arguments"] == {}

    def test_a_missing_key_is_a_clear_error(self, monkeypatch):
        monkeypatch.delenv("LLM_API_KEY", raising=False)
        with pytest.raises(ValueError, match="LLM_API_KEY"):
            call_llm_tools("x", TOOL_SPECS)


class TestParseJson:
    def test_raw_json(self):
        raw = '{"summary": "test", "css_fixes": [], "non_css_suggestions": []}'
        result = _parse_json(raw)
        assert result["summary"] == "test"

    def test_json_in_code_block(self):
        raw = '```json\n{"summary": "test", "css_fixes": [], "non_css_suggestions": []}\n```'
        result = _parse_json(raw)
        assert result["summary"] == "test"

    def test_json_in_plain_code_block(self):
        raw = '```\n{"summary": "test", "css_fixes": [], "non_css_suggestions": []}\n```'
        result = _parse_json(raw)
        assert result["summary"] == "test"

    def test_json_with_text_before(self):
        raw = 'Here are the fixes:\n```json\n{"summary": "biggest issue", "css_fixes": [], "non_css_suggestions": []}\n```'
        result = _parse_json(raw)
        assert result["summary"] == "biggest issue"

    def test_json_with_text_before_and_after(self):
        raw = 'Here are the fixes:\n```json\n{"summary": "issue", "css_fixes": [], "non_css_suggestions": []}\n```\nLet me know if you need more.'
        result = _parse_json(raw)
        assert result["summary"] == "issue"

    def test_json_with_think_tags(self):
        raw = '<think>Let me analyze this...</think>{"summary": "test", "css_fixes": [], "non_css_suggestions": []}'
        result = _parse_json(raw)
        assert result["summary"] == "test"

    def test_json_with_think_and_code_block(self):
        raw = '<think>Analyzing the UI...</think>```json\n{"summary": "found it", "css_fixes": [], "non_css_suggestions": []}\n```'
        result = _parse_json(raw)
        assert result["summary"] == "found it"

    def test_json_with_surrounding_text_and_think(self):
        raw = '<think>Let me think about this.</think>Based on my analysis, here is the JSON:\n```json\n{"summary": "analysis complete", "css_fixes": [], "non_css_suggestions": []}\n```\nHope this helps!'
        result = _parse_json(raw)
        assert result["summary"] == "analysis complete"

    def test_json_with_nested_braces(self):
        raw = '```json\n{"summary": "test", "css_fixes": [{"selector": "body", "property": "color", "value": "red", "reason": "fix"}], "non_css_suggestions": []}\n```'
        result = _parse_json(raw)
        assert len(result["css_fixes"]) == 1
        assert result["css_fixes"][0]["selector"] == "body"

    def test_no_json_raises(self):
        with pytest.raises(ValueError, match="No valid JSON found"):
            _parse_json("This is just plain text with no JSON.")

    def test_empty_string_raises(self):
        with pytest.raises(ValueError, match="No valid JSON found"):
            _parse_json("")

    def test_whitespace_only_raises(self):
        with pytest.raises(ValueError, match="No valid JSON found"):
            _parse_json("   \n  \n  ")


class TestBuildFallbackSuggestions:
    def _make_props(self, **kwargs):
        defaults = {
            "url": "https://example.com",
            "is_dark_mode": False,
            "has_animations": True,
            "fonts": ["Arial"],
            "font_sizes": ["14px", "16px"],
            "total_elements": 200,
            "max_dom_depth": 10,
            "buttons_count": 5,
            "links_count": 10,
            "inputs_count": 2,
            "text_density": 0.3,
            "colors": ["rgb(0,0,0)", "rgb(255,255,255)", "rgb(128,128,128)"],
        }
        defaults.update(kwargs)
        return UIProperties(**defaults)

    def test_fallback_returns_all_keys(self):
        props = self._make_props()
        persona = {
            "name": "Test Persona",
            "preferences": {"color_scheme": "dark", "min_font_size": "14px", "visual_density": "high"},
        }
        result = {
            "overall_score": 50,
            "grade": "D",
            "breakdown": {"dark_mode": 30, "typography": 80, "visual_density": 40, "animations": 60, "interactivity": 70},
            "recommendations": ["Fix color scheme"],
            "dealbreakers_triggered": ["light_mode_only_design"],
        }
        suggestions = _build_fallback_suggestions(props, persona, result)
        assert "summary" in suggestions
        assert "css_fixes" in suggestions
        assert "non_css_suggestions" in suggestions

    def test_fallback_includes_worst_dimension(self):
        props = self._make_props()
        persona = {
            "name": "Test Persona",
            "preferences": {"color_scheme": "dark", "min_font_size": "14px", "visual_density": "high"},
        }
        result = {
            "overall_score": 50,
            "grade": "D",
            "breakdown": {"dark_mode": 20, "typography": 80, "visual_density": 60, "animations": 70, "interactivity": 70},
            "recommendations": [],
            "dealbreakers_triggered": [],
        }
        suggestions = _build_fallback_suggestions(props, persona, result)
        assert "Color scheme" in suggestions["summary"]

    def test_fallback_empty_breakdown(self):
        props = self._make_props()
        persona = {"name": "Test", "preferences": {}}
        result = {"overall_score": 0, "grade": "F", "breakdown": {}, "recommendations": [], "dealbreakers_triggered": []}
        suggestions = _build_fallback_suggestions(props, persona, result)
        assert suggestions["summary"] is not None

    def test_css_fixes_limited_to_five(self):
        props = self._make_props(has_animations=True)
        persona = {
            "name": "Test",
            "preferences": {
                "color_scheme": "dark",
                "min_font_size": "16px",
                "max_font_size": "18px",
                "visual_density": "very_low",
                "prefers_animations": False,
            },
        }
        result = {
            "overall_score": 30,
            "grade": "F",
            "breakdown": {"dark_mode": 20, "typography": 30, "visual_density": 20, "animations": 20, "interactivity": 80},
            "recommendations": [],
            "dealbreakers_triggered": [],
        }
        suggestions = _build_fallback_suggestions(props, persona, result)
        assert len(suggestions["css_fixes"]) <= 5

    def test_non_css_suggestions_limited_to_three(self):
        props = self._make_props()
        persona = {"name": "Test", "preferences": {}}
        result = {
            "overall_score": 50,
            "grade": "D",
            "breakdown": {"dark_mode": 50, "typography": 50, "visual_density": 50, "animations": 50, "interactivity": 50},
            "recommendations": ["Rec 1", "Rec 2", "Rec 3", "Rec 4", "Rec 5"],
            "dealbreakers_triggered": ["db1", "db2", "db3"],
        }
        suggestions = _build_fallback_suggestions(props, persona, result)
        assert len(suggestions["non_css_suggestions"]) <= 3


class TestModelSelection:
    def test_default_is_the_persistent_free_router(self, monkeypatch):
        monkeypatch.delenv("LLM_MODEL", raising=False)
        assert resolve_model() == DEFAULT_LLM_MODEL == "openrouter/free"

    def test_the_retired_slug_is_not_the_default(self):
        assert "gemini-2.0-flash-exp" not in DEFAULT_LLM_MODEL

    def test_llm_model_overrides_the_default(self, monkeypatch):
        monkeypatch.setenv("LLM_MODEL", "nvidia/nemotron-3.5-lightning:free")
        assert resolve_model() == "nvidia/nemotron-3.5-lightning:free"

    def test_an_explicit_model_beats_the_environment(self, monkeypatch):
        monkeypatch.setenv("LLM_MODEL", "env/model")
        assert resolve_model("call/model") == "call/model"


class TestProviderErrors:
    def _raise(self, monkeypatch, status: int, payload: dict) -> str:
        monkeypatch.setenv("LLM_API_KEY", "test-key")
        monkeypatch.setattr(
            "ui_auditer.advisor.requests.post",
            lambda *a, **k: _FakeResponse(payload, status),
        )
        with pytest.raises(LLMRequestError) as excinfo:
            call_llm_tools("x", TOOL_SPECS)
        return str(excinfo.value)

    def test_a_retired_slug_names_the_model_and_the_fix(self, monkeypatch):
        monkeypatch.setenv("LLM_MODEL", "google/gemini-2.0-flash-exp:free")
        message = self._raise(monkeypatch, 404, {"error": {
            "message": "google/gemini-2.0-flash-exp:free is no longer available "
                       "on OpenRouter: no provider serves this model anymore.",
            "code": 404,
        }})
        assert "google/gemini-2.0-flash-exp:free" in message
        assert "no longer available" in message
        assert "LLM_MODEL" in message
        assert "https://openrouter.ai/models" in message

    def test_a_rejected_key_names_the_variable(self, monkeypatch):
        message = self._raise(monkeypatch, 401, {"error": {"message": "No auth"}})
        assert "LLM_API_KEY" in message
        assert "401" in message

    def test_a_rate_limit_names_the_model(self, monkeypatch):
        monkeypatch.setenv("LLM_MODEL", "free/model")
        message = self._raise(
            monkeypatch, 429, {"error": {"message": "Provider returned error"}}
        )
        assert "free/model" in message
        assert "429" in message


class TestModelInRequests:
    def test_the_tool_call_sends_the_resolved_model(self, monkeypatch):
        monkeypatch.setenv("LLM_API_KEY", "test-key")
        monkeypatch.setenv("LLM_MODEL", "pinned/model")
        captured = {}

        def fake_post(url, **kwargs):
            captured.update(kwargs)
            return _FakeResponse({"choices": [{"message": {"content": "ok"}}]})

        monkeypatch.setattr("ui_auditer.advisor.requests.post", fake_post)
        call_llm_tools("x", TOOL_SPECS)
        assert captured["json"]["model"] == "pinned/model"

    def test_the_json_call_uses_the_default_and_returns_content(self, monkeypatch):
        monkeypatch.setenv("LLM_API_KEY", "test-key")
        monkeypatch.delenv("LLM_MODEL", raising=False)
        captured = {}

        def fake_post(url, **kwargs):
            captured.update(kwargs)
            return _FakeResponse({"choices": [{"message": {"content": '{"ok": true}'}}]})

        monkeypatch.setattr("ui_auditer.advisor.requests.post", fake_post)
        assert call_llm("hello") == '{"ok": true}'
        assert captured["json"]["model"] == "openrouter/free"
