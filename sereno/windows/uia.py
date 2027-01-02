"""UI Automation (comtypes) on one top-level window: reads its controls as the table the agent sees, and acts on
them, taking the pointer to each one so the user sees where."""
import ctypes
import re
import time
from ctypes import wintypes

from sereno.windows import pantalla, raton, ventanas, win32


user32 = ctypes.windll.user32 if hasattr(ctypes, "windll") else None

# UI Automation pattern behind each way of pressing. The default action goes before Select: a Settings menu entry only
# gets highlighted by Select, while its default action ("doble clic") opens the page, as clicking it does.
PRESSES = {"Invoke": "Invoke", "Toggle": "Toggle", "DoDefaultAction": "LegacyIAccessible", "Select": "SelectionItem",
           "Expand": "ExpandCollapse"}
# Toolkits where only the first two press for sure, and the rest is clicked with the mouse. WhatsApp's chats listen to
# the mouse button and not to the click Chromium makes up for them, its menu buttons announce a default action that does
# nothing, and so do the files of rustyfiles (AccessKit). Given for pressed, the model went round in circles.
BY_MOUSE = ("Chrome", "AccessKit")
# Seconds standing still that mean a window is done with a step: a native one, one with web content (WhatsApp's search
# stops for 0.3 s before its last results), one that shows no effect, and a page still loading, which only stops because
# its server is slow.
CALM, CALM_WEB, NO_EFFECT, LOADING = 0.2, 0.35, 0.8, 1.2


class UIABackend:
    """Reads and acts on one top-level window through UI Automation (comtypes), and on those its steps open."""
    web = False  # the window has web content, as of the last read

    @property
    def console(self):
        return ventanas.is_console(self.hwnd)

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
        self.uia, self.type_text, self.background = uia, type_text, background
        self.auto = comtypes.client.CreateObject(uia.CUIAutomation, interface=uia.IUIAutomation)
        self._attach(hwnd)

    def _attach(self, hwnd):
        self.hwnd, self.root, self.trail = hwnd, self.auto.ElementFromHandle(hwnd), []
        # Store apps behind other windows are suspended and show no controls until they are in front.
        if not self.background:
            self.front()
        self.before, self.touched = user32.GetForegroundWindow(), win32.last_input()

    def front(self):
        if user32.GetForegroundWindow() == self.hwnd:
            return True
        ventanas.bring_front(self.hwnd)
        time.sleep(0.15)
        return user32.GetForegroundWindow() == self.hwnd

    def _follow(self):
        """Moves the run to the window our last step opened: a folder in the user's own file manager, a link in the
        browser, a dialog. True when it moved."""
        now = user32.GetForegroundWindow()
        if not now or now == self.hwnd or not self._opened(now):
            return False
        root = self.auto.ElementFromHandle(now)
        self.trail.append(self.hwnd)
        self.hwnd, self.root = now, root
        return True

    def _opened(self, now):
        if user32.GetWindow(now, 4) == self.hwnd:  # 4 = GW_OWNER: a dialog of our window
            return True
        if not user32.IsWindowVisible(self.hwnd) or user32.IsIconic(self.hwnd):
            # Ours is gone, so what is in front is whatever was behind it: only a window we came from is ours too.
            return now in self.trail
        # Any key, click or mouse move since the step means the user may be the one who changed windows.
        return (now != self.before and win32.last_input() == self.touched
                and any(w[0] == now for w in ventanas.list_windows()))

    def read(self):
        import _ctypes
        for attempt in range(4):
            try:
                self._follow()
                title, elements = self._read()
                if elements:
                    self.seen = title, len(elements)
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
        elements, self.web = [], False
        for el in self._visible():
            self.web = self.web or el.CachedFrameworkId == "Chrome"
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
        WebView2 hosts report an empty rectangle around controls that are on screen. An element already seen is
        skipped: WhatsApp's page hangs again from its own frame, and every control came twice."""
        u = self.uia
        req = self.auto.CreateCacheRequest()
        for prop in (u.UIA_NamePropertyId, u.UIA_ControlTypePropertyId, u.UIA_IsEnabledPropertyId,
                     u.UIA_IsPasswordPropertyId, u.UIA_SelectionItemIsSelectedPropertyId,
                     u.UIA_ToggleToggleStatePropertyId, u.UIA_BoundingRectanglePropertyId,
                     u.UIA_IsOffscreenPropertyId, u.UIA_FrameworkIdPropertyId):
            req.AddProperty(prop)
        req.TreeScope = u.TreeScope_Element | u.TreeScope_Children
        req.TreeFilter = self.auto.ControlViewCondition
        root = self.root.BuildUpdatedCache(req)
        w = root.CachedBoundingRectangle
        stack, seen = [root], set()
        while stack:
            node = stack.pop()
            if node is not root and not _empty(node.CachedBoundingRectangle):
                yield node
            kids = node.GetCachedChildren()
            # Last child first, so the first one is popped next: yielded here instead, lists came out bottom to top and
            # "el primer chat" was the last one.
            for i in range(kids.Length - 1 if kids else -1, -1, -1):
                el = kids.GetElement(i)
                r = el.CachedBoundingRectangle
                if not _empty(r) and (el.CachedIsOffscreen or r.right <= w.left or r.left >= w.right
                                  or r.bottom <= w.top or r.top >= w.bottom):
                    continue
                ident = el.GetRuntimeId()
                if ident in seen:
                    continue
                seen.add(ident)
                stack.append(el.BuildUpdatedCache(req))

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

    def act(self, element, step, more=False):
        """Runs the step and returns the title of the window it opened, or None when it stayed in this one.
        more: another step chosen on this same look at the window comes next, or a function that says whether the
        controls it is given already have what comes next."""
        if self._follow():
            raise pantalla.Stale()  # it took so long to open that this step was chosen looking at the previous window
        self.before = user32.GetForegroundWindow()
        ready = more if callable(more) else None
        # After waiting for a change, the change has already been seen.
        sight = None if step["accion"] == "esperar" else self._look()
        self._do(element, step, ready)
        self.touched = win32.last_input()
        return self._settle(sight, step["accion"] if more is True else None, ready)

    def _do(self, element, step, ready):
        u = self.uia
        if step["accion"] == "tecla":
            if not self.front():
                raise RuntimeError("no he podido poner la ventana delante")
            _keys(*pantalla.KEYS[step["texto"]])
            return
        if step["accion"] == "desplazar":
            self._scroll(pantalla.SCROLLS[step["texto"]])
            return
        if step["accion"] == "esperar":
            self._wait(ready)
            return
        el = element["el"]
        try:
            # Checked with the pointer already there: a chat list sorts itself again with each message.
            spot = self._point(el)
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
                self._focus(el, spot)
                _keys(0x11, 0x41)
                self.type_text(step["texto"])
            else:
                pat = self._pattern(el, u.UIA_ValuePatternId, u.IUIAutomationValuePattern)
                if not pat:
                    raise RuntimeError("no he podido poner la ventana delante para escribir")
                pat.SetValue(step["texto"])
        else:
            self._press_element(el, spot)

    def _point(self, el):
        """Takes the pointer to the control, if the user can see it: never during a game or over another window.
        Returns where it is, or None when it did not get there."""
        if self.background or user32.GetForegroundWindow() != self.hwnd:
            return None
        r, w = el.CurrentBoundingRectangle, self.root.CurrentBoundingRectangle
        left, top = max(r.left, w.left), max(r.top, w.top)
        right, bottom = min(r.right, w.right), min(r.bottom, w.bottom)
        spot = (left + right) // 2, (top + bottom) // 2
        if left < right and top < bottom and raton.glide(*spot):
            return spot

    def _focus(self, el, spot=None):
        """SetFocus, then make sure the keyboard really is there before Ctrl+A and typing: in Electron and WebView it
        can fail silently, and the keys then went to whatever had focus (another field, a document). Given a spot, the
        field is clicked there instead: SetFocus gave WhatsApp's keyboard to a window inside it that ignores it, and
        the messages were typed into thin air."""
        if el.CurrentFrameworkId not in BY_MOUSE or not self._click(el, spot):
            el.SetFocus()
        for _ in range(20):
            time.sleep(0.03)
            # After a click, WhatsApp's focused element is the frame around the page. The focus may also land on an
            # edit inside the control (a search combobox).
            if el.CurrentHasKeyboardFocus or self._inside(self.auto.GetFocusedElement(), el, levels=4):
                return
        raise RuntimeError("no he podido poner el cursor en ese campo")

    def _wait(self, ready):
        """Waits for what comes next or, not knowing what it is, for something new in the window since the model saw
        it, up to 8 s."""
        seen, start = self.seen, time.monotonic()
        while time.monotonic() - start < 8:
            title, elements = self.read()
            if ready(elements) if ready else (title, len(elements)) != seen:
                break
            time.sleep(0.15)

    def _look(self):
        """What the window shows, to compare: without figures, since a clock or a progress bar never stop."""
        import _ctypes
        try:
            title, elements = self._read()
        except _ctypes.COMError:
            return None  # it was changing
        self.now = elements
        return title, pantalla.loading(elements), [
            (e["role"], re.sub(r"\d+", "#", e["name"]), e.get("value"), e.get("state")) for e in elements]

    def _settle(self, sight, passing=None, ready=None):
        """Waits until the window has taken the step in and stands still, up to 4 s. sight: what it showed before.
        Read while a page was loading, YouTube's results showed 40 controls and no video, and the model gave up on a
        search that was about to appear. passing: what was done, when the next step does not need to see what comes of
        it, and it is enough that it got there. ready: tells what comes next once it is there, whatever else is still
        on its way. Returns the title of the window the step opened, if any."""
        import _ctypes
        start = since = time.monotonic()
        opened, changed = None, False
        while time.monotonic() - start < 4:
            time.sleep(0.05)
            try:
                moved, now = self._follow(), self._look()
            except _ctypes.COMError:
                continue
            if not now:
                continue
            if moved or opened:
                opened = now[0]
            if now != sight:
                sight, since, changed = now, time.monotonic(), True
            if ready and changed and ready(self.now):
                break
            if passing:
                # What is typed brings suggestions that nobody is going to read before the Enter.
                still = 0.3 if not changed else 0 if passing == "escribir" else 0.1
            elif now[1]:
                still = LOADING
            else:
                still = NO_EFFECT if not changed else CALM_WEB if self.web or opened else CALM
            if time.monotonic() - since >= still:
                break
        return opened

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

    def _press_element(self, el, spot=None):
        """spot: where the pointer is waiting on the control, if it got there."""
        press = self._how(el)
        if not press:
            card = self._card(el)
            # What holds a row may listen for all of them, so pressing it is not pressing the row.
            row = el.CurrentFrameworkId in BY_MOUSE and el.CurrentControlType != 50020  # 50020 = text
            if (row or not card) and self._click(el, spot):
                return
            press = self._how(el, ("Select", "Expand", "DoDefaultAction")) or card
        if not press:
            raise RuntimeError("ese control no se deja pulsar")
        press()

    def _how(self, el, ways=None):
        """The UI Automation call that presses this control, or None."""
        for way in ways or list(PRESSES)[:2 if el.CurrentFrameworkId in BY_MOUSE else None]:
            pat = self._pattern(el, getattr(self.uia, "UIA_%sPatternId" % PRESSES[way]),
                                getattr(self.uia, "IUIAutomation%sPattern" % PRESSES[way]))
            if pat and (way != "DoDefaultAction" or pat.CurrentDefaultAction):
                return getattr(pat, way)
        return None

    def _card(self, el):
        """How to press what holds this control. A label that cannot be pressed is often inside the card that can:
        Discord's servers read as text whose unnamed parent has Invoke. Clicking the label on screen does the same."""
        for _ in range(2):
            el = self.auto.ControlViewWalker.GetParentElement(el)
            if not el:
                break
            # Only the label was checked: the card we would really press must pass the same checks.
            try:
                name = (el.CurrentName or "").strip()
            except Exception:
                name = ""
            if _asks(name):
                raise RuntimeError("pulsarlo activaría «%s»; pídeme ese control por su nombre" % name)
            press = self._how(el)
            if press:
                return press
        return None

    def _click(self, el, spot):
        """Clicks the control with the mouse, where the user sees the pointer. False when it cannot be done safely:
        during a game, or with another window or the user's hand in the way."""
        if not self.background and user32.GetForegroundWindow() != self.hwnd and self.front():
            spot = self._point(el)
        if not spot or raton.window() != self.hwnd:
            return False
        cover = self._cover(el, *spot)
        if cover:
            raise RuntimeError("ahí encima está «%s»" % cover)
        r = el.CurrentBoundingRectangle
        if not (r.left <= spot[0] < r.right and r.top <= spot[1] < r.bottom):
            raise pantalla.Stale()  # the list moved on under the pointer
        # Files open with a double click in a file manager; web pages open everything with one.
        raton.click(2 if el.CurrentFrameworkId == "AccessKit" and el.CurrentControlType == 50007 else 1)
        return True

    def _cover(self, el, x, y):
        """Name of the control that would take a click meant for el: a menu or a notice drawn over it, or one inside
        it that asks first when pressed by its name."""
        for other in self._under(el, x, y):
            role = pantalla.ROLES.get(other.CurrentControlType)
            if role in (None, "texto", pantalla.DOCUMENT) or self._inside(el, other):
                continue
            name = (other.CurrentName or "").strip()
            if not self._inside(other, el) or _asks(name):
                return name or role
        return None

    def _under(self, el, x, y):
        """What the pointer is on, el included, from the front to the back."""
        point = wintypes.POINT(x, y)
        # Browsers guess the first time by the order of the page and ask it meanwhile: a page's suggestions came out as
        # covered by the results they hide. 30 ms later they know.
        self.auto.ElementFromPoint(point)
        time.sleep(0.05)
        hit = self.auto.ElementFromPoint(point)
        if hit.CurrentControlType not in (50030, 50033):  # a document or a pane
            while hit:
                yield hit
                hit = self.auto.ControlViewWalker.GetParentElement(hit)
            return
        # WhatsApp's frame answers for all it holds. What is drawn over a control comes after it in the tree.
        reached = False
        for other in self._visible():
            r = other.CachedBoundingRectangle
            if reached and r.left <= x < r.right and r.top <= y < r.bottom:
                yield other
            reached = reached or bool(self.auto.CompareElements(el, other))
        if not reached:
            raise pantalla.Stale()  # it is no longer there

    def _inside(self, el, box, levels=50):
        for _ in range(levels):
            if not el:
                break
            if self.auto.CompareElements(el, box):
                return True
            el = self.auto.ControlViewWalker.GetParentElement(el)
        return False


def _asks(name):
    return any(rx.search(pantalla.norm(name)) for rx in (pantalla.RISKY, pantalla.PAY, pantalla.CARD))


def _empty(r):
    return r.right <= r.left or r.bottom <= r.top


def _keys(*vks):
    for vk in vks:
        user32.keybd_event(vk, 0, 0, 0)
    for vk in reversed(vks):
        user32.keybd_event(vk, 0, 2, 0)
