import os
import unittest
from unittest.mock import patch, AsyncMock
from xml.etree import ElementTree as ET

from fastapi.testclient import TestClient
from twilio.request_validator import RequestValidator

from server import app
from twilio_phone import sessions, clips

class TwilioTests(unittest.TestCase):
    def setUp(self):
        sessions.clear()
        clips.clear()
        self.account = "AC" + "0" * 32
        self.token = "test-twilio-token"
        self.root = "https://trial.example"
        self.sid = "CA" + "a" * 32
        env = {"TWILIO_ACCOUNT_SID": self.account, "TWILIO_AUTH_TOKEN": self.token,
               "SCHEME_PUBLIC_WSS_ORIGIN": "wss://trial.example", "SARVAM_API_KEY":"test",
               "SCHEME_LINE_TOKEN":"a" * 40}
        settings = patch.dict(os.environ, env)
        settings.start()
        self.addCleanup(settings.stop)
        self.client = TestClient(app)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        self.client.app.state.voice.speak = AsyncMock(return_value=b"\x10\x01" * 8000)
        self.client.app.state.voice.turn_facts = AsyncMock(return_value={"activity":"tailoring"})

    def post(self, path, **extra):
        form = {"CallSid": self.sid, "AccountSid": self.account, "From":"+12025550104", **extra}
        signature = RequestValidator(self.token).compute_signature(self.root + path, form)
        return self.client.post(path, data=form, headers={"X-Twilio-Signature":signature})

    def test_signed_tamil_call_and_duplicate_turn(self):
        self.assertEqual(self.client.post("/twilio/voice",data={"CallSid":self.sid}).status_code,403)
        root = ET.fromstring(self.post("/twilio/voice").content)
        url = root.findtext("Gather/Play")
        self.assertTrue(self.client.get(url).content.startswith(b"RIFF"))
        for i, entry in enumerate(["1","தையல்","1","1","1","1","3","1","1"],1):
            path = root.find("Gather").get("action").removeprefix(self.root)
            data = {"Digits":entry} if i != 2 else {"SpeechResult":entry}
            response = self.post(path, **data)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(self.post(path, **data).content, response.content)
            root = ET.fromstring(response.content)
        self.assertEqual(sessions[self.sid].dialogue.matches, ["TWEES","PMEGP"])
        self.assertIsNotNone(root.find("Hangup"))
        self.assertTrue(self.client.get(root.findtext("Play")).content.startswith(b"RIFF"))

    def test_redial(self):
        self.post("/twilio/voice")
        self.post("/twilio/voice/1", Digits="2")
        self.post("/twilio/voice/2", Digits="1")
        self.sid = "CA" + "b" * 32
        self.post("/twilio/voice")
        self.assertEqual(sessions[self.sid].dialogue.step, "resume")
        self.post("/twilio/voice/1", Digits="1")
        self.assertEqual(sessions[self.sid].dialogue.step, "stage")

    def test_speaking_after_one_language_key(self):
        self.post("/twilio/voice")
        self.post("/twilio/voice/1", Digits="2")
        voice = self.client.app.state.voice
        voice.turn_facts.return_value = {"activity":"tailoring","stage":"new","state":"Tamil Nadu",
                                         "district":"Madurai","age":34,"cost":200000}
        result = self.post("/twilio/voice/2", SpeechResult="I want to start a tailoring shop. I live in Madurai, Tamil Nadu. I'm 34 and it'll cost two lakh.")
        gather = ET.fromstring(result.content).find("Gather")
        self.assertIn("speech",gather.get("input"))
        self.assertEqual(sessions[self.sid].dialogue.step, "confirm")
        clip = clips[gather.findtext("Play").rsplit("/",1)[1][:-4]]
        self.assertIn("Madurai",clip.text)
        self.assertNotIn("press",clip.text.lower())
        self.post("/twilio/voice/3", SpeechResult="That's right")
        self.assertEqual(sessions[self.sid].dialogue.step, "interest")
        self.post("/twilio/voice/4", SpeechResult="Yes please")
        self.assertEqual(sessions[self.sid].dialogue.matches, ["TWEES","PMEGP"])
