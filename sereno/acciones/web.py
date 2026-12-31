"""Searching, opening a site (or its installed app) and the user's files."""
import os
import subprocess
import threading
from urllib.parse import quote_plus

from sereno import acciones, app, traza
from sereno.acciones import action, en_pantalla
from sereno.asistente import nombres
from sereno.servicios import juegos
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
    name = intent.get("nombre")
    site = ventanas.SITES.get(ventanas.norm(name)) if intent["op"] == "abrir_programa" else None
    # "YouTube" is the site even with YouTube Music installed.
    if site and not nombres.find(name, archivos.programs(), least=nombres.SAME_NAME):
        ventanas.open_site(site)
        return "No tienes %s instalado; te abro la web." % name
    try:
        return archivos.run(intent["op"], intent, nombres.find)
    except ValueError:
        game = nombres.find(name, juegos.steam_games(), key=lambda g: g["name"]) \
            if intent["op"] == "abrir_programa" else None
        if not game:
            raise
        return acciones.run({"do": "game", "appid": game["appid"], "say": "Lanzando %s." % game["name"]})["reply"]


@action("web")
def open_web(intent):
    try:
        programs = archivos.programs()
        programa = next(filter(None, (archivos.app_named(n, programs)
                                      for n in [intent["site"]] + ventanas.site_names(intent["site"]))), None)
    except (OSError, ValueError, subprocess.SubprocessError):
        programa = None
    if programa:
        return archivos.open_program(programa, nombres.find)
    ventanas.open_site(ventanas.web_url(intent["site"], WEBS))
    threading.Thread(target=en_pantalla.watch_opened, args=(intent["site"], app.VOICE.announce),
                     kwargs={"order": traza.TRACE.current()}, daemon=True).start()
    return intent.get("say") or "Abriendo %s." % intent["site"]
