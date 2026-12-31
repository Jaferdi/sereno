import os
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sereno.asistente import reglas  # noqa: E402
from sereno.asistente import herramientas  # noqa: E402
from sereno.windows import notificaciones  # noqa: E402

T0 = 1_800_000_000


def ft(unix):
    return int((unix + 11644473600) * 1e7)


def toast(*texts):
    body = "".join("<text>%s</text>" % t for t in texts)
    return ('<?xml version="1.0" encoding="utf-8"?><toast launch="x"><visual><binding template="ToastGeneric">%s'
            '<image src="a.png"/></binding></visual><actions><input id="r" type="text"/></actions></toast>' % body).encode()


class NotificationsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "wpndatabase.db")
        db = sqlite3.connect(self.path)
        db.execute("CREATE TABLE NotificationHandler (RecordId INTEGER, PrimaryId TEXT)")
        db.execute("CREATE TABLE Notification (HandlerId INTEGER, Type TEXT, Payload BLOB, ArrivalTime INTEGER)")
        db.executemany("INSERT INTO NotificationHandler VALUES (?, ?)", [
            (1, "5319275A.WhatsAppDesktop_cv1g1gvanyjgm!App"), (2, "TelegramDesktop.TelegramDesktop"),
            (3, "Windows.Defender.SecurityCenter"), (4, "Microsoft.PowerToysWin32"),
            (5, "Microsoft.ScreenSketch_8wekyb3d8bbwe!App"), (6, "Valve.Steam.Client")])
        db.executemany("INSERT INTO Notification VALUES (?, ?, ?, ?)", [
            (1, "toast", toast("Ana", "¿Jugamos luego? 😄", "✉️ 3 mensajes no leídos"), ft(T0 - 120)),
            (5, "toast", toast("Captura de pantalla copiada", "Guardado automáticamente"), ft(T0 - 60)),
            (6, "toast", toast("Oferta", "Rocket Pass rebajado"), ft(T0 - 200)),
            (2, "toast", toast("Grupo clase", "Luis: mañana hay examen"), ft(T0 - 30)),
            (1, "badge", b"<badge value='1'/>", ft(T0 - 10)),
            (3, "toast", toast("Análisis completado", "Sin amenazas"), ft(T0 - 5)),
            (4, "toast", toast("PowerToys", "Hay una versión nueva"), ft(T0 - 4))])
        db.commit()
        db.close()

    def tearDown(self):
        self.tmp.cleanup()

    def test_reads_messages_newest_first_without_system_noise(self):
        items = notificaciones.read(self.path)
        self.assertEqual([(n["app"], n["title"]) for n in items],
                         [("Telegram", "Grupo clase"), ("WhatsApp", "Ana"), ("Steam", "Oferta")])
        self.assertAlmostEqual(items[1]["at"], T0 - 120, places=3)
        self.assertEqual((items[1]["body"], items[1]["unread"]), ("¿Jugamos luego?", 3))

    def test_only_newer_ones_after_since(self):
        self.assertEqual([n["title"] for n in notificaciones.read(self.path, since=T0 - 60)], ["Grupo clase"])

    def test_spoken_summary(self):
        text = notificaciones.spoken_summary(notificaciones.read(self.path), now=T0)
        self.assertEqual(text, "Tienes 2 mensajes. Grupo clase por Telegram, ahora: Luis: mañana hay examen. "
                               "Ana por WhatsApp, hace 2 minutos: ¿Jugamos luego? Tienes 3 sin leer. "
                               "También hay un aviso de Steam.")
        self.assertEqual(notificaciones.spoken_summary([]), "No tienes mensajes.")

    def test_heads_up_says_who_but_not_what(self):
        items = notificaciones.read(self.path)
        self.assertEqual(notificaciones.heads_up(items[1:]), "Mensaje de Ana por WhatsApp.")
        self.assertNotIn("examen", notificaciones.heads_up(items))
        self.assertIsNone(notificaciones.heads_up([{"app": "Steam", "title": "Oferta", "body": "", "at": T0}]))

    def test_whatsapp_not_knowing_yet_is_not_someone_writing(self):
        # "Mensaje de You may have new messages por WhatsApp", 11 times out of 33.
        unknown = [{"app": "WhatsApp", "title": title, "body": "", "at": T0, "unread": 0}
                   for title in ("You may have new messages", "Es posible que tengas nuevos mensajes.")]
        self.assertIsNone(notificaciones.heads_up(unknown))
        ana = {"app": "WhatsApp", "title": "Ana", "body": "¿Jugamos?", "at": T0}
        self.assertEqual(notificaciones.heads_up(unknown + [ana]), "Mensaje de Ana por WhatsApp.")
        # Asked for, it is still told: there may be a message.
        self.assertEqual(notificaciones.spoken_summary(unknown[:1], now=T0),
                         "No tienes mensajes. También hay un aviso de WhatsApp.")

    def test_missing_database_is_empty(self):
        self.assertEqual(notificaciones.read(os.path.join(self.tmp.name, "no.db")), [])

    def test_voice_routes(self):
        self.assertEqual(reglas.interpret("¿tengo mensajes?", {}), {"do": "notifications"})
        self.assertEqual(reglas.interpret("léeme las notificaciones", {}), {"do": "notifications"})
        self.assertEqual(herramientas.to_intent("notificaciones", {}, {}), {"do": "notifications"})


class NoiseTest(unittest.TestCase):
    def test_windows_mail_is_not_system_noise(self):
        self.assertIsNone(notificaciones.NOISE_RE.search("microsoft.windowscommunicationsapps_8wekyb3d8bbwe!microsoft.windowslive.mail"))
        self.assertTrue(notificaciones.NOISE_RE.search("microsoft.windows.shellexperiencehost_cw5n1h2txyewy!app"))


if __name__ == "__main__":
    unittest.main()
