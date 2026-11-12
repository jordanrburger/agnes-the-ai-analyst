from __future__ import annotations

import sys

EXIT_FAILED = 1


def _limit_address_space(memory_bytes: int) -> None:
    if memory_bytes <= 0:
        return
    import resource

    resource.setrlimit(resource.RLIMIT_AS, (memory_bytes, memory_bytes))


def main(argv: list[str]) -> int:
    path, memory_bytes, max_bytes = argv[1], int(argv[2]), int(argv[3])
    _limit_address_space(memory_bytes)
    from src.ingest.text_extract import extract_text

    try:
        data = extract_text(path).full_text.strip().encode("utf-8")
    except Exception as exc:  # noqa: BLE001
        sys.stderr.write(f"{type(exc).__name__}: {exc}")
        return EXIT_FAILED
    sys.stdout.buffer.write(data[: max_bytes + 1])
    sys.stdout.buffer.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
