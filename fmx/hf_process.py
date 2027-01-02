"""Own just one opt-in HyperFrames render tree, including after the CLI exits."""

import os
import signal
import subprocess
import sys
from contextlib import contextmanager

from . import media


@contextmanager
def windows_job():
    import ctypes as c
    from ctypes import wintypes as w

    class BasicLimits(c.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", c.c_int64),
            ("PerJobUserTimeLimit", c.c_int64),
            ("LimitFlags", w.DWORD),
            ("MinimumWorkingSetSize", c.c_size_t),
            ("MaximumWorkingSetSize", c.c_size_t),
            ("ActiveProcessLimit", w.DWORD),
            ("Affinity", c.c_size_t),
            ("PriorityClass", w.DWORD),
            ("SchedulingClass", w.DWORD),
        ]

    class ExtendedLimits(c.Structure):
        _fields_ = [
            ("BasicLimitInformation", BasicLimits),
            ("IoInfo", c.c_uint64 * 6),
            ("MemoryLimitsAndPeaks", c.c_size_t * 4),
        ]

    kernel = c.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateJobObjectW
    create.argtypes = (c.c_void_p, w.LPCWSTR)
    create.restype = w.HANDLE
    configure = kernel.SetInformationJobObject
    configure.argtypes = (w.HANDLE, c.c_int, c.POINTER(ExtendedLimits), w.DWORD)
    assign = kernel.AssignProcessToJobObject
    assign.argtypes = (w.HANDLE, w.HANDLE)
    close = kernel.CloseHandle
    close.argtypes = (w.HANDLE,)

    # Anonymous, non-inheritable handle. The editor is its sole owner.
    job = create(None, None)
    if not job:
        raise c.WinError(c.get_last_error())
    try:
        limits = ExtendedLimits()
        limits.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not configure(job, 9, c.byref(limits), c.sizeof(limits)):  # JobObjectExtendedLimitInformation
            raise c.WinError(c.get_last_error())

        def attach(proc):
            # Use the original Popen handle, never a PID lookup.
            if not assign(job, int(proc._handle)):
                raise c.WinError(c.get_last_error())

        yield attach
    finally:
        if not close(job):
            raise c.WinError(c.get_last_error())


# The bootstrap cannot start the CLI until the editor has assigned it to the job.
# Pass command arguments as argv, never as source text or a shell command.
_GATE = """
import subprocess, sys
if sys.stdin.buffer.read(1) != b'1':
    sys.exit(1)
sys.exit(subprocess.call(sys.argv[1:], stdin=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW))
"""


@contextmanager
def owned_process(command, folder, env):
    options = dict(cwd=folder, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if os.name == "nt":
        # A venv redirector could start another process before job assignment.
        launcher = [sys._base_executable, "-I", "-S", "-c", _GATE, *command]
        with subprocess.Popen(
            launcher, stdin=subprocess.PIPE, creationflags=media.FLAGS, **options
        ) as proc:
            with windows_job() as attach:
                try:
                    attach(proc)
                    proc.stdin.write(b"1")
                    proc.stdin.close()
                except BaseException:
                    proc.kill()
                    raise
                yield proc, lambda: proc.poll() is not None
    else:
        # Keep the leader unreaped until the group has been signalled. Its ID
        # cannot be recycled between seeing its exit and killing the survivors.
        with subprocess.Popen(command, stdin=subprocess.DEVNULL, start_new_session=True, **options) as proc:

            def exited():
                return os.waitid(os.P_PID, proc.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT) is not None

            try:
                yield proc, exited
            finally:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
