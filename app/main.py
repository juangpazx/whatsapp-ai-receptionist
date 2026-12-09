"""HTTP API: WhatsApp Cloud API webhook, plus a local chat simulator and the clinic's agenda."""
import hashlib
import hmac
import json
import os
from pathlib import Path

import anthropic
import httpx
from fastapi import BackgroundTasks, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel

from . import agent, db

app = FastAPI(title="Recepcionista IA por WhatsApp")
STATIC = Path(__file__).parent / "static"
NOT_TEXT = "Por ahora solo puedo leer mensajes de texto. ¿Me lo escribes, por favor?"


class ChatIn(BaseModel):
    phone: str
    text: str


@app.get("/")
def simulator():
    return FileResponse(STATIC / "chat.html")


@app.post("/api/chat")
def chat(msg: ChatIn):
    try:
        return {"reply": agent.reply(msg.phone, msg.text)}
    except anthropic.AuthenticationError:
        raise HTTPException(503, "Claude API credentials are missing or invalid.") from None


@app.get("/api/agenda")
def agenda():
    return {"appointments": db.list_appointments(agent.now_local()), "handoffs": db.list_handoffs()}


@app.get("/webhook")
def verify(request: Request):
    """Meta calls this once, when the webhook is registered."""
    q = request.query_params
    token = os.getenv("WHATSAPP_VERIFY_TOKEN", "")
    if token and q.get("hub.mode") == "subscribe" and hmac.compare_digest(q.get("hub.verify_token", ""), token):
        return Response(q.get("hub.challenge", ""), media_type="text/plain")
    raise HTTPException(403)


@app.post("/webhook")
async def incoming(request: Request, tasks: BackgroundTasks):
    """Incoming WhatsApp messages. Answer 200 at once and reply in the background, or Meta retries."""
    body = await request.body()
    secret = os.getenv("WHATSAPP_APP_SECRET", "")
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    if not secret or not hmac.compare_digest(expected, request.headers.get("X-Hub-Signature-256", "")):
        raise HTTPException(401, "Bad signature")

    for entry in json.loads(body).get("entry", []):
        for change in entry.get("changes", []):
            for msg in change.get("value", {}).get("messages", []):
                if not db.mark_processed(msg["id"]):
                    continue  # duplicate delivery
                if msg.get("type") == "text":
                    tasks.add_task(handle, msg["from"], msg["text"]["body"])
                else:
                    tasks.add_task(send_whatsapp, msg["from"], NOT_TEXT)
    return {"ok": True}


def handle(phone, text):
    send_whatsapp(phone, agent.reply(phone, text))


def send_whatsapp(to, text):
    version = os.getenv("GRAPH_API_VERSION", "v21.0")
    httpx.post(
        f"https://graph.facebook.com/{version}/{os.environ['WHATSAPP_PHONE_NUMBER_ID']}/messages",
        headers={"Authorization": f"Bearer {os.environ['WHATSAPP_TOKEN']}"},
        json={"messaging_product": "whatsapp", "to": to, "type": "text", "text": {"body": text}},
        timeout=20,
    ).raise_for_status()
