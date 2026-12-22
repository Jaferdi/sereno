"""UI Automation (comtypes) on one top-level window: reads its controls as the table the agent sees, and acts on
them without moving the user's mouse."""
import ctypes
import time

from sereno.windows import pantalla


user32 = ctypes.windll.user32 if hasattr(ctypes, "windll") else None


class UIABackend:
    """Reads and acts on one top-level window through UI Automation (comtypes)."""

    def __init__(self, hwnd, type_text, background=False):
        """background: while gaming, never put the window in front; fields are filled through UI Automation."""
        import comtypes
        import comtypes.client
        try:
            comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
        except OSError:
            pass  # this thread already joined COM in another mode; UIA works from either
        comtypes.client.GetModule("UIAutomationCore.dll")
        from comtypes.gen import UIAutomationClient as uia
        self.uia, self.hwnd, self.type_text, self.background = uia, hwnd, type_text, background
        self.auto = comtypes.client.CreateObject(uia.CUIAutomation, interface=uia.IUIAutomation)
        self.root = self.auto.ElementFromHandle(hwnd)
        # Store apps behind other windows are suspended and show no controls until they are in front.
        if not background:
            self.front()

    def front(self):
        if user32.IsIconic(self.hwnd):
            user32.ShowWindow(self.hwnd, 9)
        user32.SetForegroundWindow(self.hwnd)
        time.sleep(0.15)
        return user32.GetForegroundWindow() == self.hwnd

    def read(self):
        import _ctypes
        for attempt in range(4):
            try:
                title, elements = self._read()
                if elements:
                    return title, elements
                # Electron apps (Discord) build their accessibility tree only once a client asks for it: the first
                # read of Discord came back empty and the next, 2 s later, had 125 controls.
                time.sleep(1.5)
            except _ctypes.COMError:
                # The window changed while it was being read (a page loading); a moment later it reads fine.
                time.sleep(0.5)
        try:
            return self.root.CurrentName, []
        except _ctypes.COMError:
            return "", []  # the window is gone

    def _read(self):
        elements = []
        for el in self._visible():
            role = pantalla.ROLES.get(el.CachedControlType)
            name = (el.CachedName or "").strip()
            if not role or not el.CachedIsEnabled or (not name and role not in pantalla.TYPABLE + (pantalla.DOCUMENT,)):
                continue
            item = {"role": role, "name": name,
                    "password": bool(el.CachedIsPassword) or bool(role in pantalla.TYPABLE and pantalla.SECRET.search(pantalla.norm(name))),
                    "ct": el.CachedControlType, "el": el}
            if role in pantalla.TYPABLE and not item["password"]:
                item["value"] = self._value(el)
            # Which menu entry is selected is how the model knows the page it is on; without it qwen3.5:9b kept
            # pressing «Bluetooth y dispositivos» while already there.
            state = self._state(el)
            if state:
                item["state"] = state
            elements.append(item)
            if len(elements) >= pantalla.MAX_ELEMENTS:
                break
        return self.root.CurrentName, elements

    def _visible(self):
        """Controls inside the window, in tree order. Walks the tree level by level and skips every branch that lies
        outside the window: WhatsApp keeps its whole chat history in the tree (16,932 elements), and asking for all
        descendants took 3.6 s per read against 0.14 s this way. Branches with no size are walked through, since
        WebView2 hosts report an empty rectangle around controls that are on screen."""
        u = self.uia
        req = self.auto.CreateCacheRequest()
        for prop in (u.UIA_NamePropertyId, u.UIA_ControlTypePropertyId, u.UIA_IsEnabledPropertyId,
                     u.UIA_IsPasswordPropertyId, u.UIA_SelectionItemIsSelectedPropertyId,
                     u.UIA_ToggleToggleStatePropertyId, u.UIA_BoundingRectanglePropertyId,
                     u.UIA_IsOffscreenPropertyId):
            req.AddProperty(prop)
        req.TreeScope = u.TreeScope_Element | u.TreeScope_Children
        req.TreeFilter = self.auto.ControlViewCondition
        root = self.root.BuildUpdatedCache(req)
        w = root.CachedBoundingRectangle
        stack = [root]
        while stack:
            kids = stack.pop().GetCachedChildren()
            for i in range(kids.Length - 1 if kids else -1, -1, -1):
                el = kids.GetElement(i)
                r = el.CachedBoundingRectangle
                empty = r.right <= r.left or r.bottom <= r.top
                if not empty and (el.CachedIsOffscreen or r.right <= w.left or r.left >= w.right
                                  or r.bottom <= w.top or r.top >= w.bottom):
                    continue
                stack.append(el.BuildUpdatedCache(req))
                if not empty:
                    yield el

    def _state(self, el):
        u = self.uia
        try:
            toggle = el.GetCachedPropertyValue(u.UIA_ToggleToggleStatePropertyId)
            if toggle in (0, 1) and el.CachedControlType != 50007:
                return "activado" if toggle else "desactivado"
            if el.GetCachedPropertyValue(u.UIA_SelectionItemIsSelectedPropertyId) is True:
                return "seleccionado"
        except Exception:
            pass
        return None

    def _pattern(self, el, pattern_id, iface):
        ptr = el.GetCurrentPattern(pattern_id)
        return ptr.QueryInterface(iface) if ptr else None

    def _value(self, el):
        try:
            pat = self._pattern(el, self.uia.UIA_ValuePatternId, self.uia.IUIAutomationValuePattern)
            return pat.CurrentValue if pat else ""
        except Exception:
            return ""

    def act(self, element, step):
        u = self.uia
        if step["accion"] == "tecla":
            if not self.front():
                raise RuntimeError("no he podido poner la ventana delante")
            _keys(*pantalla.KEYS[step["texto"]])
            self._settle()
            return
        if step["accion"] == "desplazar":
            self._scroll(pantalla.SCROLLS[step["texto"]])
            self._settle()
            return
        el = element["el"]
        try:
            if el.CurrentName.strip() != element["name"] or el.CurrentControlType != element["ct"]:
                raise pantalla.Stale()
        except pantalla.Stale:
            raise
        except Exception:
            raise pantalla.Stale()
        if step["accion"] == "escribir":
            if el.CurrentIsPassword or element.get("password"):
                raise pantalla.Stale()
            if element["role"] == pantalla.DOCUMENT:
                if not self.front():
                    raise RuntimeError("no he podido poner la ventana delante")
                self._focus(el)
                _keys(0x11, 0x23)
                self.type_text(step["texto"])
            elif not self.background and self.front():
                self._focus(el)
                _keys(0x11, 0x41)
                self.type_text(step["texto"])
            else:
                pat = self._pattern(el, u.UIA_ValuePatternId, u.IUIAutomationValuePattern)
                if not pat:
                    raise RuntimeError("no he podido poner la ventana delante para escribir")
                pat.SetValue(step["texto"])
        else:
            self._press_element(el)
        self._settle()

    def _focus(self, el):
        """SetFocus, then make sure the keyboard really is there before Ctrl+A and typing: in Electron and WebView it
        can fail silently, and the keys then went to whatever had focus (another field, a document)."""
        el.SetFocus()
        time.sleep(0.05)
        walker = self.auto.ControlViewWalker
        node = self.auto.GetFocusedElement()
        # The focus may land on an edit inside the control (a search combobox): accept el or anything inside it.
        for _ in range(4):
            if not node:
                break
            if self.auto.CompareElements(node, el):
                return
            node = walker.GetParentElement(node)
        raise RuntimeError("no he podido poner el cursor en ese campo")

    def _settle(self):
        """Waits until the window stops changing, up to ~4 s. Read while a page was loading, YouTube's results showed
        40 controls and no video, and the model gave up on a search that was about to appear."""
        import _ctypes
        last = None
        for _ in range(10):
            time.sleep(0.4)
            try:
                now = (self.root.CurrentName, len(self._read()[1]))
            except _ctypes.COMError:
                continue
            if now == last:
                return
            last = now

    def _scroll(self, amount):
        """Scrolls the biggest vertically scrollable area of the window, without touching the mouse."""
        u = self.uia
        cond = self.auto.CreatePropertyCondition(u.UIA_IsScrollPatternAvailablePropertyId, True)
        found = self.root.FindAll(u.TreeScope_Subtree, cond)
        best, area = None, 0
        for i in range(found.Length if found else 0):
            el = found.GetElement(i)
            pat = self._pattern(el, u.UIA_ScrollPatternId, u.IUIAutomationScrollPattern)
            r = el.CurrentBoundingRectangle
            size = (r.right - r.left) * (r.bottom - r.top)
            if pat and pat.CurrentVerticallyScrollable and size > area:
                best, area = pat, size
        if not best:
            raise RuntimeError("aquí no hay nada que desplazar")
        best.Scroll(2, amount)  # 2 = NoAmount horizontally

    def _press_element(self, el):
        # A label that cannot be pressed is often inside the card that can: Discord's servers read as text whose
        # unnamed parent has Invoke. Clicking the label on screen does the same.
        walker = self.auto.ControlViewWalker
        for depth in range(3):
            if depth:
                # Only the label was checked: the card we would really press must pass the same checks.
                try:
                    parent = (el.CurrentName or "").strip()
                except Exception:
                    parent = ""
                if parent and any(rx.search(pantalla.norm(parent))
                                  for rx in (pantalla.RISKY, pantalla.PAY, pantalla.CARD)):
                    raise RuntimeError("pulsarlo activaría «%s»; pídeme ese control por su nombre" % parent)
            if self._press_one(el):
                return
            el = walker.GetParentElement(el)
            if not el:
                break
        raise RuntimeError("ese control no se deja pulsar")

    def _press_one(self, el):
        u = self.uia
        # The default action goes before Select: a Settings menu entry only gets highlighted by Select, while its
        # default action ("doble clic") opens the page, as clicking it does.
        for pid, iface, call in ((u.UIA_InvokePatternId, u.IUIAutomationInvokePattern, "Invoke"),
                                 (u.UIA_TogglePatternId, u.IUIAutomationTogglePattern, "Toggle"),
                                 (u.UIA_LegacyIAccessiblePatternId, u.IUIAutomationLegacyIAccessiblePattern,
                                  "DoDefaultAction"),
                                 (u.UIA_SelectionItemPatternId, u.IUIAutomationSelectionItemPattern, "Select"),
                                 (u.UIA_ExpandCollapsePatternId, u.IUIAutomationExpandCollapsePattern, "Expand")):
            pat = self._pattern(el, pid, iface)
            if pat and (call != "DoDefaultAction" or pat.CurrentDefaultAction):
                getattr(pat, call)()
                return True
        return False


def _keys(*vks):
    for vk in vks:
        user32.keybd_event(vk, 0, 0, 0)
    for vk in reversed(vks):
        user32.keybd_event(vk, 0, 2, 0)
