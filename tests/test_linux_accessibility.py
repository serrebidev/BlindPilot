"""Regression tests for the native GTK announcement bridge."""

from __future__ import annotations

import linux_accessibility


class _Function:
    def __init__(self, result=None):
        self.result = result
        self.calls: list[tuple] = []
        self.argtypes = None
        self.restype = None

    def __call__(self, *args):
        self.calls.append(args)
        return self.result


class _Gtk:
    def __init__(self):
        self.gtk_offscreen_window_new = _Function(101)
        self.gtk_label_new = _Function(202)
        self.gtk_container_add = _Function()
        self.gtk_widget_show_all = _Function()
        self.gtk_widget_get_accessible = _Function(303)


class _GObject:
    def __init__(self):
        self.g_signal_emit_by_name = _Function()


def test_linux_announcement_uses_one_realized_native_accessible(monkeypatch):
    gtk = _Gtk()
    gobject = _GObject()
    libraries = {"libgtk.so": gtk, "libgobject.so": gobject}
    monkeypatch.setattr(linux_accessibility.platform, "system", lambda: "Linux")
    monkeypatch.setattr(
        linux_accessibility.ctypes.util,
        "find_library",
        lambda name: {"gtk-3": "libgtk.so", "gobject-2.0": "libgobject.so"}[name],
    )
    monkeypatch.setattr(linux_accessibility.ctypes, "CDLL", libraries.__getitem__)
    monkeypatch.setattr(linux_accessibility, "_ANNOUNCER", None)

    assert linux_accessibility.announce("First response") is True
    assert linux_accessibility.announce("café") is True

    assert gtk.gtk_offscreen_window_new.calls == [()]
    assert gtk.gtk_label_new.calls == [(b"BlindPilot announcements",)]
    assert gtk.gtk_container_add.calls == [(101, 202)]
    assert gtk.gtk_widget_show_all.calls == [(101,)]
    assert gtk.gtk_widget_get_accessible.calls == [(202,)]
    assert gobject.g_signal_emit_by_name.calls == [
        (303, b"announcement", b"First response"),
        (303, b"announcement", "café".encode()),
    ]


def test_linux_announcement_failure_is_safe_and_not_retried(monkeypatch):
    attempts: list[str] = []
    monkeypatch.setattr(linux_accessibility.platform, "system", lambda: "Linux")
    monkeypatch.setattr(linux_accessibility, "_ANNOUNCER", None)

    def missing_library(name):
        attempts.append(name)
        raise OSError("GTK unavailable")

    monkeypatch.setattr(linux_accessibility.ctypes, "CDLL", missing_library)

    assert linux_accessibility.announce("One") is False
    assert linux_accessibility.announce("Two") is False
    assert len(attempts) == 1


def test_non_linux_never_loads_gtk(monkeypatch):
    monkeypatch.setattr(linux_accessibility.platform, "system", lambda: "Windows")
    monkeypatch.setattr(linux_accessibility, "_ANNOUNCER", None)
    monkeypatch.setattr(
        linux_accessibility.ctypes,
        "CDLL",
        lambda _name: (_ for _ in ()).throw(AssertionError("GTK was loaded")),
    )

    assert linux_accessibility.announce("Ignored") is False


def test_message_boxes_are_left_alone_off_linux(monkeypatch):
    monkeypatch.setattr(linux_accessibility.platform, "system", lambda: "Windows")
    monkeypatch.setattr(linux_accessibility, "_SHOW_HOOK", None)
    monkeypatch.setattr(
        linux_accessibility.ctypes,
        "CDLL",
        lambda name: (_ for _ in ()).throw(AssertionError("loaded GTK")),
    )
    linux_accessibility.readable_message_dialogs()
    assert linux_accessibility._SHOW_HOOK is None


def test_a_shown_message_dialog_has_plain_labels_orca_reads(wx_app):
    """wxGTK makes message labels selectable, so focusable, and Orca then read
    only "Question" and the button. Heard under WSL with Orca: with the hook
    the message is read. Here, a real GtkMessageDialog with a selectable label.
    Uses the session app: a second wx.App throwing away its app takes the
    session's with it, as conftest says."""
    import ctypes
    import ctypes.util
    import sys

    import pytest

    if not sys.platform.startswith("linux"):
        pytest.skip("GTK only")
    linux_accessibility.readable_message_dialogs()
    assert linux_accessibility._SHOW_HOOK is not None
    gtk = ctypes.CDLL(ctypes.util.find_library("gtk-3") or "libgtk-3.so.0")
    gtk.gtk_message_dialog_new.restype = ctypes.c_void_p
    gtk.gtk_message_dialog_new.argtypes = [
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_char_p,
    ]
    for name in ("gtk_widget_show", "gtk_widget_destroy"):
        getattr(gtk, name).argtypes = [ctypes.c_void_p]
    gtk.gtk_message_dialog_get_message_area.argtypes = [ctypes.c_void_p]
    gtk.gtk_message_dialog_get_message_area.restype = ctypes.c_void_p
    gtk.gtk_container_get_children.argtypes = [ctypes.c_void_p]
    gtk.gtk_container_get_children.restype = ctypes.POINTER(linux_accessibility._GList)
    gtk.gtk_label_set_selectable.argtypes = [ctypes.c_void_p, ctypes.c_int]
    gtk.gtk_label_get_selectable.argtypes = [ctypes.c_void_p]
    gtk.gtk_label_get_type.restype = ctypes.c_size_t
    gobject = ctypes.CDLL(ctypes.util.find_library("gobject-2.0") or "libgobject-2.0.so.0")
    gobject.g_type_check_instance_is_a.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
    # GTK_MESSAGE_QUESTION, GTK_BUTTONS_YES_NO
    dialog = gtk.gtk_message_dialog_new(None, 0, 2, 4, b"Send this message?")
    node = gtk.gtk_container_get_children(gtk.gtk_message_dialog_get_message_area(dialog))
    labels = []
    while node:
        if gobject.g_type_check_instance_is_a(node.contents.data, gtk.gtk_label_get_type()):
            labels.append(node.contents.data)
            gtk.gtk_label_set_selectable(node.contents.data, 1)  # as wxGTK does
        node = node.contents.next
    try:
        gtk.gtk_widget_show(dialog)
        assert labels and not any(gtk.gtk_label_get_selectable(label) for label in labels)
    finally:
        gtk.gtk_widget_destroy(dialog)
