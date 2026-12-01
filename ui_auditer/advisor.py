import os
import json
from dotenv import load_dotenv
from .extractor import UIProperties
import requests
from rich.console import Console
import re 

console = Console()

load_dotenv()

# Model access. OpenRouter retires free slugs without notice: a retired slug
# answers HTTP 404 ("no provider serves this model anymore"), which is why the
# default is the persistent free router rather than a dated model name. Pin
# LLM_MODEL when runs must be comparable.
CHAT_ENDPOINT = "https://openrouter.ai/api/v1/chat/completions"
DEFAULT_LLM_MODEL = "openrouter/free"


class LLMRequestError(RuntimeError):
    """The model provider refused the request for a reason the user can fix."""


def resolve_model(model: str | None = None) -> str:
    """Explicit argument, then LLM_MODEL, then the persistent free router."""
    return model or os.getenv("LLM_MODEL") or DEFAULT_LLM_MODEL


def _require_key() -> str:
    key = os.getenv("LLM_API_KEY")
    if not key:
        raise ValueError("LLM_API_KEY must be set in the environment variables.")
    return key


def _error_detail(response) -> str:
    """The provider's own explanation, kept to one readable line."""
    try:
        body = response.json()
        message = (body.get("error") or {}).get("message") or body
    except Exception:  # noqa: BLE001 - a non-JSON error body is still an error
        message = (response.text or "").strip()
    return str(message).replace("\n", " ")[:300]


def _post_chat(payload: dict, timeout: int) -> dict:
    """POST one chat completion, turning provider refusals into clear errors.

    A retired slug and a model that cannot accept tools both arrive as HTTP
    404, with nothing pointing at the slug. Naming the model and the fix here
    is what stops a whole evaluation run from failing every task in a row with
    a bare ``HTTPError``.
    """
    response = requests.post(
        CHAT_ENDPOINT,
        headers={
            "Authorization": f"Bearer {_require_key()}",
            "Content-Type": "application/json",
            "HTTP-Referer": "https://github.com/Phyboc/UI-Auditer",
        },
        json=payload,
        timeout=timeout,
    )
    model = payload.get("model")
    if response.status_code == 404:
        raise LLMRequestError(
            f"OpenRouter refused model {model!r} (HTTP 404): {_error_detail(response)}. "
            "Set LLM_MODEL to a slug from https://openrouter.ai/models that still "
            "exists and supports tool calling."
        )
    if response.status_code == 401:
        raise LLMRequestError(
            "OpenRouter rejected LLM_API_KEY (HTTP 401). Check the key in .env."
        )
    if response.status_code == 429:
        raise LLMRequestError(
            f"OpenRouter rate-limited model {model!r} (HTTP 429): "
            f"{_error_detail(response)}. Retry, or set LLM_MODEL to another model."
        )
    response.raise_for_status()
    return response.json()


def build_prompt(props: UIProperties, persona: dict, result: dict) -> str:
    return f"""You are a senior UI/UX engineer giving a code review.
        A webpage was evaluated for the audience: "{persona['name']}".
        Overall score: {result['overall_score']}/100 (Grade: {result['grade']})
        
        --- Extracted UI Properties ---
        Dark mode:      {props.is_dark_mode}
        Fonts:          {', '.join(props.fonts[:5]) or 'none detected'}
        Font sizes:     {', '.join(props.font_sizes[:8]) or 'none detected'}
        Text density:   {props.text_density:.1%}
        Has animations: {props.has_animations}
        Buttons:        {props.buttons_count}
        Links:          {props.links_count}
        DOM elements:   {props.total_elements}
        
        --- Issues Found ---
        {chr(10).join(f'- {r}' for r in result['recommendations']) or 'None'}
        
        --- Dealbreakers Triggered ---
        {chr(10).join(f'- {d}' for d in result['dealbreakers_triggered']) or 'None'}
        
        --- Audience Preferences ---
        {json.dumps(persona.get('preferences', {}), indent=2)}
        
        Respond with ONLY valid JSON, no markdown, no explanation outside the JSON:
        {{
        "summary": "One sentence: what is the biggest problem with this UI for this audience.",
        "css_fixes": [
            {{
            "selector": "CSS selector",
            "property": "CSS property",
            "value": "new value",
            "reason": "why this helps this specific audience"
            }}
        ],
        "non_css_suggestions": [
            "Actionable suggestion that cannot be fixed with CSS alone"
        ]
        }}
        
        Limit to 5 css_fixes and 3 non_css_suggestions. Be specific and audience-aware."""


def call_llm(prompt: str) -> str:
    body = _post_chat(
        {
            "model": resolve_model(),
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.3,
            "max_tokens": 1024,
        },
        timeout=30,
    )
    return body["choices"][0]["message"]["content"]


def call_llm_tools(messages, tools: list[dict], *, model: str | None = None,
                   timeout: int = 60) -> dict:
    """One tool-enabled turn. Returns ``{"content", "tool_calls"}``.

    Sits beside ``call_llm`` rather than replacing it: ``call_llm`` answers with
    JSON text and the fix pipeline (and its tests) depend on that.

    ``messages`` may be a plain prompt string or a full message list; the agent
    loop passes the list so the model sees its own previous tool calls.
    """
    if isinstance(messages, str):
        messages = [{"role": "user", "content": messages}]

    body = _post_chat(
        {
            "model": resolve_model(model),
            "messages": messages,
            "tools": tools,
            "tool_choice": "auto",
            "temperature": 0.2,
            "max_tokens": 1024,
        },
        timeout=timeout,
    )
    message = body["choices"][0]["message"]
    return {
        "content": message.get("content") or "",
        "tool_calls": _normalise_tool_calls(message.get("tool_calls") or []),
    }


def _normalise_tool_calls(raw_calls: list[dict]) -> list[dict]:
    """Flatten OpenAI-shaped tool calls and parse their JSON arguments."""
    calls: list[dict] = []
    for index, call in enumerate(raw_calls):
        function = call.get("function") or {}
        arguments = function.get("arguments")
        if isinstance(arguments, str):
            try:
                arguments = json.loads(arguments or "{}")
            except json.JSONDecodeError:
                arguments = {}
        calls.append({
            "id": call.get("id") or f"call_{index}",
            "name": function.get("name") or "",
            "arguments": arguments or {},
        })
    return calls


def _parse_json(raw: str) -> dict:
    """Extract and parse JSON from LLM response.

    Handles: raw JSON, markdown code blocks (```json...```),
    text before/after code blocks, and <think>...</think> tags.
    """
    raw = raw.strip()

    # Remove <think>...</think> tags (some models wrap reasoning)
    raw = re.sub(r"<think>.*?</think>", "", raw, flags=re.DOTALL).strip()

    # If wrapped in a markdown code block, extract the content
    if "```" in raw:
        # Find all code blocks and try to parse each as JSON
        blocks = re.findall(r"```(?:json)?\s*\n(.*?)```", raw, re.DOTALL)
        for block in blocks:
            try:
                return json.loads(block.strip())
            except json.JSONDecodeError:
                continue

    # Try parsing the whole thing as JSON
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        pass

    # Last resort: find the first { ... } JSON object in the text
    start = raw.find("{")
    end = raw.rfind("}")
    if start != -1 and end > start:
        return json.loads(raw[start : end + 1])

    raise ValueError("No valid JSON found in LLM response:")

def get_suggestions(props: UIProperties, persona: dict, result: dict) -> dict:
    """
    Generate fix suggestions for the audit results.

    Tries the LLM first. If it fails, falls back to generating suggestions
    directly from the scoring results so the user still gets actionable feedback.
    """
    prompt = build_prompt(props, persona, result)

    try:
        raw_response = call_llm(prompt)
        suggestions = _parse_json(raw_response)
    except Exception as fallback_error:
        console.print(f"[yellow]Warning: LLM call failed ({fallback_error}). Using rule-based fallback suggestions.[/yellow]")
        suggestions = _build_fallback_suggestions(props, persona, result)

    return suggestions


def _build_fallback_suggestions(props: UIProperties, persona: dict, result: dict) -> dict:
    """Build audience-aware fallback suggestions from the scoring results alone."""
    persona_name = persona.get("name", "this audience")
    recommendations = result.get("recommendations", [])
    dealbreakers = result.get("dealbreakers_triggered", [])
    breakdown = result.get("breakdown", {})

    # Find the worst-scoring dimension
    worst_dim = min(breakdown, key=breakdown.get) if breakdown else "unknown"
    dim_labels = {
        "dark_mode": "Color scheme",
        "typography": "Typography",
        "visual_density": "Visual density",
        "animations": "Motion/animations",
        "interactivity": "Interactivity",
    }
    worst_label = dim_labels.get(worst_dim, worst_dim)

    summary = (
        f"The UI scores {result['overall_score']}/100 (Grade {result['grade']}) "
        f"for {persona_name}. The weakest area is **{worst_label}** "
        f"({breakdown.get(worst_dim, '?')}/100)."
    )

    # Build CSS fix suggestions from recommendations and extracted properties
    css_fixes = []

    # Typography fixes — most common actionable issue
    if breakdown.get("typography", 100) < 70:
        min_size = persona.get("preferences", {}).get("min_font_size", "14px")
        css_fixes.append({
            "selector": "body, p, span, li",
            "property": "font-size",
            "value": min_size,
            "reason": f"{persona_name} needs a minimum font size of {min_size} for readability."
        })
        css_fixes.append({
            "selector": "h1, h2, h3",
            "property": "font-size",
            "value": "clamp(1.25rem, 3vw, 2rem)",
            "reason": "Use responsive headings to avoid oversized text that overwhelms this audience."
        })

    # Color scheme fix
    if breakdown.get("dark_mode", 100) < 70:
        prefers = persona.get("preferences", {}).get("color_scheme", "")
        if "dark" in prefers:
            css_fixes.append({
                "selector": "body",
                "property": "background-color",
                "value": "#121212",
                "reason": f"{persona_name} strongly prefers dark mode."
            })
            css_fixes.append({
                "selector": "body",
                "property": "color",
                "value": "#e0e0e0",
                "reason": "Light text on dark background for comfortable reading."
            })
        elif "light" in prefers:
            css_fixes.append({
                "selector": "body",
                "property": "background-color",
                "value": "#ffffff",
                "reason": f"{persona_name} strongly prefers light mode."
            })

    # Animation fix
    if breakdown.get("animations", 100) < 70:
        css_fixes.append({
            "selector": "*, *::before, *::after",
            "property": "animation",
            "value": "none !important",
            "reason": f"{persona_name} prefers reduced motion. Disabling animations improves focus."
        })
        css_fixes.append({
            "selector": "*, *::before, *::after",
            "property": "transition",
            "value": "none !important",
            "reason": "Remove transitions to eliminate distracting motion."
        })

    # Visual density fix
    if breakdown.get("visual_density", 100) < 70:
        density = persona.get("preferences", {}).get("visual_density", "moderate")
        if density in ("very_low", "low"):
            css_fixes.append({
                "selector": ".container, main, section",
                "property": "max-width",
                "value": "720px",
                "reason": f"{persona_name} prefers low-density layouts. Narrower content width reduces overwhelm."
            })
            css_fixes.append({
                "selector": "p, li",
                "property": "line-height",
                "value": "1.8",
                "reason": "Increased line-height improves readability for sparse, clean layouts."
            })
        else:
            css_fixes.append({
                "selector": ".container, main",
                "property": "max-width",
                "value": "1200px",
                "reason": f"{persona_name} prefers dense, information-rich layouts. Wider container fits more content."
            })

    # Limit to 5 CSS fixes
    css_fixes = css_fixes[:5]

    # Build non-CSS suggestions from the recommendations
    non_css_suggestions = []
    if recommendations:
        for r in recommendations[:3]:
            non_css_suggestions.append(r)
    else:
        non_css_suggestions.append(
            f"Review the UI against {persona_name}'s preferences to identify improvements beyond CSS."
        )

    if dealbreakers:
        for d in dealbreakers[:2]:
            non_css_suggestions.append(f"Resolve dealbreaker: {d}")

    return {
        "summary": summary,
        "css_fixes": css_fixes,
        "non_css_suggestions": non_css_suggestions[:3],
    }


def write_css_fix_file(suggestions: dict, output_path: str | None = None) -> str:
    """Write CSS fixes to a file the user can drop into their project."""
    if output_path is None:
        output_path = "suggested_fixes.css"
    lines = [
        "/* UI-Auditer: Suggested CSS Fixes */",
        f"/* {suggestions.get('summary', '')} */",
        "",
    ]
    for fix in suggestions.get("css_fixes", []):
        lines.append(f"/* {fix['reason']} */")
        lines.append(f"{fix['selector']} {{")
        lines.append(f"  {fix['property']}: {fix['value']};")
        lines.append("}")
        lines.append("")
 
    with open(output_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
 
    return output_path
