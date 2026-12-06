import time


class PhaseClock:
    def __init__(self, enabled: bool = True) -> None:
        self.enabled = enabled
        self.start = time.perf_counter()
        self.last = self.start
        self.marks: list[tuple[str, float]] = []

    def lap(self, name: str) -> None:
        if not self.enabled:
            return
        now = time.perf_counter()
        self.marks.append((name, now - self.last))
        self.last = now

    def span(self, name: str, since: float) -> None:
        if not self.enabled:
            return
        self.marks.append((name, time.perf_counter() - since))

    def header(self) -> str | None:
        if not self.enabled:
            return None
        marks = [*self.marks, ("handler_total", time.perf_counter() - self.start)]
        return ", ".join(f"{name};dur={seconds * 1000:.1f}" for name, seconds in marks)
