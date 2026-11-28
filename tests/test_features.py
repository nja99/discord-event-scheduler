"""Offline checks against the app's real database and domain functions; no Discord connection."""
import ast
import asyncio
import calendar
import csv
import io
import json
import logging
import os
from pathlib import Path
import re
import sqlite3
import sys
import tempfile
import time
from datetime import date, datetime, timedelta
from dataclasses import dataclass, field
from types import SimpleNamespace, ModuleType
from unittest import IsolatedAsyncioTestCase, TestCase, main
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from eventbot.rosters import *
from eventbot.audit import *
from eventbot.audit import register_audit_functions

# Loading only the domain definitions avoids importing the unavailable Discord client.
MODULES = ['config', 'database', 'parsing', 'schedule', 'staging', 'signups', 'client', 'ui', 'render', 'buttons',
           'actions', 'panel_setup', 'panel_save', 'panel_templates', 'panel_slots', 'panel_options', 'panel_more',
           'panel', 'history', 'schedule_view', 'settings_panel', 'commands']
source = '\n'.join([(ROOT / 'eventbot' / f'{m}.py').read_text() for m in MODULES] + [(ROOT / 'bot.py').read_text()])
tree = ast.parse(source)
constants = {'SCHEMA', 'MIGRATIONS', 'DEFAULT_TZ', 'WEEKDAYS', 'DAY_NAMES', 'CLOCK_RE', 'TIME_HELP', 'MONTHS',
             'DAY_FULL', 'REPEAT_LABEL', 'BEFORE_RE', 'DEFAULT_REPEAT_POST_MIN', 'TIME_LINE_RE', 'EMBED_COLOR',
             'PANEL_COLOR', 'MAX_SLOTS', 'ROLE_MENTION_RE', 'CUSTOM_EMOJI_RE', 'OFFSET_RE', 'STAGED_FIELDS',
             'SHARED_FIELDS', 'SLOT_FIELDS_STAGED', 'SERIES_STAGED', 'SERIES_COPY', 'SCOPES'}
functions = {'normalize_tz', 'parse_clock', 'parse_hhmm', 'parse_date', 'event_times', 'current_repeat', 'parse_post',
             'fmt_hm', 'fmt_minutes', 'post_default', 'time_fields', 'next_occurrence', 'load_limits', 'clone_event',
             'clone_draft_event', 'cleanup_event_posts', 'delete_post', 'delete_thread', 'lock_for', 'parse_cleanup_delay', 'cleanup_label', 'cleanup_deadline', 'csv_safe', 'export_signup_csv',
             'chunk_lines', 'role_mentions', 'render_embed', 'post_description', 'has_time_line', 'info_lines',
             'event_time_text', 'repeat_sentence', 'audited_callback', 'scheduled_entries', 'jump_url', 'check_emoji',
             'member_role_ids', 'fit_problem', 'promote', 'promote_all', 'do_join', 'do_leave', 'add_members_to_slot',
             'is_staged', 'begin_edit', 'discard_edit', 'drop_stale_edits', 'staged_changes', 'has_changes', 'with_clock',
             'series_setup', '_apply_slots', '_slot_mapping', 'commit_edit', 'set_repeat', 'active_series', 'run_series',
             'skip_past_cancelled'}
nodes = [ast.ImportFrom(module='__future__', names=[ast.alias(name='annotations')], level=0)]
for node in tree.body:
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in functions:
        nodes.append(node)
    elif isinstance(node, ast.ClassDef) and node.name in {'DB', 'UserError', 'JoinResult'}:
        nodes.append(node)
    elif isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id in constants for t in node.targets):
        nodes.append(node)
    elif isinstance(node, ast.ClassDef) and node.name == 'Panel':
        nodes += [n for n in node.body if isinstance(n, ast.AsyncFunctionDef) and n.name == 'apply_time_values']
core = ModuleType('core_under_test')
core.__dict__.update(globals())
core._locks = {}
core.log = logging.getLogger('core-tests')
exec(compile(ast.fix_missing_locations(ast.Module(body=nodes, type_ignores=[])), 'eventbot', 'exec'), core.__dict__)

class HTTPException(Exception): pass
class NotFound(HTTPException): pass
class Thread:
    def __init__(self, guild_id=1):
        self.guild=SimpleNamespace(id=guild_id)
        self.delete=AsyncMock()

class Embed:
    def __init__(self, **kwargs):
        self.fields = []
        self.__dict__.update(kwargs)
    def add_field(self, **kwargs): self.fields.append(SimpleNamespace(**kwargs))
    def set_image(self, **kwargs): self.image = kwargs
    def set_footer(self, **kwargs): self.footer = kwargs
    def __len__(self):
        return len(self.title or '') + len(self.description or '') + sum(len(f.name)+len(f.value) for f in self.fields) + len(self.footer['text'])

core.discord = SimpleNamespace(HTTPException=HTTPException, NotFound=NotFound, Embed=Embed, Thread=Thread,
    utils=SimpleNamespace(escape_markdown=lambda s: re.sub(r'([*_`~|])', r'\\\1', s)))
core.bot = SimpleNamespace(get_user=lambda uid: None)

class DatabaseFixture:
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = str(Path(self.tmp.name) / 'events.db')
        core.db = core.DB(self.path)
        self.db = core.db
    def tearDown(self):
        self.db.c.close()
        self.tmp.cleanup()
    def event(self, **changes):
        values = dict(guild_id=1, channel_id=100, creator_id=10, creator_name='Owner', title='Nodewar',
                      start_ts=int(time.time())+7200, end_ts=int(time.time())+14400, status='open')
        values.update(changes)
        with self.db.c:
            return self.db.c.execute('INSERT INTO events ('+', '.join(values)+') VALUES ('+', '.join('?' for _ in values)+')',
                                     tuple(values.values())).lastrowid
    def series(self, eid, **changes):
        values = dict(guild_id=1, repeat='weekly', days='[5, 6]', anchor_dom=28, next_start_ts=int(time.time())+86400,
                      last_event_id=eid, active=1, post_ahead_min=1440, skip_ts='[]')
        values.update(changes)
        with self.db.c:
            sid=self.db.c.execute('INSERT INTO series ('+', '.join(values)+') VALUES ('+', '.join('?' for _ in values)+')',
                                 tuple(values.values())).lastrowid
            self.db.c.execute('UPDATE events SET series_id=? WHERE id=?',(sid,eid))
        return sid
    def records(self, eid): return read_history(self.db.c, 1, eid, page_size=1000)[1]

class FeatureTests(DatabaseFixture, TestCase):
    @staticmethod
    def member(uid, roles=()):
        return SimpleNamespace(id=uid, display_name=f'Member {uid}', roles=[SimpleNamespace(id=r) for r in roles], bot=False)

    def test_full_slot_waitlist_and_first_in_line_auto_promotion(self):
        eid=self.event()
        sid=self.db.add_slot(eid,'Mainball','🎮',1)
        ev,slot=self.db.event(eid),self.db.slot(sid)
        for uid in (1,2,3):
            result=core.do_join(ev,slot,self.member(uid))
            self.assertTrue(result.changed)
            self.assertFalse(result.confirm)
        self.assertEqual([s['user_id'] for s in self.db.waitlist(sid)],[2,3])
        result=core.do_leave(ev,self.member(1))
        self.assertEqual(result.promoted,[(2,'Mainball')])
        self.assertEqual([s['user_id'] for s in self.db.confirmed(sid)],[2])
        self.assertEqual([s['user_id'] for s in self.db.waitlist(sid)],[3])
        result=core.do_join(ev,slot,self.member(2))  # click the same slot to leave
        self.assertEqual(result.promoted,[(3,'Mainball')])
        self.assertEqual([s['user_id'] for s in self.db.confirmed(sid)],[3])

    def test_switching_slots_promotes_the_old_slots_waitlist(self):
        eid=self.event()
        old=self.db.add_slot(eid,'Mainball','🎮',1)
        new=self.db.add_slot(eid,'Flex','🏹',2)
        ev=self.db.event(eid)
        core.do_join(ev,self.db.slot(old),self.member(1))
        core.do_join(ev,self.db.slot(old),self.member(2))
        result=core.do_join(ev,self.db.slot(new),self.member(1))
        self.assertEqual(result.promoted,[(2,'Mainball')])
        self.assertEqual(self.db.signup(eid,1)['slot_id'],new)
        self.assertFalse(self.db.signup(eid,2)['waitlisted'])

    def test_manager_moves_fill_all_affected_roles(self):
        eid=self.event()
        old_a=self.db.add_slot(eid,'Mainball','🎮',2)
        old_b=self.db.add_slot(eid,'Shai','🍣',1)
        target=self.db.add_slot(eid,'Flex','🏹',10)
        for uid,sid,waiting in [(1,old_a,False),(2,old_a,False),(3,old_a,True),(4,old_a,True),
                                (5,old_b,False),(6,old_b,True)]:
            self.db.put_signup(eid,uid,sid,f'Member {uid}',waitlisted=waiting)
        added,promoted=core.add_members_to_slot(eid,target,[self.member(1),self.member(2),self.member(5)])
        self.assertEqual([m.id for m in added],[1,2,5])
        self.assertEqual(promoted,[(3,'Mainball'),(4,'Mainball'),(6,'Shai')])
        self.assertEqual(len(self.db.confirmed(old_a)),2)
        self.assertEqual(len(self.db.confirmed(old_b)),1)

    def test_manager_batch_finishes_before_promoting(self):
        eid=self.event()
        old=self.db.add_slot(eid,'Mainball','🎮',1)
        target=self.db.add_slot(eid,'Flex','🏹',10)
        for uid in (1,2,3):
            self.db.put_signup(eid,uid,old,f'Member {uid}',waitlisted=uid!=1)
        _,promoted=core.add_members_to_slot(eid,target,[self.member(1),self.member(2)])
        self.assertEqual(promoted,[(3,'Mainball')])
        self.assertEqual(self.db.signup(eid,2)['slot_id'],target)

    def test_promotion_respects_role_caps_and_event_boundaries(self):
        eid=self.event()
        sid=self.db.add_slot(eid,'Mainball','🎮',3,role_limits={9:1})
        self.db.put_signup(eid,1,sid,'Current capped role',[9])
        self.db.put_signup(eid,2,sid,'Other role')
        self.db.put_signup(eid,3,sid,'Waiting capped role',[9],waitlisted=True)
        self.db.put_signup(eid,4,sid,'Eligible',waitlisted=True)
        self.assertEqual(core.promote(eid,sid),[])
        self.assertTrue(self.db.signup(eid,3)['waitlisted'])
        other=self.event()
        other_sid=self.db.add_slot(other,'Mainball','🎮',3)
        self.db.put_signup(other,5,other_sid,'Other event',waitlisted=True)
        self.assertEqual(core.promote(eid,other_sid),[])
        self.assertTrue(self.db.signup(other,5)['waitlisted'])
        result=core.do_leave(self.db.event(eid),self.member(1,[9]))
        self.assertEqual(result.promoted,[(3,'Mainball'),(4,'Mainball')])

    def test_disabled_waitlist_and_confirmed_spot_protection(self):
        eid=self.event(waitlist=0)
        full=self.db.add_slot(eid,'Mainball','🎮',1)
        old=self.db.add_slot(eid,'Shai','🍣',1)
        self.db.put_signup(eid,1,full,'Member 1')
        result=core.do_join(self.db.event(eid),self.db.slot(full),self.member(2))
        self.assertFalse(result.changed)
        self.assertIsNone(self.db.signup(eid,2))
        self.db.update_event(eid,waitlist=1)
        self.db.put_signup(eid,2,old,'Member 2')
        result=core.do_join(self.db.event(eid),self.db.slot(full),self.member(2))
        self.assertTrue(result.confirm)
        self.assertEqual(self.db.signup(eid,2)['slot_id'],old)

    def test_waitlist_uses_custom_icon_or_fallback(self):
        eid=self.event()
        custom=self.db.add_slot(eid,'Custom','<:class:1234567890>',1)
        no_icon=self.db.add_slot(eid,'Other',None,1)
        self.db.put_signup(eid,1,custom,'Name One',waitlisted=True)
        self.db.put_signup(eid,2,no_icon,'Name Two',waitlisted=True)
        wait=next(f for f in core.render_embed(eid).fields if f.name.startswith('Waitlist'))
        self.assertEqual(wait.value,'> <:class:1234567890> Name One\n> ⏳ Name Two')

    def test_database_restart_preserves_data_and_audit(self):
        eid=self.event()
        with audit_actor(42,'Officer'):
            self.db.update_event(eid,title='Updated')
        self.db.c.close()
        core.db=self.db=core.DB(self.path)
        self.assertEqual(self.db.event(eid)['title'],'Updated')
        self.assertEqual(self.records(eid)[0]['actor_id'],42)

    def test_old_database_upgrade(self):
        p=str(Path(self.tmp.name)/'legacy.db')
        old=sqlite3.connect(p)
        old.executescript(core.SCHEMA)
        old.execute("INSERT INTO events (guild_id,channel_id,creator_id,title,start_ts,end_ts) VALUES (1,100,10,'Legacy',100,200)")
        old.commit(); old.close()
        upgraded=core.DB(p)
        self.assertEqual(upgraded.event(1)['title'],'Legacy')
        self.assertIsNone(upgraded.event(1)['delete_after_min'])
        self.assertEqual(upgraded.one('SELECT COUNT(*) AS n FROM event_audit')['n'],0)
        upgraded.c.close()

    def test_audit_actor_before_after_and_no_op(self):
        eid=self.event()
        with audit_actor(42,'Officer'):
            self.db.update_event(eid,title='New title',reminder_min=30)
        row=self.records(eid)[0]
        self.assertEqual(row['actor_id'],42)
        self.assertEqual(json.loads(row['before_json'])['title'],'Nodewar')
        self.assertEqual(json.loads(row['after_json'])['title'],'New title')
        count=len(self.records(eid))
        self.db.update_event(eid,title='New title',reminded=1)
        self.assertEqual(len(self.records(eid)),count)

    def test_audit_survives_delete_and_scopes_guild(self):
        eid=self.event()
        with audit_actor(42,'Officer'):
            self.db.run('DELETE FROM events WHERE id=?',eid)
        event,rows,total=read_history(self.db.c,1,eid)
        self.assertTrue(event['deleted'])
        self.assertEqual(rows[0]['action'],'Event deleted')
        self.assertEqual(read_history(self.db.c,2,eid),(None,[],0))

    def test_shared_series_audit_visible_to_its_occurrences(self):
        a,b=self.event(),self.event()
        sid=self.series(a)
        self.db.update_event(b,series_id=sid)
        with audit_actor(42,'Officer'):
            self.db.update_series(sid,days='[1, 3]')
        for eid in (a,b):
            record=self.records(eid)[0]
            self.assertEqual(record['action'],'Repeat schedule updated')
            self.assertIsNone(record['event_id'])
        unrelated=self.event()
        self.assertFalse(any(r['event_id'] is None for r in self.records(unrelated)))

    def test_member_audit_captures_manual_move_not_self_signup(self):
        eid=self.event()
        s1=self.db.add_slot(eid,'Mainball','🎮',25)
        s2=self.db.add_slot(eid,'Flex','🏹',6)
        count=len(self.records(eid))
        self.db.put_signup(eid,1000,s1,'Member')
        self.assertEqual(len(self.records(eid)),count)
        with audit_actor(42,'Officer'):
            self.db.put_signup(eid,1000,s2,'Member')
        row=self.records(eid)[0]
        self.assertEqual(row['action'],'Attendee updated')
        self.assertEqual(json.loads(row['before_json'])['slot_name'],'Mainball')
        self.assertEqual(json.loads(row['after_json'])['slot_name'],'Flex')
        with audit_actor(42,'Officer'):
            self.db.remove_signup(eid,1000)
        self.assertEqual(self.records(eid)[0]['action'],'Attendee deleted')

    def test_clone_is_independent_empty_and_inherits_settings(self):
        eid=self.event(message_id=500,thread_id=501,discord_event_id=502,delete_after_min=60,ended=1,reminded=1)
        sid=self.series(eid,skip_ts='[12345]',until_ts=9999999999)
        slot=self.db.add_slot(eid,'Mainball','🎮',25,[21],{22:5})
        self.db.put_signup(eid,1000,slot,'Member')
        self.db.run('INSERT INTO role_grants VALUES (?,?,?)',eid,1000,21)
        original=dict(self.db.event(eid))
        with audit_actor(42,'Officer'):
            copy=core.clone_draft_event(eid,1,42,'Officer','Clone')
        new=self.db.event(copy)
        self.assertEqual(dict(self.db.event(eid)),original)
        self.assertEqual((new['status'],new['creator_id'],new['title']),('draft',42,'Clone'))
        self.assertIsNone(new['delete_after_min'])
        self.assertEqual(new['start_ts'],original['start_ts'])
        self.assertEqual(new['end_ts'],original['end_ts'])
        self.assertEqual((new['message_id'],new['thread_id'],new['discord_event_id']),(None,None,None))
        self.assertEqual((new['ended'],new['reminded']),(0,0))
        self.assertEqual(self.db.signups(copy),[])
        self.assertEqual(self.db.all('SELECT * FROM role_grants WHERE event_id=?',copy),[])
        copied_slot=self.db.slots(copy)[0]
        self.assertEqual((copied_slot['roles'],copied_slot['role_limits']),('[21]','{"22": 5}'))
        self.assertNotEqual(copied_slot['id'],slot)
        self.assertNotEqual(new['series_id'],sid)
        new_ser=self.db.series(new['series_id'])
        self.assertEqual((new_ser['active'],new_ser['days'],new_ser['skip_ts'],new_ser['until_ts']),(0,'[5, 6]','[]',None))
        self.assertEqual(self.records(copy)[0]['action'],'Draft cloned')
        self.assertEqual(self.records(eid)[0]['action'],'Event cloned')
        self.assertEqual(self.records(copy)[0]['actor_id'],42)

    def test_clone_refuses_other_guild_and_disallowed_channel(self):
        eid=self.event()
        with self.assertRaises(core.UserError): core.clone_draft_event(eid,2,42,'Officer','Clone')
        self.db.set_event_channels(1,[999])
        with self.assertRaises(core.UserError): core.clone_draft_event(eid,1,42,'Officer','Clone')

    def test_clone_failure_rolls_back_everything(self):
        eid=self.event()
        self.db.add_slot(eid,'Mainball','🎮',25)
        counts=tuple(self.db.one(f'SELECT COUNT(*) AS n FROM {table}')['n'] for table in ('events','slots','series','event_audit'))
        self.db.c.executescript("CREATE TEMP TRIGGER reject_clone BEFORE INSERT ON slots WHEN NEW.event_id != 1 BEGIN SELECT RAISE(ABORT, 'injected failure'); END;")
        with self.assertRaises(sqlite3.IntegrityError): core.clone_draft_event(eid,1,42,'Officer','Clone')
        self.assertEqual(tuple(self.db.one(f'SELECT COUNT(*) AS n FROM {table}')['n'] for table in ('events','slots','series','event_audit')),counts)

    def test_clone_past_event_uses_future_time_and_unset_stays_unset(self):
        eid=self.event(start_ts=int(time.time())-86400,end_ts=int(time.time())-79200)
        copy=core.clone_draft_event(eid,1,42,'Officer','Clone')
        self.assertGreater(self.db.event(copy)['start_ts'],time.time())
        self.assertEqual(self.db.event(copy)['end_ts']-self.db.event(copy)['start_ts'],7200)
        draft=self.event(needs_time=1,status='draft')
        copy=core.clone_draft_event(draft,1,42,'Officer','Draft clone')
        self.assertEqual(self.db.event(copy)['needs_time'],1)

    def test_repeat_uses_server_cleanup_setting(self):
        eid=self.event(delete_after_min=120)
        self.series(eid)
        self.db.set_cleanup(1,enabled=True,after_end=120,after_start=120)
        copy=core.clone_event(eid,int(time.time())+86400)
        self.assertIsNone(self.db.event(copy)['delete_after_min'])
        self.assertEqual(core.cleanup_deadline(self.db.event(copy)),self.db.event(copy)['end_ts']+7200)

    def test_cleanup_delay_input(self):
        for value,expected in [('off',None),('',None),('0m',0),('at end',0),('30m',30),('2h',120),('1d1h15m',1515)]:
            self.assertEqual(core.parse_cleanup_delay(value),expected)
        for bad in ['-1h','tomorrow','30','24h before']:
            with self.assertRaises(core.UserError): core.parse_cleanup_delay(bad)

    def test_roster_and_waitlist_quote_format(self):
        eid=self.event()
        slot=self.db.add_slot(eid,'Mainball','🎮',25)
        self.db.put_signup(eid,101,slot,'[Class] A')
        self.db.put_signup(eid,102,slot,'Name\nNext line')
        self.db.put_signup(eid,103,slot,'[Shai] B',waitlisted=True)
        embed=core.render_embed(eid)
        main=next(f for f in embed.fields if f.name.startswith('🎮'))
        self.assertEqual(main.value, '> [Class] A\n> Name Next line')
        wait=next(f for f in embed.fields if f.name.startswith('Waitlist'))
        self.assertEqual(wait.value,'> 🎮 [Shai] B')

    def test_template_capacity_and_order(self):
        templates=json.loads((ROOT/'templates.default.json').read_text(encoding='utf-8'))
        self.assertEqual(list(templates),['event','raid'])
        raid=templates['raid']
        self.assertTrue(raid['waitlist'])
        self.assertEqual([(s['name'],s['max']) for s in raid['slots']],[('Tank',2),('Healer',4),('Damage',14)])


    def test_removed_series_history_stays_visible(self):
        eid=self.event(status='draft')
        sid=self.series(eid,active=0)
        with audit_actor(42,'Officer'):
            self.db.update_series(sid,days='[1]')
            self.db.run('DELETE FROM series WHERE id=?',sid)
            self.db.update_event(eid,series_id=None)
        self.assertTrue(any(r['action']=='Repeat schedule updated' for r in self.records(eid)))
        self.assertTrue(any(r['action']=='Repeat schedule deleted' for r in self.records(eid)))

    def test_requested_flag_shortcut(self):
        self.assertEqual(core.check_emoji(':triangular_flag_on_post:'),'🚩')
        self.assertEqual(core.check_emoji('  :TRIANGULAR_FLAG_ON_POST:  '),'🚩')
        self.assertEqual(core.check_emoji('<:flag:1234567890>'),'<:flag:1234567890>')
        self.assertEqual(core.check_emoji('<a:flag:1234567890>'),'<a:flag:1234567890>')
        self.assertIsNone(core.check_emoji(' '))

    def test_schedule_public_visibility_and_guild_scope(self):
        posted=self.event(message_id=500)
        pending=self.event(status='scheduled',post_at=int(time.time())+100)
        self.event(guild_id=2,message_id=501)
        self.event(status='draft')
        self.event(status='cancelled')
        self.assertEqual([e['id'] for e in core.scheduled_entries(1)], [posted])
        self.assertEqual({e['id'] for e in core.scheduled_entries(1,manager=True)}, {posted,pending})

    def test_schedule_repeat_preview_skips_dates_and_never_writes(self):
        now=int(time.time())
        eid=self.event(message_id=500,start_ts=now+1000,end_ts=now+2000)
        first=now+86400
        second=core.next_occurrence(first,'daily',[],None,self.db.tz(1))
        third=core.next_occurrence(second,'daily',[],None,self.db.tz(1))
        self.series(eid,repeat='daily',days='[]',next_start_ts=first,skip_ts=json.dumps([second]),until_ts=third)
        before=self.db.c.total_changes
        rows=core.scheduled_entries(1,manager=True)
        self.assertEqual(self.db.c.total_changes,before)
        previews=[r for r in rows if r['preview']]
        self.assertEqual([r['start_ts'] for r in previews],[first,third])
        self.assertEqual(previews[0]['post_at'],first-1440*60)
        self.assertEqual([r['start_ts'] for r in rows],sorted(r['start_ts'] for r in rows))
        self.assertEqual(len(core.scheduled_entries(1,manager=True,limit=2)),2)
        self.assertFalse(any(r['preview'] for r in core.scheduled_entries(1)))

    def test_schedule_command_name(self):
        commands=[]
        for n in tree.body:
            if isinstance(n,ast.AsyncFunctionDef):
                for deco in n.decorator_list:
                    if isinstance(deco,ast.Call) and ast.unparse(deco.func)=='bot.tree.command':
                        commands += [ast.literal_eval(k.value) for k in deco.keywords if k.arg=='name']
        self.assertIn('event-scheduled',commands)
        self.assertNotIn('scheduled',commands)

class AsyncFeatures(DatabaseFixture, IsolatedAsyncioTestCase):
    def setUp(self):
        DatabaseFixture.setUp(self)
        self.db.set_cleanup(1,enabled=True,after_end=0,after_start=120)

    async def test_cleanup_selects_independent_timer_without_calendar(self):
        now=int(time.time())
        self.db.set_cleanup(1,enabled=True,after_end=30,after_start=120)
        no_end_due=self.event(no_end=1,start_ts=now-7201,end_ts=now+3600,message_id=501,native=0)
        no_end_later=self.event(no_end=1,start_ts=now-3600,end_ts=now-3600,message_id=502)
        end_due=self.event(start_ts=now-10000,end_ts=now-1801,message_id=503)
        end_later=self.event(start_ts=now-10000,end_ts=now-60,message_id=504)
        delete=AsyncMock()
        channel=SimpleNamespace(get_partial_message=lambda mid:SimpleNamespace(delete=lambda:delete(mid)))
        core.get_channel=AsyncMock(return_value=channel)
        core.sync_roles=AsyncMock()
        await core.cleanup_event_posts()
        self.assertCountEqual([c.args[0] for c in delete.await_args_list],[501,503])
        self.assertIsNone(self.db.event(no_end_due)['message_id'])
        self.assertIsNone(self.db.event(end_due)['message_id'])
        self.assertEqual(self.db.event(no_end_later)['message_id'],502)
        self.assertEqual(self.db.event(end_later)['message_id'],504)

    async def test_cleanup_removes_thread_native_event_and_post(self):
        eid=self.event(end_ts=int(time.time())-3600,delete_after_min=0,message_id=500,thread_id=600,discord_event_id=700)
        thread=Thread()
        native=SimpleNamespace(delete=AsyncMock())
        post=SimpleNamespace(delete=AsyncMock())
        channel=SimpleNamespace(get_partial_message=lambda mid:post)
        core.get_channel=AsyncMock(side_effect=lambda cid:thread if cid==600 else channel)
        core.bot.get_guild=lambda gid:SimpleNamespace(get_scheduled_event=lambda sid:native)
        core.sync_roles=AsyncMock()
        await core.cleanup_event_posts()
        thread.delete.assert_awaited_once()
        native.delete.assert_awaited_once()
        post.delete.assert_awaited_once()
        ev=self.db.event(eid)
        self.assertEqual((ev['thread_id'],ev['discord_event_id'],ev['message_id']),(None,None,None))
        self.assertEqual(ev['status'],'closed')
        self.assertEqual(self.records(eid)[0]['action'],'Event and thread automatically deleted')
        await core.cleanup_event_posts()
        self.assertEqual(thread.delete.await_count,1)

    async def test_partial_cleanup_keeps_remaining_ids_for_retry(self):
        eid=self.event(end_ts=int(time.time())-3600,delete_after_min=0,message_id=500,thread_id=600,discord_event_id=700)
        thread=Thread()
        thread.delete=AsyncMock(side_effect=[HTTPException('missing permission'),None])
        native=SimpleNamespace(delete=AsyncMock(side_effect=[HTTPException('temporary error'),None]))
        post=SimpleNamespace(delete=AsyncMock())
        channel=SimpleNamespace(get_partial_message=lambda mid:post)
        core.get_channel=AsyncMock(side_effect=lambda cid:thread if cid==600 else channel)
        core.bot.get_guild=lambda gid:SimpleNamespace(get_scheduled_event=lambda sid:native)
        core.sync_roles=AsyncMock()
        await core.cleanup_event_posts()
        self.assertEqual(self.db.event(eid)['thread_id'],600)
        self.assertEqual(native.delete.await_count,0)
        await core.cleanup_event_posts()
        self.assertIsNone(self.db.event(eid)['thread_id'])
        self.assertEqual(self.db.event(eid)['discord_event_id'],700)
        self.assertEqual(self.db.event(eid)['message_id'],500)
        await core.cleanup_event_posts()
        self.assertIsNone(self.db.event(eid)['message_id'])
        self.assertEqual(thread.delete.await_count,2)
        self.assertEqual(native.delete.await_count,2)
        self.assertEqual(post.delete.await_count,1)

    async def test_cleanup_thread_without_post_and_wrong_type_guard(self):
        eid=self.event(end_ts=int(time.time())-3600,delete_after_min=0,thread_id=600)
        parent_channel=SimpleNamespace(delete=AsyncMock())
        core.get_channel=AsyncMock(return_value=parent_channel)
        core.sync_roles=AsyncMock()
        await core.cleanup_event_posts()
        parent_channel.delete.assert_not_awaited()
        self.assertEqual(self.db.event(eid)['thread_id'],600)
        thread=Thread()
        thread.delete.side_effect=NotFound('gone')
        core.get_channel=AsyncMock(return_value=thread)
        await core.cleanup_event_posts()
        self.assertIsNone(self.db.event(eid)['thread_id'])

    async def test_cleanup_only_due_and_preserves_event_and_attendees(self):
        past=int(time.time())-3600
        due=self.event(end_ts=past,delete_after_min=0,message_id=501)
        later=self.event(end_ts=int(time.time())+3600,message_id=502)
        off=self.event(guild_id=2,end_ts=past,delete_after_min=None,message_id=503)
        slot=self.db.add_slot(due,'Mainball','🎮',25)
        self.db.put_signup(due,1000,slot,'Member')
        delete=AsyncMock()
        channel=SimpleNamespace(get_partial_message=lambda mid:SimpleNamespace(delete=lambda:delete(mid)))
        core.get_channel=AsyncMock(return_value=channel)
        core.sync_roles=AsyncMock()
        await core.cleanup_event_posts()
        delete.assert_awaited_once_with(501)
        self.assertIsNone(self.db.event(due)['message_id'])
        self.assertEqual(self.db.event(due)['status'],'closed')
        self.assertEqual(len(self.db.signups(due)),1)
        self.assertEqual(self.db.event(later)['message_id'],502)
        self.assertEqual(self.db.event(off)['message_id'],503)
        self.assertEqual(self.records(due)[0]['action'],'Event and thread automatically deleted')
        await core.cleanup_event_posts()
        self.assertEqual(delete.await_count,1)

    async def test_failed_cleanup_retries_then_missing_post_is_done(self):
        eid=self.event(end_ts=int(time.time())-3600,delete_after_min=0,message_id=500)
        delete=AsyncMock(side_effect=[HTTPException('forbidden'),NotFound('already gone')])
        core.get_channel=AsyncMock(return_value=SimpleNamespace(get_partial_message=lambda mid:SimpleNamespace(delete=delete)))
        core.sync_roles=AsyncMock()
        await core.cleanup_event_posts()
        self.assertEqual(self.db.event(eid)['message_id'],500)
        self.assertEqual(self.db.event(eid)['status'],'open')
        await core.cleanup_event_posts()
        self.assertIsNone(self.db.event(eid)['message_id'])
        self.assertEqual(delete.await_count,2)

    async def test_audit_context_isolated_between_concurrent_actions(self):
        a,b=self.event(),self.event()
        async def edit(eid,uid):
            with audit_actor(uid,f'Manager {uid}'):
                await asyncio.sleep(0)
                self.db.update_event(eid,title=f'By {uid}')
        await asyncio.gather(edit(a,41),edit(b,42))
        self.assertEqual(self.records(a)[0]['actor_id'],41)
        self.assertEqual(self.records(b)[0]['actor_id'],42)
        self.db.update_event(a,title='system')
        self.assertIsNone(self.records(a)[0]['actor_id'])

    async def test_edit_time_still_preserves_existing_date(self):
        start=int(time.time())+5*86400
        eid=self.event(start_ts=start,end_ts=start+7200)
        self.series(eid)
        panel=SimpleNamespace(ev=self.db.event(eid),review=AsyncMock())
        await core.apply_time_values(panel,None,dict(days=[5,6],start='21:00',end='23:00',post='24h'))
        _,changes,_=panel.review.call_args.args
        tz=self.db.tz(1)
        self.assertEqual(datetime.fromtimestamp(changes['start_ts'],tz).date(),datetime.fromtimestamp(start,tz).date())
        self.assertEqual([f['key'] for f in core.time_fields(self.db.event(eid),tz)],['date','days','start','end','post'])

if __name__ == '__main__': main(verbosity=2)
