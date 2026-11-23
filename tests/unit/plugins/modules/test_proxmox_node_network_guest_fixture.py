# Copyright (c) Ansible Project
# GNU General Public License v3.0+ (see LICENSES/GPL-3.0-or-later.txt or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import absolute_import, division, print_function

__metaclass__ = type

import importlib.util
from pathlib import Path
from unittest.mock import Mock

import pytest


FIXTURE_PATH = Path(__file__).resolve().parents[3] / 'integration/targets/proxmox_node_network/library/proxmox_node_network_guest_fixture.py'
SPEC = importlib.util.spec_from_file_location('proxmox_node_network_guest_fixture', FIXTURE_PATH)
HELPER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(HELPER)


@pytest.fixture
def environment(pool_environment):
    module, client, _api = pool_environment()
    module.params.update(node='pve01', vmid=18000, name='ansible-netenv-18000-28000', storage='local-lvm', media_storage='local',
                         operation='preflight', phase='tests')
    api = Mock()
    guests, disks, media = [], [], []

    def get(path, **params):
        if path == 'nodes':
            return [{'node': 'pve01'}]
        if path == 'nodes/pve01/lxc':
            return []
        if path in ('cluster/resources', 'nodes/pve01/qemu'):
            return list(guests)
        if path == 'nodes/pve01/status':
            return {'memory': {'available': 16 * 1024 ** 3}}
        if path.endswith('/qemu/18000/config'):
            return {'name': module.params['name']}
        if path.endswith('/status'):
            return {'active': 1, 'avail': 40 * 1024 ** 3}
        if path in ('storage/local', 'storage/local-lvm'):
            return {'content': 'images,iso,import'}
        if path.endswith('/local/content'):
            return list(media)
        if path.endswith('/local-lvm/content'):
            return list(disks)
        raise AssertionError(path)

    api.get.side_effect = get
    client._api = api
    return module, client, api, guests, disks, media


def execute(module, client):
    subject = HELPER.GuestFixture(module, client)
    with pytest.raises(module.Exit) as result:
        subject.execute()
    return result.value.args[0]


@pytest.mark.parametrize('options', [{'vmid': 100}, {'vmid': 20000}, {'name': 'existing'}, {'name': 'ansible-netenv-18000-28000-extra'}])
def test_generated_namespace_is_required_before_any_mutation(environment, options):
    module, client, api, _guests, _disks, _media = environment
    module.params.update(options)
    subject = HELPER.GuestFixture(module, client)
    with pytest.raises(module.Fail):
        subject.execute()
    api.post.assert_not_called()
    api.put.assert_not_called()
    api.delete.assert_not_called()


def test_preflight_only_claims_an_empty_namespace(environment):
    module, client, api, _guests, _disks, _media = environment
    assert execute(module, client)['guest']['ready'] is True
    api.post.assert_not_called()
    api.put.assert_not_called()
    api.delete.assert_not_called()


@pytest.mark.parametrize('kind', ['guest', 'disk', 'image', 'seed'])
def test_preparation_refuses_existing_guests_volumes_and_media(environment, kind):
    module, client, api, guests, disks, media = environment
    if kind == 'guest':
        guests.append({'vmid': 18000, 'type': 'qemu', 'name': 'pre-existing'})
    elif kind == 'disk':
        disks.append({'volid': 'local-lvm:vm-18000-disk-0'})
    else:
        media.append({'volid': HELPER.GuestFixture(module, client)._volumes()[0 if kind == 'image' else 1]})
    subject = HELPER.GuestFixture(module, client)
    with pytest.raises(module.Fail):
        subject.execute()
    api.post.assert_not_called()
    api.put.assert_not_called()
    api.delete.assert_not_called()


@pytest.mark.parametrize('guest', [None, {'vmid': 18000, 'type': 'qemu', 'name': 'other'},
                                   {'vmid': 18000, 'type': 'lxc', 'name': 'ansible-netenv-18000-28000'}])
def test_each_guest_action_requires_fresh_ownership(environment, guest):
    module, client, api, guests, _disks, _media = environment
    module.params['operation'] = 'agent'
    if guest:
        guests.append(guest)
    subject = HELPER.GuestFixture(module, client)
    with pytest.raises(module.Fail):
        subject.execute()
    api.post.assert_not_called()


def test_cleanup_refuses_a_still_existing_vm(environment):
    module, client, api, guests, _disks, _media = environment
    module.params['operation'] = 'cleanup'
    guests.append({'vmid': 18000, 'type': 'qemu', 'name': module.params['name']})
    subject = HELPER.GuestFixture(module, client)
    with pytest.raises(module.Fail):
        subject.execute()
    api.delete.assert_not_called()


@pytest.mark.parametrize('node', ['pve01', 'pve02'])
@pytest.mark.parametrize('kind', ['qemu', 'lxc'])
def test_cleanup_refuses_vm_id_reuse_on_any_cluster_node(environment, node, kind):
    module, client, api, _guests, _disks, _media = environment
    module.params['operation'] = 'cleanup'
    original_get = api.get.side_effect

    def get(path, **parameters):
        if path == 'nodes':
            return [{'node': 'pve01'}, {'node': 'pve02'}]
        if path == 'nodes/' + node + '/' + kind:
            return [{'vmid': 18000}]
        if path.startswith('nodes/pve02/'):
            return []
        return original_get(path, **parameters)

    api.get.side_effect = get
    subject = HELPER.GuestFixture(module, client)
    with pytest.raises(module.Fail, match='identifier is occupied'):
        subject.execute()
    api.delete.assert_not_called()


@pytest.mark.parametrize('nodes', [[], [{'node': 'other'}]])
def test_cleanup_requires_the_hosting_node_in_checked_discovery(environment, nodes):
    module, client, api, _guests, _disks, _media = environment
    module.params['operation'] = 'cleanup'
    original_get = api.get.side_effect
    api.get.side_effect = lambda path, **parameters: nodes if path == 'nodes' else original_get(path, **parameters)
    subject = HELPER.GuestFixture(module, client)
    with pytest.raises(module.Fail, match='Invalid cluster node discovery'):
        subject.execute()
    api.delete.assert_not_called()


def test_cleanup_deletes_only_owned_media_and_disks_and_verifies_absence(environment):
    module, client, api, _guests, disks, media = environment
    module.params['operation'] = 'cleanup'
    disks.append({'volid': 'local-lvm:vm-18000-disk-0'})
    own_media = HELPER.GuestFixture(module, client)._volumes()
    media.extend({'volid': volume} for volume in own_media + ['local:iso/existing.iso'])

    def delete(path):
        if '/local-lvm/' in path:
            disks.clear()
        else:
            media[:] = [entry for entry in media if entry['volid'] not in own_media]

    api.delete.side_effect = delete
    assert execute(module, client)['guest']['absent'] is True
    assert api.delete.call_count == 3
    assert media == [{'volid': 'local:iso/existing.iso'}]


def test_cleanup_continues_after_media_delete_failure(environment):
    module, client, api, _guests, disks, media = environment
    module.params['operation'] = 'cleanup'
    disks.append({'volid': 'local-lvm:vm-18000-disk-0'})
    media.extend({'volid': volume} for volume in HELPER.GuestFixture(module, client)._volumes())
    api.delete.side_effect = RuntimeError('unavailable')
    subject = HELPER.GuestFixture(module, client)
    with pytest.raises(module.Fail):
        subject.execute()
    assert api.delete.call_count == 3


@pytest.mark.parametrize('wait_fails', [False, True])
def test_cleanup_attempts_every_delete_before_waiting_for_async_tasks(environment, wait_fails):
    module, client, api, _guests, disks, media = environment
    disks.append({'volid': 'local-lvm:vm-18000-disk-0'})
    subject = HELPER.GuestFixture(module, client)
    media.extend({'volid': volume} for volume in subject._volumes())
    upid = 'UPID:pve01:00000001:00000001:00000001:imgdel:local:root@pam:'

    def delete(path):
        if '/local-lvm/' in path:
            disks.clear()
        else:
            media[:] = [entry for entry in media if entry['volid'] not in subject._volumes()]
        return upid

    def wait(result):
        assert api.delete.call_count == 3
        assert result == upid
        if wait_fails:
            raise module.Fail('task failed')

    api.delete.side_effect = delete
    subject._wait = Mock(side_effect=wait)
    if wait_fails:
        with pytest.raises(module.Fail, match='task failed'):
            subject.cleanup()
        assert subject._wait.call_count == 1
    else:
        assert subject.cleanup()['absent'] is True
        assert subject._wait.call_count == 3


def test_cleanup_refuses_unexpected_disk_names(environment):
    module, client, api, _guests, disks, _media = environment
    module.params['operation'] = 'cleanup'
    disks.append({'volid': 'local-lvm:vm-99999-disk-0'})
    subject = HELPER.GuestFixture(module, client)
    with pytest.raises(module.Fail):
        subject.execute()
    api.delete.assert_not_called()


def test_verification_fails_when_owned_media_remains(environment):
    module, client, _api, _guests, _disks, media = environment
    module.params['operation'] = 'verify'
    media.append({'volid': HELPER.GuestFixture(module, client)._volumes()[0]})
    subject = HELPER.GuestFixture(module, client)
    with pytest.raises(module.Fail):
        subject.execute()


def test_guest_agent_not_yet_available_is_a_bounded_status(environment):
    module, client, api, guests, _disks, _media = environment
    module.params['operation'] = 'agent'
    guests.append({'vmid': 18000, 'type': 'qemu', 'name': module.params['name']})
    api.post.side_effect = RuntimeError('booting')
    result = execute(module, client)
    assert result['guest'] == {'ready': False, 'error_type': 'RuntimeError', 'error': 'booting'}
    assert result['changed'] is False


def test_check_mode_never_launches_guest_commands(environment):
    module, client, api, guests, _disks, _media = environment
    module.params['operation'] = 'tests'
    module.check_mode = True
    guests.append({'vmid': 18000, 'type': 'qemu', 'name': module.params['name']})
    assert execute(module, client)['guest']['prediction_only'] is True
    api.post.assert_not_called()


@pytest.mark.parametrize('url,checksum', [('http://example.invalid/image', 'a' * 128), ('https://example.invalid/image', 'bad')])
def test_download_requires_https_and_exact_checksum_before_requests(environment, url, checksum):
    module, client, api, guests, _disks, _media = environment
    module.params.update(operation='download', image_url=url, image_checksum=checksum)
    guests.append({'vmid': 18000, 'type': 'qemu', 'name': module.params['name']})
    subject = HELPER.GuestFixture(module, client)
    with pytest.raises(module.Fail):
        subject.execute()
    api.post.assert_not_called()


def test_configure_never_replaces_an_existing_guest_disk(environment):
    module, client, api, _guests, _disks, _media = environment
    subject = HELPER.GuestFixture(module, client)
    subject._require_owned_vm = Mock(return_value={'scsi0': 'local-lvm:vm-18000-disk-0'})
    with pytest.raises(module.Fail):
        subject.configure()
    api.put.assert_not_called()


def test_configure_imports_only_new_guest_namespace_and_checks_disk_readback(environment):
    module, client, api, _guests, _disks, _media = environment
    subject = HELPER.GuestFixture(module, client)
    subject._require_owned_vm = Mock(side_effect=[{}, {'scsi0': 'local-lvm:vm-18000-disk-0,size=32G'}, {'boot': 'order=scsi0'}])
    subject._wait = Mock()
    assert subject.configure()['configured'] is True
    assert api.post.call_args.kwargs['scsi0'] == 'local-lvm:0,import-from=local:import/ansible-netenv-18000-28000.qcow2'
    assert 'boot' not in api.post.call_args.kwargs
    assert api.put.call_args_list[0].kwargs == {'disk': 'scsi0', 'size': '32G'}
    assert api.put.call_args_list[1].kwargs == {'boot': 'order=scsi0'}
    assert api.put.call_args_list[1].args == ('nodes/pve01/qemu/18000/config',)


@pytest.mark.parametrize('boot', [None, 'order=net0;ide2'])
def test_configure_rejects_a_boot_order_that_excludes_the_imported_disk(environment, boot):
    module, client, _api, _guests, _disks, _media = environment
    subject = HELPER.GuestFixture(module, client)
    subject._require_owned_vm = Mock(side_effect=[{}, {'scsi0': 'local-lvm:vm-18000-disk-0'}, {'boot': boot}])
    subject._wait = Mock()
    with pytest.raises(module.Fail, match='boot order'):
        subject.configure()
    assert client._changed is True


def test_agent_failure_and_collected_logs_redact_host_credentials(environment):
    module, client, api, _guests, _disks, _media = environment
    module.no_log_values = {'host-secret'}
    subject = HELPER.GuestFixture(module, client)
    api.post.side_effect = RuntimeError('agent unavailable: host-secret')
    assert 'host-secret' not in subject.agent()['error']
    api.get.side_effect = None
    api.get.return_value = {'content': 'TASK failed: host-secret\nTraceback: useful details', 'truncated': False}
    result = subject.collect()
    assert 'host-secret' not in result['log']
    assert 'Traceback: useful details' in result['log']
    assert result['truncated'] is False


def test_configure_fails_when_fresh_disk_identity_is_unexpected(environment):
    module, client, _api, _guests, _disks, _media = environment
    subject = HELPER.GuestFixture(module, client)
    subject._require_owned_vm = Mock(side_effect=[{}, {'scsi0': 'foreign:vm-18000-disk-0'}])
    subject._wait = Mock()
    with pytest.raises(module.Fail):
        subject.configure()
    assert client._changed is True


def test_guest_status_boot_retry_and_valid_completion(environment):
    module, client, api, _guests, _disks, _media = environment
    subject = HELPER.GuestFixture(module, client)
    api.get.side_effect = RuntimeError('booting')
    assert subject.status() == {'exited': False, 'error_type': 'RuntimeError'}
    api.get.side_effect = None
    api.get.return_value = {'content': '{"exited": true, "exitcode": 2}'}
    assert subject.status() == {'exited': True, 'exitcode': 2}


@pytest.mark.parametrize('status', [{}, {'content': 'broken'}, {'content': '[]'}, {'content': '{"exited": true}'}])
def test_guest_status_rejects_invalid_completion_data(environment, status):
    module, client, api, _guests, _disks, _media = environment
    subject = HELPER.GuestFixture(module, client)
    api.get.side_effect = None
    api.get.return_value = status
    with pytest.raises(module.Fail):
        subject.status()


def test_guest_transport_requires_a_pid_and_preserves_real_command_failure(environment):
    module, client, api, _guests, _disks, _media = environment
    subject = HELPER.GuestFixture(module, client)
    api.post.return_value = {}
    with pytest.raises(module.Fail):
        subject._exec(['/usr/bin/true'])
    api.post.return_value = {'pid': 12}
    api.get.side_effect = None
    api.get.return_value = {'exited': True, 'exitcode': 3}
    with pytest.raises(module.Fail):
        subject._exec_wait(['/usr/bin/false'])
    assert client._changed is True


def test_guest_phase_launch_runs_independently_of_the_agent(environment):
    module, client, _api, _guests, _disks, _media = environment
    subject = HELPER.GuestFixture(module, client)
    subject._exec_wait = Mock()
    assert subject.launch('install') == {'phase': 'install', 'started': True}
    argv = subject._exec_wait.call_args.args[0]
    assert argv[:3] == ['/usr/bin/systemd-run', '--unit=ansible-net-install', '--collect']
    assert argv[-2:] == [HELPER.GUEST_FILES + '/guest_runner.py', 'install']


@pytest.mark.parametrize('kernel,ready', [('6.17.0-pve\n', True), ('6.12.0-cloud-amd64\n', False)])
def test_restart_readiness_requires_the_new_proxmox_kernel(environment, kernel, ready):
    module, client, _api, _guests, _disks, _media = environment
    subject = HELPER.GuestFixture(module, client)
    subject._exec_wait = Mock(return_value={'out-data': kernel})
    assert subject.agent() == {'ready': ready}


def test_waited_command_timeout_is_reported(environment, monkeypatch):
    module, client, api, _guests, _disks, _media = environment
    subject = HELPER.GuestFixture(module, client)
    subject._exec = Mock(return_value=1)
    monkeypatch.setattr(HELPER.time, 'monotonic', Mock(side_effect=[0, 121]))
    with pytest.raises(module.Fail):
        subject._exec_wait(['/usr/bin/true'])
    api.get.assert_not_called()
