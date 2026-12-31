"""Latencias: how long each stage of the real orders takes, from the ones the trace keeps in data/ordenes.jsonl.

    python -m sereno.asistente.latencias [--desde 2026-12-24T17:57]

--desde: to measure only the orders of one version of the code, from the moment the panel started with it.
The brain's time also goes by who decided: on a day with more orders for Claude it would look as if the code were
slower. The trace keeps the last 200 orders, notices included, and rounds to tenths of a second."""
import argparse
import datetime
import math
import statistics
import time

from sereno import rutas, traza

STAGES = (("transcripcion", "transcripción"), ("cerebro", "cerebro"), ("accion", "acción"),
          ("cerebro_y_accion", "cerebro y acción"), ("voz", "voz"))


def p95(values):
    """Nearest rank: always a time that was measured. With fewer than 20 it is the longest one."""
    return sorted(values)[math.ceil(len(values) * 95 / 100) - 1]


def stages(orders):
    """[(stage, its seconds in each order that went through it)]."""
    out = []
    for key, name in STAGES:
        timed = [o for o in orders if key in o["times"]]
        out.append((name, [o["times"][key] for o in timed]))
        if key == "cerebro":
            out += [("  " + who, [o["times"][key] for o in timed if o["who"] == who])
                    for who in ("reglas", "local", "claude")]
    return [(name, seconds) for name, seconds in out if seconds]


def report(orders):
    orders = [o for o in orders if o["times"]]
    if not orders:
        return "No hay órdenes con tiempos."
    when = [time.strftime("%Y-%m-%d %H:%M", time.localtime(o["at"])) for o in orders]
    out = ["%d órdenes con tiempos, del %s al %s" % (len(orders), min(when), max(when)),
           "%-18s %4s %10s %9s" % ("etapa", "n", "mediana", "p95")]
    out += ["%-18s %4d %8.2f s %7.2f s" % (name, len(seconds), statistics.median(seconds), p95(seconds))
            for name, seconds in stages(orders)]
    return "\n".join(out)


def moment(text):
    return datetime.datetime.fromisoformat(text).timestamp()


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m sereno.asistente.latencias")
    parser.add_argument("--desde", type=moment, default=0, metavar="AAAA-MM-DD[THH:MM]")
    args = parser.parse_args(argv)
    print(report([o for o in traza.Trace(path=rutas.data("ordenes.jsonl")).order_log if o["at"] >= args.desde]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
