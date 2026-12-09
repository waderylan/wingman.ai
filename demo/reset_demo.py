"""Put the live demo back to its saved pre-demo state between rehearsal takes.

  baseline        save the current group list and the laptop records of the five demo accounts
  reset           show what a reset would remove and replace (changes nothing)
  reset --apply   delete the groups created since the baseline from the cloud store, put the laptop
                  records back, and reseed Alice, Bob and Carol's calendars, notes and rules

All accounts and records are simulated. Tunnels, accounts and passwords are never touched.
"""
import asyncio
import json
import shutil
import subprocess
import sys
import uuid
from pathlib import Path
from urllib.parse import quote

from google.cloud.firestore import AsyncClient
from google.cloud.firestore_v1 import FieldFilter
from google.oauth2.credentials import Credentials

from seed_live_demo import (BASE, ROOT, HOSTED, Owner, event_specs, notes_for, rules_for, confirm_if_needed,
                            source_events)
from representative.tools.nextcloud import CalendarReader, NextcloudAccount

PROJECT = 'gen-lang-client-0023778155'
SNAPSHOT = BASE/'baseline'
STATE = {**{n: ROOT/'infra/local/cloud-state'/n for n in HOSTED}, **{n: ROOT/'infra/local/cloud-agents'/n for n in ('dave', 'erin')}}
GROUP_LINKED = ('outbox', 'model_calls')


def store():
    token = subprocess.run('gcloud auth print-access-token', shell=True, capture_output=True, text=True, check=True).stdout.strip()
    return AsyncClient(project=PROJECT, credentials=Credentials(token))


async def groups(db):
    return {d.id: d.to_dict() for d in await db.collection('groups').get()}


def services(action):
    # Started services inherit this process's output handles, so they get none: a pipe would never close.
    subprocess.run(['powershell', '-NoProfile', '-File', str(ROOT/'infra/local/run.ps1'), '-Mode', 'Cloud', '-Action', action],
                   check=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def hosted_matches(o):
    events = source_events(o.name)
    notes = {n['title']: o.get('/api/notes/'+str(n['id']))['content'] for n in o.get('/api/notes')['notes']}
    return (sorted((e['summary'], e['start']) for e in events) == sorted((t, s) for t, s, _, _ in event_specs(o.name))
            and notes == dict(notes_for(o.name)) and o.get('/api/rules')['preferences'] == rules_for(o.name))


def reseed(o):
    """Replace one hosted account's calendar, notes and rules with the seed through the public website."""
    for event in source_events(o.name):
        if event['uid'].startswith('group-'):
            # The app and its calendar writer refuse to delete an agreed plan's event; its group is already gone,
            # so remove the event's file from Nextcloud directly.
            creds = json.loads((STATE[o.name]/'credentials.json').read_text())
            reader = CalendarReader(NextcloudAccount(**creds['nextcloud']))
            reader.http.request('DELETE', event['href'], headers={'If-Match': event['etag']}).raise_for_status()
            reader.http.close()
            continue
        confirm_if_needed(o, o.mutate('DELETE', '/api/calendar/'+quote(event['uid'], safe=''), etag=event['etag']))
    for note in o.get('/api/notes')['notes']:
        note = o.get('/api/notes/'+str(note['id']))
        confirm_if_needed(o, o.mutate('DELETE', '/api/notes/'+str(note['id']), etag=note['etag']))
    for rule in o.get('/api/rules')['preferences']:
        confirm_if_needed(o, o.mutate('DELETE', '/api/rules/'+rule['id'], revision=o.get('/api/rules')['revision']))
    for title, start, end, days in event_specs(o.name):
        confirm_if_needed(o, o.mutate('POST', '/api/calendar', {'id': uuid.uuid4().hex, 'summary': title, 'start': start, 'end': end,
                          'tentative': False, 'repeat': {'days': days, 'until': '2026-12-31'} if days else None}))
    for title, content in notes_for(o.name):
        confirm_if_needed(o, o.mutate('POST', '/api/notes', {'title': title, 'content': content, 'operation_id': uuid.uuid4().hex}))
    for rule in rules_for(o.name):
        confirm_if_needed(o, o.mutate('POST', '/api/rules', {'rule': rule, 'revision': o.get('/api/rules')['revision']}))


async def baseline():
    db = store()
    kept = set(json.loads((SNAPSHOT/'groups.json').read_text())) if (SNAPSHOT/'groups.json').exists() else set()
    takes = [g['request'].get('title') for gid, g in (await groups(db)).items() if gid not in kept]
    if takes:
        # Saving restarts the laptop services, which would break a take in progress.
        raise SystemExit(f'Groups from a take exist ({takes}); run reset --apply first.')
    for name in HOSTED:
        o = Owner(name)
        if not hosted_matches(o):
            reseed(o)
            print(f'{name}: calendar, notes and rules reseeded')
        assert hosted_matches(o), name
        o.http.close()
    services('Stop')
    try:
        if SNAPSHOT.exists():
            shutil.rmtree(SNAPSHOT)
        for name, path in STATE.items():
            shutil.copytree(path, SNAPSHOT/name)
    finally:
        services('Start')
    ids = sorted(await groups(db))
    (SNAPSHOT/'groups.json').write_text(json.dumps(ids, indent=2))
    print(f'Baseline saved: {len(ids)} existing groups kept, laptop records of {", ".join(STATE)} copied to {SNAPSHOT}')


async def reset(apply):
    db = store()
    kept = set(json.loads((SNAPSHOT/'groups.json').read_text()))
    new = {gid: g for gid, g in (await groups(db)).items() if gid not in kept}
    print(f'Groups created since the baseline ({len(new)}):')
    for gid, g in new.items():
        print(f'  {g["request"].get("title")!r}  {g["state"]}  members {[m["owner_id"] for m in g["members"]]}  {gid}')
    print('Laptop records put back from the baseline: ' + ', '.join(STATE))
    print('Calendars, notes and rules reseeded where they differ: ' + ', '.join(HOSTED))
    if not apply:
        print('Nothing changed. Run with --apply to do this.')
        return
    for gid in new:
        await db.recursive_delete(db.collection('groups').document(gid))
        for name in GROUP_LINKED:
            for doc in await db.collection(name).where(filter=FieldFilter('group_id', '==', gid)).get():
                await doc.reference.delete()
    services('Stop')
    try:
        for name, path in STATE.items():
            shutil.rmtree(path)
            shutil.copytree(SNAPSHOT/name, path)
    finally:
        services('Start')
    for name in HOSTED:
        o = Owner(name)
        if not hosted_matches(o):
            reseed(o)
        assert hosted_matches(o), f'{name}: records still differ from the seed'
        assert {g['id'] for g in o.get('/api/home')['groups']} <= kept, f'{name}: a take group is still listed'
        o.http.close()
    print(f'Reset done: {len(new)} groups deleted, laptop records restored, calendars match the seed.')


if __name__ == '__main__':
    if sys.argv[1] == 'baseline':
        asyncio.run(baseline())
    elif sys.argv[1] == 'reset':
        asyncio.run(reset('--apply' in sys.argv))
