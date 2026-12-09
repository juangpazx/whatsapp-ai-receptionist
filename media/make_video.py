"""Record a real conversation in the simulator, cut out the waiting, add title cards and a Spanish voice-over.

    DB_PATH=demo.db uvicorn app.main:app --port 8766     # clean database, in another terminal
    python media/make_video.py [simulator url]
Writes docs/demo.mp4 and media/card_*.png. Needs: playwright (uses installed Edge), edge-tts, ffmpeg.
"""
import asyncio
import subprocess
import sys
import time
from pathlib import Path

import edge_tts
from playwright.sync_api import sync_playwright

URL = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8766"
OUT = Path(__file__).resolve().parent
TMP = OUT / "raw"
SIZE = {"width": 1600, "height": 900}
INTRO, RESULTS, END, FADE = 5.0, 8.0, 5.0, 0.5
VOICE = "es-ES-AlvaroNeural"
TURNS = [  # (patient message, seconds to keep the reply on screen)
    ("Hola, ¿abrís el sábado?", 4.5),
    ("Quiero una limpieza el lunes por la tarde", 5.5),
    ("A las 17:00, a nombre de Ana García", 6.0),
    ("¿Y si la cancelo, me cobráis algo?", 5.5),
    ("Se me ha caído un diente por un golpe", 7.0),
]


def record():
    """Chat with the agent. Returns the kept segments [(start, end)] in recording seconds.
    Each turn keeps the message being sent and then the reply, never the wait for Claude."""
    segments = []
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge")
        ctx = browser.new_context(viewport=SIZE, record_video_dir=str(TMP), record_video_size=SIZE, locale="es-ES")
        page = ctx.new_page()
        t0 = time.time()
        now = lambda: time.time() - t0  # noqa: E731
        page.goto(URL)
        page.wait_for_load_state("networkidle")
        time.sleep(1.0)
        for text, hold in TURNS:
            start = now()
            page.click("#text")
            page.keyboard.type(text, delay=35)
            page.keyboard.press("Enter")
            time.sleep(0.8)
            segments.append((start, now()))
            page.wait_for_function("!document.querySelector('.typing')", timeout=180000)
            reply = now()
            time.sleep(hold)
            segments.append((reply - 0.2, now()))
        video = page.video
        ctx.close()
        Path(video.path()).replace(TMP / "tour.webm")
        browser.close()
    return segments


def cards():
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge")
        page = browser.new_page(viewport=SIZE)
        for name in ("intro", "results", "end"):
            page.goto((OUT / "cards.html").as_uri() + "#" + name)
            page.reload()
            page.screenshot(path=str(OUT / f"card_{name}.png"))
        browser.close()


def run(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *args], check=True)


def duration(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                         capture_output=True, text=True, check=True)
    return float(out.stdout)


def compose(segments):
    """intro card -> recording without the waits -> results card -> end card, 0.5 s crossfades, 1080p."""
    v = "scale=1920:1080:flags=lanczos,fps=30,format=yuv420p,setsar=1"
    rec_len = sum(e - s for s, e in segments)
    cuts = "".join(f"[1:v]trim=start={s:.3f}:end={e:.3f},setpts=PTS-STARTPTS[c{i}];" for i, (s, e) in enumerate(segments))
    joined = "".join(f"[c{i}]" for i in range(len(segments)))
    a = INTRO - FADE
    b = a + rec_len - FADE
    c = b + RESULTS - FADE
    run("-loop", "1", "-t", str(INTRO), "-i", OUT / "card_intro.png",
        "-i", TMP / "tour.webm",
        "-loop", "1", "-t", str(RESULTS), "-i", OUT / "card_results.png",
        "-loop", "1", "-t", str(END), "-i", OUT / "card_end.png",
        "-filter_complex",
        f"{cuts}{joined}concat=n={len(segments)}:v=1:a=0,{v}[r];[0]{v}[i];[2]{v}[s];[3]{v}[e];"
        f"[i][r]xfade=transition=fade:duration={FADE}:offset={a}[x1];"
        f"[x1][s]xfade=transition=fade:duration={FADE}:offset={b}[x2];"
        f"[x2][e]xfade=transition=fade:duration={FADE}:offset={c}[out]",
        "-map", "[out]", "-c:v", "libx264", "-crf", "22", "-preset", "slow", TMP / "silent.mp4")
    # Where each turn starts in the final video.
    starts, t = [], a
    for i in range(0, len(segments), 2):
        starts.append(t)
        t += (segments[i][1] - segments[i][0]) + (segments[i + 1][1] - segments[i + 1][0])
    return a, b, c, starts


async def narrate(lines, video, out):
    inputs, filters = [], []
    for i, (start, end, text) in enumerate(lines):
        clip = TMP / f"v{i}.mp3"
        await edge_tts.Communicate(text, VOICE, rate="+8%").save(str(clip))
        speed = max(1.0, duration(clip) / (end - start))
        if speed > 1.25:
            print(f"line {i} too long ({speed:.2f}x): shorten it")
        inputs += ["-i", str(clip)]
        filters.append(f"[{i + 1}]atempo={speed:.3f},adelay={int(start * 1000)}:all=1[a{i}]")
    mix = "".join(f"[a{i}]" for i in range(len(lines)))
    filters.append(f"{mix}amix=inputs={len(lines)}:normalize=0,apad[aud]")
    wav = TMP / "voice.wav"
    run("-f", "lavfi", "-i", "anullsrc=r=24000:cl=mono", *inputs, "-filter_complex", ";".join(filters),
        "-map", "[aud]", "-t", str(duration(video)), wav)
    run("-i", video, "-i", wav, "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", "-b:a", "128k",
        "-movflags", "+faststart", out)


def main():
    TMP.mkdir(exist_ok=True)
    segments = record()
    cards()
    a, b, c, t = compose(segments)
    lines = [
        (0.3, a, "Una clínica pierde citas cada vez que nadie contesta el teléfono."),
        (t[0] + 0.2, t[1] - 0.2, "Este recepcionista con IA contesta por WhatsApp, a cualquier hora."),
        (t[1] + 0.2, t[2] - 0.2, "Consulta la agenda real y solo ofrece huecos libres."),
        (t[2] + 0.2, t[3] - 0.2, "Reserva la cita, y recepción la ve al momento en su agenda."),
        (t[3] + 0.2, t[4] - 0.2, "Antes de cancelar nada, explica lo que cuesta."),
        (t[4] + 0.2, b, "Y si es una urgencia, da instrucciones y avisa a una persona."),
        (b + 0.4, c, "Cada paciente solo ve sus citas, y la base de datos impide las dobles reservas."),
        (c + 0.4, c + END - 0.3, "El código y los tests, en GitHub."),
    ]
    docs = OUT.parent / "docs"
    docs.mkdir(exist_ok=True)
    asyncio.run(narrate(lines, TMP / "silent.mp4", docs / "demo.mp4"))
    print("ok", round(duration(docs / "demo.mp4"), 1), "s")


if __name__ == "__main__":
    main()
