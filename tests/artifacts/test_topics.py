from src.artifacts.topics import row_topics


def test_row_topics_without_a_limit_keeps_every_normalized_topic():
    keywords = ["draft", "Security", " security ", "Q4  plan", "sandbox", "csp", "x"]
    assert row_topics(keywords, limit=None) == ["security", "q4 plan", "sandbox", "csp", "x"]
    assert row_topics(None, limit=None) == []
