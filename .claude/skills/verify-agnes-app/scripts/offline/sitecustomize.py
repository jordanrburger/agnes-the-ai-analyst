import errno
import ipaddress
import os
import socket
import time

_LOG = os.environ.get("AGNES_VERIFY_OFFLINE_LOG", "")
_ARMED = os.environ.get("AGNES_VERIFY_OFFLINE_ARMED", "")


def _is_local(host: object) -> bool:
    if host is None:
        return True
    if isinstance(host, bytes):
        host = host.decode("ascii", "replace")
    name = str(host).strip("[]").rstrip(".").lower()
    if name in ("", "localhost") or name.endswith(".localhost"):
        return True
    try:
        address = ipaddress.ip_address(name.split("%", 1)[0])
    except ValueError:
        return False
    mapped = getattr(address, "ipv4_mapped", None)
    return address.is_loopback or bool(mapped and mapped.is_loopback)


def _record(line: str) -> None:
    if not _LOG:
        return
    try:
        with open(_LOG, "a", encoding="utf-8") as log:
            log.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S')} pid={os.getpid()} {line}\n")
    except OSError:
        pass


def _refuse(how: str, host: object, port: object) -> None:
    _record(f"refused {how} {host}:{port}")
    message = f"agnes-verify offline: {how} of {host}:{port} refused"
    if how == "lookup":
        raise socket.gaierror(socket.EAI_NONAME, message)
    raise OSError(errno.ENETUNREACH, message)


_real_getaddrinfo = socket.getaddrinfo
_real_gethostbyname = socket.gethostbyname
_real_gethostbyname_ex = socket.gethostbyname_ex
_real_connect = socket.socket.connect
_real_connect_ex = socket.socket.connect_ex
_real_sendto = socket.socket.sendto
_real_sendmsg = socket.socket.sendmsg


def _getaddrinfo(host, port, *args, **kwargs):
    if not _is_local(host):
        _refuse("lookup", host, port)
    return _real_getaddrinfo(host, port, *args, **kwargs)


def _gethostbyname(host):
    if not _is_local(host):
        _refuse("lookup", host, "")
    return _real_gethostbyname(host)


def _gethostbyname_ex(host):
    if not _is_local(host):
        _refuse("lookup", host, "")
    return _real_gethostbyname_ex(host)


def _check(sock: socket.socket, address: object) -> None:
    if sock.family in (socket.AF_INET, socket.AF_INET6) and isinstance(address, tuple) and address:
        if not _is_local(address[0]):
            _refuse("connect", address[0], address[1] if len(address) > 1 else "")


def _connect(self, address):
    _check(self, address)
    return _real_connect(self, address)


def _connect_ex(self, address):
    _check(self, address)
    return _real_connect_ex(self, address)


def _sendto(self, data, *rest):
    if rest:
        _check(self, rest[-1])
    return _real_sendto(self, data, *rest)


def _sendmsg(self, buffers, *rest):
    if len(rest) >= 3:
        _check(self, rest[2])
    return _real_sendmsg(self, buffers, *rest)


socket.getaddrinfo = _getaddrinfo
socket.gethostbyname = _gethostbyname
socket.gethostbyname_ex = _gethostbyname_ex
socket.socket.connect = _connect
socket.socket.connect_ex = _connect_ex
socket.socket.sendto = _sendto
socket.socket.sendmsg = _sendmsg

if _ARMED:
    try:
        with open(_ARMED, "a", encoding="utf-8") as armed:
            armed.write(f"{os.getpid()}\n")
    except OSError:
        pass
