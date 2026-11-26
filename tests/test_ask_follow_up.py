from app.chat.ask_follow_up import clean_suggestion, suggest_follow_up


def test_clean_suggestion_trims_quotes_and_rejects_long_text():
    assert clean_suggestion('  "What drives the dip?"\n') == "What drives the dip?"
    assert clean_suggestion("x" * 61) is None
    assert clean_suggestion("") is None


def test_no_answer_means_no_model_call():
    assert suggest_follow_up("   ", "u1") is None
