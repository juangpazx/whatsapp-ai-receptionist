# Recepcionista con IA para WhatsApp

Agente que atiende a los pacientes de una clínica dental por WhatsApp, las 24 horas.

- Responde dudas: horarios, precios, seguros, urgencias.
- Busca huecos libres, reserva, enseña y cancela citas.
- Aplica la política de cancelación: gratis hasta 24 horas antes y 50% después. Avisa del coste antes de cancelar.
- Pasa la conversación a recepción si hay una urgencia, una queja o el paciente pide una persona.
- Recepción ve la agenda y las conversaciones pasadas en tiempo real.

Hecho con Claude, tool use, FastAPI, SQLite y la WhatsApp Cloud API de Meta.

**[Vídeo de 60 segundos](https://juangpazx.github.io/whatsapp-ai-receptionist/demo.mp4)**

[![Demo](img/demo.gif)](https://juangpazx.github.io/whatsapp-ai-receptionist/demo.mp4)

Conversación real con el agente en el simulador. A la derecha, lo que ve recepción: la cita reservada y la urgencia pasada a una persona.

![Conversación completa](img/conversation.png)

## Cómo funciona

```
WhatsApp -> webhook (FastAPI) -> verifica firma y duplicados -> responde 200 al momento
                                     |
                                     v  en segundo plano
                              agente Claude <-> herramientas -> SQLite (citas, huecos, historial)
                                     |
                                     v
                         respuesta -> WhatsApp Cloud API
```

Por cada mensaje, el agente ejecuta un bucle de tool use: Claude decide qué herramienta usar, el código la ejecuta y le devuelve el resultado, hasta que tiene la respuesta final.

| Herramienta | Qué hace |
|---|---|
| `find_available_slots` | Huecos libres de un día para un servicio |
| `book_appointment` | Reserva, solo después de que el paciente confirme |
| `list_my_appointments` | Citas del paciente con el que habla |
| `cancel_appointment` | Primero da el coste, cancela solo con el sí del paciente |
| `handoff_to_human` | Pasa la conversación a recepción |

## Decisiones de diseño

- **Sin dobles reservas.** Cada media hora ocupada es una fila con clave primaria. Dos reservas a la vez para el mismo hueco no pueden entrar nunca: lo impide la base de datos, no el código.
- **El paciente solo toca sus citas.** El teléfono sale de la sesión de WhatsApp, nunca del modelo. Aunque alguien intente engañar al agente, no puede ver ni cancelar citas de otro.
- **Webhook seguro.** Comprueba la firma `X-Hub-Signature-256` de Meta con HMAC. WhatsApp reintenta los mensajes, así que cada id se procesa una sola vez.
- **Respuesta rápida a Meta.** El webhook responde 200 al momento y el agente trabaja en segundo plano. Si no, Meta reintenta.
- **Herramientas con `strict: true`.** Claude siempre manda argumentos válidos según el esquema.
- **Errores útiles.** Si una reserva falla, la herramienta devuelve el motivo y el agente se lo explica al paciente.
- **Prompt caching.** La información de la clínica va en la parte fija del prompt, que se cachea. La fecha y hora van aparte para no romper la caché.
- **Si algo falla, pasa a recepción.** Si Claude no puede responder, el paciente recibe un mensaje y recepción lo ve en la lista.
- **Memoria por paciente.** Guarda los últimos 10 intercambios de cada teléfono.

## Probarlo en local

```bash
pip install -r requirements.txt
ant auth login   # o define ANTHROPIC_API_KEY
uvicorn app.main:app --reload
```

Abre http://localhost:8000. Es un simulador de WhatsApp con la agenda de la clínica al lado.

Tests: `python -m pytest`. No necesitan clave de API: usan un cliente falso de Claude.

## Conectarlo a WhatsApp de verdad

1. Crea una app en Meta for Developers y añade el producto WhatsApp.
2. Define estas variables de entorno:

| Variable | De dónde sale |
|---|---|
| `WHATSAPP_TOKEN` | Token de acceso de la app |
| `WHATSAPP_PHONE_NUMBER_ID` | Id del número de WhatsApp Business |
| `WHATSAPP_APP_SECRET` | Clave secreta de la app, para verificar firmas |
| `WHATSAPP_VERIFY_TOKEN` | Cualquier texto. Lo pones también en Meta |

3. Publica el servidor con HTTPS y registra `https://tu-dominio/webhook` en Meta, suscrito a `messages`.

## Estructura

```
app/clinic.py    horario, servicios, precios y documentos de la clínica
app/db.py        citas, huecos, historial, pasadas a recepción
app/tools.py     herramientas del agente
app/agent.py     prompt y bucle de tool use con Claude
app/main.py      webhook de WhatsApp, simulador y agenda
tests/           8 tests: agenda, cancelaciones, agente y webhook
```

## Siguientes pasos

- Sincronizar con Google Calendar.
- Recordatorio automático por WhatsApp 24 horas antes de cada cita.
- Mensajes de voz: transcribirlos antes de pasarlos al agente.
- Evaluación con conversaciones de prueba para medir cuántas reservas salen bien.
