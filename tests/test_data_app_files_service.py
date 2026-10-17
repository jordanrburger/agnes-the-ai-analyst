from __future__ import annotations

import threading

from src.data_apps import files_service


def test_path_lock_blocks_a_second_acquirer_until_the_first_releases():
    from app.coordination.factory import reset_coordination_for_tests

    reset_coordination_for_tests()
    holder_acquired = threading.Event()
    release_holder = threading.Event()
    second_acquired = threading.Event()

    def holder() -> None:
        with files_service._path_lock("app_1", "shared.png"):
            holder_acquired.set()
            release_holder.wait(timeout=5)

    def second() -> None:
        with files_service._path_lock("app_1", "shared.png"):
            second_acquired.set()

    t1 = threading.Thread(target=holder)
    t1.start()
    assert holder_acquired.wait(timeout=5)

    t2 = threading.Thread(target=second)
    t2.start()
    t2.join(timeout=0.5)
    assert not second_acquired.is_set()

    release_holder.set()
    t1.join(timeout=5)
    t2.join(timeout=5)
    assert second_acquired.is_set()
    reset_coordination_for_tests()
