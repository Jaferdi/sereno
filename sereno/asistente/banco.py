"""Banco: the same phrases every time, to tell whether a change to the rules, prompt or model helps or hurts.

    python -m sereno.asistente.banco [--modelo ID]   decides every phrase with the rules and the local model
    python -m sereno.asistente.banco --importar      copies failed lab and real orders into data/banco.json

Text in, decision out, nothing executed and nothing sent to Claude. The lab (laboratorio.py) covers hearing, with
new phrases each day; here they never change. banco.json is versioned; data/banco.json holds the user's own phrases,
kept out of the repository."""
import argparse
import json
import os
import statistics
import time

from sereno import config, rutas
from sereno.asistente import cerebro, ejemplos, laboratorio, latencias, llm, reglas

BANK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "banco.json")
# The log lines of cerebro._think that mean "this one is for Claude"; a failing local model must not look like one.
DELEGATED = ("necesita internet", "sin acción, paso a Claude", "la orden pide un dato")
PLAYING = {"title": "Blinding Lights", "artist": "The Weeknd", "status": "Playing"}


def read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return []


def lines(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    yield json.loads(line)
                except ValueError:
                    continue
    except FileNotFoundError:
        return


def situation():
    return cerebro.situation_line({"volume": 40, "mic_muted": False}, PLAYING, [], "Altavoces", city="Granada",
                                  front="YouTube - Helium")


def evaluate(entries, brain, quick=reglas.quick, done=lambda row: None):
    """One row per labelled phrase. brain: a cerebro.Brain of its own; its run_intent and log are replaced."""
    intents, logged, rows = [], [], []
    brain.run_intent = lambda intent: intents.append({k: v for k, v in intent.items() if k != "say"}) or ""
    brain.log = logged.append
    brain.claude_off = True
    for entry in entries:
        if not entry.get("caso"):
            continue
        case = laboratorio.CASE[entry["caso"]]
        if "do" in entry:
            case = dict(case, do=set(entry["do"]))
        del intents[:], logged[:]
        started = time.time()
        intent = quick(entry["frase"], {"reading": True})
        result, path = None, "reglas"
        if intent:
            intents.append({k: v for k, v in intent.items() if k != "say"})
        else:
            brain.history, path = [], "local"
            result = brain.ask(entry["frase"], {}, situation())
        if not intent and result is None:
            path = "claude" if any(mark in line for line in logged for mark in DELEGATED) else "error"
            ok = path == "claude" and bool(case.get("responde"))
            reason = "" if ok else ("pasó a Claude sin necesitarlo" if path == "claude" else "; ".join(logged))
        else:
            ok, reason = laboratorio.check(case, intents, result, entry.get("dato", ""))
        rows.append({"caso": entry["caso"], "frase": entry["frase"], "camino": path, "ok": ok, "motivo": reason,
                     "segundos": round(time.time() - started, 2)})
        done(rows[-1])
    return rows


def report(rows):
    cases = {}
    for row in rows:
        good, total = cases.get(row["caso"], (0, 0))
        cases[row["caso"]] = good + row["ok"], total + 1
    out = ["%-20s %d/%d" % (name, good, total) for name, (good, total) in
           sorted(cases.items(), key=lambda item: item[1][0] / item[1][1])]
    out += ["  FALLO %s «%s» [%s]: %s" % (r["caso"], r["frase"], r["camino"], r["motivo"][:120])
            for r in rows if not r["ok"]]
    good = sum(r["ok"] for r in rows)
    seconds = [r["segundos"] for r in rows]
    out.append("Total: %d/%d (%.0f %%), mediana %.2f s, p95 %.2f s" % (
        good, len(rows), 100.0 * good / len(rows), statistics.median(seconds), latencias.p95(seconds)))
    return "\n".join(out)


def collect(data, known):
    """New entries for data/banco.json: lab failures that were heard right, and real orders that failed. A real one
    has no "caso" until someone says what it should have done."""
    seen = {laboratorio.norm(e["frase"]) for e in known}
    found = []

    def add(entry):
        key = laboratorio.norm(entry["frase"])
        if key and key not in seen:
            seen.add(key)
            found.append(entry)

    for row in lines(os.path.join(data, "lab", "resultados.jsonl")):
        if not row.get("ok") and laboratorio.norm(row.get("oido")) == laboratorio.norm(row.get("frase")):
            add({"caso": row.get("caso"), "frase": row["frase"], "dato": row.get("dato", "")})
    for order in lines(os.path.join(data, "ordenes.jsonl")):
        failed = order.get("ok") is False or any(e.get("kind") == "error" for e in order.get("events") or [])
        if failed and order.get("source") != "notice":
            add({"caso": None, "frase": order.get("text") or ""})
    return found


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m sereno.asistente.banco")
    parser.add_argument("--importar", action="store_true")
    parser.add_argument("--modelo")
    args = parser.parse_args(argv)
    mine = os.path.join(rutas.DATA, "banco.json")
    entries = read(BANK) + read(mine)
    if args.importar:
        new = collect(rutas.DATA, entries)
        if new:
            rutas.write_json(mine, read(mine) + new, indent=1)
        print("%d frases nuevas en %s; %d sin «caso»: ponles uno para que cuenten." % (
            len(new), mine, sum(not e["caso"] for e in read(mine))))
        return 0
    model = args.modelo or (read(rutas.CONFIG) or {}).get("local_model") or config.LOCAL_MODEL
    brain = cerebro.Brain("claude-haiku-5-5", None, lambda intent: None, lambda: "", print,
                          os.path.join(rutas.DATA, "claude-cwd"), local_model=model,
                          examples=ejemplos.Examples(llm.Embedder(timeout=30)))
    # Loaded as the app does it: a model loaded on demand (JIT) is thrown out each time the embedder loads.
    brain.warm()
    with brain.load_lock:
        pass
    try:
        llm.llm_json(llm.LLM_URL, model, [{"role": "user", "content": "di ok"}],
                     {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]}, 0, 200, 120)
    except Exception as exc:
        print("LM Studio no responde con %s (%s). Arráncalo con: lms server start" % (model, exc))
        return 1
    rows = evaluate(entries, brain, done=lambda r: print("%s %5.1f s  %s" % (
        "bien " if r["ok"] else "FALLO", r["segundos"], r["frase"]), flush=True))
    print(report(rows))
    with open(os.path.join(rutas.DATA, "banco-resultados.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps({"t": time.strftime("%Y-%m-%d %H:%M:%S"), "modelo": model, "total": len(rows),
                            "bien": sum(r["ok"] for r in rows),
                            "fallos": [r["frase"] for r in rows if not r["ok"]]}, ensure_ascii=False) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
