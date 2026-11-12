from __future__ import annotations

import pytest

from src.session_telemetry.folder import folder_counts, folder_fingerprint, parse_fingerprint


@pytest.mark.parametrize(
    ("one", "other"),
    [
        ("/Users/a/Projects/repo", "/Users/a/Projects/repo/"),
        ("C:\\Users\\A\\Repo", "c:/users/a/repo/"),
        ("C:\\", "c:/"),
        ("\\\\Server\\Share\\Repo\\", "//server/share/repo"),
        ("/", "//"),
    ],
)
def test_one_folder_written_two_ways_has_one_fingerprint(one, other):
    assert folder_fingerprint(one) == folder_fingerprint(other)
    assert parse_fingerprint(folder_fingerprint(one)) == folder_fingerprint(one)


def test_posix_case_and_non_ascii_letters_are_kept():
    assert folder_fingerprint("/Users/a/Repo") != folder_fingerprint("/users/a/repo")
    assert folder_fingerprint("C:\\Projekty\\Ě") != folder_fingerprint("C:\\Projekty\\ě")
    assert folder_fingerprint("/Users/a/Projects/ěx") == "bf0f17c467ab06aa96c7059ea044e7e7"


def test_counts_merge_sent_and_uploaded_folders_and_reject_bad_headers():
    sent = folder_fingerprint("/repo")
    sessions = [("s1", sent, True), ("s2", None, True), ("s4", None, True), ("s5", None, False)]
    cwds = [("s2", "/repo/"), ("s2", "/other"), ("s5", "/older"), ("s9", "/elsewhere")]
    assert folder_counts(sessions, cwds) == (3, 2)
    assert parse_fingerprint("Unknown") is None and parse_fingerprint(sent.upper()) is None
