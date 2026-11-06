from src.knowledge_topics import (
    ORG_WIDE,
    Area,
    Decision,
    Definition,
    Memory,
    area_for,
    build_topics,
    common_name,
    for_viewer,
    slug_of,
)


def metric(name, **kw):
    return Definition(key=f"def:metric:{name}", kind="metric", name=name, **kw)


def term(name, **kw):
    return Definition(key=f"def:term:{name}", kind="term", name=name, term_id=kw.pop("term_id", name), **kw)


def by_name(topics, name):
    return next(t for t in topics if t.name == name)


def test_gathers_a_definition_with_the_decision_and_memory_that_name_it():
    topics = build_topics(
        [metric("Annual Recurring Revenue", synonyms=("annual revenue", "ARR"))],
        [Decision("d1", "ARR excludes one-off services", "Finance")],
        [Memory("m1", "ARR is reported at plan FX rates", "Finance"), Memory("m2", "Arrival dates are UTC", "Data")],
    )
    arr = by_name(topics, "Annual Recurring Revenue")
    assert arr.decisions == ["d1"]
    assert arr.memory == ["m1"]
    assert arr.area == "Finance"


def test_matches_an_acronym_only_in_capitals():
    topics = build_topics(
        [metric("Annual Recurring Revenue", synonyms=("ARR",))], [], [Memory("m1", "Our arr rate is fine", None)]
    )
    assert topics[0].memory == []


def test_prefers_the_longer_name():
    topics = build_topics(
        [term("ARR"), term("Expansion ARR")], [], [Memory("m1", "Expansion ARR counts add-ons", None)]
    )
    assert by_name(topics, "Expansion ARR").memory == ["m1"]
    assert by_name(topics, "ARR").memory == []


def test_a_settled_memory_joins_the_decision_topic():
    topics = build_topics(
        [],
        [Decision("d1", "Fiscal year starts 1 February", "Finance", settles=("m1",))],
        [
            Memory("m1", "Fiscal year follows the calendar year", "Finance", settled_by="d1"),
            Memory("m2", "Fiscal year starts in February", "Finance"),
        ],
    )
    fy = next(t for t in topics if t.id == "fiscal-year")
    assert fy.name == "Fiscal year"
    assert sorted(fy.memory) == ["m1", "m2"]


def test_conflicting_memory_joins_a_definition_starting_with_their_name():
    topics = build_topics(
        [metric("Daily Active Users")],
        [],
        [
            Memory("a", "Daily active means a rolling 24 hours", "Data", conflicts_with=("b",)),
            Memory("b", "Daily active means a calendar day", "Data", conflicts_with=("a",)),
        ],
    )
    assert len(topics) == 1
    assert sorted(topics[0].memory) == ["a", "b"]


def test_a_lone_decision_is_a_topic_and_a_lone_memory_item_is_not():
    topics = build_topics(
        [],
        [Decision("d1", "Enterprise means 1,000+ employees", None)],
        [Memory("m1", "Deploy freeze during close", None)],
    )
    assert [t.name for t in topics] == ["Enterprise"]
    assert topics[0].area == ORG_WIDE


def test_a_term_and_a_metric_with_the_same_name_are_one_topic():
    topics = build_topics([metric("Active Accounts"), term("Active Account")], [], [])
    assert len(topics) == 1
    assert len(topics[0].definitions) == 2
    assert topics[0].name == "Active Account"


def test_a_measure_of_a_concept_joins_the_concept():
    topics = build_topics([term("Churn"), metric("Monthly Churn Rate"), term("Expansion ARR"), term("ARR")], [], [])
    assert by_name(topics, "Churn").definitions == ["def:term:Churn", "def:metric:Monthly Churn Rate"]
    assert sorted(t.name for t in topics) == ["ARR", "Churn", "Expansion ARR"]


def test_a_family_of_three_folds_and_learned_items_join_only_in_its_area():
    topics = build_topics(
        [
            term("Open Pipeline"),
            metric("Pipeline Value", category="sales"),
            metric("Pipeline Coverage", category="sales"),
            metric("Daily Active Users"),
            term("Active Account"),
        ],
        [],
        [
            Memory("m1", "Pipeline review is the first Monday", "Sales"),
            Memory("m2", "Pipeline owners rotate monthly", "Data"),
        ],
        [Area("Sales", "sales"), Area("Data", "data")],
    )
    pipeline = by_name(topics, "Pipeline")
    assert pipeline.family
    assert len(pipeline.definitions) == 3
    assert pipeline.memory == ["m1"]
    assert pipeline.area == "Sales"


def test_related_topics_are_two_way_and_ignore_aliases():
    topics = build_topics(
        [
            term("Open Pipeline", term_id="open-pipeline"),
            metric("Pipeline Value"),
            metric("New Customers", synonyms=("first time buyers",)),
            metric("Support Resolution Time", synonyms=("time to resolve",)),
            term("MRR", see_also=("open-pipeline",)),
        ],
        [],
        [],
    )
    ids = {t.name: t.id for t in topics}
    assert ids["Open Pipeline"] in by_name(topics, "Pipeline Value").related
    assert by_name(topics, "MRR").related == [ids["Open Pipeline"]]
    assert ids["MRR"] in by_name(topics, "Open Pipeline").related
    assert by_name(topics, "New Customers").related == []


def test_areas_come_from_the_team_list_only():
    areas = [Area("Finance", "finance"), Area("Sales", "sales"), Area("Product", "product")]
    assert area_for("sales_reporting", areas) == "Sales"
    assert area_for("product_usage", areas) == "Product"
    assert area_for("revenue", areas) is None


def test_names_and_addresses():
    assert common_name(["Discounts above 20% need deal desk approval"]) == "Discounts above 20%"
    assert common_name(["Travel budget per trip is 1,500 EUR"]) == "Travel budget"
    assert slug_of("Upsell & Expansion Revenue") == "upsell-and-expansion-revenue"
    assert slug_of("Discounts above 20%") == "discounts-above-20-percent"


def test_measures_that_only_share_a_generic_word_stay_apart():
    topics = build_topics(
        [
            metric("First Response Time", category="customer_success"),
            metric("Time to Hire", category="people"),
            metric("Time to Value", category="product"),
            metric("Cost per Lead", category="marketing"),
            metric("Infrastructure Cost per Account", category="finance"),
            metric("Customer Acquisition Cost", category="marketing"),
        ],
        [],
        [],
        [Area("Customer Success", "customer-success"), Area("People", "people"), Area("Product", "product")],
    )
    assert not any(t.family for t in topics)
    assert len(topics) == 6


def test_a_family_needs_three_measures_in_one_area():
    topics = build_topics(
        [
            metric("Renewal Rate", category="customer_success"),
            metric("Renewal Forecast", category="customer_success"),
            metric("Renewal Pipeline", category="sales"),
        ],
        [],
        [],
        [Area("Customer Success", "customer-success"), Area("Sales", "sales")],
    )
    assert not any(t.family for t in topics)


def test_a_term_without_an_area_takes_the_area_of_the_topics_it_links_to():
    topics = build_topics(
        [
            term("Net terms", term_id="net-terms", see_also=("dso",)),
            term("DSO", term_id="dso"),
            metric("Days Sales Outstanding", category="finance", synonyms=("DSO",)),
        ],
        [],
        [],
        [Area("Finance", "finance")],
    )
    assert by_name(topics, "Net terms").area == "Finance"


def _viewer(definitions, decisions, memory, areas=(), *, defs=(), decs=(), mems=()):
    topics = build_topics(definitions, decisions, memory, areas)
    return for_viewer(
        topics,
        definitions,
        decisions,
        memory,
        areas,
        definitions_seen=set(defs),
        decisions_seen=set(decs),
        memory_seen=set(mems),
    )


def test_a_viewer_never_sees_a_topic_named_after_something_hidden():
    definitions = [metric("Gross Margin Secret"), term("Margin")]
    decisions = [Decision("d1", "Margin excludes refunds", "Finance")]
    shown = _viewer(definitions, decisions, [], defs={"def:term:Margin"})
    assert [t.name for t in shown] == ["Margin"]
    assert "secret" not in shown[0].id


def test_a_topic_named_from_a_visible_item_keeps_its_address():
    definitions = [metric("Annual Recurring Revenue", synonyms=("ARR",))]
    memory = [Memory("m1", "Annual recurring revenue is reported at plan FX rates", "Finance")]
    everyone = _viewer(definitions, [], memory, defs={"def:metric:Annual Recurring Revenue"}, mems={"m1"})
    member = _viewer(definitions, [], memory, mems={"m1"})
    assert member[0].id == everyone[0].id
    assert member[0].definitions == []
    short = _viewer(definitions, [], [Memory("m1", "ARR is reported at plan FX rates", "Finance")], mems={"m1"})
    assert short[0].name == "ARR"
    assert short[0].id == "arr"


def test_a_viewer_gets_a_subject_only_from_items_they_see():
    definitions = [metric("Churn")]
    decisions = [Decision("d1", "Churn counts downgrades", "Board"), Decision("d2", "Churn is monthly", "Finance")]
    shown = _viewer(definitions, decisions, [], defs={"def:metric:Churn"}, decs={"d2"})
    assert shown[0].area == "Finance"


def test_related_topics_point_only_at_topics_the_viewer_has():
    definitions = [term("Churn", see_also=("Retention",)), term("Retention")]
    shown = _viewer(definitions, [], [], defs={"def:term:Churn"})
    assert [t.name for t in shown] == ["Churn"]
    assert shown[0].related == []


def test_related_links_stay_two_way_after_the_cap():
    from src.knowledge_topics import TopicShape, _relate

    topics = [
        TopicShape(id=f"t{n}", name=f"Widget {name}", area=None, family=False) for n, name in enumerate("abcdefghijkl")
    ]
    _relate(topics, [])
    by = {t.name: t for t in topics}
    assert all(len(t.related) <= 8 for t in topics)
    assert all(t.name in by[other].related for t in topics for other in t.related)


def test_a_renamed_topic_that_meets_a_visible_one_joins_it_without_a_numbered_address():
    from src.knowledge_topics import TopicShape

    definitions = [metric("Gross Margin Secret"), term("Margin")]
    decisions = [Decision("d1", "Margin excludes refunds", "Finance")]
    topics = [
        TopicShape(
            id="gross-margin-secret",
            name="Gross Margin Secret",
            area="Finance",
            family=False,
            definitions=["def:metric:Gross Margin Secret", "def:term:Margin"],
            related=["margin"],
        ),
        TopicShape(
            id="margin", name="Margin", area="Finance", family=False, decisions=["d1"], related=["gross-margin-secret"]
        ),
    ]
    shown = for_viewer(
        topics,
        definitions,
        decisions,
        [],
        [],
        definitions_seen={"def:term:Margin"},
        decisions_seen={"d1"},
        memory_seen=set(),
    )
    assert [(t.id, t.name) for t in shown] == [("margin", "Margin")]
    assert shown[0].definitions == ["def:term:Margin"]
    assert shown[0].decisions == ["d1"]
    assert shown[0].related == []


def test_two_renamed_topics_that_meet_keep_the_subject_one_of_them_has():
    from src.knowledge_topics import TopicShape

    definitions = [metric("Secret A"), metric("Secret B"), term("Margin")]
    decisions = [Decision("d1", "Margin excludes refunds", "Finance")]
    topics = [
        TopicShape(
            id="secret-a",
            name="Secret A",
            area=None,
            family=False,
            definitions=["def:metric:Secret A", "def:term:Margin"],
        ),
        TopicShape(
            id="secret-b",
            name="Secret B",
            area="Finance",
            family=False,
            definitions=["def:metric:Secret B", "def:term:Margin"],
            decisions=["d1"],
        ),
    ]
    shown = for_viewer(
        topics,
        definitions,
        decisions,
        [],
        [],
        definitions_seen={"def:term:Margin"},
        decisions_seen={"d1"},
        memory_seen=set(),
    )
    assert [(t.id, t.area) for t in shown] == [("margin", "Finance")]
    assert shown[0].decisions == ["d1"]
