import os
import secrets
import string
import sys
from pathlib import Path


def main() -> None:
    path, var = sys.argv[1], sys.argv[2]
    length = int(sys.argv[3]) if len(sys.argv) > 3 else 24
    if length < 12:
        sys.exit(f"password length must be at least 12, got {length}")
    alphabet = string.ascii_letters + string.digits + "!@#%^*-_=+"
    while True:
        pw = "".join(secrets.choice(alphabet) for _ in range(length))
        if all(any(f(c) for c in pw) for f in (str.islower, str.isupper, str.isdigit, lambda c: not c.isalnum())):
            break
    old = Path(path).read_text().splitlines() if os.path.exists(path) else []
    lines = [line for line in old if not line.startswith(f"{var}=")] + [f"{var}={pw}"]
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write("\n".join(lines) + "\n")
    print(f"{var} written to {path}")


if __name__ == "__main__":
    main()
