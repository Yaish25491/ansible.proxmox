# Copyright (c) Ansible Project
# GNU General Public License v3.0+ (see LICENSES/GPL-3.0-or-later.txt or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import absolute_import, division, print_function

__metaclass__ = type

import copy
import importlib.util
from pathlib import Path
from unittest.mock import Mock

import pytest


FIXTURE_PATH = Path(__file__).resolve().parents[3] / "integration/targets/proxmox_node_network/library/proxmox_node_network_sdn_fixture.py"
SPEC = importlib.util.spec_from_file_location("proxmox_node_network_sdn_fixture", FIXTURE_PATH)
HELPER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(HELPER)


@pytest.fixture
def environment(pool_environment):
    module, client, _pool_api = pool_environment()
    module.params.update(node="pve01", zone="nz18000", vnet="nv18000", fabric="nf18000", marker="Ansible owned network 18000-28000",
                         operation="present", resource="zone", allow_reload=True, lock_token="owned-lease")
    api = Mock()
    records = {}
    collections = {
        "cluster/sdn/zones": ("zone", "nz18000"), "cluster/sdn/vnets": ("vnet", "nv18000"),
        "cluster/sdn/fabrics/fabric": ("id", "nf18000"), "cluster/sdn/fabrics/node/nf18000": ("node_id", "pve01"),
    }

    def get(path):
        if path == "nodes":
            return [{"node": "pve01"}]
        if path in records:
            return copy.deepcopy(records[path])
        key, identifier = collections[path]
        return [{key: identifier}] if path + "/" + identifier in records else []

    def post(path, **parameters):
        if path == "cluster/sdn/lock":
            return "owned-lease"
        key, identifier = collections[path]
        assert parameters[key] == identifier
        records[path + "/" + identifier] = {k: v for k, v in parameters.items() if k != "lock-token"}

    def delete(path, **parameters):
        if path != "cluster/sdn/lock":
            del records[path]

    api.get.side_effect, api.post.side_effect, api.delete.side_effect = get, post, delete
    client._api = api
    return module, client, api, records


def execute(module, client):
    subject = HELPER.SDNFixture(module, client)
    with pytest.raises(module.Exit) as result:
        subject.execute()
    return result.value.args[0]


@pytest.mark.parametrize("options", [{"allow_reload": False}, {"marker": "unowned"}, {"zone": "real"},
                                     {"vnet": "vmbr0"}, {"fabric": "nf１２３４５"}, {"lock_token": None}])
def test_sdn_fixture_requires_explicit_scope_ownership_and_lock(environment, options):
    module, client, api, _records = environment
    module.params.update(options)
    subject = HELPER.SDNFixture(module, client)
    with pytest.raises(module.Fail):
        subject.execute()
    api.post.assert_not_called()
    api.put.assert_not_called()
    api.delete.assert_not_called()


@pytest.mark.parametrize("nodes", [[], [{"node": "pve01"}, {"node": "other"}], [{"node": "other"}], [None], {}])
def test_cluster_wide_activation_is_refused_outside_single_node_fixture(environment, nodes):
    module, client, api, _records = environment
    api.get.side_effect = None
    api.get.return_value = nodes
    subject = HELPER.SDNFixture(module, client)
    with pytest.raises(module.Fail, match="cluster-wide"):
        subject.execute()
    api.post.assert_not_called()
    api.put.assert_not_called()


def test_acquire_requires_clean_native_sdn_lock_and_returns_its_token(environment):
    module, client, api, _records = environment
    module.params.update(operation="acquire", lock_token=None)
    assert execute(module, client)["lock_token"] == "owned-lease"
    api.post.assert_called_once_with("cluster/sdn/lock", **{"allow-pending": 0})
    module.params.update(operation="release", lock_token="owned-lease")
    assert execute(module, client)["changed"] is True
    api.delete.assert_called_once_with("cluster/sdn/lock", **{"lock-token": "owned-lease"})


@pytest.mark.parametrize("kind", ["zone", "vnet", "fabric", "fabric_node"])
def test_owned_resource_creation_and_verified_removal(environment, kind):
    module, client, api, records = environment
    if kind == "fabric_node":
        records["cluster/sdn/fabrics/fabric/nf18000"] = {"protocol": "openfabric", "ip_prefix": "198.18.47.0/24"}
    module.params["resource"] = kind
    created = execute(module, client)
    assert created["changed"] is True
    assert isinstance(created["fixture"], dict)
    assert api.post.call_args.kwargs["lock-token"] == "owned-lease"
    module.params["operation"] = "absent"
    assert execute(module, client)["fixture"] is None
    assert execute(module, client)["changed"] is False


def test_sdn_fixture_never_claims_existing_or_changed_resources(environment):
    module, client, api, records = environment
    records["cluster/sdn/zones/nz18000"] = {"type": "simple", "nodes": "other"}
    module.params["operation"] = "acquire"
    subject = HELPER.SDNFixture(module, client)
    with pytest.raises(module.Fail, match="already exists"):
        subject.execute()
    api.post.assert_not_called()
    module.params["operation"] = "absent"
    with pytest.raises(module.Fail, match="changed ownership"):
        subject.execute()
    api.delete.assert_not_called()


def test_activation_reuses_shared_task_waiting_and_retains_lock(environment, monkeypatch):
    module, client, api, _records = environment
    module.params["operation"] = "activate"
    api.put.return_value = "UPID:pve01:0:"
    wait = Mock()
    monkeypatch.setattr(HELPER.ProxmoxTask, "wait_for_task", wait)
    assert execute(module, client)["changed"] is True
    api.put.assert_called_once_with("cluster/sdn", **{"lock-token": "owned-lease", "release-lock": 0})
    wait.assert_called_once_with("UPID:pve01:0:", include_log_on_failure=True)


def test_check_mode_only_validates_scope_without_mutations(environment):
    module, client, api, _records = environment
    module.check_mode = True
    assert execute(module, client)["changed"] is False
    api.post.assert_not_called()
    api.put.assert_not_called()
    api.delete.assert_not_called()


@pytest.mark.parametrize("entries", [{}, [None], [{}], [{"zone": ""}]])
def test_malformed_sdn_discovery_cannot_masquerade_as_absence(environment, entries):
    module, client, api, _records = environment
    original = api.get.side_effect
    api.get.side_effect = lambda path: entries if path == "cluster/sdn/zones" else original(path)
    subject = HELPER.SDNFixture(module, client)
    with pytest.raises(module.Fail, match="invalid list"):
        subject.execute()
    api.post.assert_not_called()
