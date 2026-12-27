import json
import threading
import unittest
from http.client import HTTPConnection
from unittest.mock import patch

import zenpos_usb as usb


class BridgeTest(unittest.TestCase):
    def test_bridge(self):
        with usb.HTTPServer((usb.HOST, 0), usb.Handler) as server, patch.object(usb, "submit") as send:
            server.origin = "https://pos.example"
            server.token = "test"
            server.printer = "USB1"
            server.cut = False
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()

            def post(origin=server.origin, key="test", printer="USB1", copies=1):
                client = HTTPConnection(*server.server_address, timeout=2)
                body = json.dumps(dict(printer=printer, text="A\x1bp\n", copies=copies))
                client.request("POST", "/print", body, {
                    "Origin": origin, "Authorization": "Bearer " + key,
                    "Content-Type": "application/json",
                })
                response = client.getresponse()
                client.close()
                return response.status

            try:
                self.assertEqual(post(origin="https://fake.example"), 403)
                self.assertEqual(post(key="invalid"), 401)
                self.assertEqual(post(printer="other"), 409)
                self.assertEqual(post(copies=4), 400)
                send.assert_not_called()
                self.assertEqual(post(), 204)
                send.assert_called_once_with("USB1", b"\x1b@A?p\n\n\n\n\n")
                send.side_effect = OSError()
                self.assertEqual(post(), 503)
            finally:
                server.shutdown()
                thread.join()
