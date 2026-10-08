from src.artifacts.topics import normalize_topic, row_topics


def test_normalize_topic_stoplist_and_case():
    assert normalize_topic("  Pricing   Model ") == "pricing model"
    assert normalize_topic("Draft") is None
    assert normalize_topic("") is None


def test_row_topics_takes_first_two_valid():
    assert row_topics(["draft", "Security", "security", "sandbox", "csp"]) == ["security", "sandbox"]
    assert row_topics(None) == []
    assert row_topics(["draft", "final"]) == []


def test_row_topics_without_a_limit_keeps_every_normalized_topic():
    keywords = ["draft", "Security", " security ", "Q4  plan", "sandbox", "csp", "x"]
    assert row_topics(keywords, limit=None) == ["security", "q4 plan", "sandbox", "csp", "x"]
    assert row_topics(None, limit=None) == []
