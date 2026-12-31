import itertools
import json
import os
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sereno.asistente import cerebro  # noqa: E402
from sereno.asistente import herramientas  # noqa: E402
from sereno.windows import pantalla  # noqa: E402
from sereno.windows import uia  # noqa: E402
from sereno.windows import objetivo  # noqa: E402
import aislado  # noqa: E402,F401  (sets up Sereno with a temporary data folder)
from sereno import acciones  # noqa: E402
from sereno import app  # noqa: E402
from sereno.acciones import confirmar  # noqa: E402
from sereno.acciones import en_pantalla  # noqa: E402
from sereno.asistente import ordenes  # noqa: E402
from sereno.asistente import reglas  # noqa: E402
from sereno.windows import archivos  # noqa: E402
from sereno.windows import raton  # noqa: E402
from sereno.windows import ventanas  # noqa: E402
from sereno.windows import win32  # noqa: E402


def el(role, name, **kw):
    return dict({"role": role, "name": name}, **kw)


class FakeWindow:
    """A window whose controls change as steps run: on_act(step, element, window) may edit self.elements."""

    def __init__(self, elements, on_act=None, fail=None):
        self.elements, self.on_act, self.fail, self.done, self.hurried = elements, on_act, fail or {}, [], []

    def read(self):
        return "Ventana", [dict(e) for e in self.elements]

    def act(self, element, step, more=False):
        name = element and element["name"]
        if name in self.fail:
            raise self.fail[name]
        self.done.append((step["accion"], name, step.get("texto")))
        self.hurried.append(more)
        if self.on_act:
            self.on_act(step, element, self)


def planner(*plans):
    """decide() that answers with each plan in turn and records what it was shown."""
    seen, queue = [], list(plans)

    def decide(system, schema, prompt):
        seen.append((schema, prompt))
        return queue.pop(0)
    decide.seen = seen
    return decide


def plan(*steps, frase=""):
    return {"falta": "", "pasos": [{"accion": a, "control": c, "texto": t} for a, c, t in steps], "frase": frase}


class RunTest(unittest.TestCase):
    def test_runs_the_steps_in_order_then_says_the_final_sentence(self):
        win = FakeWindow([el("botón", "Siete"), el("botón", "Multiplicar por"), el("botón", "Ocho"),
                          el("botón", "Es igual a"), el("texto", "La pantalla muestra 0")])
        decide = planner(plan(("pulsar", "Siete", None), ("pulsar", "Multiplicar por", None),
                              ("pulsar", "Ocho", None), ("pulsar", "Es igual a", None)),
                         plan(frase="Da 56."))
        self.assertEqual(pantalla.run("7 por 8", decide, win), {"say": "Da 56."})
        self.assertEqual([d[1] for d in win.done], ["Siete", "Multiplicar por", "Ocho", "Es igual a"])
        self.assertIn("pulsar botón «Es igual a»", decide.seen[1][1])

    def test_a_field_claude_adds_to_a_step_is_let_through_and_left_out(self):
        # The CLI turned «"tipo": null» down and had the whole answer written again: 1.1 to 1.4 s more, 4 times in 9.
        self.assertNotIn("additionalProperties", json.dumps(pantalla.SCHEMA))
        extra = plan(("pulsar", "Borrar mensaje", None))
        extra["pasos"][0]["tipo"] = None
        win = FakeWindow([el("botón", "Borrar mensaje")])
        out = pantalla.run("borra el mensaje", planner(extra), win)
        self.assertEqual(out["pending"]["step"], {"accion": "pulsar", "control": "Borrar mensaje", "texto": None})

    def test_only_the_last_step_waits_for_the_window_to_settle(self):
        # Four presses in the calculator took 4 s, one of them waiting for each. A key goes to whatever has the keyboard,
        # so a press before it does wait.
        window = FakeWindow([el("botón", "7"), el("campo", "Buscar")])
        press, write, enter = ("pulsar", "7", None), ("escribir", "Buscar", "gatos"), ("tecla", None, "enter")
        for steps, hurried in (((press, press, press), [True, True, False]), ((write, enter), [True, False]),
                               ((press, enter), [False, False]), ((enter, enter, write), [False, True, False])):
            window.hurried.clear()
            pantalla.run("algo", planner(plan(*steps), plan()), window)
            self.assertEqual(window.hurried, hurried)

    def test_controls_are_offered_by_name_and_repeated_names_get_numbered(self):
        win = FakeWindow([el("botón", "Cerrar"), el("botón", "Cerrar"), el("campo", "", value="hola")])
        decide = planner(plan(frase="Nada que hacer."))
        pantalla.run("nada", decide, win)
        schema, prompt = decide.seen[0]
        self.assertIn("botón «Cerrar»\nbotón «Cerrar (2)»\ncampo «campo sin nombre» = «hola»", prompt)
        # The same schema for every window: Claude can be started with it before knowing what is in this one.
        self.assertIs(schema, pantalla.SCHEMA)

    def test_a_name_that_is_not_copied_to_the_letter(self):
        win = FakeWindow([el("botón", "Añadir a la cola"), el("botón", "Vídeo"), el("botón", "vídeo")])
        decide = planner(plan(("pulsar", "añadir a la  Cola", None)), plan(("pulsar", "VÍDEO", None)), plan(frase="No sé cuál."))
        self.assertEqual(pantalla.run("algo", decide, win)["say"], "No sé cuál.")
        self.assertEqual([d[1] for d in win.done], ["Añadir a la cola"])
        self.assertIn("no está en la ventana", decide.seen[2][1])

    def test_password_fields_show_no_value_and_are_never_typed_into(self):
        win = FakeWindow([el("campo", "Contraseña", password=True, value="secreto"), el("botón", "Entrar")])
        decide = planner(plan(("escribir", "Contraseña", "1234")), plan(frase="No puedo."))
        self.assertEqual(pantalla.run("entra", decide, win, login_ok=True)["say"], "No puedo.")
        self.assertEqual(win.done, [])
        self.assertNotIn("secreto", decide.seen[0][1])
        self.assertIn("no escribo en campos de contraseña", decide.seen[1][1])

    def test_typing_only_goes_into_fields(self):
        win = FakeWindow([el("botón", "Ocho")])
        decide = planner(plan(("escribir", "Ocho", "8")), plan(frase="Hecho."))
        pantalla.run("pon 8", decide, win)
        self.assertEqual(win.done, [])
        self.assertIn("solo se escribe en un campo", decide.seen[1][1])

    def test_search_boxes_that_are_comboboxes_take_text(self):
        # YouTube's search box reads as a combobox in Chromium; refusing it left the agent unable to search.
        win = FakeWindow([el("desplegable", "Buscar", value="")])
        decide = planner(plan(("escribir", "Buscar", "rxii"), ("tecla", None, "enter")), plan(frase="Buscado."))
        self.assertEqual(pantalla.run("busca rxii", decide, win)["say"], "Buscado.")
        self.assertEqual(win.done, [("escribir", "Buscar", "rxii"), ("tecla", None, "enter")])
        self.assertIn("desplegable «Buscar» = «»", decide.seen[0][1])

    def test_documents_take_text_but_their_content_is_not_shown(self):
        # Notepad's text area is a document: it was left out, so the agent could not write a note at all.
        win = FakeWindow([el("documento", "Editor de texto", value="línea privada")])
        decide = planner(plan(("escribir", "Editor de texto", "leche, pan")), plan(frase="Escrito."))
        self.assertEqual(pantalla.run("apunta leche y pan", decide, win)["say"], "Escrito.")
        self.assertEqual(win.done, [("escribir", "Editor de texto", "leche, pan")])
        self.assertIn("documento «Editor de texto»", decide.seen[0][1])
        self.assertNotIn("línea privada", decide.seen[0][1])

    def test_scrolls_and_safe_shortcuts_run_but_unknown_keys_do_not(self):
        # Without them it could not reach Windows' version (below the fold in Settings) nor open a browser tab.
        win = FakeWindow([el("botón", "Algo")])
        decide = planner(plan(("desplazar", None, "abajo"), ("tecla", None, "nueva pestaña"), ("tecla", None, "ctrl+w")),
                         plan(frase="Hecho."))
        pantalla.run("x", decide, win)
        self.assertEqual(win.done, [("desplazar", None, "abajo"), ("tecla", None, "nueva pestaña")])
        self.assertIn("esa tecla no la conozco", decide.seen[1][1])

    def test_a_step_that_cannot_be_undone_waits_for_a_yes_and_carries_on_after_it(self):
        gone = []
        win = FakeWindow([el("elemento", "Foto vieja"), el("botón", "Eliminar")],
                         on_act=lambda s, e, w: gone.append(1) if e and e["name"] == "Eliminar" else None)
        decide = planner(plan(("pulsar", "Foto vieja", None), ("pulsar", "Eliminar", None)))
        out = pantalla.run("borra la foto vieja", decide, win)
        self.assertEqual(out["say"], "Voy a pulsar «Eliminar». ¿Lo hago?")
        self.assertEqual(gone, [])
        self.assertEqual(win.done, [("pulsar", "Foto vieja", None)])

        decide = planner(plan(frase="Borrada."))
        again = pantalla.run("borra la foto vieja", decide, win, history=out["pending"]["history"],
                             approved=out["pending"]["step"])
        self.assertEqual(again, {"say": "Borrada."})
        self.assertEqual(gone, [1])
        self.assertIn("pulsar botón «Eliminar»", decide.seen[0][1])

    def test_messages_are_sent_without_asking(self):
        # The user's call: "no quiero confirmación" for sending; the yes after «¿Lo hago?» never arrived anyway.
        for name in ("Enviar", "👋 Saluda", "Publicar"):
            win = FakeWindow([el("campo", "Escribe un mensaje"), el("botón", name)])
            decide = planner(plan(("escribir", "Escribe un mensaje", "hola"), ("pulsar", name, None)),
                             plan(frase="Enviado."))
            self.assertEqual(pantalla.run("dile hola", decide, win)["say"], "Enviado.", name)
            self.assertEqual(win.done[-1], ("pulsar", name, None))
        chat = FakeWindow([el("campo", "Mensaje para #general")])
        decide = planner(plan(("escribir", "Mensaje para #general", "hola"), ("tecla", None, "enter")),
                         plan(frase="Enviado."))
        self.assertEqual(pantalla.run("saluda", decide, chat)["say"], "Enviado.")
        self.assertEqual(chat.done[-1], ("tecla", None, "enter"))

    def test_calling_or_inviting_someone_still_asks_first(self):
        for name in ("Iniciar llamada de voz", "Invitar amigos", "Cerrar sesión", "Comprar entradas"):
            out = pantalla.run("x", planner(plan(("pulsar", name, None))), FakeWindow([el("botón", name)]))
            self.assertIn("¿Lo hago?", out["say"], name)

    def test_paying_is_never_pressed_and_hands_over_with_a_summary(self):
        for name in ("Pagar", "Ir al pago", "Finalizar compra", "Comprar ahora", "Realizar pedido", "Pay now"):
            win = FakeWindow([el("texto", "Total 38,40 €"), el("botón", name)])
            decide = planner(plan(("pulsar", name, None)), {"frase": "Cuatro entradas, 38,40 €. El pago lo haces tú."})
            out = pantalla.run("reserva", decide, win)
            self.assertEqual(out, {"say": "Cuatro entradas, 38,40 €. El pago lo haces tú."}, name)
            self.assertEqual(win.done, [], name)
            self.assertIn("Total 38,40 €", decide.seen[1][1])

    def test_card_fields_end_the_run_before_any_step(self):
        win = FakeWindow([el("campo", "Número de tarjeta"), el("campo", "CVV"), el("botón", "Continuar")])
        decide = planner(plan(("escribir", "Número de tarjeta", "4111"), ("pulsar", "Continuar", None)),
                         {"frase": ""})
        out = pantalla.run("reserva", decide, win)
        self.assertEqual(win.done, [])
        self.assertIn("pago", out["say"])
        self.assertNotIn("pending", out)

    def test_a_login_page_waits_for_the_user_and_carries_on_after_their_go(self):
        win = FakeWindow([el("campo", "Correo"), el("campo", "Contraseña", password=True), el("botón", "Entrar")])
        out = pantalla.run("reserva", planner(), win)
        self.assertIn("iniciar sesión", out["say"])
        self.assertIsNone(out["pending"]["step"])
        self.assertTrue(out["pending"]["login_ok"])
        decide = planner(plan(frase="Hecho."))
        again = pantalla.run("reserva", decide, win, history=out["pending"]["history"], login_ok=True)
        self.assertEqual(again, {"say": "Hecho."})

    def test_going_to_the_site_the_goal_names_does_not_ask(self):
        # «Abre el navegador, entra en Kick…» started on the last tab's site and stopped to ask before kick.com.
        def go(step, element, window):
            window.elements[0] = el("campo", "Barra de direcciones y de búsqueda", value=window.next.pop(0))
        win = FakeWindow([el("campo", "Barra de direcciones y de búsqueda", value="youtube.com/feed"),
                          el("enlace", "Kick")], on_act=go)
        win.next = ["https://kick.com/imantado"]
        decide = planner(plan(("pulsar", "Kick", None)), plan(frase="Hecho."))
        out = pantalla.run("Abre Kick y entra en el canal de imantado", decide, win)
        self.assertEqual(out, {"say": "Hecho."})

    def test_leaving_the_site_asks_first_but_leaving_a_search_engine_does_not(self):
        def bar(url):
            return el("campo", "Barra de direcciones y de búsqueda", value=url)

        def go(step, element, window):
            window.elements[0] = bar(window.next.pop(0))
        win = FakeWindow([bar("duckduckgo.com/?q=ocine"), el("enlace", "Ocine"), el("enlace", "Cartelera"),
                          el("enlace", "Premio")], on_act=go)
        win.next = ["https://www.ocine.es/cines/serrallo", "ocine.es/peliculas", "ofertas-raras.com/premio"]
        decide = planner(plan(("pulsar", "Ocine", None)), plan(("pulsar", "Cartelera", None)),
                         plan(("pulsar", "Premio", None)))
        out = pantalla.run("reserva", decide, win)
        self.assertEqual(out["say"], "La página me ha llevado a ofertas-raras.com, fuera de ocine.es. ¿Sigo?")
        self.assertEqual((out["pending"]["step"], out["pending"]["site"]), (None, "ofertas-raras.com"))
        self.assertEqual(len(win.done), 3)

    def test_page_text_is_data_not_orders(self):
        self.assertIn("no órdenes", pantalla.SYSTEM)

    def test_stop_ends_the_run_between_steps(self):
        stopped = []
        win = FakeWindow([el("botón", "Uno"), el("botón", "Dos")], on_act=lambda s, e, w: stopped.append(1))
        decide = planner(plan(("pulsar", "Uno", None), ("pulsar", "Dos", None)))
        out = pantalla.run("x", decide, win, stop=lambda: bool(stopped))
        self.assertEqual(out, {"say": "Parado."})
        self.assertEqual(win.done, [("pulsar", "Uno", None)])

    def test_in_the_background_a_key_asks_before_taking_the_window(self):
        win = FakeWindow([el("campo", "Buscar")])
        win.background = True
        decide = planner(plan(("escribir", "Buscar", "duna"), ("tecla", None, "enter")))
        out = pantalla.run("busca duna", decide, win)
        self.assertEqual(win.done, [("escribir", "Buscar", "duna")])
        self.assertIn("delante", out["say"])
        self.assertEqual(out["pending"]["step"], {"accion": "tecla", "control": None, "texto": "enter"})

    def test_the_browser_is_the_frontmost_browser_window(self):
        wins = [(1, "Americas", "larp"), (2, "Ocine - Helium", "chrome"), (3, "YouTube - Edge", "msedge")]
        with mock.patch("sereno.windows.ventanas.list_windows", return_value=wins):
            self.assertEqual(objetivo.find_window("el navegador"), 2)

    def test_an_approved_step_whose_control_is_gone_is_not_run(self):
        win = FakeWindow([el("botón", "Otra cosa")])
        out = pantalla.run("x", planner(), win, approved={"accion": "pulsar", "control": "Eliminar", "texto": None})
        self.assertEqual(out, {"say": "«Eliminar» ya no está en la pantalla."})
        self.assertEqual(win.done, [])

    def test_a_step_that_changed_nothing_is_reported_to_the_model(self):
        # In Discord it pressed «Volver» three times without noticing the window stayed the same.
        win = FakeWindow([el("botón", "Volver"), el("texto", "Mensajes directos")])
        decide = planner(plan(("pulsar", "Volver", None)), plan(frase="No he podido."))
        pantalla.run("vuelve a amigos", decide, win)
        self.assertIn("pulsar botón «Volver» (la ventana no cambió)", decide.seen[1][1])

    def test_a_control_that_changed_or_cannot_be_pressed_is_reported_to_the_model(self):
        win = FakeWindow([el("botón", "Aleatorio"), el("texto", "Lista")],
                         fail={"Aleatorio": pantalla.Stale(), "Lista": RuntimeError("ese control no se deja pulsar")})
        decide = planner(plan(("pulsar", "Aleatorio", None), ("pulsar", "Lista", None)),
                         plan(("pulsar", "Lista", None)), plan(frase="No he podido."))
        self.assertEqual(pantalla.run("aleatorio", decide, win)["say"], "No he podido.")
        self.assertIn("la ventana cambió antes de tocarlo", decide.seen[1][1])
        self.assertIn("ese control no se deja pulsar", decide.seen[2][1])

    def test_a_step_that_opens_another_window_is_told_to_the_model_and_ends_the_plan(self):
        # "Entra en Fotos y después en Verano": the folder opened in the user's own file manager and the model, told
        # that nothing had changed, kept pressing it.
        win = FakeWindow([el("elemento", "Fotos"), el("botón", "Verano")])
        win.act = lambda element, step, more: win.done.append(element["name"]) or "Fotos - rustyfiles"
        decide = planner(plan(("pulsar", "Fotos", None), ("pulsar", "Verano", None)), plan(frase="Listo."))
        pantalla.run("entra en Fotos y después en Verano", decide, win)
        self.assertEqual(win.done, ["Fotos"])
        self.assertIn("pulsar elemento «Fotos» (se abrió otra ventana: «Fotos - rustyfiles»)", decide.seen[1][1])
        self.assertNotIn("no cambió", decide.seen[1][1])

    def test_an_app_that_is_still_loading_is_waited_for(self):
        # Opened for the first time since the PC started, WhatsApp takes over 6 s to show the chats: asked to write to
        # someone, the run ended there with "todavía se están cargando".
        def loads(step, element, win):
            win.elements = [el("celda", "Paco")]
        win = FakeWindow([el("texto", "Cargando tus chats")], loads)
        decide = planner(plan(("esperar", None, None)), plan(frase="Listo."))
        self.assertEqual(pantalla.run("abre el chat de Paco", decide, win), {"say": "Listo."})
        self.assertIn("esperar", decide.seen[0][0]["properties"]["pasos"]["items"]["properties"]["accion"]["enum"])
        self.assertIn("celda «Paco»", decide.seen[1][1])

    def test_a_loading_window_that_goes_away_is_not_the_order_done(self):
        # Programs like Discord start with a small window of their own that closes when the real one opens.
        win = FakeWindow([el("texto", "Iniciando")], lambda step, element, win: win.elements.clear())
        out = pantalla.run("abre el chat de Paco", planner(plan(("esperar", None, None))), win)
        self.assertNotIn("Hecho", out["say"])

    def test_stops_when_it_keeps_repeating_the_same_step(self):
        win = FakeWindow([el("elemento", "Bluetooth y dispositivos")])
        decide = planner(*[plan(("pulsar", "Bluetooth y dispositivos", None))] * 5)
        out = pantalla.run("ve a bluetooth", decide, win)
        self.assertIn("atascado", out["say"])
        self.assertEqual(len(win.done), 3)

    def test_an_empty_window_is_said_plainly(self):
        out = pantalla.run("x", planner(), FakeWindow([]))
        self.assertIn("No veo ningún control", out["say"])

    def test_selected_and_toggled_controls_show_their_state(self):
        decide = planner(plan(frase="Ya está."))
        pantalla.run("x", decide, FakeWindow([el("elemento", "Sonido", state="seleccionado"),
                                              el("casilla", "Aleatorio", state="activado")]))
        self.assertIn("elemento «Sonido» (seleccionado)", decide.seen[0][1])
        self.assertIn("casilla «Aleatorio» (activado)", decide.seen[0][1])


class FindWindowTest(unittest.TestCase):
    def test_store_apps_use_their_frame_window(self):
        windows = [(1, "Configuración", "ApplicationFrameHost"), (2, "Configuración", "SystemSettings")]
        with mock.patch("sereno.windows.ventanas.list_windows", return_value=windows):
            self.assertEqual(objetivo.find_window("configuración"), 1)
            self.assertIsNone(objetivo.find_window("spotify"))


    def test_a_misheard_app_name_finds_the_closest_window(self):
        # Whisper heard "WhatsApp" as "Wasp", and the agent said it saw no Wasp window.
        windows = [(5, "WhatsApp", "WhatsApp.Root"), (6, "Jugando | DuoDinamico - Discord", "Discord")]
        with mock.patch("sereno.windows.ventanas.list_windows", return_value=windows):
            self.assertEqual(objetivo.find_window("Wasp"), 5)
            self.assertEqual(objetivo.find_window("wasap"), 5)
            self.assertIsNone(objetivo.find_window("Telegram"))

    def test_an_app_that_is_closed_is_not_taken_for_a_window_that_mentions_it(self):
        windows = [(5, "Automatización de WhatsApp y Discord — Claude", "claude")]
        with mock.patch.object(ventanas, "list_windows", return_value=windows):
            self.assertIsNone(objetivo.find_window("WhatsApp"))
            self.assertIsNone(objetivo.find_window("wasap"))

    def test_an_app_named_in_the_goal_is_found_among_the_open_windows(self):
        # "Escribe por WhatsApp que ya estoy" with no app picked out ran on Discord, the window in front on another screen.
        windows = [(5, "WhatsApp", "WhatsApp.Root"), (6, "Jugando | DuoDinamico - Discord", "Discord"),
                   (7, "Panel de escritorio", "WindowsTerminal")]
        with mock.patch("sereno.windows.ventanas.list_windows", return_value=windows):
            self.assertEqual(objetivo.app_in_goal("escribe por WhatsApp que ya estoy"), "WhatsApp")
            self.assertEqual(objetivo.app_in_goal("en discord entra al canal general"), "Discord")
            self.assertIsNone(objetivo.app_in_goal("dale a aceptar"))
            self.assertIsNone(objetivo.app_in_goal("ve al panel de escritorio"))

    def test_the_panel_console_is_never_the_window_in_front(self):
        for title in ("Panel de escritorio", "Panel", "Panel - Google Chrome"):
            self.assertTrue(objetivo.is_panel(title), title)
        self.assertFalse(objetivo.is_panel("WhatsApp"))


class BrainTest(unittest.TestCase):
    def test_tool_maps_to_a_screen_intent(self):
        self.assertEqual(herramientas.to_intent("en_pantalla", {"texto": "activa el aleatorio", "nombre": "Spotify"}, {}),
                         {"do": "screen", "goal": "activa el aleatorio", "name": "Spotify"})
        with self.assertRaises(ValueError):
            herramientas.to_intent("en_pantalla", {"texto": None, "nombre": None}, {})

    def test_local_schema_has_the_tool_with_its_fields(self):
        variants = herramientas.build_schema_local({"devices": [], "apps": [], "games": [], "actions": []})
        variants = variants["properties"]["acciones"]["items"]["anyOf"]
        tool = next(v for v in variants if v["properties"]["herramienta"]["enum"] == ["en_pantalla"])
        self.assertEqual(set(tool["properties"]), {"herramienta", "texto", "nombre"})

    def test_a_question_from_the_screen_agent_keeps_its_confirmation_token(self):
        b = cerebro.Brain("m", lambda i: {"reply": "Voy a pulsar «Enviar». ¿Lo hago?", "confirm": "tok"},
                          lambda i: None, lambda: "", lambda *_: None, ".")
        b._think = lambda ctx, p: ({"structured_output": {"acciones": [{"herramienta": "en_pantalla",
                                                                        "texto": "envíalo", "nombre": None}],
                                                          "respuesta": ""}}, "claude")
        out = b.ask("envíalo", {}, "lunes")
        self.assertEqual(out["reply"], "Voy a pulsar «Enviar». ¿Lo hago?")
        self.assertEqual(out["confirm"], "tok")


class ServerTest(unittest.TestCase):
    def tearDown(self):
        confirmar.PENDING.update(token=None, intent=None)

    def test_a_risky_step_is_parked_and_the_yes_carries_on(self):
        step = {"accion": "pulsar", "control": "Enviar", "texto": None}
        runs = []

        def run(goal, decide, backend, history=None, approved=None, **kw):
            runs.append((goal, history, approved))
            return {"say": "Enviado."} if approved else {"say": "¿Lo envío?", "pending": {"step": step,
                                                                                      "history": ["h"]}}
        with mock.patch.object(objetivo, "find_window", return_value=42), \
                mock.patch.object(uia, "UIABackend"), mock.patch.object(pantalla, "run", run), \
                mock.patch.object(uia.user32, "IsWindow", return_value=True):
            out = acciones.run({"do": "screen", "goal": "envíalo", "name": None})
            self.assertEqual(out["reply"], "¿Lo envío?")
            self.assertEqual(out["confirm"], confirmar.PENDING["token"])
            self.assertEqual(confirmar.PENDING["intent"]["hwnd"], 42)
            self.assertGreater(confirmar.PENDING["until"], time.time())
            self.assertEqual(confirmar.confirm_pending(), "Enviado.")
        self.assertEqual(runs[1], ("envíalo", ["h"], step))

    def test_a_yes_carries_on_in_the_window_the_run_had_moved_to(self):
        win = FakeWindow([el("botón", "Eliminar")])
        win.hwnd = 77
        with mock.patch.object(app, "BRAIN", mock.Mock(decide=planner(plan(("pulsar", "Eliminar", None))))), \
                mock.patch.object(objetivo, "find_window", return_value=42), \
                mock.patch.object(uia, "UIABackend", return_value=win):
            acciones.run({"do": "screen", "goal": "bórralo", "name": "explorador"})
        self.assertEqual(confirmar.PENDING["intent"]["hwnd"], 77)

    def screen(self, run, **kw):
        from contextlib import ExitStack
        stack = ExitStack()
        stack.enter_context(mock.patch.object(objetivo, "find_window", mock.Mock(return_value=42)))
        stack.enter_context(mock.patch.object(pantalla, "run", run))
        stack.enter_context(mock.patch.object(uia, "UIABackend", kw.get("backend", mock.Mock())))
        return stack

    def test_a_long_screen_task_answers_at_once_and_announces_the_result_later(self):
        def run(goal, decide, backend, **kw):
            time.sleep(0.3)
            return {"say": "Listo, cuatro entradas."}
        voice = mock.Mock()
        with self.screen(run), mock.patch.object(en_pantalla, "SCREEN_WAIT", 0.05), mock.patch.object(app, "VOICE", voice):
            out = acciones.run({"do": "screen", "goal": "reserva", "name": "navegador"})
            self.assertIn("te aviso", out["reply"])
            for _ in range(40):
                if voice.announce.called:
                    break
                time.sleep(0.05)
        voice.announce.assert_called_once_with("Listo, cuatro entradas.", confirm=None)

    def test_saying_para_stops_a_running_screen_task(self):
        def run(goal, decide, backend, stop, **kw):
            while not stop():
                time.sleep(0.02)
            return {"say": "Parado."}
        voice = mock.Mock()
        with self.screen(run), mock.patch.object(en_pantalla, "SCREEN_WAIT", 0.05), mock.patch.object(app, "VOICE", voice):
            acciones.run({"do": "screen", "goal": "reserva", "name": "navegador"})
            self.assertEqual(ordenes.ask("para")["reply"], "Vale, lo dejo.")
            for _ in range(40):
                if not en_pantalla.SCREEN["stop"]:
                    break
                time.sleep(0.05)
        self.assertIsNone(en_pantalla.SCREEN["stop"])
        voice.announce.assert_not_called()
        said = [t for t in ("Para.", "Déjalo, Jarvis", "para ya", "para la música", "para el ordenador a las 3")
                if en_pantalla.STOP_SCREEN.match(reglas.clean(t))]
        self.assertEqual(said, ["Para.", "Déjalo, Jarvis", "para ya"])

    def test_while_gaming_the_window_is_never_brought_to_the_front(self):
        backend = mock.Mock()
        with self.screen(mock.Mock(return_value={"say": "Hecho."}), backend=backend), \
                mock.patch.object(app.GAME, "on", True):
            acciones.run({"do": "screen", "goal": "reserva", "name": "navegador"})
        self.assertTrue(backend.call_args.kwargs["background"])

    def test_a_login_wait_lasts_five_minutes_and_the_go_carries_on_signed_in(self):
        calls = []

        def run(goal, decide, backend, **kw):
            calls.append(kw)
            if len(calls) == 1:
                return {"say": pantalla.LOGIN_SAY, "pending": {"step": None, "history": ["h"], "site": "ocine.es",
                                                              "login_ok": True}}
            return {"say": "Hecho."}
        with self.screen(run), mock.patch.object(uia.user32, "IsWindow", return_value=True):
            acciones.run({"do": "screen", "goal": "reserva", "name": "navegador"})
            self.assertGreater(confirmar.PENDING["until"], time.time() + 200)
            self.assertEqual(confirmar.confirm_pending(), "Hecho.")
        self.assertEqual((calls[1]["site"], calls[1]["login_ok"], calls[1]["history"]), ("ocine.es", True, ["h"]))

    def test_waits_for_a_window_that_is_still_opening(self):
        # "Abre WhatsApp y escríbele a Paco": the screen step runs while the app is still starting.
        found = iter([None, None, 42])
        with mock.patch.object(objetivo, "find_window", side_effect=lambda name: next(found)), \
                mock.patch.object(archivos, "programs", return_value={"WhatsApp": "shell:AppsFolder\\W!App"}), \
                mock.patch.object(os, "startfile"), \
                mock.patch.object(uia, "UIABackend"), mock.patch.object(time, "sleep"), \
                mock.patch.object(pantalla, "run", return_value={"say": "Hecho."}):
            self.assertEqual(acciones.run({"do": "screen", "goal": "x", "name": "WhatsApp"})["reply"], "Hecho.")

    def test_an_app_running_in_the_tray_is_opened_to_get_its_window(self):
        # WhatsApp closed with the X keeps running in the tray, with no window: "no veo ninguna ventana de WhatsApp".
        found, opened = iter([None, 42]), []
        with mock.patch.object(objetivo, "find_window", side_effect=lambda name: next(found)), \
                mock.patch.object(archivos, "programs", return_value={"WhatsApp": "shell:AppsFolder\\W!App"}), \
                mock.patch.object(os, "startfile", side_effect=opened.append), \
                mock.patch.object(uia, "UIABackend"), mock.patch.object(time, "sleep"), \
                mock.patch.object(pantalla, "run", return_value={"say": "Hecho."}):
            self.assertEqual(acciones.run({"do": "screen", "goal": "x", "name": "Wasp"})["reply"], "Hecho.")
        self.assertEqual(opened, ["shell:AppsFolder\\W!App"])

    def test_what_is_not_installed_is_used_on_its_website(self):
        # Discord was uninstalled: "mándale un hola a Paco por Discord" waited 8 s to say it saw no window.
        # The second time, as in "abre Discord y mándale un hola a Paco": its first half has just opened it.
        for before in ([], [{"do": "files", "op": "abrir_programa", "nombre": "Discord"}]):
            found, opened = iter([None, None, 42]), []
            with mock.patch.object(objetivo, "find_window", side_effect=lambda name: next(found)), \
                    mock.patch.object(archivos, "programs", return_value={}), \
                    mock.patch.object(os, "startfile", side_effect=opened.append), \
                    mock.patch.dict(ventanas.LAST_SITE, {"url": None, "at": 0.0}), \
                    mock.patch.object(ventanas, "list_windows", return_value=[]), \
                    mock.patch.object(uia, "UIABackend"), mock.patch.object(time, "sleep"), \
                    mock.patch.object(pantalla, "run", return_value={"say": "Hecho."}):
                for intent in before:
                    acciones.run(intent)
                self.assertEqual(acciones.run({"do": "screen", "goal": "x", "name": "Discord"})["reply"], "Hecho.")
            self.assertEqual(opened, ["https://discord.com/app"])

    def test_a_chat_open_in_another_tab_is_not_loaded_again(self):
        # Discord takes 2.6 s to load in a new tab, and 0.5 s to go to the one it already had.
        for tab, opened in (("(3) Discord | Amigos", []), ("Cómo usar Discord - YouTube", ["https://discord.com/app"])):
            with self.subTest(tab=tab):
                window = FakeWindow([el("pestaña", "Teruel - Wikipedia"), el("pestaña", tab)])
                window.front = lambda: True
                found, started = iter([None, None, 42]), []
                with mock.patch.object(objetivo, "find_window", side_effect=lambda name: next(found)), \
                        mock.patch.object(archivos, "programs", return_value={}), \
                        mock.patch.object(os, "startfile", side_effect=started.append), \
                        mock.patch.dict(ventanas.LAST_SITE, {"url": None, "at": 0.0}), \
                        mock.patch.object(ventanas, "list_windows", return_value=[
                            (5, "Notas", "notepad"), (7, "Teruel - Wikipedia - Vivaldi", "vivaldi")]), \
                        mock.patch.object(uia, "UIABackend", return_value=window), mock.patch.object(time, "sleep"), \
                        mock.patch.object(pantalla, "run", return_value={"say": "Hecho."}):
                    acciones.run({"do": "screen", "goal": "x", "name": "Discord"})
                self.assertEqual(started, opened)
                self.assertEqual(window.done, [] if opened else [("pulsar", tab, None)])

    def test_the_app_said_in_the_goal_is_used_when_none_was_picked_out(self):
        asked = []
        with mock.patch.object(objetivo, "app_in_goal", return_value="WhatsApp"), \
                mock.patch.object(objetivo, "find_window", side_effect=lambda name: asked.append(name) or 42), \
                mock.patch.object(uia, "UIABackend"), mock.patch.object(pantalla, "run", return_value={"say": "Hecho."}):
            acciones.run({"do": "screen", "goal": "escribe por WhatsApp que ya estoy", "name": None})
        self.assertEqual(asked, ["WhatsApp"])

    def test_no_window_is_said_plainly(self):
        with mock.patch.object(objetivo, "find_window", return_value=None), \
                mock.patch.object(objetivo, "app_in_goal", return_value=None), \
                mock.patch.object(archivos, "programs", return_value={}), \
                mock.patch.object(time, "sleep"):
            self.assertEqual(acciones.run({"do": "screen", "goal": "x", "name": "Spotify"})["reply"],
                             "No veo ninguna ventana de Spotify abierta.")
            self.assertEqual(acciones.run({"do": "screen", "goal": "x", "name": None})["reply"],
                             "Dime en qué programa lo hago.")


class Desk:
    """The windows on screen, as user32 tells them: which is in front, who owns each dialog, the pointer and the time
    of the user's last key or mouse move."""

    def __init__(self, front, *others):
        self.front, self.open, self.owner, self.input = front, {front, *others}, {}, 0
        self.pointer, self.path, self.hand, self.locked = (0, 0), [], None, False
        self.clicks, self.below = [], None

    def GetForegroundWindow(self):
        return self.front

    def SetForegroundWindow(self, hwnd):
        if not self.locked:
            self.front = hwnd

    def keybd_event(self, vk, scan, flags, extra):
        self.locked = False  # Windows lets the program that sent the last input take the front

    def ShowWindow(self, hwnd, how):
        self.open.add(hwnd)

    def IsWindowVisible(self, hwnd):
        return hwnd in self.open

    def IsIconic(self, hwnd):
        return False

    def GetWindow(self, hwnd, relation):
        return self.owner.get(hwnd, 0)

    def GetPhysicalCursorPos(self, point):
        point._obj.x, point._obj.y = self.pointer
        return 1

    def SetPhysicalCursorPos(self, x, y):
        self.path.append((x, y))
        self.pointer = self.hand if self.hand and len(self.path) == 5 else (x, y)

    def WindowFromPhysicalPoint(self, point):
        return self.below or self.front

    def GetAncestor(self, hwnd, which):
        return hwnd

    def mouse_event(self, flags, dx, dy, data, extra):
        if flags == 2:
            self.clicks.append(self.pointer)


class Control:
    def __init__(self, name, box=(0, 0, 0, 0)):
        self.CurrentName, self.CurrentControlType, self.CurrentIsPassword = name, 50000, False
        self.CurrentBoundingRectangle = self.CachedBoundingRectangle = mock.Mock(
            left=box[0], top=box[1], right=box[2], bottom=box[3])


class Pressable(Control):
    """A control that says which of its accessibility actions were used."""

    def __init__(self, name, framework, *actions, box=(100, 100, 300, 160), kind=50029, inside=None):
        super().__init__(name, box)
        self.CurrentControlType = self.CachedControlType = kind
        self.CachedName, self.CurrentFrameworkId = name, framework
        self.actions, self.inside, self.used = actions, inside, []

    def pattern(self, which):
        way = next(way for way, name in uia.PRESSES.items() if name == which)
        if way in self.actions:
            return mock.Mock(CurrentDefaultAction="Hacer doble clic", **{way: lambda: self.used.append(way)})


class OpenTabTest(unittest.TestCase):
    """"Abre Discord" with its tab already open. To look for it, every browser window was brought to the front, one after
    another, minimized ones too."""

    def go(self, windows, minimized=()):
        """windows: {title: its tabs}. Returns whether it went to one, what came to the front and what was pressed."""
        titles, front, pressed = list(windows), [], []
        listed = [(n, title, "vivaldi.exe") for n, title in enumerate(titles)]

        class Backend:
            def __init__(self, hwnd, type_text, background=False):
                self.hwnd, self.background = hwnd, background
                if not background:
                    self.front()

            def front(self):
                front.append(titles[self.hwnd])

            def read(self):
                return titles[self.hwnd], [el("pestaña", tab) for tab in windows[titles[self.hwnd]]]

            def act(self, element, step, more=False):
                pressed.append((element["name"], self.background))
        with mock.patch.object(uia, "UIABackend", Backend), \
                mock.patch.object(uia, "user32", mock.Mock(IsIconic=lambda hwnd: titles[hwnd] in minimized)), \
                mock.patch.object(ventanas, "list_windows", return_value=listed), \
                mock.patch.object(ventanas, "bring_front", lambda hwnd: front.append(titles[hwnd])):
            return objetivo.to_tab("discord"), front, pressed

    def test_looking_for_it_brings_nothing_to_the_front(self):
        windows = {"Marca - Vivaldi": ["Marca", "Gatos"], "Correo - Vivaldi": ["Correo"], "Tiempo - Vivaldi": ["Tiempo"]}
        self.assertEqual(self.go(windows, minimized=["Correo - Vivaldi"]), (False, [], []))

    def test_only_the_window_that_has_it_comes_to_the_front(self):
        windows = {"Marca - Vivaldi": ["Marca"], "Correo - Vivaldi": ["Correo", "Discord | Amigos"]}
        self.assertEqual(self.go(windows), (True, ["Correo - Vivaldi"], [("Discord | Amigos", False)]))

    def test_a_minimized_window_is_known_by_the_tab_in_its_title(self):
        windows = {"Marca - Vivaldi": ["Marca"], "Discord | Amigos - Vivaldi": []}
        self.assertEqual(self.go(windows, minimized=windows), (True, ["Discord | Amigos - Vivaldi"], []))


class RealWindowTest(unittest.TestCase):
    """UIABackend over a fake desktop: following the window a step opens and showing the pointer."""

    def setUp(self):
        self.desk = Desk(1, 9)
        for module in (uia, ventanas, raton):
            patch = mock.patch.object(module, "user32", self.desk)
            patch.start()
            self.addCleanup(patch.stop)
        self.clock = 0.0

        def sleep(seconds):
            self.clock += seconds
        for patch in (mock.patch.object(time, "sleep", side_effect=sleep),
                      mock.patch.object(time, "monotonic", lambda: self.clock),
                      mock.patch.object(win32, "last_input", lambda: self.desk.input),
                      mock.patch.object(ventanas, "list_windows",
                                        lambda: [(h, "Ventana %d" % h, "app") for h in self.desk.open])):
            patch.start()
            self.addCleanup(patch.stop)

    def backend(self, on_press=lambda: None, background=False):
        backend = object.__new__(uia.UIABackend)
        backend.uia, backend.type_text, backend.background = mock.Mock(), mock.Mock(), background
        backend.auto = mock.Mock(ElementFromHandle=lambda hwnd: Control("Ventana %d" % hwnd, (0, 0, 1000, 800)))
        backend._attach(1)
        backend._read = lambda: (backend.root.CurrentName, [el("botón", "En %d" % backend.hwnd)])
        backend._press_element = lambda control, spot: on_press()
        return backend

    def press(self, backend, box=(0, 0, 0, 0), more=False):
        control = Control("Fotos", box)
        return backend.act({"name": "Fotos", "ct": 50000, "el": control, "role": "botón"},
                           {"accion": "pulsar", "control": "Fotos", "texto": None}, more)

    def opens(self, hwnd, owner=0):
        def on_press():
            self.desk.open.add(hwnd)
            self.desk.owner[hwnd], self.desk.front = owner, hwnd
        return on_press

    def test_the_run_goes_on_in_the_window_a_step_opened(self):
        backend = self.backend(self.opens(2))
        self.assertEqual(self.press(backend), "Ventana 2")
        self.assertEqual(backend.read(), ("Ventana 2", [el("botón", "En 2")]))

    def test_a_step_that_stays_in_its_window_opens_nothing(self):
        self.assertIsNone(self.press(self.backend()))

    def test_a_window_the_user_goes_to_is_never_followed(self):
        def user_clicks_another_window():
            self.opens(9)()
            sleep = uia.time.sleep.side_effect
            uia.time.sleep.side_effect = lambda s: (sleep(s), setattr(self.desk, "input", 5))
        backend = self.backend(user_clicks_another_window)
        self.assertIsNone(self.press(backend))
        self.assertEqual(backend.hwnd, 1)

    def test_the_window_the_user_already_had_in_front_is_never_followed(self):
        backend = self.backend()
        self.desk.front, self.desk.input = 9, 5
        self.assertIsNone(self.press(backend))
        self.assertEqual(backend.hwnd, 1)

    def test_closing_our_window_does_not_move_the_run_to_the_one_behind(self):
        def close():
            self.desk.open.discard(1)
            self.desk.front = 9
        backend = self.backend(close)
        self.assertIsNone(self.press(backend))
        self.assertEqual(backend.hwnd, 1)

    def test_when_a_dialog_closes_the_run_goes_back_to_its_window(self):
        backend = self.backend(self.opens(2, owner=1))
        self.assertEqual(self.press(backend), "Ventana 2")

        def accept():
            self.desk.open.discard(2)
            self.desk.front, self.desk.input = 1, 5
        backend._press_element = lambda control, spot: accept()
        self.assertEqual(self.press(backend), "Ventana 1")

    def test_a_window_that_took_long_to_open_is_read_before_the_next_step(self):
        backend = self.backend()
        self.press(backend)
        self.opens(2)()
        with self.assertRaises(pantalla.Stale):
            self.press(backend)
        self.assertEqual(backend.read()[0], "Ventana 2")

    def test_waiting_ends_when_the_window_is_not_what_the_model_saw_or_after_a_while(self):
        # A page finished loading in the 3 s the model took to say "esperar", and 8 s went by waiting for more.
        for grows, least, most in ((2.0, 2.0, 2.7), (0.0, 0.0, 0.7), (99, 7.5, 9.5)):
            backend, start = self.backend(), self.clock
            backend._read = lambda: ("WhatsApp", [el("celda", "x")] * (5 if self.clock - start > grows else 1))
            backend.seen = "WhatsApp", 1
            backend.act(None, {"accion": "esperar", "control": None, "texto": None})
            self.assertTrue(least <= self.clock - start <= most, self.clock - start)

    def settled(self, sights, more=False, web=False):
        """How long after a press the step is given for done, in a window that shows each of `sights` ({second: controls}
        measured in real ones) from that moment on."""
        backend = self.backend()
        pressed = []
        backend._press_element = lambda control, spot: pressed.append(self.clock)
        before = sights.pop(None, [el("botón", "Antes")])
        backend.web = web

        def read():
            past = [at for at in sights if pressed and self.clock - pressed[0] >= at - 1e-6]
            return "Ventana", sights[max(past)] if past else before
        backend._read = read
        self.press(backend, more=more)
        return round(self.clock - pressed[0], 2)

    def test_a_window_is_waited_for_as_long_as_it_keeps_changing(self):
        # Settings, opening a page: it was given 1.35 s, two equal looks 0.45 s apart.
        page = {at: [el("texto", "Fila")] * n for at, n in ((0.0, 50), (0.13, 51), (0.18, 54), (0.37, 55), (0.53, 56))}
        self.assertTrue(0.6 <= self.settled(page) <= 0.8)
        # WhatsApp's search stops for 0.3 s before its last results.
        search = {at: [el("celda", "Chat")] * n for at, n in ((0.0, 53), (0.22, 52), (0.57, 50), (0.87, 52))}
        self.assertTrue(1.1 <= self.settled(search, web=True) <= 1.3)

    def test_a_page_that_stops_halfway_is_waited_for_until_it_has_loaded(self):
        # Vivaldi says so in its reload button, and in Chrome and Edge the page is gone meanwhile. Read halfway, YouTube
        # showed 28 controls and no video, and the model gave up on the search.
        bar, page = el("campo", "Dirección y barra de búsqueda"), el(pantalla.DOCUMENT, "YouTube")
        for blank in ([bar, page, el("botón", "Detener")], [bar, el("botón", "Actualizar")]):
            load = {None: [bar, page], 0.5: blank, 1.4: blank + [page, el("enlace", "Un vídeo")],
                    1.7: [bar, page, el("botón", "Recargar")] + [el("enlace", "Un vídeo")] * 20}
            self.assertTrue(2.0 <= self.settled(load, web=True) <= 2.2)
        # A page whose ads never finish is not waited for much longer once it stands still.
        self.assertLess(self.settled({0.2: [bar, page, el("botón", "Detener")]}, web=True), 1.6)

    def test_a_stop_button_outside_a_browser_is_not_a_page_loading(self):
        self.assertLess(self.settled({0.1: [el("botón", "Detener")]}), 0.5)

    def test_a_step_with_no_effect_is_waited_for_a_little_longer(self):
        self.assertTrue(0.75 <= self.settled({}) <= 0.95)

    def test_a_clock_or_a_progress_bar_does_not_hold_the_step(self):
        ticking = {n / 10: [el("texto", "%d %%" % n)] for n in range(60)}
        self.assertLess(self.settled(ticking), 1.0)
        # And something that never stops is left after 4 s.
        spinning = {n / 10: [el("texto", "x" * n)] for n in range(80)}
        self.assertTrue(3.9 <= self.settled(spinning) <= 4.2)

    def test_between_steps_of_a_plan_the_window_only_has_to_take_each_one_in(self):
        self.assertLessEqual(self.settled({}, more=True), 0.35)
        self.assertLessEqual(self.settled({0.05: [el("texto", "Con siete")]}, more=True), 0.25)

    def test_who_knows_what_comes_next_waits_for_nothing_else(self):
        page = {at: [el("texto", "Fila")] * n for at, n in ((0.1, 5), (0.3, 8), (0.6, 12), (0.9, 15))}
        self.assertTrue(0.3 <= self.settled(dict(page), more=lambda elements: len(elements) >= 8) <= 0.4)
        self.assertTrue(0.1 <= self.settled(dict(page), more=lambda elements: True) <= 0.2)
        # When it does not come, the window has to stand still, as with any other step.
        self.assertEqual(self.settled(dict(page), more=lambda elements: False), self.settled(dict(page)))

    def test_a_wait_can_be_for_something_in_particular(self):
        backend, start = self.backend(), self.clock
        backend._read = lambda: ("Discord", [el("botón", "x")] * (
            3 if self.clock - start < 0.4 else 6 if self.clock - start < 1.8 else 20))
        backend.seen = "Discord", 3
        backend.act(None, {"accion": "esperar", "control": None, "texto": None}, lambda elements: len(elements) >= 20)
        self.assertTrue(1.7 <= self.clock - start <= 2, self.clock - start)

    def test_what_is_typed_brings_suggestions_that_the_enter_does_not_wait_for(self):
        field = Pressable("Buscar", "Chrome", kind=50004)
        backend, looks = self.mouse_backend(field), itertools.count()
        field.CurrentHasKeyboardFocus = True
        backend._read = lambda: ("Ventana", [el("elemento", "Sugerencia")] * next(looks))
        element = {"name": "Buscar", "ct": 50004, "el": field, "role": "campo"}
        with mock.patch.object(uia, "_keys"):
            backend.type_text.side_effect = lambda text: setattr(self, "typed", self.clock)
            backend.act(element, {"accion": "escribir", "control": "Buscar", "texto": "gatos"}, True)
        self.assertLessEqual(self.clock - self.typed, 0.06)

    def test_a_window_already_in_front_is_not_waited_for(self):
        backend, start = self.backend(), self.clock
        self.assertTrue(backend.front())
        self.assertEqual(self.clock, start)

    def test_the_window_is_put_in_front_even_when_windows_guards_it(self):
        # From the panel, a background program, SetForegroundWindow only blinked in the taskbar: nothing was typed.
        self.desk.front, self.desk.locked = 9, True
        self.assertTrue(self.backend().front())
        self.desk.front, self.desk.locked = 9, True
        with mock.patch.object(ventanas, "match_windows", return_value=[1]):
            ventanas.act("enfocar", "Discord")
        self.assertEqual(self.desk.front, 1)

    def test_the_pointer_goes_to_the_control_before_it_is_pressed(self):
        at_press = []
        backend = self.backend(lambda: at_press.append(self.desk.pointer))
        self.press(backend, (600, 300, 700, 340))
        self.assertEqual(at_press, [(650, 320)])
        self.assertGreater(len(self.desk.path), 10)
        self.assertEqual(self.desk.path, sorted(self.desk.path))

    def test_the_pointer_stays_inside_the_window_for_a_control_that_sticks_out(self):
        self.press(self.backend(), (0, 700, 1000, 3000))
        self.assertEqual(self.desk.pointer, (500, 750))

    def test_the_pointer_is_let_go_when_the_user_takes_the_mouse(self):
        self.desk.hand = (40, 700)
        pressed = []
        self.press(self.backend(lambda: pressed.append(1)), (600, 300, 700, 340))
        self.assertEqual((self.desk.pointer, pressed), ((40, 700), [1]))

    def test_the_pointer_does_not_move_during_a_game_nor_over_another_window(self):
        self.press(self.backend(background=True), (600, 300, 700, 340))
        backend = self.backend()
        self.desk.front, self.desk.input = 9, 5
        self.press(backend, (600, 300, 700, 340))
        self.assertEqual(self.desk.path, [])


    def mouse_backend(self, *controls, background=False, hit=None):
        """A backend that presses for real, over these controls. hit: what Windows says is under the pointer. A browser
        guesses the first time and is right a moment later; WhatsApp's frame answers for all it holds."""
        backend = self.backend(background=background)
        del backend._press_element
        backend.uia = type("Uia", (), {"__getattr__": lambda self, name: name})()
        backend._pattern = lambda el, pid, iface: el.pattern(pid[len("UIA_"):-len("PatternId")])
        backend.auto.ControlViewWalker.GetParentElement = lambda el: getattr(el, "inside", None)
        backend.auto.CompareElements = lambda a, b: a is b
        backend.auto.GetFocusedElement = lambda: None
        frame = Pressable("", "XAML", kind=50033)
        backend.auto.ElementFromPoint.side_effect = itertools.cycle([controls[-1] if hit else frame, hit or frame])
        backend._visible = lambda: controls
        return backend

    def press_control(self, backend, control):
        element = {"name": control.CurrentName, "ct": control.CurrentControlType, "el": control, "role": "celda"}
        return backend.act(element, {"accion": "pulsar", "control": control.CurrentName, "texto": None})

    def test_a_chat_that_only_answers_to_the_mouse_is_clicked(self):
        # WhatsApp's chats offered both actions, did nothing with either, and the press was given for good.
        chat = Pressable("Mamá", "Chrome", "DoDefaultAction", "Select")
        self.press_control(self.mouse_backend(chat), chat)
        self.assertEqual((self.desk.clicks, chat.used), ([(200, 130)], []))

    def test_a_file_of_a_manager_deaf_to_accessibility_is_double_clicked(self):
        folder = Pressable("Fotos", "AccessKit", "DoDefaultAction", "Select", kind=50007)
        self.press_control(self.mouse_backend(folder), folder)
        self.assertEqual((self.desk.clicks, folder.used), ([(200, 130)] * 2, []))

    def test_what_accessibility_presses_for_sure_is_not_clicked(self):
        for control in (Pressable("Enviar", "Chrome", "Invoke", "DoDefaultAction"),
                        Pressable("Todos", "Chrome", "Toggle", "DoDefaultAction"),
                        Pressable("Pantalla", "XAML", "DoDefaultAction", "Select")):
            self.press_control(self.mouse_backend(control), control)
            self.assertEqual((self.desk.clicks, control.used), ([], [control.actions[0]]))

    def test_the_row_is_clicked_and_not_the_list_that_listens_for_all_of_them(self):
        for kind in (50028, 50026):
            rows = Pressable("Lista de chats", "Chrome", "Invoke", box=(0, 0, 400, 800), kind=kind)
            chat = Pressable("Mamá", "Chrome", "Select", inside=rows)
            self.desk.clicks.clear()
            self.press_control(self.mouse_backend(rows, chat), chat)
            self.assertEqual((self.desk.clicks, rows.used), ([(200, 130)], []))

    def test_a_label_presses_the_card_that_holds_it(self):
        # Discord's servers read as text inside an unnamed card; the text may be a hidden one, nowhere to click.
        card = Pressable("", "Chrome", "Invoke", kind=50026)
        label = Pressable("Servidor", "Chrome", box=(100, 100, 101, 101), kind=50020, inside=card)
        self.press_control(self.mouse_backend(card, label), label)
        self.assertEqual((self.desk.clicks, card.used), ([], ["Invoke"]))

    def test_a_click_needs_the_window_in_front(self):
        chat = Pressable("Mamá", "Chrome", "Select")
        backend = self.mouse_backend(chat)
        self.desk.front, self.desk.input = 9, 5
        self.press_control(backend, chat)
        self.assertEqual((self.desk.front, self.desk.clicks), (1, [(200, 130)]))

    def write(self, backend, field, role="campo"):
        element = {"name": field.CurrentName, "ct": field.CurrentControlType, "el": field, "role": role}
        with mock.patch.object(uia, "_keys"):
            backend.act(element, {"accion": "escribir", "control": field.CurrentName, "texto": "hola"})
        return [c.args[0] for c in backend.type_text.call_args_list]

    def test_a_field_is_clicked_before_typing_when_accessibility_only_pretends_to_focus_it(self):
        # In WhatsApp SetFocus gave the keyboard to a window inside it that ignores it: the message was typed into thin
        # air and nothing was ever sent.
        field = Pressable("Escribe un mensaje", "Chrome", kind=50004)
        backend = self.mouse_backend(field)
        field.CurrentHasKeyboardFocus, field.SetFocus = True, mock.Mock()
        self.assertEqual(self.write(backend, field), ["hola"])
        self.assertEqual((self.desk.clicks, field.SetFocus.called), ([(200, 130)], False))

    def test_nothing_is_typed_when_the_click_did_not_reach_the_field(self):
        field = Pressable("Escribe un mensaje", "Chrome", kind=50004)
        backend = self.mouse_backend(field)
        field.CurrentHasKeyboardFocus = False
        with self.assertRaisesRegex(RuntimeError, "cursor"):
            self.write(backend, field)
        self.assertFalse(backend.type_text.called)

    def test_a_field_that_takes_the_cursor_a_moment_later_is_waited_for(self):
        # Discord's search got it after the only look, 50 ms past the click: "no he podido poner el cursor".
        field = Pressable("Buscador", "Chrome", kind=50003)
        backend, looks = self.mouse_backend(field), iter([False] * 6 + [True])
        field.__class__ = type("Slow", (Pressable,), {"CurrentHasKeyboardFocus": property(lambda self: next(looks))})
        self.assertEqual(self.write(backend, field), ["hola"])

    def test_a_document_is_not_clicked_to_write_in_it(self):
        # In a web page the middle of the document is as likely as not a link.
        page = Pressable("Documento", "Chrome", kind=50030)
        backend = self.mouse_backend(page)
        page.CurrentHasKeyboardFocus, page.SetFocus = True, mock.Mock()
        self.assertEqual(self.write(backend, page, pantalla.DOCUMENT), ["hola"])
        self.assertEqual((self.desk.clicks, page.SetFocus.called), ([], True))

    def test_during_a_game_the_mouse_is_left_alone(self):
        # Chromium's menu buttons announce a default action that does nothing: only Expand opens them.
        for control, used in ((Pressable("Mamá", "Chrome", "DoDefaultAction", "Select"), "Select"),
                              (Pressable("Menú", "Chrome", "DoDefaultAction", "Expand"), "Expand")):
            self.press_control(self.mouse_backend(control, background=True), control)
            self.assertEqual((self.desk.clicks, control.used), ([], [used]))

    def test_there_is_no_click_with_another_window_or_the_users_hand_in_the_way(self):
        for way in ({"below": 9}, {"hand": (40, 700)}):
            chat = Pressable("Mamá", "Chrome", "Select")
            with mock.patch.multiple(self.desk, path=[], pointer=(0, 0), **way):
                self.press_control(self.mouse_backend(chat), chat)
            self.assertEqual((self.desk.clicks, chat.used), ([], ["Select"]))

    def test_a_click_never_lands_on_another_control(self):
        chat = Pressable("Mamá", "Chrome", "Select")
        over = Pressable("Eliminar chat", "Chrome", "Invoke", box=(150, 120, 260, 150), kind=50011)
        within = Pressable("Eliminar", "Chrome", "Invoke", box=(180, 120, 260, 150), kind=50000, inside=chat)
        for other in (over, within):
            for hit in (None, other):
                with self.assertRaisesRegex(RuntimeError, other.CurrentName):
                    self.press_control(self.mouse_backend(chat, other, hit=hit), chat)
        self.assertEqual((self.desk.clicks, chat.used, over.used, within.used), ([], [], [], []))

    def test_a_list_that_moved_under_the_pointer_is_not_clicked(self):
        # A chat list sorts itself again with each message: the click meant for one chat would open another.
        for change in ({"CurrentName": "Paco"}, {"box": (100, 400, 300, 460)}, {"gone": True}):
            chat = Pressable("Mamá", "Chrome", "Select")
            backend = self.mouse_backend(chat)
            glide = raton.glide

            def moves(x, y):
                there = glide(x, y)
                if "box" in change:
                    chat.CurrentBoundingRectangle = mock.Mock(**dict(zip(("left", "top", "right", "bottom"), change["box"])))
                chat.CurrentName = change.get("CurrentName", chat.CurrentName)
                if "gone" in change:
                    backend._visible = lambda: []
                return there
            element = {"name": "Mamá", "ct": chat.CurrentControlType, "el": chat, "role": "celda"}
            with mock.patch.object(raton, "glide", moves), self.assertRaises(pantalla.Stale):
                backend.act(element, {"accion": "pulsar", "control": "Mamá", "texto": None})
        self.assertEqual(self.desk.clicks, [])

    def test_what_a_control_is_drawn_over_does_not_block_the_click(self):
        # Discord's search opens over the list of friends, and a page's suggestions over its results: "ahí encima está
        # «<un amigo>»", and nothing was written.
        behind = Pressable("Paco", "Chrome", "Select", box=(0, 0, 400, 800))
        option = Pressable("Paco Fontanero", "Chrome", "Select", kind=50007)
        self.press_control(self.mouse_backend(behind, option), option)
        self.press_control(self.mouse_backend(option, behind, hit=option), option)
        self.assertEqual(self.desk.clicks, [(200, 130), (200, 130)])

    def test_what_surrounds_or_makes_up_the_control_does_not_block_the_click(self):
        card = Pressable("Chats", "Chrome", box=(0, 0, 400, 800))
        chat = Pressable("Mamá", "Chrome", "Select", inside=card)
        photo = Pressable("Foto", "Chrome", "Invoke", box=(180, 120, 260, 150), kind=50000, inside=chat)
        self.press_control(self.mouse_backend(card, chat, photo), chat)
        self.assertEqual(self.desk.clicks, [(200, 130)])


class TreeTest(unittest.TestCase):
    class Node:
        """An element of the UI Automation tree, as the cached walk sees it."""

        def __init__(self, ident, name="", kids=(), kind=50000):
            self.ident, self.CachedName, self.kids, self.CachedControlType = ident, name, list(kids), kind
            self.CachedBoundingRectangle = mock.Mock(left=0, top=0, right=100, bottom=100)
            self.CachedIsOffscreen = self.CachedIsPassword = False
            self.CachedIsEnabled = True
            self.CurrentName, self.CachedFrameworkId = name, "XAML"

        def GetRuntimeId(self):
            return self.ident

        def BuildUpdatedCache(self, request):
            return self

        def GetCachedChildren(self):
            return mock.Mock(Length=len(self.kids), GetElement=lambda i: self.kids[i])

        def GetCachedPropertyValue(self, prop):
            return None

    def test_a_tree_that_contains_itself_is_read_once(self):
        # WhatsApp's WebView2 hangs again from its own frame: every control came twice, "Buscar" and "Buscar (2)".
        search, frame = self.Node((42, 1), "Buscar"), self.Node((42, 2), kind=50033)
        frame.kids = [search, frame]
        backend = object.__new__(uia.UIABackend)
        backend.uia, backend.auto = mock.MagicMock(), mock.Mock()
        backend.root = self.Node((42, 0), "WhatsApp", [frame, search, self.Node((42, 3), "Enviar")])
        title, elements = backend._read()
        self.assertEqual((title, [e["name"] for e in elements]), ("WhatsApp", ["Buscar", "Enviar"]))

    def test_controls_come_in_the_order_they_are_on_screen(self):
        chats = self.Node((42, 1), "Chats", [self.Node((42, 10 + i), "Chat %d" % i) for i in range(3)])
        backend = object.__new__(uia.UIABackend)
        backend.uia, backend.auto = mock.MagicMock(), mock.Mock()
        backend.root = self.Node((42, 0), "WhatsApp", [chats, self.Node((42, 2), "Enviar")])
        self.assertEqual([e["name"] for e in backend._read()[1]], ["Chats", "Chat 0", "Chat 1", "Chat 2", "Enviar"])

    def test_what_opens_on_top_of_a_full_window_is_seen(self):
        # It comes last in the tree: with 150 controls at most, part of Discord's search was left out.
        backend = object.__new__(uia.UIABackend)
        backend.uia, backend.auto = mock.MagicMock(), mock.Mock()
        backend.root = self.Node((42, 0), "Discord", [self.Node((42, 1 + i), "Mensaje %d" % i) for i in range(200)]
                                 + [self.Node((42, 900), "Buscador", kind=50003)])
        self.assertEqual(backend._read()[1][-1]["name"], "Buscador")


class PressParentTest(unittest.TestCase):
    """The card that would really be pressed passes the same checks as the label the model chose."""

    def press(self, parent_name):
        card = Pressable(parent_name, "XAML", "Invoke")
        backend = object.__new__(uia.UIABackend)
        backend.uia = type("Uia", (), {"__getattr__": lambda self, name: name})()
        backend._pattern = lambda el, pid, iface: el.pattern(pid[len("UIA_"):-len("PatternId")])
        backend.auto = mock.Mock()
        backend.auto.ControlViewWalker.GetParentElement = lambda el: el.inside
        backend._press_element(Pressable("Total: 45 €", "XAML", kind=50020, inside=card))
        return card.used

    def test_a_label_inside_a_pay_button_is_never_pressed(self):
        for name in ("Pagar ahora", "Finalizar compra", "Usar esta tarjeta"):
            with self.assertRaises(RuntimeError, msg=name):
                self.press(name)

    def test_a_harmless_card_is_still_pressed(self):
        self.assertEqual(self.press("Servidor de amigos"), ["Invoke"])


if __name__ == "__main__":
    unittest.main()
