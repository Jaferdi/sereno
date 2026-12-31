"""The local model's answer: each action as a call, volumen_general(nivel=30), and what it says as plain text.

It used to be JSON held to a schema, like Claude's, and the same order took 0.85 s instead of 0.35 s: LM Studio needs
0.14 s to get a schema ready on every request, and the JSON is four times as long. Nothing holds the model to the schema
now, so what it writes is checked against it here, and what does not fit is an error (Claude takes the order).
"""
import json
import re

from sereno.asistente import reglas


TEXT = r'"(?:[^"\\]|\\.)*"'
# A call, or a tool's name alone on its line ("estado_pc").
CALL = re.compile(r'\b([a-z_]+)\(((?:%s|[^")])*)\)[\s,;]*|^[ \t]*([a-z_]+)[ \t]*$' % TEXT, re.S | re.M)
# A call cut short or to a tool that is not there, or JSON: read aloud it would be gibberish.
LEFTOVER = re.compile(r"^\s*[a-z_]+\(|[a-z]_[a-z_]+\(|\{", re.M)


def write(actions):
    """The actions as the model has to write them, for its examples."""
    return "\n".join("%s(%s)" % (a["herramienta"], ", ".join(
        "%s=%s" % (field, json.dumps(value, ensure_ascii=False)) for field, value in a.items()
        if field != "herramienta" and value is not None)) for a in actions)


def read(text, schema):
    """{"acciones", "respuesta"} from what the model wrote; schema: herramientas.build_schema_local(ctx)."""
    tools = {v["properties"]["herramienta"]["enum"][0]: v["properties"]
             for v in schema["properties"]["acciones"]["items"]["anyOf"]}
    actions = []

    def take(call):
        name = call[1] or call[3]
        if name not in tools:
            return call[0]
        actions.append(dict({"herramienta": name}, **_fields(call[2] or "", tools[name])))
        return " "
    rest = CALL.sub(take, text)
    if LEFTOVER.search(rest):
        raise ValueError("no entiendo «%s»" % rest.strip()[:80])
    return {"acciones": actions, "respuesta": " ".join(rest.split())}


def _fields(text, specs):
    """It leaves out quotes, commas and even the names of the fields, which then come in the tool's own order."""
    order = [f for f in specs if f != "herramienta"]
    if not order:
        return {}
    known, found = "|".join(order), {}
    parts = re.finditer(r'\s*(?:(%s)\s*=\s*)?(%s|[^,"]+?)\s*(?:,|$|(?=(?:%s)\s*=))' % (known, TEXT, known), text, re.S)
    for position, part in enumerate(parts):
        field = part[1] or (order[position] if position < len(order) else None)
        if field and field not in found:
            found[field] = _value(part[2], specs[field]["anyOf"][0])
    return found


def _value(text, spec):
    if text.startswith('"'):
        text = json.loads(text, strict=False)
    if text.lower() in ("", "null", "none"):
        return None
    if spec["type"] == "integer":
        return int(text)
    if spec["type"] == "boolean":
        if text.lower() not in ("true", "false"):
            raise ValueError("«%s» no es true ni false" % text)
        return text.lower() == "true"
    if "enum" not in spec:
        return text
    said = reglas.norm(text)
    fits = [e for e in spec["enum"] if reglas.norm(e) == said] or [e for e in spec["enum"] if said in reglas.norm(e)]
    if len(fits) != 1:
        raise ValueError("«%s» no es ninguno de los que hay" % text)
    return fits[0]
