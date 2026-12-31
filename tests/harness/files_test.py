import os
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import sys, os, time
sys.path.insert(0, ROOT)
from sereno.windows import archivos as A
from sereno.asistente import nombres
from sereno.asistente import cerebro
opened = []
os.startfile = lambda p: opened.append(os.path.basename(p))
def bad(f, *a):
    try: f(*a); return "NO RECHAZADO"
    except ValueError as e: return "rechazado: " + str(e)
print("Escritorio real:", A.known_folder("escritorio"))
print(bad(A.resolve, "C:/Windows/System32"))
print(bad(A.resolve, "Escritorio/../../AppData"))
print(bad(A.create_file, "Escritorio/JarvisPrueba/virus.bat", "x"))
print(A.create_folder("Escritorio/JarvisPrueba/Sub"))
print(A.create_file("Escritorio/JarvisPrueba/lista compra", "leche\nhuevos"))
print(bad(A.create_file, "Escritorio/JarvisPrueba/lista compra", "x"))
print(A.list_folder("Escritorio/JarvisPrueba"))
print(A.move("Escritorio/JarvisPrueba/lista compra.txt", "Escritorio/JarvisPrueba/Sub"))
print(A.find("lista compra"))
print(A.open_path("Escritorio/JarvisPrueba"))
print(bad(A.recycle, "Escritorio"))
print(A.open_program("calculadora", nombres.find), "|", A.open_program("bloc de notas", nombres.find), opened)
print("--- Haiku de verdad")
def run(i):
    return A.run(i["op"], i, nombres.find) if i.get("do") == "files" else "ok"
def park(i): return "TOKEN" if i.get("op") == "papelera" else None
logs = []
b = cerebro.Brain("claude-haiku-5-5", run, park, lambda: "confirmado", logs.append, ROOT + r"\data\claude-cwd")
sit = cerebro.situation_line({"volume": 40}, None, [], "Altavoces")
for t in ["créame una carpeta en el escritorio que se llame JarvisPrueba Fotos viaje",
          "y dentro hazme una nota con tres ideas de cena",
          "qué hay en la carpeta JarvisPrueba del escritorio",
          "bórrame la carpeta JarvisPrueba del escritorio",
          "créame una carpeta en C dos puntos Windows"]:
    t0 = time.time(); r = b.ask(t, {}, sit)
    print("%.1fs | %s -> %s" % (time.time() - t0, t, r))
print("\n".join(l for l in logs if "fallo" in l or "acciones" in l))
