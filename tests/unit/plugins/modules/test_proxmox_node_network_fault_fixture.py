# Copyright: (c) 2026, Ansible Proxmox Collection contributors
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import absolute_import, division, print_function

__metaclass__ = type

import importlib.util
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest


FIXTURE_PATH = Path(__file__).resolve().parents[3] / "integration/targets/proxmox_node_network/library/proxmox_node_network_fault_fixture.py"
SPEC = importlib.util.spec_from_file_location("proxmox_node_network_fault_fixture", FIXTURE_PATH)
HELPER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(HELPER)
MARKER = "Ansible owned network 18000-28000"
ROOT = "nodes/pve01/network"
PATH = ROOT + "/vmbr18000"


def adapter(fault):
    module = SimpleNamespace(params={"node": "pve01", "iface": "vmbr18000", "marker": MARKER, "fault": fault})
    client, api = Mock(), Mock()
    return HELPER.FaultAPI(module, client, api), client, api


@pytest.mark.parametrize("fault", ["reject_write", "ignore_write", "ignore_delete", "task_failed", "task_timeout", "invalid_task"])
def test_injected_failures_never_forward_mutations(fault):
    subject, _client, api = adapter(fault)
    if fault == "reject_write":
        with pytest.raises(HELPER.InjectedFault, match="before writing"):
            subject.put(PATH, comments=MARKER + " updated")
    elif fault == "ignore_write":
        assert subject.put(PATH, comments=MARKER + " updated") is None
    elif fault == "ignore_delete":
        assert subject.delete(PATH) is None
    else:
        result = subject.put(ROOT)
        assert result == ("injected-invalid-upid" if fault == "invalid_task" else subject.upid)
    api.put.assert_not_called()
    api.delete.assert_not_called()
    api.post.assert_not_called()


def test_readback_failure_forwards_only_the_owned_comment_update():
    subject, client, api = adapter("readback_error")
    subject.put(PATH, comments=MARKER + " updated", type="bridge")
    api.put.assert_called_once_with(PATH, comments=MARKER + " updated", type="bridge")
    with pytest.raises(HELPER.InjectedFault, match="completed write"):
        subject.response(ROOT)
    client.get_response.assert_not_called()


@pytest.mark.parametrize("operation,path,parameters", [
    ("put", ROOT, {}), ("put", PATH, {"comments": "unowned"}),
    ("put", ROOT + "/vmbr0", {"comments": MARKER + " updated"}),
    ("delete", ROOT, {}), ("delete", PATH, {}), ("post", ROOT, {}),
])
def test_unexpected_or_unowned_writes_are_refused(operation, path, parameters):
    subject, _client, api = adapter("readback_error")
    with pytest.raises(HELPER.InjectedFault):
        getattr(subject, operation)(path, **parameters)
    api.put.assert_not_called()
    api.delete.assert_not_called()
    api.post.assert_not_called()


def test_reads_reuse_the_existing_authenticated_client():
    subject, client, api = adapter("ignore_write")
    assert subject.get(ROOT, type="bridge") == api.get.return_value
    api.get.assert_called_once_with(ROOT, type="bridge")
    assert subject.response(ROOT) == client.get_response.return_value
    client.get_response.assert_called_once_with(ROOT)
    assert subject(ROOT) == api.return_value
    assert subject.access is api.access


@pytest.mark.parametrize("fault,status", [("task_failed", "stopped"), ("task_timeout", "running")])
def test_synthetic_tasks_cannot_contact_real_node_tasks(fault, status):
    subject, _client, api = adapter(fault)
    task = subject.nodes("pve01").tasks(subject.upid)
    assert task.status.get()["status"] == status
    assert task.log.get(limit=50)[0]["t"] == "Injected integration task failure"
    with pytest.raises(HELPER.InjectedFault):
        subject.nodes("other")
    with pytest.raises(HELPER.InjectedFault):
        task.tasks("UPID:unowned:1:")
    api.nodes.assert_not_called()


@pytest.mark.parametrize("options", [{"iface": "vmbr0"}, {"owned_ifaces": []}, {"marker": "unowned"}])
def test_fixture_refuses_unclaimed_or_system_bridges(pool_environment, options):
    module, client, api = pool_environment()
    module.params.update(node="pve01", iface="vmbr18000", owned_ifaces=["vmbr18000"], marker=MARKER, fault="ignore_write",
                         production_module_path="production")
    module.params.update(options)
    with pytest.raises(module.Fail, match="generated owned"):
        HELPER.run_fixture(module, client)
    assert api.reads == []
    assert api.writes == []


@pytest.mark.parametrize("current", [None, {}, {"type": "bridge", "comments": None},
                                     {"type": "eth", "comments": MARKER}, {"type": "bridge", "comments": "unowned"}])
def test_fixture_requires_fresh_ownership_before_injection(pool_environment, monkeypatch, current):
    module, client, api = pool_environment()
    module.params.update(node="pve01", iface="vmbr18000", owned_ifaces=["vmbr18000"], marker=MARKER, fault="ignore_write",
                         production_module_path="production")
    handler = Mock()
    handler.call_api.return_value = current
    monkeypatch.setattr(HELPER, "load_handler", Mock(return_value=Mock(return_value=handler)))
    with pytest.raises(module.Fail, match="ownership comment"):
        HELPER.run_fixture(module, client)
    handler.execute.assert_not_called()
    assert api.writes == []


@pytest.mark.parametrize("fault,state", [("readback_error", "present"), ("ignore_delete", "absent"),
                                         ("task_failed", "applied"), ("task_timeout", "applied"), ("invalid_task", "applied")])
def test_fixture_reuses_the_production_handler_and_client(pool_environment, monkeypatch, fault, state):
    module, client, _api = pool_environment()
    module.params.update(node="pve01", iface="vmbr18000", owned_ifaces=["vmbr18000"], marker=MARKER, fault=fault,
                         production_module_path="production")
    handler = Mock()
    handler.call_api.return_value = {"type": "bridge", "comments": MARKER + "\n"}
    monkeypatch.setattr(HELPER, "load_handler", Mock(return_value=Mock(return_value=handler)))
    HELPER.run_fixture(module, client)
    handler.execute.assert_called_once_with()
    assert isinstance(client._api, HELPER.FaultAPI)
    assert module.params["state"] == state
    if state == "applied":
        assert module.params["iface"] is None
        assert module.params["task_timeout"] == 1


def test_source_loader_reuses_the_existing_production_handler():
    source = FIXTURE_PATH.parents[5] / "plugins/modules/proxmox_node_network.py"
    assert HELPER.load_handler(source).__name__ == "ProxmoxNodeNetworkModule"
    with pytest.raises(ValueError, match="production network module"):
        HELPER.load_handler(FIXTURE_PATH)
