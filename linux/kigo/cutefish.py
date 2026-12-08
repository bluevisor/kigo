"""Fitting Kigo into CuteFish: its dark mode, accent color and font from
~/.config/cutefish/services.conf (live through org.cutefish.Services),
shortcuts written as Mac glyphs (CuteFish's Command reaches apps as Ctrl,
Option as Alt), and the compositor's window hints, through libwayland-client
with ctypes, so the launcher stays out of the dock and opens where
Spotlight does. Only used when XDG_CURRENT_DESKTOP says Cutefish."""
import configparser
import ctypes
import ctypes.util
import os

# services.conf [Appearance] AccentColor is an index into this list.
ACCENTS = ["#1A76FF", "#FF5C6D", "#35BF56", "#8266FF", "#CA64AC", "#FEA042", "#4F596B"]
APPEARANCE_PATH = "/org/cutefish/Services/Appearance"
APPEARANCE_IFACE = "org.cutefish.Services.Appearance"


def active(environ=os.environ):
    desktops = environ.get("XDG_CURRENT_DESKTOP", "")
    return any(d.strip().lower() == "cutefish" for d in desktops.split(":"))


def _services_conf():
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "cutefish", "services.conf")


def appearance(path=None):
    """{"dark", "accent", "font", "font_size", "icon_theme"} from
    services.conf; CuteFish's defaults (light, blue, Inter 9 pt, Cutefish
    icons) for whatever it doesn't say."""
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    parser.optionxform = str   # Qt keys are case-sensitive: DarkMode, not darkmode
    try:
        parser.read(path or _services_conf(), encoding="utf-8")
    except (configparser.Error, UnicodeDecodeError):
        pass
    section = parser["Appearance"] if parser.has_section("Appearance") else {}
    dark = str(section.get("DarkMode", "false")).strip().lower() == "true"
    try:
        index = int(section.get("AccentColor", 0))
    except ValueError:
        index = 0
    try:
        size = float(section.get("FontSize", 9))
    except ValueError:
        size = 9.0
    font = str(section.get("Font", "")).strip().strip('"') or "Inter"
    icons = str(section.get("IconTheme", "")).strip().strip('"') or "Cutefish"
    return {"dark": dark, "accent": ACCENTS[index] if 0 <= index < len(ACCENTS) else ACCENTS[0],
            "font": font, "font_size": size, "icon_theme": icons}


def watch(callback):
    """Calls callback() when CuteFish's dark mode, accent or font changes."""
    from gi.repository import Gio, GLib
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    except GLib.Error:
        return None
    signals = ("darkModeChanged", "accentColorChanged", "systemFontChanged", "systemFontPointSizeChanged",
               "iconThemeChanged")

    def changed(_bus, _sender, _path, _iface, signal, _params):
        if signal in signals:
            # The signal can beat the settings file to disk; read it a moment later.
            GLib.timeout_add(150, lambda: callback() and False)
    return bus.signal_subscribe(None, APPEARANCE_IFACE, None, APPEARANCE_PATH, None,
                                Gio.DBusSignalFlags.NONE, changed)


GLYPHS = {"Ctrl": "⌘", "Alt": "⌥", "Shift": "⇧"}
ORDER = "⌥⇧⌘"   # Option, Shift, Command: the Mac's order


def shortcut_label(text):
    """'Alt+,' -> '⌥,', 'Ctrl+Shift+C' -> '⇧⌘C', 'Alt+↩' -> '⌥↩'; other
    keys stay as they are ('Super+Space')."""
    parts = text.split("+")
    if len(parts) < 2 or any(p not in GLYPHS for p in parts[:-1]):
        return text
    mods = "".join(sorted((GLYPHS[p] for p in parts[:-1]), key=ORDER.index))
    return mods + parts[-1]


# Wayland window hints ----------------------------------------------------------

class _Message(ctypes.Structure):
    _fields_ = [("name", ctypes.c_char_p), ("signature", ctypes.c_char_p), ("types", ctypes.c_void_p)]


class _Interface(ctypes.Structure):
    _fields_ = [("name", ctypes.c_char_p), ("version", ctypes.c_int),
                ("method_count", ctypes.c_int), ("methods", ctypes.c_void_p),
                ("event_count", ctypes.c_int), ("events", ctypes.c_void_p)]


class _Argument(ctypes.Union):
    _fields_ = [("i", ctypes.c_int32), ("u", ctypes.c_uint32), ("s", ctypes.c_char_p),
                ("o", ctypes.c_void_p)]


# cutefish_window_hints_v1 version 1 (protocols/cutefish-window-hints-v1.xml),
# in protocol order: the opcodes are the positions.
_REQUESTS = [("destroy", ""), ("set_skip_taskbar", "ou"), ("set_always_on_top", "ou"),
             ("set_resize_anchor", "ou"), ("set_server_resize", "ou"), ("set_restore_id", "os"),
             ("set_restore_size", "oii"), ("set_placement_anchor", "oiiiiuu"),
             ("unset_placement_anchor", "o"), ("set_body_shape", "oa"), ("unset_body_shape", "o"),
             ("set_shadow", "ou"), ("set_opacity", "of"), ("hide_application", "o"),
             ("set_fullscreen_bars", "oiu"), ("set_level", "ou")]
_EVENTS = [("interactive_resize", "ou"), ("work_area", "siiiiu"), ("fullscreen_reveal", "oiu")]
SKIP_TASKBAR, PLACEMENT_ANCHOR, LEVEL = 1, 7, 15
EDGE_NONE, EDGE_BOTTOM = 0, 2
LEVEL_FLOATING = 1

_Global = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_char_p, ctypes.c_uint32)
_GlobalRemove = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32)
_SurfaceEvent = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32)
_WorkArea = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int32,
                             ctypes.c_int32, ctypes.c_int32, ctypes.c_int32, ctypes.c_uint32)
_Reveal = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int32, ctypes.c_uint32)


def _messages(table):
    keep = []
    array = (_Message * len(table))()
    for i, (name, signature) in enumerate(table):
        types = (ctypes.c_void_p * max(1, len(signature)))()   # no new_id args: all NULL
        keep.append(types)
        array[i] = _Message(name.encode(), signature.encode(), ctypes.cast(types, ctypes.c_void_p))
    return array, keep


def _gpointer(obj):
    """The C pointer behind a PyGObject object."""
    get_name = ctypes.pythonapi.PyCapsule_GetName
    get_name.restype, get_name.argtypes = ctypes.c_char_p, [ctypes.py_object]
    get_pointer = ctypes.pythonapi.PyCapsule_GetPointer
    get_pointer.restype, get_pointer.argtypes = ctypes.c_void_p, [ctypes.py_object, ctypes.c_char_p]
    capsule = obj.__gpointer__
    return get_pointer(capsule, get_name(capsule))


class WindowHints:
    """cutefish_window_hints_v1 on GDK's own Wayland connection, on an event
    queue of its own so GDK never dispatches (or chokes on) its events.
    Everything fails soft: without the global, `ok` is False and the
    methods do nothing."""

    def __init__(self, gdk_display):
        self.ok = False
        self.work_areas = {}   # output name -> (x, y, width, height, primary)
        try:
            self._connect(gdk_display)
        except (OSError, AttributeError, ValueError, TypeError):
            self.ok = False

    def _connect(self, gdk_display):
        if gdk_display.__gtype__.name != "GdkWaylandDisplay":
            return
        wl_path = ctypes.util.find_library("wayland-client") or "libwayland-client.so.0"
        wl = self.wl = ctypes.CDLL(wl_path)
        gdk = self.gdk = ctypes.CDLL("libgdk-3.so.0")
        gdk.gdk_wayland_display_get_wl_display.restype = ctypes.c_void_p
        gdk.gdk_wayland_display_get_wl_display.argtypes = [ctypes.c_void_p]
        gdk.gdk_wayland_window_get_wl_surface.restype = ctypes.c_void_p
        gdk.gdk_wayland_window_get_wl_surface.argtypes = [ctypes.c_void_p]
        for name, restype, argtypes in (
                ("wl_display_create_queue", ctypes.c_void_p, [ctypes.c_void_p]),
                ("wl_proxy_create_wrapper", ctypes.c_void_p, [ctypes.c_void_p]),
                ("wl_proxy_wrapper_destroy", None, [ctypes.c_void_p]),
                ("wl_proxy_set_queue", None, [ctypes.c_void_p, ctypes.c_void_p]),
                ("wl_proxy_get_version", ctypes.c_uint32, [ctypes.c_void_p]),
                ("wl_proxy_marshal_array_flags", ctypes.c_void_p,
                 [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32,
                  ctypes.POINTER(_Argument)]),
                ("wl_proxy_add_listener", ctypes.c_int, [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]),
                ("wl_display_roundtrip_queue", ctypes.c_int, [ctypes.c_void_p, ctypes.c_void_p]),
                ("wl_display_dispatch_queue_pending", ctypes.c_int, [ctypes.c_void_p, ctypes.c_void_p]),
                ("wl_display_flush", ctypes.c_int, [ctypes.c_void_p])):
            function = getattr(wl, name)
            function.restype, function.argtypes = restype, argtypes

        self.display = gdk.gdk_wayland_display_get_wl_display(_gpointer(gdk_display))
        if not self.display:
            return
        requests, self._keep_requests = _messages(_REQUESTS)
        events, self._keep_events = _messages(_EVENTS)
        self._requests, self._events = requests, events
        self.interface = _Interface(b"cutefish_window_hints_v1", 1, len(_REQUESTS),
                                    ctypes.cast(requests, ctypes.c_void_p), len(_EVENTS),
                                    ctypes.cast(events, ctypes.c_void_p))
        registry_interface = ctypes.addressof(ctypes.c_char.in_dll(wl, "wl_registry_interface"))

        self.queue = wl.wl_display_create_queue(self.display)
        wrapper = wl.wl_proxy_create_wrapper(self.display)
        wl.wl_proxy_set_queue(wrapper, self.queue)
        args = (_Argument * 1)()
        registry = wl.wl_proxy_marshal_array_flags(wrapper, 1, registry_interface,   # wl_display.get_registry
                                                   wl.wl_proxy_get_version(wrapper), 0, args)
        wl.wl_proxy_wrapper_destroy(wrapper)
        found = []
        # ctypes frees a callback with its Python object: keep every one.
        self._callbacks = []
        on_global = _Global(lambda _d, _r, name, iface, version:
                            iface == b"cutefish_window_hints_v1" and found.append(name))
        on_remove = _GlobalRemove(lambda *_: None)
        self._callbacks += [on_global, on_remove]
        self._registry_listener = (ctypes.c_void_p * 2)(ctypes.cast(on_global, ctypes.c_void_p),
                                                       ctypes.cast(on_remove, ctypes.c_void_p))
        wl.wl_proxy_add_listener(registry, self._registry_listener, None)
        if wl.wl_display_roundtrip_queue(self.display, self.queue) < 0 or not found:
            return
        bind = (_Argument * 4)()
        bind[0].u, bind[1].s, bind[2].u = found[0], b"cutefish_window_hints_v1", 1
        self.hints = wl.wl_proxy_marshal_array_flags(registry, 0, ctypes.addressof(self.interface), 1, 0, bind)
        if not self.hints:
            return

        def work_area(_d, _h, output, x, y, width, height, primary):
            self.work_areas[(output or b"").decode(errors="replace")] = (x, y, width, height, bool(primary))
        on_resize = _SurfaceEvent(lambda *_: None)
        on_area = _WorkArea(work_area)
        on_reveal = _Reveal(lambda *_: None)
        self._callbacks += [on_resize, on_area, on_reveal]
        self._hints_listener = (ctypes.c_void_p * 3)(*(ctypes.cast(f, ctypes.c_void_p)
                                                       for f in (on_resize, on_area, on_reveal)))
        wl.wl_proxy_add_listener(self.hints, self._hints_listener, None)
        wl.wl_display_roundtrip_queue(self.display, self.queue)   # the work areas
        self.ok = True

    def primary_work_area(self):
        """(x, y, width, height) of the output with the menu bar, less the
        panels and the dock; None when the compositor hasn't said."""
        if not self.ok:
            return None
        self.wl.wl_display_dispatch_queue_pending(self.display, self.queue)
        areas = list(self.work_areas.values())
        for x, y, width, height, primary in areas:
            if primary:
                return x, y, width, height
        return areas[0][:4] if areas else None

    def _send(self, opcode, gdk_window, *values):
        if not self.ok or gdk_window is None:
            return False
        surface = self.gdk.gdk_wayland_window_get_wl_surface(_gpointer(gdk_window))
        if not surface:
            return False
        args = (_Argument * (1 + len(values)))()
        args[0].o = surface
        signature = _REQUESTS[opcode][1]
        for i, value in enumerate(values, 1):
            if signature[i] == "i":
                args[i].i = value
            else:
                args[i].u = value
        self.wl.wl_proxy_marshal_array_flags(self.hints, opcode, None, 1, 0, args)
        self.wl.wl_display_flush(self.display)
        return True

    def launcher(self, gdk_window, x, y):
        """Hints for a launcher panel, sent before its first frame: out of the
        dock and the window switcher, above ordinary windows, centered under
        the point (x, y) (global logical coordinates) as it opens."""
        self._send(SKIP_TASKBAR, gdk_window, 1)
        self._send(LEVEL, gdk_window, LEVEL_FLOATING)
        if x is not None:
            self._send(PLACEMENT_ANCHOR, gdk_window, int(x), int(y), 0, 0, EDGE_NONE, EDGE_BOTTOM)
