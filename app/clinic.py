"""Clinic configuration: opening hours, services and the documents the agent may quote."""
from pathlib import Path

NAME = "Clínica Dental Sonrisa"
TZ = "Europe/Madrid"
SLOT_MINUTES = 30

# weekday (0 = Monday) -> (opening hour, closing hour). Sunday is closed.
HOURS = {0: (9, 20), 1: (9, 20), 2: (9, 20), 3: (9, 20), 4: (9, 20), 5: (10, 14)}

SERVICES = {
    "revision": {"name": "Revisión con radiografía", "minutes": 30, "price": 45},
    "limpieza": {"name": "Limpieza dental", "minutes": 30, "price": 60},
    "blanqueamiento": {"name": "Blanqueamiento", "minutes": 60, "price": 250},
    "primera_visita": {"name": "Primera visita (gratuita)", "minutes": 60, "price": 0},
    "urgencia": {"name": "Urgencia", "minutes": 30, "price": None},
}

DOCS = "\n\n".join(p.read_text(encoding="utf-8") for p in sorted((Path(__file__).parent / "docs").glob("*.md")))
