from src.repositories.copilot_background_runs_pg import _denied_step_note, _failed_job_denials


def test_result_without_denials_gets_no_note():
    assert _denied_step_note({"answer": "done"}) == ""


def test_result_with_denial_names_the_skipped_step():
    note = _denied_step_note({"unattended_denials": 1, "unattended_denied_tool": "data_app_create_draft"})
    assert "data_app_create_draft" in note
    assert note.strip()


def test_failed_job_error_with_denial_gets_the_note():
    error = 'turn_failed:{"code": "budget_exhausted", "unattended_denials": 1, "unattended_denied_tool": "data_app_create_draft"}'
    assert "data_app_create_draft" in _denied_step_note(_failed_job_denials(error))
