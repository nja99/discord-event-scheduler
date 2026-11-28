"""Regression checks for FIFO queues, server settings and immutable start rosters."""
import csv
import io
import json
import sqlite3
import time
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from test_features import DatabaseFixture, core
from eventbot.audit import audit_actor, read_history
from eventbot.rosters import capture_started_rosters, read_start_rosters


def member(uid, roles=()):
    return SimpleNamespace(id=uid, display_name=f'Member {uid}',
                           roles=[SimpleNamespace(id=r) for r in roles], bot=False)


class QueueTests(DatabaseFixture, TestCase):
    def test_rejoining_goes_to_tail(self):
        eid = self.event()
        sid = self.db.add_slot(eid, 'Flex', '🏹', 1)
        ev, slot = self.db.event(eid), self.db.slot(sid)
        for uid in (1, 2, 3):
            core.do_join(ev, slot, member(uid))
        core.do_leave(ev, member(2))
        core.do_join(ev, slot, member(2))
        self.assertEqual([r['user_id'] for r in self.db.waitlist(sid)], [3, 2])
        self.assertEqual(core.do_leave(ev, member(1)).promoted, [(3, 'Flex')])

    def test_clock_changes_and_restart_do_not_reorder_queue(self):
        eid = self.event()
        sid = self.db.add_slot(eid, 'Flex', '🏹', 1)
        self.db.put_signup(eid, 1, sid, 'Current')
        for uid, timestamp in ((2, 500), (3, 100), (4, 100)):
            self.db.put_signup(eid, uid, sid, f'Member {uid}', waitlisted=True)
            self.db.run('UPDATE signups SET joined_at=? WHERE user_id=?', timestamp, uid)
        self.db.c.close()
        core.db = self.db = core.DB(self.path)
        self.assertEqual([r['user_id'] for r in self.db.waitlist(sid)], [2, 3, 4])
        self.assertEqual(core.do_leave(self.db.event(eid), member(1)).promoted, [(2, 'Flex')])

    def test_legacy_queue_migration_orders_ties_by_original_insertion(self):
        path = str(Path(self.tmp.name) / 'legacy-queue.db')
        old = sqlite3.connect(path)
        old.executescript(core.SCHEMA)
        old.execute("INSERT INTO events (guild_id,channel_id,creator_id,title,start_ts,end_ts,status) "
                    "VALUES (1,100,10,'Old event',?,?, 'open')", (int(time.time())+7200, int(time.time())+14400))
        old.execute("INSERT INTO slots (event_id,position,name,max) VALUES (1,0,'Flex',1)")
        for uid, joined in ((200, 20), (100, 10), (300, 20)):
            old.execute('INSERT INTO signups (event_id,user_id,slot_id,display_name,joined_at,waitlisted) '
                        'VALUES (1,?,1,?,?,1)', (uid, str(uid), joined))
        old.commit()
        old.close()
        upgraded = core.DB(path)
        try:
            self.assertEqual([r['user_id'] for r in upgraded.waitlist(1)], [100, 200, 300])
            self.assertFalse(upgraded.cleanup_settings(1)['auto_delete_enabled'])
        finally:
            upgraded.c.close()

    def blocked_queue(self):
        eid = self.event()
        sid = self.db.add_slot(eid, 'Flex', '🏹', 3, role_limits={9: 1})
        self.db.put_signup(eid, 1, sid, 'Current', [9])
        self.db.put_signup(eid, 2, sid, 'First waiting', [9], waitlisted=True)
        self.db.put_signup(eid, 3, sid, 'Second waiting', waitlisted=True)
        return eid, sid

    def test_newcomer_cannot_jump_blocked_head(self):
        eid, sid = self.blocked_queue()
        result = core.do_join(self.db.event(eid), self.db.slot(sid), member(4))
        self.assertEqual(result.promoted, [])
        self.assertEqual([r['user_id'] for r in self.db.waitlist(sid)], [2, 3, 4])
        self.assertTrue(self.db.signup(eid, 4)['waitlisted'])

    def test_blocked_head_leaving_promotes_next_person(self):
        for via_button in (False, True):
            with self.subTest(via_button=via_button):
                eid, sid = self.blocked_queue()
                ev = self.db.event(eid)
                result = (core.do_join(ev, self.db.slot(sid), member(2, [9])) if via_button
                          else core.do_leave(ev, member(2, [9])))
                self.assertEqual(result.promoted, [(3, 'Flex')])

    def test_moving_waitlist_head_unblocks_old_queue(self):
        for by_manager in (False, True):
            with self.subTest(by_manager=by_manager):
                eid, sid = self.blocked_queue()
                target = self.db.add_slot(eid, 'Shai', '🍣', 2)
                if by_manager:
                    _, promoted = core.add_members_to_slot(eid, target, [member(2, [9])])
                else:
                    promoted = core.do_join(self.db.event(eid), self.db.slot(target), member(2, [9])).promoted
                self.assertEqual(promoted, [(3, 'Flex')])


class SettingsAndHistoryTests(DatabaseFixture, TestCase):
    def test_cleanup_defaults_off_and_ignores_legacy_event_timer(self):
        eid = self.event(delete_after_min=0)
        self.assertEqual(self.db.cleanup_settings(1), {
            'auto_delete_enabled': 0, 'delete_after_min': None, 'no_end_delete_after_min': 120})
        self.assertIsNone(core.cleanup_deadline(self.db.event(eid)))

    def test_independent_end_and_no_end_timers(self):
        timed = self.event()
        no_end = self.event(no_end=1)
        self.db.set_cleanup(1, enabled=True, after_end=30, after_start=120)
        self.assertEqual(core.cleanup_deadline(self.db.event(timed)), self.db.event(timed)['end_ts'] + 1800)
        self.assertEqual(core.cleanup_deadline(self.db.event(no_end)), self.db.event(no_end)['start_ts'] + 7200)
        self.db.set_cleanup(1, enabled=True, after_end=600, after_start=120)
        self.assertEqual(core.cleanup_deadline(self.db.event(no_end)), self.db.event(no_end)['start_ts'] + 7200)
        self.db.set_cleanup(1, enabled=True, after_end=None, after_start=0)
        self.assertIsNone(core.cleanup_deadline(self.db.event(timed)))
        self.assertEqual(core.cleanup_deadline(self.db.event(no_end)), self.db.event(no_end)['start_ts'])
        self.db.set_cleanup(1, enabled=True, after_end=0, after_start=None)
        self.assertIsNone(core.cleanup_deadline(self.db.event(no_end)))

    def test_cleanup_applies_to_existing_future_events_and_only_its_guild(self):
        existing = self.event()
        other = self.event(guild_id=2)
        self.db.set_cleanup(1, enabled=True, after_end=60, after_start=120)
        future = self.event()
        for eid in (existing, future):
            self.assertEqual(core.cleanup_deadline(self.db.event(eid)), self.db.event(eid)['end_ts'] + 3600)
        self.assertIsNone(core.cleanup_deadline(self.db.event(other)))
        self.db.set_cleanup(1, enabled=False, after_end=60, after_start=120)
        self.assertIsNone(core.cleanup_deadline(self.db.event(existing)))

    def test_general_history_includes_deleted_events_and_settings_with_actor(self):
        a, b = self.event(), self.event()
        self.event(guild_id=2, title='Private other server')
        with audit_actor(42, 'Officer'):
            self.db.set_cleanup(1, enabled=True, after_end=60, after_start=120)
            self.db.run('DELETE FROM events WHERE id=?', a)
        _, rows, _ = read_history(self.db.c, 1, page_size=100)
        self.assertEqual({r['event_id'] for r in rows}, {a, b, None})
        self.assertTrue(all(r['guild_id'] == 1 for r in rows))
        setting = next(r for r in rows if r['action'] == 'Server settings updated')
        self.assertEqual(setting['actor_id'], 42)
        self.assertEqual(json.loads(setting['after_json'])['no_end_delete_after_min'], 120)
        self.assertTrue(any(r['action'] == 'Event deleted' for r in rows))

    def test_general_history_pagination_uses_a_stable_snapshot(self):
        for _ in range(8):
            self.event()
        _, first, total = read_history(self.db.c, 1)
        latest = first[0]['id']
        self.event()
        _, stable, stable_total = read_history(self.db.c, 1, max_id=latest)
        _, second, _ = read_history(self.db.c, 1, page=1, max_id=latest)
        self.assertEqual([r['id'] for r in first], [r['id'] for r in stable])
        self.assertEqual(total, stable_total)
        self.assertEqual(len(second), 3)
        self.assertFalse({r['id'] for r in first} & {r['id'] for r in second})


class StartRosterTests(DatabaseFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.now = int(time.time()) + 600
        self.db.c.create_function('roster_now', 0, lambda: self.now)

    def upcoming(self, **changes):
        eid = self.event(start_ts=self.now+10, end_ts=self.now+3610, **changes)
        sid = self.db.add_slot(eid, 'Mainball', '🎮', 25)
        return eid, sid

    def saved_ids(self, eid):
        return [r['user_id'] for r in read_start_rosters(self.db.c, 1, eid)]

    def test_freezes_confirmed_roster_and_excludes_cancellations_and_waitlist(self):
        eid, sid = self.upcoming()
        self.db.put_signup(eid, 1, sid, 'Confirmed')
        self.db.put_signup(eid, 2, sid, 'Cancels before start')
        self.db.put_signup(eid, 3, sid, 'Waiting', waitlisted=True)
        self.db.remove_signup(eid, 2)
        capture_started_rosters(self.db.c)
        self.assertEqual(self.saved_ids(eid), [])
        self.now += 10
        capture_started_rosters(self.db.c)
        self.assertEqual(self.saved_ids(eid), [1])
        self.db.remove_signup(eid, 1)
        self.db.put_signup(eid, 4, sid, 'Late join')
        self.db.put_signup(eid, 3, sid, 'Late promotion')
        capture_started_rosters(self.db.c)
        self.assertEqual(self.saved_ids(eid), [1])

    def test_change_after_start_freezes_roster_before_ticker(self):
        for action in ('leave', 'join', 'slot-delete', 'event-delete', 'cancel', 'rename', 'reschedule'):
            with self.subTest(action=action):
                eid, sid = self.upcoming()
                self.db.put_signup(eid, 1, sid, 'Original name')
                self.now += 10
                if action == 'leave':
                    self.db.remove_signup(eid, 1)
                elif action == 'join':
                    self.db.put_signup(eid, 2, sid, 'Late join')
                elif action == 'slot-delete':
                    self.db.run('DELETE FROM slots WHERE id=?', sid)
                elif action == 'event-delete':
                    self.db.run('DELETE FROM events WHERE id=?', eid)
                elif action == 'cancel':
                    self.db.update_event(eid, status='cancelled')
                elif action == 'rename':
                    self.db.update_slot(sid, name='New slot name')
                    self.db.update_event(eid, title='New event name')
                    self.db.put_signup(eid, 1, sid, 'New member name')
                else:
                    self.db.update_event(eid, start_ts=self.now+86400, end_ts=self.now+90000)
                rows = read_start_rosters(self.db.c, 1, eid)
                self.assertEqual(len(rows), 1)
                self.assertEqual((rows[0]['user_id'], rows[0]['display_name'], rows[0]['slot_name'], rows[0]['title']),
                                 (1, 'Original name', 'Mainball', 'Nodewar'))
                self.assertEqual(rows[0]['start_ts'], self.now)

    def test_empty_roster_is_sealed_before_late_join(self):
        eid, sid = self.upcoming()
        self.now += 10
        self.db.put_signup(eid, 1, sid, 'Too late')
        self.assertEqual(self.saved_ids(eid), [])
        self.assertEqual(self.db.one('SELECT sealed FROM event_start_rosters WHERE event_id=?', eid)['sealed'], 1)

    def test_restart_captures_roster_if_bot_was_down_at_start(self):
        eid, sid = self.upcoming()
        self.db.put_signup(eid, 1, sid, 'Confirmed')
        self.now += 20
        self.db.c.close()
        with patch('eventbot.rosters.time.time', return_value=self.now):
            core.db = self.db = core.DB(self.path)
        self.assertEqual(self.saved_ids(eid), [1])
        self.db.run('DELETE FROM events WHERE id=?', eid)
        self.db.c.close()
        core.db = self.db = core.DB(self.path)
        self.assertEqual(self.saved_ids(eid), [1])

    def test_pre_update_events_are_not_backfilled_from_current_signups(self):
        cutoff = self.db.one('SELECT started_at FROM roster_tracking')['started_at']
        eid = self.event(start_ts=cutoff-3600, end_ts=cutoff-1800)
        sid = self.db.add_slot(eid, 'Flex', '🏹', 5)
        self.db.put_signup(eid, 1, sid, 'Historical current list')
        capture_started_rosters(self.db.c)
        self.assertEqual(self.saved_ids(eid), [])
        self.assertIsNone(self.db.one('SELECT 1 FROM event_start_rosters WHERE event_id=?', eid))

    def test_cancelled_at_start_stays_excluded_after_reopening(self):
        eid, sid = self.upcoming()
        self.db.put_signup(eid, 1, sid, 'Confirmed before cancellation')
        self.db.update_event(eid, status='cancelled')
        self.now += 10
        self.db.update_event(eid, status='open')
        self.assertEqual(self.saved_ids(eid), [])

    def test_snapshot_and_mutation_roll_back_together(self):
        eid, sid = self.upcoming()
        self.db.put_signup(eid, 1, sid, 'Confirmed')
        self.now += 10
        try:
            with self.db.c:
                self.db.c.execute('DELETE FROM signups WHERE event_id=?', (eid,))
                raise RuntimeError('cancel transaction')
        except RuntimeError:
            pass
        self.assertIsNotNone(self.db.signup(eid, 1))
        self.assertIsNone(self.db.one('SELECT 1 FROM event_start_rosters WHERE event_id=?', eid))
        capture_started_rosters(self.db.c)
        self.assertEqual(self.saved_ids(eid), [1])

    def test_periodic_capture_does_not_commit_an_outer_transaction(self):
        eid, sid = self.upcoming()
        self.db.put_signup(eid, 1, sid, 'Confirmed')
        self.now += 10
        self.db.c.execute('BEGIN')
        capture_started_rosters(self.db.c)
        self.assertEqual(self.saved_ids(eid), [1])
        self.db.c.rollback()
        self.assertEqual(self.saved_ids(eid), [])

    def test_export_saved_activity_without_attendance_or_cancellations(self):
        self.db.set_tz(1, 'Asia/Singapore')
        eid, sid = self.upcoming(title='=Event')
        other, other_sid = self.upcoming(guild_id=2)
        future, future_sid = self.upcoming()
        self.db.update_event(future, start_ts=self.now+100)
        self.db.update_slot(sid, name='@Slot')
        self.db.put_signup(eid, 1, sid, '+Member')
        self.db.put_signup(eid, 2, sid, 'Waiting', waitlisted=True)
        self.db.put_signup(other, 9, other_sid, 'Other server')
        self.db.put_signup(future, 10, future_sid, 'Future event')
        self.now += 10
        payload, count = core.export_signup_csv(1)
        rows = list(csv.DictReader(io.StringIO(payload.decode('utf-8-sig'))))
        self.assertEqual(count, 1)
        self.assertEqual(set(rows[0]), {'event_id', 'event_name', 'event_start', 'timezone', 'member_id', 'member_name', 'slot'})
        self.assertEqual((rows[0]['event_name'], rows[0]['member_name'], rows[0]['slot']), ("'=Event", "'+Member", "'@Slot"))
        self.assertEqual(rows[0]['timezone'], 'Asia/Singapore')
        self.assertTrue(rows[0]['event_start'].endswith('+08:00'))
        self.db.run('DELETE FROM events WHERE id=?', eid)
        self.assertEqual(core.export_signup_csv(1, eid), (payload, 1))
        with self.assertRaises(core.UserError):
            core.export_signup_csv(1, other)
