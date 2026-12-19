"""Isolation of the processes that parse PDFs, with the kernel's Landlock.

A process that the kernel lets read another one of the same user finds that one's
secrets in /proc. One with Landlock rules can only reach its own child processes.
"""

import ctypes
import errno
import os

# The same numbers on every architecture.
_CREATE_RULESET = 444
_RESTRICT_SELF = 446
_GET_VERSION = 1
_NO_NEW_PRIVILEGES = 38

# A ruleset has to restrict something. Nothing here ever creates a block device.
_CREATE_BLOCK_DEVICE = 1 << 11
_BIND_AND_CONNECT_TCP = 0b11
_NETWORK_VERSION = 4


class _Ruleset(ctypes.Structure):
    """What is denied, as no rule allows any of it."""

    _fields_ = [("files", ctypes.c_uint64), ("network", ctypes.c_uint64)]


_libc = ctypes.CDLL(None, use_errno=True)
_libc.syscall.restype = ctypes.c_long


def landlock_version() -> int:
    """Return the version the kernel supports, or 0 when it has none."""
    version: int = _libc.syscall(
        ctypes.c_long(_CREATE_RULESET),
        None,
        ctypes.c_size_t(0),
        ctypes.c_uint32(_GET_VERSION),
    )
    if version >= 0:
        return version
    if ctypes.get_errno() in {errno.ENOSYS, errno.EOPNOTSUPP, errno.EPERM}:
        return 0
    raise _error()


def isolate(*, network: bool) -> None:
    """Cut this process off from all others, and from TCP unless it needs it.

    Does nothing on a kernel without Landlock, which the server warns about.
    """
    version = landlock_version()
    if version == 0:
        return
    deny_network = not network and version >= _NETWORK_VERSION
    ruleset = _Ruleset(
        _CREATE_BLOCK_DEVICE, _BIND_AND_CONNECT_TCP if deny_network else 0
    )
    # Older kernels only know the first field.
    size = ctypes.sizeof(ruleset) if deny_network else ctypes.sizeof(ctypes.c_uint64)
    descriptor: int = _libc.syscall(
        ctypes.c_long(_CREATE_RULESET),
        ctypes.byref(ruleset),
        ctypes.c_size_t(size),
        ctypes.c_uint32(0),
    )
    if descriptor < 0:
        raise _error()
    try:
        # The kernel asks for this first, so that no setuid program runs restricted.
        if _libc.prctl(_NO_NEW_PRIVILEGES, 1, 0, 0, 0) != 0:
            raise _error()
        if _libc.syscall(
            ctypes.c_long(_RESTRICT_SELF),
            ctypes.c_int(descriptor),
            ctypes.c_uint32(0),
        ):
            raise _error()
    finally:
        os.close(descriptor)


def _error() -> OSError:
    number = ctypes.get_errno()
    return OSError(number, os.strerror(number))
