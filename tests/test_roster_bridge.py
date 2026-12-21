"""The bridge protocol is tested using a fictional in-process SDK and a
synthetic child process, never a real terminal."""
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.k14_roster_bridge import RosterBridge, ReaderFailure, serve


class RosterBridgeTests(unittest.TestCase):
    def test_worker_flushes_roster_before_attendance(self):
        request={"host":"192.168.1.2","port":4370,"udp":False,"live":{"force":True}}
        wire=io.StringIO()
        def read(*args,**kwargs):
            kwargs["roster_callback"]({"ids":["20"],"rows":[["20","Test Person"]],"complete":True})
            self.assertEqual(json.loads(wire.getvalue())["phase"],"roster")
            kwargs["attendance_callback"]({"error":False,"rows":[]})
            self.assertEqual([json.loads(line)["phase"] for line in wire.getvalue().splitlines()],["roster","attendance"])
            return {"live":{"error":False,"rows":[]}}
        serve(io.StringIO(json.dumps(request)+"\n"),wire,read=read)
        self.assertEqual([json.loads(line)["phase"] for line in wire.getvalue().splitlines()],["roster","attendance","done"])

    def test_child_reused_and_recovered_after_slow_attendance(self):
        fake_source = '''
import datetime,time
from types import SimpleNamespace
class ZK:
    def __init__(self, host, **kwargs):
        self.host=host
    def connect(self):
        return self
    def disconnect(self):
        if self.host.endswith(".4"):
            time.sleep(10)
    def get_users(self):
        self.users=1
        self.records=1
        return [SimpleNamespace(user_id="20",name="Test Person")]
    def get_attendance(self):
        if self.host.endswith(".3"):
            time.sleep(10)
        return [SimpleNamespace(user_id="20",timestamp=datetime.datetime(2026,12,21,9),status=1,punch=0)]
'''
        bridge=RosterBridge()
        self.addCleanup(bridge.close)
        with tempfile.TemporaryDirectory() as folder:
            Path(folder,"zk.py").write_text(fake_source,encoding="utf-8")
            with patch.dict(os.environ,{"PYTHONPATH":folder}):
                first=list(bridge.exchange(sys.executable,"192.168.1.2",4370,False,None,timeout=4))
                self.assertEqual(first[0]["snapshot"]["rows"],[["20","Test Person"]])
                self.assertEqual(first[-1]["phase"],"done")
                pid=bridge.process.pid
                second=list(bridge.exchange(sys.executable,"192.168.1.2",4370,False,None,timeout=4))
                self.assertEqual(second[0]["phase"],"roster")
                self.assertEqual(bridge.process.pid,pid)
                options={"allowed":["20"],"since":"2026-12-21 00:00:00","force":True}
                frames=bridge.exchange(sys.executable,"192.168.1.3",4370,False,options,timeout=.4)
                self.assertEqual(next(frames)["phase"],"roster")
                with self.assertRaises(ReaderFailure):
                    next(frames)
                self.assertIsNone(bridge.process)
                frames=bridge.exchange(sys.executable,"192.168.1.4",4370,False,options,timeout=.4)
                self.assertEqual(next(frames)["phase"],"roster")
                observation=next(frames)
                self.assertEqual(observation["phase"],"attendance")
                self.assertEqual(observation["live"]["rows"],[["20","2026-12-21 09:00:00","1","0"]])
                with self.assertRaises(ReaderFailure):
                    next(frames)
                self.assertIsNone(bridge.process)
                last=list(bridge.exchange(sys.executable,"192.168.1.2",4370,False,None,timeout=4))
                self.assertEqual(last[-1]["phase"],"done")
