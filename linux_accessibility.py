"""Optional native GTK bridge for non-focus-stealing Orca announcements."""

from __future__ import annotations

import ctypes
import ctypes.util
import platform


# None until the first announcement, False once GTK has been found
# wanting and there is no point asking again, otherwise the handles.
_ANNOUNCER: object | tuple = None


def announce(text: str) -> bool:
    """Emit an ATK announcement from a realized, invisible GTK label.

    wxPython already owns GTK's initialization. Loading PyGObject alongside it
    makes the two bindings both configure GTK and produces initialization
    warnings. Calling GTK's public C API avoids that collision while still
    creating a genuine accessible object in BlindPilot's AT-SPI tree.
    """
    global _ANNOUNCER

    if platform.system() != "Linux" or _ANNOUNCER is False:
        return False
    try:
        if _ANNOUNCER is None:
            gtk_name = ctypes.util.find_library("gtk-3") or "libgtk-3.so.0"
            gobject_name = ctypes.util.find_library("gobject-2.0") or "libgobject-2.0.so.0"
            gtk = ctypes.CDLL(gtk_name)
            gobject = ctypes.CDLL(gobject_name)

            gtk.gtk_offscreen_window_new.argtypes = []
            gtk.gtk_offscreen_window_new.restype = ctypes.c_void_p
            gtk.gtk_label_new.argtypes = [ctypes.c_char_p]
            gtk.gtk_label_new.restype = ctypes.c_void_p
            gtk.gtk_container_add.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
            gtk.gtk_container_add.restype = None
            gtk.gtk_widget_show_all.argtypes = [ctypes.c_void_p]
            gtk.gtk_widget_show_all.restype = None
            gtk.gtk_widget_get_accessible.argtypes = [ctypes.c_void_p]
            gtk.gtk_widget_get_accessible.restype = ctypes.c_void_p
            gobject.g_signal_emit_by_name.argtypes = [
                ctypes.c_void_p,
                ctypes.c_char_p,
                ctypes.c_char_p,
            ]
            gobject.g_signal_emit_by_name.restype = None

            window = gtk.gtk_offscreen_window_new()
            label = gtk.gtk_label_new(b"BlindPilot announcements")
            if not window or not label:
                raise RuntimeError("GTK could not create an announcement source")
            gtk.gtk_container_add(window, label)
            gtk.gtk_widget_show_all(window)
            source = gtk.gtk_widget_get_accessible(label)
            if not source:
                raise RuntimeError("GTK did not expose the announcement source to ATK")
            _ANNOUNCER = (gtk, gobject, window, label, source)

        assert isinstance(_ANNOUNCER, tuple)  # set just above, or on a past call
        _gtk, gobject, _window, _label, source = _ANNOUNCER
        gobject.g_signal_emit_by_name(
            source,
            b"announcement",
            text.encode("utf-8", "replace"),
        )
        return True
    except Exception:
        # Accessibility must never make BlindPilot itself unstable. All callers
        # also mirror the message to status text that the review cursor can read.
        _ANNOUNCER = False
        return False


# wx's own default names: a control left with one of these was never named.
_DEFAULT_NAMES = {
    "",
    "text",
    "listBox",
    "listCtrl",
    "treeCtrl",
    "slider",
    "panel",
}


def set_accessible_name(handle: int, name: str) -> bool:
    """Give a GTK widget, and the child inside it, an ATK name it lacks.

    wx.Window.SetName never reaches ATK on GTK, so Linda and Orca read a
    named wx.ListBox as just "list" and a named read-only text as just
    "edit". A wx.ListBox, like a multiline wx.TextCtrl, is a GtkScrolledWindow
    around the widget that takes focus, so the child is named too. A name GTK
    already has, from a label pointing at the control, is left alone.
    """
    if platform.system() != "Linux" or not handle or not name:
        return False
    try:
        gtk = ctypes.CDLL(ctypes.util.find_library("gtk-3") or "libgtk-3.so.0")
        atk = ctypes.CDLL(ctypes.util.find_library("atk-1.0") or "libatk-1.0.so.0")
        gobject = ctypes.CDLL(ctypes.util.find_library("gobject-2.0") or "libgobject-2.0.so.0")
        gtk.gtk_widget_get_accessible.argtypes = [ctypes.c_void_p]
        gtk.gtk_widget_get_accessible.restype = ctypes.c_void_p
        gtk.gtk_bin_get_type.restype = ctypes.c_size_t
        gtk.gtk_bin_get_child.argtypes = [ctypes.c_void_p]
        gtk.gtk_bin_get_child.restype = ctypes.c_void_p
        gtk.gtk_container_get_type.restype = ctypes.c_size_t
        gobject.g_type_check_instance_is_a.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
        gobject.g_type_check_instance_is_a.restype = ctypes.c_int
        atk.atk_object_get_name.argtypes = [ctypes.c_void_p]
        atk.atk_object_get_name.restype = ctypes.c_char_p
        atk.atk_object_set_name.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
        atk.atk_object_set_name.restype = None
        widgets = [handle]
        if gobject.g_type_check_instance_is_a(handle, gtk.gtk_bin_get_type()):
            child = gtk.gtk_bin_get_child(handle)
            if child:
                widgets.append(child)
        elif gobject.g_type_check_instance_is_a(handle, gtk.gtk_container_get_type()):
            # A wx.Slider is a GtkBox around its GtkScale. Name only the part
            # that takes focus: a named box is read as an extra "panel".
            focusable = _focusable_children(gtk, handle)
            if focusable:
                widgets = focusable[:1]
        accessibles = [gtk.gtk_widget_get_accessible(widget) for widget in widgets]
        # The last one is what takes focus and what a screen reader names.
        if not accessibles[-1] or atk.atk_object_get_name(accessibles[-1]):
            return False
        for accessible in accessibles:
            if accessible:
                atk.atk_object_set_name(accessible, name.encode("utf-8", "replace"))
        return True
    except Exception:
        return False


class _GList(ctypes.Structure):
    pass


_GList._fields_ = [
    ("data", ctypes.c_void_p),
    ("next", ctypes.POINTER(_GList)),
    ("prev", ctypes.POINTER(_GList)),
]


def _focusable_children(gtk, container: int) -> list[int]:
    gtk.gtk_container_get_children.argtypes = [ctypes.c_void_p]
    gtk.gtk_container_get_children.restype = ctypes.POINTER(_GList)
    gtk.gtk_widget_get_can_focus.argtypes = [ctypes.c_void_p]
    gtk.gtk_widget_get_can_focus.restype = ctypes.c_int
    glib = ctypes.CDLL(ctypes.util.find_library("glib-2.0") or "libglib-2.0.so.0")
    glib.g_list_free.argtypes = [ctypes.POINTER(_GList)]
    children = gtk.gtk_container_get_children(container)
    found = []
    node = children
    while node:
        if node.contents.data and gtk.gtk_widget_get_can_focus(node.contents.data):
            found.append(node.contents.data)
        node = node.contents.next
    if children:
        glib.g_list_free(children)
    return found


def name_controls_when_created(app) -> None:
    """Pass a control's wx name on to ATK as GTK realizes it, where GTK has none."""
    if platform.system() != "Linux" or not hasattr(app, "Bind"):
        return
    import wx

    # Not combo boxes: GTK reads a combo box's ATK name as its current value.
    lists = (wx.ListBox, wx.ListCtrl, wx.TreeCtrl)
    kinds = (wx.TextCtrl, wx.Slider, *lists)

    def on_create(event) -> None:
        event.Skip()
        window = event.GetWindow()
        if isinstance(window, kinds):
            name = window.GetName()
            parent = window.GetParent()
            if (
                name in _DEFAULT_NAMES
                and parent is not None
                and parent.GetClassName() in ("wxSingleChoiceDialog", "wxMultiChoiceDialog")
            ):
                # Its list is otherwise unnamed, and Linda does not read the
                # message above it: the message is the question being asked.
                name = " ".join(
                    child.GetLabel()
                    for child in parent.GetChildren()
                    if isinstance(child, wx.StaticText)
                ).strip()
            elif name in _DEFAULT_NAMES and parent is not None and isinstance(window, lists):
                # Windows names a list after the label created just before it;
                # GTK does not, so Linda read a bare "list".
                siblings = list(parent.GetChildren())
                # A new sip.voidptr each call: they compare equal only as integers.
                widget = int(window.GetGtkWidget())
                index = next(
                    (i for i, c in enumerate(siblings) if int(c.GetGtkWidget()) == widget), 0
                )
                before = siblings[index - 1] if index else None
                if isinstance(before, wx.StaticText):
                    name = wx.StripMenuCodes(before.GetLabel()).strip().rstrip(":").strip()
            if name not in _DEFAULT_NAMES:
                # GetHandle is the X11 window id on GTK; this is the GtkWidget*.
                set_accessible_name(int(window.GetGtkWidget()), name)

    app.Bind(wx.EVT_WINDOW_CREATE, on_create)


def move_list_cursor(widget: int, index: int) -> None:
    """Put the keyboard cursor of a wx.ListBox's GtkTreeView on a row."""
    try:
        gtk = ctypes.CDLL(ctypes.util.find_library("gtk-3") or "libgtk-3.so.0")
        gobject = ctypes.CDLL(ctypes.util.find_library("gobject-2.0") or "libgobject-2.0.so.0")
        gtk.gtk_bin_get_child.argtypes = [ctypes.c_void_p]
        gtk.gtk_bin_get_child.restype = ctypes.c_void_p
        gtk.gtk_tree_view_get_type.restype = ctypes.c_size_t
        gobject.g_type_check_instance_is_a.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
        gobject.g_type_check_instance_is_a.restype = ctypes.c_int
        gtk.gtk_tree_path_new_from_string.argtypes = [ctypes.c_char_p]
        gtk.gtk_tree_path_new_from_string.restype = ctypes.c_void_p
        gtk.gtk_tree_path_free.argtypes = [ctypes.c_void_p]
        gtk.gtk_tree_path_free.restype = None
        gtk.gtk_tree_view_set_cursor.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_int,
        ]
        gtk.gtk_tree_view_set_cursor.restype = None
        tree = gtk.gtk_bin_get_child(widget)
        if not tree or not gobject.g_type_check_instance_is_a(tree, gtk.gtk_tree_view_get_type()):
            return
        path = gtk.gtk_tree_path_new_from_string(str(index).encode())
        gtk.gtk_tree_view_set_cursor(tree, path, None, 0)
        gtk.gtk_tree_path_free(path)
    except Exception:
        pass  # Accessibility must never make BlindPilot itself unstable.


def list_cursor_follows_selection() -> None:
    """Make SetSelection on a list move the arrow keys' starting row too.

    wxGTK selects the row but leaves GTK's cursor where it was, so after a jump
    the next arrow key went on from the old row, and Linda said only
    "not selected".
    """
    import wx

    if platform.system() != "Linux" or hasattr(wx.ListBox, "_plain_set_selection"):
        return
    plain = wx.ListBox.SetSelection

    def set_selection(self, *args) -> None:
        plain(self, *args)
        if len(args) == 1 and 0 <= args[0] < self.GetCount() and not self.HasMultipleSelection():
            move_list_cursor(int(self.GetGtkWidget()), args[0])

    setattr(wx.ListBox, "_plain_set_selection", plain)  # noqa: B010 - mypy knows no such name
    setattr(wx.ListBox, "SetSelection", set_selection)  # noqa: B010


# Kept alive for the life of the process: GTK calls it on every widget shown.
_SHOW_HOOK: object = None


def readable_message_dialogs() -> None:
    """Let Orca read the text of every wx message box on Linux.

    wxGTK makes each message label selectable so it can be copied. A
    selectable label takes focus, and Orca leaves focusable labels out of an
    alert: it said only "Question", never the message. wx builds the GTK
    dialog inside ShowModal and Orca reads it as it appears, so a hook on
    GTK's "show" signal makes the labels plain before that, for wx.MessageBox
    and wx.MessageDialog alike.
    """
    global _SHOW_HOOK

    if platform.system() != "Linux" or _SHOW_HOOK is not None:
        return
    try:
        gtk = ctypes.CDLL(ctypes.util.find_library("gtk-3") or "libgtk-3.so.0")
        gobject = ctypes.CDLL(ctypes.util.find_library("gobject-2.0") or "libgobject-2.0.so.0")
        glib = ctypes.CDLL(ctypes.util.find_library("glib-2.0") or "libglib-2.0.so.0")
        gtk.gtk_widget_get_type.restype = ctypes.c_size_t
        gtk.gtk_message_dialog_get_type.restype = ctypes.c_size_t
        gtk.gtk_message_dialog_get_message_area.argtypes = [ctypes.c_void_p]
        gtk.gtk_message_dialog_get_message_area.restype = ctypes.c_void_p
        gtk.gtk_container_get_children.argtypes = [ctypes.c_void_p]
        gtk.gtk_container_get_children.restype = ctypes.POINTER(_GList)
        gtk.gtk_label_get_type.restype = ctypes.c_size_t
        gtk.gtk_label_set_selectable.argtypes = [ctypes.c_void_p, ctypes.c_int]
        gtk.gtk_label_set_selectable.restype = None
        gobject.g_type_check_instance_is_a.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
        gobject.g_type_check_instance_is_a.restype = ctypes.c_int
        gobject.g_value_get_object.argtypes = [ctypes.c_void_p]
        gobject.g_value_get_object.restype = ctypes.c_void_p
        gobject.g_signal_lookup.argtypes = [ctypes.c_char_p, ctypes.c_size_t]
        gobject.g_signal_lookup.restype = ctypes.c_uint
        hook_type = ctypes.CFUNCTYPE(
            ctypes.c_int, ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p
        )
        gobject.g_signal_add_emission_hook.argtypes = [
            ctypes.c_uint,
            ctypes.c_uint32,
            hook_type,
            ctypes.c_void_p,
            ctypes.c_void_p,
        ]
        gobject.g_signal_add_emission_hook.restype = ctypes.c_ulong
        glib.g_list_free.argtypes = [ctypes.POINTER(_GList)]
        dialog_type, label_type = gtk.gtk_message_dialog_get_type(), gtk.gtk_label_get_type()

        def on_show(_hint, _count, params, _data) -> int:
            try:
                widget = gobject.g_value_get_object(params)
                if widget and gobject.g_type_check_instance_is_a(widget, dialog_type):
                    area = gtk.gtk_message_dialog_get_message_area(widget)
                    children = gtk.gtk_container_get_children(area) if area else None
                    node = children
                    while node:
                        child = node.contents.data
                        if child and gobject.g_type_check_instance_is_a(child, label_type):
                            gtk.gtk_label_set_selectable(child, 0)
                        node = node.contents.next
                    if children:
                        glib.g_list_free(children)
            except Exception:
                pass  # Accessibility must never make BlindPilot itself unstable.
            return 1  # keep the hook

        hook = hook_type(on_show)
        signal = gobject.g_signal_lookup(b"show", gtk.gtk_widget_get_type())
        if signal and gobject.g_signal_add_emission_hook(signal, 0, hook, None, None):
            _SHOW_HOOK = hook
    except Exception:
        pass
