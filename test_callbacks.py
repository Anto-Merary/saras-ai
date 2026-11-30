import os
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4
from urllib.parse import urlsplit
from xml.etree import ElementTree as ET
from unittest.mock import AsyncMock, patch

import httpx
from fastapi.testclient import TestClient
from server import app

class CallbackTests(unittest.TestCase):
    def test_request_and_twilio_errors(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {
            "SCHEME_LINE_TOKEN":"t"*36,"SARVAM_API_KEY":"test","TWILIO_ACCOUNT_SID":"AC"+"a"*32,
            "TWILIO_AUTH_TOKEN":"token","TWILIO_FROM_NUMBER":"+12025550112",
            "SCHEME_PUBLIC_WSS_ORIGIN":"wss://demo.example","SCHEME_CALLBACK_DB":str(Path(tmp)/"calls.db")
        }), TestClient(app) as client, patch("callbacks.httpx.AsyncClient.post", new_callable=AsyncMock) as send:
            def body(phone):
                return {"request_id":str(uuid4()),"phone":phone,"consent":True}
            request = body("91234 56789")
            send.return_value = httpx.Response(201,json={"sid":"CA"+"b"*32,"status":"queued"})
            self.assertEqual(client.post("/api/callbacks",json=request,headers={"Origin":"https://other.example"}).status_code,403)
            self.assertEqual(client.post("/api/callbacks",json=body("1234567890")).status_code,422)
            response = client.post("/api/callbacks",json=request).json()
            self.assertEqual(response["status"],"queued")
            self.assertEqual(send.await_args.kwargs["data"]["To"],"+919123456789")
            menu = urlsplit(send.await_args.kwargs["data"]["Url"]).path
            self.assertTrue(menu.startswith("/twilio/callback/" + request["request_id"] + "/0/"))
            self.assertNotIn(menu, str(response))
            greeting = client.get(menu)
            self.assertEqual(greeting.status_code, 200)
            self.assertEqual(client.post(menu).content, greeting.content)
            gather = ET.fromstring(greeting.content).find("Gather")
            self.assertEqual(gather.get("input"), "dtmf")
            self.assertTrue(client.get(gather.findtext("Play")).content.startswith(b"RIFF"))
            self.assertEqual(client.get(menu.replace("/0/", "/1/")).status_code, 404)
            self.assertEqual(client.get(menu[:-1]).status_code, 404)
            first_turn = gather.get("action")
            selection = client.post(first_turn, data={"Digits": "1"})
            self.assertEqual(selection.status_code, 200)
            self.assertEqual(ET.fromstring(selection.content).find("Gather").get("language"), "ta-IN")
            self.assertEqual(client.get(first_turn, params={"Digits":"1"}).content, selection.content)
            english = client.post("/api/callbacks", json=body("7123456789"))
            second_menu = send.await_args.kwargs["data"]["Url"]
            second_action = ET.fromstring(client.post(second_menu).content).find("Gather").get("action")
            english_turn = client.get(second_action, params={"Digits":"2"})
            self.assertEqual(ET.fromstring(english_turn.content).find("Gather").get("language"), "en-IN")
            self.assertEqual(client.post("/api/callbacks",json=request).json(),response)
            self.assertEqual(client.post("/api/callbacks",json=body("+919123456789")).status_code,429)
            self.assertEqual(send.await_count,2)
            self.assertEqual(client.get("/api/callbacks/"+request["request_id"]).json()["status"],"queued")
            send.return_value=httpx.Response(400,json={"code":21219})
            blocked=client.post("/api/callbacks",json=body("8123456789")).json()
            self.assertEqual(blocked["status"],"failed")
            self.assertIn("verified",blocked["message"])
            self.assertEqual(client.get("/").status_code,200)
