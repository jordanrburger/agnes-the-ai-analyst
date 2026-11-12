"""choose_k and collapse_small_topics are where a bug is silent and expensive,
so both are tested with hand-written integer lists — no model, no vectors, no
database."""

import pytest

from src.session_analysis.topics import (
    MISC_TOPIC_ID,
    TopicSummary,
    carry_topic_ids,
    choose_k,
    collapse_small_topics,
    summarize_topics,
)


@pytest.mark.parametrize(
    "n,expected",
    [
        (25_000, 125),  # the reference corpus size -> the reference topic count
        (40_000, 200),
        (1_000, 5),
        (100, 2),  # rounds to 0, floored at the minimum
        (3, 2),
        (2, 2),
        # Pins round() specifically. 25100/200 = 125.5; banker's rounding goes
        # to the even 126, floor would give 125.
        (25_100, 126),
    ],
)
def test_choose_k_sizes_by_target(n, expected):
    assert choose_k(n, target_topic_size=200, max_topics=500) == expected


@pytest.mark.parametrize(
    "n,expected",
    [
        (100, 5),
        (670, 26),
        (25_000, 158),
    ],
)
def test_choose_k_grows_topic_size_with_the_square_root_of_the_corpus(n, expected):
    assert choose_k(n, target_topic_size=20, max_topics=500) == expected


def test_choose_k_respects_max_topics():
    assert choose_k(1_000_000, target_topic_size=200, max_topics=500) == 500


def test_choose_k_rejects_empty_corpus():
    with pytest.raises(ValueError):
        choose_k(0, target_topic_size=200, max_topics=500)


def test_choose_k_never_exceeds_n_for_a_single_conversation():
    """The floor of 2 must not push k back above n. sklearn raises on k > n."""
    assert choose_k(1, target_topic_size=200, max_topics=500) == 1


def test_choose_k_uses_bankers_rounding_on_a_tie():
    """250/100 = 2.5 — ties-to-even gives 2, ties-away-from-zero would give 3.

    Above the floor of 2, so unlike the n=100 case this actually distinguishes
    the rounding rule rather than being masked by the minimum.
    """
    assert choose_k(250, target_topic_size=100, max_topics=500) == 2


def test_collapse_small_topics_buckets_slivers_and_renumbers():
    labels = [5, 5, 5, 9, 9, 9, 2, 7, 7]  # sizes: 5->3, 9->3, 2->1, 7->2
    out = collapse_small_topics(labels, min_topic_size=3)
    # 2 and 7 are slivers -> MISC; 5 and 9 survive, renumbered 1.. in sorted
    # order of their original label so the mapping is deterministic.
    assert out == [1, 1, 1, 2, 2, 2, MISC_TOPIC_ID, MISC_TOPIC_ID, MISC_TOPIC_ID]


def test_collapse_small_topics_keeps_everything_when_none_are_small():
    labels = [3, 3, 1, 1]
    assert collapse_small_topics(labels, min_topic_size=2) == [2, 2, 1, 1]


def test_collapse_small_topics_all_small_gives_only_misc():
    labels = [4, 8, 15]
    out = collapse_small_topics(labels, min_topic_size=2)
    assert out == [MISC_TOPIC_ID, MISC_TOPIC_ID, MISC_TOPIC_ID]


def test_summarize_topics_picks_the_nearest_member_as_medoid():
    topic_ids = [1, 1, 1, MISC_TOPIC_ID]
    distances = [0.9, 0.2, 0.5, 0.7]
    keys = [("chat", "a"), ("chat", "b"), ("analyst", "c"), ("chat", "d")]

    out = summarize_topics(topic_ids, distances, keys)

    by_id = {s.topic_id: s for s in out}
    assert by_id[1] == TopicSummary(
        topic_id=1,
        size=3,
        mean_distance=pytest.approx(0.5333, abs=1e-3),
        medoid_key=("chat", "b"),
        is_misc=False,
    )
    assert by_id[MISC_TOPIC_ID].is_misc is True
    assert by_id[MISC_TOPIC_ID].size == 1


def test_summarize_topics_breaks_medoid_ties_deterministically():
    topic_ids = [1, 1]
    distances = [0.4, 0.4]
    keys = [("chat", "z"), ("chat", "a")]
    assert summarize_topics(topic_ids, distances, keys)[0].medoid_key == ("chat", "a")


def test_summarize_topics_rejects_ragged_input():
    with pytest.raises(ValueError):
        summarize_topics([1, 1], [0.1], [("chat", "a"), ("chat", "b")])


def test_carry_topic_ids_keeps_previous_ids_and_numbers_new_topics_past_them():
    labels = [0, 0, 1, 1, 2, 2, 3]
    out = carry_topic_ids(labels, [7, 3], min_topic_size=2)
    assert out == [7, 7, 3, 3, 8, 8, MISC_TOPIC_ID]


def test_carry_topic_ids_sends_a_shrunken_previous_topic_to_misc():
    assert carry_topic_ids([0, 0, 1], [4, 9], min_topic_size=2) == [4, 4, MISC_TOPIC_ID]


def test_warm_start_centres_takes_the_largest_previous_when_k_shrinks():
    pytest.importorskip("numpy")
    from src.session_analysis.fit import warm_start_centres

    previous = [[1.0, 0.0], [0.0, 1.0], [-1.0, 0.0]]
    assert warm_start_centres(previous, [[0.5, 0.5]], 2) == [[1.0, 0.0], [0.0, 1.0]]


def test_split_start_centres_seeds_inside_a_mixed_topic_rather_than_on_an_outlier():
    pytest.importorskip("numpy")
    from src.session_analysis.fit import split_start_centres, warm_start_centres

    group_a = [[1.0, 0.0, 0.0]] * 20
    group_b = [[0.0, 1.0, 0.0]] * 20
    outlier = [[-1.0, 0.0, 0.0]]
    vectors = group_a + group_b + outlier
    previous = [[1.0, 0.0, 0.0]]

    assert warm_start_centres(previous, vectors, 2)[1] == [-1.0, 0.0, 0.0]
    assert split_start_centres(previous, vectors, 2)[1] == [0.0, 1.0, 0.0]
    assert split_start_centres(previous, vectors, 1) == previous


def test_warm_start_centres_seeds_extra_centres_at_the_farthest_points():
    pytest.importorskip("numpy")
    from src.session_analysis.fit import warm_start_centres

    previous = [[1.0, 0.0]]
    vectors = [[0.9, 0.1], [0.0, 1.0], [-1.0, 0.0], [-0.9, -0.1]]
    centres = warm_start_centres(previous, vectors, 3)
    assert centres[0] == [1.0, 0.0]
    assert centres[1] == [-1.0, 0.0]
    assert centres[2] == pytest.approx([0.0, 1.0])
