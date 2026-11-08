import pytest

from src.data_apps import autoscaling as a

POLICY = a.Policy()


def sig(**kw):
    base = {"running": True, "mem_used_pct": 50.0, "cpu_used_pct": 40.0, "views_7d": 10}
    base.update(kw)
    return a.Signals(**base)


@pytest.mark.parametrize(
    "size, crit, signals, policy, action, target, reason",
    [
        ("xsmall", 1, sig(oom_kills=1), POLICY, a.ACTION_SCALE_UP, "small", a.CLASS_MEMORY_PRESSURE),
        ("xsmall", 1, sig(mem_used_pct=92.0), POLICY, a.ACTION_SCALE_UP, "small", a.CLASS_MEMORY_PRESSURE),
        ("xsmall", 2, sig(mem_used_pct=92.0), POLICY, a.ACTION_NONE, None, "waiting_for_repeat_signal"),
        (
            "xsmall",
            2,
            sig(mem_used_pct=92.0, consecutive_pressure_runs=1),
            POLICY,
            a.ACTION_SCALE_UP,
            "small",
            a.CLASS_MEMORY_PRESSURE,
        ),
        (
            "xsmall",
            3,
            sig(mem_used_pct=92.0, consecutive_pressure_runs=1),
            POLICY,
            a.ACTION_NONE,
            None,
            "waiting_for_repeat_signal",
        ),
        (
            "small",
            3,
            sig(mem_used_pct=92.0, consecutive_pressure_runs=2),
            POLICY,
            a.ACTION_NEEDS_HUMAN,
            None,
            "ceiling_reached",
        ),
        ("medium", 2, sig(oom_kills=1), POLICY, a.ACTION_NEEDS_HUMAN, None, "ceiling_reached"),
        ("large", 1, sig(oom_kills=1), POLICY, a.ACTION_NEEDS_HUMAN, None, "at_largest_size"),
        ("small", 1, sig(oom_kills=1, seconds_since_last_resize=60.0), POLICY, a.ACTION_NONE, None, "cooldown_active"),
        ("small", 1, sig(oom_kills=1, resizes_today=2), POLICY, a.ACTION_NONE, None, "daily_cap_reached"),
        (
            "small",
            1,
            sig(oom_kills=1),
            a.Policy(instance_ceiling="small"),
            a.ACTION_NEEDS_HUMAN,
            None,
            "ceiling_reached",
        ),
        ("small", 1, sig(restarts=3), POLICY, a.ACTION_NEEDS_HUMAN, None, "crash_not_resource_related"),
        ("small", 1, sig(error_log_hits=4), POLICY, a.ACTION_NEEDS_HUMAN, None, "crash_not_resource_related"),
        ("custom", 1, sig(oom_kills=1), POLICY, a.ACTION_NONE, None, "custom_size"),
        ("small", 1, sig(oom_kills=1, deploying=True), POLICY, a.ACTION_NONE, None, "deploy_in_progress"),
        ("small", 1, sig(), POLICY, a.ACTION_NONE, None, a.CLASS_HEALTHY),
        ("small", 1, sig(views_7d=0), POLICY, a.ACTION_NONE, None, a.CLASS_IDLE),
        ("medium", 1, sig(mem_used_pct=10.0, cpu_used_pct=5.0), POLICY, a.ACTION_NONE, None, a.CLASS_OVERSIZED),
        (
            "medium",
            1,
            sig(mem_used_pct=10.0, cpu_used_pct=5.0, consecutive_oversized_runs=6),
            a.Policy(allow_scale_down=True),
            a.ACTION_SCALE_DOWN,
            "small",
            "oversized",
        ),
        (
            "medium",
            1,
            sig(mem_used_pct=10.0, cpu_used_pct=5.0, consecutive_oversized_runs=5),
            a.Policy(allow_scale_down=True),
            a.ACTION_NONE,
            None,
            "oversized",
        ),
        (
            "medium",
            3,
            sig(mem_used_pct=10.0, cpu_used_pct=5.0, consecutive_oversized_runs=2),
            a.Policy(allow_scale_down=True),
            a.ACTION_SCALE_DOWN,
            "small",
            "oversized",
        ),
        (
            "xsmall",
            1,
            sig(mem_used_pct=10.0, cpu_used_pct=5.0),
            a.Policy(allow_scale_down=True),
            a.ACTION_NONE,
            None,
            a.CLASS_OVERSIZED,
        ),
        ("xsmall", 9, sig(oom_kills=1), POLICY, a.ACTION_SCALE_UP, "small", a.CLASS_MEMORY_PRESSURE),
    ],
)
def test_decide(size, crit, signals, policy, action, target, reason):
    decision = a.decide(size, crit, signals, policy)
    assert decision.action == action
    assert decision.target_size == target
    assert decision.reason == reason
