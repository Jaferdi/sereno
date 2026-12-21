import os
import smtplib
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import aislado  # noqa: E402,F401  (sets up Sereno with a temporary data folder and config)
from sereno import acciones, app  # noqa: E402
from sereno.acciones import buzon  # noqa: E402
from sereno.asistente import cerebro, herramientas  # noqa: E402
from sereno.servicios import correo  # noqa: E402
from sereno.servicios.correo import envio  # noqa: E402

MESSAGE = {"id": "<abc123@mail.gmail.com>", "from": "marta.vega@arbol-demo.com", "name": "Marta Vega",
           "subject": "Presupuesto del proyecto", "body": "¿Lo revisas?", "date": "2026-12-20T10:00:00Z",
           "labels": []}


class FakeSMTP:
    sent = []

    def __init__(self, host, port, timeout=None):
        self.host, self.port = host, port

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def login(self, user, password):
        self.user = user

    def send_message(self, msg):
        FakeSMTP.sent.append(msg)


class EnvioTest(unittest.TestCase):
    def setUp(self):
        FakeSMTP.sent = []

    def test_the_reply_is_threaded_to_the_original(self):
        envio.send_reply("yo@gmail.com", "clave", "marta@ejemplo.com", "Re: Presupuesto", "Mañana lo veo.",
                         in_reply_to="<abc123@mail.gmail.com>", smtp=FakeSMTP)
        msg = FakeSMTP.sent[0]
        self.assertEqual((msg["From"], msg["To"], msg["Subject"]), ("yo@gmail.com", "marta@ejemplo.com", "Re: Presupuesto"))
        self.assertEqual(msg["In-Reply-To"], "<abc123@mail.gmail.com>")
        self.assertEqual(msg["References"], "<abc123@mail.gmail.com>")
        self.assertIn("Mañana lo veo.", msg.get_content())
        self.assertTrue(msg["Message-ID"].startswith("<") and msg["Message-ID"].endswith(">"))

    def test_without_message_id_no_threading_headers(self):
        msg = envio.build("yo@gmail.com", "a@b.com", "Hola", "Texto")
        self.assertIsNone(msg["In-Reply-To"])
        self.assertIsNone(msg["References"])

    def test_errors_become_mail_errors(self):
        class AuthFail(FakeSMTP):
            def login(self, user, password):
                raise smtplib.SMTPAuthenticationError(535, b"bad credentials")

        def down(host, port, timeout=None):
            raise OSError("sin red")

        class Broken(FakeSMTP):
            def send_message(self, msg):
                raise smtplib.SMTPDataError(554, b"rechazado")

        for factory, kind in ((AuthFail, "auth"), (down, "red"), (Broken, "envio")):
            with self.assertRaises(correo.MailError) as ctx:
                envio.send_reply("yo@gmail.com", "x", "a@b.com", "Hola", "Texto", smtp=factory)
            self.assertEqual(ctx.exception.kind, kind)
        self.assertIn("envio", correo.ERRORS)


class ReplyActionTest(unittest.TestCase):
    def setUp(self):
        with app.MAIL.lock:
            self.items_before = list(app.MAIL.items)
            app.MAIL.items = [dict(MESSAGE)]
        patch = mock.patch.object(buzon, "mail_credentials", return_value=("yo@gmail.com", "clave"))
        patch.start()
        self.addCleanup(patch.stop)

    def tearDown(self):
        with app.MAIL.lock:
            app.MAIL.items = self.items_before

    def test_it_asks_first(self):
        self.assertTrue(acciones.needs_confirmation({"do": "reply_mail"}))
        intent = herramientas.to_intent("responder_correo", {"destinatario": "Marta", "texto": "Mañana lo veo."}, {})
        self.assertEqual((intent["do"], intent["destinatario"], intent["texto"]),
                         ("reply_mail", "Marta", "Mañana lo veo."))
        self.assertIn("Marta", intent["confirm"])

    def test_the_brain_parks_it_and_says_the_question(self):
        parked = []

        def park(intent):
            parked.append(intent)
            return "tok123"

        brain = cerebro.Brain("m", lambda i: "", park, lambda: "", lambda *_: None, ".")
        pending = {}
        out, failed = brain._run_tool("responder_correo",
                                      {"destinatario": "Marta", "texto": "Mañana lo veo."}, {}, pending)
        self.assertFalse(failed)
        self.assertEqual(parked[0]["do"], "reply_mail")
        self.assertEqual(pending["token"], "tok123")
        self.assertIn("Marta", out)

    def test_it_replies_to_the_contact_found_in_the_mailbox(self):
        sent = {}
        with mock.patch.object(buzon.envio, "send_reply", side_effect=lambda *a, **k: sent.update(args=a, kw=k)):
            reply = buzon.reply_mail({"destinatario": "Marta", "texto": "Mañana lo veo."})
        self.assertEqual(reply, "Correo enviado a Marta Vega.")
        user, password, to, subject, body = sent["args"]
        self.assertEqual((user, password, to, subject, body),
                         ("yo@gmail.com", "clave", "marta.vega@arbol-demo.com", "Re: Presupuesto del proyecto",
                          "Mañana lo veo."))
        self.assertEqual(sent["kw"]["in_reply_to"], "<abc123@mail.gmail.com>")

    def test_an_address_can_be_given_directly(self):
        sent = {}
        with mock.patch.object(buzon.envio, "send_reply", side_effect=lambda *a, **k: sent.update(args=a, kw=k)):
            reply = buzon.reply_mail({"destinatario": "otra@ejemplo.com", "texto": "Hola."})
        self.assertIn("otra@ejemplo.com", reply)
        self.assertEqual(sent["args"][2], "otra@ejemplo.com")
        self.assertIsNone(sent["kw"]["in_reply_to"])

    def test_an_unknown_name_does_not_send(self):
        with mock.patch.object(buzon.envio, "send_reply") as send:
            reply = buzon.reply_mail({"destinatario": "Nadie Concido", "texto": "Hola."})
        self.assertIn("No encuentro", reply)
        send.assert_not_called()

    def test_a_failed_send_is_explained(self):
        def fail(*a, **k):
            raise correo.MailError("envio", "554")
        with mock.patch.object(buzon.envio, "send_reply", side_effect=fail):
            reply = buzon.reply_mail({"destinatario": "Marta", "texto": "Hola."})
        self.assertIn("No he podido enviar", reply)
        self.assertIn(correo.ERRORS["envio"], reply)

    def test_without_credentials_it_says_so(self):
        with mock.patch.object(buzon, "mail_credentials", return_value=None):
            self.assertEqual(buzon.reply_mail({"destinatario": "Marta", "texto": "Hola."}), correo.NOT_CONFIGURED)

    def test_a_new_email_to_a_known_contact_asks_and_sends(self):
        self.assertTrue(acciones.needs_confirmation({"do": "send_mail"}))
        intent = herramientas.to_intent("enviar_correo", {"destinatario": "Marta", "asunto": "Presupuesto",
                                                          "texto": "Te lo mando mañana."}, {})
        self.assertEqual((intent["do"], intent["destinatario"], intent["asunto"], intent["texto"]),
                         ("send_mail", "Marta", "Presupuesto", "Te lo mando mañana."))
        self.assertIn("Marta", intent["confirm"])
        self.assertIn("Presupuesto", intent["confirm"])
        sent = {}
        with mock.patch.object(buzon.envio, "send_reply", side_effect=lambda *a, **k: sent.update(args=a, kw=k)):
            reply = buzon.send_mail(intent)
        self.assertEqual(reply, "Correo enviado a Marta Vega.")
        self.assertEqual(sent["args"][2:], ("marta.vega@arbol-demo.com", "Presupuesto", "Te lo mando mañana."))
        self.assertIsNone(sent["kw"].get("in_reply_to"))

    def test_a_new_email_to_an_address_or_without_subject(self):
        sent = {}
        with mock.patch.object(buzon.envio, "send_reply", side_effect=lambda *a, **k: sent.update(args=a, kw=k)):
            reply = buzon.send_mail({"destinatario": "otra@ejemplo.com", "asunto": "", "texto": "Hola."})
        self.assertIn("otra@ejemplo.com", reply)
        self.assertEqual(sent["args"][3], "Mensaje de Jarvis")
        with mock.patch.object(buzon.envio, "send_reply") as send:
            reply = buzon.send_mail({"destinatario": "Nadie Concido", "asunto": "x", "texto": "Hola."})
        self.assertIn("No encuentro la dirección", reply)
        send.assert_not_called()

    def test_the_brain_parks_a_new_email_too(self):
        parked = []
        brain = cerebro.Brain("m", lambda i: "", lambda i: parked.append(i) or "tok", lambda: "", lambda *_: None, ".")
        pending = {}
        out, failed = brain._run_tool("enviar_correo",
                                      {"destinatario": "Marta", "asunto": "Hola", "texto": "¿Qué tal?"}, {}, pending)
        self.assertFalse(failed)
        self.assertEqual((parked[0]["do"], pending["token"]), ("send_mail", "tok"))
        self.assertIn("Marta", out)


if __name__ == "__main__":
    unittest.main()
