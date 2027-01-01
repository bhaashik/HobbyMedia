"""Linux-only offline subprocess launcher for local acoustic inference.

This installs a seccomp filter before loading model code. It refuses to launch
if the filter cannot be installed or a network socket can still be created.
The filter is inherited by all descendants (including FFmpeg).
"""
import ctypes
import ctypes.util
import errno
import os
import socket
import sys


def restrict_network():
    if sys.platform != "linux":
        raise RuntimeError("The seccomp offline launcher requires Linux")
    lib = ctypes.util.find_library("seccomp")
    if not lib:
        raise RuntimeError("libseccomp is required")
    seccomp = ctypes.CDLL(lib, use_errno=True)
    seccomp.seccomp_init.restype = ctypes.c_void_p
    seccomp.seccomp_init.argtypes = [ctypes.c_uint32]
    seccomp.seccomp_syscall_resolve_name.restype = ctypes.c_int
    seccomp.seccomp_syscall_resolve_name.argtypes = [ctypes.c_char_p]
    seccomp.seccomp_rule_add.restype = ctypes.c_int
    seccomp.seccomp_rule_add.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int, ctypes.c_uint]
    seccomp.seccomp_load.restype = ctypes.c_int
    seccomp.seccomp_load.argtypes = [ctypes.c_void_p]
    seccomp.seccomp_release.argtypes = [ctypes.c_void_p]

    # SCMP_ACT_ALLOW; SCMP_ACT_ERRNO(EPERM).
    allow, deny = 0x7fff0000, 0x00050000 | errno.EPERM
    ctx = seccomp.seccomp_init(allow)
    if not ctx:
        raise RuntimeError("Could not initialize seccomp")
    try:
        for name in ("socket","socketpair","connect","sendto","sendmsg","sendmmsg","io_uring_setup"):
            nr = seccomp.seccomp_syscall_resolve_name(name.encode())
            if nr < 0:
                if name in ("socket", "connect"):
                    raise RuntimeError(f"Required syscall unresolved: {name}")
                continue
            rc = seccomp.seccomp_rule_add(ctx, deny, nr, 0)
            if rc:
                raise RuntimeError(f"Could not deny syscall {name}: {rc}")
        rc = seccomp.seccomp_load(ctx)
        if rc:
            raise RuntimeError(f"Could not install network restriction: {rc}")
    finally:
        seccomp.seccomp_release(ctx)

    for family in (socket.AF_INET, socket.AF_INET6):
        try:
            s = socket.socket(family, socket.SOCK_STREAM)
        except OSError as exc:
            if exc.errno != errno.EPERM:
                raise RuntimeError("Unexpected network isolation error") from exc
        else:
            s.close()
            raise RuntimeError("Network socket creation was not denied")


def main():
    if len(sys.argv) < 2:
        raise SystemExit("Usage: python -m hobby_media.offline_exec COMMAND [ARGS...]")
    restrict_network()
    print("Offline launcher: IPv4 and IPv6 sockets denied; filter inherited by command.", flush=True)
    os.execvp(sys.argv[1],sys.argv[1:])


if __name__ == "__main__":
    main()
