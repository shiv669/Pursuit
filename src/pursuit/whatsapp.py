"""Twilio WhatsApp ingress. Incoming messages create drafts; coordinators decide."""

import base64
from html import escape
import json
import os
import re
from urllib.parse import parse_qs

from . import recovery
from .commands import CommandError, EventNotFound

_TIME = re.compile(r"^(\d{1,2}):(\d{2})$")
_DELAY = re.compile(r"^DELAY\s+(.+?)\s+TO\s+(\d{1,2}:\d{2})$", re.I)
_WINDOW = re.compile(r"^WINDOW\s+(.+?)\s+FROM\s+(\d{1,2}:\d{2})\s+TO\s+(\d{1,2}:\d{2})$", re.I)
_RESOURCE = re.compile(r"^RESOURCE\s+(.+?)\s+FROM\s+(\d{1,2}:\d{2})\s+TO\s+(\d{1,2}:\d{2})$", re.I)
_LATE = re.compile(r"^(?:i(?:'ll| will) arrive\s+(\d{1,3})\s+minutes?\s+late|(?:the\s+)?(.+?)\s+is delayed\s+by\s+(\d{1,3})\s+minutes?)\.?$", re.I)
_BEFORE = re.compile(r"^(?:the\s+)?(.+?)\s+cannot arrive before\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)\.?$", re.I)


class _FormParameters(dict):
    def getlist(self, key):
        value = self.get(key, [])
        return value if isinstance(value, list) else [value]


def _minute(value):
    match = _TIME.fullmatch(value)
    if not match:
        raise ValueError("Use a 24-hour time such as 15:30.")
    hour, minute = map(int, match.groups())
    if hour > 23 or minute > 59:
        raise ValueError("The time is outside a 24-hour day.")
    return hour * 60 + minute


def parse_message(state, participant, message, message_sid):
    """Interpret one explicit report, or a common unambiguous delay in context."""
    if not isinstance(message, str) or not message.strip() or len(message) > 1200:
        raise ValueError("Send one disruption of at most 1200 characters.")
    from .disruption_language import interpret_event_message
    interpretation = interpret_event_message(state, message, state.get("revision", 0), participant)
    if interpretation.get("decision") == "DRAFT":
        return recovery.ObservedDisruption(**{
            **interpretation["disruption"].__dict__, "disruption_id": message_sid})
    if interpretation.get("certainty") == "ESTIMATE":
        raise ValueError(interpretation["reason"])
    if re.match(r"^\s*i arrived\b", message, re.I) and interpretation.get("decision") != "DRAFT":
        raise ValueError(interpretation.get("reason", "Please clarify the assigned commitment."))
    event = state["event"]
    owners = {key for key, label in state["participants"].items() if label == participant}
    activities = {activity.name.casefold(): activity for activity in event.activities}
    text = message.strip()
    match = _DELAY.fullmatch(text)
    if match:
        name = next((a.name for a in event.activities if a.name.casefold() == match.group(1).casefold()), None)
        if name is None:
            raise ValueError("That activity is not in this event. Ask the coordinator to check its label.")
        if name not in owners:
            raise PermissionError("Your registered participant account cannot report that activity.")
        actual = _minute(match.group(2))
        assumption = f"observed:{name}"
        disruption = recovery.ObservedDisruption(message_sid, assumption,
            state["assumptions"].get(assumption, 0) + 1, (name,),
            actual_start=actual, commitment_id=name)
    else:
        late = _LATE.fullmatch(text)
        before = _BEFORE.fullmatch(text)
        owned = sorted(name for name in owners if name in activities)
        if late:
            if len(owned) != 1:
                raise ValueError("Please name the assigned commitment affected; this number has more than one or no commitment.")
            named_subject = late.group(2)
            if named_subject and named_subject.casefold() not in {participant.casefold(), owned[0].casefold()}:
                raise PermissionError("Your registered participant account cannot report that named commitment.")
            name = owned[0]
            minutes = int(late.group(1) or late.group(3))
            if not 1 <= minutes <= 720:
                raise ValueError("A reported delay must be between 1 and 720 minutes.")
            accepted = state["accepted_plan"].by_id().get(name)
            if accepted is None:
                raise ValueError("The assigned commitment has no current accepted time; coordinator clarification is required.")
            actual = accepted.start + minutes
            if actual >= 1440:
                raise ValueError("That delay crosses the supported event-day boundary; send a 24-hour actual start time.")
            assumption = f"observed:{name}"
            disruption = recovery.ObservedDisruption(message_sid, assumption,
                state["assumptions"].get(assumption, 0) + 1, _affected_closure(event, name),
                actual_start=actual, commitment_id=name)
            return disruption
        if before:
            name = before.group(1).strip()
            exact = next((a.name for a in event.activities if a.name.casefold() == name.casefold()), None)
            owned = sorted(key for key, label in state["participants"].items() if label == participant)
            if exact is None and name.casefold() == participant.casefold() and len(owned) == 1:
                exact = owned[0]
            if exact is None:
                raise ValueError("That commitment is not in this event. Please use its assigned label.")
            if exact not in owners:
                raise PermissionError("Your registered participant account cannot report that activity.")
            hour, minute = int(before.group(2)), int(before.group(3) or 0)
            if hour < 1 or hour > 12 or minute > 59:
                raise ValueError("Provide a valid time, such as 4:00 PM.")
            actual = (hour % 12 + (12 if before.group(4).casefold() == "pm" else 0)) * 60 + minute
            end = activities[exact].window[1]
            if actual >= end:
                raise ValueError("The reported earliest arrival is outside the commitment's current window; coordinator clarification is required.")
            assumption = f"window:{exact}"
            return recovery.ObservedDisruption(message_sid, assumption,
                state["assumptions"].get(assumption, 0) + 1, _affected_closure(event, exact),
                window_updates=((exact, actual, end),))
        match = _WINDOW.fullmatch(message.strip())
        if match:
            name = next((a.name for a in event.activities if a.name.casefold() == match.group(1).casefold()), None)
            if name is None:
                raise ValueError("That activity is not in this event. Ask the coordinator to check its label.")
            if name not in owners:
                raise PermissionError("Your registered participant account cannot report that activity.")
            start, end = _minute(match.group(2)), _minute(match.group(3))
            if start >= end:
                raise ValueError("The new availability window must end after it starts.")
            assumption = f"window:{name}"
            disruption = recovery.ObservedDisruption(message_sid, assumption,
                state["assumptions"].get(assumption, 0) + 1, (name,),
                window_updates=((name, start, end),))
        else:
            match = _RESOURCE.fullmatch(message.strip())
            if not match:
                raise ValueError("Supported formats: DELAY <your activity> TO HH:MM; WINDOW <your activity> FROM HH:MM TO HH:MM; RESOURCE <your resource> FROM HH:MM TO HH:MM.")
            resource = next((name for name, _, _ in event.resource_windows
                             if name.casefold() == match.group(1).casefold()), None)
            if resource is None:
                raise ValueError("That resource is not configured for this event.")
            affected = tuple(sorted(a.name for a in event.activities
                if resource in a.resources + a.alternatives))
            if not any(name in owners for name in affected):
                raise PermissionError("Your registered participant account is not assigned to that resource.")
            start, end = _minute(match.group(2)), _minute(match.group(3))
            if start >= end:
                raise ValueError("The new resource window must end after it starts.")
            windows = [(name, lo, hi) for name, lo, hi in event.resource_windows if name != resource]
            windows.append((resource, start, end))
            assumption = f"resource:{resource}"
            disruption = recovery.ObservedDisruption(message_sid, assumption,
                state["assumptions"].get(assumption, 0) + 1, affected,
                resource_windows=tuple(windows))
    return disruption


def _affected_closure(event, seed):
    """Include dependent commitments whose feasibility may change downstream."""
    affected = {seed}
    changed = True
    while changed:
        changed = False
        for activity in event.activities:
            if activity.name not in affected and any(dep in affected for dep in activity.deps):
                affected.add(activity.name)
                changed = True
    return tuple(sorted(affected))


def _reply(status, text=""):
    if text:
        body = "<?xml version=\"1.0\" encoding=\"UTF-8\"?><Response><Message>" + escape(text) + "</Message></Response>"
    else:
        body = "<?xml version=\"1.0\" encoding=\"UTF-8\"?><Response/>"
    return {"statusCode": status, "headers": {"content-type": "application/xml", "cache-control": "no-store"}, "body": body}


def _params(event):
    raw = event.get("body") or ""
    if event.get("isBase64Encoded"):
        raw = base64.b64decode(raw, validate=True).decode("utf-8")
    if len(raw.encode("utf-8")) > 8192:
        raise ValueError("message form exceeds limit")
    # Keep repeated form fields intact for Twilio's SDK signature calculation.
    return _FormParameters({key: values[0] if len(values) == 1 else values
                            for key, values in parse_qs(raw, keep_blank_values=True).items()})


def _one(params, name):
    value = params.get(name, "")
    if isinstance(value, list):
        raise ValueError("duplicate webhook field")
    return value


def load_secret():
    import boto3
    name = os.environ["PURSUIT_TWILIO_SECRET_PARAMETER"]
    value = boto3.client("ssm").get_parameter(Name=name, WithDecryption=True)["Parameter"]["Value"]
    data = json.loads(value)
    if (not data.get("auth_token") or not data.get("phone_lookup_key")
            or not re.fullmatch(r"whatsapp:\+[1-9][0-9]{7,14}", data.get("whatsapp_from", ""))):
        raise RuntimeError("Twilio configuration is incomplete")
    return data


def handle(event, processor, repository, secret=None):
    """Validate Twilio's signature before looking up or changing event state."""
    from twilio.request_validator import RequestValidator
    secret = secret if secret is not None else load_secret()
    repository.phone_hash_key = secret["phone_lookup_key"].encode("utf-8")
    headers = {str(k).lower(): v for k, v in (event.get("headers") or {}).items()}
    signature = headers.get("x-twilio-signature", "")
    params = _params(event)
    base = os.environ.get("PURSUIT_TWILIO_WEBHOOK_URL")
    if not base:
        return _reply(503)
    raw_query = event.get("rawQueryString") or ""
    url = base + ("?" + raw_query if raw_query else "")
    if not signature or not RequestValidator(secret["auth_token"]).validate(url, params, signature):
        return _reply(403)
    try:
        recipient = _one(params, "To")
        sid, sender, message = (_one(params, key) for key in ("MessageSid", "From", "Body"))
    except ValueError:
        return _reply(400)
    if recipient != secret.get("whatsapp_from"):
        return _reply(403)
    if not sid or not sender.startswith("whatsapp:+") or len(sid) > 80:
        return _reply(400)
    phone = sender.removeprefix("whatsapp:")
    registration = repository.find_whatsapp(phone)
    if registration is None:
        return _reply(200, "This WhatsApp number is not registered with an event participant.")
    event_id, subject, participant = registration
    try:
        state = processor.read(event_id)
        member = state["memberships"].get(subject)
        if (not member or member.get("role") != "PARTICIPANT"
                or member.get("participant") != participant
                or member.get("whatsapp_number") != phone):
            return _reply(200, "This number is no longer registered for that event.")
        prior = next((draft for draft in state["whatsapp_drafts"]
                      if draft.get("draft_id") == sid), None)
        if prior:
            if prior.get("message") != message:
                return _reply(409, "This message identifier was already used.")
            return _reply(200, "Your disruption report is already with the coordinator.")
        disruption = parse_message(state, participant, message, sid)
        command = {"type": "receive_whatsapp_draft", "twilio_signature_valid": True,
            "message_sid": sid, "message": message, "subject": subject,
            "participant": participant, "whatsapp_number": phone, "disruption": disruption}
        outcome = processor.execute(event_id, f"twilio-{sid}", command)
        if outcome.get("status") == "REJECTED":
            return _reply(409)
        return _reply(200, "Report received as a draft. Your accepted plan has not changed; the coordinator must review it.")
    except PermissionError:
        return _reply(403, "This report is outside your assigned commitments.")
    except ValueError as exc:
        return _reply(200, str(exc))
    except (CommandError, EventNotFound):
        return _reply(409, "The event changed while this report was being recorded. Please contact the coordinator.")
