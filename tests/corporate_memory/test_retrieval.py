from src.corporate_memory.retrieval import Candidate, CandidateIndex, lexical_score, tokens

BENCH = Candidate("item", "mem_1", "definition of bench", "Bench means the is_bench flag on assignments.")
FISCAL = Candidate("item", "mem_2", "fiscal year", "The fiscal year starts in July.")
CHURN = Candidate("proposal", "prop_1", "churn", "Churned accounts have no order in 180 days.")


def test_tokens_drop_short_words_and_stopwords():
    assert tokens("The bench is the is_bench flag") == {"bench", "is_bench", "flag"}


def test_lexical_score_is_jaccard():
    assert lexical_score("bench flag", "bench flag") == 1.0
    assert lexical_score("bench flag", "fiscal year") == 0.0


def test_lexical_ranking_puts_the_overlapping_candidate_first_and_drops_unrelated_ones():
    index = CandidateIndex([FISCAL, BENCH, CHURN])
    ranked = index.rank("definition of bench. Bench is anyone under 20% utilisation.")
    assert [c.id for c, _ in ranked] == ["mem_1"]
    assert index.uses_embeddings is False


def test_embedding_ranking_uses_the_embedder_once_for_the_corpus():
    calls = []
    vectors = {BENCH.text: [1.0, 0.0], FISCAL.text: [0.0, 1.0], CHURN.text: [0.6, 0.8]}

    def embed(texts):
        calls.append(list(texts))
        return [vectors.get(t, [1.0, 0.0]) for t in texts]

    index = CandidateIndex([BENCH, FISCAL, CHURN], embed=embed)
    ranked = index.rank("anything about bench")
    assert index.uses_embeddings is True
    assert [c.id for c, _ in ranked] == ["mem_1", "prop_1"]
    assert len(calls) == 2


def test_a_failing_embedder_degrades_to_lexical():
    index = CandidateIndex([BENCH, FISCAL], embed=lambda texts: None)
    assert index.uses_embeddings is False
    assert [c.id for c, _ in index.rank("bench flag")] == ["mem_1"]


def test_added_candidates_are_ranked_and_retrievable():
    index = CandidateIndex([FISCAL])
    index.add(BENCH)
    assert index.get("item", "mem_1") == BENCH
    assert index.get("proposal", "mem_1") is None
    assert [c.id for c, _ in index.rank("bench flag")] == ["mem_1"]


def test_an_empty_index_ranks_nothing():
    assert CandidateIndex([]).rank("bench") == []


def test_k_limits_the_result():
    many = [Candidate("item", f"mem_{i}", "bench", f"Bench rule {i}.") for i in range(20)]
    assert len(CandidateIndex(many).rank("bench rule", k=8)) == 8


def test_tokens_keep_words_with_diacritics():
    assert tokens("účetní období") == {"účetní", "období"}


def test_a_diacritic_query_ranks_the_matching_candidate():
    fiscal_cs = Candidate("item", "mem_cs", "Účetní období", "Účetní období začíná v červenci.")
    ranked = CandidateIndex([BENCH, fiscal_cs]).rank("účetní období")
    assert [c.id for c, _ in ranked] == ["mem_cs"]


def test_default_embedder_embeds_each_text_once_per_model(monkeypatch):
    from src.corporate_memory import retrieval
    from src.ingest import embeddings

    calls: list[list[str]] = []

    def embed(texts):
        calls.append(list(texts))
        return [[float(len(t)), 1.0] for t in texts]

    monkeypatch.setattr(retrieval, "_embedding_cache", retrieval.OrderedDict())
    monkeypatch.setattr(embeddings, "builtin_available", lambda: True)
    monkeypatch.setattr(embeddings, "builtin_model_name", lambda: "m1")
    monkeypatch.setattr(embeddings, "embed_builtin_texts", embed)
    embedder = retrieval.default_embedder()
    assert embedder(["aa", "bbb"]) == [[2.0, 1.0], [3.0, 1.0]]
    assert embedder(["bbb", "c"]) == [[3.0, 1.0], [1.0, 1.0]]
    monkeypatch.setattr(embeddings, "builtin_model_name", lambda: "m2")
    embedder(["aa"])
    assert calls == [["aa", "bbb"], ["c"], ["aa"]]


def test_default_embedder_keeps_nothing_when_the_model_changes_while_encoding(monkeypatch):
    from src.corporate_memory import retrieval
    from src.ingest import embeddings

    active = {"name": "m1"}

    def embed(texts):
        active["name"] = "m2"
        return [[1.0, 0.0] for _ in texts]

    monkeypatch.setattr(retrieval, "_embedding_cache", retrieval.OrderedDict())
    monkeypatch.setattr(embeddings, "builtin_available", lambda: True)
    monkeypatch.setattr(embeddings, "builtin_model_name", lambda: active["name"])
    monkeypatch.setattr(embeddings, "embed_builtin_texts", embed)
    assert retrieval.default_embedder()(["aa"]) is None
    assert not retrieval._embedding_cache
