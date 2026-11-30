"""Interpret a spoken turn, then let the reviewed lookup and dialogue select the next question."""
import asyncio
import re
from typing import Literal

import httpx
from pydantic import BaseModel, Field, StrictBool

from conversation import contains


class Facts(BaseModel):
    activity: Literal["tailoring","repair","other"] | None = None
    stage: Literal["new","existing"] | None = None
    state: str | None = Field(None, min_length=2, max_length=65)
    district: str | None = Field(None, min_length=2, max_length=65)
    age: int | None = Field(None, strict=True, ge=1, le=115)
    cost: int | None = Field(None, strict=True, ge=0, le=10**12)
    answer: StrictBool | None = None


def quick_facts(words):
    """Keep the familiar business opening usable even during a speech-model timeout."""
    text = words.casefold()
    data = {}
    if contains(text, ("tailoring","tailor","sewing","stitching")) or "தையல்" in text:
        data["activity"] = "tailoring"
    elif contains(text, ("repairs","repair","repairing")) or "பழுது" in text:
        data["activity"] = "repair"
    if re.search(r"\b(?:want to start|plan(?:ning)? to (?:start|open)|haven't started|not yet started)\b", text) or "தொடங்க விரும்பு" in text:
        data["stage"] = "new"
    elif re.search(r"\b(?:i (?:already )?run|already (?:running|started))\b", text):
        data["stage"] = "existing"
    return Facts(**data)


async def spoken_reply(call, words, voice):
    words = words.strip()[:450]
    text = words.strip(" .,!?”").casefold()
    if not text:
        return call.recovery()
    if call.step == "activity" and not re.search(r"business|shop|tailor|repair|தொழில்|கடை",text):
        if re.search(r"scholarship|student loan|college fees|கல்வி உதவித்?\s*தொகை|கல்விக்?\s*கடன்",text):
            call.values["activity"] = "other"
            return call.advance()
    basic = {
        "tamil":"tamil", "tamil please":"tamil", "தமிழ்":"tamil", "தமிழில்":"tamil",
        "english":"english", "english please":"english", "ஆங்கிலம்":"english", "இங்கிலீஷ்":"english",
        "repeat":"repeat", "மீண்டும்":"repeat", "repeat that":"repeat", "say that again":"repeat",
        "keypad":"keypad", "menu":"keypad", "keypad options":"keypad",
    }
    if text in basic or text in ("switch to tamil","switch to english","in english","in tamil"):
        return call.answer(basic.get(text,text))
    if call.step in ("state","district") and text in ("yes","yeah","correct","that's right","no","no thanks","ஆமாம்","இல்லை","சரி"):
        return call.prompt()
    if call.step == "state" and text.replace(" ","") in ("tamilnadu","தமிழ்நாடு"):
        return call.answer("Tamil Nadu")
    if call.step == "district" and text in ("madurai","மதுரை"):
        return call.answer("Madurai")
    language = re.fullmatch(r"(?:can (?:we|you) (?:speak|talk) (?:in )?|i(?:'d like| prefer) |let's (?:speak|talk) (?:in )?)(tamil|english)(?: please)?", text)
    if language:
        return call.answer(language[1])
    if re.fullmatch(r"(?:can you |could you |please )?(?:repeat(?: that)?|say (?:that|it) again)(?: please)?", text):
        return call.prompt()
    if re.search(r"\b(?:what(?:'s| is)|what do you mean by) (?:a |the )?subsidy\b|மானியம் (?:என்றால்|என்ன)",text):
        return call.say(("A subsidy is money the government contributes toward an eligible project. ",
                         "மானியம் என்றால், தகுதியுள்ள தொழிலுக்கு அரசாங்கம் தரும் நிதி உதவி. ")) + call.prompt()
    if call.step in ("age","state","district","confirm","budget") and re.search(r"\bwhy (?:do you|are you|is)|ஏன்|எதற்கு",text):
        reasons = {"age":("The two schemes have different age rules. ", "இந்த இரண்டு திட்டங்களுக்கும் வயது விதிகள் வேறு. "),
                   "budget":("This pilot checks projects costing up to five lakh rupees. ", "இந்தச் சேவையில் ஐந்து லட்சம் ரூபாய் வரையுள்ள திட்டங்களைப் பார்க்கிறேன். ")}
        return call.say(reasons.get(call.step,("One of the schemes is for Tamil Nadu residents. ", "ஒரு திட்டம் தமிழ்நாட்டில் வசிப்பவர்களுக்கானது. "))) + call.prompt()
    if call.step in ("confirm","budget","interest"):
        if text in ("yes","yep","yeah","sure","correct","that's right","that's correct","right","yes please","ஆம்","ஆமாம்","சரி"):
            return call.answer("yes")
        if text in ("no","nope","no thanks","no thank you","skip","wrong","இல்லை","வேண்டாம்"):
            return call.answer("no")
    if call.step == "age" and re.fullmatch(r"\d{1,3}",text):
        return call.answer(text)

    try:
        data = await asyncio.wait_for(voice.turn_facts(call.step, words), timeout=2.8)
        facts = Facts.model_validate(data)
    except (asyncio.TimeoutError, httpx.HTTPError, TypeError, ValueError, IndexError, KeyError):
        facts = quick_facts(words)
    before = call.step
    if before == "language":
        if not facts.activity:
            return call.recovery()
        if re.search(r"[\u0b80-\u0bff]",words):
            call.language = "ta-IN"
        call.step = call.return_to
    v = call.values
    updates = {k:getattr(facts,k) for k in ("activity","stage") if getattr(facts,k)}
    for field in ("state","district"):
        place = getattr(facts,field)
        if place and all(c.isalpha() or c in " -'." or "\u0b80" <= c <= "\u0bff" for c in place):
            updates[field] = re.sub(r"\s+(?:district|state)$","",place.strip(),flags=re.I)
    if facts.age is not None:
        years = facts.age
        updates["age_band"] = "under18" if years < 18 else "18" if years == 18 else "19to55" if years <= 55 else "over55"
    if facts.cost is not None:
        updates["within_budget"] = facts.cost <= 500000
    moved = any(field in updates and updates[field].casefold() != str(v.get(field,"")).casefold() for field in ("state","district"))
    if moved:
        v.pop("location_confirmed",None)
        if "state" in updates and "state" in v and v["state"].casefold() != updates["state"].casefold() and "district" not in updates:
            v.pop("district",None)
    v.update(updates)
    use_answer = before == "interest" or (before == "confirm" and not moved) or (before == "budget" and facts.cost is None)
    if facts.answer is not None and use_answer:
        return call.answer("yes" if facts.answer else "no")
    if updates:
        next_question = call.advance()
        if before in ("language","activity") and call.step in ("stage","state","district"):
            acknowledgement = {"tailoring":("Okay, a tailoring business. ", "சரி, தையல் தொழில். "),
                               "repair":("Okay, a repair business. ", "சரி, பழுது பார்க்கும் தொழில். ")}
            return call.say(acknowledgement[v["activity"]]) + next_question
        return next_question
    if before == "activity" or before == "language":
        return call.say(("What kind of work would the business do?", "என்ன மாதிரி வேலை செய்யப் போறீங்க?")) if before == "activity" else call.recovery()
    if before in ("state","district"):
        return call.recovery()
    return call.answer(words)
