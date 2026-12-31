"""What is done on screen without asking a model: sending a message and going somewhere by its name."""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sereno.asistente import cerebro, herramientas  # noqa: E402
from sereno.windows import atajos, pantalla  # noqa: E402
from test_pantalla import FakeWindow, el, plan, planner  # noqa: E402


class MessageToolTest(unittest.TestCase):
    def test_who_and_what(self):
        self.assertEqual(herramientas.to_intent("mensaje", {"destinatario": "Paco", "texto": "Ya he salido",
                                                            "nombre": "Discord"}, {}),
                         {"do": "screen", "goal": "manda a Paco: Ya he salido", "name": "Discord"})

    def test_with_nothing_to_send_it_only_opens_the_chat(self):
        self.assertEqual(herramientas.to_intent("mensaje", {"destinatario": "Paco", "texto": None, "nombre": None}, {}),
                         {"do": "screen", "goal": "abre el chat de Paco", "name": "WhatsApp"})

    def test_a_message_for_nobody_is_not_sent(self):
        with self.assertRaises(ValueError):
            herramientas.to_intent("mensaje", {"destinatario": None, "texto": "Hola", "nombre": None}, {})

    def test_the_local_model_only_writes_to_who_was_named_and_when_told_to(self):
        # "dile a mi madre que ceno en casa" came back for the "Laura" of its own instructions, and going into a server
        # as the message "Entra al servidor".
        for order, to, claude in (("dile a mi madre que ceno en casa", "Laura", True),
                                  ("dile a mi madre que ceno en casa", "mi madre", False),
                                  ("pon en el grupo de pádel que no voy", "el grupo de padel", False),
                                  ("mándale un hola a Rubén", "", True),
                                  ("en Discord entra en el servidor de los juegos", "servidor de los juegos", True),
                                  ("busca el chat de Rubén", "Rubén", True),
                                  # Came back as "Te recojo a las ocho", which is the opposite.
                                  ("dile a mi madre que me recoja a las ocho", "mi madre", True)):
            with self.subTest(order=order, to=to):
                done = []
                brain = cerebro.Brain("m", lambda intent: done.append(intent["goal"]) or "", lambda intent: None,
                                      lambda: "", lambda line: None, ".", local_model="q")
                written = {"acciones": [{"herramienta": "mensaje", "destinatario": to, "texto": "Hola"}], "respuesta": ""}
                right = {"acciones": [{"herramienta": "mensaje", "destinatario": "Mamá", "texto": "Hola"}], "respuesta": ""}
                brain._call_local = lambda *a: {"structured_output": written}
                brain._call = mock.Mock(return_value={"structured_output": right})
                brain.ask(order, {}, "situación")
                self.assertEqual(done, ["manda a Mamá: Hola" if claude else "manda a %s: Hola" % to])


def nobody(system, schema, prompt):
    raise AssertionError("no hacía falta preguntar al modelo")


class Chats(FakeWindow):
    """WhatsApp as UI Automation shows it: each chat three times, and a field that says who the message is for, with the
    line break its editor leaves in an empty one."""

    def __init__(self, *names, seen=9, open=None, deaf=False, lost=False, wrong=None):
        super().__init__([])
        self.names, self.visible, self.open, self.deaf, self.lost, self.wrong = names, seen, open, deaf, lost, wrong
        self.search, self.text, self.sent, self.waits = "", "", [], []

    def read(self):
        found = [n for n in self.names if pantalla.norm(self.search) in pantalla.norm(n)]
        rows = [el("celda", "%s 12:3%d%s" % (n, i, more)) for i, n in enumerate(found if self.search else
                                                                             self.names[:self.visible])
                for more in (" ¿Quedamos?", " ¿Quedamos?", "")]
        chat = [el("botón", "Videollamada"), el("campo", "Escribir un mensaje para %s" % self.open,
                                                value=self.text or "\n")] if self.open else []
        bar = [el("botón", n) for n in ("Chats", "Llamadas", "Estados", "Canales", "Comunidades", "Menú", "Nuevo chat")]
        return "WhatsApp", bar + [
                            el("campo", "Buscar un chat o iniciar uno nuevo", value=self.search)] + rows + chat

    def act(self, element, step, more=False):
        before = callable(more) and more(self.read()[1])
        self.change(element, step, more)
        if callable(more):
            self.waits.append((step["accion"], bool(before), bool(more(self.read()[1]))))

    def change(self, element, step, more):
        super().act(element, step, more)
        if step["accion"] == "esperar":
            return
        if step["accion"] == "tecla":
            if not self.deaf:
                self.sent.append((self.open, self.text))
                self.text = ""
        elif element["role"] == "celda":
            self.open = self.wrong or element["name"].split(" 12:3")[0]
        elif element["name"].startswith("Buscar"):
            self.search = step["texto"]
        elif not self.lost:
            self.text = step["texto"]


class Discord(FakeWindow):
    """Discord on the web: the browser's own controls, each chat twice, and a search behind a button."""

    def __init__(self, *names, seen=9, loads=0):
        super().__init__([])
        self.names, self.visible, self.loads = names, seen, loads
        self.search, self.open, self.text, self.sent = None, None, "", []

    def read(self):
        bar = [el("pestaña", "Discord | Amigos", state="seleccionado"), el("botón", "Recargar")] + \
            [el("botón", "Extensión %d" % n) for n in range(30)] + \
            [el("campo", "Buscar con Startpage o escribir una dirección", value="discord.com/channels/@me")]
        if self.loads:
            return "Discord", bar
        page = [el("botón", "Busca o inicia una conversación"), el("enlace", "Amigos"), el("campo", "Buscar", value="")]
        for name in self.names[:self.visible]:
            page += [el("elemento", name), el("enlace", "%s (mensaje directo), En línea" % name)]
        if self.search is not None:
            page += [el("desplegable", "Quick Switcher", value=self.search)] + [
                el("elemento", "%s, usuario, %s_92" % (n, n.lower())) for n in self.names
                if self.search and pantalla.norm(self.search) in pantalla.norm(n)]
        if self.open:
            hint = "Enviar mensaje a @%s" % self.open
            page += [el("campo", hint, value=self.text or hint + "\n\ufeff\n")]
        return "Discord", bar + page

    def act(self, element, step, more=False):
        super().act(element, step, more)
        if step["accion"] == "esperar":
            while self.loads and not more(self.read()[1]):
                self.loads -= 1
        elif step["accion"] == "tecla":
            self.sent.append((self.open, self.text))
            self.text = ""
        elif element["name"].startswith("Busca o"):
            self.search = ""
        elif element["name"] == "Quick Switcher":
            self.search = step["texto"]
        elif step["accion"] == "pulsar":
            self.open, self.search = pantalla.norm(element["name"]).split(" (")[0].split(",")[0].title(), None
        else:
            self.text = step["texto"]


class MessageTest(unittest.TestCase):
    def run_goal(self, window, goal="manda a Paco: Ya he salido", decide=nobody):
        return pantalla.run(goal, decide, window, known=atajos.known(goal))["say"]

    def test_a_chat_in_sight_is_opened_and_written_to(self):
        window = Chats("Mamá", "Paco 💙", "Paco Fontanero")
        self.assertEqual(self.run_goal(window), "Enviado a Paco.")
        self.assertEqual(window.sent, [("Paco 💙", "Ya he salido")])
        self.assertEqual([d[0] for d in window.done], ["pulsar", "escribir", "tecla"])

    def test_the_chat_that_is_already_open_is_only_written_to(self):
        window = Chats("Mamá", "Paco", open="Paco")
        self.run_goal(window)
        self.assertEqual([d[0] for d in window.done], ["escribir", "tecla"])

    def test_one_further_down_is_searched_for(self):
        window = Chats("Mamá", "Trabajo", "Laura García", seen=2)
        self.assertEqual(self.run_goal(window, "manda a Laura: Hola"), "Enviado a Laura.")
        self.assertEqual((window.search, window.sent), ("Laura", [("Laura García", "Hola")]))

    def test_discord_names_its_chats_in_another_way(self):
        window = Discord("Paco", "Paco Fontanero", loads=3)
        self.assertEqual(self.run_goal(window), "Enviado a Paco.")
        self.assertEqual(window.sent, [("Paco", "Ya he salido")])
        self.assertEqual([d[0] for d in window.done], ["esperar", "pulsar", "escribir", "tecla"])

    def test_its_search_is_behind_a_button_and_is_not_the_address_bar(self):
        window = Discord("Mamá", "Paco", seen=1)
        self.assertEqual(self.run_goal(window), "Enviado a Paco.")
        self.assertEqual([d[:2] for d in window.done], [
            ("pulsar", "Busca o inicia una conversación"), ("escribir", "Quick Switcher"),
            ("pulsar", "Paco, usuario, paco_92"), ("escribir", "Enviar mensaje a @Paco"), ("tecla", None)])

    def test_a_group_by_what_it_is_called(self):
        window = Chats("Mamá", "Grupo pádel")
        self.run_goal(window, "manda a el grupo de pádel: Hoy no puedo")
        self.assertEqual(window.sent, [("Grupo pádel", "Hoy no puedo")])

    def test_opening_a_chat_writes_nothing(self):
        window = Chats("Mamá", "Paco")
        self.assertIn("Paco", self.run_goal(window, "abre el chat de Paco"))
        self.assertEqual((window.open, [d[0] for d in window.done]), ("Paco", ["pulsar"]))

    def test_who_is_not_clear_is_left_to_the_model(self):
        for names, goal in ((("Laura García", "Laura Trabajo"), "manda a Laura: Hola"),
                            (("Mamá", "Paco"), "manda a mi madre: Hola"), (("Mamá",), "manda a Paco: Hola")):
            with self.subTest(goal=goal):
                window, model = Chats(*names), planner(plan(frase="No sé a quién."))
                self.assertEqual(self.run_goal(window, goal, model), "No sé a quién.")
                self.assertEqual((window.sent, window.open), ([], None))

    def test_nothing_is_written_when_another_chat_opens(self):
        window = Chats("Mamá", "Paco", wrong="Mamá")
        self.assertEqual(self.run_goal(window, decide=planner(plan(frase="No es Paco."))), "No es Paco.")
        self.assertEqual((window.text, window.sent), ("", []))

    def test_a_message_that_stays_in_the_field_is_not_given_for_sent(self):
        window = Chats("Paco", deaf=True)
        self.assertEqual(self.run_goal(window, decide=planner(plan(frase="No se envía."))), "No se envía.")

    def test_a_message_that_could_not_be_written_is_not_given_for_sent(self):
        # The field was empty, as after sending it: "Enviado a Paco", with nothing written.
        for why in (RuntimeError("no he podido poner el cursor en ese campo"), pantalla.Stale()):
            with self.subTest(why=repr(why)):
                window, model = Chats("Paco", open="Paco"), planner(plan(frase="No se ha enviado."))
                window.fail = {"Escribir un mensaje para Paco": why}
                self.assertEqual(self.run_goal(window, decide=model), "No se ha enviado.")
                self.assertEqual(window.sent, [])

    def test_only_what_is_seen_in_the_field_is_sent(self):
        # With the user's hand on the mouse, WhatsApp's keyboard may be elsewhere: the Enter sent nothing, or a draft.
        for draft in ("", "Un borrador"):
            with self.subTest(draft=draft):
                window, model = Chats("Paco", open="Paco", lost=True), planner(plan(frase="No se ha escrito."))
                window.text = draft
                self.assertEqual(self.run_goal(window, decide=model), "No se ha escrito.")
                self.assertEqual(window.sent, [])

    def test_a_person_and_a_group_are_not_the_same_chat(self):
        for open in (None, "Grupo Paco"):
            with self.subTest(open=open):
                window = Chats("Grupo Paco", "Paco", open=open)
                self.assertEqual(self.run_goal(window), "Enviado a Paco.")
                self.assertEqual(window.sent, [("Paco", "Ya he salido")])
        for open in (None, "Marta"):
            with self.subTest(open=open):
                window, model = Chats("Marta", open=open), planner(plan(frase="No veo ese grupo."))
                self.assertEqual(self.run_goal(window, "manda a el grupo de Marta: Hola", model), "No veo ese grupo.")
                self.assertEqual((window.sent, window.text, window.open), ([], "", open))

    def test_two_chats_that_sound_the_same_are_left_to_the_model(self):
        for open in (None, "Paco 💙"):
            with self.subTest(open=open):
                window = Chats("Paco", "Paco 💙", "Paco Fontanero", open=open)
                self.assertEqual(self.run_goal(window, decide=planner(plan(frase="¿Qué Paco?"))), "¿Qué Paco?")
                self.assertEqual((window.sent, window.text, window.open), ([], "", open))
        # Discord's search tells them apart by their user name.
        rows = [el("elemento", name) for name in ("Paco", "Paco, usuario, paco_92", "Paco, usuario, paquito")]
        self.assertIsNone(atajos.Chat("Paco")._row(rows))
        self.assertIs(atajos.Chat("Paco")._row(rows[:2]), rows[1])

    def test_each_step_waits_only_for_what_comes_next(self):
        window = Chats("Mamá", "Laura", seen=1)
        self.run_goal(window, "manda a Laura: Hola")
        self.assertEqual(window.waits, [(step, False, True) for step in ("escribir", "pulsar", "escribir", "tecla")])
        # With only part of the name, there may be more results on the way.
        window = Chats("Mamá", "Laura García", seen=1)
        self.run_goal(window, "manda a Laura: Hola")
        self.assertEqual(window.waits[0], ("escribir", False, False))

    def test_an_app_that_is_still_loading_is_waited_for(self):
        window = Chats("Paco")
        ready, loading = window.read, [("WhatsApp", [el("texto", "Cargando tus chats")])] * 2
        window.read = lambda: loading.pop() if loading else ready()
        self.assertEqual(self.run_goal(window), "Enviado a Paco.")


class GoTest(unittest.TestCase):
    def run_goal(self, window, goal, decide=nobody):
        return pantalla.run(goal, decide, window, known=atajos.known(goal))["say"]

    def pages(self, **pages):
        """A window whose pages are lists of names; pressing one with a page of its own goes to it."""
        def go(step, element, window):
            if element and element["name"] in pages:
                window.elements = side + [el("botón", n) for n in pages[element["name"]]] + [el("texto", element["name"])]
        side = [el("elemento", n) for n in ("Sistema", "Bluetooth y dispositivos", "Red e Internet")]
        return FakeWindow(side, go)

    def test_one_place_after_another(self):
        window = self.pages(Sistema=["Pantalla", "Sonido"], Sonido=["Volumen"])
        self.assertEqual(self.run_goal(window, "ve a Sistema y después entra en Sonido"), "Listo.")
        self.assertEqual([d[1] for d in window.done], ["Sistema", "Sonido"])

    def test_a_step_that_fails_is_not_given_for_done(self):
        page = [el("botón", "Bluetooth"), el("campo", "Dirección y búsqueda")]
        for goal, what in (("ve a Bluetooth", "Bluetooth"), ("vuelve atrás", None)):
            with self.subTest(goal):
                window = FakeWindow(page, fail={what: RuntimeError("ahí encima está «Aviso»")})
                self.assertEqual(self.run_goal(window, goal, planner(plan(frase="No he podido."))), "No he podido.")

    def test_the_next_place_is_waited_for_only_if_it_was_not_there(self):
        window, waits = self.pages(Sistema=["Pantalla"], Pantalla=["Brillo"]), []
        act = window.act

        def look(element, step, more=False):
            act(element, step, more)
            waits.append(more and more(window.elements))
        window.act = look
        self.run_goal(window, "ve a Sistema y después a Pantalla")
        self.assertEqual([bool(w) for w in waits], [True, True])
        waits.clear()
        self.run_goal(window, "ve a Bluetooth y después a Sistema", planner(plan(frase="")))
        self.assertEqual(waits, [False])

    def test_a_name_with_an_and_in_it_is_one_place(self):
        window = self.pages(**{"Bluetooth y dispositivos": ["Añadir"]})
        self.run_goal(window, "ve a Bluetooth y dispositivos")
        self.assertEqual([d[1] for d in window.done], ["Bluetooth y dispositivos"])

    def test_part_of_the_name_is_enough_when_there_is_only_one(self):
        window = self.pages(**{"Bluetooth y dispositivos": ["Añadir"]})
        self.run_goal(window, "ve a Bluetooth")
        self.assertEqual([d[1] for d in window.done], ["Bluetooth y dispositivos"])

    def test_the_kind_of_control_is_not_part_of_its_name(self):
        for goal in ("dale al botón de Aceptar", "pulsa aceptar", "dale a aceptar", "Aceptar", "haz clic en Aceptar"):
            window = FakeWindow([el("botón", "Aceptar"), el("botón", "Cancelar"), el("texto", "Aceptar las condiciones")],
                                lambda step, element, win: win.elements.pop())
            with self.subTest(goal=goal):
                self.assertEqual(self.run_goal(window, goal), "Listo.")
                self.assertEqual(window.done, [("pulsar", "Aceptar", None)])

    def test_what_is_not_there_by_its_name_is_left_to_the_model(self):
        for goal in ("activa el aleatorio", "ve a la red", "dale a abrir", "ve a Pantalla", "mira cuánto cuesta"):
            window = FakeWindow([el("botón", "Activar aleatorio"), el("elemento", "Red doméstica"),
                                 el("elemento", "Red Wi-Fi"), el("botón", "Abrir"), el("enlace", "Abrir"),
                                 el("texto", "La pantalla muestra 0")])
            with self.subTest(goal=goal):
                self.assertEqual(self.run_goal(window, goal, planner(plan(frase="Lo mira él."))), "Lo mira él.")
                self.assertEqual(window.done, [])

    def test_what_comes_after_the_place_is_for_the_model(self):
        window = self.pages(Sistema=["Pantalla", "Sonido"])
        model = planner(plan(frase="Está al 30."))
        self.assertEqual(self.run_goal(window, "ve a Sistema y dime el volumen", model), "Está al 30.")
        self.assertIn("pulsar elemento «Sistema»", model.seen[0][1])

    def test_a_press_with_no_effect_is_told_to_the_model(self):
        window, model = self.pages(), planner(plan(frase="No responde."))
        self.assertEqual(self.run_goal(window, "ve a Sistema", model), "No responde.")
        self.assertIn("la ventana no cambió", model.seen[0][1])

    def test_where_it_already_is_nothing_is_pressed(self):
        window = FakeWindow([el("elemento", "Sistema", state="seleccionado"), el("botón", "Pantalla")],
                            lambda step, element, win: win.elements.pop())
        self.assertEqual(self.run_goal(window, "ve a Sistema y después a Pantalla"), "Listo.")
        self.assertEqual([d[1] for d in window.done], ["Pantalla"])

    def test_browser_keys(self):
        for goal, key in (("nueva pestaña", "nueva pestaña"), ("abre una pestaña nueva", "nueva pestaña"),
                          ("volver a la página anterior", "atrás"), ("ve atrás", "atrás"),
                          ("recargar la página", "recargar")):
            page = [el("campo", "Dirección y búsqueda", value="x.com"), el("documento", "X")]
            window = FakeWindow(page, lambda step, element, win: win.elements.append(el("enlace", "Otra")))
            with self.subTest(goal=goal):
                self.assertEqual(self.run_goal(window, goal), "Listo.")
                self.assertEqual(window.done, [("tecla", None, key)])
        # The same page again looks the same; with nowhere to go back to, it did nothing.
        self.assertEqual(self.run_goal(FakeWindow(page), "recargar"), "Listo.")
        self.assertEqual(self.run_goal(FakeWindow(page), "atrás", planner(plan(frase="No hay más atrás."))),
                         "No hay más atrás.")

    def test_a_press_that_cannot_be_undone_still_asks(self):
        window = FakeWindow([el("botón", "Borrar")])
        self.assertIn("¿Lo hago?", self.run_goal(window, "dale a borrar"))
        self.assertEqual(window.done, [])


if __name__ == "__main__":
    unittest.main()
