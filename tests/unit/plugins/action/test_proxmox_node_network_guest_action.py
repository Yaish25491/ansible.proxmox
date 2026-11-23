# Copyright (c) Ansible Project
# GNU General Public License v3.0+ (see LICENSES/GPL-3.0-or-later.txt or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import absolute_import, division, print_function

__metaclass__ = type

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import ansible
import pytest


ACTION_PATH = Path(__file__).resolve().parents[3] / 'integration/targets/proxmox_node_network/action_plugins/proxmox_node_network_guest_fixture.py'
SPEC = importlib.util.spec_from_file_location('network_guest_action', ACTION_PATH)
ACTION = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ACTION)


@pytest.mark.parametrize('version,url', [
    ('2.16.20', None),
    ('2.16.20.post0', 'https://github.com/ansible/ansible.git'),
    ('2.18.20.post0', 'https://github.com/ansible/ansible'),
    ('2.23.0.dev0', 'https://github.com/ansible/ansible.git'),
])
def test_ansible_test_shadow_metadata_keeps_the_active_controller_source(tmp_path, monkeypatch, version, url):
    installed = tmp_path / 'site-packages'
    package = installed / 'ansible'
    package.mkdir(parents=True)
    (package / '__init__.py').touch()
    isolated = tmp_path / 'ansible-test'
    isolated.mkdir()
    (isolated / 'ansible').symlink_to(package, target_is_directory=True)
    for root in (installed, isolated):
        metadata = root / ('ansible_core-' + version + '.dist-info')
        metadata.mkdir()
        (metadata / 'METADATA').write_text('Metadata-Version: 2.1\nName: ansible-core\nVersion: ' + version + '\n')
    commit = '455ab0d36f5b74da5245a001145c1bac607dbf07'
    if url:
        metadata = installed / ('ansible_core-' + version + '.dist-info')
        (metadata / 'direct_url.json').write_text(json.dumps({'url': url, 'vcs_info': {'vcs': 'git', 'commit_id': commit}}))
    monkeypatch.syspath_prepend(str(isolated))
    monkeypatch.setattr(ansible, '__file__', str(isolated / 'ansible/__init__.py'))
    monkeypatch.setattr(ACTION, '__version__', version)
    monkeypatch.setattr(ACTION.ActionBase, 'run', lambda *_args: {})
    context = SimpleNamespace(resolved=True, plugin_resolved_path='/checkout/plugins/modules/proxmox_node_network.py')
    monkeypatch.setattr(ACTION.module_loader, 'find_plugin_with_context', Mock(return_value=context))
    subject = object.__new__(ACTION.ActionModule)
    subject._task = SimpleNamespace(args={'operation': 'stage'})
    subject._execute_module = Mock(return_value={'changed': False})

    assert subject.run(task_vars={}) == {'changed': False}
    args = subject._execute_module.call_args.kwargs['module_args']
    expected = 'ansible-core @ git+https://github.com/ansible/ansible.git@' + commit if url else 'ansible-core==' + version
    assert args['controller_requirement'] == expected
    assert args['collection_root'] == '/checkout'
    assert args['operation'] == 'stage'


def test_missing_active_distribution_fails_before_guest_preparation(monkeypatch):
    monkeypatch.setattr(ACTION.ActionBase, 'run', lambda *_args: {})
    monkeypatch.setattr(ACTION.module_loader, 'find_plugin_with_context', Mock(return_value=SimpleNamespace(resolved=True)))
    monkeypatch.setattr(ACTION.importlib.metadata, 'distributions', Mock(return_value=[]))
    subject = object.__new__(ACTION.ActionModule)
    subject._execute_module = Mock()

    with pytest.raises(ACTION.AnsibleActionFail, match='active Ansible-core distribution'):
        subject.run(task_vars={})
    subject._execute_module.assert_not_called()
