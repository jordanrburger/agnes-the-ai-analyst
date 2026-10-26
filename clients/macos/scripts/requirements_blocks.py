import re
import sys


def blocks(path):
    result = []
    current = []
    with open(path, encoding="utf-8") as handle:
        for line in handle.read().splitlines():
            if not line.strip() or line.startswith("#"):
                continue
            if line[0] in " \t":
                current.append(line)
                continue
            if current:
                result.append(current)
            current = [line]
    if current:
        result.append(current)
    return result


def name_of(block):
    return re.split(r"[=;\s\[<>!~]", block[0], maxsplit=1)[0].lower().replace("_", "-")


def main():
    command, source, destination, *names = sys.argv[1:]
    wanted = {name.lower().replace("_", "-") for name in names}
    if command == "drop":
        selected = [block for block in blocks(source) if name_of(block) not in wanted]
    elif command == "pick":
        selected = [block for block in blocks(source) if name_of(block) in wanted]
        missing = wanted - {name_of(block) for block in selected}
        if missing:
            sys.exit("error: not resolved: " + ", ".join(sorted(missing)))
    else:
        sys.exit("usage: requirements_blocks.py drop|pick SOURCE DESTINATION NAME...")
    mode = "a" if command == "pick" else "w"
    with open(destination, mode, encoding="utf-8") as handle:
        handle.writelines("\n".join(block) + "\n" for block in selected)


main()
