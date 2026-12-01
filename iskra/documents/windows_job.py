"""Experimental Windows process resource supervisor."""

import os
import subprocess
import time


def run_windows_job(
    argv,
    *,
    cpu_seconds=2,
    timeout_seconds=5,
    memory_limit_bytes=128 * 1024 * 1024,
):
    if os.name != "nt":
        raise RuntimeError("Windows Job Objects required")

    if not argv or not os.path.isabs(argv[0]):
        raise ValueError("Absolute executable path required")

    if not 1 <= cpu_seconds <= 30:
        raise ValueError("Invalid CPU limit")

    if not 1 <= timeout_seconds <= 60:
        raise ValueError("Invalid timeout")

    if not 128 * 1024 * 1024 <= memory_limit_bytes <= 2 * 1024**3:
        raise ValueError("Invalid memory limit")

    import win32job
    import win32process
    import win32event
    import win32con

    job = win32job.CreateJobObject(None, "")
    hp = ht = None

    try:
        limits = win32job.QueryInformationJobObject(
            job, win32job.JobObjectExtendedLimitInformation
        )

        basic = limits["BasicLimitInformation"]

        basic["LimitFlags"] = (
            win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            | win32job.JOB_OBJECT_LIMIT_ACTIVE_PROCESS
            | win32job.JOB_OBJECT_LIMIT_PROCESS_MEMORY
        )

        basic["ActiveProcessLimit"] = 1
        limits["ProcessMemoryLimit"] = memory_limit_bytes

        win32job.SetInformationJobObject(
            job,
            win32job.JobObjectExtendedLimitInformation,
            limits,
        )

        hp, ht, pid, tid = win32process.CreateProcess(
            argv[0],
            subprocess.list2cmdline(argv),
            None,
            None,
            False,
            win32con.CREATE_SUSPENDED,
            None,
            None,
            win32process.STARTUPINFO(),
        )

        win32job.AssignProcessToJobObject(job, hp)

        if not win32job.IsProcessInJob(hp, job):
            raise RuntimeError("Job assignment failed")

        started = time.monotonic()

        if win32process.ResumeThread(ht) != 1:
            raise RuntimeError("Process resume failed")

        reason = "COMPLETED"

        while True:
            status = win32event.WaitForSingleObject(hp, 0)

            if status == 0:
                break

            if status != 258:
                raise RuntimeError("Unexpected process wait status")

            accounting = win32job.QueryInformationJobObject(
                job, win32job.JobObjectBasicAccountingInformation
            )

            cpu = (
                accounting["TotalUserTime"]
                + accounting["TotalKernelTime"]
            ) / 10_000_000

            if cpu >= cpu_seconds:
                reason = "CPU_LIMIT"
                win32job.TerminateJobObject(job, 99)
                break

            if time.monotonic() - started >= timeout_seconds:
                reason = "WALL_TIMEOUT"
                win32job.TerminateJobObject(job, 98)
                break

            time.sleep(0.05)

        if win32event.WaitForSingleObject(hp, 5000) != 0:
            raise RuntimeError("Process termination failed")

        accounting = win32job.QueryInformationJobObject(
            job, win32job.JobObjectBasicAccountingInformation
        )

        cpu = (
            accounting["TotalUserTime"]
            + accounting["TotalKernelTime"]
        ) / 10_000_000

        elapsed = time.monotonic() - started

        if reason == "COMPLETED":
            if cpu >= cpu_seconds:
                reason = "CPU_LIMIT"
            elif elapsed >= timeout_seconds:
                reason = "WALL_TIMEOUT"

        exit_code = win32process.GetExitCodeProcess(hp)

        return {
            "reason": reason,
            "exit_code": exit_code,
            "cpu_seconds": cpu,
            "wall_seconds": elapsed,
            "accepted": reason == "COMPLETED" and exit_code == 0,
        }

    finally:
        job.Close()

        if hp is not None:
            try:
                if win32event.WaitForSingleObject(hp, 0) != 0:
                    win32process.TerminateProcess(hp, 97)
                    win32event.WaitForSingleObject(hp, 5000)
            finally:
                hp.Close()

        if ht is not None:
            ht.Close()
