"""SQLite storage: appointments, conversation turns, handoffs and processed WhatsApp message ids.

Times are naive local clinic times, stored as "YYYY-MM-DDTHH:MM".
"""
import math
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, time, timedelta

from . import clinic

FMT = "%Y-%m-%dT%H:%M"
STEP = timedelta(minutes=clinic.SLOT_MINUTES)

SCHEMA = """
CREATE TABLE IF NOT EXISTS appointments (
    id INTEGER PRIMARY KEY,
    phone TEXT NOT NULL,
    name TEXT NOT NULL,
    service TEXT NOT NULL,
    start TEXT NOT NULL,
    end TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'booked',
    fee REAL,
    created TEXT NOT NULL
);
-- One row per occupied 30-minute slot. The primary key makes double booking impossible,
-- even with two requests at the same time.
-- ponytail: one chair; add a chair column to the key when the clinic has more.
CREATE TABLE IF NOT EXISTS slots (
    start TEXT PRIMARY KEY,
    appointment_id INTEGER NOT NULL REFERENCES appointments(id)
);
CREATE TABLE IF NOT EXISTS turns (
    id INTEGER PRIMARY KEY,
    phone TEXT NOT NULL,
    user TEXT NOT NULL,
    assistant TEXT NOT NULL,
    created TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS handoffs (
    id INTEGER PRIMARY KEY,
    phone TEXT NOT NULL,
    reason TEXT NOT NULL,
    created TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS processed_messages (id TEXT PRIMARY KEY);
"""


class BookingError(Exception):
    """A booking or cancellation the patient asked for cannot be done. The message is shown to the agent."""


@contextmanager
def connect():
    con = sqlite3.connect(os.getenv("DB_PATH", "clinic.db"), isolation_level=None, timeout=10)
    con.row_factory = sqlite3.Row
    try:
        con.executescript(SCHEMA)
        yield con
    finally:
        con.close()


def _slots(start, minutes):
    return [(start + i * STEP).strftime(FMT) for i in range(math.ceil(minutes / clinic.SLOT_MINUTES))]


def _within_hours(start, minutes):
    hours = clinic.HOURS.get(start.weekday())
    end = start + timedelta(minutes=minutes)
    return bool(hours) and start.minute % clinic.SLOT_MINUTES == 0 and end.date() == start.date() \
        and time(hours[0]) <= start.time() and end.time() <= time(hours[1])


def available_slots(day, service, now):
    """Free start times on `day` for `service`, after `now`."""
    minutes = clinic.SERVICES[service]["minutes"]
    hours = clinic.HOURS.get(day.weekday())
    if not hours:
        return []
    with connect() as con:
        taken = {r[0] for r in con.execute("SELECT start FROM slots WHERE start LIKE ?", (f"{day.isoformat()}%",))}
    free, t = [], datetime.combine(day, time(hours[0]))
    while _within_hours(t, minutes):
        if t > now and not taken.intersection(_slots(t, minutes)):
            free.append(t)
        t += STEP
    return free


def book(phone, name, service, start, now):
    if service not in clinic.SERVICES:
        raise BookingError(f"Servicio desconocido: {service}")
    minutes = clinic.SERVICES[service]["minutes"]
    if start <= now:
        raise BookingError("Esa hora ya ha pasado.")
    if not _within_hours(start, minutes):
        raise BookingError("Esa hora está fuera del horario de la clínica.")
    with connect() as con:
        try:
            con.execute("BEGIN IMMEDIATE")
            cur = con.execute(
                "INSERT INTO appointments (phone, name, service, start, end, created) VALUES (?, ?, ?, ?, ?, ?)",
                (phone, name, service, start.strftime(FMT),
                 (start + timedelta(minutes=minutes)).strftime(FMT), now.strftime(FMT)))
            con.executemany("INSERT INTO slots (start, appointment_id) VALUES (?, ?)",
                            [(s, cur.lastrowid) for s in _slots(start, minutes)])
            con.execute("COMMIT")
        except sqlite3.IntegrityError:
            con.execute("ROLLBACK")
            raise BookingError("Ese hueco ya está ocupado.") from None
    return {"appointment_id": cur.lastrowid, "service": clinic.SERVICES[service]["name"], "start": start.strftime(FMT)}


def cancel(phone, appointment_id, now, confirm):
    """Cancellation policy: free up to 24 hours before, 50% of the price after that.
    With confirm=False it only returns the fee, so the patient can decide."""
    with connect() as con:
        row = con.execute("SELECT * FROM appointments WHERE id = ? AND phone = ? AND status = 'booked'",
                          (appointment_id, phone)).fetchone()
        if not row:
            raise BookingError("No encuentro esa cita entre las tuyas.")
        start = datetime.strptime(row["start"], FMT)
        price = clinic.SERVICES[row["service"]]["price"] or 0
        fee = price * 0.5 if start - now < timedelta(hours=24) else 0
        if not confirm:
            return {"appointment_id": appointment_id, "fee_eur": fee, "cancelled": False}
        con.execute("BEGIN IMMEDIATE")
        con.execute("DELETE FROM slots WHERE appointment_id = ?", (appointment_id,))
        con.execute("UPDATE appointments SET status = 'cancelled', fee = ? WHERE id = ?", (fee, appointment_id))
        con.execute("COMMIT")
    return {"appointment_id": appointment_id, "fee_eur": fee, "cancelled": True}


def list_appointments(now, phone=None):
    """Upcoming booked appointments, for one patient or for everyone."""
    sql = "SELECT id, phone, name, service, start FROM appointments WHERE status = 'booked' AND start > ?"
    args = [now.strftime(FMT)]
    if phone:
        sql, args = sql + " AND phone = ?", args + [phone]
    with connect() as con:
        return [dict(r) for r in con.execute(sql + " ORDER BY start", args)]


def history(phone, limit=10):
    """Last turns as alternating user/assistant messages."""
    with connect() as con:
        rows = con.execute("SELECT user, assistant FROM turns WHERE phone = ? ORDER BY id DESC LIMIT ?",
                           (phone, limit)).fetchall()
    messages = []
    for r in reversed(rows):
        messages += [{"role": "user", "content": r["user"]}, {"role": "assistant", "content": r["assistant"]}]
    return messages


def save_turn(phone, user, assistant, now):
    with connect() as con:
        con.execute("INSERT INTO turns (phone, user, assistant, created) VALUES (?, ?, ?, ?)",
                    (phone, user, assistant, now.strftime(FMT)))


def add_handoff(phone, reason, now):
    with connect() as con:
        con.execute("INSERT INTO handoffs (phone, reason, created) VALUES (?, ?, ?)",
                    (phone, reason, now.strftime(FMT)))


def list_handoffs():
    with connect() as con:
        return [dict(r) for r in con.execute("SELECT phone, reason, created FROM handoffs ORDER BY id DESC")]


def mark_processed(message_id):
    """True the first time a WhatsApp message id is seen. WhatsApp retries deliveries."""
    with connect() as con:
        return con.execute("INSERT OR IGNORE INTO processed_messages (id) VALUES (?)", (message_id,)).rowcount == 1
