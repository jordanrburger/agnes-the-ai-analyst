import asyncio
import os
import signal


async def wait_until(predicate, timeout=5):
    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(0.01)


def process_ended(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


def stop_child(pid):
    try:
        os.kill(pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def write_waiting_child(path, *, new_session=False):
    path.write_text(
        "import os,time,pathlib\n"
        + ("if os.fork(): os._exit(0)\nos.setsid()\nif os.fork(): os._exit(0)\n" if new_session else "")
        + "pathlib.Path('starting').write_text(str(os.getpid()))\n"
        "pathlib.Path('starting').rename('started')\n"
        "deadline = time.monotonic() + 30\n"
        "while not pathlib.Path('release').exists() and time.monotonic() < deadline:\n"
        "    time.sleep(0.01)\n"
        "pathlib.Path('late-effect').touch()\n"
    )
