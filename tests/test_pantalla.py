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


def el(role, name, **kw):
    return dict({"role": role, "name": name}, **kw)


class FakeWindow:
    """A window whose controls change as steps run: on_act(step, element, window) may edit self.elements."""

    def __init__(self, elements, on_act=None, fail=None):
        self.elements, self.on_act, self.fail, self.done = elements, on_act, fail or {}, []

    def read(self):
        return "Ventana", [dict(e) for e in self.elements]

    def act(self, element, step):
        name = element and element["name"]
        if name in self.fail:
            raise self.fail[name]
        self.done.append((step["accion"], name, step.get("texto")))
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

    def test_controls_are_offered_by_name_and_repeated_names_get_numbered(self):
        win = FakeWindow([el("botón", "Cerrar"), el("botón", "Cerrar"), el("campo", "", value="hola")])
        decide = planner(plan(frase="Nada que hacer."))
        pantalla.run("nada", decide, win)
        schema, prompt = decide.seen[0]
        names = schema["properties"]["pasos"]["items"]["properties"]["control"]["anyOf"][0]["enum"]
        self.assertEqual(names, ["Cerrar", "Cerrar (2)", "campo sin nombre"])
        self.assertIn("campo «campo sin nombre» = «hola»", prompt)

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
                mock.patch.object(archivos, "start_menu_programs", return_value={}), \
                mock.patch.object(uia, "UIABackend"), mock.patch.object(time, "sleep"), \
                mock.patch.object(pantalla, "run", return_value={"say": "Hecho."}):
            self.assertEqual(acciones.run({"do": "screen", "goal": "x", "name": "WhatsApp"})["reply"], "Hecho.")

    def test_an_app_running_in_the_tray_is_opened_to_get_its_window(self):
        # WhatsApp closed with the X keeps running in the tray, with no window: "no veo ninguna ventana de WhatsApp".
        found, opened = iter([None, 42]), []
        with mock.patch.object(objetivo, "find_window", side_effect=lambda name: next(found)), \
                mock.patch.object(archivos, "start_menu_programs", return_value={"WhatsApp": "W!App"}), \
                mock.patch.object(os, "startfile", side_effect=opened.append), \
                mock.patch.object(uia, "UIABackend"), mock.patch.object(time, "sleep"), \
                mock.patch.object(pantalla, "run", return_value={"say": "Hecho."}):
            self.assertEqual(acciones.run({"do": "screen", "goal": "x", "name": "Wasp"})["reply"], "Hecho.")
        self.assertEqual(opened, ["shell:AppsFolder\\W!App"])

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
                mock.patch.object(archivos, "start_menu_programs", return_value={}), \
                mock.patch.object(time, "sleep"):
            self.assertEqual(acciones.run({"do": "screen", "goal": "x", "name": "Spotify"})["reply"],
                             "No veo ninguna ventana de Spotify abierta.")
            self.assertEqual(acciones.run({"do": "screen", "goal": "x", "name": None})["reply"],
                             "Dime en qué programa lo hago.")


class PressParentTest(unittest.TestCase):
    """The card that would really be pressed passes the same checks as the label the model chose."""

    def press(self, parent_name):
        class El:
            def __init__(self, name):
                self.CurrentName = name

        card, pressed = El(parent_name), []
        walker = type("Walker", (), {"GetParentElement": lambda self, el: card})()
        backend = object.__new__(uia.UIABackend)
        backend.auto = type("Auto", (), {"ControlViewWalker": walker})()
        backend._press_one = lambda el: el is card and not pressed.append(el.CurrentName)
        backend._press_element(El("Total: 45 €"))
        return pressed

    def test_a_label_inside_a_pay_button_is_never_pressed(self):
        for name in ("Pagar ahora", "Finalizar compra", "Usar esta tarjeta"):
            with self.assertRaises(RuntimeError, msg=name):
                self.press(name)

    def test_a_harmless_card_is_still_pressed(self):
        self.assertEqual(self.press("Servidor de amigos"), ["Servidor de amigos"])


if __name__ == "__main__":
    unittest.main()
