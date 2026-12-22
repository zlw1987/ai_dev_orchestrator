"""Confined launcher for Workspace Mode commands (WS-A17, Windows only).

Usage (AIDO builds this argv; nothing else should):

    python -I -m ai_dev_orchestrator.agent.lowil --tmp <dir> -- <executable> [args...]

It starts ``<executable> args...`` with a duplicate of the caller's own token
lowered to the **Low mandatory integrity level**, inside a Windows **job
object** with ``JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`` and no breakaway, waits
for it, and exits with its exit code. Standard output and error are the
launcher's own handles (inherited), standard input is ``NUL``, ``TEMP``/``TMP``
point at ``<dir>``, and the working directory is the launcher's.

What Windows then enforces (not AIDO's policy):

* **writes**: a Low-integrity process cannot write to, create in, delete from
  or change any file, directory or registry key whose integrity label is Medium
  or higher -- which is every ordinary user file and folder that carries no
  explicit Low label. AIDO labels only its disposable copy and the ``--tmp``
  directory Low. This is integrity-level write protection, not directory
  isolation: objects outside the copy that accept Low-integrity writes stay
  writable (``AppData\\LocalLow``, other Low-labelled directories including the
  copies of other confined runs, volumes without integrity labels such as
  FAT/exFAT, and whatever another program does on the command's behalf).
* **lifetime**: every process the command starts is in the job; when the
  command's main process ends and the launcher exits, or when the launcher
  itself is killed (AIDO's timeout), Windows terminates every process still in
  the job.

What it does NOT do: it does not stop reads (a Low process can read most files
the user can), and it does not stop network access. It needs no administrator
rights, no service and no separate account.
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
from ctypes import wintypes as wt

LOW_INTEGRITY_SID = "S-1-16-4096"


def _check(ok, what: str):
    if not ok:
        err = ctypes.get_last_error()
        raise OSError(err, f"{what} failed (Windows error {err})")
    return ok


class _SidAndAttributes(ctypes.Structure):
    _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", wt.DWORD)]


class _TokenMandatoryLabel(ctypes.Structure):
    _fields_ = [("Label", _SidAndAttributes)]


class _StartupInfo(ctypes.Structure):
    _fields_ = [("cb", wt.DWORD), ("lpReserved", wt.LPWSTR), ("lpDesktop", wt.LPWSTR), ("lpTitle", wt.LPWSTR),
                ("dwX", wt.DWORD), ("dwY", wt.DWORD), ("dwXSize", wt.DWORD), ("dwYSize", wt.DWORD),
                ("dwXCountChars", wt.DWORD), ("dwYCountChars", wt.DWORD), ("dwFillAttribute", wt.DWORD),
                ("dwFlags", wt.DWORD), ("wShowWindow", wt.WORD), ("cbReserved2", wt.WORD),
                ("lpReserved2", ctypes.c_void_p), ("hStdInput", wt.HANDLE), ("hStdOutput", wt.HANDLE),
                ("hStdError", wt.HANDLE)]


class _ProcessInformation(ctypes.Structure):
    _fields_ = [("hProcess", wt.HANDLE), ("hThread", wt.HANDLE), ("dwProcessId", wt.DWORD), ("dwThreadId", wt.DWORD)]


class _BasicLimit(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wt.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wt.DWORD),
                ("Affinity", ctypes.c_size_t), ("PriorityClass", wt.DWORD), ("SchedulingClass", wt.DWORD)]


class _IoCounters(ctypes.Structure):
    _fields_ = [(n, ctypes.c_uint64) for n in ("ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                                               "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]


class _ExtendedLimit(ctypes.Structure):
    _fields_ = [("BasicLimitInformation", _BasicLimit), ("IoInfo", _IoCounters),
                ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]


def run_low(argv: list[str], *, tmp_dir: str) -> int:
    """Run ``argv`` at Low integrity in a kill-on-close job; return its exit code."""
    import msvcrt

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    adv = ctypes.WinDLL("advapi32", use_last_error=True)
    k32.GetCurrentProcess.restype = wt.HANDLE
    k32.CreateJobObjectW.restype = wt.HANDLE
    k32.CreateFileW.restype = wt.HANDLE
    H, P = wt.HANDLE, ctypes.c_void_p
    adv.OpenProcessToken.argtypes = [H, wt.DWORD, P]
    adv.DuplicateTokenEx.argtypes = [H, wt.DWORD, P, ctypes.c_int, ctypes.c_int, P]
    adv.ConvertStringSidToSidW.argtypes = [wt.LPCWSTR, P]
    adv.GetLengthSid.argtypes = [P]
    adv.SetTokenInformation.argtypes = [H, ctypes.c_int, P, wt.DWORD]
    k32.SetInformationJobObject.argtypes = [H, ctypes.c_int, P, wt.DWORD]
    k32.SetHandleInformation.argtypes = [H, wt.DWORD, wt.DWORD]
    k32.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, P, wt.DWORD, wt.DWORD, H]
    k32.AssignProcessToJobObject.argtypes = [H, H]
    k32.TerminateProcess.argtypes = [H, wt.UINT]
    k32.ResumeThread.argtypes = [H]
    k32.WaitForSingleObject.argtypes = [H, wt.DWORD]
    k32.GetExitCodeProcess.argtypes = [H, P]
    k32.CloseHandle.argtypes = [H]
    adv.CreateProcessAsUserW.argtypes = [wt.HANDLE, wt.LPCWSTR, wt.LPWSTR, ctypes.c_void_p, ctypes.c_void_p, wt.BOOL,
                                         wt.DWORD, ctypes.c_void_p, wt.LPCWSTR, ctypes.c_void_p, ctypes.c_void_p]

    token, low = wt.HANDLE(), wt.HANDLE()
    _check(adv.OpenProcessToken(k32.GetCurrentProcess(), 0x0001 | 0x0002 | 0x0008 | 0x0080, ctypes.byref(token)),
           "OpenProcessToken")
    _check(adv.DuplicateTokenEx(token, 0x02000000, None, 2, 1, ctypes.byref(low)), "DuplicateTokenEx")
    sid = ctypes.c_void_p()
    _check(adv.ConvertStringSidToSidW(LOW_INTEGRITY_SID, ctypes.byref(sid)), "ConvertStringSidToSidW")
    label = _TokenMandatoryLabel(_SidAndAttributes(sid, 0x20))  # SE_GROUP_INTEGRITY
    size = ctypes.sizeof(label) + adv.GetLengthSid(sid)
    _check(adv.SetTokenInformation(low, 25, ctypes.byref(label), size), "SetTokenInformation(TokenIntegrityLevel)")

    job = _check(k32.CreateJobObjectW(None, None), "CreateJobObjectW")
    info = _ExtendedLimit()
    info.BasicLimitInformation.LimitFlags = 0x2000  # KILL_ON_JOB_CLOSE (no BREAKAWAY_OK)
    _check(k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)), "SetInformationJobObject")

    def inheritable(fd: int) -> int:
        h = msvcrt.get_osfhandle(fd)
        _check(k32.SetHandleInformation(wt.HANDLE(h), 1, 1), "SetHandleInformation")
        return h

    nul = _check(k32.CreateFileW("NUL", 0x80000000, 3, None, 3, 0, None), "CreateFileW(NUL)")
    _check(k32.SetHandleInformation(wt.HANDLE(nul), 1, 1), "SetHandleInformation(NUL)")
    si = _StartupInfo()
    si.cb = ctypes.sizeof(si)
    si.dwFlags = 0x100  # STARTF_USESTDHANDLES
    si.hStdInput = nul
    si.hStdOutput = inheritable(sys.stdout.fileno())
    si.hStdError = inheritable(sys.stderr.fileno())
    pi = _ProcessInformation()
    os.environ["TEMP"] = os.environ["TMP"] = tmp_dir
    cmdline = ctypes.create_unicode_buffer(subprocess.list2cmdline(argv))
    flags = 0x00000004 | 0x08000000  # CREATE_SUSPENDED | CREATE_NO_WINDOW
    _check(adv.CreateProcessAsUserW(low, None, cmdline, None, None, True, flags, None, os.getcwd(),
                                    ctypes.byref(si), ctypes.byref(pi)), "CreateProcessAsUserW")
    if not k32.AssignProcessToJobObject(job, pi.hProcess):
        err = ctypes.get_last_error()
        k32.TerminateProcess(pi.hProcess, 1)
        raise OSError(err, f"AssignProcessToJobObject failed (Windows error {err}); nothing ran")
    k32.ResumeThread(pi.hThread)
    k32.WaitForSingleObject(pi.hProcess, 0xFFFFFFFF)
    code = wt.DWORD()
    k32.GetExitCodeProcess(pi.hProcess, ctypes.byref(code))
    k32.CloseHandle(pi.hThread)
    k32.CloseHandle(pi.hProcess)
    k32.CloseHandle(job)  # kill-on-close: every process the command left behind ends here
    return code.value


def main(argv: list[str]) -> int:
    if len(argv) < 4 or argv[0] != "--tmp" or argv[2] != "--":
        sys.stderr.write("usage: python -I -m ai_dev_orchestrator.agent.lowil --tmp <dir> -- <executable> [args...]\n")
        return 125
    sys.stdout.flush()
    try:
        return run_low(argv[3:], tmp_dir=argv[1])
    except OSError as exc:
        sys.stderr.write(f"AIDO confined launch failed: {exc}\n")
        return 126


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
