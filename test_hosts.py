import configparser
import json
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

from monitor import Monitor, hosts


class RemoteTest(unittest.TestCase):
    def test_two_printers(self):
        settings = configparser.ConfigParser(interpolation=None)
        settings.read("printsheriff-hosts.ini.example")
        settings["host powerspec"].update(dict(api_key="second", on_failure="stop", update_interval="15"))
        configurations = hosts(settings)
        self.assertEqual([x[2] for x in configurations], [10, 15])
        calls = []
        def request(url, headers=None, payload=None):
            addr = urlsplit(url).hostname
            if "/webcam/" in url:
                self.assertIsNone(headers)
                return addr.encode()
            expected = {"X-Api-Key": "second"} if addr.endswith(".214") else {}
            self.assertEqual(headers, expected)
            if payload is None:
                return json.dumps({"result": {"status": {"print_stats": dict(
                    state="printing", filename="job", total_duration=100)}}}).encode()
            calls.append((addr, urlsplit(url).path, payload))
            return b"{}"
        workers = [Monitor(c, lambda frame: .99 if frame.endswith(b"214") else .1)
                   for _, c, _, _ in configurations]
        with patch("monitor.fetch", side_effect=request):
            for _ in range(4):
                for worker in workers:
                    worker.sample()
        self.assertEqual([(addr, path) for addr,path,_ in calls if path.startswith("/printer")],
                         [("192.168.12.214", "/printer/print/cancel")])
        for addr, path, payload in calls:
            if path == "/server/database/item":
                self.assertEqual(payload["value"]["probability"], .99 if addr.endswith(".214") else .1)
