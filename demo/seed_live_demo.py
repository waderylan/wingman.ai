"""Inventory and prepare fictional personal context for the owner's public-site demo.

Never creates a group or changes account credentials. Hosted mutations use the public
owner API. Connected representatives read their existing operator-managed data files.
"""
import json
import sys
import uuid
import sqlite3
from datetime import datetime
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo

import httpx
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'scratch' / 'live-demo-setup'  # evidence and the reset baseline (account data, git-ignored)
sys.path.insert(0, str(ROOT))
from representative.tools.nextcloud import CalendarReader, NextcloudAccount, describe
from representative.tools.nextcloud import single_event
from schemas.validation import validation_errors

OWNERS = ('alice', 'bob', 'carol', 'dave', 'erin', 'rylan')
HOSTED = ('alice', 'bob', 'carol', 'rylan')
LA = ZoneInfo('America/Los_Angeles')
DEPLOYMENT = json.loads((ROOT/'scratch/cloud-deployment/deployment.json').read_text())
WEB = DEPLOYMENT['web_url']
SECRET_KEYS = {'csrf', 'password', 'owner_token', 'coordinator_token', 'chat_token', 'app_password', 'session', 'credentials', 'groups_key', 'chat_key'}

def clean(value):
    if isinstance(value, dict):return {k:'[REDACTED]' if k.lower() in SECRET_KEYS else clean(v) for k,v in value.items()}
    if isinstance(value, list):return [clean(v) for v in value]
    return value

def save(name, data):
    (BASE/name).parent.mkdir(parents=True, exist_ok=True)
    (BASE/name).write_text(json.dumps(clean(data),indent=2,ensure_ascii=False,default=str),encoding='utf-8')

class Owner:
    def __init__(self, name):
        self.name=name
        env=dotenv_values(ROOT/'.env.cloud')
        self.http=httpx.Client(base_url=WEB, timeout=90)
        r=self.http.post('/api/session',json={'username':name,'password':env['DEMO_PASSWORD_'+name.upper()]})
        if r.status_code!=200:raise RuntimeError(f'{name} sign-in returned {r.status_code}')
        self.me=self.get('/api/me')
        assert self.me['id']==name
        self.http.headers['X-CSRF-Token']=self.me['csrf']

    def get(self, path, **params):
        r=self.http.get(path,params=params or None)
        if r.status_code!=200:raise RuntimeError(f'{self.name}: GET {path}: {r.status_code}')
        return r.json()

    def mutate(self, method, path, body=None, **params):
        r=self.http.request(method,path,json=body,params=params or None)
        try:data=r.json()
        except ValueError:data={'response':'not JSON'}
        with (BASE/'operations.jsonl').open('a',encoding='utf-8') as log:
            log.write(json.dumps(clean({'at':datetime.now(LA).isoformat(),'owner':self.name,'method':method,'path':path,'params':params,'request':body,'status':r.status_code,'response':data}),default=str)+'\n')
        if r.status_code!=200:raise RuntimeError(f'{self.name}: {method} {path}: {r.status_code}; inspect operations.jsonl')
        return data

def source_events(name):
    creds=json.loads((ROOT/f'infra/local/cloud-state/{name}/credentials.json').read_text())
    calendar=CalendarReader(NextcloudAccount(**creds['nextcloud']))
    result=[]
    for obj in calendar.objects():
        for component in obj['ical'].events:
            result.append({**describe(component),'etag':obj['etag'],'href':obj['href'],'ical':obj['ical'].to_ical().decode('utf-8')})
    calendar.http.close()
    return result

def inventory():
    result={'simulated':True,'website':WEB,'at_los_angeles':datetime.now(LA).isoformat(),'owners':{},'groups':{}}
    for name in OWNERS:
        o=Owner(name)
        home=o.get('/api/home'); friends=o.get('/api/friends')
        record={'identity':clean(o.me),'friends':friends,'home':home}
        for g in home['groups']:
            if g['id'] not in result['groups']:
                result['groups'][g['id']]={'view':o.get('/api/groups/'+g['id']),'organizer':g.get('organizer'),'state':g['state'],'title':g['title']}
        if name in HOSTED:
            record['events']=source_events(name)
            record['notes']=[o.get('/api/notes/'+str(n['id'])) for n in o.get('/api/notes')['notes']]
            record['rules']=o.get('/api/rules')
        else:
            cfg=json.loads((ROOT/f'scratch/cloud-deployment/{name}.json').read_text())
            directory=(ROOT/cfg['data_dir']).resolve()
            assert directory.is_relative_to((ROOT/'infra/local/cloud-agents').resolve())
            record['data_dir']=str(directory)
            record['files']={p.name:p.read_text(encoding='utf-8') for p in directory.iterdir() if p.is_file() and p.name in ('calendar.ics','preferences.json','agreed_plans.json','profile.json')}
            notes_dir=directory/'notes' if name=='dave' else ROOT/'data/personas/erin/notes'
            record['notes']={p.name:p.read_text(encoding='utf-8') for p in notes_dir.glob('*.md')}
        result['owners'][name]=record
        o.http.close()
    save('inventory-before.json',result)
    summary={name:{'events':len(r.get('events',[])) if name in HOSTED else 'connected calendar file','notes':len(r['notes']),'rules':len(r.get('rules',{}).get('preferences',[])) if name in HOSTED else 'connected preferences file','groups':len(r['home']['groups'])} for name,r in result['owners'].items()}
    print(json.dumps({'website':WEB,'owners':summary,'groups':[{k:g[k] for k in ('title','state','organizer')} for g in result['groups'].values()]},indent=2),flush=True)
    return result

def confirm_if_needed(o, result):
    change=result.get('change',{})
    if change.get('pending'):
        o.mutate('POST','/api/confirm/'+change['thread_id'],{'choice':'confirm'})
    elif 'saved' in change and not change['saved']:
        raise RuntimeError(f'{o.name}: source mutation was not saved; inspect operations.jsonl')

def notes_for(name):
    materials=('For Applied AI study I already have my laptop, class slides, '
               'lecture notes and practice questions. Review tool use, retrieval and evaluation. '
               'Use our existing materials; no purchases, paid subscriptions or room rental are needed.')
    if name in ('alice','rylan'):return [
        ('Sunday plans','I usually prefer to keep Sunday free, but I can make an exception for a golf outing.'),
        ('Applied AI study',materials)]
    return [('Golf equipment','I already own golf clubs, golf shoes and golf balls. I can bring my own equipment; I do not need to rent or buy anything.'),
            ('Applied AI study',materials)]

def rules_for(name):
    golf={'id':'golf-budget','kind':'hard','source':'explicit','domain':'plan','text':'Never spend more than $65 per person on a golf outing.',
          'scope':'Golf outings','field':'cost_per_person_usd','op':'<=','value':65,'unit':'USD'}
    study={'id':'study-existing-materials','kind':'hard','source':'explicit','domain':'plan','text':'Applied AI study groups must use existing materials and cost $0 per person.',
           'scope':'Applied AI study groups','field':'cost_per_person_usd','op':'<=','value':0,'unit':'USD'}
    if name in ('alice','rylan'):return [golf]
    if name=='bob':return [{'id':'golf-earliest','kind':'soft','source':'explicit','domain':'plan','text':'Prefer the earliest golf start that works for everyone.','scope':'Golf outings'}]
    if name=='carol':return [study]
    if name=='dave':return [golf]
    return [{'id':'vegetarian-meals','kind':'hard','source':'explicit','domain':'plan','text':'Only joins a meal if the place has a vegetarian main course.','scope':'Meals out'},
            {'id':'prefer-days-off','kind':'soft','source':'explicit','domain':'plan','text':'Prefers Sunday afternoons and Mondays before 6 pm, her days off.','scope':'Social plans'}]

def event_specs(name):
    if name=='erin':return [
        ('Work','2026-12-08T10:00:00-08:00','2026-12-08T18:30:00-08:00',['TU','WE','TH','FR','SA']),
        ('Long run','2026-12-13T08:30:00-08:00','2026-12-13T11:00:00-08:00',['SU']),
        ('Spanish class','2026-12-07T18:30:00-08:00','2026-12-07T20:30:00-08:00',['MO'])]
    events=[('Work','2026-12-07T09:00:00-08:00','2026-12-07T17:00:00-08:00',['MO','TU','WE','TH','FR'])]
    if name in ('alice','rylan'):events.append(('Breakfast with family','2026-12-20T09:00:00-08:00','2026-12-20T10:00:00-08:00',None))
    if name=='bob':events.append(('Help a friend move','2026-12-20T11:00:00-08:00','2026-12-20T12:00:00-08:00',None))
    if name=='carol':events.append(('Family call','2026-12-20T15:00:00-08:00','2026-12-20T16:00:00-08:00',None))
    if name=='dave':events.append(('Groceries','2026-12-20T09:00:00-08:00','2026-12-20T10:00:00-08:00',None))
    return events

def apply():
    before=json.loads((BASE/'inventory-before.json').read_text(encoding='utf-8'))
    assert before['website']==WEB
    for name in HOSTED:
        assert before['owners'][name]['identity']['simulated'] is True
        path=ROOT/f'infra/local/cloud-state/{name}/commitments.sqlite'
        if path.exists():
            with sqlite3.connect(path) as db:assert db.execute('SELECT COUNT(*) FROM commitments').fetchone()[0]==0,'Unexpected saved agreement; stop before changing sources'
    plan={'replace_hosted':{n:{'events':[{'uid':e['uid'],'title':e['summary']} for e in before['owners'][n]['events']],
                                   'notes':[{'id':v['id'],'title':v['title']} for v in before['owners'][n]['notes']],
                                   'rules':[p['id'] for p in before['owners'][n]['rules']['preferences']]} for n in HOSTED},
          'replace_connected_files':{n:[str(Path(before['owners'][n]['data_dir'])/f) for f in ('calendar.ics','preferences.json','agreed_plans.json')] for n in ('dave','erin')},
          'groups':[{'id':gid,'title':g['title'],'action':'close' if g['organizer'] in OWNERS else 'withdraw seeded members'} for gid,g in before['groups'].items()]}
    save('replacement-plan.json',plan)
    print('Replacement list saved to replacement-plan.json; proceeding under the owner\'s explicit replace authorization',flush=True)
    owners={n:Owner(n) for n in OWNERS}
    try:
        # End old work before changing its sources. Keep group history and other accounts intact.
        for gid,g in before['groups'].items():
            if g['state']=='Closed':continue
            if g['organizer'] in owners:
                owners[g['organizer']].mutate('POST','/api/groups/'+gid+'/close',{})
            else:
                members=g['view']['group']['members']
                for member in members:
                    if member['owner_id'] in owners and not member.get('withdrawn'):
                        owners[member['owner_id']].mutate('POST','/api/groups/'+gid+'/withdraw',{})
        for name in HOSTED:
            o=owners[name]
            for event in before['owners'][name]['events']:
                result=o.mutate('DELETE','/api/calendar/'+quote(event['uid'],safe=''),etag=event['etag'])
                confirm_if_needed(o,result)
            for note in before['owners'][name]['notes']:
                confirm_if_needed(o,o.mutate('DELETE','/api/notes/'+str(note['id']),etag=note['etag']))
            for rule in before['owners'][name]['rules']['preferences']:
                revision=o.get('/api/rules')['revision']
                confirm_if_needed(o,o.mutate('DELETE','/api/rules/'+rule['id'],revision=revision))
            for title,start,end,days in event_specs(name):
                body={'id':uuid.uuid4().hex,'summary':title,'start':start,'end':end,'tentative':False,
                      'repeat':{'days':days,'until':'2026-12-31'} if days else None}
                confirm_if_needed(o,o.mutate('POST','/api/calendar',body))
            for title,content in notes_for(name):
                confirm_if_needed(o,o.mutate('POST','/api/notes',{'title':title,'content':content,'operation_id':uuid.uuid4().hex}))
            for rule in rules_for(name):
                assert not validation_errors('persona-preferences.schema.json',[rule])
                confirm_if_needed(o,o.mutate('POST','/api/rules',{'rule':rule,'revision':o.get('/api/rules')['revision']}))
            assert o.get('/api/rules')['preferences']==rules_for(name)
            assert len(o.get('/api/notes')['notes'])==len(notes_for(name))
            print(name+': calendar, notes and rules replaced and read back through the public website',flush=True)
        for name in ('dave','erin'):
            import icalendar
            directory=Path(before['owners'][name]['data_dir'])
            assert directory.resolve().is_relative_to((ROOT/'infra/local/cloud-agents').resolve())
            calendar=icalendar.Calendar();calendar.add('version','2.0');calendar.add('prodid','-//Capstone simulated live demo//EN')
            for title,start,end,days in event_specs(name):
                cal=single_event(uuid.uuid4().hex+'@simulated-demo',title,datetime.fromisoformat(start),datetime.fromisoformat(end),False,
                                 {'days':days,'until':'2026-12-31'} if days else None)
                for event in cal.events:calendar.add_component(event)
            old=json.loads((directory/'preferences.json').read_text())
            preferences={'revision':old.get('revision',0)+1,'preferences':rules_for(name)}
            assert not validation_errors('persona-preferences.schema.json',preferences['preferences'])
            for filename,data in [('calendar.ics',calendar.to_ical()),('preferences.json',json.dumps(preferences,indent=2).encode()),('agreed_plans.json',b'{}\n')]:
                temp=directory/(filename+'.demo-seed.tmp');temp.write_bytes(data);temp.replace(directory/filename)
            if name=='dave':
                (directory/'notes').mkdir(exist_ok=True)
                (directory/'notes/applied-ai-study.md').write_text('I have my laptop and Applied AI lecture notes. I can use existing course materials to review tool use, retrieval and evaluation without purchases.',encoding='utf-8')
            assert json.loads((directory/'preferences.json').read_text())==preferences
            print(name+': independent calendar and preferences replaced and read back',flush=True)
    finally:
        for o in owners.values():o.http.close()
    save('seed-complete.json',{'simulated':True,'website':WEB,'at_los_angeles':datetime.now(LA).isoformat(),
                               'owners':list(OWNERS),'activities':['golf','Applied AI study group'],'created_groups':[]})

if __name__=='__main__':
    if sys.argv[1]=='inventory':inventory()
    elif sys.argv[1]=='apply':apply()
