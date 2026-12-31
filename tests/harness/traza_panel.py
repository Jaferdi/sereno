"""Serves the panel on 127.0.0.1 with a temporary data folder and made-up orders in its trace, to look at the
«Órdenes» page without touching the real panel: python tests/harness/traza_panel.py [port]. PIN 4321."""
import os
import sys
import threading
import time
from http.server import ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))

import aislado  # noqa: E402,F401  (temporary data folder; never touches data/)
from sereno import acciones, app, rutas, traza  # noqa: E402
from sereno.acciones import en_pantalla  # noqa: E402
from sereno.panel import servidor  # noqa: E402
from sereno.windows import pantalla  # noqa: E402

app.CONFIG["pin"] = "4321"


@acciones.action("prueba_traza")
def _prueba(intent):
    return "Abriendo %s." % intent["consulta"]


class Window:
    def read(self):
        return "Kick", [{"role": "campo", "name": "Barra de direcciones", "value": "https://kick.com/imantado"},
                        {"role": "botón", "name": "Seguir"}, {"role": "botón", "name": "Comprar entradas"}]

    def act(self, element, step, more=False):
        pass


def decide(system, schema, prompt):
    return {"falta": "", "frase": "", "pasos": [{"accion": "pulsar", "control": "Seguir", "texto": None},
                                                 {"accion": "pulsar", "control": "Comprar entradas", "texto": None}]}


def seed():
    t = traza.TRACE
    o1 = t.start("abre kick imantado y dale a seguir", "voice",
                 heard=["abre kick imantado y dale a seguir", "abre quick imantado"])
    t.add("decision", "local 1.2 s: " + traza.tools_text([{"do": "prueba_traza", "consulta": "kick.com/imantado"}]),
          who="local", seconds=1.2)
    acciones.run({"do": "prueba_traza", "consulta": "kick.com/imantado"})
    t.begin_task(o1, "kick: dale a seguir")
    out = pantalla.run("dale a seguir", decide, Window(), report=en_pantalla.reporter(o1))
    t.finish(out["say"], confirm=True, times={"transcripcion": 0.8, "cerebro_y_accion": 2.0, "voz": 0.6})

    o2 = t.start("abre kick.com/imantado", "panel")
    t.add("decision", "reglas: prueba_traza consulta=kick.com/imantado", who="reglas")
    acciones.run({"do": "prueba_traza", "consulta": "kick.com/imantado"})
    t.finish("Abriendo kick.com/imantado.", times={"cerebro_y_accion": 0.3})
    en_pantalla.watch_opened("kick.com/imantado", lambda m: None, titles=lambda: ["Panel"], sleep=lambda s: None,
                             tries=2, order=o2)

    o3 = t.start("en la calculadora pulsa 7 por 8", "voice")
    t.add("decision", "claude: pulsar en calculadora", who="claude")
    t.begin_task(o3, "calculadora")

    def feed():
        for i in range(60):
            time.sleep(2)
            t.add("screen", "pulsar botón «%d»" % i, order=o3, step="step")
    threading.Thread(target=feed, daemon=True).start()

    t.add("say", "La partida ha terminado: 3 victorias.")


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8899
    seed()
    try:
        with open(rutas.data("voz.log"), encoding="utf-8") as f:
            for line in f:
                if any(k in line for k in ("decisión:", "acción:", "pantalla", "error:", "orden (panel)", "aviso:")):
                    print(line.rstrip(), flush=True)
    except OSError as exc:
        print("sin voz.log:", exc, flush=True)
    print("listo http://127.0.0.1:%d" % port, flush=True)
    ThreadingHTTPServer(("127.0.0.1", port), servidor.Handler).serve_forever()
