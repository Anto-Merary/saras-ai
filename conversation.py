"""Bilingual telephone dialogue. No microphone, browser, or client-side model."""
import re
from dataclasses import dataclass, field

from catalogue import Profile, lookup

# Each prompt asks one question. Keypad choices work even if ASR fails.
KEYPAD = {
    "resume": ("To continue your recent call press one. For a new call press two.",
               "முந்தைய அழைப்பைத் தொடர ஒன்றை அழுத்தவும். புதிதாகத் தொடங்க இரண்டை அழுத்தவும்."),
    "language": ("For English press two. தமிழுக்கு ஒன்றை அழுத்துங்கள்.",
                 "தமிழுக்கு ஒன்றை அழுத்துங்கள். For English press two."),
    "activity": ("What business would you like support for? Say what you do, or press one for tailoring, two for repairs, or three for another need.",
                 "என்ன தொழிலுக்கு உதவி வேண்டும்? சொல்லுங்கள். தையலுக்கு ஒன்று, பழுது பார்க்க இரண்டை, வேறு தேவைக்கு மூன்றை அழுத்துங்கள்."),
    "stage": ("Is this a new business? Press one for a new business, or two if it is already running.",
              "புதிதாகத் தொழில் தொடங்கப் போகிறீர்களா? புதிய தொழிலுக்கு ஒன்று, ஏற்கனவே நடக்கும் தொழிலுக்கு இரண்டை அழுத்துங்கள்."),
    "state": ("Which state is your permanent home? Say the state name, or press one for Tamil Nadu.",
              "உங்கள் சொந்த மாநிலம் எது? மாநிலத்தின் பெயரைச் சொல்லுங்கள். தமிழ்நாடு என்றால் ஒன்றை அழுத்துங்கள்."),
    "district": ("Which district do you live in? Say its name, or press one for Madurai.",
                 "நீங்கள் எந்த மாவட்டத்தில் வசிக்கிறீர்கள்? பெயரைச் சொல்லுங்கள். மதுரை என்றால் ஒன்றை அழுத்துங்கள்."),
    "confirm": ("I heard {state}, {district}. Is that correct? Press one for yes, two to correct it.",
                "{state}, {district} என்று கேட்டேன். சரியா? ஆம் என்றால் ஒன்று, மாற்ற இரண்டை அழுத்துங்கள்."),
    "age": ("Which age group are you in? Press one for under eighteen, two for exactly eighteen, three for nineteen to fifty-five, or four for over fifty-five.",
            "உங்கள் வயது எந்தப் பிரிவில் வருகிறது? பதினெட்டுக்குக் கீழே ஒன்று, சரியாகப் பதினெட்டு என்றால் இரண்டு, பத்தொன்பது முதல் ஐம்பத்தைந்து வரை மூன்று, அதற்கு மேல் நான்கு."),
    "budget": ("Is the project cost five lakh rupees or less? Press one for yes or two for no.",
               "தொழில் தொடங்கும் செலவு ஐந்து லட்சம் ரூபாய் அல்லது அதற்குக் குறைவா? ஆம் என்றால் ஒன்று, இல்லை என்றால் இரண்டு."),
    "interest": ("Would you also like to hear about a Tamil Nadu scheme for women and transgender entrepreneurs? Press one for yes, two to skip.",
                 "பெண்கள் மற்றும் திருநர் தொழில்முனைவோருக்கான தமிழ்நாடு திட்டத்தைப் பற்றியும் கேட்க விரும்புகிறீர்களா? ஆம் என்றால் ஒன்று, வேண்டாம் என்றால் இரண்டு."),
}
PROMPTS = {
    "language": ("Which language would you like to speak, Tamil or English?", "தமிழில் பேசலாமா, ஆங்கிலத்தில் பேசலாமா?"),
    "resume": ("Would you like to continue where we left off, or start over?", "விட்ட இடத்திலிருந்து தொடரலாமா, புதிதாகப் பேசலாமா?"),
    "activity": ("Tell me about the business you need help with.", "என்ன தொழிலுக்கு உதவி தேவை? உங்கள் வார்த்தைகளிலேயே சொல்லுங்க."),
    "stage": ("Have you already started this business, or are you still planning it?", "இந்தத் தொழிலை ஏற்கனவே நடத்துறீங்களா, இனிமேல்தான் தொடங்கப் போறீங்களா?"),
    "state": ("Which state do you live in?", "நீங்க எந்த மாநிலத்தில் வசிக்கிறீங்க?"),
    "district": ("And which district do you live in?", "எந்த மாவட்டத்தில் வசிக்கிறீங்க?"),
    "confirm": ("Just to check, you live in {district}, {state}. Did I get that right?", "நீங்க வசிக்கிறது {state} மாநிலம், {district} மாவட்டம். சரியா?"),
    "age": ("Some schemes have age limits. How old are you?", "சில திட்டங்களுக்கு வயது வரம்பு இருக்கு. உங்களுக்கு என்ன வயசு?"),
    "budget": ("Do you expect the whole project to cost five lakh rupees or less?", "உங்க தொழிலைத் தொடங்க மொத்தச் செலவு ஐந்து லட்ச ரூபாய்க்குள் இருக்குமா?"),
    "interest": ("Tamil Nadu also has a scheme for women and transgender entrepreneurs. Would you like to hear about it?", "தமிழ்நாட்டில் பெண்களுக்கும் திருநர்களுக்கும் ஒரு தொழில் திட்டம் இருக்கு. அதைப் பற்றியும் சொல்லட்டுமா?"),
}
AGAIN = ("I didn't quite catch that. ", "சரியாகக் கேட்கவில்லை. ")
END = ("You can say repeat to hear that again.", "மறுபடியும் கேட்கணும்னா, மீண்டும் என்று சொல்லுங்க.")
ASK = ("What would you like to know about applying?", "விண்ணப்பிக்கிறது பற்றி வேற என்ன தெரிஞ்சுக்க விரும்புறீங்க?")
OFFICE = ("Before paying for equipment, visit the District Industries Centre serving your district. Ask for the current application checklist.",
          "கருவி வாங்கும் முன் உங்கள் மாவட்டத் தொழில் மையத்துக்குச் செல்லுங்கள். விண்ணப்பிக்கத் தேவையான ஆவணங்களின் தற்போதைய பட்டியலைக் கேளுங்கள்.")
NONE = ("I couldn't find a reliable match in the two small-business schemes I checked. For business support, ask your District Industries Centre about other schemes.",
        "நான் பார்த்த இரண்டு சிறுதொழில் திட்டங்களில் பொருத்தமான திட்டம் கிடைக்கவில்லை. வேறு தொழில் உதவித் திட்டங்கள் பற்றி உங்கள் மாவட்டத் தொழில் மையத்தில் கேளுங்கள்.")
PM = ("PMEGP could help with a new business like yours. It combines a bank loan with a subsidy. You'll usually need a photo, Aadhaar, PAN and a project report.",
      "புதிதாகத் தொழில் தொடங்க பி எம் ஈ ஜி பி உதவலாம். வங்கிக் கடனோடு மானியமும் கிடைக்க வாய்ப்பு இருக்கு. புகைப்படம், ஆதார், பான் அட்டை, தொழில் திட்ட அறிக்கை பொதுவாகத் தேவைப்படும்.")
TW = ("One option is TWEES. For eligible women and transgender entrepreneurs in Tamil Nadu, it can cover 25 percent of the project cost, up to two lakh rupees. Have your ration card, bank passbook, project report and supplier quotation ready.",
      "ட்வீஸ் ஒரு வாய்ப்பு. தமிழ்நாட்டில் தகுதியுள்ள பெண்களுக்கும் திருநர்களுக்கும் தொழில் செலவில் 25 சதவீதம் வரை மானியம் கிடைக்கலாம். அதிகபட்சம் இரண்டு லட்சம் ரூபாய். குடும்ப அட்டை, வங்கி பாஸ்புக், திட்ட அறிக்கை, விற்பனையாளரின் விலைப்புள்ளி ஆகியவற்றைத் தயாராக வையுங்க.")

def contains(text, words):
    return any(re.search(r"\b" + re.escape(w) + r"\b", text) for w in words)

def choice(text, options):
    for digit, words in enumerate(options, 1):
        if text == str(digit) or contains(text, words):
            return digit
    return 0

@dataclass
class Call:
    language: str = "en-IN"
    step: str = "language"
    values: dict = field(default_factory=dict)
    return_to: str = "activity"
    matches: list = field(default_factory=list)
    stale: bool = False

    def say(self, pair):
        return pair[self.language == "ta-IN"]

    def prompt(self):
        if self.step == "result":
            if self.stale:
                body = self.say(("My scheme information needs an update. Please check directly with the District Industries Centre.",
                                 "திட்டத் தகவலைப் புதுப்பிக்க வேண்டும். மாவட்டத் தொழில் மையத்தில் நேரடியாகக் கேளுங்கள்."))
            elif not self.matches:
                body = self.say(NONE)
            else:
                body = " ".join([self.say(TW if code == "TWEES" else PM) for code in self.matches] + [self.say(OFFICE)])
            return body + " " + self.say(ASK if self.matches else END)
        return self.say(PROMPTS[self.step]).format(**self.values)

    def recovery(self, keypad=False):
        if self.step == "language" or (keypad and self.step in KEYPAD):
            if self.step != "district" or self.values.get("state","").casefold().replace(" ","") in ("tamilnadu","தமிழ்நாடு"):
                return self.say(KEYPAD[self.step]).format(**self.values)
        return self.say(AGAIN) + self.prompt()

    def advance(self):
        v = self.values
        if v.get("activity") == "other" or v.get("stage") == "existing" or v.get("age_band") == "under18":
            self.matches, self.stale, self.step = [], False, "result"
            return self.prompt()
        for field_name, question in (("activity","activity"), ("stage","stage"), ("state","state"),
                                     ("district","district"), ("location_confirmed","confirm"),
                                     ("age_band","age"), ("within_budget","budget")):
            if field_name not in v or (field_name == "location_confirmed" and not v[field_name]):
                self.step = question
                return self.prompt()
        tamil_nadu = v["state"].casefold().replace(" ", "") in ("tamilnadu","தமிழ்நாடு")
        if tamil_nadu and v["within_budget"] and v["age_band"] in ("18","19to55") and "tn_scheme_requested" not in v:
            self.step = "interest"
            return self.prompt()
        result = lookup(Profile(**v))
        self.stale = result["status"] == "source_refresh_required"
        self.matches = [record["id"] for record in result["matches"]]
        self.step = "result"
        return self.prompt()

    def answer(self, words, keypad=False):
        text = re.sub(r"[.!?,]+$", "", words.strip().lower()).strip()
        if text in ("keypad", "menu", "keypad options"):
            return self.recovery(keypad=True)
        if not text:
            return self.recovery()
        if text in ("0", "repeat", "repeat that", "say that again", "மீண்டும்"):
            return self.prompt()
        if text == "*":
            if self.step != "language":
                self.return_to, self.step = self.step, "language"
            return self.prompt()
        if text in ("tamil", "english", "தமிழ்", "ஆங்கிலம்", "switch to tamil", "switch to english",
                    "in tamil", "in english", "speak tamil", "speak english"):
            self.language = "en-IN" if text in ("english", "ஆங்கிலம்", "switch to english", "in english", "speak english") else "ta-IN"
            if self.step == "language":
                self.step = self.return_to
            return self.prompt()
        v = self.values
        yesno = choice(text, [("yes", "correct", "yeah", "right", "yep", "sure", "absolutely", "ஆமாம்", "சரி", "ஆம்"), ("no", "skip", "wrong", "இல்லை")])
        if contains(text, ("no","wrong","not correct","incorrect","not right","do not","don't")):
            yesno = 2
        if self.step == "language":
            n = choice(text, [("tamil", "one", "தமிழ்"), ("english", "two", "ஆங்கிலம்")])
            if n:
                self.language = "ta-IN" if n == 1 else "en-IN"
                self.step = self.return_to
            else:
                return self.recovery()
            return self.prompt()
        elif self.step == "activity":
            n = choice(text, [("tailor", "tailoring", "sewing", "stitching"), ("repair", "repairs", "repairing"), ("other",)])
            if not n and text in ("i want to start a business","start a business","a business","help","i need help","small business"):
                return self.recovery()
            if not n and not keypad and len(text) > 3:
                n = 3
            if n not in (1, 2, 3):
                return self.recovery()
            v["activity"] = ["tailoring", "repair", "other"][n-1]
        elif self.step == "stage":
            n = choice(text, [("new", "start", "starting", "planning", "not yet"), ("already", "existing", "running", "started")])
            if contains(text, ("not started", "haven't started", "have not started", "not running", "haven't opened")):
                n = 1
            if not n:
                return self.recovery()
            v["stage"] = "new" if n == 1 else "existing"
        elif self.step in ("state", "district"):
            if text == "1":
                if self.step == "district" and v.get("state","").lower().replace(" ","") not in ("tamilnadu","தமிழ்நாடு"):
                    return self.recovery()
                place = "Tamil Nadu" if self.step == "state" else "Madurai"
            else:
                place = re.sub(r"^(?:i live in|i am from|my (?:home state|state|district) is|i am in)\s+", "", text)
                place = re.sub(r"\s+(?:state|district)$", "", place)
                if keypad or not (2 <= len(place) <= 60) or not all(c.isalpha() or c in " -'." or "\u0B80" <= c <= "\u0BFF" for c in place):
                    return self.recovery()
                place = place.title() if place.isascii() else place
            v[self.step] = place
        elif self.step == "confirm" and yesno:
            v["location_confirmed"] = yesno == 1
            if yesno == 2:
                v.pop("state",None)
                v.pop("district",None)
        elif self.step == "age":
            if keypad and text in ("1","2","3","4"):
                age = ["under18","18","19to55","over55"][int(text)-1]
            else:
                number = re.fullmatch(r"(?:i(?: am|'m) |my age is )?(\d{1,3})(?: years(?: old)?)?", text)
                if not number or not 1 <= int(number[1]) <= 115:
                    return self.recovery()
                years = int(number[1])
                age = "under18" if years < 18 else "18" if years == 18 else "19to55" if years <= 55 else "over55"
            v["age_band"] = age
        elif self.step == "budget" and yesno:
            v["within_budget"] = yesno == 1
        elif self.step == "interest" and yesno:
            v["tn_scheme_requested"] = yesno == 1
        elif self.step == "result":
            return self.prompt()
        else:
            return self.recovery()
        return self.advance()

