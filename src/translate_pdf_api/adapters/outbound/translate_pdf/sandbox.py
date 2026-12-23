"""Isolation of the processes that parse PDFs, with the kernel's Landlock.

An isolated process can't read or write any file but those it needs, so a hostile PDF
that takes it over finds no other user's PDF, no key and no home directory. Nor can it
look into other processes: the kernel would let it read the secrets of those of the same
user in /proc, but one with Landlock rules can only reach its own child processes.
"""

import ctypes
import errno
import os
import runpy
import stat
import struct
import sys
from collections.abc import Iterable, Iterator
from pathlib import Path

# The same numbers on every architecture.
_CREATE_RULESET = 444
_ADD_RULE = 445
_RESTRICT_SELF = 446
_GET_VERSION = 1
_PATH_RULE = 1
_NO_NEW_PRIVILEGES = 38

_EXECUTE = 1 << 0
_WRITE_FILE = 1 << 1
_READ_FILE = 1 << 2
_READ_FOLDER = 1 << 3
# Everything that the first version knows: the four above, and all ways to create and
# remove files and folders.
_FIRST_FILE_RIGHTS = (1 << 13) - 1
# Rights that came later, by version. Moving between folders, and emptying a file.
_LATER_FILE_RIGHTS = {2: 1 << 13, 3: 1 << 14}
_READ = _EXECUTE | _READ_FILE | _READ_FOLDER
# The kernel refuses rules with any other right for something that is not a folder.
_RIGHTS_OF_ONE_FILE = _EXECUTE | _WRITE_FILE | _READ_FILE | _LATER_FILE_RIGHTS[3]
_BIND_AND_CONNECT_TCP = 0b11
_NETWORK_VERSION = 4

# What Python, the PDF libraries and the OCR engines need of the system. None of it is
# private. The entries of other processes in /proc are guarded as said above.
_SYSTEM = ("/usr", "/lib", "/lib64", "/bin", "/etc", "/proc", "/sys", "/dev/urandom")
# Often a link to somewhere else, which has to be allowed on its own.
_NAME_SERVERS = "/etc/resolv.conf"
# Variables that name files of the tools.
_TOOL_FILES = ("TESSDATA_PREFIX", "SSL_CERT_FILE")
_NULL_DEVICE = Path("/dev/null")
# With the shared memory for the locks of the SDK's OCR workers.
_DEVICES = Path("/dev")


class _Ruleset(ctypes.Structure):
    """What is denied unless a rule allows it. No rule allows any network."""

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


def isolate(
    *, network: bool, readable: Iterable[Path] = (), writable: Iterable[Path] = ()
) -> None:
    """Cut this process off from other processes, files and, unless needed, TCP.

    It keeps its working directory, the given files and folders, and what Python and its
    libraries need, which it can only read. Only this thread and those that it starts later are
    isolated, so it has to come before the import of any large library.

    Does nothing on a kernel without Landlock, which the server warns about.
    """
    version = landlock_version()
    if version == 0:
        return
    deny_network = not network and version >= _NETWORK_VERSION
    file_rights = _FIRST_FILE_RIGHTS
    for since, right in _LATER_FILE_RIGHTS.items():
        if version >= since:
            file_rights |= right
    ruleset = _Ruleset(file_rights, _BIND_AND_CONNECT_TCP if deny_network else 0)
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
        for path in (*_runtime_files(), *readable):
            _allow(descriptor, path, _READ)
        for path in (Path.cwd(), _NULL_DEVICE, *writable):
            _allow(descriptor, path, file_rights)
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


def _runtime_files() -> Iterator[Path]:
    """Return what every process needs to read, whether it exists here or not."""
    yield from map(Path, (*_SYSTEM, sys.prefix, sys.base_prefix))
    yield Path(_NAME_SERVERS).resolve()
    # The folder that holds this package. It is not in the environment in development.
    yield Path(__file__).parents[4]
    for name in _TOOL_FILES:
        if value := os.environ.get(name):
            yield Path(value).resolve()


def _allow(ruleset: int, path: Path, rights: int) -> None:
    """Allow something with a file, or with a folder and all in it."""
    try:
        target = os.open(path, os.O_PATH | os.O_CLOEXEC)
    except FileNotFoundError:
        return
    try:
        if not stat.S_ISDIR(os.fstat(target).st_mode):
            rights &= _RIGHTS_OF_ONE_FILE
        if _libc.syscall(
            ctypes.c_long(_ADD_RULE),
            ctypes.c_int(ruleset),
            ctypes.c_int(_PATH_RULE),
            # Without the gap that a C structure would have at its end.
            ctypes.c_char_p(struct.pack("=Qi", rights, target)),
            ctypes.c_uint32(0),
        ):
            raise _error()
    finally:
        os.close(target)


def _error() -> OSError:
    number = ctypes.get_errno()
    return OSError(number, os.strerror(number))


def main() -> None:
    """Isolate this process, all but its network, and run the module it is given.

    For the modules that load the whole SDK. Its libraries start threads while they are
    imported, and those would not be isolated by a call from the module itself.
    """
    isolate(network=True, writable=[_DEVICES])
    runpy.run_module(sys.argv[1], run_name="__main__", alter_sys=True)


if __name__ == "__main__":
    main()
