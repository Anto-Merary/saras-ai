"""Local contract, search and dialogue checks. No paid API requests."""
import os
import tempfile
import unittest
from unittest.mock import patch, AsyncMock
from pathlib import Path
import json
import base64
import hashlib
import hmac
from urllib.parse import urlsplit

from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
from catalogue import FILE, Profile, lookup
from conversation import Call
from server import app, SAVED, Segment

TOKEN = "unit-test-token-only-" * 3
AUTH = "Basic " + base64.b64encode(("scheme:" + TOKEN).encode()).decode()
BASE = dict(state="Tamil Nadu", district="Madurai", activity="tailoring", stage="new",
            location_confirmed=True, age_band="19to55", within_budget=True, tn_scheme_requested=True)

class Checks(unittest.TestCase):
    def test_search_and_filters(self):
        def ids(**overrides):
            return [r["id"] for r in lookup(Profile(**(BASE | overrides)))["matches"]]
        self.assertEqual(ids(), ["TWEES","PMEGP"])
        self.assertEqual(ids(age_band="18"), ["TWEES"])
        self.assertEqual(ids(state="Kerala"), ["PMEGP"])
        self.assertEqual(ids(query="sewing"), ["TWEES","PMEGP"])
        self.assertEqual(ids(query="scholarship"), [])
        for change in ({"stage":"existing"},{"within_budget":False},{"activity":"other"},
                       {"location_confirmed":False},{"age_band":"under18"}):
            self.assertEqual(ids(**change), [])

    def test_stale(self):
        data = json.loads(FILE.read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)/"old.json"
            path.write_text(json.dumps(data | {"retrieved_utc":"2020-01-01T00:00:00+00:00"}))
            self.assertEqual(lookup(Profile(**BASE),path)["status"],"source_refresh_required")

    def test_language_and_correction(self):
        c = Call()
        for value in ("English","I want a sewing business","new","Kerala","Kochi","no","Tamil Nadu","Madurai","yes"):
            c.answer(value)
        self.assertEqual(c.step,"age")
        self.assertEqual(c.answer("repeat"),c.prompt())
        c.answer("*",True)
        c.answer("1",True)
        self.assertEqual((c.step,c.language),("age","ta-IN"))
        for value in ("I am 30","yes","yes"):
            c.answer(value)
        self.assertEqual(c.matches,["TWEES","PMEGP"])
        self.assertEqual("Madurai", c.values["district"])
        self.assertIn("மாவட்ட",c.prompt())

    def test_noise_and_keypad_recovery(self):
        seg = Segment()
        for _ in range(18):
            self.assertIsNone(seg.feed(b"\x11\x00"*800))
        c = Call()
        c.answer("2",True)
        self.assertNotIn("press",c.answer("").lower())
        self.assertIn("press",c.answer("keypad").lower())
        c.answer("1",True)
        self.assertEqual(c.step,"stage")

    def test_carrier_can_hear_welcome_without_a_speech_api_call(self):
        with patch.dict(os.environ, {"SCHEME_LINE_TOKEN": TOKEN, "SARVAM_API_KEY": "test"}), TestClient(app) as client:
            for encoding, bitrate, nested in (("raw/slin", "16", False), ("raw", 128, True),
                                              ("base64", "128kbps", True), ("audio/x-raw", "16", True)):
                with self.subTest(encoding=encoding), client.websocket_connect("/calls", headers={"Authorization": AUTH}) as ws:
                    data = {"stream_sid": "test", "media_format": {"encoding": encoding, "sample_rate": 8000, "bit_rate": bitrate}}
                    ws.send_json({"event": "start", **({"start": data} if nested else data)})
                    first = ws.receive_json()
                    self.assertEqual(first["event"], "media")
                    self.assertTrue(any(base64.b64decode(first["media"]["payload"])))
                    while ws.receive_json()["event"] != "mark":
                        pass
                    ws.send_json({"event": "stop"})
                    self.assertEqual(ws.receive()["type"], "websocket.close")
            with client.websocket_connect("/calls", headers={"Authorization": AUTH}) as ws:
                ws.send_json({"event":"start", "start":{"stream_sid":"test", "media_format":{"sample_rate":16000}}})
                self.assertEqual(ws.receive()["code"], 1003)

    def test_resolved_carrier_stream_requires_a_fresh_ticket(self):
        env = {"SCHEME_LINE_TOKEN": TOKEN, "SARVAM_API_KEY": "test",
               "SCHEME_PUBLIC_WSS_ORIGIN": "wss://demo.example"}
        key = hmac.new(TOKEN.encode(), b"exotel-resolver-v1", hashlib.sha256).hexdigest()
        with patch.dict(os.environ, env), TestClient(app) as client:
            self.assertEqual(client.get("/carrier/resolve/wrong").status_code, 404)
            response = client.get("/carrier/resolve/" + key)
            self.assertEqual(response.headers["cache-control"], "no-store")
            url = urlsplit(response.json()["url"])
            self.assertEqual((url.scheme, url.netloc), ("wss", "demo.example"))
            with client.websocket_connect(url.path) as ws:
                ws.send_json({"event": "start", "start": {"stream_sid": "carrier"}})
                self.assertEqual(ws.receive_json()["event"], "media")
                while ws.receive_json()["event"] != "mark":
                    pass
                ws.send_json({"event": "stop"})
                self.assertEqual(ws.receive()["type"], "websocket.close")
            with self.assertRaises(WebSocketDisconnect), client.websocket_connect(url.path):
                pass

    def test_transport_resume_and_access(self):
        class Stub:
            def __init__(self,_): pass
            async def speak(self,*args,**kwargs): return b"\x01\x00"*8000
            close = AsyncMock()
        def read(ws):
            while True:
                item=ws.receive_json()
                if item["event"]=="mark":
                    ws.send_json({"event":"mark","stream_sid":"test","mark":item["mark"]})
                    break
        def start(ws):
            ws.send_json({"event":"start","start":{"stream_sid":"test","from":"+12025550104"}})
            read(ws)
        with patch.dict(os.environ,{"SCHEME_LINE_TOKEN":TOKEN,"SARVAM_API_KEY":"test"}), patch("server.Speech",Stub), TestClient(app) as client:
            self.assertEqual(client.post("/lookup",json=BASE).status_code,401)
            self.assertEqual(client.post("/lookup",json=BASE,headers={"Authorization":"Bearer "+TOKEN}).json()["status"],"possible_matches")
            with self.assertRaises(WebSocketDisconnect), client.websocket_connect("/calls"):
                pass
            with client.websocket_connect("/calls",headers={"Authorization":AUTH}) as ws:
                start(ws)
                for digit in ("1","1"):
                    ws.send_json({"event":"dtmf","stream_sid":"test","dtmf":{"digit":digit}})
                    read(ws)
                ws.send_json({"event":"stop"})
                self.assertEqual(ws.receive()["type"],"websocket.close")
            self.assertEqual(next(iter(SAVED.values()))[1].step,"stage")
            with client.websocket_connect("/calls",headers={"Authorization":AUTH}) as ws:
                start(ws)
                for digit in ("1","1"):
                    ws.send_json({"event":"dtmf","stream_sid":"test","dtmf":{"digit":digit}})
                    read(ws)
                ws.send_json({"event":"stop"})
                self.assertEqual(ws.receive()["type"],"websocket.close")
            checkpoint=next(iter(SAVED.values()))[1]
            self.assertEqual((checkpoint.step,checkpoint.language),("state","ta-IN"))
            SAVED.clear()

if __name__ == "__main__":
    unittest.main()

