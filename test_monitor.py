import unittest
from unittest.mock import patch
import json
from monitor import Monitor


class MonitorTest(unittest.TestCase):
    def test_alert_lifecycle(self):
        job = dict(filename="part", total_duration=15, state="printing")
        alerts = []
        frames = []

        def request(url, headers=None, payload=None):
            if url == "camera":
                frames.append(1)
                return b"snapshot"
            if payload:
                alerts.append(payload["script"])
                return b"{}"
            return json.dumps({"result": {"status": {"print_stats": job}}}).encode()

        monitor = Monitor(dict(moonraker="http://local", snapshot="camera"), lambda frame: 0.91)
        with patch("monitor.fetch", side_effect=request):
            for _ in range(5):
                monitor.sample()
            self.assertEqual(alerts, ["PRINT_SHERIFF_ALERT SCORE=91.0"])
            job["state"] = "paused"
            monitor.sample()
            self.assertEqual(len(frames), 5)
            job["state"] = "printing"
            monitor.sample()
            monitor.sample()
            self.assertEqual(len(alerts), 1)
            monitor.sample()
            self.assertEqual(len(alerts), 2)
