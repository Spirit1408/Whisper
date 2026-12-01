"""M5 uses synthetic documents, temporary SQLite and test-owned native registrations."""
import ctypes as C
from ctypes import wintypes as W
from dataclasses import replace
from pathlib import Path
import subprocess
import sys
from threading import Event
from time import monotonic, sleep
from unittest.mock import Mock, patch

from test_m0 import IsolatedApp, RAW


class InputIntegration(IsolatedApp):
    def setUp(self):
        super().setUp()
        from input_commands import CommandContext
        from input_policy import Foreground
        self.fg = Foreground(r"C:\Apps\Notepad.exe", 70, 80, 90)
        self.target = Mock(selected="alpha", replacement_safe=True)
        self.target.deliver.return_value = "confirmed"
        self.target.verify.return_value = True
        self.context = CommandContext(self.fg, self.target, "alpha", 17, True)
        self.window = self.app.window

    def wait_jobs(self):
        end = monotonic() + 5
        while self.app.jobs.active is not None and monotonic() < end:
            self.qt.processEvents()
            sleep(.004)
        self.assertIsNone(self.app.jobs.active)
        self.qt.processEvents()

    def test_voice_manual_selection_clipboard_share_store_and_raw(self):
        self.app.postprocessor.enabled = False
        self.process(False)
        self.window.manual_text.setPlainText("manual")
        self.window.input_requested.emit("manual")
        self.wait_jobs()
        with patch("main.capture_command", return_value=self.context):
            self.app._shortcut("selection")
        self.wait_jobs()
        with patch("main.capture_command", return_value=replace(self.context)), patch(
                "input_commands.read_plain_clipboard") as reader:
            reader.return_value = "clipboard"
            self.app._shortcut("clipboard")
        self.wait_jobs()
        reader.assert_called_once_with(17, frozenset())
        self.assertEqual({r["source_kind"]: r["original"] for r in self.app.history.page()},
                         {"voice": RAW, "selection": "alpha", "manual": "manual", "clipboard": "clipboard"})
        self.assertFalse(self.http.called)
        self.send.assert_not_called()

    def test_waiting_snapshot_and_preset_survive_clipboard_and_setting_changes(self):
        start, resume = Event(), Event()
        self.addCleanup(resume.set)
        self.window.presets.active.setCurrentIndex(self.window.presets.active.findData("strict"))
        def infer(*args, **kwargs):
            from test_m0 import response, choice
            start.set()
            resume.wait(4)
            return response(choice("first."))
        self.http.side_effect = infer
        self.window.manual_text.setPlainText("first")
        self.app._workspace_input("manual")
        self.assertTrue(start.wait(2))
        self.window.selection.once = "raw"
        with patch("input_commands.read_plain_clipboard") as reader:
            reader.return_value = "queued original"
            self.app._submit_input("clipboard", self.context)
            queued = self.app.jobs.waiting
            self.assertEqual(queued.input_text.text, "queued original")
            self.assertEqual(queued.processor.preset.id, "raw")
            reader.return_value = "later copy"
            self.window.selection.once = "translator"
            self.app._workspace_input("manual")
            self.assertEqual(self.window.selection.once, "translator")
            resume.set()
            self.wait_jobs()
            reader.assert_called_once()
        self.assertEqual({r["original"] for r in self.app.history.page()}, {"first", "queued original"})

    def test_profile_priority_across_windows_explicit_once_and_preview(self):
        from input_policy import resolve
        settings = self.app.settings
        settings.set("app_profiles", {self.fg.image.casefold(): {"preset": "summary", "delivery": "auto"}})
        self.assertEqual(resolve(settings, "selection", self.fg.image, "strict"), ("summary", "auto"))
        self.assertEqual(resolve(settings, "selection", r"C:\Other\Notepad.exe", "strict"), ("strict","artifact"))
        settings.set("quick_actions", {"selection": {"preset": "formatter", "delivery": "preview"}})
        self.assertEqual(resolve(settings, "selection", self.fg.image, "raw", "natural", "translator"),
                         ("translator", "preview"))
        self.window.selection.once = "raw"
        self.window.hide()
        with patch("main.capture_command", return_value=self.context):
            self.app._shortcut("selection")
        self.wait_jobs()
        self.assertTrue(self.window.isVisible())
        self.assertEqual(self.window.text_edit.toPlainText(), "alpha")
        self.target.deliver.assert_not_called()
        self.assertIsNone(self.window.selection.once)

    def test_auto_text_and_changed_range_or_unverified_fallback(self):
        self.app.settings.set("delivery_mode", "auto")
        for safe, same, expected in ((True, True, "confirmed"), (True, False, "skipped"), (False, True, "skipped")):
            with self.subTest(safe=safe, same=same):
                target = Mock(replacement_safe=safe)
                target.verify.return_value = same
                target.deliver.return_value = "confirmed"
                context = replace(self.context, target=target)
                with patch("main.capture_command", return_value=context):
                    self.app._shortcut("selection")
                self.wait_jobs()
                row = self.app.history.page()[0]
                self.assertEqual((row["original"], row["delivery"]), ("alpha", expected))
                self.assertEqual(target.deliver.called, expected == "confirmed")

    def test_palette_pins_before_activation_and_never_recaptures_on_action(self):
        order = []
        self.app.settings.set("delivery_mode", "auto")
        def palette():
            order.append("palette")
            self.target.verify.return_value = False  # foreground moved to Qt
            self.window.commands["Process selection"].trigger()
        def capture(*args):
            order.append("capture")
            return self.context
        with patch("main.capture_command", side_effect=capture) as read, patch.object(
                self.window, "show_and_raise", side_effect=lambda: order.append("raise")), patch.object(
                self.window, "open_palette", side_effect=palette):
            self.app._shortcut("palette")
        self.wait_jobs()
        self.assertEqual(order, ["capture", "raise", "palette"])
        self.assertEqual(read.call_count, 1)
        self.assertEqual(self.app.history.page()[0]["delivery"], "skipped")
        self.target.close.assert_called_once()

    def test_exclusions_deny_before_text_and_revoke_unfinished_delivery(self):
        from input_commands import capture_command, read_command
        from input_policy import excluded_names
        self.app.settings.set("app_exclusions", ["Notepad.exe"])
        self.app._profiles_changed()
        with patch("input_commands.WindowsTarget") as win, patch("input_commands.read_plain_clipboard") as reader:
            win.return_value.foreground_app.return_value = self.fg
            with patch.object(self.app.jobs.delivery, "capture") as capture:
                for source in ("selection", "clipboard", "palette"):
                    ctx = capture_command(self.app.jobs.delivery, source)
                    self.assertFalse(ctx.permitted)
                capture.assert_not_called()
            with self.assertRaises(ValueError):
                read_command("clipboard", self.context, self.app.jobs.delivery.excluded)
            reader.assert_not_called()
        self.assertIsNone(excluded_names(self.app.settings, None))
        self.app.history._execute("UPDATE preferences SET value=? WHERE key='app_exclusions'", ("{",))
        from settings import SettingsStore
        self.assertIsNone(excluded_names(SettingsStore(self.app.history), ()))

    def test_unknown_protected_or_elevated_never_reads_clipboard(self):
        from input_commands import capture_command, read_command
        for foreground in (None, self.fg):
            delivery = Mock(excluded=())
            delivery.capture.return_value = None
            with patch("input_commands.WindowsTarget") as native, patch("input_commands.read_plain_clipboard") as reader:
                native.return_value.foreground_app.return_value = foreground
                ctx = capture_command(delivery, "clipboard")
                with self.assertRaises(ValueError):
                    read_command("clipboard", ctx, ())
                reader.assert_not_called()

    def test_text_cancel_before_late_model_reply_and_restart(self):
        from input_policy import InputText
        start, resume = Event(), Event()
        self.addCleanup(resume.set)
        from test_m0 import response, choice
        def infer(*args, **kwargs):
            start.set()
            resume.wait(4)
            return response(choice("alpha."))
        self.http.side_effect = infer
        self.app.settings.set("delivery_mode", "auto")
        self.window.selection.once = "strict"
        self.app._submit_input("selection", self.context)
        self.assertTrue(start.wait(2))
        self.window.cancel_requested.emit()
        resume.set()
        self.wait_jobs()
        row, = self.app.history.page()
        self.assertEqual((row["original"], row["processing"]), ("alpha", "cancelled"))
        self.assertNotIn("alpha", self.logs.getvalue())
        self.target.deliver.assert_not_called()
        self.app.history.close()
        from history import HistoryStore
        reopened = HistoryStore(self.database, self.root)
        try:
            self.assertEqual(reopened.entry(row["id"])["delivery"], "skipped")
        finally:
            reopened.close()
        with self.assertRaises(ValueError):
            InputText("manual", "x" * 65537)

    def test_profile_dialog_atomic_save_edit_and_restart(self):
        from input_ui import ProfileDialog, ActionDialog
        from settings import SettingsStore
        dialog = ProfileDialog(self.window)
        dialog.path.setText(self.fg.image)
        dialog.preset.setCurrentIndex(dialog.preset.findData("translator"))
        dialog.exclusions.setText("shell.exe")
        dialog.save()
        settings = SettingsStore(self.app.history)
        self.assertEqual(settings.get("app_profiles")[self.fg.image.lower()]["preset"], "translator")
        self.assertEqual(settings.get("app_exclusions"), ["shell.exe"])
        dialog = ProfileDialog(self.window)
        dialog.list.setCurrentIndex(1)
        dialog.delivery.setCurrentIndex(dialog.delivery.findData("preview"))
        dialog.save()
        self.assertEqual(SettingsStore(self.app.history).get("app_profiles")[self.fg.image.lower()]["delivery"], "preview")
        dialog = ActionDialog(self.window)
        p, d = dialog.rules["clipboard"]
        p.setCurrentIndex(p.findData("formatter"))
        d.setCurrentIndex(d.findData("artifact"))
        dialog.save()
        self.assertEqual(SettingsStore(self.app.history).get("quick_actions")["clipboard"],
                         {"preset": "formatter", "delivery": "artifact"})

    def test_toggle_cancel_busy_and_preset_recording(self):
        self.block_app(self.app.recorder, "start")
        self.block_app(self.app.recorder, "stop", return_value=self.audio)
        self.app._shortcut("toggle")
        first = self.app._capture_job
        self.assertIsNotNone(first)
        self.app._shortcut_release("ptt")
        self.app._shortcut("preset/raw")
        self.assertIs(self.app._capture_job, first)
        self.app._shortcut("toggle")
        self.wait_jobs()
        self.app._shortcut("toggle")
        self.window.cancel_requested.emit()
        self.assertIsNone(self.app._capture_job)
        self.app._shortcut("preset/raw")
        self.assertEqual(self.app._capture_job.processor.preset.id, "raw")
        self.app._shortcut_release("preset/raw")
        self.wait_jobs()
        self.assertEqual(len(self.app.history.page()), 2)

    def test_shortcut_conflicts_apply_rollback_and_persistence(self):
        from hotkey import parse_bindings
        from settings import SettingsStore
        for bad in ({"ptt":"ctrl+win","toggle":"ctrl+windows+f6"},
                    {"selection":"ctrl+f8","clipboard":"f8+ctrl"},
                    {"clipboard":"ctrl+s"}, {"toggle":"ctrl+unknown"}):
            with self.assertRaises(ValueError):
                parse_bindings(bad)
        hotkeys = self.app.hotkey
        hotkeys.backend = Mock()
        hotkeys.backend.down.return_value = False
        old = {"ptt":"ctrl+windows", "toggle":"ctrl+f7"}
        hotkeys.apply(old, lambda: self.app.settings.set("input_hotkeys", old))
        active = dict(hotkeys.registrations)
        hotkeys.backend.register.side_effect = [None, OSError(1409, "occupied")]
        with self.assertRaises(OSError):
            hotkeys.apply({"toggle":"ctrl+f8","palette":"ctrl+f9"})
        self.assertEqual(hotkeys.registrations, active)
        self.assertEqual(hotkeys.bindings, old)
        hotkeys.backend.remove.assert_called_once()
        hotkeys.backend.register.side_effect = None
        with self.assertRaises(ValueError):
            hotkeys.apply({"toggle":"ctrl+f8"}, lambda: False)
        self.assertEqual(SettingsStore(self.app.history).get("input_hotkeys"), old)
        self.assertEqual(hotkeys.registrations, active)
        hotkeys.stop()

    def test_modifier_sides_hold_and_release_without_autorepeat(self):
        hotkeys = self.app.hotkey
        hotkeys.backend = Mock()
        pressed, events = set(), []
        hotkeys.backend.down.side_effect = pressed.__contains__
        hotkeys.trigger = lambda a: events.append(("down", a))
        hotkeys.release = lambda a: events.append(("up", a))
        hotkeys.apply({"ptt":"ctrl+windows"})
        for keys in ({0xA2}, {0xA2,0x5B}, {0xA2,0xA3,0x5B}, {0xA3,0x5B}, {0xA3}):
            pressed.clear()
            pressed.update(keys)
            hotkeys.poll()
            hotkeys.poll()
        self.assertEqual(events, [("down","ptt"), ("up","ptt")])
        hotkeys.stop()

    def test_native_registration_failure_restores_and_qt_dispatches(self):
        from hotkey import WindowsKeys
        hotkeys = self.app.hotkey
        hotkeys.backend = WindowsKeys()
        hotkeys.bindings = {"toggle":"ctrl+alt+shift+f23"}
        events = []
        hotkeys.trigger = events.append
        hotkeys.start()
        self.addCleanup(hotkeys.stop)
        chord, identifier = next(iter(hotkeys.registrations.items()))
        with self.assertRaises(OSError):
            hotkeys.backend.register(0xbfff, chord)
        # Post only our WM_HOTKEY on our own Qt thread. No system keyboard injection.
        tid = C.WinDLL("kernel32").GetCurrentThreadId()
        self.assertTrue(C.WinDLL("user32").PostThreadMessageW(tid, 0x312, identifier,
                                                               chord.key << 16 | chord.modifiers))
        self.qt.processEvents()
        self.assertEqual(events, ["toggle"])

    def test_clipboard_plain_snapshot_rejects_changes_without_any_write(self):
        from clipboard_input import ClipboardReader
        value = C.create_unicode_buffer("synthetic 😀")
        reader = ClipboardReader.__new__(ClipboardReader)
        reader.native = Mock()
        def thread(hwnd, pid):
            pid._obj.value = 21
            return 22
        reader.native.thread.side_effect = thread
        reader.native._process.return_value = (r"C:\\Apps\\notepad.exe", 23)
        reader.open = Mock(return_value=True)
        reader.close = Mock()
        reader.owner = Mock(return_value=20)
        reader.formats = Mock()
        reader.data = Mock(return_value=25)
        reader.size = Mock(return_value=C.sizeof(value))
        reader.lock = Mock(return_value=C.addressof(value))
        reader.unlock = Mock()
        reader.native.sequence.return_value = 26
        def read(formats=(13,16,1,7), **kwargs):
            reader.formats.side_effect = [*formats, 0]
            return reader.read(26, (), **kwargs)
        self.assertEqual(read(expected_pid=21, expected_owners=(20,)), value.value)
        self.assertIsNone(read(expected_owners=(30,)))
        self.assertIsNone(read(expected_pid=22))
        for formats in ((13,2), (15,), (13,49152), (1,), (13,13)):
            reader.data.reset_mock()
            self.assertIsNone(read(formats))
            reader.data.assert_not_called()
        reader.native.sequence.side_effect = [26,27]
        self.assertIsNone(read())
        reader.native.sequence.side_effect = None
        reader.owner.side_effect = [20,30]
        self.assertIsNone(read())
        reader.owner.side_effect = None
        reader.open.return_value = False
        reader.close.reset_mock()
        self.assertIsNone(read())
        reader.close.assert_not_called()

    def test_fallback_requires_safe_uia_and_matching_native_source(self):
        from contextlib import redirect_stdout
        from dataclasses import asdict
        import io
        import json
        from delivery_worker import serve
        from win_target import Target
        target = Target(11,12,13,14,0,5,15,16,12)
        packet = {"target":asdict(target), "input_tick":19, "selection":True, "fallback":True}
        for method, copied, allowed, expected in (("denied","alpha",False,"skipped"),
                ("no-pattern","other",True,"skipped"), ("no-pattern","alpha",True,'copied "alpha"'),
                ("text","alpha",False,'selected "alpha"')):
            stream = Mock(buffer=io.BytesIO(json.dumps(packet).encode() + b"\n"))
            output = io.StringIO()
            with patch("delivery_worker.sys.stdin",stream), redirect_stdout(output), patch(
                    "delivery_worker.WindowsTarget") as windows, patch("delivery_worker.Changes"), patch(
                    "uia_guard.FieldGuard"), patch(
                    "delivery_worker.PinnedTarget") as pinned, patch("selection_input.read_selection",
                    return_value=(method,"alpha" if method=="text" else None)), patch(
                    "clipboard_input.ClipboardReader") as clipboard:
                windows.return_value.capture.return_value = target
                windows.return_value.input_tick.return_value = 19
                clipboard.return_value.read.return_value = copied
                pinned.return_value.selected = "alpha"
                serve()
                self.assertEqual(clipboard.called, allowed)
                if allowed:
                    clipboard.return_value.read.assert_called_once_with(15, (), expected_pid=11, expected_owners=(13,14))
                self.assertEqual(output.getvalue().splitlines()[0], expected)
                if method == "denied":
                    pinned.assert_not_called()

    def test_native_uia_offsets_and_retained_context(self):
        from contextlib import ExitStack
        from rich_edit import RichRange
        from win_target import WindowsTarget, Target
        from selection_input import read_selection
        host = subprocess.Popen([sys.executable, "-B", str(Path(__file__).with_name("rich_edit_host.py")), "--password"],
                                stdout=subprocess.PIPE, creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            first, password = map(int, host.stdout.readline().split())
            n = WindowsTarget()
            pid = W.DWORD()
            tid = n.thread(first, C.byref(pid))
            reply = C.c_size_t()
            self.assertTrue(n.send(first,0xb1,6,11,0x22,500,C.byref(reply)))
            t = Target(pid.value,tid,first,first,6,11,1,1,tid)
            from uia_guard import FieldGuard
            with ExitStack() as guards:
                self.assertTrue(FieldGuard(guards, t).allowed())
                protected = replace(t, field=password)
                self.assertFalse(FieldGuard(guards, protected).allowed())
                self.assertEqual(read_selection(protected), ("denied", None))
            self.assertEqual(read_selection(t), ("text","alpha"))
            self.assertEqual(read_selection(replace(t,start=0,end=5)), ("denied",None))
            with ExitStack() as stack:
                selected = RichRange(stack,first)
                before = selected.context()
                self.assertTrue(n.send(first,0xb1,0,5,0x22,500,C.byref(reply)))
                earlier = RichRange(stack,first)
                earlier.replace("bravo")
                self.assertTrue(n.send(first,0xb1,6,11,0x22,500,C.byref(reply)))
                self.assertTrue(selected.matches(6,11))
                self.assertEqual(selected.text(), "alpha")
                self.assertNotEqual(selected.context(), before)
        finally:
            host.terminate()
            host.wait(3)
            host.stdout.close()

    def test_explicit_preview_never_delivers_and_manual_draft_is_snapshotted(self):
        self.app.settings.set("delivery_mode", "auto")
        self.window.manual_text.setPlainText("first draft")
        self.app._submit_input("preview/manual", self.context)
        self.window.manual_text.setPlainText("newer draft")
        self.wait_jobs()
        row, = self.app.history.page()
        self.assertEqual((row["original"], row["delivery"]), ("first draft", "not_requested"))
        self.assertEqual(self.window.manual_text.toPlainText(), "newer draft")
        self.assertEqual(self.window.text_edit.toPlainText(), "first draft")
        self.target.deliver.assert_not_called()

    def test_changing_exclusions_revokes_admitted_text_job(self):
        entered, resume = Event(), Event()
        from test_m0 import choice, response
        def process(*args, **kwargs):
            entered.set()
            resume.wait(4)
            return response(choice("alpha."))
        self.addCleanup(resume.set)
        self.http.side_effect = process
        self.app.settings.set("delivery_mode", "auto")
        self.window.selection.once = "strict"
        self.app._submit_input("selection", self.context)
        self.assertTrue(entered.wait(2))
        self.app.settings.set("app_exclusions", ["notepad.exe"])
        self.app._profiles_changed()
        resume.set()
        self.wait_jobs()
        row, = self.app.history.page()
        self.assertEqual((row["original"], row["text"], row["delivery"]), ("alpha", "alpha.", "skipped"))
        self.target.deliver.assert_not_called()

    def test_saved_shortcuts_restore_through_dialog_and_survive_restart(self):
        from input_ui import ShortcutDialog
        from settings import SettingsStore
        keys = self.app.hotkey
        keys.backend = Mock()
        keys.backend.down.return_value = False
        keys.start()
        self.addCleanup(keys.stop)
        original = dict(keys.bindings)
        modified = dict(original, toggle="ctrl+alt+f11")
        self.assertEqual(self.app._configure_shortcuts(modified), "")
        state = SettingsStore(self.app.history)
        self.assertEqual(state.get("input_hotkeys"), modified)
        self.assertEqual(state.get("previous_hotkeys"), original)
        dialog = ShortcutDialog(self.window)
        dialog.restore(state.get("previous_hotkeys"))
        dialog.save()
        reopened = SettingsStore(self.app.history)
        self.assertEqual(reopened.get("input_hotkeys")["toggle"], original["toggle"])
        self.assertEqual(reopened.get("previous_hotkeys"), modified)

    def test_input_page_follows_all_four_locales_and_three_themes(self):
        from i18n import tr
        self.window.navigate("Input workspace")
        for lang in ("uk","pt_BR","ru","en"):
            self.window.locale_combo.setCurrentIndex(self.window.locale_combo.findData(lang))
            self.assertEqual(self.window.manual_text.accessibleName(), tr("Manual editor"))
            self.assertEqual(self.window.commands["Preview clipboard"].text(), tr("Preview clipboard"))
            if lang != "en":
                self.assertNotEqual(tr("Preview clipboard"), "Preview clipboard")
        for theme in ("dark","light","system"):
            self.window.theme_combo.setCurrentIndex(self.window.theme_combo.findData(theme))
            self.assertEqual(self.app.settings.get("theme"), theme)
            self.assertTrue(self.window.manual_text.tabChangesFocus())

    def test_explicit_clipboard_timeout_fails_closed(self):
        from clipboard_input import read_plain_clipboard
        with patch("subprocess.run", side_effect=subprocess.TimeoutExpired("fixture", 1.5)) as helper:
            self.assertIsNone(read_plain_clipboard(27, ()))
            self.assertEqual(helper.call_args.kwargs["timeout"], 1.5)
            helper.reset_mock()
            self.assertIsNone(read_plain_clipboard(0, ()))
            helper.assert_not_called()
