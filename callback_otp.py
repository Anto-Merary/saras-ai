"""SMS verification for one callback. Only Twilio handles the one-time code."""
import os
import re
import time
from contextlib import closing

import httpx
from fastapi import HTTPException


def service_url():
    sid = os.getenv("TWILIO_VERIFY_SERVICE_SID", "")
    if not re.fullmatch(r"VA[0-9a-fA-F]{32}", sid):
        raise HTTPException(503, "SMS verification is unavailable. Please contact the organizer.")
    return f"https://verify.twilio.com/v2/Services/{sid}"


async def start(database, key, target, phone, auth):
    url = service_url() + "/Verifications"
    now = time.time()
    with closing(database()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("DELETE FROM otp_requests WHERE created<?", (now-86400,))
        old = db.execute("SELECT * FROM otp_requests WHERE id=?", (key,)).fetchone()
        if old:
            if old["destination"] != target:
                raise HTTPException(409, "Start a new verification for this mobile.")
            if old["state"] == "pending" and old["created"] > now-600:
                return {"status":"code_sent"}
            raise HTTPException(409, "This request has already been used. Request a new code.")
        send_count, last_sent = db.execute(
            "SELECT count(*),max(created) FROM otp_requests WHERE destination=? AND created>?",
            (target, now-3600)).fetchone()
        total = db.execute("SELECT count(*) FROM otp_requests WHERE created>?", (now-3600,)).fetchone()[0]
        if (last_sent and last_sent > now-60) or send_count >= 4 or total >= 30:
            raise HTTPException(429, "Too many code requests. Please wait before requesting another SMS.")
        db.execute("INSERT INTO otp_requests(id,destination,created,state) VALUES(?,?,?,'sending')",(key,target,now))
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            res = await client.post(url, auth=auth, data={"To":phone,"Channel":"sms"})
        result = res.json()
    except (httpx.HTTPError, ValueError):
        raise HTTPException(503, "SMS delivery could not be confirmed. Wait a minute before trying again.")
    if not res.is_success or result.get("status") != "pending" or not re.fullmatch(r"VE[0-9a-fA-F]{32}",str(result.get("sid",""))):
        if res.status_code == 429 or result.get("code") == 60203:
            raise HTTPException(429, "Too many SMS requests. Please try again later.")
        raise HTTPException(503, "Twilio could not send the SMS. Please contact the organizer.")
    with closing(database()) as db, db:
        db.execute("UPDATE otp_requests SET state='pending',sid=? WHERE id=?", (result["sid"],key))
    return {"status":"code_sent"}


async def check(database, key, target, phone, code, auth):
    now = time.time()
    with closing(database()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM otp_requests WHERE id=?", (key,)).fetchone()
        if not row or row["destination"] != target or row["created"] <= now-600:
            raise HTTPException(410, "Request a new SMS code for this mobile.")
        if row["state"] == "approved":
            return
        if row["state"] == "checking" and row["last_check"] > now-20:
            raise HTTPException(409, "Verification is already in progress.")
        if row["state"] not in ("pending","checking") or row["attempts"] >= 5:
            raise HTTPException(410, "That code is no longer active. Request a new SMS code.")
        if not code:
            raise HTTPException(422, "Enter the six-digit code sent to your mobile.")
        db.execute("UPDATE otp_requests SET state='checking',attempts=attempts+1,last_check=? WHERE id=?",(now,key))
    state = "pending"
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            res = await client.post(service_url()+"/VerificationCheck",auth=auth,data={"To":phone,"Code":code})
        result = res.json()
        if res.is_success and result.get("status") == "approved" and result.get("sid") == row["sid"] and result.get("to") == phone:
            state = "approved"
        elif res.status_code == 404 or result.get("code") == 60202:
            state = "expired"
            raise HTTPException(410, "That code has expired or has been used. Request a new SMS code.")
        elif res.status_code == 429:
            raise HTTPException(429, "Too many verification attempts. Please wait.")
        elif res.is_success and result.get("status") == "pending":
            raise HTTPException(422, "That code didn’t match. Check the six digits and try again.")
        else:
            raise HTTPException(503, "Twilio could not confirm the code. Please try again.")
    except (httpx.HTTPError, ValueError):
        raise HTTPException(503, "Verification could not be confirmed. Please try again.")
    finally:
        with closing(database()) as db, db:
            db.execute("UPDATE otp_requests SET state=? WHERE id=? AND state='checking' AND last_check=?",(state,key,now))
