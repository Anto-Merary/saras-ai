"""Phone dialogue for Twilio Voice with signed inbound and call-scoped outbound turns."""
import asyncio
import copy
import hashlib
import hmac
import logging
import os
import re
import secrets
import time
from dataclasses import dataclass, field
from urllib.parse import parse_qsl
from uuid import UUID
from xml.etree import ElementTree as ET

import httpx
from fastapi import APIRouter, HTTPException, Request, Response
from starlette.datastructures import FormData
from twilio.request_validator import RequestValidator

from catalogue import Profile, lookup
from callbacks import callback_destination, callback_origin, language_chosen, voice_path
from conversation import ASK, END, OFFICE, Call
from speech import wav
from spoken import spoken_reply

router = APIRouter()
LOG = logging.getLogger("uvicorn.error")
TTL = 900
# The trial terminates a call at its tenth action hop.
LAST_TURN = 9

@dataclass
class Clip:
    text: str
    language: str
    welcome: bool
    expires: float
    question: str = ""
    matches: list = field(default_factory=list)
    audio: bytes = b""
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

@dataclass
class Session:
    caller: str
    dialogue: Call = field(default_factory=Call)
    resume: Call | None = None
    updated: float = field(default_factory=time.monotonic)
    replies: dict = field(default_factory=dict)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

sessions = {}
clips = {}

def expire(now):
    for key in [k for k,v in sessions.items() if v.updated + TTL <= now]:
        del sessions[key]
    for key in [k for k,v in clips.items() if v.expires <= now]:
        del clips[key]

async def verified_form(request):
    token = os.environ.get("TWILIO_AUTH_TOKEN")
    account = os.environ.get("TWILIO_ACCOUNT_SID")
    origin = os.environ.get("SCHEME_PUBLIC_WSS_ORIGIN", "")
    if not token or not account or not origin.startswith("wss://"):
        raise HTTPException(503)
    origin = "https://" + origin[6:].rstrip("/")
    if request.headers.get("content-type", "").split(";")[0].strip() != "application/x-www-form-urlencoded":
        raise HTTPException(415)
    body = await request.body()
    if len(body) > 32768:
        raise HTTPException(413)
    form = FormData(parse_qsl(body.decode(), keep_blank_values=True))
    path = request.url.path
    if request.url.query:
        path += "?" + request.url.query
    signature = request.headers.get("X-Twilio-Signature", "")
    if not RequestValidator(token).validate(origin + path, form, signature) or form.get("AccountSid") != account:
        raise HTTPException(403)
    if not re.fullmatch(r"CA[0-9a-fA-F]{32}", form.get("CallSid", "")):
        raise HTTPException(400)
    return form, origin

def begin(caller):
    caller_key = ""
    if re.fullmatch(r"\+?[0-9]{8,15}", caller):
        caller_key = hmac.new(os.environ["SCHEME_LINE_TOKEN"].encode(), caller.encode(), hashlib.sha256).hexdigest()
    return begin_for_key(caller_key)

def begin_for_key(caller_key):
    session = Session(caller_key)
    previous = max((s for s in sessions.values() if caller_key and s.caller == caller_key),
                   key=lambda s: s.updated, default=None)
    if previous:
        checkpoint = previous.resume or previous.dialogue
        if checkpoint.step not in ("language", "result"):
            session.resume = copy.deepcopy(checkpoint)
            session.dialogue.language = checkpoint.language
            session.dialogue.step = "resume"
    return session

async def answer(session, form, voice):
    call = session.dialogue
    digits = form.get("Digits", "")
    words = digits or form.get("SpeechResult", "").strip()[:450]
    if session.resume and call.step == "language":
        message = call.answer(digits, keypad=True) if digits else await spoken_reply(call, words, voice)
        if call.step == "language":
            return message, ""
        session.resume.language = call.language
        call.step = "resume"
        return call.prompt(), ""
    if session.resume:
        decision = words.lower().strip(" .!?")
        if decision in ("1","one","yes","continue","resume","let's continue","continue please","தொடரலாம்","தொடரவும்","ஆமாம்"):
            session.dialogue, session.resume = session.resume, None
        elif decision in ("2","two","new","no","start over","start again","புதிதாக","புதிதாக தொடங்கலாம்"):
            session.dialogue, session.resume = Call(language=call.language,step="activity"), None
        return session.dialogue.prompt(), ""
    if not words:
        return call.recovery(), ""
    if (call.step == "result" and call.matches and not digits
            and words.lower().strip(" .!?") not in ("repeat","repeat that","say that again","மீண்டும்","english","tamil","switch to english","switch to tamil")):
        return call.say(OFFICE), words
    return (call.answer(digits, keypad=True) if digits else await spoken_reply(call, words, voice)), ""

def build_twiml(session, turn, origin, message, question, callback_id=None):
    call = session.dialogue
    root = ET.Element("Response")
    parent = root
    if turn < LAST_TURN:
        next_path = voice_path(callback_id, turn + 1) if callback_id else f"/twilio/voice/{turn + 1}"
        parent = ET.SubElement(root, "Gather", input="dtmf speech", numDigits="1", finishOnKey="",
                               action=origin + next_path, method="POST",
                               language=call.language, speechModel="googlev2_chirp_3",
                               timeout="7", speechTimeout="2", actionOnEmptyResult="true")
    elif call.step == "result":
        message = message.removesuffix(" " + call.say(ASK)).removesuffix(" " + call.say(END))
    else:
        message = call.say(("We've reached the end of this trial call. Request another call and say you'd like to continue.",
                            "இந்த சோதனை அழைப்பு முடிகிறது. மீண்டும் அழைக்கும்போது, தொடரலாம் என்று சொல்லுங்க."))
    key = secrets.token_urlsafe(24)
    facts = lookup(Profile(**call.values))["matches"] if question else []
    clips[key] = Clip(message, call.language, call.step == "language" and turn < LAST_TURN,
                      session.updated + TTL, question, facts)
    ET.SubElement(parent, "Play").text = f"{origin}/twilio/audio/{key}.wav"
    if turn >= LAST_TURN:
        ET.SubElement(root, "Hangup")
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)

def greeting(origin, action):
    root = ET.Element("Response")
    gather = ET.SubElement(root, "Gather", input="dtmf", numDigits="1", action=origin + action,
                           method="POST", timeout="7", actionOnEmptyResult="true")
    ET.SubElement(gather, "Play").text = origin + "/twilio/welcome.wav"
    return Response(ET.tostring(root, encoding="utf-8", xml_declaration=True),
                    media_type="application/xml", headers={"Cache-Control":"no-store"})

def public_origin():
    host = os.getenv("SCHEME_PUBLIC_WSS_ORIGIN", "")
    if not host.startswith("wss://"):
        raise HTTPException(503)
    return "https://" + host[6:].rstrip("/")

@router.get("/twilio/welcome.wav")
async def welcome(request: Request):
    return Response(wav(request.app.state.welcome), media_type="audio/wav",
                    headers={"Cache-Control": "public, max-age=3600"})

@router.api_route("/twilio/menu", methods=["GET", "POST"])
async def public_menu():
    return greeting(public_origin(), "/twilio/menu/answer")

@router.post("/twilio/menu/answer")
async def public_answer(request: Request):
    form, origin = await verified_form(request)
    return await signed_turn(request, form, origin, 1, menu_started=True)

@router.api_route("/twilio/callback/{request_id}/{turn}/{proof}", methods=["GET", "POST"])
async def outbound_turn(request: Request, request_id: UUID, turn: int, proof: str):
    key = str(request_id)
    caller = callback_destination(key, turn, request.url.path)
    origin = callback_origin(public_origin())
    if turn == 0:
        LOG.info("Outbound call requested the language menu")
        return greeting(origin, voice_path(key, 1))
    if request.method == "POST":
        raw = await request.body()
        if len(raw) > 32768:
            raise HTTPException(413)
        params = FormData(parse_qsl(raw.decode("utf-8", errors="replace"), keep_blank_values=True))
    else:
        params = request.query_params
    expire(time.monotonic())
    if key not in sessions:
        if turn != 1 or len(sessions) >= 128:
            raise HTTPException(409 if turn != 1 else 503)
        sessions[key] = begin_for_key(caller)
        sessions[key].dialogue = Call()
        sessions[key].replies[0] = b""
    session = sessions[key]
    return await reply(request, session, turn, origin, params, key)

@router.post("/twilio/voice")
@router.post("/twilio/voice/{turn}")
async def incoming(request: Request, turn: int = 0):
    form, origin = await verified_form(request)
    return await signed_turn(request, form, origin, turn)

async def signed_turn(request, form, origin, turn, menu_started=False):
    now = time.monotonic()
    expire(now)
    sid = form["CallSid"]
    if sid not in sessions:
        if (turn != 0 and not menu_started) or len(sessions) >= 128:
            raise HTTPException(409 if turn else 503)
        outbound = form.get("Direction", "").startswith("outbound")
        sessions[sid] = begin(form.get("To" if outbound else "From", ""))
        if (outbound or menu_started) and sessions[sid].resume:
            sessions[sid].dialogue = Call()
        if menu_started:
            sessions[sid].replies[0] = b""
        LOG.info("Twilio voice call accepted")
    return await reply(request, sessions[sid], turn, origin, form)

async def reply(request, session, turn, origin, form, callback_id=None):
    async with session.lock:
        if turn not in session.replies:
            if turn != len(session.replies) or turn > LAST_TURN:
                raise HTTPException(409)
            text, question = session.dialogue.prompt(), ""
            if turn:
                text, question = await answer(session, form, request.app.state.voice)
            session.updated = time.monotonic()
            session.replies[turn] = build_twiml(session, turn, origin, text, question, callback_id)
            if callback_id and session.dialogue.step != "language":
                language_chosen(callback_id)
            LOG.info("Twilio turn %d: %s", turn, session.dialogue.step)
        return Response(session.replies[turn], media_type="application/xml",
                        headers={"Cache-Control": "no-store"})

@router.get("/twilio/audio/{key}.wav")
async def audio(request: Request, key: str):
    clip = clips.get(key)
    if not clip or clip.expires <= time.monotonic():
        raise HTTPException(404)
    async with clip.lock:
        if not clip.audio:
            if clip.welcome:
                pcm = request.app.state.welcome
            else:
                voice = request.app.state.voice
                text = clip.text
                if clip.question and clip.matches:
                    try:
                        text = await asyncio.wait_for(voice.explain(clip.question, clip.language, clip.matches), 4)
                    except (asyncio.TimeoutError, httpx.HTTPError, ValueError, KeyError, IndexError):
                        pass
                pcm = await voice.speak(text, clip.language)
            clip.audio = wav(pcm)
    return Response(clip.audio, media_type="audio/wav", headers={"Cache-Control": "private, max-age=60"})
