"""Tools the agent can call. The patient's phone comes from the WhatsApp session, never from the model,
so a patient can only see or cancel their own appointments."""
from datetime import date, datetime

from . import clinic, db

WEEKDAYS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]


def _schema(properties, required):
    return {"type": "object", "properties": properties, "required": required, "additionalProperties": False}


SERVICE = {"type": "string", "enum": list(clinic.SERVICES)}

TOOLS = [
    {
        "name": "find_available_slots",
        "description": "Free start times for a service on one day. Call it before offering any time to the patient.",
        "strict": True,
        "input_schema": _schema({"date": {"type": "string", "description": "YYYY-MM-DD"}, "service": SERVICE},
                                ["date", "service"]),
    },
    {
        "name": "book_appointment",
        "description": "Book an appointment. Only after the patient has confirmed service, day, time and name.",
        "strict": True,
        "input_schema": _schema({
            "service": SERVICE,
            "start": {"type": "string", "description": "YYYY-MM-DDTHH:MM"},
            "patient_name": {"type": "string"},
        }, ["service", "start", "patient_name"]),
    },
    {
        "name": "list_my_appointments",
        "description": "Upcoming appointments of the patient you are talking to.",
        "strict": True,
        "input_schema": _schema({}, []),
    },
    {
        "name": "cancel_appointment",
        "description": "Cancel one of the patient's appointments. First call it with confirm=false to get the fee, "
                       "tell the patient, and call it with confirm=true only after they accept.",
        "strict": True,
        "input_schema": _schema({"appointment_id": {"type": "integer"}, "confirm": {"type": "boolean"}},
                                ["appointment_id", "confirm"]),
    },
    {
        "name": "handoff_to_human",
        "description": "Pass the conversation to the reception staff: urgent medical problems, complaints, "
                       "the patient asks for a person, or anything you cannot solve with your tools.",
        "strict": True,
        "input_schema": _schema({"reason": {"type": "string"}}, ["reason"]),
    },
]


def run_tool(name, args, phone, now):
    """Execute one tool call. Errors come back as {"error": ...} so the agent can explain them."""
    try:
        if name == "find_available_slots":
            day = date.fromisoformat(args["date"])
            free = db.available_slots(day, args["service"], now)
            return {"date": day.isoformat(), "weekday": WEEKDAYS[day.weekday()],
                    "free": [t.strftime("%H:%M") for t in free]}
        if name == "book_appointment":
            start = datetime.strptime(args["start"], db.FMT)
            return db.book(phone, args["patient_name"], args["service"], start, now)
        if name == "list_my_appointments":
            return {"appointments": [
                {"appointment_id": a["id"], "service": clinic.SERVICES[a["service"]]["name"], "start": a["start"]}
                for a in db.list_appointments(now, phone)]}
        if name == "cancel_appointment":
            return db.cancel(phone, args["appointment_id"], now, args["confirm"])
        if name == "handoff_to_human":
            db.add_handoff(phone, args["reason"], now)
            return {"handed_off": True}
        return {"error": f"Unknown tool {name}"}
    except (db.BookingError, ValueError, KeyError) as e:
        return {"error": str(e)}
