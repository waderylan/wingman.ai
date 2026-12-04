"""Abrupt process exits exercise replacement recovery with isolated simulated remote stores."""

import json
import asyncio
import subprocess
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]
PROCESS = r'''
import asyncio, json, os, sys
from pathlib import Path
from types import SimpleNamespace
from fastapi import FastAPI
from fastapi.testclient import TestClient
from representative.accounts import Accounts
from representative.chat.host import build_host
from representative.provisioning import Provisioner
from representative.service import Service
from representative.tools.nextcloud import NextcloudAccount
from representative.json_files import write_json
import representative.provisioning as provisioning

root, replacement, phase, mode = Path(sys.argv[1]), *sys.argv[2:]
remote = root / 'simulated-remote.json'
def read_remote(): return json.loads(remote.read_text())
def save_remote(value): write_json(remote, value)
def crash(at):
    if mode == 'crash' and at == phase: os._exit(73)

class Nextcloud:
    def refuse_taken(self, user):
        assert user not in read_remote()['users']
    def create_user(self, user, name):
        value = read_remote(); value['users'].append(user); save_remote(value)
        crash('source')
        return NextcloudAccount('http://simulated-nextcloud', user, 'simulated-password')
    def delete_user(self, user):
        value = read_remote(); value['users'] = [name for name in value['users'] if name != user]; save_remote(value)

class Enrollment:
    def enroll(self, owner_id, name, simulated, owner_token, url, token):
        value = read_remote(); value['agent'] = {'url': url, 'token': token}; save_remote(value)
    def replace_agent(self, owner_id, url, token):
        value = read_remote(); value['agent'] = {'url': url, 'token': token}; save_remote(value)
        crash('enrollment')

accounts = Accounts(root / 'accounts.sqlite')
provisioner = Provisioner(root / 'state', 'http://hosted.test', Nextcloud(), Enrollment(), accounts)
profile = {'id': 'nora', 'name': 'Nora', 'timezone': 'America/Los_Angeles', 'simulated': True}
connect = {'owner_token': 'simulated-owner', 'coordinator_token': 'simulated-old-groups',
           'chat_token': 'simulated-old-chat', 'url': 'http://old-agent.test', 'rpc_url': 'http://old-agent.test/rpc',
           'name': 'Old simulated agent', 'chat': True}
state = root / 'state' / 'nora'
if mode == 'crash':
    save_remote({'users': [], 'agent': None})
    provisioner.create_connected(profile, 'simulated-passphrase', connect)
    write_json(state / 'preferences.json', {'revision': 3, 'preferences': []})
    write_json(state / 'grants.json', {'saved-group': {'revoked': True}})
    write_json(state / 'planning_refresh.json', {'previous': 'simulated-pending-notice'})
    write_json(root / 'previous.json', {name: (state / name).read_text() for name in (
        'credentials.json', 'preferences.json', 'grants.json', 'planning_refresh.json')})

original_write = provisioning.write_json
def write_and_crash(path, value):
    original_write(path, value)
    if path.name == 'representative_replacement.json':
        if value.get('phase') == 'preparing' and not value.get('target_credentials') and not value.get('nextcloud_started'):
            crash('journal')
        if value.get('phase') == 'committed': crash('commit')
    if path.name == 'credentials.json': crash('credentials')
provisioning.write_json = write_and_crash
original_kind = accounts.set_representative
def kind_and_crash(owner, kind):
    original_kind(owner, kind)
    crash('kind')
accounts.set_representative = kind_and_crash

service = Service(root / 'state', 'http://localhost:9200', 'http://simulated-coordinator',
                  accounts, provisioner, None, None)
class Coordinator:
    async def home(self): return {'groups': []}
    async def close(self): pass
async def nothing(): pass
async def open_runtime(owner_id):
    crash('runtime')
    kind = 'hosted' if mode == 'crash' and replacement == 'hosted' else accounts.representative(owner_id)
    credentials = json.loads((state / 'credentials.json').read_text())
    if kind == 'connected': assert credentials['agent']['url']
    else: assert credentials['nextcloud']['user'] == owner_id
    app = FastAPI()
    @app.get('/api/me')
    async def me(): return {'id': owner_id, 'kind': kind}
    return SimpleNamespace(owner_id=owner_id, owner_app=app, a2a_app=None, coordinator=Coordinator(),
                           close=nothing, resend_and_poll=nothing)
service._open = service._open_hosted = open_runtime

async def run():
    if mode == 'crash':
        service.runtimes['nora'] = SimpleNamespace(owner_id='nora', coordinator=Coordinator(), close=nothing,
                                                   membership=SimpleNamespace(lock=asyncio.Lock()))
        if replacement == 'hosted': await service.switch_to_hosted('nora')
        else: await service.reconnect('nora', {**connect, 'url': 'http://new-agent.test',
                                                'coordinator_token': 'simulated-new-groups'})
        raise AssertionError('requested crash did not occur')
    await service.start_runtime('nora')
    kind = accounts.representative('nora')
    credentials = json.loads((state / 'credentials.json').read_text())
    committed = phase in ('commit', 'kind')
    expected_kind = replacement if committed else 'connected'
    assert kind == expected_kind
    assert json.loads((state / 'representative_replacement.json').read_text()) == {}
    if not committed:
        previous = json.loads((root / 'previous.json').read_text())
        assert all((state / name).read_text() == text for name, text in previous.items())
        assert read_remote()['agent'] == {'url': connect['url'], 'token': connect['coordinator_token']}
        assert read_remote()['users'] == []
    else:
        url = credentials['agent']['url'] if kind == 'connected' else 'http://hosted.test/a2a/nora'
        assert read_remote()['agent'] == {'url': url, 'token': credentials['coordinator_token']}
        assert read_remote()['users'] == (['nora'] if kind == 'hosted' else [])
    host = build_host(accounts, service.sessions, service.runtimes, None, None, None, 'http://localhost:9200',
                      web_dist=root / 'no-web')
    with TestClient(host, base_url='http://localhost:9200') as client:
        assert client.post('/api/session', json={'username': 'nora', 'password': 'simulated-passphrase'}).status_code == 200
        assert client.get('/api/me').json() == {'id': 'nora', 'kind': expected_kind}
    print(json.dumps({'replacement': replacement, 'crash_phase': phase, 'recovered_kind': kind, 'signed_in': True}))
asyncio.run(run())
'''


@pytest.mark.parametrize("replacement,phase", [
    (replacement, phase)
    for replacement in ("connected", "hosted")
    for phase in ("journal", "enrollment", "credentials", "runtime", "commit", "kind")
] + [("hosted", "source")])
def test_abrupt_replacement_process_exit_recovers_before_runtime_and_sign_in(tmp_path, replacement, phase):
    args = [sys.executable, "-c", PROCESS, str(tmp_path), replacement, phase]
    stopped = subprocess.run([*args, "crash"], cwd=ROOT, capture_output=True, text=True, timeout=30)
    assert stopped.returncode == 73, stopped.stdout + stopped.stderr
    restarted = subprocess.run([*args, "restart"], cwd=ROOT, capture_output=True, text=True, timeout=30)
    assert restarted.returncode == 0, restarted.stdout + restarted.stderr
    result = json.loads(restarted.stdout)
    assert result["signed_in"]


def test_failed_recovery_keeps_journal_and_does_not_choose_a_runtime(tmp_path, monkeypatch):
    import httpx
    from representative.tests.test_connected import connected_account, service_for

    provisioner, state = connected_account(tmp_path)
    saved = (state / "credentials.json").read_text()
    provisioner.add_hosted("nora")
    replace = provisioner.coordinator.replace_agent

    def unavailable(*args):
        raise httpx.ConnectError("simulated unavailable enrollment")

    monkeypatch.setattr(provisioner.coordinator, "replace_agent", unavailable)
    opened = []
    service = service_for(provisioner, tmp_path, opened)
    with pytest.raises(httpx.ConnectError):
        asyncio.run(service.start_runtime("nora"))
    assert opened == []
    assert provisioner._replacement("nora")["phase"] == "preparing"
    monkeypatch.setattr(provisioner.coordinator, "replace_agent", replace)
    asyncio.run(service.start_runtime("nora"))
    assert len(opened) == 1
    assert (state / "credentials.json").read_text() == saved
    assert provisioner.accounts.representative("nora") == "connected"
    assert provisioner.nextcloud.users == set()
    assert provisioner._replacement("nora") == {}


def test_failed_account_commit_closes_unserved_runtime_and_startup_finishes_commit(tmp_path, monkeypatch):
    from representative.tests.test_connected import connected_account, service_for

    provisioner, state = connected_account(tmp_path)
    opened = []
    service = service_for(provisioner, tmp_path, opened)
    old_runtime = service.runtimes["nora"]
    set_kind = provisioner.accounts.set_representative

    def unavailable(*args):
        raise RuntimeError("simulated interrupted account commit")

    monkeypatch.setattr(provisioner.accounts, "set_representative", unavailable)
    with pytest.raises(RuntimeError, match="account commit"):
        asyncio.run(service.switch_to_hosted("nora"))
    assert service.runtimes["nora"] is old_runtime
    assert service.closed == [True]
    assert provisioner._replacement("nora")["phase"] == "committed"
    monkeypatch.setattr(provisioner.accounts, "set_representative", set_kind)
    asyncio.run(service.start_runtime("nora"))
    assert provisioner.accounts.representative("nora") == "hosted"
    assert provisioner._replacement("nora") == {}
    assert json.loads((state / "credentials.json").read_text())["nextcloud"]["user"] == "nora"
