import configparser
import threading
import unittest
from unittest.mock import Mock, patch

from monitor import hosts, UpdateQueue


class UpdateTest(unittest.TestCase):
    def test_camera_and_api_origins(self):
        settings = configparser.ConfigParser(interpolation=None)
        settings.read('printsheriff-hosts.ini.example')
        settings['host artifex']['webcam'] = 'webcam/?action=snapshot'
        external = 'https://camera.example:8443/frame?size=2'
        settings['host powerspec'].update(dict(port='7126', webcam=external))
        a, b = [item[1] for item in hosts(settings)]
        self.assertEqual(a['moonraker'], 'http://192.168.12.213:7125')
        self.assertEqual(a['snapshot'], 'http://192.168.12.213/webcam/?action=snapshot')
        self.assertEqual(b['moonraker'], 'http://192.168.12.214:7126')
        self.assertEqual(b['snapshot'], external)

    def test_queue_while_busy(self):
        first, second = Mock(), Mock()
        entered, finish = threading.Event(), threading.Event()
        def sample():
            entered.set()
            finish.wait(2)
        first.sample.side_effect = sample
        updates = UpdateQueue({'first': (first, 10), 'second': (second, 20)})
        with patch('monitor.time.monotonic', return_value=100):
            updates.tick(0)
            worker = threading.Thread(target=updates.process_one)
            worker.start()
            self.assertTrue(entered.wait(1))
            for tick in range(30):
                updates.tick(tick)
            self.assertEqual(updates.jobs.qsize(), 1)
            second.sample.assert_not_called()
            finish.set()
            worker.join(1)
            second_worker = threading.Thread(target=updates.process_one)
            second_worker.start()
            second_worker.join(1)
            updates.tick(109)
            self.assertTrue(updates.jobs.empty())
            updates.tick(110)
            updates.tick(111)
            self.assertEqual(updates.jobs.get_nowait(), 'first')
            self.assertTrue(updates.jobs.empty())
            second.sample.assert_called_once()
