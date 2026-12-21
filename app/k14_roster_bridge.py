"""Bounded, persistent, read-only pyzk bridge.

Keep the interpreter warm, not the device connection. One request owns one
device session and emits the verified roster before downloading attendance.
No fingerprint templates, passwords or cards are saved or transmitted.
"""
from __future__ import annotations

import contextlib
import json
import queue
import re
import subprocess
import sys
import threading
import time
from pathlib import Path


class ReaderFailure(RuntimeError):
    """Safe operational error (never include SDK data or exception text)."""


def serve(stdin, stdout, read=None):
    if read is None:
        from app.k14_poller import read_device_names
        read = read_device_names

    def emit(value):
        print(json.dumps(value, ensure_ascii=True), file=stdout, flush=True)

    for line in stdin:
        try:
            req = json.loads(line)
            with contextlib.redirect_stdout(sys.stderr):
                read(
                    req["host"], int(req["port"]), bool(req["udp"]), None,
                    timeout=5, skip_ping=True, snapshot=True,
                    live_options=req["live"],
                    roster_callback=lambda snapshot: emit({"phase": "roster", "snapshot": snapshot}),
                    attendance_callback=lambda live: emit({"phase": "attendance", "live": live}),
                )
            emit({"phase": "done"})
        except Exception as exc:
            # pyzk may emit employee data in diagnostic messages. Only the
            # exception class is sent, and stderr stays out of app logs.
            kind = type(exc).__name__
            emit({"phase": "error", "kind": kind if re.fullmatch(r"[A-Za-z0-9_]{1,80}",kind) else "SDKError"})


class RosterBridge:
    def __init__(self):
        self.process = None
        self.inbox = None
        self.reader = None
        self.interpreter = None
        self.usable = False

    def close(self):
        proc = self.process
        reader = self.reader
        self.usable = False
        if proc is None:
            return
        # Terminate a timed-out request before accepting another; never
        # leave two device readers running at the same time.
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=2)
        except (OSError,subprocess.SubprocessError) as exc:
            if proc.poll() is None:
                # Keep the reference so the next request cannot launch a
                # second SDK process while this one is still alive.
                raise ReaderFailure("Previous device reader is still stopping.") from exc
        self.process = self.inbox = self.reader = self.interpreter = None
        for stream in (proc.stdin,proc.stdout):
            if stream is not None:
                try:
                    stream.close()
                except (OSError,ValueError):
                    pass
        if reader is not None:
            reader.join(timeout=1)

    def _start(self, python):
        python = str(python)
        if self.usable and self.process is not None and self.process.poll() is None and self.interpreter == python:
            return
        self.close()
        proc = subprocess.Popen(
            [python,"-u","-m","app.k14_roster_bridge"],
            cwd=Path(__file__).resolve().parents[1],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, encoding="utf-8", errors="replace", bufsize=1,
            creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0),
        )
        inbox = queue.Queue()

        def drain():
            try:
                for line in proc.stdout:
                    try:
                        frame = json.loads(line)
                    except (ValueError,TypeError):
                        continue
                    if isinstance(frame,dict):
                        inbox.put(frame)
            except (OSError,ValueError):
                pass
            finally:
                inbox.put(None)

        self.process,self.inbox,self.interpreter = proc,inbox,python
        self.reader = threading.Thread(target=drain,name="k14-reader-output",daemon=True)
        self.reader.start()
        self.usable = True

    def exchange(self, python, host, port, udp, options, *, timeout=12):
        """Yield the roster and attendance immediately, then session completion.

        The website owns serialization with its roster lock. A request that
        times out, fails or is abandoned closes the bridge before retry.
        """
        completed = False
        try:
            self._start(python)
            proc,inbox = self.process,self.inbox
            deadline = time.monotonic()+timeout
            try:
                proc.stdin.write(json.dumps({"host":host,"port":port,"udp":udp,"live":options})+"\n")
                proc.stdin.flush()
            except (OSError,ValueError) as exc:
                raise ReaderFailure("Device reader could not accept a request.") from exc
            seen_roster = seen_attendance = False
            while True:
                try:
                    frame = inbox.get(timeout=max(0,deadline-time.monotonic()))
                except queue.Empty as exc:
                    raise ReaderFailure("Device read timed out.") from exc
                if frame is None:
                    raise ReaderFailure("Device reader stopped before completing the request.")
                phase = frame.get("phase")
                if phase == "roster" and not seen_roster:
                    seen_roster = True
                    yield frame
                elif phase == "attendance" and seen_roster and not seen_attendance and options is not None:
                    seen_attendance = True
                    yield frame
                elif phase == "done" and seen_roster and (options is None or seen_attendance):
                    completed = True
                    yield frame
                    return
                elif phase == "error":
                    kind = frame.get("kind","SDKError")
                    if not isinstance(kind,str) or not re.fullmatch(r"[A-Za-z0-9_]{1,80}",kind):
                        kind = "SDKError"
                    raise ReaderFailure("Device read failed ("+kind+").")
                else:
                    raise ReaderFailure("Invalid device reader response.")
        finally:
            if not completed:
                self.close()


if __name__ == "__main__":
    serve(sys.stdin,sys.stdout)
