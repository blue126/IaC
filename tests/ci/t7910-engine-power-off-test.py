#!/usr/bin/env python3
"""Unit test of the HA T7910 engine's power_off_wait step; no network or HA."""

from datetime import datetime, timedelta
from importlib.machinery import SourceFileLoader
from pathlib import Path
from unittest import mock
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
ENGINE = SourceFileLoader("t7910_engine", str(ROOT / "homeassistant/scripts/t7910_engine.py")).load_module()


class PowerOff(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        patcher = mock.patch.object(ENGINE, "LOG_PATH", str(Path(tmp.name) / "engine.log"))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.now = datetime(2026, 12, 5, 12, 0, 0)

    def tick(self, switch, marker):
        """Run one power_off_wait step at self.now; return the helper writes."""
        ENGINE.OUT = ENGINE.Out()
        st = {"phase": "power_off_wait", "switch": switch, "marker": marker}
        with mock.patch.object(ENGINE, "datetime", wraps=datetime) as clock:
            clock.now.return_value = self.now
            ENGINE.do_power_off(st)
        return ENGINE.OUT.set

    def test_off_finishes_the_cycle(self):
        out = self.tick("off", {})
        self.assertEqual(out["phase"], "off")

    def test_on_requests_turn_off(self):
        out = self.tick("on", {})
        self.assertEqual(out.get("switch_turn_off"), "1")
        self.assertNotIn("phase", out)

    def test_brief_unavailable_waits_then_recovers(self):
        marker = {}
        for state in ("unavailable", "unknown"):
            out = self.tick(state, marker)
            self.assertNotIn("phase", out, "an unreadable socket must not end the cycle")
            self.assertNotIn("switch_turn_off", out)
            self.assertIn("waiting to confirm off", out["status"])
            self.now += timedelta(minutes=1)
        out = self.tick("on", marker)
        self.assertEqual(out.get("switch_turn_off"), "1")
        self.assertNotIn("socket_unreadable_since", marker)
        out = self.tick("off", marker)
        self.assertEqual(out["phase"], "off")

    def test_unavailable_past_the_cap_fails_and_notifies(self):
        marker = {}
        self.tick("unavailable", marker)
        self.now += timedelta(seconds=ENGINE.SOCKET_UNREADABLE_CAP)
        out = self.tick("unavailable", marker)
        self.assertEqual(out["phase"], "failed")
        self.assertIn("power state unknown", out["failure"])
        self.assertIn("notify_title", out)


if __name__ == "__main__":
    unittest.main()
