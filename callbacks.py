"""Request a single Twilio callback from the public phone-number form."""
import hashlib
import hmac
import os
import re
import sqlite3
import tempfile
import time
from contextlib import closing
from pathlib import Path
from typing import Literal
from uuid import UUID

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, UUID4

router = APIRouter()
WEB = Path(__file__).with_name("web")
ACTIVE_STATES = {"submitting", "queued", "ringing", "in-progress", "initiated"}
TWILIO_STATES = {"queued", "initiated", "ringing", "in-progress", "completed", "busy",
                 "failed", "no-answer", "canceled"}

class Callback(BaseModel):
    phone: str = Field(min_length=8, max_length=32)
    consent: Literal[True]
    request_id: UUID4

def indian_mobile(value):
    number = re.sub(r"[\s()-]", "", value)
    match = re.fullmatch(r"(?:\+91|91|0)?([6-9][0-9]{9})", number)
    if not match:
        raise HTTPException(422, "Enter a valid 10-digit Indian mobile number.")
    return "+91" + match[1]

def database():
    default = Path(tempfile.gettempdir()) / "scheme-line-callbacks.sqlite3"
    db = sqlite3.connect(os.getenv("SCHEME_CALLBACK_DB", str(default)), timeout=4)
    db.row_factory = sqlite3.Row
    db.execute("""CREATE TABLE IF NOT EXISTS callbacks (
        id TEXT PRIMARY KEY, destination TEXT NOT NULL, created REAL NOT NULL,
        status TEXT NOT NULL, sid TEXT, error TEXT, checked REAL NOT NULL DEFAULT 0)""")
    db.execute("""CREATE TABLE IF NOT EXISTS language_choices (
        id TEXT PRIMARY KEY REFERENCES callbacks(id) ON DELETE CASCADE)""")
    db.execute("PRAGMA foreign_keys = ON")
    return db

def voice_path(key, turn):
    proof = hmac.new(os.environ["SCHEME_LINE_TOKEN"].encode(),
                     f"voice-menu-v1/{key}/{turn}".encode(), hashlib.sha256).hexdigest()
    return f"/twilio/callback/{key}/{turn}/{proof}"

def callback_destination(key, turn, path):
    if not 0 <= turn <= 9 or not hmac.compare_digest(voice_path(key, turn).encode(), path.encode()):
        raise HTTPException(404)
    with closing(database()) as db:
        row = db.execute("SELECT destination FROM callbacks WHERE id=? AND created>? AND status!='failed'",
                         (key, time.time()-900)).fetchone()
    if row is None:
        raise HTTPException(404)
    return row["destination"]

def language_chosen(key):
    with closing(database()) as db, db:
        db.execute("INSERT OR IGNORE INTO language_choices(id) VALUES(?)", (key,))

def dial_config():
    account = os.getenv("TWILIO_ACCOUNT_SID")
    token = os.getenv("TWILIO_AUTH_TOKEN")
    sender = os.getenv("TWILIO_FROM_NUMBER")
    origin = os.getenv("SCHEME_PUBLIC_WSS_ORIGIN", "")
    if not all((account, token, sender)) or not origin.startswith("wss://"):
        raise HTTPException(503, "The callback service is temporarily unavailable.")
    return (f"https://api.twilio.com/2010-04-01/Accounts/{account}/Calls",
            (account, token), sender, callback_origin("https://" + origin[6:].rstrip("/")))

def callback_origin(fallback):
    return os.getenv("CALLBACK_SITE_ORIGIN", "").rstrip("/") or fallback

def receipt(row):
    message = row["error"] or ""
    if row["status"] == "completed":
        with closing(database()) as db:
            chosen = db.execute("SELECT 1 FROM language_choices WHERE id=?", (row["id"],)).fetchone()
        if not chosen:
            message = "The call ended before we received a language choice."
    return {"request_id": row["id"], "status": row["status"], "message": message}

def provider_error(code):
    if code in (21219, 14111):
        return "Twilio can call only verified numbers in this trial. Add this mobile under verified recipients in Twilio."
    if code in (21215, 13227):
        return "Twilio has blocked calls to this destination. Check the account’s India voice dialing permissions."
    if code in (21210, 21212, 21606):
        return "Twilio did not accept the trial calling number for this mobile."
    if code == 21211:
        return "Twilio could not dial that mobile number. Check the digits and try again."
    return "Twilio could not place this call." + (f" Twilio code {code}." if isinstance(code, int) else "")

@router.get("/")
def landing():
    return FileResponse(WEB / "index.html", headers={"Cache-Control":"no-cache"})

@router.post("/api/callbacks")
async def request_callback(body: Callback, request: Request):
    endpoint, auth, sender, origin = dial_config()
    visitor_origin = request.headers.get("origin")
    site_origin = os.environ.get("CALLBACK_SITE_ORIGIN", "").rstrip("/")
    if visitor_origin and visitor_origin not in {origin, site_origin, "http://127.0.0.1:8127", "http://localhost:8127"}:
        raise HTTPException(403, "Open the callback page to request a call.")
    dest = indian_mobile(body.phone)
    key = str(body.request_id)
    target = hmac.new(os.environ["SCHEME_LINE_TOKEN"].encode(), dest.encode(), hashlib.sha256).hexdigest()
    now = time.time()
    with closing(database()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("DELETE FROM callbacks WHERE created < ?", (now - 86400,))
        old = db.execute("SELECT * FROM callbacks WHERE id=?", (key,)).fetchone()
        if old:
            if old["destination"] != target:
                raise HTTPException(409, "Please start a new call request.")
            return receipt(old)
        recent = db.execute("SELECT count(*) FROM callbacks WHERE destination=? AND created>?",
                            (target, now - 90)).fetchone()[0]
        hourly = db.execute("SELECT count(*) FROM callbacks WHERE created>?", (now-3600,)).fetchone()[0]
        if recent or hourly >= 18:
            raise HTTPException(429, "A call was requested recently. Please wait before trying again.")
        db.execute("INSERT INTO callbacks(id,destination,created,status) VALUES(?,?,?,'submitting')",
                   (key, target, now))
    error, sid = "", None
    try:
        async with httpx.AsyncClient(timeout=12) as client:
            res = await client.post(endpoint + ".json", auth=auth, data={
                "From": sender, "To": dest, "Url": origin + voice_path(key, 0),
            })
        result = res.json()
        if res.is_success and re.fullmatch(r"CA[0-9a-fA-F]{32}", str(result.get("sid", ""))):
            status, sid = result.get("status", "queued"), result["sid"]
            if status not in TWILIO_STATES:
                status = "queued"
        elif 400 <= res.status_code < 500:
            status, error = "failed", provider_error(result.get("code"))
        else:
            status, error = "unknown", "Twilio has not confirmed the request. Wait a moment before requesting another call."
    except (httpx.HTTPError, ValueError):
        status, error = "unknown", "Twilio has not confirmed the request. Your phone may still ring."
    with closing(database()) as db, db:
        db.execute("UPDATE callbacks SET status=?,sid=?,error=?,checked=? WHERE id=?",
                   (status, sid, error, time.time(), key))
    return {"request_id": key, "status": status, "message": error}

@router.get("/api/callbacks/{request_id}")
async def callback_status(request_id: UUID):
    key = str(request_id)
    now = time.time()
    with closing(database()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM callbacks WHERE id=? AND created>?", (key, now-86400)).fetchone()
        if not row:
            raise HTTPException(404, "Call request expired.")
        if row["status"] == "submitting" and now-row["created"] > 30:
            return {"request_id":key,"status":"unknown","message":"The call request could not be confirmed."}
        if row["status"] not in ACTIVE_STATES or not row["sid"] or row["checked"] > now-3:
            return receipt(row)
        db.execute("UPDATE callbacks SET checked=? WHERE id=?", (now, key))
    endpoint, auth, _, _ = dial_config()
    try:
        async with httpx.AsyncClient(timeout=5) as client:
            res = await client.get(f"{endpoint}/{row['sid']}.json", auth=auth)
        res.raise_for_status()
        status = res.json().get("status")
    except (httpx.HTTPError, ValueError):
        return receipt(row)
    if status in TWILIO_STATES:
        with closing(database()) as db, db:
            db.execute("UPDATE callbacks SET status=? WHERE id=? AND checked=?", (status,key,now))
            row = db.execute("SELECT * FROM callbacks WHERE id=?", (key,)).fetchone()
    return receipt(row)
