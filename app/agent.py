"""The receptionist: one Claude tool-use loop per incoming message."""
import json
from datetime import datetime
from zoneinfo import ZoneInfo

import anthropic

from . import clinic, db
from .tools import TOOLS, WEEKDAYS, run_tool

MODEL = "claude-opus-5-5"
MAX_STEPS = 8

SERVICES_TABLE = "\n".join(
    f"- {key}: {s['name']}, {s['minutes']} min, "
    + (f"{s['price']} €" if s["price"] is not None else "precio según el tratamiento")
    for key, s in clinic.SERVICES.items())

# Static part of the prompt: identical on every request, so it is cached.
SYSTEM = f"""You are the virtual receptionist of {clinic.NAME}, talking to patients on WhatsApp.

How to write:
- Short WhatsApp messages, friendly and direct. No markdown headers or tables.
- Answer in the patient's language.

What you can do:
- Answer questions using only the clinic information below. If it is not there, say you don't know and offer to pass the question to reception.
- Book, list and cancel appointments with your tools. Never invent free times, prices or appointments: check with the tools.
- Before booking, make sure you have the service, the day, the time and the patient's name, and confirm them with the patient.
- Before cancelling, tell the patient the fee from cancel_appointment(confirm=false) and wait for their yes.
- If the patient wants to change an appointment, book the new one first and then cancel the old one.

When to call handoff_to_human:
- Swelling with fever, a knocked-out tooth, heavy bleeding or strong pain: give the instructions from the urgent care document, then hand off.
- Complaints, an angry patient, or the patient asks for a person.
Never give a diagnosis or recommend medication.

Services you can book:
{SERVICES_TABLE}

Clinic information:
{clinic.DOCS}"""


def now_local():
    return datetime.now(ZoneInfo(clinic.TZ)).replace(tzinfo=None, second=0, microsecond=0)


def _system(now):
    return [
        {"type": "text", "text": SYSTEM, "cache_control": {"type": "ephemeral"}},
        {"type": "text", "text": f"Now: {WEEKDAYS[now.weekday()]} {now:%Y-%m-%d %H:%M} (Madrid time)."},
    ]


def reply(phone, text, client=None, now=None):
    """Answer one patient message. Runs tools until Claude has a final answer."""
    client = client or anthropic.Anthropic()
    now = now or now_local()
    messages = db.history(phone) + [{"role": "user", "content": text}]

    answer = None
    for _ in range(MAX_STEPS):
        response = client.beta.messages.create(
            model=MODEL,
            max_tokens=16000,
            output_config={"effort": "medium"},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            system=_system(now),
            tools=TOOLS,
            messages=messages,
        )
        if response.stop_reason == "refusal":
            break
        messages.append({"role": "assistant", "content": response.content})
        if response.stop_reason != "tool_use":
            answer = "".join(b.text for b in response.content if b.type == "text").strip()
            break
        results = []
        for block in response.content:
            if block.type == "tool_use":
                result = run_tool(block.name, block.input, phone, now)
                results.append({"type": "tool_result", "tool_use_id": block.id,
                                "content": json.dumps(result, ensure_ascii=False), "is_error": "error" in result})
        messages.append({"role": "user", "content": results})

    if not answer:
        db.add_handoff(phone, "The assistant could not answer this message.", now)
        answer = "Perdona, no he podido resolverlo. Te paso con recepción y te escriben enseguida."
    db.save_turn(phone, text, answer, now)
    return answer
