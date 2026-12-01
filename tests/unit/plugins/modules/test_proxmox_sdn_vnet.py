# Copyright: (c) 2026, Ansible Proxmox Collection contributors
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import absolute_import, division, print_function

__metaclass__ = type

from unittest.mock import Mock

import pytest
from proxmoxer.core import ResourceException

from ansible_collections.ansible.proxmox.plugins.modules import proxmox_sdn_vnet
from ansible_collections.ansible.proxmox.plugins.modules.proxmox_sdn_vnet import ProxmoxSdnVnetModule


def execute_vnet_module(module, client):
    """Instantiate and execute the module through one call in exception tests."""
    handler = ProxmoxSdnVnetModule(module, client)
    return handler.execute()


@pytest.mark.parametrize("check_mode", [False, True])
def test_create_only_sends_nondefault_options(sdn_vnet_environment, check_mode):
    module, client, api = sdn_vnet_environment(
        check_mode=check_mode, zone="office", tag="100", vlanaware=False, isolate_ports=True,
        lock_token="lock-1",
    )
    with pytest.raises(module.Exit) as result:
        execute_vnet_module(module, client)

    expected = {"vnet": "prodnet", "zone": "office", "tag": 100, "isolate-ports": 1}
    assert result.value.args[0]["changed"] is True
    assert result.value.args[0]["vnet"].items() >= expected.items()
    assert ("digest" in result.value.args[0]["vnet"]) is not check_mode
    assert result.value.args[0]["vnet"]["type"] == "vnet"
    assert api.writes == ([] if check_mode else [("POST", dict(expected, **{"lock-token": "lock-1"}))])
    assert api.reads == ([("LIST", None, {})] if check_mode else [
        ("LIST", None, {}), ("LIST", None, {}), ("GET", "prodnet", {}),
    ])
    assert all("lock-token" not in record for record in [result.value.args[0]["vnet"]])


@pytest.mark.parametrize("check_mode", [False, True])
def test_update_clears_alias_resets_defaults_and_preserves_omitted_tag(sdn_vnet_environment, check_mode):
    record = {
        "vnet": "prodnet", "type": "vnet", "zone": "office", "alias": "Old", "tag": 100,
        "vlanaware": 1, "isolate-ports": 1, "digest": "digest-1",
    }
    module, client, api = sdn_vnet_environment(
        check_mode=check_mode, records={"prodnet": record}, alias="", vlanaware=False,
    )
    with pytest.raises(module.Exit) as result:
        execute_vnet_module(module, client)

    assert result.value.args[0]["changed"] is True
    predicted = result.value.args[0]["vnet"]
    assert all(key not in predicted for key in ("alias", "vlanaware"))
    assert predicted["tag"] == 100
    assert predicted["isolate-ports"] == 1
    assert ("digest" in predicted) is not check_mode
    assert api.writes == ([] if check_mode else [("PUT", "prodnet", {
        "delete": "vlanaware,alias", "digest": "digest-1",
    })])


@pytest.mark.parametrize("check_mode", [False, True])
def test_numeric_api_values_and_absent_false_are_idempotent(sdn_vnet_environment, check_mode):
    record = {"vnet": "prodnet", "zone": "office", "tag": "100", "digest": "digest-1"}
    module, client, api = sdn_vnet_environment(
        check_mode=check_mode, records={"prodnet": record}, tag=100, vlanaware=False,
    )
    with pytest.raises(module.Exit) as result:
        execute_vnet_module(module, client)
    assert result.value.args[0] == {"changed": False, "vnet": record}
    assert api.writes == []


@pytest.mark.parametrize("exists", [False, True])
@pytest.mark.parametrize("check_mode", [False, True])
def test_delete_and_repeated_delete(sdn_vnet_environment, exists, check_mode):
    records = {"prodnet": {"vnet": "prodnet", "zone": "office"}} if exists else {}
    module, client, api = sdn_vnet_environment(
        state="absent", check_mode=check_mode, records=records, lock_token="lock-1",
    )
    with pytest.raises(module.Exit) as result:
        execute_vnet_module(module, client)
    assert result.value.args[0] == {"changed": exists, "vnet": None}
    assert api.writes == ([] if check_mode or not exists else [("DELETE", "prodnet", {"lock-token": "lock-1"})])


@pytest.mark.parametrize("params,message", [
    ({"vnet": "bad-id", "zone": "office"}, "vnet must be"),
    ({}, "zone is required"),
    ({"zone": "", "state": "present"}, "zone is required"),
    ({"zone": "office", "tag": 0}, "tag must be"),
    ({"zone": "office", "tag": True}, "tag must be"),
    ({"zone": "office", "tag": 16777216}, "tag must be"),
    ({"zone": "office", "tag": "abc"}, "tag must be"),
    ({"zone": "office", "tag": "²"}, "tag must be"),
    ({"zone": "office", "tag": ""}, "tag cannot be cleared on creation"),
    ({"zone": "office", "digest": "old"}, "digest can only"),
    ({"state": "absent", "digest": "old"}, "digest cannot"),
])
def test_invalid_input_fails_without_writing(sdn_vnet_environment, params, message):
    module, client, api = sdn_vnet_environment(**params)
    with pytest.raises(module.Fail, match=message):
        execute_vnet_module(module, client)
    assert api.writes == []


def test_stale_digest_rejected_even_when_other_values_match(sdn_vnet_environment):
    module, client, api = sdn_vnet_environment(
        records={"prodnet": {"vnet": "prodnet", "zone": "office", "digest": "new"}}, digest="old",
    )
    with pytest.raises(module.Fail, match="digest does not match"):
        execute_vnet_module(module, client)
    assert api.writes == []


@pytest.mark.parametrize("zone_type", ["vlan", "vxlan", "evpn"])
@pytest.mark.parametrize("check_mode", [False, True])
def test_creation_requires_tag_for_tagged_zone_types(sdn_vnet_environment, zone_type, check_mode):
    module, client, api = sdn_vnet_environment(zone="testzone", check_mode=check_mode)
    client.api.cluster.sdn.zones.records["testzone"] = {"zone": "testzone", "type": zone_type}
    with pytest.raises(module.Fail, match="tag is required when creating a VNet in {0} zone".format(zone_type)):
        execute_vnet_module(module, client)
    assert api.writes == []


@pytest.mark.parametrize("zone_type", ["simple", "qinq"])
def test_creation_allows_tagless_zone_types(sdn_vnet_environment, zone_type):
    module, client, api = sdn_vnet_environment(zone="testzone")
    client.api.cluster.sdn.zones.records["testzone"] = {"zone": "testzone", "type": zone_type}
    with pytest.raises(module.Exit) as result:
        execute_vnet_module(module, client)
    assert result.value.args[0]["changed"] is True
    assert api.writes == [("POST", {"vnet": "prodnet", "zone": "testzone"})]


@pytest.mark.parametrize("zone_type", ["vlan", "vxlan", "evpn"])
@pytest.mark.parametrize("check_mode", [False, True])
def test_cannot_clear_tag_in_tagged_zone(sdn_vnet_environment, zone_type, check_mode):
    module, client, api = sdn_vnet_environment(
        check_mode=check_mode, records={"prodnet": {"vnet": "prodnet", "zone": "office", "tag": 100}}, tag="",
    )
    client.api.cluster.sdn.zones.records["office"] = {"zone": "office", "type": zone_type}
    with pytest.raises(module.Fail, match="tag can only be cleared in a simple or QinQ zone"):
        execute_vnet_module(module, client)
    assert api.writes == []


@pytest.mark.parametrize("check_mode", [False, True])
def test_move_to_simple_zone_clears_tag_atomically(sdn_vnet_environment, check_mode):
    original = {"vnet": "prodnet", "zone": "evpn2", "tag": 100, "digest": "digest-1"}
    module, client, api = sdn_vnet_environment(
        check_mode=check_mode, records={"prodnet": original}, zone="simple1", tag="",
    )
    client.api.cluster.sdn.zones.records["simple1"] = {"zone": "simple1", "type": "simple"}
    handler = ProxmoxSdnVnetModule(module, client)

    with pytest.raises(module.Exit) as result:
        handler.execute()
    predicted = result.value.args[0]["vnet"]
    assert result.value.args[0]["changed"] is True
    assert predicted["zone"] == "simple1"
    assert "tag" not in predicted
    assert ("digest" in predicted) is not check_mode
    assert api.writes == ([] if check_mode else [("PUT", "prodnet", {
        "zone": "simple1", "delete": "tag", "digest": "digest-1",
    })])
    if not check_mode:
        with pytest.raises(module.Exit) as repeated:
            handler.execute()
        assert repeated.value.args[0]["changed"] is False
        assert len(api.writes) == 1


@pytest.mark.parametrize("check_mode", [False, True])
def test_move_and_clear_tag_does_not_bypass_subnet_constraint(sdn_vnet_environment, check_mode):
    original = {"vnet": "prodnet", "zone": "evpn2", "tag": 100}
    module, client, api = sdn_vnet_environment(
        check_mode=check_mode, records={"prodnet": original}, zone="simple1", tag="",
    )
    client.api.cluster.sdn.zones.records["simple1"] = {"zone": "simple1", "type": "simple"}
    api.subnets["prodnet"] = [{"subnet": "evpn2-192.0.2.0-24"}]
    with pytest.raises(module.Fail, match="while it has subnets"):
        execute_vnet_module(module, client)
    assert api.records["prodnet"] == original
    assert api.writes == []


@pytest.mark.parametrize("check_mode", [False, True])
@pytest.mark.parametrize("zone_type", ["vlan", "vxlan", "evpn"])
def test_moving_tagless_vnet_to_tagged_zone_requires_tag(sdn_vnet_environment, zone_type, check_mode):
    original = {"vnet": "prodnet", "zone": "simple1", "digest": "digest-1"}
    module, client, api = sdn_vnet_environment(
        check_mode=check_mode, records={"prodnet": original}, zone="tagged1",
    )
    client.api.cluster.sdn.zones.records["tagged1"] = {"zone": "tagged1", "type": zone_type}
    with pytest.raises(module.Fail, match="tag is required when moving VNet prodnet to {0} zone tagged1".format(zone_type)):
        execute_vnet_module(module, client)
    assert ("SUBNETS", "prodnet", {}) not in api.reads
    assert api.records["prodnet"] == original
    assert api.writes == []


@pytest.mark.parametrize("check_mode", [False, True])
def test_move_tagless_vnet_back_to_evpn_with_tag(sdn_vnet_environment, check_mode):
    original = {"vnet": "prodnet", "zone": "simple1", "digest": "digest-1"}
    module, client, api = sdn_vnet_environment(
        check_mode=check_mode, records={"prodnet": original}, zone="evpn2", tag=101,
    )
    client.api.cluster.sdn.zones.records["evpn2"] = {"zone": "evpn2", "type": "evpn"}
    handler = ProxmoxSdnVnetModule(module, client)
    with pytest.raises(module.Exit) as result:
        handler.execute()
    assert result.value.args[0]["changed"] is True
    assert result.value.args[0]["vnet"]["zone"] == "evpn2"
    assert result.value.args[0]["vnet"]["tag"] == 101
    assert api.writes == ([] if check_mode else [("PUT", "prodnet", {
        "zone": "evpn2", "tag": 101, "digest": "digest-1",
    })])
    if not check_mode:
        with pytest.raises(module.Exit) as repeated:
            handler.execute()
        assert repeated.value.args[0]["changed"] is False
        assert len(api.writes) == 1


def test_clear_tag_in_qinq_zone_is_idempotent(sdn_vnet_environment):
    module, client, api = sdn_vnet_environment(
        records={"prodnet": {"vnet": "prodnet", "zone": "qinq1", "tag": 101, "digest": "digest-1"}},
        tag="",
    )
    client.api.cluster.sdn.zones.records["qinq1"] = {"zone": "qinq1", "type": "qinq"}
    handler = ProxmoxSdnVnetModule(module, client)
    with pytest.raises(module.Exit) as result:
        handler.execute()
    assert result.value.args[0]["changed"] is True
    assert "tag" not in result.value.args[0]["vnet"]
    assert api.writes == [("PUT", "prodnet", {"delete": "tag", "digest": "digest-1"})]
    with pytest.raises(module.Exit) as repeated:
        handler.execute()
    assert repeated.value.args[0]["changed"] is False


def test_update_zone_and_boolean_writes_only_differences(sdn_vnet_environment):
    module, client, api = sdn_vnet_environment(
        records={"prodnet": {"vnet": "prodnet", "zone": "office", "digest": "digest-1"}},
        zone="newzone", tag=100, vlanaware=True, digest="digest-1",
    )
    client.api.cluster.sdn.zones.records["newzone"] = {"zone": "newzone", "type": "vlan"}
    with pytest.raises(module.Exit) as result:
        execute_vnet_module(module, client)
    assert result.value.args[0]["changed"] is True
    assert api.writes == [("PUT", "prodnet", {"zone": "newzone", "tag": 100, "vlanaware": 1, "digest": "digest-1"})]
    assert ("SUBNETS", "prodnet", {}) in api.reads


@pytest.mark.parametrize("check_mode", [False, True])
def test_zone_move_with_subnets_fails_before_mutation(sdn_vnet_environment, check_mode):
    record = {"vnet": "prodnet", "zone": "office", "tag": 100}
    module, client, api = sdn_vnet_environment(
        check_mode=check_mode, records={"prodnet": record}, zone="newzone",
    )
    client.api.cluster.sdn.zones.records["newzone"] = {"zone": "newzone", "type": "vlan"}
    api.subnets["prodnet"] = [{"subnet": "office-192.0.2.0-24", "vnet": "prodnet"}]

    with pytest.raises(module.Fail, match="Cannot move SDN VNet prodnet to zone newzone while it has subnets"):
        execute_vnet_module(module, client)
    assert api.records["prodnet"] == record
    assert ("SUBNETS", "prodnet", {}) in api.reads
    assert api.writes == []


def test_zone_move_rejects_missing_or_inaccessible_destination(sdn_vnet_environment):
    module, client, api = sdn_vnet_environment(
        records={"prodnet": {"vnet": "prodnet", "zone": "office", "tag": 100}}, zone="unknown",
    )
    with pytest.raises(module.Fail, match="Destination SDN zone unknown does not exist or is not accessible"):
        execute_vnet_module(module, client)
    assert ("SUBNETS", "prodnet", {}) not in api.reads
    assert api.writes == []


def test_zone_move_surfaces_subnet_api_failure(sdn_vnet_environment):
    module, client, api = sdn_vnet_environment(
        records={"prodnet": {"vnet": "prodnet", "zone": "office", "tag": 100}}, zone="newzone",
    )
    client.api.cluster.sdn.zones.records["newzone"] = {"zone": "newzone", "type": "vlan"}
    api.subnets_error = ResourceException(403, "Forbidden", "subnets not accessible")
    with pytest.raises(module.Fail) as failure:
        execute_vnet_module(module, client)
    assert failure.value.args[0]["status_code"] == 403
    assert api.writes == []


@pytest.mark.parametrize("check_mode", [False, True])
@pytest.mark.parametrize("exists", [False, True])
def test_tagged_vnet_is_rejected_in_simple_zone(sdn_vnet_environment, check_mode, exists):
    records = {"prodnet": {"vnet": "prodnet", "zone": "evpn2", "tag": 100}} if exists else {}
    module, client, api = sdn_vnet_environment(
        check_mode=check_mode, records=records, zone="simple1", tag=None if exists else 100,
    )
    client.api.cluster.sdn.zones.records["simple1"] = {"zone": "simple1", "type": "simple"}

    with pytest.raises(module.Fail, match="tag 100, which is not allowed in simple zone simple1"):
        execute_vnet_module(module, client)
    assert api.writes == []
    assert api.records == records


def test_update_passes_lock_token_without_exposing_it(sdn_vnet_environment):
    module, client, api = sdn_vnet_environment(
        records={"prodnet": {"vnet": "prodnet", "zone": "office", "digest": "digest-1"}},
        alias="Production", lock_token="lock-1",
    )
    with pytest.raises(module.Exit) as result:
        execute_vnet_module(module, client)
    assert api.writes == [("PUT", "prodnet", {"alias": "Production", "lock-token": "lock-1", "digest": "digest-1"})]
    assert "lock-token" not in result.value.args[0]["vnet"]


@pytest.mark.parametrize("check_mode", [False, True])
@pytest.mark.parametrize("exists", [False, True])
def test_evpn_rejects_vlanaware_before_writing(sdn_vnet_environment, exists, check_mode):
    records = {"prodnet": {"vnet": "prodnet", "zone": "evpn2"}} if exists else {}
    module, client, api = sdn_vnet_environment(
        check_mode=check_mode, records=records, zone="evpn2", vlanaware=True, tag=100,
    )
    client.api.cluster.sdn.zones.records["evpn2"] = {"zone": "evpn2", "type": "evpn"}
    with pytest.raises(module.Fail, match="vlanaware=true is not supported for VNets in EVPN zone evpn2"):
        execute_vnet_module(module, client)
    assert api.writes == []


def test_vlanaware_allowed_in_vxlan_zone(sdn_vnet_environment):
    module, client, api = sdn_vnet_environment(zone="vxlan1", vlanaware=True, tag=100)
    client.api.cluster.sdn.zones.records["vxlan1"] = {"zone": "vxlan1", "type": "vxlan"}
    with pytest.raises(module.Exit) as result:
        execute_vnet_module(module, client)
    assert result.value.args[0]["changed"] is True
    assert api.writes == [("POST", {"vnet": "prodnet", "zone": "vxlan1", "vlanaware": 1, "tag": 100})]


@pytest.mark.parametrize("check_mode", [False, True])
@pytest.mark.parametrize("zone,zone_type,other_zone,other_type", [
    ("evpn2", "evpn", "vxlan1", "vxlan"),
    ("vxlan1", "vxlan", "evpn2", "evpn"),
    ("evpn2", "evpn", "evpn2", "evpn"),
    ("vlan1", "vlan", "vlan1", "vlan"),
    ("qinq1", "qinq", "qinq1", "qinq"),
])
def test_create_rejects_visible_duplicate_tag_before_writing(
    sdn_vnet_environment, check_mode, zone, zone_type, other_zone, other_type,
):
    module, client, api = sdn_vnet_environment(
        check_mode=check_mode, zone=zone, tag=101,
        records={"existing": {"vnet": "existing", "zone": other_zone, "tag": "101"}},
    )
    client.api.cluster.sdn.zones.records = {
        zone: {"zone": zone, "type": zone_type},
        other_zone: {"zone": other_zone, "type": other_type},
    }
    with pytest.raises(module.Fail, match="Tag 101 is already used by VNet existing in zone {0}".format(other_zone)):
        execute_vnet_module(module, client)
    assert api.writes == []


@pytest.mark.parametrize("zone,zone_type,other_zone,other_type", [
    ("evpn2", "evpn", "vlan1", "vlan"),
    ("vlan1", "vlan", "vlan2", "vlan"),
    ("qinq1", "qinq", "qinq2", "qinq"),
])
def test_create_allows_reuse_outside_tag_uniqueness_scope(
    sdn_vnet_environment, zone, zone_type, other_zone, other_type,
):
    module, client, api = sdn_vnet_environment(
        zone=zone, tag=101, records={"existing": {"vnet": "existing", "zone": other_zone, "tag": 101}},
    )
    client.api.cluster.sdn.zones.records = {
        zone: {"zone": zone, "type": zone_type},
        other_zone: {"zone": other_zone, "type": other_type},
    }
    with pytest.raises(module.Exit) as result:
        execute_vnet_module(module, client)
    assert result.value.args[0]["changed"] is True
    assert api.writes == [("POST", {"vnet": "prodnet", "zone": zone, "tag": 101})]


@pytest.mark.parametrize("options", [{"tag": 101}, {"zone": "evpn2"}])
def test_update_rejects_conflict_on_tag_change_or_zone_move(sdn_vnet_environment, options):
    module, client, api = sdn_vnet_environment(
        records={
            "prodnet": {"vnet": "prodnet", "zone": "vxlan1", "tag": 100},
            "existing": {"vnet": "existing", "zone": "evpn2", "tag": 101},
        },
        **options,
    )
    client.api.cluster.sdn.zones.records = {
        "vxlan1": {"zone": "vxlan1", "type": "vxlan"},
        "evpn2": {"zone": "evpn2", "type": "evpn"},
    }
    if "zone" in options:
        api.records["prodnet"]["tag"] = 101
    with pytest.raises(module.Fail, match="Tag 101 is already used by VNet existing in zone evpn2"):
        execute_vnet_module(module, client)
    assert api.writes == []


def test_unchanged_tag_needs_no_extra_zone_lookup(sdn_vnet_environment):
    record = {"vnet": "prodnet", "zone": "vxlan1", "tag": "101"}
    module, client, api = sdn_vnet_environment(records={"prodnet": record}, tag=101)
    with pytest.raises(module.Exit) as result:
        execute_vnet_module(module, client)
    assert result.value.args[0] == {"changed": False, "vnet": record}
    assert client.api.cluster.sdn.zones.reads == []
    assert api.writes == []


@pytest.mark.parametrize("status,reason,error", [
    (403, "Forbidden", "permission denied"),
    (500, "Internal Server Error", "broken SDN configuration"),
])
def test_list_errors_are_not_treated_as_absent(sdn_vnet_environment, status, reason, error):
    module, client, api = sdn_vnet_environment(zone="office")
    api.get_error = ResourceException(status, reason, error)
    with pytest.raises(module.Fail) as failure:
        execute_vnet_module(module, client)
    assert failure.value.args[0]["status_code"] == status
    assert error in failure.value.args[0]["api_error"]
    assert api.writes == []


def test_main_declares_shared_arguments(monkeypatch, sdn_vnet_environment):
    module, _client, _api = sdn_vnet_environment()
    factory = Mock(return_value=module)
    monkeypatch.setattr(proxmox_sdn_vnet, "AnsibleModule", factory)
    execute = Mock()
    monkeypatch.setattr(ProxmoxSdnVnetModule, "execute", execute)
    proxmox_sdn_vnet.main()

    spec = factory.call_args.kwargs
    assert spec["supports_check_mode"] is True
    assert spec["argument_spec"]["vnet"]["required"] is True
    assert spec["argument_spec"]["tag"]["type"] == "raw"
    assert spec["argument_spec"]["lock_token"]["no_log"] is True
    assert "delete" not in spec["argument_spec"]
    execute.assert_called_once()
