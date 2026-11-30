"""Inbound Exotel Voicebot endpoint. No browser UI, audio upload, or outbound dialling."""
import asyncio
import base64
import binascii
import hashlib
import hmac
import json
import logging
import math
import os
import secrets
import struct
import sys
import time
from array import array
from collections import deque
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import FastAPI, Header, HTTPException, Response, WebSocket, WebSocketDisconnect
from catalogue import Profile, lookup
from conversation import Call, OFFICE
from spoken import spoken_reply
from speech import Speech, RATE, phone_pcm
from twilio_phone import router as twilio_router
from callbacks import router as callback_router

TTL = 15 * 60
MAX_LIVE = 8
SAVED = {}
ACTIVE = set()
OWNERS = set()
TICKETS = {}
LOG = logging.getLogger("uvicorn.error")
BEEP = b"".join(struct.pack("<h", int(2500*math.sin(2*math.pi*640*i/RATE))) for i in range(800))

def secret():
    key = os.environ.get("SCHEME_LINE_TOKEN", "")
    if len(key) < 32:
        raise RuntimeError("Set SCHEME_LINE_TOKEN to at least 32 random characters")
    return key

@asynccontextmanager
async def lifespan(app):
    secret()
    app.state.welcome = phone_pcm(Path(__file__).with_name("welcome.wav").read_bytes())
    app.state.voice = Speech(os.environ["SARVAM_API_KEY"])
    try:
        yield
    finally:
        await app.state.voice.close()

app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.include_router(twilio_router)
app.include_router(callback_router)

@app.get("/health")
def health():
    return {"status": "ready", "transport": "telephone"}

@app.get("/carrier/resolve/{key}")
async def resolve_stream(key: str, response: Response):
    origin = os.getenv("SCHEME_PUBLIC_WSS_ORIGIN", "").rstrip("/")
    expected = hmac.new(secret().encode(), b"exotel-resolver-v1", hashlib.sha256).hexdigest()
    if not origin.startswith("wss://") or not secrets.compare_digest(key.encode(), expected.encode()):
        raise HTTPException(404)
    now = time.monotonic()
    for expired in [t for t, expiry in TICKETS.items() if expiry <= now]:
        del TICKETS[expired]
    if len(TICKETS) >= 128:
        raise HTTPException(503)
    ticket = secrets.token_urlsafe(24)
    TICKETS[ticket] = now + 60
    response.headers["Cache-Control"] = "no-store"
    LOG.info("Carrier requested a voice connection")
    return {"url": f"{origin}/calls/{ticket}?sample-rate=8000"}

@app.post("/lookup")
def scheme_lookup(profile: Profile, authorization: str = Header(default="")):
    if not secrets.compare_digest(authorization.encode(), ("Bearer " + secret()).encode()):
        raise HTTPException(401)
    return lookup(profile)

class Segment:
    """Keep short pre-roll, start on speech, end on silence or the per-turn time limit."""
    def __init__(self):
        self.lead = deque(maxlen=3)
        self.audio = bytearray()
        self.quiet = self.voiced = 0

    def feed(self, pcm):
        samples = array("h")
        samples.frombytes(pcm)
        if sys.byteorder != "little":
            samples.byteswap()
        loud = sum(x*x for x in samples) > len(samples)*300**2
        if not self.audio and not loud:
            self.lead.append(pcm)
            return None
        if not self.audio:
            self.audio.extend(b"".join(self.lead))
            self.lead.clear()
        self.audio.extend(pcm)
        if loud:
            self.voiced += len(pcm)
            self.quiet = 0
        else:
            self.quiet += len(pcm)
        if self.quiet >= 11200 or len(self.audio) >= RATE * 2 * 12:
            result = bytes(self.audio) if self.voiced >= 2400 else None
            self.__init__()
            return result
        return None

async def playback(ws, voice, sid, call, message):
    if call.step == "language":
        pcm = ws.app.state.welcome
    else:
        pcm = await voice.speak(message, call.language, cache=call.step not in ("confirm","result"))
    pcm += BEEP
    for i in range(0, len(pcm), 12800):
        chunk = pcm[i:i + 12800]
        size = max(3200, (len(chunk)+319)//320*320)
        await ws.send_json({"event":"media", "stream_sid":sid,
                            "media":{"payload":base64.b64encode(chunk.ljust(size,b"\0")).decode()}})
    mark = secrets.token_hex(6)
    await ws.send_json({"event":"mark", "stream_sid":sid, "mark":{"name":mark}})
    return mark, time.monotonic() + len(pcm)/(RATE*2) + 2

def forget_old():
    now = time.monotonic()
    for key in [k for k,(expiry,_) in SAVED.items() if expiry < now]:
        SAVED.pop(key)
    if len(SAVED) >= 250:
        SAVED.pop(next(iter(SAVED)))

def supported_format(fmt):
    # Exotel examples use either bit depth or kilobits per second for bit_rate.
    encoding = str(fmt.get("encoding", "raw")).strip().lower()
    bit_rate = str(fmt.get("bit_rate", "16")).replace(" ", "").lower()
    return (str(fmt.get("sample_rate", RATE)).strip() == str(RATE)
            and encoding in {"audio/x-raw", "raw/slin", "raw", "slin", "base64"}
            and bit_rate in {"16", "128", "128kbps", "128000"}
            and str(fmt.get("channels", 1)) == "1")

@app.websocket("/calls")
@app.websocket("/calls/{ticket}")
async def calls(ws: WebSocket, ticket: str = ""):
    auth = "Basic " + base64.b64encode(("scheme:" + secret()).encode()).decode()
    if ticket:
        authorized = TICKETS.pop(ticket, 0) > time.monotonic()
    else:
        authorized = secrets.compare_digest(ws.headers.get("authorization","").encode(), auth.encode())
    if not authorized or (not ticket and ws.headers.get("origin")):
        LOG.warning("Phone stream handshake rejected (credentials=%s, origin=%s)",
                    bool(ws.headers.get("authorization")), bool(ws.headers.get("origin")))
        await ws.close(code=1008)
        return
    if len(ACTIVE) >= MAX_LIVE:
        await ws.close(code=1013)
        return
    live_id = secrets.token_hex(12)
    ACTIVE.add(live_id)
    call, sid, caller, saved_call = Call(), None, None, None
    resume_pending = False
    mark, until = None, 0
    segment = Segment()
    voice = ws.app.state.voice
    started = time.monotonic()
    try:
        await ws.accept()
        LOG.info("Phone %s connected", live_id)
        while time.monotonic() - started < 900:
            event = await asyncio.wait_for(ws.receive_json(), timeout=15 if sid is None else 65)
            kind = event["event"]
            if kind == "connected":
                continue
            if kind == "stop":
                break
            if kind == "start" and sid is None:
                data = event.get("start", event)
                fmt = data.get("media_format", {})
                if not supported_format(fmt):
                    LOG.warning("Phone %s rejected incompatible audio format", live_id)
                    await ws.close(code=1003)
                    return
                sid = data.get("stream_sid") or event.get("stream_sid")
                if not isinstance(sid, str) or not sid or len(sid)>150:
                    raise ValueError("Invalid stream")
                account = os.getenv("EXOTEL_ACCOUNT_SID")
                if account and data.get("account_sid") != account:
                    await ws.close(code=1008)
                    return
                forget_old()
                origin = str(data.get("from") or "")
                if origin.lstrip("+").isdigit() and 8 <= len(origin) <= 16:
                    caller = hmac.new(secret().encode(), origin.encode(), hashlib.sha256).hexdigest()
                    # Only a single live call can own the saved checkpoint for a caller.
                    if caller in OWNERS:
                        caller = None
                    else:
                        OWNERS.add(caller)
                        existing = SAVED.pop(caller, None)
                        if existing:
                            saved_call = existing[1]
                            resume_pending = True
                            call.language = saved_call.language
                            call.step = "resume"
                mark, until = await playback(ws,voice,sid,call,call.prompt())
                LOG.info("Phone %s opening audio sent", live_id)
                continue
            if not sid or event.get("stream_sid",sid) != sid:
                raise ValueError("Unexpected stream")
            if kind == "mark":
                if event["mark"]["name"] == mark:
                    mark = None
                    LOG.info("Phone %s playback acknowledged (%s)", live_id, call.step)
                continue
            if kind == "dtmf":
                words = str(event["dtmf"]["digit"])
                if words not in tuple("0123456789*#"):
                    continue
                if mark:
                    await ws.send_json({"event":"clear","stream_sid":sid})
                segment = Segment()
            elif kind == "media":
                if mark and time.monotonic() < until:
                    continue
                raw = base64.b64decode(event["media"]["payload"], validate=True)
                if not raw or len(raw)>100000 or len(raw)%2:
                    raise ValueError("Invalid audio frame")
                audio = segment.feed(raw)
                if audio is None:
                    continue
                try:
                    words = await voice.hear(audio, "unknown" if call.step=="language" else call.language)
                except httpx.HTTPError:
                    words = ""
            else:
                continue
            if resume_pending:
                if words.lower().strip(" .") in ("1","one","yes","continue","resume"):
                    call = saved_call
                    resume_pending = False
                elif words.lower().strip(" .") in ("2","two","new","no","start over","start again"):
                    call = Call(language=call.language,step="activity")
                    resume_pending = False
                message = call.prompt()
            elif (kind == "media" and call.step == "result" and call.matches and words
                  and words.strip(" .!?").lower() not in ("repeat","repeat that","say that again","tamil","english","switch to english","switch to tamil","0","மீண்டும்")):
                found = lookup(Profile(**call.values))["matches"]
                try:
                    message = await voice.explain(words, call.language, found) if found else call.say(OFFICE)
                except (httpx.HTTPError, KeyError, ValueError, IndexError):
                    message = call.say(OFFICE)
            else:
                message = call.answer(words, keypad=True) if kind=="dtmf" else await spoken_reply(call,words,voice)
            mark, until = await playback(ws,voice,sid,call,message)
        await ws.close()
    except WebSocketDisconnect:
        pass
    except (asyncio.TimeoutError, ValueError, KeyError, TypeError, binascii.Error, httpx.HTTPError) as exc:
        LOG.warning("Phone %s stopped at %s (%s)", live_id, call.step, type(exc).__name__)
        try:
            await ws.close(code=1011)
        except RuntimeError:
            pass
    finally:
        LOG.info("Phone %s ended after %.1fs", live_id, time.monotonic()-started)
        if caller:
            checkpoint = saved_call if resume_pending else call
            if checkpoint.step not in ("result","language","resume"):
                SAVED[caller] = (time.monotonic()+TTL, checkpoint)
            OWNERS.discard(caller)
        ACTIVE.discard(live_id)

