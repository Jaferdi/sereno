"""Searching, opening a site (or its installed app) and the user's files."""
import os
import subprocess
import threading
from urllib.parse import quote_plus

from sereno import app, traza
from sereno.acciones import action, en_pantalla
from sereno.asistente import reglas
from sereno.windows import archivos, ventanas


WEBS = {}  # {name: address} of the sites the user visits; the name learner (voz/puente.py) fills it


@action("search")
def search(intent):
    base = ("https://www.youtube.com/results?search_query=" if intent["where"] == "youtube"
            else "https://www.google.com/search?q=")
    os.startfile(base + quote_plus(intent["query"]))


def _to_trash(intent):
    return intent.get("op") == "papelera"


@action("files", confirm=_to_trash)
def files(intent):
    try:
        return archivos.run(intent["op"], intent, reglas.best_match)
    except ValueError:
        site = ventanas.SITES.get(ventanas.norm(intent.get("nombre")))
        if intent["op"] != "abrir_programa" or not site:
            raise
        os.startfile(site)
        return "No tienes %s instalado; te abro la web." % intent["nombre"]


@action("web")
def open_web(intent):
    try:
        programs = archivos.start_menu_programs()
        programa = next(filter(None, (archivos.app_named(n, programs)
                                      for n in [intent["site"]] + ventanas.site_names(intent["site"]))), None)
    except (OSError, ValueError, subprocess.SubprocessError):
        programa = None
    if programa:
        return archivos.open_program(programa, reglas.best_match)
    os.startfile(ventanas.web_url(intent["site"], WEBS))
    threading.Thread(target=en_pantalla.watch_opened, args=(intent["site"], app.VOICE.announce),
                     kwargs={"order": traza.TRACE.current()}, daemon=True).start()
    return intent.get("say") or "Abriendo %s." % intent["site"]
