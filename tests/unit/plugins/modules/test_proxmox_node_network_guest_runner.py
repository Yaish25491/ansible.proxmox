# Copyright (c) Ansible Project
# GNU General Public License v3.0+ (see LICENSES/GPL-3.0-or-later.txt or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import absolute_import, division, print_function

__metaclass__ = type

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml


RUNNER_PATH = Path(__file__).resolve().parents[3] / 'integration/targets/proxmox_node_network/files/guest_runner.py'
SPEC = importlib.util.spec_from_file_location('proxmox_node_network_guest_runner', RUNNER_PATH)
RUNNER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(RUNNER)


def test_completed_phase_keeps_failure_details_and_redacts_guest_credentials(tmp_path, monkeypatch):
    config = tmp_path / 'ansible_collections/ansible/proxmox/tests/integration/integration_config.yml'
    config.parent.mkdir(parents=True)
    config.write_text(yaml.safe_dump({'proxmox_api_token_secret': 'guest-secret', 'proxmox_api_password': 'guest-password',
                                     'proxmox_api_otp': '123456', 'proxmox_api_host': '127.0.0.1'}))
    monkeypatch.setattr(RUNNER, 'GUEST_ROOT', tmp_path)
    monkeypatch.setattr(RUNNER.sys, 'argv', ['guest_runner.py', 'tests'])
    synced = []

    def sync():
        assert (tmp_path / 'tests.log').exists()
        assert not (tmp_path / 'tests.status.json').exists()
        synced.append(True)

    monkeypatch.setattr(RUNNER.os, 'sync', sync)

    def run(_argv, **kwargs):
        kwargs['stdout'].write('TASK [Install runtime]\nfatal: failed: guest-secret guest-password 123456\nTraceback: useful details\n')
        return SimpleNamespace(returncode=2)

    monkeypatch.setattr(RUNNER.subprocess, 'run', run)
    RUNNER.main()
    log = (tmp_path / 'tests.log').read_text()
    for secret in ['guest-secret', 'guest-password', '123456']:
        assert secret not in log
    assert 'TASK [Install runtime]' in log
    assert 'Traceback: useful details' in log
    assert json.loads((tmp_path / 'tests.status.json').read_text()) == {'exited': True, 'exitcode': 2}
    assert not (tmp_path / 'tests.raw.log').exists()
    assert synced == [True]


@pytest.mark.parametrize('config', ['[invalid', '[]', 'proxmox_api_password: [guest-secret]'])
def test_unreadable_configuration_withholds_the_log_instead_of_exposing_credentials(tmp_path, config):
    raw = tmp_path / 'raw.log'
    raw.write_text('failure with guest-secret')
    path = tmp_path / 'config.yml'
    path.write_text(config)
    result = RUNNER.sanitized_log(raw, path)
    assert 'withheld' in result
    assert 'guest-secret' not in result


def test_failure_before_guest_credentials_exist_still_has_diagnostics(tmp_path):
    raw = tmp_path / 'raw.log'
    raw.write_text('TASK [Install packages]\nfatal: package unavailable\n')
    assert RUNNER.sanitized_log(raw, tmp_path / 'missing.yml') == raw.read_text()
