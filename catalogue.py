"""Refresh the two reviewed official sources; publish only a complete snapshot."""
import hashlib
import json
import os
import re
import sqlite3
import tempfile
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup
from pydantic import BaseModel, ConfigDict, Field
from typing import Literal

ROOT = Path(__file__).resolve().parent
FILE = ROOT / "schemes.json"
PM = "https://common-pmegp.msme.gov.in/Home/"
TN = "https://www.msmeonline.tn.gov.in/twees/"
REFERRAL = "Contact your district's District Industries Centre for small-business guidance."

def get(url):
    response = requests.get(url, timeout=(5, 25), headers={"User-Agent": "SarasAIPrototype/1.0"})
    response.raise_for_status()
    if urlparse(response.url).hostname != urlparse(url).hostname or not response.url.startswith("https://"):
        raise ValueError("Unexpected source redirect")
    return response

def clean(value):
    return " ".join(BeautifulSoup(value, "html.parser").get_text(" ", strip=True).split())

def tn_rows(page):
    soup = BeautifulSoup(get(TN + page).content, "html.parser")
    return [" ".join(x.stripped_strings) for x in soup.select("li") if x.select_one("i.fa-arrow-circle-o-right")]

def require(text, phrases):
    for phrase in phrases:
        if phrase.casefold() not in text.casefold():
            raise ValueError(f"Official guidance changed. Review required for {phrase!r}")

def refresh():
    payload = get(PM + "GetFAQDataHomePage").json()
    faq = {row["Question"].strip(): clean(row["Answer"]) for row in payload["data"]}
    pm = {
        "eligibility": faq["What are the eligibility criteria of the PMEGP scheme?"],
        "benefit": next(v for k, v in faq.items() if "How much margin money" in k),
        "documents": faq["What documents do I need to submit?"],
        "application": faq["How can I apply for PMEGP online?"],
        "offline": faq["How can I find support or help during the application?"],
    }
    require(" ".join(pm.values()), ["above 18", "only for new projects", "no income ceiling",
            "5 lakhs", "VIII standard", "subsidy", "Aadhaar", "PAN", "Project Report", "District Industries"])
    overview = tn_rows("twees_desc.php")
    documents = tn_rows("twees_docs.php")
    tn = {"overview": overview, "documents": documents}
    require(" ".join(overview), ["women/Transgender", "18-55", "Rs.10.00 lakh", "25%", "Rs.2.00 lakh",
                                "Domicile of Tamilnadu", "No Ceiling on Income"])
    require(" ".join(documents), ["Ration Card", "Project Report", "Quotation", "Bank Passbook"])
    records = {
        "PMEGP": {"name": "Prime Minister's Employment Generation Programme", "facts": pm,
                  "sources": [PM + "FAQ", PM + "GetFAQDataHomePage"]},
        "TWEES": {"name": "Tamil Nadu Women Entrepreneurs Empowerment Scheme", "facts": tn,
                  "sources": [TN + "twees_desc.php", TN + "twees_docs.php"]},
    }
    # The spoken summaries and match rules were reviewed against this evidence.
    # Changes require review, even if the page still contains some expected phrases.
    digest = hashlib.sha256(json.dumps(records, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    reviewed = ROOT / "reviewed.sha256"
    if not reviewed.exists() or reviewed.read_text().strip() != digest:
        raise ValueError("New evidence requires review. Candidate SHA-256: " + digest)
    stamp = datetime.now(timezone.utc).isoformat()
    snapshot = {"retrieved_utc": stamp, "sha256": digest, "schemes": records}
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=ROOT, delete=False) as tmp:
        json.dump(snapshot, tmp, ensure_ascii=False, indent=2)
    os.replace(tmp.name, FILE)
    return stamp

class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    activity: Literal["tailoring", "repair", "other"]
    stage: Literal["new", "existing"]
    state: str = Field(min_length=2, max_length=70)
    district: str = Field(min_length=2, max_length=70)
    location_confirmed: bool
    age_band: Literal["under18", "18", "19to55", "over55"]
    # Deliberate pilot scope: new service projects costing up to five lakh rupees.
    within_budget: bool
    tn_scheme_requested: bool = False
    query: str = Field(default="", max_length=160)

def search(records, query):
    # Add the activities reviewed for this pilot to the ministry's broader sector terms.
    aliases = "tailoring tailor sewing stitching தையல் repair repairs பழுது"
    tokens = [token.replace('"', '""') for token in query.split() if any(c.isalnum() for c in token)]
    if not tokens:
        return []
    with sqlite3.connect(":memory:") as db:
        db.execute("CREATE VIRTUAL TABLE schemes USING fts5(id, title, aliases, evidence)")
        for code, row in records.items():
            db.execute("INSERT INTO schemes VALUES (?,?,?,?)",
                       (code, row["name"], aliases, json.dumps(row["facts"], ensure_ascii=False)))
        expression = " OR ".join('"' + token + '"' for token in tokens[:20])
        return [r[0] for r in db.execute("SELECT id FROM schemes WHERE schemes MATCH ? ORDER BY rank, id",
                                         (expression,))]

def lookup(profile, path=FILE):
    snapshot = json.loads(path.read_text(encoding="utf-8"))
    result = {"matches": [], "next_step": REFERRAL, "retrieved_utc": snapshot["retrieved_utc"]}
    if datetime.now(timezone.utc) - datetime.fromisoformat(snapshot["retrieved_utc"]) > timedelta(days=30):
        return dict(result, status="source_refresh_required")
    if not profile.location_confirmed:
        return dict(result, status="confirm_location")
    tn_residence = profile.state.casefold().strip().replace(" ", "") in ("tamilnadu", "தமிழ்நாடு")
    if profile.activity != "other" and profile.stage == "new" and profile.within_budget:
        ids = []
        if profile.age_band in ("18", "19to55") and tn_residence and profile.tn_scheme_requested:
            ids.append("TWEES")
        if profile.age_band in ("19to55", "over55"):
            ids.append("PMEGP")
        found = search(snapshot["schemes"], profile.query or profile.activity)
        for scheme_id in ids:
            if scheme_id not in found:
                continue
            result["matches"].append({"id": scheme_id, **snapshot["schemes"][scheme_id]})
    return dict(result, status="possible_matches" if result["matches"] else "no_reviewed_match")

if __name__ == "__main__":
    print("Refreshed both official scheme records:", refresh())

