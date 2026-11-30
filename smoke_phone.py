"""Exercise the running phone server with real Sarvam speech and Exotel wire messages."""
import asyncio
import base64
import json
import os
import hashlib
import hmac
import sys
import uuid
from pathlib import Path
from urllib.parse import urlsplit
import httpx

from websockets.asyncio.client import connect
from speech import Speech, RATE, wav

async def run(url, language, utterance, replies, expected, phone):
    token = os.environ["SCHEME_LINE_TOKEN"]
    voice = Speech(os.environ["SARVAM_API_KEY"])
    sid = "sim-" + uuid.uuid4().hex
    async def send(ws, event, **payload):
        await ws.send(json.dumps({"event": event, "stream_sid": sid, **payload}))
    async def reply(ws):
        pcm = bytearray()
        while True:
            event = json.loads(await asyncio.wait_for(ws.recv(), 45))
            assert event["stream_sid"] == sid
            if event["event"] == "media":
                frame = base64.b64decode(event["media"]["payload"], validate=True)
                assert 3200 <= len(frame) <= 100000 and len(frame) % 320 == 0
                pcm.extend(frame)
            if event["event"] == "mark":
                assert len(pcm) > 3200 and any(pcm)
                await send(ws, "mark", mark=event["mark"])
                return bytes(pcm)
    async def say(ws, phrase):
        audio = await voice.speak(phrase, language)
        media = audio + b"\0"*(RATE*2)
        for i in range(0,len(media),1600):
            await send(ws,"media",media={"payload":base64.b64encode(media[i:i+1600]).decode()})
        return await reply(ws)
    try:
        auth = base64.b64encode(("scheme:" + token).encode()).decode()
        endpoint = url.rstrip("/") + "/calls"
        headers = {"Authorization": "Basic " + auth}
        if urlsplit(url).scheme == "wss":
            key = hmac.new(token.encode(), b"exotel-resolver-v1", hashlib.sha256).hexdigest()
            async with httpx.AsyncClient(timeout=10) as client:
                resolved = await client.get(f"https://{urlsplit(url).netloc}/carrier/resolve/{key}",
                                            params={"Direction":"incoming","CallSid":sid})
            if resolved.status_code != 200:
                raise RuntimeError(f"Carrier endpoint resolver returned HTTP {resolved.status_code}")
            endpoint = resolved.json()["url"]
            if urlsplit(endpoint).scheme != "wss" or urlsplit(endpoint).netloc != urlsplit(url).netloc:
                raise RuntimeError("Unexpected carrier WebSocket origin")
            headers = {}
        async with connect(endpoint, additional_headers=headers, open_timeout=20) as ws:
            await send(ws, "connected")
            await send(ws, "start", start={"stream_sid":sid, "call_sid":sid, "from":phone,
                       "account_sid":os.getenv("EXOTEL_ACCOUNT_SID","demo"),
                       "media_format":{"encoding":"raw/slin","sample_rate":"8000","bit_rate":"16"}})
            await reply(ws)
            await send(ws,"dtmf",dtmf={"digit":"1" if language=="ta-IN" else "2"})
            await reply(ws)
            pcm = await say(ws, utterance)
            for phrase in replies:
                heard = (await voice.hear(pcm[:RATE*2*9], language)).casefold()
                if any(term in heard for term in ("pmegp","p m e g p","bank loan","capital subsidy","twees","subsidy of","25 percent","25%")):
                    break
                print(language, "heard:", heard.encode("ascii","replace").decode(), flush=True)
                pcm = await say(ws, phrase)
            sample = await voice.hear(pcm[:RATE*2*12], language)
            print(language, "final reply (translated):", sample.encode("ascii","replace").decode(), flush=True)
            normalized = "".join(c for c in sample.casefold() if c.isalnum())
            if not any(word in normalized for word in expected):
                raise AssertionError(f"Unexpected result in {language}")
            if replies and os.environ.get("SCHEME_DEMO_DIR"):
                target = Path(os.environ["SCHEME_DEMO_DIR"]) / ("scheme-reply-" + language + ".wav")
                target.write_bytes(wav(pcm))
            if replies and language == "en-IN":
                pcm = await say(ws, "What documents should I prepare for PMEGP?")
                answer = await voice.hear(pcm[:RATE*2*18],language)
                print("Document follow-up:", answer.encode("ascii","replace").decode(), flush=True)
                if not any(x in answer.casefold() for x in ("aadhaar","aadhar","pan","photo","project report")):
                    raise AssertionError("Missing source-backed document guidance")
            await send(ws,"stop")
    finally:
        await voice.close()

async def main(host):
    await run(host,"en-IN","I want to start a tailoring shop.",
              ["Tamil Nadu.", "Madurai.", "Yes, that is right.", "I am thirty years old.", "Yes.", "No thanks."],
              ("pmegp","primeministersemploymentgeneration","subsidy","bankloan"),"+12025550101")
    await run(host,"ta-IN","நான் தையல் கடை தொடங்கப் போறேன்.",
              ["தமிழ்நாடு.", "மதுரை.", "ஆமாம், சரிதான்.", "எனக்கு முப்பது வயது.", "ஆமாம்.", "ஆமாம், சொல்லுங்க."],
              ("twees","tws","twes","twentyfivepercent","25%","twentyfive","twolakh","25of"),"+12025550102")
    await run(host,"en-IN","I am looking for a scholarship for college.",[],
              ("couldntfind","couldnotfind","reliablematch","couldnotmatch","didnotfind","unabletofind"),"+12025550103")
    print("PASS: English and Tamil voice turns, spoken follow-up and no-match referral.")

if __name__ == "__main__":
    asyncio.run(main(sys.argv[1] if len(sys.argv)>1 else "ws://127.0.0.1:8127"))

