"""Unsaved edits: a live event is edited on a hidden copy and applied only on Save (this / future / all)."""
import json
import time
from datetime import datetime, timedelta
from pathlib import Path
from unittest import IsolatedAsyncioTestCase, TestCase

from test_features import DatabaseFixture, core

ROOT = Path(__file__).resolve().parents[1]


class StagingTests(DatabaseFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.now = int(time.time())
        self.tz = self.db.tz(1)

    def live(self, **kw):
        eid = self.event(message_id=500, **kw)
        main = self.db.add_slot(eid, 'Mainball', '🎮', 2)
        flex = self.db.add_slot(eid, 'Flex', '🏹', 3)
        return eid, main, flex

    def staged_ev(self, copy):
        ev = dict(self.db.event(copy))
        ev.update(status='open', _staged=True)
        return ev

    def audit_count(self):
        return self.db.one('SELECT COUNT(*) AS n FROM event_audit')['n']

    # ------------------------------------------------------------------ copy
    def test_edits_on_the_copy_change_nothing_until_saved(self):
        eid, main, _ = self.live()
        self.db.put_signup(eid, 1, main, 'A')
        before_audit = self.audit_count()
        copy, base = core.begin_edit(eid)
        self.assertEqual(self.db.event(copy)['status'], 'edit')
        self.db.update_event(copy, title='Renamed', reminder_min=60)
        cslots = self.db.slots(copy)
        self.db.update_slot(cslots[0]['id'], max=10)
        self.assertEqual(self.db.event(eid)['title'], 'Nodewar')
        self.assertEqual(self.db.slot(main)['max'], 2)
        self.assertEqual(self.audit_count(), before_audit)  # working copies are not history
        ch = core.staged_changes(copy, base)
        self.assertEqual(ch['fields'], {'title': 'Renamed', 'reminder_min': 60})
        self.assertEqual(ch['slot_updates'], {main: {'max': 10}})
        core.discard_edit(copy)
        self.assertIsNone(self.db.event(copy))
        self.assertEqual(self.db.event(eid)['title'], 'Nodewar')

    def test_save_applies_fields_and_slots_and_keeps_signups(self):
        eid, main, flex = self.live()
        self.db.put_signup(eid, 1, main, 'A')
        self.db.put_signup(eid, 2, flex, 'B')
        copy, base = core.begin_edit(eid)
        self.db.update_event(copy, title='Siege', channel_id=200)
        cmain, cflex = self.db.slots(copy)
        self.db.update_slot(cmain['id'], name='Main', max=5)
        self.db.run('DELETE FROM slots WHERE id=?', cflex['id'])
        self.db.add_slot(copy, 'Shai', '🍣', 4)
        res = core.commit_edit(copy, base, 'this')
        ev = self.db.event(eid)
        self.assertEqual((ev['title'], ev['channel_id']), ('Siege', 200))
        self.assertEqual(res['moved'], {eid: 100})
        self.assertEqual([(s['name'], s['max']) for s in self.db.slots(eid)], [('Main', 5), ('Shai', 4)])
        self.assertEqual(self.db.slots(eid)[0]['id'], main)            # same slot, so signups stay
        self.assertEqual(self.db.signup(eid, 1)['slot_id'], main)
        self.assertIsNone(self.db.signup(eid, 2))                        # removed slot drops its signups
        self.assertIsNone(self.db.event(copy))
        self.assertEqual(self.db.one("SELECT COUNT(*) AS n FROM events WHERE status='edit'")['n'], 0)
        actions = {r['action'] for r in self.records(eid)}
        self.assertIn('Event updated', actions)

    def test_reorder_only(self):
        eid, main, flex = self.live()
        copy, base = core.begin_edit(eid)
        cmain, cflex = self.db.slots(copy)
        self.db.update_slot(cmain['id'], position=1)
        self.db.update_slot(cflex['id'], position=0)
        core.commit_edit(copy, base)
        self.assertEqual([s['id'] for s in self.db.slots(eid)], [flex, main])

    # ---------------------------------------------------------------- series
    def series_setup(self):
        start = self.now + 3 * 86400
        a, main, _ = self.live(start_ts=start, end_ts=start + 7200)
        sid = self.series(a, next_start_ts=start + 7 * 86400)
        later = self.event(message_id=501, start_ts=start + 86400, end_ts=start + 86400 + 7200, series_id=sid)
        self.db.add_slot(later, 'Mainball', '🎮', 2)
        self.db.add_slot(later, 'Flex', '🏹', 3)
        earlier = self.event(message_id=502, start_ts=self.now + 3600, end_ts=self.now + 7200, series_id=sid)
        self.db.add_slot(earlier, 'Mainball', '🎮', 2)
        self.db.update_series(sid, last_event_id=later)
        return a, sid, later, earlier

    def retime(self, copy, hour=22, minute=30):
        ev = self.db.event(copy)
        d = datetime.fromtimestamp(ev['start_ts'], self.tz).replace(hour=hour, minute=minute)
        start = int(d.timestamp())
        self.db.update_event(copy, start_ts=start, end_ts=start + 3600)
        return start

    def test_this_event_only_keeps_future_repeats_on_the_old_setup(self):
        a, sid, later, earlier = self.series_setup()
        copy, base = core.begin_edit(a)
        self.db.update_event(copy, title='Only this one')
        self.db.update_slot(self.db.slots(copy)[0]['id'], max=9)
        res = core.commit_edit(copy, base, 'this')
        self.assertEqual(res['events'], [a])
        self.assertEqual(self.db.event(a)['title'], 'Only this one')
        self.assertEqual(self.db.event(later)['title'], 'Nodewar')
        setup = json.loads(self.db.series(sid)['setup'])
        self.assertEqual(setup['fields']['title'], 'Nodewar')
        self.assertEqual(setup['slots'][0]['max'], 2)
        nxt = core.clone_event(later, self.now + 20 * 86400, setup)  # what the next repeat is made from
        self.assertEqual(self.db.event(nxt)['title'], 'Nodewar')
        self.assertEqual([s['max'] for s in self.db.slots(nxt)], [2, 3])

    def test_this_and_future_updates_later_events_and_new_repeats(self):
        a, sid, later, earlier = self.series_setup()
        copy, base = core.begin_edit(a)
        self.db.update_event(copy, title='T2 Nodewar')
        self.db.update_slot(self.db.slots(copy)[1]['id'], max=8)
        start = self.retime(copy)
        res = core.commit_edit(copy, base, 'future')
        self.assertEqual(sorted(res['events']), sorted([a, later]))
        self.assertEqual(self.db.event(a)['start_ts'], start)
        lt = datetime.fromtimestamp(self.db.event(later)['start_ts'], self.tz)
        self.assertEqual((lt.hour, lt.minute), (22, 30))
        self.assertEqual(self.db.event(later)['end_ts'] - self.db.event(later)['start_ts'], 3600)
        self.assertEqual(self.db.event(later)['title'], 'T2 Nodewar')
        self.assertEqual([s['max'] for s in self.db.slots(later)], [2, 8])
        self.assertEqual(self.db.event(earlier)['title'], 'Nodewar')      # earlier dates are left alone
        ser = self.db.series(sid)
        self.assertEqual(json.loads(ser['setup'])['fields']['title'], 'T2 Nodewar')
        nt = datetime.fromtimestamp(ser['next_start_ts'], self.tz)
        self.assertEqual((nt.hour, nt.minute), (22, 30))
        self.assertGreater(ser['next_start_ts'], self.db.event(later)['start_ts'])

    def test_all_events_in_series(self):
        a, sid, later, earlier = self.series_setup()
        copy, base = core.begin_edit(a)
        self.db.update_event(copy, color=0x123456)
        res = core.commit_edit(copy, base, 'all')
        self.assertEqual(sorted(res['events']), sorted([a, later, earlier]))
        self.assertTrue(all(self.db.event(e)['color'] == 0x123456 for e in (a, later, earlier)))
        # Mainball exists in the earlier event; Flex doesn't and isn't invented there
        self.assertEqual([s['name'] for s in self.db.slots(earlier)], ['Mainball'])

    def test_repeat_days_need_future_or_all(self):
        a, sid, later, earlier = self.series_setup()
        for scope, expected in (('this', '[5, 6]'), ('future', '[0, 2]')):
            copy, base = core.begin_edit(a)
            core.set_repeat(self.staged_ev(copy), self.tz, repeat='weekly', days=[0, 2])
            self.assertEqual(self.db.series(sid)['days'], '[5, 6]')        # not before Save
            core.commit_edit(copy, base, scope)
            self.assertEqual(self.db.series(sid)['days'], expected)
        self.assertEqual(self.db.one('SELECT COUNT(*) AS n FROM series WHERE shadow=1')['n'], 0)

    def test_one_time_event_made_weekly_on_save(self):
        eid, _, _ = self.live()
        copy, base = core.begin_edit(eid)
        core.set_repeat(self.staged_ev(copy), self.tz, repeat='weekly', days=[5])
        self.assertEqual(self.db.one('SELECT COUNT(*) AS n FROM series WHERE active=1 AND shadow=0')['n'], 0)
        core.commit_edit(copy, base, 'this')
        ser = self.db.series(self.db.event(eid)['series_id'])
        self.assertEqual((ser['active'], ser['shadow'], ser['last_event_id'], ser['days']), (1, 0, eid, '[5]'))

    def test_stop_repeating_on_save(self):
        a, sid, later, earlier = self.series_setup()
        copy, base = core.begin_edit(a)
        core.set_repeat(self.staged_ev(copy), self.tz, repeat='once')
        self.assertEqual(self.db.series(sid)['active'], 1)
        core.commit_edit(copy, base, 'future')
        self.assertEqual(self.db.series(sid)['active'], 0)

    def test_stale_copies_are_cleaned_up(self):
        a, sid, later, earlier = self.series_setup()
        copy, base = core.begin_edit(a)
        self.db.update_event(copy, created_at=self.now - 7200)
        core.drop_stale_edits(self.now - 3600)
        self.assertIsNone(self.db.event(copy))
        self.assertEqual(self.db.one('SELECT COUNT(*) AS n FROM series WHERE shadow=1')['n'], 0)
        self.assertIsNotNone(self.db.series(sid))

    def test_deleted_while_editing(self):
        eid, _, _ = self.live()
        copy, base = core.begin_edit(eid)
        self.db.run('DELETE FROM events WHERE id=?', eid)
        with self.assertRaises(core.UserError):
            core.commit_edit(copy, base, 'this')


class DraftStagingTests(DatabaseFixture, TestCase):
    def staged(self, copy):
        ev = dict(self.db.event(copy)); ev.update(status='draft', _staged=True); return ev

    def test_draft_edits_wait_for_save_and_repeat_is_kept_inactive(self):
        tz = self.db.tz(1)
        d = self.event(status='draft', message_id=None)
        copy, base = core.begin_edit(d)
        self.db.update_event(copy, title='Later')
        core.set_repeat(self.staged(copy), tz, repeat='weekly', days=[2])
        self.assertEqual(self.db.event(d)['title'], 'Nodewar')
        self.assertIsNone(self.db.event(d)['series_id'])
        core.commit_edit(copy, base, 'this')
        ser = self.db.series(self.db.event(d)['series_id'])
        self.assertEqual(self.db.event(d)['title'], 'Later')
        self.assertEqual((ser['active'], ser['shadow'], ser['days'], ser['last_event_id']), (0, 0, '[2]', d))
        copy, base = core.begin_edit(d)
        core.set_repeat(self.staged(copy), tz, repeat='once')
        core.commit_edit(copy, base, 'this')
        self.assertIsNone(self.db.event(d)['series_id'])
        self.assertEqual(self.db.one('SELECT COUNT(*) AS n FROM series')['n'], 0)


class TemplateFileTests(TestCase):
    def test_generic_templates_file(self):
        templates = json.loads((ROOT / 'templates.default.json').read_text(encoding='utf-8'))
        self.assertEqual(list(templates), ['event', 'raid'])
        self.assertEqual([n for n, t in templates.items() if t.get('default')], ['event'])
        for name, t in templates.items():
            self.assertEqual(name, name.lower())
            self.assertLessEqual(len(t['slots']), 20)
            self.assertTrue(t['slots'])
            for s in t['slots']:
                self.assertTrue(s['name'] and s['emoji'])
                self.assertGreaterEqual(s['max'], 0)


class CommandAccessTests(TestCase):
    def test_every_command_but_my_events_is_for_managers(self):
        import ast
        seen = {}
        for f in ('commands.py', 'settings_panel.py'):
            for node in ast.parse((ROOT / 'eventbot' / f).read_text(encoding='utf-8')).body:
                if not isinstance(node, ast.AsyncFunctionDef):
                    continue
                for deco in node.decorator_list:
                    if isinstance(deco, ast.Call) and ast.unparse(deco.func) == 'bot.tree.command':
                        name = next(ast.literal_eval(k.value) for k in deco.keywords if k.arg == 'name')
                        body = ast.unparse(node.body[:4])
                        seen[name] = 'is_manager(' in body or 'guild_permissions' in body
        self.assertEqual(sorted(seen), ['event-create', 'event-scheduled', 'event-settings', 'events', 'my-events'])
        self.assertFalse(seen.pop('my-events'))
        self.assertTrue(all(seen.values()), seen)


class TimeDateFieldTests(DatabaseFixture, IsolatedAsyncioTestCase):
    async def run_form(self, eid, **values):
        from types import SimpleNamespace
        from unittest.mock import AsyncMock
        panel = SimpleNamespace(ev=self.db.event(eid), review=AsyncMock())
        form = dict(date='', days=[], start='20:00', end='22:00', post='')
        form.update(values)
        await core.apply_time_values(panel, None, form)
        return panel.review.call_args.args[1]

    def day(self, ts):
        return datetime.fromtimestamp(ts, self.db.tz(1)).date()

    async def test_one_time_event_on_a_chosen_date(self):
        target = (datetime.now(self.db.tz(1)) + timedelta(days=20)).date()
        d = self.event(status='draft', message_id=None, needs_time=1)
        changes = await self.run_form(d, date=target.isoformat())
        self.assertEqual(self.day(changes['start_ts']), target)
        self.assertEqual(datetime.fromtimestamp(changes['start_ts'], self.db.tz(1)).strftime('%H:%M'), '20:00')

    async def test_repeating_event_starts_on_first_ticked_day_from_the_date(self):
        target = (datetime.now(self.db.tz(1)) + timedelta(days=20)).date()
        want = (target.weekday() + 2) % 7
        d = self.event(status='draft', message_id=None, needs_time=1)
        changes = await self.run_form(d, date=target.isoformat(), days=[want])
        got = self.day(changes['start_ts'])
        self.assertEqual(got.weekday(), want)
        self.assertTrue(target <= got < target + timedelta(days=7))

    async def test_existing_event_keeps_or_moves_its_date(self):
        eid = self.event()
        saved = self.day(self.db.event(eid)['start_ts'])
        changes = await self.run_form(eid, start='21:30')
        self.assertEqual(self.day(changes['start_ts']), saved)
        moved = saved + timedelta(days=5)
        changes = await self.run_form(eid, date=moved.isoformat())
        self.assertEqual(self.day(changes['start_ts']), moved)
