from src.corporate_memory.remark_sort import parse_placement


def test_a_named_table_outside_the_registry_stays_an_existing_table_as_named():
    p = parse_placement(
        {"place": "brief", "subject_kind": "existing_table", "subject": " `payroll_monthly` ", "states_rule": False, "reason": "r"},
        tables={"employee_snapshot"},
    )
    assert (p.place, p.subject_kind, p.subject) == ("brief", "existing_table", "payroll_monthly")


def test_an_unknown_place_or_a_brief_without_subject_is_no_placement():
    assert parse_placement({"place": "later", "reason": "r"}, tables=set()) is None
    assert parse_placement({"place": "brief", "subject_kind": "access", "subject": " ", "reason": "r"}, tables=set()) is None


def test_table_subjects_are_matched_case_and_spacing_insensitively():
    p = parse_placement(
        {"place": "brief", "subject_kind": "existing_table", "subject": "Employee Snapshot", "states_rule": True, "reason": "r"},
        tables={"employee_snapshot"},
    )
    assert (p.subject, p.states_rule) == ("employee_snapshot", True)
