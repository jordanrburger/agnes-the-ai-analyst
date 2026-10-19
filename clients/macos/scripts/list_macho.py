import os
import struct
import sys

THIN_MAGICS = {0xFEEDFACE, 0xFEEDFACF, 0xCEFAEDFE, 0xCFFAEDFE}
FAT_MAGICS = {0xCAFEBABE}
MAX_FAT_ARCHITECTURES = 30


def is_mach_o(path):
    with open(path, "rb") as handle:
        header = handle.read(8)
    if len(header) < 8:
        return False
    magic = struct.unpack(">I", header[:4])[0]
    if magic in THIN_MAGICS:
        return True
    if magic in FAT_MAGICS:
        count = struct.unpack(">I", header[4:8])[0]
        return 0 < count <= MAX_FAT_ARCHITECTURES
    return False


def main():
    root = sys.argv[1]
    for directory, _, names in os.walk(root):
        for name in names:
            path = os.path.join(directory, name)
            if os.path.islink(path) or not os.path.isfile(path):
                continue
            if is_mach_o(path):
                sys.stdout.buffer.write(os.fsencode(path) + b"\0")


main()
