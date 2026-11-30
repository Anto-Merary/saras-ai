# Saras AI

Request a call on your verified Indian mobile, choose Tamil or English, and ask about support for a small business. The caller needs an ordinary voice connection. The server handles scheme lookup and spoken answers. This is an independent prototype.

The public callback page is [Saras AI](https://saras-ai-india.netlify.app/). Netlify serves `web/index.html` and a static copy of `welcome.wav` under `/twilio/welcome.wav`. The rules in `web/_redirects` forward callbacks and voice turns to the Python service. Keep that service and its tunnel running for live calls. If the tunnel address changes, update the rules and republish the site. Set `CALLBACK_SITE_ORIGIN` to the public site URL when running the voice service.

## Current demo

### Twilio Voice trial

Open the public HTTPS site at its root, enter your own Indian mobile and press **Send code**. Enter the six-digit SMS code on the same page, then press **Verify & call**. Twilio Verify must approve the code before the server places that callback. The Twilio trial requires a verified destination. Set `TWILIO_FROM_NUMBER` to the trial sender for that recipient. The Windows launcher also reads `../../work/twilio-from.txt`. The server gives Twilio a private URL for this call, valid for 15 minutes. Twilio can fetch the first menu with GET or POST and play the prerecorded Tamil and English welcome. Callers press one for Tamil or two for English, then speak in full sentences. Sarvam extracts relevant details from each reply. The dialogue confirms residence, asks for missing details, and looks up the reviewed schemes. Callers can ask for repetition or keypad options. Each reply has its own signed URL. The browser shows the carrier status and reports when a call ends before a language choice arrives. Set `SCHEME_CALLBACK_DB` to a writable persistent path in a container for the one-day request ledger.

Set `TWILIO_VERIFY_SERVICE_SID` to the service shown in **Try out Verify**. The Windows launcher also reads `../../work/twilio-verify-service.txt`. Twilio handles SMS codes. Saras keeps only the hashed mobile, request ID, provider verification ID and attempt state for up to one day, pruning on subsequent SMS requests. Codes expire after ten minutes. On a trial, Verify sends SMS only to existing verified testers. SMS verification on this site does not enroll a new Twilio tester. [Verify trial restrictions](https://www.twilio.com/docs/usage/trials/try-out-verify)

For multiple trial testers, open **Try out Voice → Start a call → To → Add a verified tester**. After the tester verifies their mobile, select it in **To** and copy the **From** number assigned to it for Voice. Store each verified To/From pair in a private JSON object, keyed by the full Indian mobile number in E.164 format. Set `TWILIO_TRIAL_ROUTES_FILE` to its path. The Windows launcher automatically uses `../../work/twilio-trial-routes.json` when present. The service reads changes on each new request and declines unlisted numbers before dialing. Keep the list outside the public site and Git repository. On a paid deployment, unset the variable, archive the launcher's trial file and set `TWILIO_FROM_NUMBER` to your purchased voice number. [Twilio Voice error 573002](https://www.twilio.com/docs/api/errors/573002)

In Twilio Console, open **Try out Voice → Receive a call → Custom**. Set the webhook to `https://<public-host>/twilio/voice`, choose POST, and save. The number shown under **How to receive a call** is paired with the selected verified caller. Check the country code and your operator's rate before dialing. This demo uses Twilio's supported Gather and Play verbs. Twilio recognizes speech or one keypad digit and Sarvam generates the spoken answers on the server. The trial blocks real-time media streams and limits action hops, so a full nine-answer journey plays the result and ends. During an unfinished journey, redialing from the same caller ID within 15 minutes offers to resume.

Set `TWILIO_AUTH_TOKEN`, `TWILIO_ACCOUNT_SID` and `SCHEME_PUBLIC_WSS_ORIGIN` on the server. The Windows launcher can load the token from Windows user-encrypted storage in the private work folder. Signatures are verified against the public HTTPS origin. Expiring random audio URLs let Twilio fetch only the prompt for that turn. [Twilio trial Voice capabilities](https://www.twilio.com/docs/usage/trials/try-out-voice)

### Exotel Voicebot

The server listens on port 8127. A temporary Cloudflare tunnel was opened for the carrier connection at `wss://hip-sewing-forgot-lesser.trycloudflare.com/calls`. The address works while the computer, server and tunnel are running. The endpoint requires authentication. Use a fixed TLS hostname for a persistent phone line.

The trial flow uses Exotel's HTTPS endpoint resolution. Start the server with the current public hostname, then run the second command in another terminal to get the private HTTPS URL for the Voicebot applet. Exotel retrieves a one-use WebSocket address for each call. Treat the HTTPS URL as a password. On a container deployment, set `SCHEME_PUBLIC_WSS_ORIGIN` to your public WSS origin to enable this route.

```powershell
.\local.ps1 -Endpoint 'wss://hip-sewing-forgot-lesser.trycloudflare.com'
.\local.ps1 -ShowResolver -Endpoint 'wss://hip-sewing-forgot-lesser.trycloudflare.com'
```

## Get a dial-in number

1. For the original caller-free service, request **one Indian 1800 inbound number from Exotel**. Ask Exotel to confirm that the assigned number supports the bidirectional **Voicebot / AgentStream** applet and DTMF. Complete the account holder's KYC and confirm rental, inbound usage charges and activation date with the provider. If you specifically want a mobile-format number, ask for an inbound mobile virtual number and check caller charges. [Exotel toll-free numbers](https://exotel.com/toll-free-numbers/) · [Exotel onboarding](https://docs.exotel.com/business-phone-system/onboarding)
2. In Exotel App Bazaar, connect **Call Start** to **Voicebot** and paste the private HTTPS resolver URL. Use 8,000 Hz, mono, 16-bit linear PCM. Connect the applet's next step to a brief retry-later greeting. [Voicebot setup](https://docs.exotel.com/exotel-agentstream/voicebot-applet) · [Inbound routing](https://developer.exotel.com/docs/agentstream/what-to-use-when)
3. Under **My Numbers**, assign that flow to the activated number. On a permanent deployment, set `EXOTEL_ACCOUNT_SID` in the server environment to validate the account in the start message. Disable request-header and credential logging at any reverse proxy.
4. Dial the assigned number from a handset. Listen for both languages, select one, and speak after the tone. For the Madurai demo, describe a new tailoring business. Confirm Tamil Nadu and Madurai, choose the appropriate age and cost bands, and listen to the result. Ask a follow-up about documents, repeat using zero, then try a call which drops before the result and redial. Check the corresponding call SID and flow in the carrier logs. A handset completing this journey is the final acceptance test.

**If a standard geographic number is sufficient**, Sarvam's native Voice Agents platform also rents Indian numbers after individual or corporate KYC. Its published example rate for 11/79/80-series numbers is ₹59 per 30 days, plus agent minutes, telephony and applicable taxes. These series are geographic. A Sarvam rental routes to a **hosted Sarvam agent**. For that option, connect its API tool to the authenticated scheme lookup below and assign the agent an inbound deployment. The implemented and tested audio adapter here is the direct Exotel path. [Rent from Sarvam](https://docs.sarvam.ai/voice-agents/deploy/telephony/rent-from-sarvam) · [Pricing](https://docs.sarvam.ai/voice-agents/pricing)

## Run on Windows

Python 3.10+ with SQLite FTS5 is required. From this folder:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
.\local.ps1 -Endpoint 'wss://hip-sewing-forgot-lesser.trycloudflare.com'
```

On this workstation the launcher can reuse a Windows user-encrypted Sarvam credential and generated route token under `../../work`. On a fresh workstation it prompts privately for the key. Alternatively set `SARVAM_API_KEY` and `SCHEME_LINE_TOKEN` in the server environment. The route token must have at least 32 characters, generated randomly. Use the working directory layout above or set the environment variables when extracting the ZIP elsewhere.

In another PowerShell terminal in the same environment, run the speech test. It makes billable Sarvam API requests with synthetic phrases. For public ingress, pass the current `wss://` hostname as `-Endpoint`.

```powershell
.\local.ps1 -LiveTest
python -m unittest -v test_phone
python catalogue.py
```

A container can run the same service behind any HTTPS reverse proxy supporting WebSocket upgrades. Inject secrets from the deployment environment. Keep the listener private until TLS and access control are in place. Deploy one worker for this prototype so redials reach the same in-memory checkpoint.

```sh
docker build -t scheme-line .
docker run --rm -p 127.0.0.1:8127:8127 -e SARVAM_API_KEY -e SCHEME_LINE_TOKEN scheme-line
```

## Scheme lookup

The scraper fetches the central MSME portal's public PMEGP FAQ data and Tamil Nadu MSME's TWEES description and document list. It extracts eligibility, benefits, documents and application guidance into `schemes.json`, with source URLs and a UTC timestamp. Server-side SQLite FTS5 searches the snapshot; eligibility filters return at most two possible matches. PMEGP and TWEES both state that income has no ceiling, so the pilot skips the income question. TWEES is an opt-in information request. The department checks the caller's actual circumstances.

The pilot covers **new tailoring or repair service projects in India costing up to ₹5 lakh**. This scope is narrower than either programme's full rules. Applicants outside it hear a referral. It offers an offline next step through the caller's District Industries Centre. It never determines a final award. [PMEGP](https://common-pmegp.msme.gov.in/Home/FAQ) · [TWEES eligibility](https://www.msmeonline.tn.gov.in/twees/twees_desc.php) · [TWEES documents](https://www.msmeonline.tn.gov.in/twees/twees_docs.php)

Run `python catalogue.py` to refresh before a demo. It atomically replaces the snapshot on success. A changed source fails review and preserves the previous snapshot. Compare the official facts, matching rules and both languages' spoken summaries before updating `reviewed.sha256` to the new digest. After 30 days the server refers callers to an official office until a refresh succeeds.

### Server API for lookup or a native Sarvam agent tool

Send `POST /lookup` with JSON and `Authorization: Bearer <SCHEME_LINE_TOKEN>`. The tool returns `status`, `matches` (including official facts and sources), `retrieved_utc` and an offline `next_step`. A hosted Sarvam agent can call the same contract as a **During conversation** HTTP tool named `lookup_schemes`. Store the bearer token as a secret in its workspace. Use the public HTTPS origin for the tool; use WSS only for the direct carrier audio path. [Sarvam HTTP tool](https://docs.sarvam.ai/voice-agents/build/tools/https-tool)

```json
{
  "activity": "tailoring",
  "stage": "new",
  "state": "Tamil Nadu",
  "district": "Madurai",
  "location_confirmed": true,
  "age_band": "19to55",
  "within_budget": true,
  "tn_scheme_requested": true,
  "query": "tailoring"
}
```

For the optional hosted agent, use Tamil and English. Ask one short question per turn. Ask callers to confirm their state of domicile and district. Use the API tool only after they confirm. The allowed activities are `tailoring`, `repair` and `other`; stages are `new` and `existing`; age bands are `under18`, `18`, `19to55` and `over55`. The budget flag means at or below ₹5 lakh. Speak only the returned facts and give one offline next step. If the service returns an empty match list, give its referral. Use the caller's chosen language and let them correct it. Provider-specific DTMF and resume must be separately validated on a managed-agent deployment.

## Audio and call state

The direct Exotel adapter receives `start`, `media`, `dtmf`, `mark` and `stop`. It exchanges 8 kHz phone audio with the carrier. Sarvam Saaras transcribes or translates speech into English intents, Bulbul speaks in Tamil or English, and Sarvam chat answers follow-up questions using the retrieved official facts. The voice flow takes turns. DTMF can interrupt playback. Zero repeats and star changes language. The service asks the caller to confirm their location. The incoming phone number does not reliably identify the caller's district.

Unfinished sessions can be resumed for 15 minutes, keyed by an HMAC of the originating number. A new call purges expired checkpoints; restarting the process clears memory. A returning caller chooses whether to resume. A server restart clears these checkpoints. The application writes no caller audio or transcripts to disk. Sarvam receives audio for processing, and carrier recording is controlled separately in the provider account. The public connection is for a small prototype with up to eight simultaneous calls. [Exotel media protocol](https://developer.exotel.com/docs/agentstream/websocket-protocol)


