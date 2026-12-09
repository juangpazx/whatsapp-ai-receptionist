"""Run: python -m pytest  (or python tests/test_receptionist.py)"""
import hashlib
import hmac
import json
import os
import sys
import tempfile
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ["DB_PATH"] = os.path.join(tempfile.mkdtemp(), "test.db")

from app import agent, db, main  # noqa: E402
from app.tools import run_tool  # noqa: E402

NOW = datetime(2027, 1, 11, 8, 0)  # Monday 08:00
MONDAY = date(2027, 1, 11)


def fresh_db():
    if os.path.exists(os.environ["DB_PATH"]):
        os.remove(os.environ["DB_PATH"])


def test_available_slots():
    fresh_db()
    slots = db.available_slots(MONDAY, "limpieza", NOW)
    assert slots[0] == datetime(2027, 1, 11, 9, 0) and slots[-1] == datetime(2027, 1, 11, 19, 30)
    assert db.available_slots(MONDAY, "blanqueamiento", NOW)[-1] == datetime(2027, 1, 11, 19, 0)  # 60 min fits
    assert db.available_slots(date(2027, 1, 16), "limpieza", NOW)[-1].hour == 13  # Saturday closes 14:00
    assert db.available_slots(date(2027, 1, 17), "limpieza", NOW) == []  # Sunday closed
    later = datetime(2027, 1, 11, 12, 10)
    assert db.available_slots(MONDAY, "limpieza", later)[0] == datetime(2027, 1, 11, 12, 30)  # no past times


def test_no_double_booking():
    fresh_db()
    db.book("p1", "Ana", "blanqueamiento", datetime(2027, 1, 11, 10, 0), NOW)  # takes 10:00 and 10:30
    for start in ["10:00", "10:30"]:
        try:
            db.book("p2", "Luis", "limpieza", datetime.strptime(f"2027-01-11 {start}", "%Y-%m-%d %H:%M"), NOW)
            raise AssertionError("double booking allowed")
        except db.BookingError:
            pass
    free = db.available_slots(MONDAY, "limpieza", NOW)
    assert datetime(2027, 1, 11, 10, 0) not in free and datetime(2027, 1, 11, 11, 0) in free
    assert datetime(2027, 1, 11, 9, 30) not in db.available_slots(MONDAY, "blanqueamiento", NOW)  # would overlap


def test_rejects_bad_times():
    fresh_db()
    for start in [datetime(2027, 1, 11, 7, 0), datetime(2027, 1, 11, 19, 45),
                  datetime(2027, 1, 17, 10, 0), datetime(2027, 1, 10, 10, 0)]:
        try:
            db.book("p1", "Ana", "limpieza", start, NOW)
            raise AssertionError(f"accepted {start}")
        except db.BookingError:
            pass


def test_cancellation_policy():
    fresh_db()
    far = db.book("p1", "Ana", "limpieza", datetime(2027, 1, 13, 10, 0), NOW)["appointment_id"]
    near = db.book("p1", "Ana", "limpieza", datetime(2027, 1, 11, 18, 0), NOW)["appointment_id"]
    assert db.cancel("p1", near, NOW, confirm=False) == {"appointment_id": near, "fee_eur": 30.0, "cancelled": False}
    assert len(db.list_appointments(NOW, "p1")) == 2  # preview does not cancel
    assert db.cancel("p1", far, NOW, confirm=True)["fee_eur"] == 0
    assert datetime(2027, 1, 13, 10, 0) in db.available_slots(date(2027, 1, 13), "limpieza", NOW)  # slot freed
    try:
        db.cancel("someone-else", near, NOW, confirm=True)
        raise AssertionError("cancelled another patient's appointment")
    except db.BookingError:
        pass


def test_tool_errors_are_returned():
    fresh_db()
    assert "error" in run_tool("book_appointment", {"service": "limpieza", "start": "mañana", "patient_name": "A"}, "p1", NOW)
    assert "error" in run_tool("cancel_appointment", {"appointment_id": 999, "confirm": True}, "p1", NOW)


class FakeClient:
    """Plays back scripted Claude responses and records the requests."""

    def __init__(self, *responses):
        self.responses, self.requests = list(responses), []
        self.beta = NS(messages=NS(create=self._create))

    def _create(self, **kwargs):
        self.requests.append(kwargs)
        return self.responses.pop(0)


def tool_use(name, args):
    return NS(stop_reason="tool_use", content=[NS(type="tool_use", id="tu_1", name=name, input=args)])


def text(t):
    return NS(stop_reason="end_turn", content=[NS(type="text", text=t)])


def test_agent_books_for_the_session_phone():
    fresh_db()
    client = FakeClient(
        tool_use("book_appointment", {"service": "limpieza", "start": "2027-01-11T17:00", "patient_name": "Ana"}),
        text("Listo Ana, te espero el lunes a las 17:00."),
    )
    answer = agent.reply("34600111222", "Sí, resérvala", client=client, now=NOW)
    assert answer == "Listo Ana, te espero el lunes a las 17:00."
    assert db.list_appointments(NOW, "34600111222")[0]["start"] == "2027-01-11T17:00"
    sent = client.requests[1]["messages"]  # same list the agent keeps appending to
    result = next(m for m in sent if m["role"] == "user" and isinstance(m["content"], list))["content"][0]
    assert result["type"] == "tool_result" and not result["is_error"]
    assert db.history("34600111222")[-1]["content"] == answer  # memory for the next message


def test_agent_hands_off_on_refusal():
    fresh_db()
    answer = agent.reply("p9", "...", client=FakeClient(NS(stop_reason="refusal", content=[])), now=NOW)
    assert "recepción" in answer and db.list_handoffs()[0]["phone"] == "p9"


def test_webhook_signature_and_dedupe():
    from fastapi.testclient import TestClient

    fresh_db()
    os.environ["WHATSAPP_APP_SECRET"] = "test-secret"
    handled = []
    main.handle = lambda phone, body: handled.append((phone, body))
    payload = json.dumps({"entry": [{"changes": [{"value": {"messages": [
        {"id": "wamid.1", "from": "34600111222", "type": "text", "text": {"body": "Hola"}}]}}]}]}).encode()
    sig = "sha256=" + hmac.new(b"test-secret", payload, hashlib.sha256).hexdigest()
    http = TestClient(main.app)

    assert http.post("/webhook", content=payload, headers={"X-Hub-Signature-256": "sha256=bad"}).status_code == 401
    for _ in range(2):  # Meta retries the same message
        assert http.post("/webhook", content=payload, headers={"X-Hub-Signature-256": sig}).status_code == 200
    assert handled == [("34600111222", "Hola")]


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
    print("ok")
