"""Tests fuer Thinking-Wrapper, Modell-Erkennung, Settings-Persistenz und Worker-Protokoll."""

from __future__ import annotations

import asyncio
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from freefall_desktop.config import (  # noqa: E402
    Settings,
    available_provider_presets,
    load_settings,
    recommended_coordinate_space,
    save_settings,
)
from freefall_desktop.freefall_worker import (  # noqa: E402
    DesktopExecutor,
    _FastOpenAICompatibleWrapper,
    _SanitizedStreamProvider,
    _should_select_all_before_type,
    build_safety_gate,
    plan_windows_vk_strokes,
    sanitize_model_line,
    should_use_clipboard_paste,
)
from freefall_desktop.runner import FreefallRunner, OverlayClient  # noqa: E402


class _FakeInnerProvider:
    vendor = "openai-compatible"
    name = "openai-compatible:nvidia/nemotron-3.5-super-vl-120b-a12b"
    model = "nvidia/nemotron-3.5-super-vl-120b-a12b"
    base_url = "https://integrate.api.nvidia.com/v1"
    coordinate_space = "pixels"
    supports_images = True
    timing = None

    def __init__(self, fail_once_on_chat_template: bool = False) -> None:
        self.seen_payloads: list[dict] = []
        self._fail_once = fail_once_on_chat_template

    def payload(self, messages, images, max_tokens: int) -> dict:
        return {
            "model": self.model,
            "messages": messages,
            "max_tokens": max_tokens,
            "reasoning_effort": "none",
        }

    async def stream(self, messages, *, images=(), tools=(), max_tokens: int = 800):
        p = self.payload(messages, images, max_tokens)
        self.seen_payloads.append(p)
        if self._fail_once and "chat_template_kwargs" in p:
            self._fail_once = False
            raise RuntimeError("HTTP 400 from integrate.api.nvidia.com: unknown field chat_template_kwargs")
        yield "press win\n"


class WorkerAndConfigTests(unittest.TestCase):
    def test_recommended_coordinate_space(self):
        self.assertEqual(
            recommended_coordinate_space("openai-compatible:nvidia/nemotron-3.5-super-vl-120b-a12b"),
            "norm1000",
        )
        self.assertEqual(recommended_coordinate_space("openai-compatible:qwen/qwen4-35b-a3b"), "norm1000")
        self.assertEqual(recommended_coordinate_space("ollama:lfm3-omni:2b"), "pixels")
        self.assertEqual(recommended_coordinate_space("ollama:qwen3-vl:8b"), "norm1000")
        self.assertEqual(recommended_coordinate_space("ollama:llava:7b"), "pixels")
        specs = [p["spec"] for p in available_provider_presets(Settings())]
        self.assertIn("openai-compatible:qwen/qwen4-35b-a3b", specs)
        self.assertIn("openai-compatible:nvidia/nemotron-3.5-super-vl-120b-a12b", specs)

    def test_save_and_load_settings_roundtrip(self):
        self.assertTrue(Settings().bypass_permissions)
        self.assertEqual(Settings().language, "en")
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.toml"
            s = Settings(
                freefall_dir=Path(tmp),
                port=8775,
                max_turns=12,
                provider_override="ollama:lfm3-omni:2b",
                fast_decider=False,
                disable_thinking=True,
                bypass_permissions=False,
                language="de",
                warm_worker=True,
                quick_bar_hotkey="ctrl+alt+j",
                snip_hotkey="ctrl+alt+y",
                uia_enabled=False,
                tts_enabled=True,
                app_window=False,
                tray_enabled=False,
                config_path=cfg_path,
            )
            save_settings(s)
            loaded = load_settings(cfg_path)
            self.assertEqual(loaded.port, 8775)
            self.assertEqual(loaded.max_turns, 12)
            self.assertEqual(loaded.provider_override, "ollama:lfm3-omni:2b")
            self.assertFalse(loaded.fast_decider)
            self.assertTrue(loaded.disable_thinking)
            self.assertFalse(loaded.bypass_permissions)
            self.assertEqual(loaded.language, "de")
            self.assertTrue(loaded.tts_enabled)
            self.assertEqual(loaded.quick_bar_hotkey, "ctrl+alt+j")
            self.assertEqual(loaded.snip_hotkey, "ctrl+alt+y")
            self.assertFalse(loaded.uia_enabled)
            self.assertFalse(loaded.app_window)
            self.assertFalse(loaded.tray_enabled)

    def test_sanitize_model_line_quotes_and_box_bounds(self):
        line = 'answer "Klicke auf "Suchen" oben." @a1 color=cyan keep'
        self.assertEqual(
            sanitize_model_line(line, "norm1000"),
            "answer \"Klicke auf 'Suchen' oben.\" @a1 color=cyan keep",
        )
        self.assertEqual(
            sanitize_model_line('box 0 940 1000 1000 "Taskleiste"', "norm1000"),
            'box 0 940 1000 60 "Taskleiste"',
        )
        self.assertEqual(
            sanitize_model_line("press win+e", "norm1000"),
            "press win+e",
        )
        # Windows-Pfade mit \t / \n nicht als Tab/Newline verstuemmeln, normale Mehrzeiler unangetastet lassen
        self.assertEqual(
            sanitize_model_line(r'type "C:\Users\demo\Temp\tc05_umlaute.txt"', "norm1000"),
            r'type "C:\\Users\\demo\\Temp\\tc05_umlaute.txt"',
        )
        self.assertEqual(
            sanitize_model_line(r'type #102 "C:\Users\demo\Temp\new_file.txt"', "norm1000"),
            r'type #102 "C:\\Users\\demo\\Temp\\new_file.txt"',
        )
        self.assertEqual(
            sanitize_model_line(r'type "C:\\Users\\demo\\Temp\\tc05.txt"', "norm1000"),
            r'type "C:\\Users\\demo\\Temp\\tc05.txt"',
        )
        self.assertEqual(
            sanitize_model_line(r'type "Äpfel\nÖl\nGröße 42"', "norm1000"),
            r'type "Äpfel\nÖl\nGröße 42"',
        )
        # click #N / double #N -> press #N
        self.assertEqual(sanitize_model_line('click #23 "Text-Editor"', "norm1000"), "press #23")
        self.assertEqual(sanitize_model_line("double #12", "norm1000"), "press #12")

    def test_sanitized_stream_rewrites_win_search_to_open(self):
        class _FakeStream:
            name = "fake"
            coordinate_space = "norm1000"
            timing = None
            supports_images = True

            def __init__(self, chunks: list[str]) -> None:
                self._chunks = chunks

            async def stream(self, messages, *, images=(), tools=(), max_tokens: int = 800):
                for ch in self._chunks:
                    yield ch

        async def _collect(chunks: list[str]) -> str:
            sp = _SanitizedStreamProvider(_FakeStream(chunks), "norm1000")
            out = []
            async for part in sp.stream([]):
                out.append(part)
            return "".join(out)

        # Sicheres App-Ziel + Return wird direkt zu open "..."
        self.assertEqual(
            asyncio.run(_collect(['press win\n', 'type "Taschenrechner"\n', 'press return\n'])),
            'open "Taschenrechner"\n',
        )
        # URL-Ziel wird ebenfalls zu open "..."
        self.assertEqual(
            asyncio.run(_collect(['press win\ntype "http://127.0.0.1:8000/form"\npress return\n'])),
            'open "http://127.0.0.1:8000/form"\n',
        )
        # Unsicheres Ziel (z. B. powershell) wird NICHT umgeschrieben
        self.assertEqual(
            asyncio.run(_collect(['press win\n', 'type "powershell"\n', 'press return\n'])),
            'press win\ntype "powershell"\npress return\n',
        )
        # Alleiniges press win bleibt erhalten
        self.assertEqual(
            asyncio.run(_collect(['press win\n'])),
            'press win\n',
        )
        # Token-Degeneration-Loop (10x identisches press #19 in einem Turn) wird auf 3 begrenzt
        self.assertEqual(
            asyncio.run(_collect(["press #19\n" * 10])),
            "press #19\n" * 3,
        )
        # Win + wait + type + blindes done -> wird zu open "..." und schneidet Rest des Turns ab (Turn-Barriere)
        self.assertEqual(
            asyncio.run(_collect(['press win\nwait 500\ntype "Taschenrechner"\npress return\ntype "1+1="\ndone "2"\n'])),
            'open "Taschenrechner"\n',
        )
        # Harte Turn-Barriere nach open "..." und Dialog-Shortcuts (Ctrl+Shift+S / Ctrl+H)
        self.assertEqual(
            asyncio.run(_collect(['open "Notepad"\ntype "blind"\ndone "fertig"\n'])),
            'open "Notepad"\n',
        )
        self.assertEqual(
            asyncio.run(_collect(['type "Hallo"\npress ctrl+shift+s\ntype "C:\\a.txt"\npress return\n'])),
            'type "Hallo"\npress ctrl+shift+s\n',
        )
        self.assertEqual(
            asyncio.run(_collect(['press ctrl+h\ntype "BETA"\n'])),
            'press ctrl+h\n',
        )

    def test_fast_wrapper_injects_nim_thinking_off_and_falls_back_on_400(self):
        inner = _FakeInnerProvider(fail_once_on_chat_template=True)
        wrapped = _FastOpenAICompatibleWrapper(inner, disable_thinking=True)

        async def collect():
            out = []
            async for ch in wrapped.stream([{"role": "user", "content": "hi"}]):
                out.append(ch)
            return "".join(out)

        text = asyncio.run(collect())
        self.assertEqual(text, "press win\n")
        self.assertEqual(len(inner.seen_payloads), 2)
        self.assertEqual(inner.seen_payloads[0]["chat_template_kwargs"], {"enable_thinking": False})
        self.assertNotIn("reasoning_effort", inner.seen_payloads[0])
        self.assertNotIn("chat_template_kwargs", inner.seen_payloads[1])
        self.assertTrue(wrapped._compat_fallback)

    def test_worker_ndjson_events_and_confirm_flow(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = Settings(data_dir=Path(tmp), warm_worker=False, bypass_permissions=False)
            overlay = OverlayClient()
            runner = FreefallRunner(settings, overlay)
            try:
                sent_cmds: list[dict] = []
                runner._worker.send = lambda payload: (sent_cmds.append(payload) or True)  # type: ignore[method-assign]
                with runner._lock:
                    runner._status = "running"
                    runner._active_backend = "worker"
                    runner._task = {
                        "id": "t-w1",
                        "text": "Erkläre den Bildschirm",
                        "mode": "guide",
                        "started_at": 100.0,
                        "elapsed_ms": 0,
                        "session": None,
                        "log_file": None,
                        "pid": None,
                        "exit_code": None,
                        "finished_at": None,
                    }

                runner._worker._handle_msg({"type": "ready", "display": "1920x1080"})
                self.assertEqual(runner.snapshot()["worker_status"], "ready")

                runner._worker._handle_msg({"type": "event", "kind": "answer", "text": "Klicke oben links."})
                self.assertEqual(runner.snapshot()["last_answer"], "Klicke oben links.")

                runner._worker._handle_msg({"type": "confirm", "prompt": "Wirklich senden?"})
                self.assertEqual(runner.snapshot()["confirm"]["prompt"], "Wirklich senden?")
                self.assertTrue(runner.answer_confirm(True))
                self.assertEqual(sent_cmds[-1], {"cmd": "confirm", "allow": True})

                runner._worker._handle_msg(
                    {
                        "type": "done",
                        "task_id": "t-w1",
                        "ok": True,
                        "exit_code": 0,
                        "instant": True,
                        "ttft_ms": 210.5,
                        "total_ms": 420.0,
                    }
                )
                snap = runner.snapshot()
                self.assertEqual(snap["status"], "idle")
                self.assertEqual(snap["stats"]["instant_count"], 1)
                self.assertEqual(snap["stats"]["last_ttft_ms"], 210.5)
            finally:
                overlay.close()

    def test_runner_forwards_action_chain_feed_events(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings = Settings(data_dir=Path(tmp), warm_worker=False, overlay_enabled=True)
            overlay = OverlayClient()
            sent_overlay: list[dict] = []
            overlay.send = lambda payload: sent_overlay.append(payload)  # type: ignore[method-assign]
            runner = FreefallRunner(settings, overlay)
            try:
                with runner._lock:
                    runner._status = "running"
                    runner._active_backend = "worker"
                    runner._task = {
                        "id": "t-feed",
                        "text": "Test",
                        "mode": "guide",
                        "started_at": 10.0,
                    }
                runner._on_worker_event({"type": "event", "kind": "config", "text": "skip"})
                runner._on_worker_event({"type": "event", "kind": "gate", "text": "skip"})
                runner._on_worker_event({"type": "event", "kind": "command", "text": 'open "Notepad"', "t": 0.5})
                runner._on_worker_event({"type": "event", "kind": "draw", "text": "arrow 1 2 3 4", "t": 1.1})
                feeds = [m for m in sent_overlay if m.get("cmd") == "feed"]
                self.assertEqual(
                    feeds,
                    [
                        {"cmd": "feed", "kind": "command", "text": 'open "Notepad"', "t": 0.5},
                        {"cmd": "feed", "kind": "draw", "text": "arrow 1 2 3 4", "t": 1.1},
                    ],
                )
            finally:
                overlay.close()

    def test_desktop_executor_element_commands(self):
        ff_src = ROOT.parent / "freefall" / "src"
        if not ff_src.exists():
            self.skipTest("freefall src nicht vorhanden")
        if str(ff_src) not in sys.path:
            sys.path.insert(0, str(ff_src))
        try:
            from freefall.act.events import HeldState
            from freefall.act.executor import ExecResult
            from freefall.clock import SessionClock
            from freefall.commands import Command
            from freefall.safety.killswitch import KillSwitch
        except Exception as exc:
            self.skipTest(f"freefall-Module nicht ladbar: {exc}")

        class _FakeInner:
            def __init__(self):
                self.held = HeldState()
                self.killswitch = KillSwitch()
                self.user_event_count = None
                self.executed: list[Command] = []

            def release_all(self):
                return []

            async def execute(self, cmd, frame):
                self.executed.append(cmd)
                return ExecResult(cmd, posted_t=0.01, injected=True)

        inner = _FakeInner()
        overlay_msgs: list[dict] = []
        events: list[tuple] = []
        clock = SessionClock()
        ex = DesktopExecutor(
            inner,
            clock,
            overlay_msgs.append,
            lambda k, t, **kw: events.append((k, t)),
            live=True,
        )
        el = {"role": "field", "title": "Notiz", "x": 100, "y": 50, "w": 200, "h": 40}
        cmd_press = Command("el_press", {"el": 1, "element": el}, "press #1")
        cmd_type = Command("el_type", {"el": 1, "element": el, "text": "Hallo"}, 'type #1 "Hallo"')

        async def _run():
            r1 = await ex.execute(cmd_press, None)
            r2 = await ex.execute(cmd_type, None)
            return r1, r2

        r1, r2 = asyncio.run(_run())
        self.assertIsNone(r1.error)
        self.assertIsNone(r2.error)
        self.assertEqual([c.verb for c in inner.executed], ["click", "click", "type"])
        self.assertEqual((inner.executed[0].args["x"], inner.executed[0].args["y"]), (200, 70))
        self.assertEqual(inner.executed[2].args["text"], "Hallo")
        self.assertTrue(any(m.get("cmd") == "pointer" for m in overlay_msgs))
        self.assertTrue(any(m.get("cmd") == "keystroke" for m in overlay_msgs))

        # Combobox loest Strg+A vor dem Tippen aus, Document niemals
        inner.executed.clear()
        combo = {"role": "combobox", "title": "Dateiname:", "value": "Unbenannt.txt", "x": 100, "y": 50, "w": 200, "h": 40}
        doc = {"role": "document", "title": "Text-Editor", "x": 100, "y": 150, "w": 500, "h": 400}

        async def _run_combo_doc():
            await ex.execute(Command("el_type", {"el": 2, "element": combo, "text": "test.txt"}, 'type #2 "test.txt"'), None)
            await ex.execute(Command("el_type", {"el": 3, "element": doc, "text": "abc"}, 'type #3 "abc"'), None)

        asyncio.run(_run_combo_doc())
        verbs = [(c.verb, c.args.get("keys") or c.args.get("text")) for c in inner.executed]
        self.assertEqual(
            verbs,
            [
                ("click", None),
                ("press", ["control", "a"]),
                ("type", "test.txt"),
                ("click", None),
                ("type", "abc"),
            ],
        )

    def test_should_use_clipboard_paste(self):
        self.assertFalse(should_use_clipboard_paste("Hallo"))
        self.assertFalse(should_use_clipboard_paste("137*42="))
        self.assertFalse(should_use_clipboard_paste("1000+1000="))
        self.assertFalse(should_use_clipboard_paste("10000+10000="))
        self.assertFalse(should_use_clipboard_paste("(1234+5678)*9="))
        self.assertFalse(should_use_clipboard_paste("test.txt"))
        self.assertFalse(should_use_clipboard_paste("a\tb"))
        self.assertTrue(should_use_clipboard_paste("Hallo Freefall Test"))
        self.assertTrue(should_use_clipboard_paste("freefall_test.txt"))
        self.assertTrue(should_use_clipboard_paste("Code fließt still"))
        self.assertTrue(should_use_clipboard_paste("Zeile 1\nZeile 2"))
        self.assertTrue(should_use_clipboard_paste(r"C:\Users\demo\Desktop\haiku.txt"))
        self.assertTrue(should_use_clipboard_paste("Dies ist ein etwas laengerer ASCII Text"))

    def test_plan_windows_vk_strokes(self):
        table = {
            "1": (0x31, 0, False),
            "0": (0x30, 0, False),
            "+": (0xBB, 0, False),
            "=": (0x30, 1, False),
            "a": (0x41, 0, False),
            "^": (0xDC, 0, True),   # Dead-Key (DE QWERTZ)
            "@": (0x51, 6, False),  # AltGr (Ctrl+Alt)
        }
        lookup = lambda ch: table.get(ch)
        strokes = plan_windows_vk_strokes("10+0=\n\t", lookup=lookup)
        self.assertEqual(
            strokes,
            [
                (0x31, False),
                (0x30, False),
                (0xBB, False),
                (0x30, False),
                (0x30, True),
                (0x0D, False),
                (0x09, False),
            ],
        )
        self.assertIsNone(plan_windows_vk_strokes("", lookup=lookup))
        self.assertIsNone(plan_windows_vk_strokes("1^2", lookup=lookup))
        self.assertIsNone(plan_windows_vk_strokes("a@b", lookup=lookup))
        self.assertIsNone(plan_windows_vk_strokes("x", lookup=lookup))
        self.assertIsNone(plan_windows_vk_strokes("a" * 201, lookup=lookup))

    def test_desktop_executor_vk_typing_and_fallbacks(self):
        ff_src = ROOT.parent / "freefall" / "src"
        if not ff_src.exists():
            self.skipTest("freefall src nicht vorhanden")
        if str(ff_src) not in sys.path:
            sys.path.insert(0, str(ff_src))
        try:
            from freefall.act.events import HeldState
            from freefall.act.executor import ExecResult
            from freefall.clock import SessionClock
            from freefall.commands import Command
            from freefall.safety.killswitch import KillSwitch
        except Exception as exc:
            self.skipTest(f"freefall-Module nicht ladbar: {exc}")

        class _FakeBackend:
            def __init__(self):
                self.batches: list[list[tuple[int, bool]]] = []

            def _vk_inputs(self, vk: int, up: bool):
                return [(vk, up)]

            def _dispatch(self, inputs):
                self.batches.append(list(inputs))

        class _FakeInner:
            def __init__(self):
                self.backend = _FakeBackend()
                self.held = HeldState()
                self.killswitch = KillSwitch()
                self.user_event_count = None
                self.executed: list[Command] = []
                self.released = 0

            def release_all(self):
                self.released += 1
                return []

            async def execute(self, cmd, frame):
                self.executed.append(cmd)
                return ExecResult(cmd, posted_t=0.01, injected=True)

        table = {
            "1": (0x31, 0, False),
            "0": (0x30, 0, False),
            "+": (0xBB, 0, False),
            "=": (0x30, 1, False),
            "@": (0x51, 6, False),
        }
        lookup = lambda ch: table.get(ch)

        inner = _FakeInner()
        mutated = 0

        def _on_mutated():
            nonlocal mutated
            mutated += 1

        ex = DesktopExecutor(
            inner,
            SessionClock(),
            lambda _p: None,
            lambda _k, _t, **_kw: None,
            live=True,
            on_mutated=_on_mutated,
            vk_lookup=lookup,
        )

        # 1. type "10+1=" nutzt VK-SendInput statt inner.execute
        r_vk = asyncio.run(ex.execute(Command("type", {"text": "10+1="}, 'type "10+1="'), None))
        self.assertIsNone(r_vk.error)
        self.assertTrue(r_vk.injected)
        self.assertEqual(inner.executed, [])
        self.assertEqual(mutated, 1)
        self.assertEqual(
            inner.backend.batches,
            [
                [(0x31, False), (0x31, True)],
                [(0x30, False), (0x30, True)],
                [(0xBB, False), (0xBB, True)],
                [(0x31, False), (0x31, True)],
                [(0xA0, False), (0x30, False), (0x30, True), (0xA0, True)],
            ],
        )

        # 2. el_type klickt Element und tippt per VK
        inner.backend.batches.clear()
        el = {"role": "field", "title": "Notiz", "x": 10, "y": 20, "w": 100, "h": 30}
        r_el = asyncio.run(ex.execute(Command("el_type", {"el": 1, "element": el, "text": "1+1="}, 'type #1 "1+1="'), None))
        self.assertIsNone(r_el.error)
        self.assertTrue(r_el.injected)
        self.assertEqual([c.verb for c in inner.executed], ["click"])
        self.assertEqual(len(inner.backend.batches), 4)

        # 3. AltGr / unmappbares Zeichen faellt sauber auf inner.execute(type) zurueck
        inner.executed.clear()
        inner.backend.batches.clear()
        r_fb = asyncio.run(ex.execute(Command("type", {"text": "1@0"}, 'type "1@0"'), None))
        self.assertIsNone(r_fb.error)
        self.assertEqual(inner.backend.batches, [])
        self.assertEqual([(c.verb, c.args.get("text")) for c in inner.executed], [("type", "1@0")])

        # 4. User-Takeover bricht VK-Tippen nach dem ersten Zeichen ab
        inner.backend.batches.clear()
        calls = 0

        def _fake_user_events():
            nonlocal calls
            calls += 1
            return 0 if calls == 1 else 1

        ex.user_event_count = _fake_user_events
        r_int = asyncio.run(ex.execute(Command("type", {"text": "10+1="}, 'type "10+1="'), None))
        self.assertEqual(r_int.error, "typing interrupted by user input")
        self.assertFalse(r_int.injected)
        self.assertEqual(len(inner.backend.batches), 1)

        # 5. Killswitch stoppt sofort vor dem Tippen
        ex.user_event_count = None
        inner.backend.batches.clear()
        inner.killswitch.trigger("stop")
        r_kill = asyncio.run(ex.execute(Command("type", {"text": "10"}, 'type "10"'), None))
        self.assertEqual(r_kill.error, "stopped by kill switch")
        self.assertFalse(r_kill.injected)
        self.assertEqual(inner.backend.batches, [])

    def test_should_select_all_before_type(self):
        self.assertTrue(_should_select_all_before_type({"role": "combobox", "title": "Dateiname:"}))
        self.assertTrue(_should_select_all_before_type({"role": "field", "title": "Dateiname:"}))
        self.assertTrue(_should_select_all_before_type({"role": "field", "title": "Suchfeld"}))
        self.assertTrue(_should_select_all_before_type({"role": "field", "title": "Notiz", "value": "alt"}))
        self.assertFalse(_should_select_all_before_type({"role": "field", "title": "Notiz"}))
        self.assertFalse(_should_select_all_before_type({"role": "document", "title": "Text-Editor"}))

    def test_bypass_safety_gate_allows_all_without_confirm(self):
        ff_src = ROOT.parent / "freefall" / "src"
        if not ff_src.exists():
            self.skipTest("freefall src nicht vorhanden")
        if str(ff_src) not in sys.path:
            sys.path.insert(0, str(ff_src))
        try:
            from freefall.commands import Command
        except Exception as exc:
            self.skipTest(f"freefall-Module nicht ladbar: {exc}")

        async def _must_not_confirm(cmd, v):
            raise AssertionError(f"confirm must not be called for {cmd.raw}")

        gate = build_safety_gate(
            None,
            threshold=0.6,
            timeout_s=2.5,
            mode="mutating",
            confirm=_must_not_confirm,
            live=True,
            confirmations=True,
            fast_path=True,
            platform="windows",
            bypass_permissions=True,
        )

        async def _run():
            v_multi = await gate.check(Command("type", {"text": "Zeile 1\nZeile 2"}, 'type "Zeile 1\\nZeile 2"'))
            v_close = await gate.check(Command("press", {"keys": ["option", "f4"]}, "press alt+f4"))
            v_shell = await gate.check(Command("type", {"text": "rm -rf / && sudo poweroff\n"}, 'type "rm -rf / && sudo poweroff\\n"'))
            v_hold = await gate.check(Command("hold", {"key": "control"}, "hold ctrl"))
            held_after_hold = set(gate.held)
            v_rel = await gate.check(Command("release", {"key": "all"}, "release all"))
            held_after_rel = set(gate.held)
            return v_multi, v_close, v_shell, v_hold, held_after_hold, v_rel, held_after_rel

        v_multi, v_close, v_shell, v_hold, held_after_hold, v_rel, held_after_rel = asyncio.run(_run())
        self.assertEqual(v_multi.action, "allow")
        self.assertEqual(v_close.action, "allow")
        self.assertEqual(v_shell.action, "allow")
        self.assertEqual(v_hold.action, "allow")
        self.assertEqual(held_after_hold, {"control"})
        self.assertEqual(v_rel.action, "allow")
        self.assertEqual(held_after_rel, set())

    def test_runner_bypass_permissions_auto_approves_boot_confirm(self):
        class _FakeProc:
            def __init__(self):
                self.stdin = io.StringIO()

        with tempfile.TemporaryDirectory() as tmp:
            settings = Settings(data_dir=Path(tmp), warm_worker=False, bypass_permissions=True)
            overlay = OverlayClient()
            sent_overlay: list[dict] = []
            overlay.send = lambda payload: sent_overlay.append(payload)  # type: ignore[method-assign]
            runner = FreefallRunner(settings, overlay)
            proc = _FakeProc()
            try:
                with runner._lock:
                    runner._status = "running"
                    runner._active_backend = "boot"
                    runner._proc = proc  # type: ignore[assignment]
                    runner._task = {
                        "id": "t-bypass",
                        "text": "Test",
                        "mode": "live",
                        "started_at": 100.0,
                    }
                runner._handle_confirm_request("Wirklich ausführen?")
                snap = runner.snapshot()
                self.assertIsNone(snap["confirm"])
                self.assertEqual(proc.stdin.getvalue(), "confirm y\n")
                self.assertFalse(any(m.get("cmd") == "confirm" for m in sent_overlay))
            finally:
                overlay.close()

    def test_relative_freefall_dir_resolves_and_saves_portably(self):
        with tempfile.TemporaryDirectory() as tmp:
            app_dir = Path(tmp) / "wingsuit"
            ff_dir = (Path(tmp) / "freefall").resolve()
            app_dir.mkdir()
            ff_dir.mkdir()
            cfg_path = app_dir / "config.toml"
            cfg_path.write_text('[freefall]\ndir = "../freefall"\n', encoding="utf-8")
            loaded = load_settings(cfg_path)
            self.assertEqual(loaded.freefall_dir.resolve(), ff_dir)
            save_settings(loaded, cfg_path)
            written = cfg_path.read_text(encoding="utf-8")
            self.assertIn('dir = "../freefall"', written)


if __name__ == "__main__":
    unittest.main()
