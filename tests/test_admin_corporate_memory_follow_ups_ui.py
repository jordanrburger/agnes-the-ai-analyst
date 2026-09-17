"""Structural pins for the follow-ups field in the admin memory UI."""

from __future__ import annotations

from pathlib import Path

TEMPLATE = Path("app/web/templates/admin_corporate_memory.html")


def test_edit_modal_has_a_follow_ups_field_round_tripped_by_open_and_save():
    html = TEMPLATE.read_text(encoding="utf-8")
    assert 'id="editItemFollowUps"' in html
    open_fn = html[html.index("function openEditItemModal") : html.index("function tagWidgetInit")]
    assert "formatFollowUpLines(item.follow_ups" in open_fn
    save_fn = html[html.index("async function submitEditItem") : html.index("async function loadReviewQueue")]
    assert "parseFollowUpLines(" in save_fn and "body.follow_ups" in save_fn
    # A row that arrived WITHOUT its follow-ups must not be saved as "no
    # follow-ups": the field is sent only when it was loaded or was typed in.
    assert "_editingItemFollowUpsLoaded = Array.isArray(item.follow_ups)" in open_fn
    assert "if (_editingItemFollowUpsLoaded || followUpsRaw.trim())" in save_fn


def test_source_type_labels_and_filters_know_chat_follow_ups():
    html = TEMPLATE.read_text(encoding="utf-8")
    assert "chat_follow_up" in html
    assert html.count('<option value="chat_follow_up">') == 2, "both source filters offer it"
    assert "SOURCE_TYPE_LABELS" in html and "sourceTypeLabel(item.source_type)" in html
