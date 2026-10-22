from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CHAT_JS = (ROOT / "app" / "web" / "static" / "js" / "chat.js").read_text(encoding="utf-8")
CHAT_CSS = (ROOT / "app" / "web" / "static" / "css" / "chat.css").read_text(encoding="utf-8")


def _actions_fn() -> str:
    return CHAT_JS[CHAT_JS.index("function attachMessageActions") : CHAT_JS.index("function buildFeedbackControls")]


def test_every_answer_offers_save_and_agent_actions():
    fn = _actions_fn()
    assert '_answerAction("file", "Save as artifact"' in fn
    assert '_answerAction("zap", "Make it an agent"' in fn
    assert 'article.classList.contains("msg-assistant") && !!(copyText || "").trim()' in fn


def test_the_answer_row_is_always_visible():
    assert ".msg-assistant .msg-actions { opacity: 1; }" in CHAT_CSS
    assert ".msg-assistant .msg-actions:has(.msg-feedback)" not in CHAT_CSS


def test_hand_over_keys_match_the_pages_that_read_them():
    new_artifact = (ROOT / "web" / "src" / "features" / "artifacts-filters" / "newArtifactApi.ts").read_text(
        encoding="utf-8"
    )
    agents = (ROOT / "app" / "web" / "templates" / "agents.html").read_text(encoding="utf-8")
    assert 'const NEW_ARTIFACT_DRAFT_KEY = "agnes.newArtifact.draft";' in CHAT_JS
    assert "NEW_ARTIFACT_DRAFT_KEY = 'agnes.newArtifact.draft'" in new_artifact
    assert 'const AGENT_BUILDER_BRIEF_KEY = "agnes.agentBuilder.brief";' in CHAT_JS
    assert "sessionStorage.getItem('agnes.agentBuilder.brief')" in agents
    assert 'window.location.assign("/agents/build?new=1")' in CHAT_JS
    assert 'window.open("/artifacts?new=1", "_blank", "noopener")' in CHAT_JS
