import copy
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from agentsoneq import config as cfgmod
from agentsoneq import agentinfo, coord, hooks, marks, merge, theme, tick
from agentsoneq.tools import vcs_status
from agentsoneq.collect import (Card, State, Workspace, classify, common_dir, compile_any, message_tail,
                                  project_for_path)
from agentsoneq.tree import list_dir, preview
from agentsoneq.util import age, counts_text


class Classify(unittest.TestCase):
    def test_blocked_or_dialog_needs_you(self):
        self.assertEqual(classify("blocked", False), "attention")
        self.assertEqual(classify("idle", True), "attention")
        self.assertEqual(classify("working", True), "attention")

    def test_working_and_idle(self):
        self.assertEqual(classify("working", False), "working")
        self.assertEqual(classify("idle", False), "idle")
        self.assertEqual(classify("done", False), "idle")
        self.assertEqual(classify(None, False), "idle")

    def test_a_background_job_says_for_how_long_once_it_has_run_long(self):
        from agentsoneq.collect import waiting_note
        self.assertEqual(waiting_note(120), "⏳ background job running (agent is waiting for it)")
        self.assertEqual(waiting_note(23 * 3600 + 36 * 60), "⏳ background job running for 23 h 36 min (agent is waiting for it)")


SCREEN = """\
⏺ Done. Both checks passed.

  Decision: what should force a re-run after an upgrade?

  A. Every new build.
  B. Leave it.

  Reply A, B or C.

✻ Churned for 24s · done 8:41 PM

※ recap: Fixed and committed. Next step is your decision: should a new build invalidate old results? Reply A, B or C.
                                                                                   210964 tokens
────────────────────────────────────────────────────────────
❯
────────────────────────────────────────────────────────────
  [Opus] proj
  ⏵⏵ auto mode on (shift+tab to cycle)
"""


class Questions(unittest.TestCase):
    def test_the_hint_above_the_input_box_is_not_the_agents_question(self):
        screen = ("⏺ The report is corrected.\n\n  The server row can stay as it is.\n\n✻ Cogitated for 26s\n\n"
                  + " " * 120 + "new task? /clear to save 187.3k tokens\n" + "─" * 60 + "\n❯\n" + "─" * 60 + "\n  [Opus] proj\n")
        q = compile_any(cfgmod.DEFAULTS["detect"]["question_patterns"])
        from agentsoneq.collect import request_line
        self.assertEqual(request_line(message_tail(screen, 8), q, None), ("", False))
        self.assertIn("The server row can stay as it is.", message_tail(screen, 8))

    def test_tail_is_the_message_above_the_input_box(self):
        tail = message_tail(SCREEN, 4)
        self.assertNotIn("❯", tail)
        self.assertNotIn("auto mode", tail)
        self.assertNotIn("Churned", tail)
        self.assertIn("Reply A, B or C.", tail)

    def test_question_at_the_end_is_found_and_a_plain_report_is_not(self):
        q = compile_any(cfgmod.DEFAULTS["detect"]["question_patterns"])
        self.assertTrue(any(q.search(ln) for ln in message_tail(SCREEN).splitlines()))
        done = SCREEN.replace("should a new build invalidate old results? Reply A, B or C.", "nothing left to do.").replace(
            "Decision: what should force a re-run after an upgrade?", "Summary of the change.")
        self.assertFalse(any(q.search(ln) for ln in message_tail(done).splitlines()))
        self.assertFalse(q.search("see https://example.com/page?x=1 for details"))
        self.assertTrue(q.search('He asked "really?"'))
        self.assertTrue(q.search("**Shall I do it?**"))


class Offers(unittest.TestCase):
    def test_a_turn_that_ends_with_an_offer_is_a_request(self):
        from agentsoneq.collect import request_line
        d = cfgmod.DEFAULTS["detect"]
        q, o = compile_any(d["question_patterns"]), compile_any(d["offer_patterns"])
        tail = "The tests pass.\nI recommend the simple variant first. If you want the slider now, I will draw it before the test."
        self.assertEqual(request_line(tail, q, o), ("If you want the slider now, I will draw it before the test.", True))
        self.assertEqual(request_line("All done.\nShould a new build invalidate results? Reply A or B.", q, o),
                         ("Should a new build invalidate results?", False))
        self.assertEqual(request_line("Fixed the parser.\nThe tests pass and the log is updated.", q, o), ("", False))
        self.assertEqual(request_line(tail, q, None), ("", False))


class Turns(unittest.TestCase):
    """The agent reports the end of its turn itself (Stop hook); the board reads that instead of the screen."""

    def test_stop_records_the_final_message_and_a_prompt_clears_it(self):
        from agentsoneq import hooks
        from agentsoneq.collect import reported_tail, request_line
        cfg = cfgmod.load(Path("/nonexistent"))
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"XDG_STATE_HOME": d, "HERDR_PANE_ID": "w1:p1"}), \
                mock.patch.object(hooks, "herdr_name", return_value="a"):
            hooks.handle(cfg, {"hook_event_name": "Stop", "session_id": "s1", "cwd": d,
                               "last_assistant_message": "Rebuilt the dashboard.\n\nTell me what is missing. If you want the slider now, I will draw it."})
            rec = marks.read_json("turns.json")["w1:p1"]
            self.assertEqual((rec["state"], rec["session"]), ("over", "s1"))
            q, o = (compile_any(cfgmod.DEFAULTS["detect"][k]) for k in ("question_patterns", "offer_patterns"))
            self.assertEqual(request_line(reported_tail(rec), q, o), ("If you want the slider now, I will draw it.", True))
            hooks.handle(cfg, {"hook_event_name": "Notification", "session_id": "s1", "cwd": d,
                               "notification_type": "permission_prompt", "message": "Claude needs your permission to use Bash"})
            self.assertEqual(marks.read_json("turns.json")["w1:p1"]["need"], "permission_prompt")
            hooks.handle(cfg, {"hook_event_name": "UserPromptSubmit", "session_id": "s1", "cwd": d, "prompt": "go on"})
            rec = marks.read_json("turns.json")["w1:p1"]
            self.assertEqual((rec["state"], rec["need"], reported_tail(rec)), ("working", "", ""))
            hooks.handle(cfg, {"hook_event_name": "SessionEnd", "session_id": "s1", "cwd": d})
            self.assertEqual(marks.read_json("turns.json"), {})

    def test_a_question_the_agent_only_quotes_is_not_its_question(self):
        from agentsoneq.collect import reported_tail, request_line
        q, o = (compile_any(cfgmod.DEFAULTS["detect"][k]) for k in ("question_patterns", "offer_patterns"))
        ask = lambda msg: request_line(reported_tail({"state": "over", "msg": msg}), q, o)
        self.assertEqual(ask("The other agent would now see:\n\n> its last message began: «SSH works. Shall I start?»\n\nBoth are live."), ("", False))
        self.assertEqual(ask("It prints:\n\n```\nContinue? [y/N]\n```\n\nDone."), ("", False))
        self.assertEqual(ask("end of a long listing\n```\n\nWhich one?"), ("Which one?", False))   # cut inside a code block
        self.assertEqual(ask("Its prompt «try it?» no longer replaces the task."), ("", False))
        self.assertEqual(ask('The agent asked "Shall I start?" and I told it to wait.'), ("", False))
        self.assertEqual(ask("My question: «Which mesh?»"), ("«Which mesh?", False))   # quoted, but it ends the line


class HookSetup(unittest.TestCase):
    def test_an_agent_started_without_our_hooks_gets_them_as_an_argument(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"XDG_STATE_HOME": d}), \
                mock.patch.object(agentinfo, "HOME", Path(d) / "home"):
            proj = Path(d) / "proj"
            proj.mkdir()
            self.assertFalse(hooks.reporting(str(proj)))
            args = hooks.start_args("claude", str(proj))
            self.assertEqual(args[:2], ["--", "--settings"])
            self.assertIn("Stop", json.loads(Path(args[2]).read_text())["hooks"])
            self.assertEqual(hooks.start_args("codex", str(proj)), [])
            hooks.install(Path(d) / "home" / ".claude" / "settings.json")   # once, at user level
            self.assertTrue(hooks.reporting(str(proj)))
            self.assertEqual(hooks.start_args("claude", str(proj)), [])


class Projects(unittest.TestCase):
    def test_deepest_directory_wins(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "a" / "b" / "c").mkdir(parents=True)
            dirs = {"outer": str(Path(d) / "a"), "inner": str(Path(d) / "a" / "b")}
            self.assertEqual(project_for_path(str(Path(d) / "a" / "b" / "c"), dirs), "inner")
            self.assertEqual(project_for_path(str(Path(d) / "a"), dirs), "outer")
            self.assertIsNone(project_for_path(d, dirs))
            self.assertIsNone(project_for_path("", dirs))

    def test_common_dir(self):
        self.assertEqual(common_dir(["/x", "/y", "/x", ""]), "/x")
        self.assertEqual(common_dir([]), "")


class Config(unittest.TestCase):
    def test_defaults_without_file(self):
        cfg = cfgmod.load(Path("/nonexistent/config.toml"))
        self.assertEqual(cfg["files"]["open_with"], "split")

    def test_merge_and_groups(self):
        with tempfile.NamedTemporaryFile("w", suffix=".toml", delete=False) as fh:
            fh.write('[groups.Backend]\nicon = "B"\nprojects = ["api"]\n[projects.api]\nicon = "A"\ndir = "~/x"\n'
                     '[files]\nopen_with = "tab"\n')
        try:
            cfg = cfgmod.load(Path(fh.name))
        finally:
            os.unlink(fh.name)
        self.assertEqual(cfg["files"]["open_with"], "tab")
        self.assertIn(".git", cfg["files"]["hide"])  # untouched defaults survive the merge
        s = cfgmod.project_settings(cfg, "api")
        self.assertEqual((s["icon"], s["group"]), ("A", "Backend"))
        self.assertEqual(s["dir"], str(Path.home() / "x"))
        self.assertEqual(cfgmod.project_settings(cfg, "other"), {"color": "plain", "icon": "🅞"})
        self.assertEqual(cfgmod.letter_icon("tête"), "🅣")
        self.assertEqual(cfgmod.letter_icon("éclair"), "🅔")
        self.assertEqual(cfgmod.letter_icon("3d"), "❸")

    def test_example_config_parses(self):
        example = Path(cfgmod.__file__).parent / "config.example.toml"
        cfgmod.load(example)

    def test_ask_wait_must_be_a_length_of_time(self):
        for bad in ('"soon"', '"18:30"'):
            with tempfile.NamedTemporaryFile("w", suffix=".toml", delete=False) as fh:
                fh.write(f"[ask]\ndefault_after = {bad}\n")
            try:
                with self.assertRaises(cfgmod.ConfigError):
                    cfgmod.load(Path(fh.name))
            finally:
                os.unlink(fh.name)

    def test_bad_toml(self):
        with tempfile.NamedTemporaryFile("w", suffix=".toml", delete=False) as fh:
            fh.write("[[[")
        try:
            with self.assertRaises(cfgmod.ConfigError):
                cfgmod.load(Path(fh.name))
        finally:
            os.unlink(fh.name)


class Marks(unittest.TestCase):
    def test_roundtrip_and_expiry(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"XDG_STATE_HOME": d}):
            marks.update(lambda m: m.__setitem__("s1", marks.entry("solver", [111])))
            marks.update(lambda m: m.__setitem__("s2", marks.entry("")))
            m = marks.read()
            self.assertEqual(json.loads(marks.marks_path().read_text())["s1"]["pids"], [111])
            self.assertEqual(marks.describe(m["s1"], {111}), ("solver (pid 111)", True))
            self.assertEqual(marks.describe(m["s1"], set())[1], False)
            self.assertEqual(marks.describe(m["s2"], set()), ("background job", True))
            marks.update(lambda m: m.pop("s1"))
            self.assertEqual(list(marks.read()), ["s2"])

    def test_corrupt_file_reads_empty(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"XDG_STATE_HOME": d}):
            marks.marks_path().parent.mkdir(parents=True)
            marks.marks_path().write_text("{not json")
            self.assertEqual(marks.read(), {})


class Estimates(unittest.TestCase):
    def test_parse(self):
        from agentsoneq.util import parse_eta, time_left
        now = time.mktime((2026, 1, 15, 12, 0, 0, 0, 0, -1))
        self.assertEqual(parse_eta("40m", now), now + 2400)
        self.assertEqual(parse_eta("2h", now), now + 7200)
        self.assertEqual(parse_eta("1h30m", now), now + 5400)
        self.assertEqual(parse_eta("1 h 30 min", now), now + 5400)
        self.assertEqual(parse_eta("90", now), now + 5400)
        self.assertEqual(parse_eta("18:30", now), now + 6.5 * 3600)
        self.assertEqual(parse_eta("11:00", now), now + 23 * 3600)   # already past today: tomorrow
        for bad in ("", "soon", "25:00", "h"):
            self.assertIsNone(parse_eta(bad, now), bad)
        self.assertEqual(time_left(now + 1500, now), "~25 min left")
        self.assertEqual(time_left(now + 7800, now), "~2 h 10 min left")
        self.assertEqual(time_left(now - 300, now), "overdue 5 min")

    def test_sidebar_status_shows_the_estimate(self):
        from agentsoneq.sidebar import status_text
        c = Card("working", "p", "a", info="Bash", eta=time.time() + 25 * 60 + 30)
        self.assertEqual(status_text(c), "working · ~25 min left")
        self.assertEqual(status_text(Card("working", "p", "a", info="Bash")), "working · Bash")


class Sidebar(unittest.TestCase):
    def test_project_color_carries_icon_and_name_in_both_menus(self):
        from agentsoneq import sidebar

        class Recorder:
            def __init__(self):
                self.panes, self.spaces = {}, {}

            def pane_meta(self, pane, tokens, ttl_ms):
                self.panes.setdefault(pane, {}).update(tokens)

            def workspace_meta(self, workspace, tokens, ttl_ms):
                self.spaces.setdefault(workspace, {}).update(tokens)

        cfg = {**cfgmod.DEFAULTS}
        st = State(workspaces=[Workspace("w1", "core", 1, "C", "", "", "blue")],
                   cards=[Card("idle", "core", "bob", skill="review", workspace="w1", pane="w1:p1", agent="claude")],
                   dock=["w9"])
        h = Recorder()
        sidebar.report(cfg, h, st)
        self.assertEqual(h.panes["w1:p1"]["aoq_agent_blue"], "C review")   # icon and who works, one color
        self.assertEqual((h.panes["w1:p1"]["aoq_agent"], h.panes["w1:p1"]["aoq_task"]), ("review", "bob"))
        self.assertIsNone(h.panes["w1:p1"]["aoq_agent_green"])
        self.assertEqual((h.spaces["w1"]["aoq_mark_blue"], h.spaces["w1"]["aoq_space_blue"]), ("C", "C core"))
        self.assertIsNone(h.spaces["w1"]["aoq_space_plain"])
        self.assertEqual(h.spaces["w9"]["aoq_dock_name"], cfg["dock"]["label"])

    def test_who_is_the_persona_the_skill_or_the_agent_kind(self):
        mary = Card("idle", "p", "market analysis", skill="bmad-agent-analyst", persona="Mary", agent="claude")
        self.assertEqual((mary.who, mary.task_name), ("Mary · analyst", "market analysis"))
        self.assertEqual(Card("idle", "p", "x", skill="bmad-toolsmith", persona="Smithy").who, "Smithy")
        self.assertEqual(Card("idle", "p", "x", skill="chemist", persona="Chemist").who, "chemist")
        plain = Card("idle", "p", "refactor", agent="claude")
        self.assertEqual((plain.who, plain.task_name), ("claude", "refactor"))
        same = Card("idle", "p", "modeler", skill="modeler", agent="claude")
        self.assertEqual((same.who, same.task_name), ("modeler", ""))

    def test_last_message_and_time_come_from_the_transcript(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(agentinfo, "TRANSCRIPTS", Path(d)):
            f = Path(d) / "-proj" / "abc-123.jsonl"
            f.parent.mkdir()
            say = lambda text, **kw: json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": text}]}, **kw})
            f.write_text("\n".join([
                say("first answer"),
                json.dumps({"type": "user", "message": {"content": "an assistant is mentioned here"}}),
                say("the  final\nanswer"),
                json.dumps({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "Bash"}]}}),
                say("a subagent's words", isSidechain=True),
            ]) + "\n")
            self.assertEqual(agentinfo.last_message("abc-123"), "the final answer")
            self.assertIsNone(agentinfo.transcript_time("abc-123"))          # no dated entry
            self.assertEqual((agentinfo.last_message("nope"), agentinfo.transcript_time("nope")), ("", None))
            self.assertEqual(agentinfo.last_message("../abc-123"), "")       # only a session id is looked up
            f.write_text("x" * 600 + "\n" + say("after a cut line") + "\n")
            self.assertEqual(agentinfo.last_message("abc-123", tail=300), "after a cut line")

    def test_an_idle_agents_time_is_when_it_last_spoke_not_when_its_transcript_was_written(self):
        from datetime import datetime, timedelta, timezone
        with tempfile.TemporaryDirectory() as d, mock.patch.object(agentinfo, "TRANSCRIPTS", Path(d)):
            f = Path(d) / "-proj" / "abc-123.jsonl"
            f.parent.mkdir()
            at = lambda h: (datetime.now(timezone.utc) - timedelta(hours=h)).isoformat().replace("+00:00", "Z")
            entry = lambda kind, h=None, **kw: json.dumps({"type": kind, **({"timestamp": at(h)} if h is not None else {}), **kw})
            f.write_text(entry("user", 5) + "\n")
            self.assertEqual(age(agentinfo.transcript_time("abc-123")), "5 h 00 min")   # asked, no answer yet
            f.write_text("\n".join([
                entry("user", 5), entry("assistant", 3), entry("assistant", 2, isSidechain=True),
                entry("user", 1, isCompactSummary=True),      # compacted while idle
                entry("cost-state"), entry("last-prompt"),    # Claude Code's own notes, written minutes ago
            ]) + "\n")
            self.assertEqual(age(agentinfo.transcript_time("abc-123")), "3 h 00 min")
            f.write_text("x" * 5000 + "\n" + entry("assistant", 7) + "\n" + entry("cost-state", blob="y" * 3000) + "\n")
            self.assertEqual(age(agentinfo.transcript_time("abc-123", tail=1000)), "7 h 00 min")  # found further back

    def test_persona_comes_from_the_skill_description(self):
        with tempfile.TemporaryDirectory() as d:
            skill = Path(d) / ".claude" / "skills" / "bmad-agent-analyst"
            skill.mkdir(parents=True)
            (skill / "SKILL.md").write_text("---\nname: bmad-agent-analyst\ndescription: Mary, the Business Analyst. Use when asked.\n---\n")
            old = Path(d) / ".claude" / "skills" / "solver"
            old.mkdir()
            (old / "SKILL.md").write_text("---\nname: solver\ndescription: Master problem solver. Use when the user asks to talk to Dr. Quinn or wants help.\n---\n")
            other = Path(d) / ".claude" / "skills" / "review"
            other.mkdir()
            (other / "SKILL.md").write_text("---\nname: review\ndescription: Reviews a diff.\n---\n")
            with mock.patch.object(agentinfo, "HOME", Path(d)):
                self.assertEqual(agentinfo.persona(d, "bmad-agent-analyst"), "Mary")
                self.assertEqual(agentinfo.persona(d, "owner:bmad-agent-analyst"), "Mary")
                self.assertEqual(agentinfo.persona(d, "solver"), "Dr. Quinn")
                self.assertEqual(agentinfo.persona(d, "review"), "")
                self.assertEqual(agentinfo.persona(d, "missing"), "")


class Signals(unittest.TestCase):
    """Finished-but-unseen marks, an agent's own question, watches, and who started whom."""

    def state(self, column, focused=None):
        st = State(cards=[Card(column, "p", "a", pane="w1:p1", session="s1", agent="claude")])
        st.focused_pane = focused
        return st

    def test_done_stays_new_until_looked_at(self):
        from agentsoneq import collect as collectmod
        cfg = {"notify": {"enabled": False}}
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"XDG_STATE_HOME": d}):
            tick.tick(cfg, None, self.state("working"))
            tick.tick(cfg, None, self.state("idle"))                    # finished while you were elsewhere
            st = self.state("idle")
            collectmod.signals(st)
            self.assertTrue(st.cards[0].unseen)
            tick.tick(cfg, None, self.state("idle", focused="w1:p1"))   # you look at its pane
            st = self.state("idle")
            collectmod.signals(st)
            self.assertIsNone(st.cards[0].unseen)
            tick.tick(cfg, None, self.state("working"))
            tick.tick(cfg, None, self.state("idle", focused="w1:p1"))   # finished while you were watching
            self.assertEqual(marks.read_json("tick.json")["unseen"], {})
            tick.tick(cfg, None, self.state("working"))
            tick.tick(cfg, None, self.state("idle"))
            tick.seen("w1:p1")                                          # Enter on its card
            self.assertEqual(marks.read_json("tick.json")["unseen"], {})

    def test_an_unread_message_is_shown_under_needs_you_even_with_a_job_running(self):
        from agentsoneq import collect as collectmod
        cfg = {"notify": {"enabled": False}}

        def left_a_job(focused=None):   # the turn is over, a background shell keeps the session "working"
            st = self.state("working", focused)
            st.cards[0].over, st.cards[0].last_msg = True, "Done: the dashboard is rebuilt."
            return st
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"XDG_STATE_HOME": d}):
            tick.tick(cfg, None, self.state("working"))
            tick.tick(cfg, None, left_a_job())
            st = left_a_job()
            collectmod.signals(st)
            c = st.cards[0]
            self.assertEqual((c.column, c.shown, c.info), ("working", "attention", "Done: the dashboard is rebuilt."))
            self.assertEqual(st.counts()["attention"], 1)
            tick.tick(cfg, None, left_a_job(focused="w1:p1"))            # you read it
            st = left_a_job()
            collectmod.signals(st)
            self.assertEqual((st.cards[0].shown, st.cards[0].unseen), ("working", None))
            tick.tick(cfg, None, self.state("working"))
            tick.tick(cfg, None, self.state("idle"))                    # a plain finished turn, you are elsewhere
            st = self.state("idle")
            collectmod.signals(st)
            self.assertEqual((st.cards[0].column, st.cards[0].shown), ("idle", "attention"))

    def test_an_offer_needs_you_only_until_you_have_read_it(self):
        from agentsoneq import collect as collectmod
        cfg = {"notify": {"enabled": False}}

        def offer(focused=None):
            st = self.state("attention", focused)
            st.cards[0].offer, st.cards[0].question, st.cards[0].info = True, True, "❓ If you want, I do B."
            return st
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"XDG_STATE_HOME": d}):
            tick.tick(cfg, None, offer())                   # ended with an offer while you were elsewhere
            st = offer()
            collectmod.signals(st)
            self.assertEqual(st.cards[0].column, "attention")
            tick.tick(cfg, None, offer(focused="w1:p1"))    # you look at its pane
            st = offer()
            collectmod.signals(st)
            self.assertEqual((st.cards[0].column, st.cards[0].question, st.cards[0].info),
                             ("idle", False, "offers: If you want, I do B."))
            tick.tick(cfg, None, st)                        # still read on the next tick
            self.assertIn("w1:p1", marks.read_json("tick.json")["offers_read"])
            tick.tick(cfg, None, self.state("working"))     # new work: the next offer is new again
            self.assertEqual(marks.read_json("tick.json")["offers_read"], {})

    def test_ask_puts_the_card_in_needs_you_until_the_agent_works_again(self):
        from agentsoneq import collect as collectmod
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"XDG_STATE_HOME": d}):
            marks.update_json("asks.json", lambda x: x.__setitem__("s1", {"text": "Which mesh size?", "t": 0}))
            st = self.state("working")          # still finishing the turn in which it asked
            collectmod.signals(st)
            self.assertEqual((st.cards[0].column, st.cards[0].ask), ("attention", "Which mesh size?"))
            st = self.state("idle")             # stopped: waits for the answer
            collectmod.signals(st)
            self.assertEqual(st.cards[0].column, "attention")
            self.assertTrue(st.cards[0].question)
            st = self.state("working")          # you answered, it works again: the question is gone
            collectmod.signals(st)
            self.assertEqual((st.cards[0].column, st.cards[0].ask), ("working", ""))
            self.assertEqual(marks.read_json("asks.json"), {})

    def test_ask_with_a_default_shows_it_and_knows_when_the_agent_waits(self):
        from agentsoneq import collect as collectmod
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"XDG_STATE_HOME": d}):
            due = time.time() + 3600
            marks.update_json("asks.json", lambda x: x.__setitem__("s1", {"text": "Which mesh?", "t": 0, "default": "0.4 mm", "due": due}))
            st = self.state("working")          # it goes on with what does not depend on the answer
            collectmod.signals(st)
            c = st.cards[0]
            self.assertEqual((c.column, c.ask_default, c.ask_due, c.ask_waits), ("attention", "0.4 mm", due, False))
            self.assertIn("if no answer: 0.4 mm (~", c.info)
            st = self.state("idle")             # stopped: from now on the default may be acted on
            collectmod.signals(st)
            self.assertTrue(st.cards[0].ask_waits)
            st = self.state("idle")
            st.cards[0].dialog = True           # a permission prompt would swallow the go-ahead
            collectmod.signals(st)
            self.assertFalse(st.cards[0].ask_waits)

    def test_watch_fires_once_and_queues_the_prompt(self):
        from agentsoneq import collect as collectmod
        herdr = mock.Mock()
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"XDG_STATE_HOME": d}):
            target = os.path.join(d, "result.json")
            wid = tick.watch_add("w1:p1", "file", target, "Read the result.", 10, 1)
            st = self.state("idle")
            collectmod.signals(st)
            self.assertEqual(st.cards[0].column, "working")              # it waits for something: not "your turn"
            self.assertIn("result.json", st.cards[0].watching)
            self.assertEqual(tick.run_watches(herdr, self.state("idle")), [])
            Path(target).write_text("{}")
            self.assertEqual(tick.run_watches(herdr, self.state("idle")), [])   # checked a moment ago: not due yet
            marks.update_json("watches.json", lambda x: x["items"][wid].__setitem__("last", 0))
            self.assertEqual(len(tick.run_watches(herdr, self.state("idle"))), 1)
            self.assertEqual(marks.read_json("queue.json"), {"w1:p1": ["Read the result."]})
            self.assertEqual(marks.read_json("watches.json")["items"], {})
            herdr.notify.assert_called_once()

    def test_watch_conditions(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertTrue(tick.watch_holds({"kind": "gone", "arg": os.path.join(d, "x")}))
            self.assertFalse(tick.watch_holds({"kind": "file", "arg": os.path.join(d, "x")}))
            self.assertFalse(tick.watch_holds({"kind": "pid", "arg": str(os.getpid())}))
            self.assertTrue(tick.watch_holds({"kind": "cmd", "arg": "true"}))
            self.assertFalse(tick.watch_holds({"kind": "cmd", "arg": "false"}))
            self.assertFalse(tick.watch_holds({"kind": "pid", "arg": "not a number"}))

    def test_watch_of_a_closed_pane_is_dropped(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"XDG_STATE_HOME": d}):
            tick.watch_add("w9:p9", "cmd", "true", "", 10, 1)
            self.assertEqual(tick.run_watches(mock.Mock(), self.state("idle")), [])
            self.assertEqual(marks.read_json("watches.json")["items"], {})

    def test_started_panes(self):
        ev = {"tool_input": {"command": "herdr agent start reviewer --kind claude --pane w2:p3"},
              "tool_response": {"stdout": '{"result": {"pane_id": "w2:p3"}}'}}
        self.assertEqual(hooks.started_panes(ev, "w1:p1"), ["w2:p3"])
        ev = {"tool_input": {"command": "herdr tab create --workspace w2"}, "tool_response": '{"root_pane": {"pane_id": "w2:p7"}}'}
        self.assertEqual(hooks.started_panes(ev, "w2:p7"), [])            # its own pane is not its child
        self.assertEqual(hooks.started_panes({"tool_input": {"command": "herdr pane read w2:p3"}}, "w1:p1"), [])
        self.assertEqual(hooks.started_panes({"tool_input": {"command": "echo w2:p3"}}, "w1:p1"), [])


class CommandLine(unittest.TestCase):
    def test_watch_options_do_not_shadow_the_subcommand(self):
        from agentsoneq import cli
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"XDG_STATE_HOME": d, "AGENTSONEQ_CONFIG": d + "/none.toml"}), \
                mock.patch("sys.stdout", new_callable=__import__("io").StringIO) as out:
            self.assertEqual(cli.main(["watch", "--list"]), 0)
            self.assertIn("no watches", out.getvalue())
            self.assertEqual(cli.main(["eta", "s1", "40m"]), 0)
            self.assertEqual(cli.main(["ask", "s1", "Which", "one?"]), 0)
            self.assertEqual(marks.read_json("asks.json")["s1"]["text"], "Which one?")

    def test_ask_with_a_default_stores_what_and_from_when(self):
        from agentsoneq import cli
        io = __import__("io")
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"XDG_STATE_HOME": d, "AGENTSONEQ_CONFIG": d + "/none.toml"}), \
                mock.patch("sys.stdout", new_callable=io.StringIO) as out, mock.patch("sys.stderr", new_callable=io.StringIO):
            self.assertEqual(cli.main(["ask", "s1", "Which mesh?", "--default", "0.4 mm now", "--after", "40m"]), 0)
            e = marks.read_json("asks.json")["s1"]
            self.assertEqual((e["text"], e["default"], round(e["due"] - e["t"])), ("Which mesh?", "0.4 mm now", 2400))
            self.assertIn("go ahead with: 0.4 mm now (~40 min left", out.getvalue())
            self.assertEqual(cli.main(["ask", "s1", "Which mesh?", "--default", "0.4 mm now"]), 0)   # the wait from the config
            e = marks.read_json("asks.json")["s1"]
            self.assertEqual(round(e["due"] - e["t"]), 7200)
            self.assertEqual(cli.main(["ask", "s1", "Which mesh?", "--default", "0.4 mm now", "--after", "soon"]), 2)
            self.assertEqual(cli.main(["ask", "s1", "Which mesh?"]), 0)                                # a plain question has none
            self.assertNotIn("default", marks.read_json("asks.json")["s1"])


class Files(unittest.TestCase):
    def test_listing_order_and_hiding(self):
        with tempfile.TemporaryDirectory() as d:
            for n in ("b.txt", "A.txt", ".hidden", "node_modules", "zdir"):
                p = Path(d) / n
                p.mkdir() if n in ("node_modules", "zdir") else p.write_text("x")
            names = [n for n, _, _ in list_dir(d, ["node_modules"], False)[0]]
            self.assertEqual(names, ["zdir", "A.txt", "b.txt"])
            self.assertIn(".hidden", [n for n, _, _ in list_dir(d, [], True)[0]])

    def test_preview_text_and_binary(self):
        with tempfile.TemporaryDirectory() as d:
            t, b = Path(d) / "t.txt", Path(d) / "b.bin"
            t.write_text("one\ntwo\n")
            b.write_bytes(b"\x00\x01")
            self.assertEqual(preview(str(t), 80, 10)[2:], ["one", "two"])
            self.assertIn("binary", preview(str(b), 80, 10)[2])


class Util(unittest.TestCase):
    def test_age(self):
        self.assertEqual(age(None), "")
        self.assertEqual(age("garbage"), "")
        self.assertTrue(age("2020-01-01T00:00:00.123456789+00:00").endswith(" h"))

    def test_elapsed(self):
        from agentsoneq.tools import elapsed, elapsed_seconds
        self.assertEqual((elapsed_seconds("00:07"), elapsed_seconds("03:56:09"), elapsed_seconds("2-22:09:44")),
                         (7, 14169, 252584))
        self.assertEqual((elapsed("12:05"), elapsed("03:56:09"), elapsed("2-22:09:44")), ("12 min", "3 h 56 min", "2 d 22 h"))
        self.assertEqual(elapsed_seconds("garbage"), 0)

    def test_counts(self):
        st = State(workspaces=[Workspace("w1", "p", 1, "", "", "")],
                   cards=[Card("attention", "p", "a"), Card("idle", "p", "b"), Card("program", "p", "c")])
        self.assertEqual(st.counts(), {"attention": 1, "working": 0, "idle": 1})
        self.assertEqual(counts_text(st.counts()), "🔴1 🟡1")
        self.assertEqual(counts_text(st.counts(), zeros=True), "🔴1 🟢0 🟡1")


class FakeHerdr:
    def __init__(self, fail=False):
        self.fail, self.prompts, self.notes = fail, [], []

    def prompt(self, pane, text):
        if self.fail:
            return "agent_blocked"
        self.prompts.append((pane, text))

    def notify(self, title, body="", sound="none"):
        self.notes.append((title, sound))


def agent(column, pane="w1:p1", **kw):
    return Card(column, "proj", "bob", pane=pane, agent="claude", **kw)


class QueueAndTick(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"XDG_STATE_HOME": self.dir.name})
        self.env.start()
        self.cfg = cfgmod.load(Path("/nonexistent"))

    def tearDown(self):
        self.env.stop()
        self.dir.cleanup()

    def test_queue_goes_only_to_free_agents_one_at_a_time(self):
        self.assertEqual(tick.queue_add("w1:p1", "first"), 1)
        self.assertEqual(tick.queue_add("w1:p1", "second"), 2)
        h = FakeHerdr()
        self.assertEqual(tick.deliver_queue(h, State(cards=[agent("working")])), [])
        self.assertEqual(tick.deliver_queue(h, State(cards=[agent("idle", dialog=True)])), [])
        tick.deliver_queue(h, State(cards=[agent("idle")]))
        self.assertEqual(h.prompts, [("w1:p1", "first")])
        self.assertEqual(marks.read_json("queue.json"), {"w1:p1": ["second"]})

    def test_failed_delivery_is_kept_and_closed_pane_dropped(self):
        tick.queue_add("w1:p1", "first")
        tick.deliver_queue(FakeHerdr(fail=True), State(cards=[agent("idle")]))
        self.assertEqual(marks.read_json("queue.json"), {"w1:p1": ["first"]})
        tick.deliver_queue(FakeHerdr(), State(cards=[agent("idle", pane="w1:p9")]))
        self.assertEqual(marks.read_json("queue.json"), {})

    def test_question_without_an_answer_goes_ahead_with_its_default(self):
        now = time.time()
        marks.update_json("asks.json", lambda d: d.__setitem__("s1", {"text": "Which mesh?", "t": now - 7200, "default": "0.4 mm",
                                                                     "due": now - 60, "armed": True}))
        card = lambda due, waits: agent("attention", session="s1", ask="Which mesh?", ask_default="0.4 mm", ask_due=due, ask_waits=waits)
        h = FakeHerdr()
        tick.ask_defaults(self.cfg, h, State(cards=[card(now + 60, True)]))       # its time is not up
        tick.ask_defaults(self.cfg, h, State(cards=[card(now - 60, False)]))      # it still works, or a dialog is up
        tick.ask_defaults(self.cfg, FakeHerdr(fail=True), State(cards=[card(now - 60, True)]))
        self.assertEqual((h.prompts, list(marks.read_json("asks.json"))), ([], ["s1"]))   # kept for the next tick
        self.cfg["ask"]["act_on_default"] = False
        self.assertEqual(tick.ask_defaults(self.cfg, h, State(cards=[card(now - 60, True)])), [])
        self.cfg["ask"]["act_on_default"] = True
        self.assertEqual(tick.ask_defaults(self.cfg, h, State(cards=[card(now - 60, True)])), ["bob"])
        pane, text = h.prompts[0]
        self.assertEqual(pane, "w1:p1")
        self.assertTrue(text.startswith(hooks.NOT_AN_ANSWER))                      # not taken for your answer
        self.assertIn("no answer in 2 h 00 min: “Which mesh?”", text)
        self.assertIn("“0.4 mm”", text)
        self.assertEqual(marks.read_json("asks.json"), {})
        self.assertEqual(tick.ask_defaults(self.cfg, h, State(cards=[card(now - 60, True)])), [])   # said once

    def test_notifications_on_transitions_only(self):
        h = FakeHerdr()
        tick.tick(self.cfg, h, State(cards=[agent("working")]))       # first tick: nothing to compare with
        tick.tick(self.cfg, h, State(cards=[agent("working")]))
        self.assertEqual(h.notes, [])
        tick.tick(self.cfg, h, State(cards=[agent("idle")]))
        tick.tick(self.cfg, h, State(cards=[agent("attention")]))
        tick.tick(self.cfg, h, State(cards=[agent("attention")]))
        self.assertEqual([t for t, _ in h.notes], ["🟡 proj · bob is done", "🔴 proj · bob needs you"])

    def test_time_accounting(self):
        with mock.patch("time.time", side_effect=[1000.0, 1010.0, 5000.0]):
            for col in ("working", "working", "idle"):  # 10 s step, then a gap capped at 60 s
                tick.tick(self.cfg, FakeHerdr(), State(cards=[agent(col)]))
        day = next(iter(marks.read_json("stats.json").values()))
        self.assertEqual((day["w1:p1"]["working"], day["w1:p1"]["idle"]), (10.0, 60.0))
        self.assertIn("bob", "\n".join(tick.stats_lines()))


class Dock(unittest.TestCase):
    """The board's own workspace after a restart of Herdr's server."""

    class Herdr:
        def __init__(self, info):
            self.info, self.ran = info, []

        def process_info(self, pane):
            return self.info.get(pane)

        def act(self, *args):
            self.ran.append(args)

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        env = mock.patch.dict(os.environ, {"XDG_STATE_HOME": self.dir.name})
        env.start()
        self.addCleanup(env.stop)

    @staticmethod
    def shell(pid, *more):
        return {"shell_pid": pid, "foreground_processes": [{"pid": pid, "argv": ["-zsh"]}, *more]}

    def test_a_bare_shell_in_the_boards_workspace_gets_the_board_once(self):
        marks.update_json("dock.json", lambda d: d.update(view="tree"))
        h, st = self.Herdr({"w9:p1": self.shell(70)}), State(dock_panes=["w9:p1"])
        self.assertEqual(tick.restore_dock(h, st), ["w9:p1"])
        self.assertEqual(h.ran[0][:3], ("pane", "run", "w9:p1"))
        self.assertTrue(h.ran[0][3].endswith(" tree --stay"), h.ran[0][3])
        h.info["w9:p1"] = self.shell(70)                     # you closed the board: it stays closed
        self.assertEqual((tick.restore_dock(h, st), len(h.ran)), ([], 1))
        h.info["w9:p1"] = self.shell(71)                     # Herdr's server was restarted: a new shell
        self.assertEqual((tick.restore_dock(h, st), len(h.ran)), (["w9:p1"], 2))

    def test_a_pane_that_runs_something_is_left_alone(self):
        h = self.Herdr({"w9:p1": self.shell(70, {"pid": 71, "argv": ["python", "-m", "agentsoneq", "board", "--stay"]})})
        self.assertEqual((tick.restore_dock(h, State(dock_panes=["w9:p1"])), h.ran), ([], []))
        self.assertEqual((tick.restore_dock(self.Herdr({}), State(dock_panes=["w9:p1"])), tick.restore_dock(h, State())), ([], []))


class Coordination(unittest.TestCase):
    def setUp(self):
        self.cfg = cfgmod.load(Path("/nonexistent"))
        self.cfg["coordination"]["stale_writes"] = "block"
        self.d = coord.empty()
        for k, name in (("A", "alice"), ("B", "bob")):
            coord.touch_agent(self.d, k, 1000, name=name, cwd="/proj", task=f"{name}'s task", task_t=1000)

    def check(self, key, now, path="/proj/f.md"):
        return coord.check_write(self.d, key, path, now, self.cfg)[0]

    def test_agents_take_turns_on_a_file(self):
        self.assertEqual(self.check("A", 1000), "allow")
        coord.record_write(self.d, "A", "/proj/f.md", 1000)
        self.assertEqual(self.check("A", 1010), "allow")            # own change
        verdict, msg = coord.check_write(self.d, "B", "/proj/f.md", 1010, self.cfg)
        self.assertEqual(verdict, "deny")                           # B has not seen A's version
        self.assertIn("alice", msg)
        self.assertIn("alice's task", msg)
        coord.record_read(self.d, "B", "/proj/f.md", 1020)
        self.assertEqual(self.check("B", 1021), "allow")            # read it again: fine
        coord.record_write(self.d, "B", "/proj/f.md", 1021)
        self.assertEqual(self.check("A", 1030), "deny")             # now A is the stale one
        self.assertEqual(self.check("A", 1030, "/proj/other.md"), "allow")

    def test_old_changes_do_not_block(self):
        coord.record_write(self.d, "A", "/proj/f.md", 1000)
        self.assertEqual(self.check("B", 1000 + 31 * 60), "allow")  # outside recent_minutes

    def test_modes(self):
        coord.record_write(self.d, "A", "/proj/f.md", 1000)
        self.cfg["coordination"]["stale_writes"] = "merge"
        self.assertEqual(self.check("B", 1010), "stale")
        self.cfg["coordination"]["stale_writes"] = "warn"
        self.assertEqual(self.check("B", 1010), "warn")
        self.cfg["coordination"]["stale_writes"] = "off"
        self.assertEqual(self.check("B", 1010), "allow")

    def test_claims_cover_folders_globs_and_expire(self):
        self.cfg["coordination"]["claims"] = "block"
        self.assertEqual(coord.add_claim(self.d, "A", ["/proj/src", "/proj/*.toml"], "refactor", 10, 1000), [])
        self.assertEqual(self.check("B", 1001, "/proj/src/deep/x.py"), "deny")
        self.assertEqual(self.check("B", 1001, "/proj/a.toml"), "deny")
        self.assertEqual(self.check("B", 1001, "/proj/srcother/x.py"), "allow")
        self.assertEqual(self.check("A", 1001, "/proj/src/x.py"), "allow")       # the holder itself
        self.assertEqual(coord.add_claim(self.d, "B", ["/proj/src/x.py"], "", 10, 1001), [("/proj/src/x.py", "alice")])
        self.assertEqual(self.check("B", 1000 + 11 * 60, "/proj/src/x.py"), "allow")  # expired
        self.cfg["coordination"]["claims"] = "inform"            # the default: tell, never lock out
        verdict, msg = coord.check_write(self.d, "B", "/proj/src/x.py", 1001, self.cfg)
        self.assertEqual(verdict, "warn")
        self.assertIn("announced by agent alice (task: refactor)", msg)
        coord.record_write(self.d, "B", "/proj/src/x.py", 1002)
        self.assertEqual(self.check("B", 1003, "/proj/src/x.py"), "allow")   # said once per file

    def test_briefing_lists_only_related_active_agents(self):
        coord.touch_agent(self.d, "C", 1000, name="carol", cwd="/elsewhere", task="unrelated", task_t=1000)
        coord.record_write(self.d, "B", "/proj/sub/g.py", 1000)
        text = coord.briefing(self.d, "A", "/proj/sub", 1100, self.cfg)
        self.assertIn("bob", text)
        self.assertIn("g.py", text)
        self.assertNotIn("carol", text)
        self.assertNotIn("alice", text)
        self.assertEqual(coord.briefing(self.d, "A", "/proj", 1000 + 61 * 60, self.cfg), "")  # bob went quiet

    def test_a_prompt_of_a_few_words_goes_on_with_the_task(self):
        bob = self.d["agents"]["B"]
        coord.set_task(bob, "upgrade Postgres on the production server", 1000)
        coord.set_task(bob, "try it", 1600)
        self.assertEqual((bob["task"], bob["task_t"], bob["then"]), ("upgrade Postgres on the production server", 1000, "try it"))
        text = coord.briefing(self.d, "A", "/proj", 1660, self.cfg, {"B": {"head": "SSH works. Nothing changed on the server yet."}})
        self.assertIn("- bob, 1 min ago: “upgrade Postgres on the production server”, then: “try it”", text)
        self.assertIn("its last message began: “SSH works. Nothing changed on the server yet.”", text)
        coord.set_task(bob, "now write the address book module", 1700)
        self.assertEqual((bob["task"], "then" in bob), ("now write the address book module", False))
        coord.set_task(self.d["agents"].setdefault("N", {}), "go on", 1700)       # nothing to go on with: it is the task
        self.assertEqual(self.d["agents"]["N"]["task"], "go on")

    def test_who_changed_the_file_before_hears_once_per_run_of_edits(self):
        f = "/proj/f.md"
        coord.record_write(self.d, "A", f, 1000)
        self.assertEqual(coord.tell_others(self.d, "B", f, 1010, 1800), ["A"])
        coord.record_write(self.d, "B", f, 1010)
        self.assertIn("Agent bob (task: “bob's task”) changed f.md after you", self.d["notices"]["A"][0])
        self.assertEqual(coord.tell_others(self.d, "B", f, 1020, 1800), [])      # A has not looked since
        coord.record_write(self.d, "B", f, 1020)
        coord.take_notices(self.d, "A")
        coord.record_read(self.d, "A", f, 1030)                                   # A read it again
        self.assertEqual(coord.tell_others(self.d, "B", f, 1040, 1800), ["A"])   # so B's next change is news
        self.assertEqual(coord.tell_others(self.d, "B", f, 1040, 1800), [])      # that notice is still waiting
        coord.record_write(self.d, "B", f, 1040)
        self.assertEqual(coord.tell_others(self.d, "A", f, 1000 + 3600, 1800), [])   # B's change is not fresh any more

    def test_shared_files_and_forget(self):
        coord.record_write(self.d, "A", "/proj/f.md", 1000)
        coord.record_write(self.d, "B", "/proj/f.md", 1100)
        self.assertEqual(coord.shared_files(self.d, 1200, 1800), {"A": [("f.md", "bob")], "B": [("f.md", "alice")]})
        coord.forget(self.d, "B")
        self.assertEqual(coord.shared_files(self.d, 1200, 1800), {})


class Hooks(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"XDG_STATE_HOME": self.dir.name})
        self.env.start()
        os.environ.pop("HERDR_PANE_ID", None)
        self.cfg = cfgmod.load(Path("/nonexistent"))

    def tearDown(self):
        self.env.stop()
        self.dir.cleanup()

    def ev(self, session, event, **kw):
        return hooks.handle(self.cfg, {"hook_event_name": event, "session_id": session, "cwd": "/proj", **kw})

    def test_full_flow_between_two_sessions(self):
        edit = {"tool_name": "Edit", "tool_input": {"file_path": "/proj/f.md"}}
        self.assertIsNone(self.ev("s1", "UserPromptSubmit", prompt="fix the  status   file"))
        self.assertIsNone(self.ev("s1", "PreToolUse", **edit))
        self.ev("s1", "PostToolUse", **edit)
        out = self.ev("s2", "UserPromptSubmit", prompt="update the status file")
        ctx = out["hookSpecificOutput"]["additionalContext"]
        self.assertIn("fix the status file", ctx)
        self.assertIn("f.md", ctx)
        out = self.ev("s2", "PreToolUse", **edit)
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")
        self.ev("s2", "PostToolUse", tool_name="Read", tool_input={"file_path": "f.md"})  # relative to cwd
        self.assertIsNone(self.ev("s2", "PreToolUse", **edit))
        self.ev("s1", "SessionEnd")           # s1 is gone, but its change must still protect the file
        ctx = self.ev("s3", "UserPromptSubmit", prompt="third agent")["hookSpecificOutput"]["additionalContext"]
        self.assertIn("update the status file", ctx)   # s2 is still active
        self.assertNotIn("fix the status file", ctx)   # s1 ended
        self.assertEqual(self.ev("s3", "PreToolUse", **edit)["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_shell_edit_is_attributed_and_noticed(self):
        with tempfile.TemporaryDirectory() as proj:
            f = os.path.join(os.path.realpath(proj), "f.md")
            Path(f).write_text("one\n")
            ev = lambda s, event, **kw: hooks.handle(self.cfg, {"hook_event_name": event, "session_id": s,
                                                                "cwd": os.path.dirname(f), **kw})
            edit = {"tool_name": "Edit", "tool_input": {"file_path": f}}
            ev("s1", "PostToolUse", tool_name="Read", tool_input={"file_path": f})
            ev("s2", "PostToolUse", tool_name="Read", tool_input={"file_path": f})
            ev("s1", "PostToolUse", tool_name="Bash", tool_input={"command": "true"})    # nothing changed
            self.assertIsNone(ev("s2", "PreToolUse", **edit))
            Path(f).write_text("one\ntwo\n")                                             # s1: echo two >> f.md
            os.utime(f, (time.time() + 5, time.time() + 5))
            ev("s1", "PostToolUse", tool_name="Bash", tool_input={"command": "echo two >> f.md"})
            self.assertIn("f.md", str(coord.load()["writes"]))
            out = ev("s2", "PreToolUse", tool_name="Edit", tool_input={"file_path": f, "old_string": "one", "new_string": "1"})
            self.assertIn("+two", out["hookSpecificOutput"]["additionalContext"])       # noticed, and it still fits
            self.assertIsNone(ev("s1", "PreToolUse", **edit))                            # its own change

    def test_reading_again_shows_what_the_other_agent_changed(self):
        with tempfile.TemporaryDirectory() as proj:
            f = os.path.join(os.path.realpath(proj), "f.md")
            Path(f).write_text("one\ntwo\n")
            ev = lambda s, event, **kw: hooks.handle(self.cfg, {"hook_event_name": event, "session_id": s,
                                                                "cwd": os.path.dirname(f), **kw})
            read = {"tool_name": "Read", "tool_input": {"file_path": f}}
            edit = {"tool_name": "Edit", "tool_input": {"file_path": f}}
            ev("s1", "UserPromptSubmit", prompt="tidy the list")
            ev("s2", "UserPromptSubmit", prompt="add a third line")
            self.assertIsNone(ev("s1", "PostToolUse", **read))
            self.assertIsNone(ev("s2", "PostToolUse", **read))
            Path(f).write_text("one\ntwo\nthree\n")                 # s2's edit
            self.assertIsNone(ev("s2", "PostToolUse", **edit))       # s1 has only read the file: nobody to tell
            # Claude Code refuses s1's edit of the changed file by itself. s1 reads again and learns what to build on.
            ctx = ev("s1", "PostToolUse", **read)["hookSpecificOutput"]["additionalContext"]
            self.assertIn("Agent s2 changed f.md", ctx)
            self.assertIn("add a third line", ctx)
            self.assertIn("+three", ctx)
            self.assertIsNone(ev("s1", "PostToolUse", **read))       # said once
            Path(f).write_text("ONE\ntwo\nthree\n")                 # s1 builds on it, in two edits
            self.assertIsNone(ev("s1", "PostToolUse", **edit))
            self.assertIsNone(ev("s1", "PostToolUse", **edit))
            note = ev("s2", "PostToolUse", tool_name="Bash", tool_input={"command": "true"})["hookSpecificOutput"]["additionalContext"]
            self.assertEqual(note.count("changed f.md after you"), 1)   # s2 hears it once, at its next step
            self.assertIn("Agent s1 (task: “tidy the list”)", note)
            self.cfg["coordination"]["stale_writes"] = "off"
            Path(f).write_text("ONE\ntwo\nthree\nfour\n")
            ev("s1", "PostToolUse", **edit)
            self.assertIsNone(ev("s2", "PostToolUse", **read))       # switched off: neither notice nor diff

    def test_a_prompt_from_a_person_settles_the_question_on_the_card(self):
        marks.update_json("asks.json", lambda d: d.update(s1={"text": "Which?", "t": 0}, s2={"text": "Other?", "t": 0}))
        self.ev("s1", "UserPromptSubmit", prompt="<task-notification> <task-id>b7</task-id> done")
        self.ev("s1", "UserPromptSubmit", prompt="[agentsoneq] Your question got no answer in 2 h 00 min")
        self.ev("s1", "UserPromptSubmit", prompt="/effort")
        self.assertEqual(sorted(marks.read_json("asks.json")), ["s1", "s2"])
        self.cfg["coordination"]["enabled"] = False       # the board's part of the hooks works without coordination
        self.ev("s1", "UserPromptSubmit", prompt="take the small mesh")
        self.assertEqual(list(marks.read_json("asks.json")), ["s2"])

    def test_the_others_hear_the_task_not_the_go_ahead_and_how_the_last_message_began(self):
        self.ev("s1", "UserPromptSubmit", prompt="upgrade Postgres on the production server")
        self.ev("s1", "Stop", last_assistant_message="SSH works.\n\nNothing changed yet. Shall I start?")
        self.ev("s1", "UserPromptSubmit", prompt="yes  do it")
        ctx = self.ev("s2", "UserPromptSubmit", prompt="can Postgres hold the address book")["hookSpecificOutput"]["additionalContext"]
        self.assertIn("“upgrade Postgres on the production server”, then: “yes do it”", ctx)
        self.assertIn("its last message began: “SSH works. Nothing changed yet. Shall I start?”", ctx)

    def test_a_turn_that_ends_with_a_question_goes_on_once_until_the_question_is_on_the_card(self):
        self.cfg["ask"]["enforce"] = True
        stop = lambda said, **kw: self.ev("s1", "Stop", last_assistant_message=said, **kw)
        with mock.patch.dict(os.environ, {"HERDR_PANE_ID": "w1:p1"}), mock.patch.object(hooks, "unattended", return_value=False):
            self.ev("s1", "UserPromptSubmit", prompt="upgrade the server")
            self.assertIsNone(stop("The server is upgraded and answers."))                 # a report: nothing to ask
            self.ev("s1", "UserPromptSubmit", prompt="and the database")
            out = stop("The dump is made.\n\nShall I restore it on the new server?")
            self.assertEqual(out["decision"], "block")
            self.assertIn("a question for the user: “Shall I restore it on the new server?”", out["reason"])
            self.assertIn("agentsoneq ask w1:p1 ", out["reason"])
            self.assertEqual(marks.read_json("turns.json")["w1:p1"]["state"], "working")   # the turn is not over
            self.assertIsNone(stop("Shall I restore it on the new server?"))               # once a turn
            self.assertEqual(marks.read_json("turns.json")["w1:p1"]["state"], "over")
            self.ev("s1", "UserPromptSubmit", prompt="yes")
            out = stop("Restored. If you want, I can also move the cron jobs.")
            self.assertIn("an offer or a proposal", out["reason"])
            self.ev("s1", "UserPromptSubmit", prompt="what about the mail")
            marks.update_json("asks.json", lambda d: d.__setitem__("s1", {"text": "Move the mail now or on Sunday?", "t": time.time()}))
            self.assertIsNone(stop("Move the mail now or on Sunday?"))                     # it is on the card already
            self.ev("s1", "UserPromptSubmit", prompt="hm")
            self.assertIsNone(stop("Shall I go on?", stop_hook_active=True))
            self.cfg["ask"]["enforce"] = False
            self.ev("s1", "UserPromptSubmit", prompt="hm")
            self.assertIsNone(stop("Shall I go on?"))
        self.cfg["ask"]["enforce"] = True
        self.assertIsNone(self.ev("s9", "Stop", last_assistant_message="Shall I go on?"))  # not in a Herdr pane

    def test_an_agent_nobody_reads_is_not_sent_back(self):
        rows = [(1, 0, "??", "/sbin/launchd"), (10, 1, "ttys001", "-zsh"), (20, 10, "ttys001", "claude --resume abc"),
                (30, 20, "ttys001", "/bin/sh -c agentsoneq hook"), (31, 30, "ttys001", "python -m agentsoneq hook"),
                (40, 20, "ttys001", "/bin/zsh -c claude -p hi"), (41, 40, "ttys001", "claude -p hi"), (42, 41, "ttys001", "python hook"),
                (50, 10, "ttys001", "claude --print hi"), (51, 50, "ttys001", "python hook"), (60, 10, "ttys001", "python hook")]
        self.assertFalse(hooks.unattended(rows, 31))
        self.assertTrue(hooks.unattended(rows, 42))    # started by another agent
        self.assertTrue(hooks.unattended(rows, 51))    # a run with --print
        self.assertTrue(hooks.unattended(rows, 60))    # no agent above it

    def test_a_finished_background_task_does_not_become_the_agents_task(self):
        self.ev("s1", "UserPromptSubmit", prompt="fix the status file")
        self.ev("s1", "UserPromptSubmit", prompt="<task-notification> <task-id>b7</task-id> done")
        self.ev("s1", "UserPromptSubmit", prompt='<agent-message from="a3f1"> [Subagent hand-back] report')
        self.assertEqual(coord.load()["agents"]["s1"]["task"], "fix the status file")

    def test_disabled_and_garbage_are_silent(self):
        self.cfg["coordination"]["enabled"] = False
        self.assertIsNone(self.ev("s1", "UserPromptSubmit", prompt="x"))
        self.cfg["coordination"]["enabled"] = True
        self.assertIsNone(hooks.handle(self.cfg, {}))
        self.assertIsNone(self.ev("s1", "PreToolUse", tool_name="Bash", tool_input={"command": "ls"}))

    def test_install_is_idempotent_and_keeps_existing_hooks(self):
        s = Path(self.dir.name) / "settings.json"
        s.write_text(json.dumps({"env": {"X": "1"}, "hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "other"}]}]}}))
        self.assertIn("added hooks for 6 events", hooks.install(s))
        data = json.loads(s.read_text())
        self.assertEqual(data["env"], {"X": "1"})
        self.assertEqual(len(data["hooks"]["PreToolUse"]), 2)
        self.assertEqual(data["hooks"]["PreToolUse"][0]["hooks"][0]["command"], "other")
        self.assertIn("already installed", hooks.install(s))
        self.assertEqual(len(list(Path(self.dir.name).glob("settings.json.bak-*"))), 1)


BASE = "".join(f"line {i}\n" for i in range(1, 21))


class Merge(unittest.TestCase):
    def test_edit_away_from_their_change_fits(self):
        current = BASE.replace("line 2\n", "line two (theirs)\n")
        self.assertEqual(merge.analyze_edit(BASE, current, "line 15", "line fifteen")[0], "compatible")

    def test_edit_on_or_next_to_their_lines_conflicts(self):
        current = BASE.replace("line 10\n", "line ten (theirs)\n")
        self.assertEqual(merge.analyze_edit(BASE, current, "line 10\n", "x\n")[0], "conflict")   # text is gone
        self.assertEqual(merge.analyze_edit(BASE, current, "line 12\n", "x\n")[0], "adjacent")   # 2 lines away
        self.assertEqual(merge.analyze_edit(BASE, current, "line 12\n", "x\n", margin=0)[0], "compatible")
        self.assertEqual(merge.analyze_edit(BASE, current, "line 16\n", "x\n")[0], "compatible")

    def test_deletion_insertion_and_duplicates(self):
        deleted = BASE.replace("line 10\n", "")
        self.assertEqual(merge.analyze_edit(BASE, deleted, "line 11\n", "x\n")[0], "adjacent")
        self.assertEqual(merge.analyze_edit(BASE, deleted, "line 18\n", "x\n")[0], "compatible")
        dup = BASE + "line 3\n"                                    # they added a second "line 3"
        self.assertEqual(merge.analyze_edit(BASE, dup, "line 3\n", "x\n")[0], "conflict")
        self.assertEqual(merge.analyze_edit(None, BASE, "line 3", "x")[0], "unknown")
        self.assertEqual(merge.analyze_edit(BASE, BASE, "line 3", "x")[0], "compatible")

    def test_whole_file_write(self):
        theirs = BASE.replace("line 2\n", "line two\n")
        self.assertEqual(merge.analyze_write(BASE, theirs, BASE.replace("line 15\n", "mine\n"))[0], "merged")
        self.assertEqual(merge.analyze_write(BASE, theirs, theirs.replace("line 15\n", "mine\n"))[0], "compatible")
        self.assertEqual(merge.analyze_write(BASE, theirs, BASE.replace("line 2\n", "line TWO\n"))[0], "conflict")

    def test_hook_lets_a_fitting_edit_through_and_shows_their_diff(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"XDG_STATE_HOME": tmp}):
            os.environ.pop("HERDR_PANE_ID", None)
            cfg = cfgmod.load(Path("/nonexistent"))
            f = os.path.join(os.path.realpath(tmp), "f.md")
            Path(f).write_text(BASE)
            ev = lambda s, event, **kw: hooks.handle(cfg, {"hook_event_name": event, "session_id": s,
                                                           "cwd": os.path.dirname(f), **kw})
            read = {"tool_name": "Read", "tool_input": {"file_path": f}}
            edit = lambda old, new: {"tool_name": "Edit", "tool_input": {"file_path": f, "old_string": old, "new_string": new}}
            ev("B", "PostToolUse", **read)
            ev("A", "UserPromptSubmit", prompt="rename line two")
            ev("A", "PostToolUse", **read)
            Path(f).write_text(BASE.replace("line 2\n", "line two\n"))
            ev("A", "PostToolUse", **edit("line 2", "line two"))
            ok = ev("B", "PreToolUse", **edit("line 15", "line fifteen"))["hookSpecificOutput"]
            self.assertNotIn("permissionDecision", ok)
            self.assertIn("+line two", ok["additionalContext"])
            self.assertIn("rename line two", ok["additionalContext"])
            near = ev("B", "PreToolUse", **edit("line 3\n", "line three\n"))["hookSpecificOutput"]
            self.assertNotIn("permissionDecision", near)                    # next to their line: still applied
            self.assertIn("next to each other", near["additionalContext"])
            bad = ev("B", "PreToolUse", **edit("line 2\n", "line TWO\n"))["hookSpecificOutput"]
            self.assertEqual(bad["permissionDecision"], "deny")             # the very text is gone
            self.assertIn("Combine the two", bad["permissionDecisionReason"])
            self.assertIn("+line two", bad["permissionDecisionReason"])
            whole = {"tool_name": "Write", "tool_input": {"file_path": f, "content": BASE.replace("line 15\n", "mine\n")}}
            w = ev("B", "PreToolUse", **whole)["hookSpecificOutput"]
            self.assertEqual(w["permissionDecision"], "deny")               # a rewrite from an old view
            self.assertIn("both fit", w["permissionDecisionReason"])
            heard = ev("A", "PostToolUse", **read)["hookSpecificOutput"]["additionalContext"]
            self.assertIn("edited f.md after you", heard)                   # A is told at its next step
            self.assertIsNone(ev("A", "PostToolUse", **read))               # once


class AgentInfo(unittest.TestCase):
    def test_gather_reads_project_files_and_hides_secrets(self):
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(os.path.realpath(tmp)) / "outer" / "proj"
            (proj / ".claude" / "skills" / "build").mkdir(parents=True)
            (proj / ".claude" / "skills" / "build" / "SKILL.md").write_text("x")
            (proj.parent / ".claude" / "skills" / "shared").mkdir(parents=True)
            (proj.parent / ".claude" / "skills" / "shared" / "SKILL.md").write_text("x")
            (proj / ".claude" / "agents").mkdir()
            (proj / ".claude" / "agents" / "critic.md").write_text("x")
            (proj / "CLAUDE.md").write_text("a\nb\n")
            (proj / ".claude" / "settings.json").write_text(json.dumps({
                "hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "gate.py"}]}],
                          "Stop": [{"hooks": [{"type": "command", "command": "gate.py"}]}]},
                "permissions": {"defaultMode": "acceptEdits", "allow": ["a", "b"], "deny": ["c"]},
                "enabledPlugins": {"p@m": True, "off@m": False}}))
            (proj / ".mcp.json").write_text(json.dumps({"mcpServers": {
                "api": {"type": "http", "url": "https://x.example/mcp?token=SECRET", "headers": {"Authorization": "SECRET"}},
                "local": {"command": "/usr/bin/python3", "args": ["-m", "srv"], "env": {"KEY": "SECRET"}}}}))
            with mock.patch.object(agentinfo, "HOME", Path(os.path.realpath(tmp))):
                info = agentinfo.gather(str(proj))
                text = "\n".join(agentinfo.render(info, 100))
            self.assertEqual([s["name"] for s in info["skills"]], ["build", "shared"])
            self.assertEqual(info["subagents"][0]["name"], "critic")
            self.assertEqual(info["permissions"], {"mode": "acceptEdits", "allow": 2, "ask": 0, "deny": 1})
            self.assertEqual(info["plugins"], ["p@m"])
            self.assertEqual({m["name"]: m["run"] for m in info["mcp"]}, {"api": "https://x.example/mcp", "local": "python3 -m srv"})
            self.assertNotIn("SECRET", json.dumps(info) + text)
            self.assertIn("on PreToolUse(Bash), Stop", text)       # one command, two events, one entry
            self.assertIn("CLAUDE.md  (2 lines)", text)

    def test_stale_only_for_files_changed_after_start(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"XDG_STATE_HOME": tmp}), \
                mock.patch.object(agentinfo, "HOME", Path(tmp) / "home"):
            (Path(tmp) / ".claude").mkdir()
            f = Path(tmp) / ".claude" / "settings.json"
            f.write_text("{}")
            m = f.stat().st_mtime
            self.assertEqual(agentinfo.stale(tmp, m + 60), [])
            self.assertEqual(len(agentinfo.stale(tmp, m - 600)), 1)
            self.assertEqual(agentinfo.stale(tmp, None), [])

    def test_recap_below_the_message_is_not_the_message(self):
        rule = "─" * 40
        screen = "\n".join(["  Did the work.", "  Shall I go on?", "", "✻ Churned for 7m · done", "",
                            "※ recap: the goal is X. Next: decide.", "  second recap line", rule, "❯", rule, "  [Model] dir"])
        self.assertEqual(message_tail(screen).splitlines()[-1].strip(), "Shall I go on?")

    def test_numbered_tabs_get_the_skill_name(self):
        from agentsoneq import tick
        from agentsoneq.collect import Card, State, Tab
        st = State()
        st.tabs = [Tab("t1", "w", "1", 1), Tab("t2", "w", "builder", 2), Tab("t3", "w", "3", 3), Tab("t4", "w", "mine", 4)]
        st.cards = [Card("idle", "p", "1", workspace="w", tab="t1", agent="claude", skill="builder"),
                    Card("idle", "p", "3", workspace="w", tab="t3", agent="claude"),                    # no skill yet
                    Card("idle", "p", "mine", workspace="w", tab="t4", agent="claude", skill="critic"),  # named by hand
                    Card("shell", "p", "1", workspace="w", tab="t1", skill="x")]
        self.assertEqual(tick.tab_names(st), [("t1", "builder-2")])

    def test_stale_ignores_settings_a_session_applies_live(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"XDG_STATE_HOME": tmp}), \
                mock.patch.object(agentinfo, "HOME", Path(tmp) / "home"):
            (Path(tmp) / ".claude").mkdir()
            f = Path(tmp) / ".claude" / "settings.json"
            f.write_text('{"model": "a", "hooks": {}}')
            os.utime(f, (1000, 1000))
            self.assertEqual(agentinfo.stale(tmp, 2000), [])
            f.write_text('{"model": "b", "hooks": {}}')           # a model switch: applied live
            os.utime(f, (3000, 3000))
            self.assertEqual(agentinfo.stale(tmp, 2000), [])
            f.write_text('{"model": "b", "hooks": {"Stop": []}}')  # hooks: read at session start
            os.utime(f, (4000, 4000))
            self.assertEqual(len(agentinfo.stale(tmp, 2000)), 1)
            f.write_text('{"model": "c", "hooks": {"Stop": []}}')
            os.utime(f, (5000, 5000))
            self.assertEqual(len(agentinfo.stale(tmp, 2000)), 1)   # still stale, since 4000
            self.assertEqual(agentinfo.stale(tmp, 4500), [])       # a session started after the hooks change


class Skills(unittest.TestCase):
    def test_last_attributed_skill_read_incrementally(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"XDG_STATE_HOME": d}), \
                mock.patch.object(agentinfo, "TRANSCRIPTS", Path(d) / "projects"):
            f = Path(d) / "projects" / "-x" / "s1.jsonl"
            f.parent.mkdir(parents=True)
            f.write_text('{"attributionSkill":"inventor"}\n{"attributionSkill":"modeler"}\n')
            self.assertEqual(agentinfo.active_skills(["s1", "none"]), {"s1": "modeler"})
            with open(f, "a") as fh:
                fh.write('{"text":"no skill on this line"}\n')
            self.assertEqual(agentinfo.active_skills(["s1"]), {"s1": "modeler"})  # kept from the cache
            with open(f, "a") as fh:
                fh.write('{"attributionSkill":"critic"}\n')
            self.assertEqual(agentinfo.active_skills(["s1"]), {"s1": "critic"})

    def test_label_does_not_repeat_the_name(self):
        self.assertEqual(Card("idle", "p", "builder", skill="builder").label, "builder")
        self.assertEqual(Card("idle", "p", "inventor-jp", skill="modeler").label, "inventor-jp · modeler")
        self.assertEqual(Card("idle", "p", "tab 1").label, "tab 1")


class Vcs(unittest.TestCase):
    def test_status_letters(self):
        import shutil
        import subprocess
        if not shutil.which("git"):
            self.skipTest("git not installed")
        with tempfile.TemporaryDirectory() as d:
            d = os.path.realpath(d)
            run = lambda *a: subprocess.run(["git", "-C", d, *a], check=True, capture_output=True)
            run("init", "-q")
            (Path(d) / "tracked.txt").write_text("a")
            run("add", "tracked.txt")
            run("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x")
            (Path(d) / "tracked.txt").write_text("b")
            (Path(d) / "new file.txt").write_text("n")
            st = vcs_status(d)
            self.assertEqual(st, {os.path.join(d, "tracked.txt"): "M", os.path.join(d, "new file.txt"): "?"})
            self.assertEqual(vcs_status("/"), {})


class Theme(unittest.TestCase):
    HERDR = '''[theme]
name = "tokyo-night"

[theme.custom]
red = "#f00"
overlay1 = "#cdd6f4"  # agentsoneq: tab bar text

[ui.sidebar.spaces]
rows = [[{ token = "$aoq_mark_blue", fg = "#111111", bold = true }, { token = "$aoq_mark_white", bold = true }, "workspace"],
        [{ token = "$aoq_n_working", fg = "#222222" }, { token = "branch", fg = "#333333" }]]

[ui.sidebar.agents]
rows = [[{ token = "$aoq_status", rules = [{ starts_with = "needs", fg = "#444444" }, { starts_with = "other", fg = "#555555" }] }]]
'''

    def test_palette_follows_name_and_overrides(self):
        name, colors = theme.palette(self.HERDR)
        self.assertEqual(name, "tokyo-night")
        self.assertEqual(colors["blue"], "#7aa2f7")
        self.assertEqual(colors["red"], "#ff0000")          # [theme.custom] wins
        self.assertEqual(colors["overlay1"], "#697196")     # our own marked line is not the user's theme
        self.assertEqual(theme.palette('[theme]\nname = "Tokyo_Night Day"')[0], "tokyo-night-day")
        self.assertEqual(theme.palette('[theme]\nname = "nope"')[0], "catppuccin")
        self.assertEqual(theme.palette("not toml [")[0], "catppuccin")

    def test_auto_switch_uses_appearance(self):
        text = '[theme]\nauto_switch = true\ndark_name = "nord"\nlight_name = "one-light"\n[theme.custom.light]\nblue = "#000001"\n'
        self.assertEqual(theme.palette(text, "dark")[0], "nord")
        name, colors = theme.palette(text, "light")
        self.assertEqual((name, colors["blue"]), ("one-light", "#000001"))

    def test_roles_cover_every_project_color(self):
        for name in theme.PALETTES:
            r = theme.roles(theme.palette(f'[theme]\nname = "{name}"')[1])
            for color in cfgmod.COLORS:
                self.assertIn(color, r, name)
                self.assertGreaterEqual(theme.curses_color(r[color], 256), -1)
                self.assertLess(theme.curses_color(r[color], 8), 8)

    def test_colors_for_curses(self):
        self.assertEqual(theme.xterm256("#ff0000"), 196)
        self.assertEqual(theme.xterm256("#808080"), 244)
        self.assertEqual(theme.curses_color(None, 256), -1)
        self.assertEqual(theme.curses_color("lightred", 256), 9)
        self.assertEqual(theme.curses_color("lightred", 8), 1)
        self.assertEqual(theme.curses_color("#0000ee", 8), 4)

    def test_restyle_touches_only_aoq_colors(self):
        _, colors = theme.palette(self.HERDR)
        new = theme.restyle(self.HERDR, theme.roles(colors))
        self.assertIn('"$aoq_mark_blue", fg = "#7aa2f7"', new)
        named = theme.restyle(self.HERDR.replace("$aoq_mark_blue", "$aoq_space_blue"), theme.roles(colors))
        self.assertIn('"$aoq_space_blue", fg = "#7aa2f7"', named)
        self.assertIn('"$aoq_n_working", fg = "#9ece6a"', new)
        self.assertIn('starts_with = "needs", fg = "#ff0000"', new)
        self.assertIn('starts_with = "other", fg = "#555555"', new)   # not a status we know
        self.assertIn('token = "branch", fg = "#333333"', new)         # not ours
        self.assertIn('overlay1 = "#a9b1d6"  # agentsoneq: tab bar text', new)
        marked = self.HERDR.replace("[theme.custom]", '[theme.custom]\nsidebar_bg = "#ffffff" # agentsoneq')
        self.assertIn('sidebar_bg = "#1a1b26" # agentsoneq', theme.restyle(marked, theme.roles(theme.palette(marked)[1])))
        marked = marked.replace("tokyo-night", "terminal")
        self.assertIn('sidebar_bg = "reset" # agentsoneq', theme.restyle(marked, theme.roles(theme.palette(marked)[1])))
        self.assertEqual(theme.restyle(new, theme.roles(theme.palette(new)[1])), new)  # settles after one pass

    def test_terminal_theme_gets_neutral_sidebar_colors(self):
        text = self.HERDR.replace("tokyo-night", "terminal")
        new = theme.restyle(text, theme.roles(theme.palette(text)[1]))
        self.assertIn('"$aoq_mark_blue", fg = "#1f74ed"', new)

    def test_sync_writes_once_and_keeps_a_backup(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "config.toml"
            path.write_text(self.HERDR, encoding="utf-8")
            cfg = {"theme": {"herdr_config": str(path), "appearance": "dark"}}
            self.assertTrue(theme.sync(cfg))
            self.assertFalse(theme.sync(cfg))
            self.assertEqual(Path(str(path) + ".before-agentsoneq").read_text(encoding="utf-8"), self.HERDR)
            self.assertEqual(theme.load(cfg)[1]["blue"], "#7aa2f7")

class Badge(unittest.TestCase):
    TERMINAL = "/System/Applications/Utilities/Terminal.app"
    ROWS = [
        (100, 1, "??", TERMINAL + "/Contents/MacOS/Terminal"),
        (200, 100, "ttys004", "login -pf me"),
        (201, 200, "ttys004", "-zsh"),
        (202, 201, "ttys004", "herdr"),
        (300, 1, "??", "/opt/homebrew/bin/herdr server"),
        (301, 300, "ttys002", "-zsh"),
        (302, 301, "ttys002", "claude"),
        (303, 302, "ttys002", "herdr api snapshot"),
    ]

    def setUp(self):
        from agentsoneq import badge
        self.badge = badge
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        for p in (mock.patch.dict(os.environ, {"XDG_STATE_HOME": self.dir.name}), mock.patch.object(badge.sys, "platform", "darwin"),
                  mock.patch.object(badge.tools, "tty_processes", return_value=self.ROWS),
                  mock.patch.object(badge, "native_app", return_value=None)):  # not whatever this machine has installed
            p.start()
            self.addCleanup(p.stop)
        self.alive = False
        self.built, self.opened = [], []
        for name, fake in (("process_command", lambda pid: f"{marks.state_dir()}/{badge.APP}/Contents/MacOS/applet" if self.alive else ""),
                           ("build_applet", lambda src, app: (self.built.append(app), app.mkdir(exist_ok=True)) and True),
                           ("open_hidden", self.opened.append)):
            p = mock.patch.object(badge.tools, name, side_effect=fake)
            p.start()
            self.addCleanup(p.stop)

    def cfg(self, on=True):
        cfg = cfgmod.merge(cfgmod.DEFAULTS, {})
        cfg["notify"]["badge"] = on
        return cfg

    def test_the_terminal_is_the_application_above_a_herdr_client(self):
        self.assertEqual(self.badge.terminal(self.ROWS), {"pid": 100, "app": self.TERMINAL, "tty": "/dev/ttys004"})

    def test_a_herdr_command_run_in_a_pane_is_not_a_client(self):
        self.assertEqual(self.badge.terminal([r for r in self.ROWS if r[0] != 202]), {})

    def test_the_script_knows_its_state_file_and_its_build(self):
        text, build = self.badge.source(Path('/tmp/a "b"/badge.json'))
        self.assertIn('var STATE = "/tmp/a \\"b\\"/badge.json";', text)
        self.assertIn(f'var BUILD = "{build}";', text)
        self.assertNotEqual(build, self.badge.source(Path("/tmp/other/badge.json"))[1])

    def test_the_heartbeat_keeps_the_script_that_starts_herdr_in_the_folder_of_the_config(self):
        cfg = self.cfg()
        cfg["notify"]["badge_dir"] = self.dir.name + "/my work"
        cfg["herdr_bin"] = __file__     # any file that exists
        self.badge.update(cfg, 0, now=1000.0)
        script = marks.state_dir() / self.badge.STARTER
        self.assertTrue(os.access(script, os.X_OK))
        lines = script.read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines[0], "#!/bin/sh")
        self.assertIn(f"cd '{self.dir.name}/my work' 2>/dev/null || cd", lines)
        self.assertIn(__file__, lines)
        self.assertTrue(any("to startup settings" in ln and ln.endswith(''' "$(tty)" '' >/dev/null 2>&1''') for ln in lines), lines)
        written = script.stat().st_mtime_ns
        self.badge.update(cfg, 0, now=1010.0)            # unchanged: not written again
        self.assertEqual(script.stat().st_mtime_ns, written)
        cfg["notify"]["badge_dir"], cfg["notify"]["badge_profile"] = "", "Clear Dark"
        self.badge.update(cfg, 0, now=1020.0)
        self.assertTrue(any("to settings set (item 2 of a)" in ln and ''' "$(tty)" 'Clear Dark' ''' in ln
                            for ln in script.read_text(encoding="utf-8").splitlines()))
        self.assertIn(f"cd {Path.home()} 2>/dev/null || cd", script.read_text(encoding="utf-8").splitlines())

    def test_without_herdr_installed_there_is_no_script(self):
        with mock.patch.object(self.badge.tools, "find_bin", return_value=None):
            self.badge.update(self.cfg(), 0, now=1000.0)
        self.assertFalse((marks.state_dir() / self.badge.STARTER).exists())

    def test_the_application_looks_for_the_terminal_the_way_the_heartbeat_does(self):
        text, _ = self.badge.source(Path("/tmp/badge.json"))
        self.assertIn(f"var INSIDE_APP = '{self.badge.INSIDE_APP}';", text)
        self.assertIn("replace(/[^\\/]*$/, '" + self.badge.STARTER + "')", text)

    def test_the_heartbeat_writes_the_count_and_starts_the_application_once(self):
        self.badge.update(self.cfg(), 3, now=1000.0)
        d = marks.read_json("badge.json")
        self.assertEqual((d["on"], d["count"], d["at"], d["pid"], d["tty"]), (True, 3, 1000.0, 100, "/dev/ttys004"))
        self.assertEqual((len(self.built), len(self.opened)), (1, 1))
        self.assertEqual(d["built"], d["build"])
        self.badge.update(self.cfg(), 4, now=1010.0)     # still starting: not started twice
        self.assertEqual((marks.read_json("badge.json")["count"], len(self.opened)), (4, 1))
        marks.update_json("badge-helper.json", lambda h: h.update(pid=4242))
        self.alive = True
        self.badge.update(self.cfg(), 4, now=2000.0)     # running: left alone
        self.assertEqual(len(self.opened), 1)
        self.alive = False
        self.badge.update(self.cfg(), 0, now=3000.0)     # gone: started again, from the application built before
        self.assertEqual((len(self.built), len(self.opened)), (1, 2))

    def test_turned_off_it_tells_the_application_to_quit_and_then_writes_nothing(self):
        self.badge.update(self.cfg(False), 3, now=1000.0)
        self.assertEqual(marks.read_json("badge.json"), {})
        self.badge.update(self.cfg(), 3, now=1000.0)
        self.badge.update(self.cfg(False), 3, now=1010.0)
        self.assertEqual((marks.read_json("badge.json")["on"], marks.read_json("badge.json")["at"]), (False, 1010.0))
        self.badge.update(self.cfg(False), 3, now=1020.0)
        self.assertEqual((marks.read_json("badge.json")["at"], len(self.opened)), (1010.0, 1))

    def test_nothing_happens_on_another_system(self):
        with mock.patch.object(self.badge.sys, "platform", "linux"):
            self.badge.update(self.cfg(), 3, now=1000.0)
        self.assertEqual((marks.read_json("badge.json"), self.opened), ({}, []))

    def test_the_switch_must_be_true_or_false(self):
        path = Path(self.dir.name) / "config.toml"
        path.write_text('[notify]\nbadge = "yes"\n', encoding="utf-8")
        with self.assertRaises(cfgmod.ConfigError):
            cfgmod.load(path)
        path.write_text('[notify]\nbadge_dir = 3\n', encoding="utf-8")
        with self.assertRaises(cfgmod.ConfigError):
            cfgmod.load(path)


class BoardView(unittest.TestCase):
    """The board drawn on a made-up screen, with the demo team."""

    class Screen:
        def __init__(self, h, w):
            self.size, self.rows = (h, w), {}

        def getmaxyx(self):
            return self.size

        def addnstr(self, y, x, text, n, attr=0):
            self.rows[y] = self.rows.get(y, "") + " " + text[:n]

    def draw(self, column, h):
        import copy
        from agentsoneq.app import App
        from agentsoneq.board import COLUMNS
        app = App(copy.deepcopy(cfgmod.DEFAULTS), "board", False, True)
        app.collect_once()
        board = app.views["board"]
        board.x, board.y = [k for k, _, _ in COLUMNS].index(column), 0
        scr = self.Screen(h, 400)
        with mock.patch("curses.color_pair", lambda n: 0):
            board.draw(scr)
        return board, "\n".join(scr.rows[y] for y in sorted(scr.rows))

    def test_the_selected_card_is_in_a_column_longer_than_the_window(self):
        board, text = self.draw("idle", 10)     # room for one card in a column
        self.assertGreater(len(board.cols["idle"]), 1)
        self.assertIn(f"… {len(board.cols['idle']) - 1} more", text)

    def test_the_cards_below_the_selected_one_keep_their_column(self):
        board, text = self.draw("idle", 60)
        elsewhere = sum(1 for k in ("attention", "working") for c in board.cols[k] if c.modified)
        self.assertEqual(text.count("last active"), elsewhere)
        self.assertEqual(text.count("done "), len(board.cols["idle"]))

    def test_a_click_right_after_the_cards_moved_only_selects(self):
        board, _ = self.draw("attention", 60)
        app = board.app
        x0, _, y0, _, i, j, first = board.cards[0]
        board.moved_at -= 5   # the cards have stood still for a while
        with mock.patch.object(app, "focus", return_value=True) as focus:
            import curses
            self.assertTrue(board.key(None, curses.KEY_MOUSE, (x0 + 1, y0, curses.BUTTON1_CLICKED)))
            self.assertIs(focus.call_args.args[0], first)
            # another card arrives above it, so the click lands on a card the user did not see there
            app.state.cards.insert(0, copy.copy(app.state.cards[0]))
            app.state.cards[0].pane, app.state.cards[0].name = "w9:p9", "aaa-new"
            scr = self.Screen(60, 400)
            with mock.patch("curses.color_pair", lambda n: 0):
                board.draw(scr)
            focus.reset_mock()
            self.assertFalse(board.key(None, curses.KEY_MOUSE, (x0 + 1, y0, curses.BUTTON1_CLICKED)))
            focus.assert_not_called()
            self.assertIn("moved as you clicked", app.message)
            board.moved_at -= 5
            self.assertTrue(board.key(None, curses.KEY_MOUSE, (x0 + 1, y0, curses.BUTTON1_CLICKED)))
            focus.assert_called_once()

    def test_two_panes_on_one_conversation_say_so(self):
        from agentsoneq.app import App
        import copy
        app = App(copy.deepcopy(cfgmod.DEFAULTS), "board", False, True)
        app.collect_once()
        board = app.views["board"]
        app.state.cards[1].twin = "auth-refactor"
        scr = self.Screen(60, 400)
        with mock.patch("curses.color_pair", lambda n: 0):
            board.draw(scr)
        self.assertIn("same conversation as auth-refactor", "\n".join(scr.rows.values()))

    def test_a_view_that_fails_to_draw_leaves_the_board_running(self):
        from agentsoneq.app import App

        class Broken:
            def draw(self, scr):
                raise KeyError(2)

        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"XDG_STATE_HOME": d}):
            import copy
            app = App(copy.deepcopy(cfgmod.DEFAULTS), "board", True, True)
            note = app.draw_view(Broken(), None)
            self.assertIn("KeyError: 2", note)
            self.assertIn("KeyError: 2", (Path(d) / "agentsoneq" / "board.error").read_text())
            self.assertEqual(app.draw_view(mock.Mock(), None), "")



class Here(unittest.TestCase):
    def test_a_symlinked_herdr_config_stays_a_symlink(self):
        from agentsoneq import theme
        with tempfile.TemporaryDirectory() as d:
            real = Path(d) / "dotfiles" / "herdr.toml"
            real.parent.mkdir()
            real.write_text('[theme]\nname = "catppuccin"\n', encoding="utf-8")
            os.chmod(real, 0o600)
            link = Path(d) / "config.toml"
            link.symlink_to(real)
            self.assertTrue(theme.set_accent({"theme": {"herdr_config": str(link)}}, "#198b35"))
            self.assertTrue(link.is_symlink())
            self.assertIn('accent = "#198b35"', real.read_text(encoding="utf-8"))
            self.assertEqual(real.stat().st_mode & 0o777, 0o600)

    def test_here_runs_without_the_command_line_imports(self):
        code = ("import sys; sys.argv = ['agentsoneq', 'here']; from agentsoneq import __main__ as m; "
                "from agentsoneq import here; here.run = lambda cfg: 0; m.main(); print('agentsoneq.cli' in sys.modules)")
        env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parent.parent)}
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env)
        self.assertEqual(out.stdout.strip(), "False", out.stderr)

    def test_the_tab_bar_names_the_focused_project(self):
        from agentsoneq.cli import here_text
        cfg = copy.deepcopy(cfgmod.DEFAULTS)
        cfg["projects"] = {"api": {"color": "green"}}
        snap = {"focused_workspace_id": "w2", "workspaces": [
            {"workspace_id": "w1", "label": cfg["dock"]["label"]}, {"workspace_id": "w2", "label": "api "}]}
        self.assertEqual(here_text(cfg, snap), "🅐 api")
        self.assertEqual(here_text(cfg, {**snap, "focused_workspace_id": "w1"}), "")  # the board's own workspace
        self.assertEqual(here_text(cfg, None), "")

    def test_the_accent_follows_the_project_and_comes_back(self):
        from agentsoneq.theme import accent_text
        import tomllib
        text = '[theme]\nname = "terminal"\n\n[theme.custom]\nsurface0 = "#2e3443"\naccent = "#e0e0e0"\n\n[ui]\nx = 1\n'
        green = accent_text(text, "#198b35")
        self.assertEqual(tomllib.loads(green)["theme"]["custom"]["accent"], "#198b35")
        self.assertEqual(tomllib.loads(accent_text(green, "#e72a3a"))["theme"]["custom"]["accent"], "#e72a3a")
        back = accent_text(green, None)
        self.assertEqual(tomllib.loads(back)["theme"]["custom"]["accent"], "#e0e0e0")
        self.assertEqual(accent_text(back, None), back)
        self.assertEqual(accent_text(text, None), text)  # never touched: left alone
        added = accent_text('[theme]\nname = "terminal"\n', "#198b35")
        self.assertEqual(tomllib.loads(added)["theme"]["custom"]["accent"], "#198b35")
        noline = accent_text('[theme.custom]\nsurface0 = "#111111"\n[ui]\n', "#198b35")
        self.assertEqual(tomllib.loads(noline)["theme"]["custom"], {"surface0": "#111111", "accent": "#198b35"})


class OwnWindow(unittest.TestCase):
    def test_the_desktop_entry_starts_herdr_in_a_window_with_its_own_class(self):
        from agentsoneq import desktop
        text = desktop.entry("/usr/bin/kitty", ["--class", "agentsoneq"], "agentsoneq", "/opt/my tools/herdr", "/home/me")
        self.assertIn('Exec=/usr/bin/kitty --class agentsoneq "/opt/my tools/herdr"\n', text)
        self.assertIn("StartupWMClass=agentsoneq\n", text)
        self.assertIn("Icon=agentsoneq\n", text)
        self.assertTrue(desktop.ICON.exists())

    def test_with_the_app_installed_the_count_goes_to_it_and_no_script_icon_starts(self):
        from agentsoneq import badge
        cfg = copy.deepcopy(cfgmod.DEFAULTS)
        cfg["notify"]["badge"] = True
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"XDG_STATE_HOME": d}), \
                mock.patch.object(badge.sys, "platform", "darwin"), \
                mock.patch.object(badge, "native_app", return_value=Path(d, "AgentsOneQ.app")), \
                mock.patch.object(badge, "start") as start:
            badge.update(cfg, 3, now=1000.0)
            self.assertEqual(marks.read_json("app.json")["count"], 3)
            start.assert_not_called()


class FileLinks(unittest.TestCase):
    def test_a_file_link_gives_its_path(self):
        from agentsoneq.tools import link_path
        with tempfile.TemporaryDirectory() as d:
            f = Path(d, "a b.md")
            f.write_text("x")
            url = "file://" + str(f).replace(" ", "%20")
            self.assertEqual(link_path(url), str(f))
            self.assertEqual(link_path(url + ":12"), str(f))
            self.assertEqual(link_path(url + ":12:3"), str(f))
            self.assertEqual(link_path(url + "#L4"), str(f))
            self.assertEqual(link_path("file://localhost" + str(f)), str(f))
        self.assertEqual(link_path("file:///tmp/caf%C3%A9"), "/tmp/café")
        self.assertIsNone(link_path("https://example.com/a.md"))
        self.assertIsNone(link_path("file://some-other-host/etc/hosts"))

    def test_open_link_opens_the_file_and_refuses_other_links(self):
        from agentsoneq import cli
        with tempfile.TemporaryDirectory() as d, mock.patch("subprocess.Popen") as popen, mock.patch("sys.stderr"):
            self.assertEqual(cli.main(["open-link", "file://" + d]), 0)
            self.assertEqual(popen.call_args.args[0][1], d)
            self.assertEqual(cli.main(["open-link", "https://example.com"]), 2)
            self.assertEqual(cli.main(["open-link", "file://" + d + "/missing.md"]), 1)
            self.assertEqual(popen.call_count, 1)


class NoTerminal(unittest.TestCase):
    def test_a_full_screen_view_without_a_terminal_says_so(self):
        from agentsoneq import app
        with mock.patch("sys.stdin.isatty", return_value=False), mock.patch("sys.stderr") as err, \
                mock.patch("curses.wrapper") as wrapper:
            self.assertEqual(app.run({}, "tree", False), 1)
        wrapper.assert_not_called()
        self.assertIn("needs a terminal", "".join(c.args[0] for c in err.write.call_args_list))


if __name__ == "__main__":
    unittest.main()
