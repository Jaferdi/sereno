"""Runs the on-screen agent against a real window and prints each plan, to try it outside the panel.

    python tests/harness/pantalla_real.py claude configuracion "ve a Bluetooth y dispositivos" "vuelve al inicio"

First argument: claude | qwen (qwen only to compare: it changed a setting nobody asked for). Use goals that only move
around; anything else really happens in that window."""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from sereno.asistente import cerebro, llm  # noqa: E402
from sereno.windows import pantalla  # noqa: E402
from sereno.windows import uia  # noqa: E402
from sereno.windows import objetivo  # noqa: E402
from sereno.windows.teclado import type_text  # noqa: E402

model, app, goals = sys.argv[1], sys.argv[2], sys.argv[3:]
brain = cerebro.Brain("claude-haiku-5-5", None, None, None, print, "./data/claude-cwd", local_model="qwen3.5:9b")
if model == "qwen":
    brain.decide = lambda s, sc, p: llm.llm_json(brain.llm, brain.local_model, [
        {"role": "system", "content": s}, {"role": "user", "content": p}], sc, 0, 400, 20)[0]


def decide(system, schema, prompt):
    started = time.time()
    plan = brain.decide(system, schema, prompt)
    print("  %.1fs %s | %s | %s" % (time.time() - started, plan["falta"][:60],
                                    [(s["accion"], s["control"] or s["texto"]) for s in plan["pasos"]],
                                    plan["frase"][:60]))
    return plan


backend = uia.UIABackend(objetivo.find_window(app), type_text)
read = backend.read


def read_and_show():
    title, elements = read()
    print("  [%s, %d controles]" % (title[:70], len(elements)))
    return title, elements


backend.read = read_and_show
for goal in goals:
    started = time.time()
    out = pantalla.run(goal, decide, backend)
    print(goal, "->", out["say"], "(pendiente de un sí)" if out.get("pending") else "", "%.1fs" % (time.time() - started))
