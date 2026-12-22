"""Following job applications: each one's company, position, state and last news."""
import datetime
import json
import os

from sereno.servicios.correo import analisis, clasificacion, comun, empresas


# ---------------------------------------------------------------- application tracking

class Applications:
    """Job applications followed from the mail: [{empresa, puesto, estado, enviada, ultima}], estado = enviada |
    en_marcha | rechazada. Each message-id is applied once."""

    def __init__(self, path="data/candidaturas.json"):
        self.path, self.seen, self.items = path, set(), []
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            return
        data = data if isinstance(data, dict) else {}
        seen, items = data.get("seen"), data.get("items")
        if isinstance(seen, list):
            self.seen = {s for s in seen if isinstance(s, str)}
        if isinstance(items, list):
            self.items = [a for a in items if isinstance(a, dict) and isinstance(a.get("empresa"), str)
                          and a.get("estado") in ("enviada", "en_marcha", "rechazada")]

    def exists(self):
        return os.path.exists(self.path)

    def save(self):
        analisis._write(self.path, {"seen": sorted(self.seen), "items": self.items})

    def _find(self, empresa, puesto, strict):
        same = [a for a in self.items if empresas.same_company(a["empresa"], empresa)]
        if puesto:
            key = empresas.company_key(empresas.GENDER.sub("", puesto))
            for a in reversed(same):
                if a.get("puesto") and empresas.company_key(empresas.GENDER.sub("", a["puesto"])) == key:
                    return a
            blank = [a for a in same if not a.get("puesto")]
            if blank:
                return blank[-1]
            return None if strict or len(same) != 1 else same[0]
        open_ones = [a for a in same if a["estado"] != "rechazada"]
        return (open_ones or same or [None])[-1]

    def _touch(self, empresa, puesto, day, strict):
        found = self._find(empresa, puesto, strict)
        if found:
            found["ultima"] = max(found.get("ultima") or "", day)
            if puesto and not found.get("puesto"):
                found["puesto"] = puesto
        return found

    def apply(self, msg, kind, analysis=None):
        """Folds one message into the list; False when it was already applied."""
        mid = msg["id"]
        if mid in self.seen:
            return False
        # A rules guess (no model while gaming or with Ollama down) is not stored: the message is retried later.
        if kind in ("persona", "respuesta") and (analysis or {}).get("fuente") == "reglas":
            return False
        self.seen.add(mid)
        day = empresas._day(msg) or datetime.date.today().isoformat()
        if kind == "candidatura":
            empresa, puesto = empresas.application_info(msg)
            if empresa and not self._touch(empresa, puesto, day, True):
                self.items.append({"empresa": empresa, "puesto": puesto, "estado": "enviada", "enviada": day,
                                   "ultima": day})
        elif kind in ("persona", "respuesta") and analysis:
            empresa = empresas.company_of(msg, analysis)
            if empresa:
                found = self._touch(empresa, analysis.get("puesto"), day, False)
                state = {"rechazo": "rechazada", "avance": "en_marcha", "entrevista": "en_marcha"}.get(analysis["tipo"])
                if found and state:
                    found["estado"] = state
                elif state:
                    self.items.append({"empresa": empresa, "puesto": analysis.get("puesto"), "estado": state,
                                       "enviada": None, "ultima": day})
        return True

    def apply_all(self, msgs, analyses):
        """Oldest first, so a rejection lands after the confirmation it answers."""
        changed = False
        # Without a usable Date it goes last: first, an older dated message would undo what it says.
        for m in sorted(msgs, key=lambda m: (not m.get("date"), m.get("date", ""))):
            changed |= self.apply(m, m.get("kind") or clasificacion.classify(m), analyses.get(m["id"]))
        if changed or not self.exists():
            self.save()
        return changed

    def groups(self, now):
        out = {"en_marcha": [], "rechazada": [], "esperando": [], "sin_respuesta": []}
        for a in self.items:
            days = (now.date() - datetime.date.fromisoformat(a["ultima"])).days if a.get("ultima") else 0
            if a["estado"] == "enviada":
                out["sin_respuesta" if days >= comun.SILENT_DAYS else "esperando"].append((a, days))
            else:
                out[a["estado"]].append((a, days))
        return out

    def open_count(self, now):
        g = self.groups(now)
        return len(g["en_marcha"]) + len(g["esperando"])
