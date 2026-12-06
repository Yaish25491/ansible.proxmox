# Copyright: (c) 2026, Ansible Proxmox Collection contributors
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import absolute_import, division, print_function

__metaclass__ = type

import copy
import ipaddress
from unittest.mock import Mock
from urllib.parse import unquote

import pytest
from proxmoxer.core import ResourceException

from ansible.module_utils import basic
from ansible_collections.ansible.proxmox.plugins.module_utils.proxmox_node_network import ProxmoxNodeNetworkClient
from ansible_collections.ansible.proxmox.plugins.modules import proxmox_node_network as action
from ansible_collections.ansible.proxmox.plugins.modules import proxmox_node_network_info as info


@pytest.fixture
def environment(pool_environment):
    def make(check_mode=False, records=None, **options):
        module, client, _api = pool_environment(check_mode=check_mode)
        module.params = dict(node="pve01", iface="vmbr100", state="present", reset=[])
        module.params.update(options)
        api = Mock()
        api.records = copy.deepcopy(records if records is not None else [])
        api.changes = ""
        api.physical = {entry["iface"]: dict(entry, priority=None, method="manual", method6="manual")
                        for entry in api.records if entry.get("exists") and entry["type"] == "eth"}

        def get(path, **parameters):
            if path == "nodes":
                return [{"node": "pve01"}]
            result = copy.deepcopy(api.records)
            for entry in result:
                for suffix in ("", "6"):
                    address, mask = "address" + suffix, "netmask" + suffix
                    if entry.get(address) and entry.get(mask) is not None:
                        network = ipaddress.ip_interface("{0}/{1}".format(entry[address], entry[mask]))
                        entry["cidr" + suffix] = "{0}/{1}".format(network.ip, network.network.prefixlen)
            if path.endswith("/network") and not parameters.get("type"):
                result = [entry for entry in result if entry["type"] not in ("vnet", "fabric")]
            if parameters.get("type") and parameters["type"] != "include_sdn":
                result = [entry for entry in result if entry["type"] == parameters["type"]]
            if not path.endswith("/network"):
                selected = next((entry for entry in result if entry["iface"] == unquote(path.rsplit("/", 1)[1])), None)
                if selected is None:
                    raise ResourceException(400, "Parameter verification failed", "missing", errors={"iface": "interface does not exist"})
                return selected
            return [entry for entry in result if entry["iface"] != "lo"]

        def write(path, **parameters):
            if "type" not in parameters:
                raise ResourceException(400, "Parameter verification failed", "interface type required")
            # PVE JSONSchema ipv4mask accepts dotted masks, not numeric prefixes.
            if "netmask" in parameters and "." not in str(parameters["netmask"]):
                raise ResourceException(400, "Parameter verification failed", "invalid IPv4 mask")
            name = parameters.pop("iface", None) or unquote(path.rsplit("/", 1)[1])
            current = next((entry for entry in api.records if entry["iface"] == name), None)
            if current is None:
                current = {"iface": name}
                api.records.append(current)
            for key in parameters.pop("delete", "").split(","):
                current.pop(key, None)
            current.update(parameters)
            # The native writer emits CIDR and the next read exposes its prefix.
            if current.get("address") and current.get("netmask") is not None:
                current["netmask"] = str(ipaddress.ip_interface("{0}/{1}".format(current["address"], current["netmask"])).network.prefixlen)
            # Native writer falls back to its computed CIDR alias if only address/mask were deleted.
            for suffix in ("", "6"):
                value = current.pop("cidr" + suffix, None)
                if "address" + suffix not in current and value:
                    ip, prefix = value.split("/")
                    current["address" + suffix], current["netmask" + suffix] = ip, int(prefix)
            # Native API derives methods from the submitted addresses, not the old record.
            current["method"] = "static" if parameters.get("address") else "manual"
            current["method6"] = "static" if parameters.get("address6") else "manual"
            current["priority"] = 2
            if current.get("comments"):
                current["comments"] = current["comments"].rstrip() + "\n"
            if current["type"] == "bridge":
                current.setdefault("bridge_stp", "off")
                # Native writer enables VLAN awareness whenever the field is defined, even if the value is zero.
                if "bridge_vlan_aware" in current:
                    current["bridge_vlan_aware"] = 1
                    current.setdefault("bridge_vids", "2-4094")
                else:
                    current.pop("bridge_vids", None)
            if current["type"] in ("bond", "OVSBond"):
                current.setdefault("bond_mode", "active-backup" if current["type"] == "OVSBond" else "balance-rr")
            if current["type"] in ("OVSIntPort", "OVSBond"):
                parent = next(entry for entry in api.records if entry["iface"] == current["ovs_bridge"])
                parent["ovs_ports"] = " ".join(sorted(set(parent.get("ovs_ports", "").split() + [name])))
            if current["type"] == "OVSBridge":
                for entry in api.records:
                    if entry["iface"] in current.get("ovs_ports", "").split() and entry["type"] == "eth":
                        entry.update(type="OVSPort", ovs_bridge=name)
            return None

        def delete(path):
            name = unquote(path.rsplit("/", 1)[1])
            for entry in api.records:
                if entry.get("type") == "OVSBridge":
                    entry["ovs_ports"] = " ".join(port for port in entry.get("ovs_ports", "").split() if port != name)
            api.records = [entry for entry in api.records if entry["iface"] != name]
            if name in api.physical:
                api.records.append(copy.deepcopy(api.physical[name]))

        client.get_response = Mock(side_effect=lambda path, **kw: {"data": api.get(path, **kw), "changes": api.changes})
        api.get.side_effect = get
        api.post.side_effect = write
        api.put.side_effect = write
        api.delete.side_effect = delete
        client._api = api
        return module, client, api
    return make


def execute(module, client, handler=action.ProxmoxNodeNetworkModule):
    subject = handler(module, client)
    with pytest.raises(module.Exit) as result:
        subject.execute()
    return result.value.args[0]


def test_network_modules_use_a_scoped_client_by_default(pool_environment):
    module, _client, _api = pool_environment()
    assert isinstance(action.ProxmoxNodeNetworkModule(module).client, ProxmoxNodeNetworkClient)
    assert isinstance(info.ProxmoxNodeNetworkInfoModule(module).client, ProxmoxNodeNetworkClient)


def bridge(**options):
    return dict(iface="vmbr100", type="bridge", priority=2, method="static", method6="static",
                address="192.0.2.1", netmask="255.255.255.0", address6="fd53:7c9e:47::1", netmask6=64,
                cidr="192.0.2.1/24", cidr6="fd53:7c9e:47::1/64", comments="owned\n", bridge_ports="eno2 eno1", bridge_stp="on", bridge_vlan_aware=1, **options)


@pytest.mark.parametrize("check_mode", [False, True])
@pytest.mark.parametrize("kind,options", [
    ("bridge", {"bridge_ports": [], "bridge_vlan_aware": True}),
    ("bond", {"slaves": [], "bond_mode": "active-backup"}),
    ("vlan", {"vlan_raw_device": "eno1", "vlan_id": 42}),
])
def test_create_and_repeat_preserves_native_noop(environment, check_mode, kind, options):
    module, client, api = environment(check_mode=check_mode, records=[{"iface": "eno1", "type": "eth", "exists": 1}],
                                      iface="vlan42" if kind == "vlan" else ("bond100" if kind == "bond" else "vmbr100"), type=kind,
                                      autostart=False, **options)
    result = execute(module, client)
    assert result["changed"] is True
    assert result["interface"]["type"] == kind
    api.put.assert_not_called()
    api.delete.assert_not_called()
    if check_mode:
        api.post.assert_not_called()
        assert len(api.records) == 1
    else:
        assert execute(module, client)["changed"] is False
        api.post.assert_called_once()
        assert api.get.call_count == 6
        assert client.validate_pve_permissions.call_count == 6


@pytest.mark.parametrize("check_mode", [False, True])
@pytest.mark.parametrize("options", [{}, {"cidr": "192.0.2.1/24", "cidr6": "fd53:7c9e:47::1/64"},
                                     {"bridge_ports": ["eno1", "eno2"]}, {"comments": "owned"}, {"autostart": False}])
def test_equivalent_and_omitted_values_never_write(environment, check_mode, options):
    module, client, api = environment(check_mode=check_mode, records=[bridge(), {"iface": "eno1", "type": "eth"}, {"iface": "eno2", "type": "eth"}], **options)
    assert execute(module, client)["changed"] is False
    api.post.assert_not_called()
    api.put.assert_not_called()
    api.delete.assert_not_called()


@pytest.mark.parametrize("check_mode", [False, True])
@pytest.mark.parametrize("options", [{"comments": "new"}, {"mtu": 1500}, {"bridge_ports": []}, {"bridge_vlan_aware": False}])
def test_partial_update_carries_both_ip_families_and_preserves_stp(environment, check_mode, options):
    module, client, api = environment(check_mode=check_mode, records=[bridge(), {"iface": "eno1", "type": "eth"}, {"iface": "eno2", "type": "eth"}], **options)
    original = copy.deepcopy(api.records)
    result = execute(module, client)
    assert result["changed"] is True
    assert result["interface"]["address"] == "192.0.2.1"
    assert result["interface"]["address6"] == "fd53:7c9e:47::1"
    assert result["interface"]["bridge_stp"] == "on"
    if check_mode:
        api.put.assert_not_called()
        assert api.records == original
    else:
        assert api.put.call_args.kwargs["address"] == "192.0.2.1"
        assert api.put.call_args.kwargs["netmask"] == "255.255.255.0"
        assert api.put.call_args.kwargs["address6"] == "fd53:7c9e:47::1"
        assert api.put.call_args.kwargs["netmask6"] == 64
        assert result["interface"]["method"] == "static"
        assert result["interface"]["method6"] == "static"
        assert execute(module, client)["changed"] is False


@pytest.mark.parametrize("check_mode", [False, True])
@pytest.mark.parametrize("options,missing", [
    ({"cidr": ""}, ["address", "netmask"]),
    ({"address6": ""}, ["address6", "netmask6"]),
    ({"reset": ["address", "address6", "comments"]}, ["address", "netmask", "address6", "netmask6", "comments"]),
])
def test_explicit_address_clears_and_resets_preserve_other_settings(environment, check_mode, options, missing):
    module, client, api = environment(check_mode=check_mode, records=[bridge(), {"iface": "eno1", "type": "eth"}, {"iface": "eno2", "type": "eth"}], **options)
    result = execute(module, client)
    assert result["changed"] is True
    assert all(key not in result["interface"] for key in missing)
    assert result["interface"]["bridge_stp"] == "on"
    if not check_mode:
        assert execute(module, client)["changed"] is False


@pytest.mark.parametrize("check_mode", [False, True])
@pytest.mark.parametrize("kind", ["bridge", "bond", "vlan", "eth"])
def test_delete_and_absent_noop_match_configuration_not_hardware(environment, check_mode, kind):
    record = {"iface": "eno1" if kind == "eth" else "vmbr100", "type": kind, "priority": 2}
    if kind == "eth":
        record["exists"] = 1
    module, client, api = environment(check_mode=check_mode, records=[record], iface=record["iface"], state="absent")
    assert execute(module, client) == {"changed": True, "interface": None}
    if check_mode:
        api.delete.assert_not_called()
    else:
        assert execute(module, client) == {"changed": False, "interface": None}
        api.delete.assert_called_once()
        if kind == "eth":
            assert api.records[0]["exists"] == 1


@pytest.mark.parametrize("options,message", [
    ({"iface": "../bad"}, "valid non-loopback"), ({"iface": "lo"}, "valid non-loopback"), ({"iface": "a"}, "valid non-loopback"),
    ({"iface": "vmbr" + "1" * 17}, "valid non-loopback"), ({"node": "a/b"}, "node must"),
    ({"bridge_ports": ["eno1", "eno1"]}, "distinct"), ({"bridge_ports": ["vmbr100"]}, "distinct"),
    ({"mtu": 1279}, "mtu must"), ({"vlan_id": 4095}, "vlan_id must"), ({"netmask6": 129}, "netmask6 must"),
    ({"reset": ["address"], "cidr": "192.0.2.1/24"}, "reset cannot"), ({"comments": "${bad}"}, "template directives"),
    ({"gateway": "1.2.3.4\npre-up bad"}, "line breaks"), ({"cidr": "bad"}, "does not appear"),
    ({"gateway6": "192.0.2.1"}, "IPv6"), ({"address": "192.0.2.2"}, "required together"),
    ({"type": "bridge", "slaves": []}, "bond settings"), ({"type": "eth"}, "native Ethernet name"),
    ({"type": "vlan", "iface": "eno1.42", "vlan_id": 43, "vlan_raw_device": "eno1"}, "must agree"),
    ({"type": "vlan", "iface": "vlan42", "vlan_id": 43, "vlan_raw_device": "eno1"}, "must agree"),
    ({"type": "vlan", "iface": "vlan42"}, "existing parent"),
])
@pytest.mark.parametrize("check_mode", [False, True])
def test_invalid_requests_never_mutate(environment, options, message, check_mode):
    module, client, api = environment(check_mode=check_mode, **dict({"type": "bridge"}, **options))
    handler = action.ProxmoxNodeNetworkModule(module, client)
    with pytest.raises(module.Fail, match=message):
        handler.execute()
    api.post.assert_not_called()
    api.put.assert_not_called()
    api.delete.assert_not_called()


@pytest.mark.parametrize("method", ["dhcp", "auto", "loopback"])
@pytest.mark.parametrize("check_mode", [False, True])
def test_unsupported_address_methods_fail_before_partial_updates(environment, method, check_mode):
    record = bridge()
    record["method6"] = method
    module, client, api = environment(check_mode=check_mode,
                                      records=[record, {"iface": "eno1", "type": "eth"}, {"iface": "eno2", "type": "eth"}], comments="new")
    handler = action.ProxmoxNodeNetworkModule(module, client)
    with pytest.raises(module.Fail, match="Cannot safely update"):
        handler.execute()
    api.put.assert_not_called()


@pytest.mark.parametrize("reference", [{"iface": "vmbr200", "type": "bridge", "bridge_ports": "vmbr100"},
                                       {"iface": "bond200", "type": "bond", "slaves": "vmbr100"},
                                       {"iface": "vmbr100.42", "type": "vlan"}])
@pytest.mark.parametrize("check_mode", [False, True])
def test_dependent_interfaces_prevent_deletion(environment, reference, check_mode):
    module, client, api = environment(check_mode=check_mode, records=[bridge(), reference], state="absent")
    handler = action.ProxmoxNodeNetworkModule(module, client)
    with pytest.raises(module.Fail, match="referenced by"):
        handler.execute()
    api.delete.assert_not_called()


@pytest.mark.parametrize("handler", [action.ProxmoxNodeNetworkModule, info.ProxmoxNodeNetworkInfoModule])
@pytest.mark.parametrize("stage", ["nodes", "network"])
@pytest.mark.parametrize("bad", [None, {}, [None], [{}], [{"iface": [], "type": "eth"}]])
def test_malformed_discovery_is_not_absence(environment, handler, stage, bad):
    module, client, api = environment()
    original = api.get.side_effect
    api.get.side_effect = lambda path, **kw: bad if path.endswith(stage) else original(path, **kw)
    subject = handler(module, client)
    with pytest.raises(module.Fail, match="invalid"):
        subject.execute()
    api.post.assert_not_called()
    api.put.assert_not_called()
    api.delete.assert_not_called()


@pytest.mark.parametrize("handler", [action.ProxmoxNodeNetworkModule, info.ProxmoxNodeNetworkInfoModule])
@pytest.mark.parametrize("status", [400, 401, 403, 404, 500])
@pytest.mark.parametrize("stage", ["nodes", "network"])
@pytest.mark.parametrize("check_mode", [False, True])
def test_endpoint_failures_remain_structured(environment, handler, status, stage, check_mode):
    module, client, api = environment(check_mode=check_mode)
    original = api.get.side_effect

    def get(path, **kw):
        if path.endswith(stage):
            raise ResourceException(status, "failed", "native detail")
        return original(path, **kw)

    api.get.side_effect = get
    subject = handler(module, client)
    with pytest.raises(module.Fail) as failure:
        subject.execute()
    assert failure.value.args[0]["status_code"] == status
    assert "native detail" in failure.value.args[0]["api_error"]
    api.post.assert_not_called()


@pytest.mark.parametrize("stage", ["write", "readback", "permission", "disappeared"])
def test_post_write_errors_retain_completed_change(environment, stage):
    module, client, api = environment(type="bridge", bridge_ports=[])
    if stage == "write":
        api.post.side_effect = RuntimeError("write failed")
    elif stage == "readback":
        api.get.side_effect = [[{"node": "pve01"}], [], RuntimeError("read failed")]
    elif stage == "disappeared":
        api.get.side_effect = [[{"node": "pve01"}], [], [{"node": "pve01"}], []]
    else:
        client.validate_pve_permissions.side_effect = lambda *_, **_kw: client.fail_request("permission revoked") if client._changed else None
    subject = action.ProxmoxNodeNetworkModule(module, client)
    with pytest.raises(module.Fail) as failure:
        subject.execute()
    assert failure.value.args[0].get("changed", False) is (stage != "write")


@pytest.mark.parametrize("check_mode", [False, True])
@pytest.mark.parametrize("options", [{"iface": None}, {"iface": "vmbr100"}, {"iface": "missing"}, {"iface": None, "type": "eth"}])
def test_info_reads_filter_and_preserve_native_fields(environment, check_mode, options):
    records = [bridge(), {"iface": "eno1", "type": "eth", "exists": 1, "extra": "native"}]
    module, client, api = environment(check_mode=check_mode, records=records, **options)
    result = execute(module, client, info.ProxmoxNodeNetworkInfoModule)
    expected = [entry for entry in records if (options.get("iface") is None or entry["iface"] == options["iface"])
                and (options.get("type") is None or entry["type"] == options["type"])]
    assert result == {"changed": False, "interfaces": expected, "changes": ""}
    api.get.assert_any_call("nodes/pve01/network", **({"type": options["type"]} if options.get("type") else {}))
    api.post.assert_not_called()
    api.put.assert_not_called()
    api.delete.assert_not_called()


@pytest.mark.parametrize("module", [action, info])
@pytest.mark.parametrize("options,message", [
    ({"node": None}, "missing required"), ({"type": "wrong"}, "must be one of"),
    ({"stp": True}, "Unsupported parameters"), ({"apply": True}, "Unsupported parameters"),
    ({"api_token_id": "user@pve!token"}, "required together"),
])
def test_real_argument_validation(monkeypatch, module, options, message):
    args = dict(api_host="pve.example.com", node="pve01", iface="vmbr100")
    args.update(options)
    if args["node"] is None:
        args.pop("node")
    monkeypatch.setattr(basic, "_load_params", lambda: args)
    fail = Mock(side_effect=RuntimeError("invalid arguments"))
    monkeypatch.setattr(basic.AnsibleModule, "fail_json", fail)
    with pytest.raises(RuntimeError, match="invalid arguments"):
        module.main()
    assert message in fail.call_args.kwargs["msg"]


@pytest.mark.parametrize("module,handler", [(action, "ProxmoxNodeNetworkModule"), (info, "ProxmoxNodeNetworkInfoModule")])
def test_main_reuses_shared_validation_and_handlers(monkeypatch, environment, module, handler):
    fake, _client, _api = environment()
    factory = Mock(return_value=fake)
    run = Mock()
    monkeypatch.setattr(module, "AnsibleModule", factory)
    monkeypatch.setattr(getattr(module, handler), "execute", run)
    module.main()
    assert factory.call_args.kwargs["supports_check_mode"] is True
    assert ["api_token_id", "api_token_secret"] in factory.call_args.kwargs["required_together"]
    run.assert_called_once()


@pytest.mark.parametrize("check_mode", [False, True])
@pytest.mark.parametrize("configured", [False, True])
def test_ethernet_configuration_is_updated_without_creating_hardware(environment, check_mode, configured):
    record = {"iface": "eno1", "type": "eth", "exists": 1, "method": "manual", "method6": "manual"}
    if configured:
        record["priority"] = 2
    module, client, api = environment(check_mode=check_mode, records=[record], iface="eno1", type="eth", cidr="192.0.2.5/24")
    result = execute(module, client)
    assert result["changed"] is True
    assert result["interface"]["address"] == "192.0.2.5"
    api.post.assert_not_called()
    if check_mode:
        api.put.assert_not_called()
    else:
        assert result["interface"]["exists"] == 1
        assert execute(module, client)["changed"] is False


@pytest.mark.parametrize("check_mode", [False, True])
@pytest.mark.parametrize("iface", ["eth10000", "eno10000", "ib10000", "nic10000", "if10000"])
def test_ethernet_stanza_creation_does_not_require_a_kernel_device(environment, check_mode, iface):
    module, client, api = environment(check_mode=check_mode, iface=iface, type="eth", autostart=False)
    result = execute(module, client)
    assert result["changed"] is True
    assert result["interface"]["type"] == "eth"
    assert not result["interface"].get("exists")
    if check_mode:
        api.post.assert_not_called()
    else:
        api.post.assert_called_once()
        assert execute(module, client)["changed"] is False


@pytest.mark.parametrize("options,message", [
    ({"comments": "0"}, "cannot be persisted"),
    ({"type": "bond", "iface": "custombond"}, "bond followed by digits"),
    ({"cidr6": "fe80::1%eno1/64"}, "unscoped"),
    ({"type": "vlan", "iface": "vlan100", "vlan_raw_device": "missing"}, "existing parent"),
])
@pytest.mark.parametrize("check_mode", [False, True])
def test_unpersistable_values_fail_before_writes(environment, options, message, check_mode):
    module, client, api = environment(check_mode=check_mode, **dict({"type": "bridge"}, **options))
    subject = action.ProxmoxNodeNetworkModule(module, client)
    with pytest.raises(module.Fail, match=message):
        subject.execute()
    api.post.assert_not_called()
    api.put.assert_not_called()


@pytest.mark.parametrize("check_mode", [False, True])
def test_bond_primary_maps_to_native_and_slave_order_is_not_a_change(environment, check_mode):
    records = [{"iface": "bond100", "type": "bond", "priority": 2, "method": "manual", "method6": "manual",
                "slaves": "eno2 eno1", "bond_mode": "active-backup", "bond-primary": "eno1"},
               {"iface": "eno1", "type": "eth"}, {"iface": "eno2", "type": "eth"}]
    module, client, api = environment(check_mode=check_mode, records=records, iface="bond100", slaves=["eno1", "eno2"], bond_primary="eno1")
    assert execute(module, client)["changed"] is False
    module.params["bond_primary"] = "eno2"
    assert execute(module, client)["changed"] is True
    if check_mode:
        api.put.assert_not_called()
    else:
        assert api.put.call_args.kwargs == {"bond-primary": "eno2", "type": "bond"}


@pytest.mark.parametrize("check_mode", [False, True])
@pytest.mark.parametrize("options", [{"iface": "eno1.42", "vlan_raw_device": "eno1", "vlan_id": 42},
                                     {"iface": "customvlan", "vlan_raw_device": "eno1", "vlan_id": 42}])
def test_dotted_and_custom_vlan_configuration_uses_exact_native_mapping(environment, check_mode, options):
    module, client, api = environment(check_mode=check_mode, records=[{"iface": "eno1", "type": "eth"}], type="vlan", **options)
    assert execute(module, client)["changed"] is True
    if check_mode:
        api.post.assert_not_called()
    else:
        assert api.post.call_args.kwargs["vlan-raw-device"] == "eno1"
        assert api.post.call_args.kwargs["vlan-id"] == 42


@pytest.mark.parametrize("stage", ["put", "delete"])
@pytest.mark.parametrize("after_write", [False, True])
def test_update_and_delete_failures_keep_only_completed_changes(environment, stage, after_write):
    module, client, api = environment(records=[bridge(), {"iface": "eno1", "type": "eth"}, {"iface": "eno2", "type": "eth"}],
                                      state="absent" if stage == "delete" else "present", comments="new")
    if after_write:
        original = api.get.side_effect

        def get(path, **parameters):
            if client._changed:
                raise RuntimeError("readback failed")
            return original(path, **parameters)

        api.get.side_effect = get
    else:
        getattr(api, stage).side_effect = RuntimeError("write failed")
    subject = action.ProxmoxNodeNetworkModule(module, client)
    with pytest.raises(module.Fail) as failure:
        subject.execute()
    assert failure.value.args[0].get("changed", False) is after_write


@pytest.mark.parametrize("handler", [action.ProxmoxNodeNetworkModule, info.ProxmoxNodeNetworkInfoModule])
@pytest.mark.parametrize("check_mode", [False, True])
def test_permission_rejection_precedes_discovery(environment, handler, check_mode):
    module, client, api = environment(check_mode=check_mode)
    client.validate_pve_permissions.side_effect = lambda *_: client.fail_request("Permission denied")
    subject = handler(module, client)
    with pytest.raises(module.Fail, match="Permission denied"):
        subject.execute()
    api.get.assert_not_called()


def test_info_does_not_cache_observations_across_calls(environment):
    module, client, api = environment(records=[bridge()])
    assert execute(module, client, info.ProxmoxNodeNetworkInfoModule)["interfaces"][0]["comments"] == "owned\n"
    api.records = []
    assert execute(module, client, info.ProxmoxNodeNetworkInfoModule)["interfaces"] == []
    assert api.get.call_count == 6


@pytest.mark.parametrize("check_mode", [False, True])
def test_disabling_vlan_awareness_deletes_native_flag_instead_of_sending_zero(environment, check_mode):
    record = bridge(bridge_vids="100-200")
    module, client, api = environment(check_mode=check_mode, records=[record, {"iface": "eno1", "type": "eth"}, {"iface": "eno2", "type": "eth"}],
                                      bridge_vlan_aware=False)
    result = execute(module, client)
    assert result["changed"] is True
    assert "bridge_vlan_aware" not in result["interface"]
    assert "bridge_vids" not in result["interface"]
    if check_mode:
        api.put.assert_not_called()
    else:
        assert "bridge_vlan_aware" not in api.put.call_args.kwargs
        assert "bridge_vlan_aware" in api.put.call_args.kwargs["delete"].split(",")
        assert execute(module, client)["changed"] is False


@pytest.mark.parametrize("check_mode", [False, True])
def test_native_allowed_vlan_default_reset_is_idempotent(environment, check_mode):
    record = bridge(bridge_vids="2-4094")
    module, client, api = environment(check_mode=check_mode, records=[record, {"iface": "eno1", "type": "eth"}, {"iface": "eno2", "type": "eth"}],
                                      reset=["bridge_vids"])
    assert execute(module, client)["changed"] is False
    api.put.assert_not_called()


@pytest.mark.parametrize("value", ["0", "4095", "200-100", "bad", "2,0"])
def test_invalid_allowed_vlan_ranges_are_rejected(environment, value):
    module, client, api = environment(type="bridge", bridge_vlan_aware=True, bridge_vids=value)
    subject = action.ProxmoxNodeNetworkModule(module, client)
    with pytest.raises(module.Fail, match="VLAN IDs or ranges"):
        subject.execute()
    api.post.assert_not_called()


def test_clearing_address_uses_cidr_alias_to_prevent_native_writer_restoration(environment):
    module, client, api = environment(records=[bridge(), {"iface": "eno1", "type": "eth"}, {"iface": "eno2", "type": "eth"}], cidr6="")
    result = execute(module, client)
    assert "address6" not in result["interface"]
    assert "cidr6" in api.put.call_args.kwargs["delete"].split(",")
    assert "cidr6" not in result["interface"]


@pytest.mark.parametrize("check_mode", [False, True])
def test_ports_cannot_be_taken_from_another_master(environment, check_mode):
    records = [{"iface": "eno1", "type": "eth"}, {"iface": "vmbr200", "type": "bridge", "bridge_ports": "eno1"}]
    module, client, api = environment(check_mode=check_mode, records=records, type="bridge", bridge_ports=["eno1"])
    subject = action.ProxmoxNodeNetworkModule(module, client)
    with pytest.raises(module.Fail, match="already assigned"):
        subject.execute()
    api.post.assert_not_called()


@pytest.mark.parametrize("check_mode", [False, True])
def test_global_sdn_visibility_is_required_before_discovery(environment, check_mode):
    module, client, api = environment(check_mode=check_mode, type="bridge")

    def validate(_api, path, **parameters):
        if path == "/sdn":
            assert parameters == {"role": "PVEAuditor"}
            client.fail_request("Global SDN visibility denied")

    client.validate_pve_permissions.side_effect = validate
    subject = action.ProxmoxNodeNetworkModule(module, client)
    with pytest.raises(module.Fail, match="Global SDN visibility denied"):
        subject.execute()
    api.get.assert_not_called()
    api.post.assert_not_called()
    api.put.assert_not_called()
    api.delete.assert_not_called()


@pytest.mark.parametrize("options,expected", [
    ({"cidr": "192.0.2.9/25"}, {"cidr": "192.0.2.9/25", "method": "static", "cidr6": "fd53:7c9e:47::1/64", "method6": "static"}),
    ({"cidr6": ""}, {"cidr": "192.0.2.1/24", "method": "static", "method6": "manual"}),
    ({"reset": ["address", "address6"]}, {"method": "manual", "method6": "manual"}),
])
def test_check_mode_predicts_consistent_computed_addresses_and_methods(environment, options, expected):
    records = [bridge(), {"iface": "eno1", "type": "eth"}, {"iface": "eno2", "type": "eth"}]
    module, client, api = environment(check_mode=True, records=records, **options)
    predicted = execute(module, client)["interface"]
    for key, value in expected.items():
        assert predicted[key] == value
    for suffix in ("", "6"):
        if predicted["method" + suffix] == "manual":
            assert "cidr" + suffix not in predicted
    assert api.records == records
    api.post.assert_not_called()
    api.put.assert_not_called()
    api.delete.assert_not_called()


@pytest.mark.parametrize("check_mode", [False, True])
@pytest.mark.parametrize("value", ["4 2-3", "2,3,4", "2-4 3", "002-004"])
def test_equivalent_allowed_vlan_sets_do_not_write(environment, check_mode, value):
    record = bridge(bridge_vids="2-4")
    records = [record, {"iface": "eno1", "type": "eth"}, {"iface": "eno2", "type": "eth"}]
    module, client, api = environment(check_mode=check_mode, records=records, bridge_vids=value)
    assert execute(module, client)["changed"] is False
    api.put.assert_not_called()


@pytest.mark.parametrize("check_mode", [False, True])
@pytest.mark.parametrize("records,options", [
    ([{"iface": "vmbr100", "type": "bridge", "priority": 2},
      {"iface": "vmbr100.42", "type": "vlan", "vlan-raw-device": "vmbr100", "vlan-id": 42}],
     {"bridge_ports": ["vmbr100.42"]}),
    ([{"iface": "vlan100", "type": "vlan", "vlan-raw-device": "eno1", "vlan-id": 100, "priority": 2},
      {"iface": "vlan200", "type": "vlan", "vlan-raw-device": "vlan100", "vlan-id": 200},
      {"iface": "eno1", "type": "eth"}],
     {"iface": "vlan100", "vlan_raw_device": "vlan200"}),
])
def test_transitive_interface_dependency_cycles_fail_before_writes(environment, check_mode, records, options):
    module, client, api = environment(check_mode=check_mode, records=records, **options)
    subject = action.ProxmoxNodeNetworkModule(module, client)
    with pytest.raises(module.Fail, match="dependency cycle"):
        subject.execute()
    api.post.assert_not_called()
    api.put.assert_not_called()
    api.delete.assert_not_called()


@pytest.mark.parametrize("check_mode", [False, True])
@pytest.mark.parametrize("invalid", [{"autostart": None}, {"bridge_vlan_aware": []}, {"vlan-id": {"bad": 1}}])
def test_invalid_consumed_server_fields_are_structured_failures(environment, check_mode, invalid):
    record = bridge()
    record.update(invalid)
    module, client, api = environment(check_mode=check_mode, records=[record], bridge_ports=[], comments="new")
    subject = action.ProxmoxNodeNetworkModule(module, client)
    with pytest.raises(module.Fail, match="invalid"):
        subject.execute()
    api.put.assert_not_called()


@pytest.mark.parametrize("handler", [action.ProxmoxNodeNetworkModule, info.ProxmoxNodeNetworkInfoModule])
@pytest.mark.parametrize("bad", [[{"iface": "", "type": "eth"}], [{"iface": "eno1", "type": ""}]])
def test_empty_server_identifiers_cannot_masquerade_as_missing_resources(environment, handler, bad):
    module, client, api = environment(records=bad, type="bridge" if handler is action.ProxmoxNodeNetworkModule else None)
    subject = handler(module, client)
    with pytest.raises(module.Fail, match="invalid"):
        subject.execute()
    api.post.assert_not_called()


@pytest.mark.parametrize("options", [{"cidr": "192.0.2.9/25"}, {"cidr6": ""}, {"reset": ["address", "address6"]}])
def test_predicted_address_metadata_agrees_with_fresh_native_style_readback(environment, options):
    records = [bridge(), {"iface": "eno1", "type": "eth"}, {"iface": "eno2", "type": "eth"}]
    module, client, api = environment(check_mode=True, records=records, **options)
    predicted = execute(module, client)["interface"]
    module.check_mode = False
    actual = execute(module, client)["interface"]
    for key in ("cidr", "cidr6", "method", "method6"):
        assert predicted.get(key) == actual.get(key)
    api.put.assert_called_once()


@pytest.mark.parametrize("handler", [action.ProxmoxNodeNetworkModule, info.ProxmoxNodeNetworkInfoModule])
@pytest.mark.parametrize("iface", ["en\u00e91", "eno\u0661", "eno1.\u0664\u0662"])
def test_interface_shorthand_keeps_native_ascii_validation(environment, handler, iface):
    module, client, api = environment(iface=iface)
    subject = handler(module, client)
    with pytest.raises(module.Fail, match="iface must"):
        subject.execute()
    api.get.assert_not_called()


@pytest.mark.parametrize("check_mode", [False, True])
def test_vlan_range_shorthand_does_not_accept_unicode_digits(environment, check_mode):
    module, client, api = environment(check_mode=check_mode, type="bridge", bridge_vlan_aware=True, bridge_vids="\u0662-\u0664")
    subject = action.ProxmoxNodeNetworkModule(module, client)
    with pytest.raises(module.Fail, match="VLAN IDs or ranges"):
        subject.execute()
    api.post.assert_not_called()
    api.put.assert_not_called()


@pytest.mark.parametrize("check_mode", [False, True])
@pytest.mark.parametrize("kind,name,options", [
    ("OVSBridge", "vmbr200", {"ovs_ports": []}),
    ("OVSIntPort", "int200", {"ovs_bridge": "vmbr200", "ovs_tag": 42, "ovs_options": "vlan_mode=access"}),
    ("OVSBond", "bond200", {"ovs_bridge": "vmbr200", "ovs_bonds": ["eno2", "eno1"], "bond_mode": "lacp-balance-tcp"}),
    ("alias", "eno1:42", {"cidr": "192.0.2.42/24"}),
    ("unknown", "cfg200", {"comments": "generic"}),
])
def test_additional_native_types_lifecycle_and_noop(environment, check_mode, kind, name, options):
    records = [{"iface": "eno1", "type": "eth"}, {"iface": "eno2", "type": "eth"}]
    if kind in ("OVSIntPort", "OVSBond"):
        records.append({"iface": "vmbr200", "type": "OVSBridge", "ovs_ports": ""})
    module, client, api = environment(check_mode=check_mode, records=records, iface=name, type=kind, **options)
    result = execute(module, client)
    assert result["changed"] is True
    assert result["interface"]["type"] == kind
    if check_mode:
        api.post.assert_not_called()
    else:
        assert execute(module, client)["changed"] is False
        module.params["state"] = "absent"
        assert execute(module, client)["changed"] is True
        assert execute(module, client)["changed"] is False
        if kind in ("OVSIntPort", "OVSBond"):
            parent = next(entry for entry in api.records if entry["iface"] == "vmbr200")
            assert name not in parent["ovs_ports"].split()


@pytest.mark.parametrize("check_mode", [False, True])
def test_ovs_bridge_converts_owned_physical_port_then_port_can_be_reconciled(environment, check_mode):
    records = [{"iface": "eno1", "type": "eth", "exists": 1}]
    module, client, api = environment(check_mode=check_mode, records=records, iface="vmbr200", type="OVSBridge", ovs_ports=["eno1"])
    assert execute(module, client)["changed"] is True
    if not check_mode:
        module.params.update(iface="eno1", type="OVSPort", ovs_ports=None, ovs_tag=42, ovs_bridge="vmbr200")
        assert execute(module, client)["interface"]["ovs_tag"] == 42
        assert execute(module, client)["changed"] is False
    else:
        api.post.assert_not_called()


@pytest.mark.parametrize("check_mode", [False, True])
@pytest.mark.parametrize("forward", [False, True])
def test_forwarding_and_vrf_are_reconciled_preserved_and_reset(environment, check_mode, forward):
    records = [{"iface": "vmbr100", "type": "bridge", "bridge_ports": "", "priority": 2}]
    module, client, api = environment(check_mode=check_mode, records=records, vrf="vrf-blue", ip_forward=forward)
    result = execute(module, client)
    assert result["interface"]["vrf"] == "vrf-blue"
    assert result["interface"]["ip-forward"] == int(forward)
    if not check_mode:
        assert execute(module, client)["changed"] is False
        module.params.update(vrf=None, ip_forward=None, comments="metadata")
        assert execute(module, client)["interface"]["ip-forward"] == int(forward)
        module.params.update(comments=None, reset=["vrf", "ip_forward"])
        result = execute(module, client)
        assert "vrf" not in result["interface"]
        assert "ip-forward" not in result["interface"]
        assert execute(module, client)["changed"] is False
    else:
        api.put.assert_not_called()


@pytest.mark.parametrize("check_mode", [False, True])
@pytest.mark.parametrize("cidr", ["ff02::1/64", "::/128", "::1/128", "::ffff:192.0.2.1/128", "2001:db8::1/64",
                                  "2001::1/64", "2001:2::1/64", "2001:10::1/64", "2002:c000:201::1/64"])
def test_native_ipv6_host_restrictions_fail_before_any_mutation(environment, check_mode, cidr):
    module, client, api = environment(check_mode=check_mode, type="bridge", cidr6=cidr)
    subject = action.ProxmoxNodeNetworkModule(module, client)
    with pytest.raises(module.Fail, match="unicast"):
        subject.execute()
    api.post.assert_not_called()


@pytest.mark.parametrize("check_mode", [False, True])
@pytest.mark.parametrize("suffix,gateway", [("", "192.0.2.254"), ("6", "fd53:7c9e:47::ff")])
def test_default_gateway_uniqueness_is_per_family_and_vrf(environment, check_mode, suffix, gateway):
    records = [{"iface": "vmbr200", "type": "bridge", "gateway" + suffix: gateway}]
    module, client, api = environment(check_mode=check_mode, records=records, type="bridge", **{"gateway" + suffix: gateway})
    subject = action.ProxmoxNodeNetworkModule(module, client)
    with pytest.raises(module.Fail, match="same VRF"):
        subject.execute()
    api.post.assert_not_called()
    module.params["vrf"] = "vrf-blue"
    if suffix:
        module.params["cidr6"] = "fd53:7c9e:47::1/64"
    assert execute(module, client)["changed"] is True


@pytest.mark.parametrize("check_mode", [False, True])
@pytest.mark.parametrize("owner,port,options,message", [
    (None, {"method": "static", "address": "192.0.2.10"}, {"type": "bridge", "bridge_ports": ["eno1"]}, "static address"),
    (None, {"vrf": "vrf-blue"}, {"type": "bridge", "bridge_ports": ["eno1"]}, "VRF"),
    (None, {"ip-forward": 0}, {"type": "bridge", "bridge_ports": ["eno1"]}, "ip-forward"),
    (None, {"mtu": 1500}, {"type": "bridge", "bridge_ports": ["eno1"], "mtu": 9000}, "MTU"),
    (None, {"type": "vlan", "vlan-raw-device": "eth_parent", "vlan-id": 42}, {"type": "bond", "iface": "bond100", "slaves": ["eno1"]}, "unsupported port type"),
    ({"iface": "vmbr200", "type": "OVSBridge", "ovs_ports": "eno1"}, {}, {"type": "bridge", "bridge_ports": ["eno1"]}, "already assigned"),
])
def test_native_port_constraints_are_checked_against_discovery(environment, check_mode, owner, port, options, message):
    records = [dict({"iface": "eno1", "type": "eth"}, **port), {"iface": "eth_parent", "type": "eth"}] + ([owner] if owner else [])
    module, client, api = environment(check_mode=check_mode, records=records, **options)
    subject = action.ProxmoxNodeNetworkModule(module, client)
    with pytest.raises(module.Fail, match=message):
        subject.execute()
    api.post.assert_not_called()


@pytest.mark.parametrize("check_mode", [False, True])
@pytest.mark.parametrize("options,message", [
    ({"vrf": "../bad"}, "vrf must"),
    ({"vrf": "\u00e9bad"}, "vrf must"),
    ({"vrf": "vrf-\u00e9"}, "vrf must"),
    ({"type": "eth", "ovs_options": "x=y"}, "native Ethernet name"),
    ({"ovs_tag": 0}, "ovs_tag must"),
    ({"ovs_tag": 42}, "OVS port"),
    ({"type": "OVSBridge", "ovs_options": "${unsafe}"}, "template"),
    ({"type": "OVSBridge", "ovs_options": "tag=42"}, "Use ovs_tag"),
    ({"type": "OVSBridge", "ovs_options": "x" * 1025}, "1024"),
    ({"type": "OVSBond", "iface": "bond100", "ovs_bridge": "vmbr200", "bond_mode": "802.3ad"}, "bond_mode"),
    ({"type": "OVSIntPort", "ovs_bridge": "vmbr200", "autostart": False}, "omit autostart"),
    ({"type": "OVSIntPort"}, "existing OVSBridge"),
    ({"type": "OVSPort", "ovs_bridge": "vmbr200"}, "Attach an existing Ethernet"),
    ({"type": "alias", "iface": "fresh"}, "parent:number"),
    ({"type": "alias", "iface": "missing:42"}, "parent:number"),
])
def test_new_native_option_validation_is_immutable(environment, check_mode, options, message):
    records = [{"iface": "eno1", "type": "eth"}, {"iface": "vmbr200", "type": "OVSBridge"}]
    module, client, api = environment(check_mode=check_mode, records=records, **dict({"type": "bridge"}, **options))
    subject = action.ProxmoxNodeNetworkModule(module, client)
    with pytest.raises(module.Fail, match=message):
        subject.execute()
    api.post.assert_not_called()
    api.put.assert_not_called()


@pytest.mark.parametrize("check_mode", [False, True])
def test_fabric_vrf_restriction_is_observed_through_native_details(environment, check_mode):
    module, client, api = environment(check_mode=check_mode, records=[{"iface": "eno1", "type": "eth", "vrf-readonly": 1}], iface="eno1", vrf="vrf-blue")
    subject = action.ProxmoxNodeNetworkModule(module, client)
    with pytest.raises(module.Fail, match="SDN fabric"):
        subject.execute()
    api.put.assert_not_called()


@pytest.mark.parametrize("operation", ["create", "update", "reset"])
def test_successful_but_ignored_writes_fail_fresh_verification(environment, operation):
    records = [] if operation == "create" else [{"iface": "vmbr100", "type": "bridge", "comments": "old", "priority": 2}]
    options = {"type": "bridge", "comments": "new"} if operation != "reset" else {"reset": ["comments"]}
    module, client, api = environment(records=records, **options)
    if operation == "create":
        api.post.side_effect = lambda *args, **kw: api.records.append({"iface": "vmbr100", "type": "bridge"})
    else:
        api.put.side_effect = lambda *args, **kw: None
    subject = action.ProxmoxNodeNetworkModule(module, client)
    with pytest.raises(module.Fail, match="not persisted") as result:
        subject.execute()
    assert result.value.args[0]["changed"] is True


@pytest.mark.parametrize("check_mode", [False, True])
def test_info_returns_pending_diff_and_detail_only_fields(environment, check_mode):
    module, client, api = environment(check_mode=check_mode, records=[{"iface": "eno1", "type": "eth", "vrf-readonly": 1}], iface="eno1")
    api.changes = "--- interfaces\n+++ interfaces.new\n+owned"
    result = execute(module, client, info.ProxmoxNodeNetworkInfoModule)
    assert result["changes"] == api.changes
    assert result["interfaces"][0]["vrf-readonly"] == 1
    api.get.assert_any_call("nodes/pve01/network/eno1")
    api.put.assert_not_called()


@pytest.mark.parametrize("state", ["applied", "reverted"])
@pytest.mark.parametrize("check_mode", [False, True])
@pytest.mark.parametrize("pending", [False, True])
def test_node_wide_operations_detect_noop_and_check_mode(environment, monkeypatch, state, check_mode, pending):
    module, client, api = environment(check_mode=check_mode, iface=None, state=state)
    api.changes = "+owned change" if pending else ""
    wait = Mock(return_value={"status": "stopped", "exitstatus": "OK"})
    monkeypatch.setattr(action.ProxmoxTask, "wait_for_task", wait)

    def mutate(*args, **kw):
        api.changes = ""
        return "UPID:pve01:1:2:srvreload:"

    api.put.side_effect = mutate
    api.delete.side_effect = mutate
    result = execute(module, client)
    assert result["changed"] is pending
    assert result["interface"] is None
    if pending and not check_mode:
        assert result["changes"] == ""
        if state == "applied":
            wait.assert_called_once_with("UPID:pve01:1:2:srvreload:", node="pve01", include_log_on_failure=True)
            assert result["task_upid"].startswith("UPID:")
        else:
            api.delete.assert_called_once_with("nodes/pve01/network")
            wait.assert_not_called()
    else:
        api.put.assert_not_called()
        api.delete.assert_not_called()
        wait.assert_not_called()
        assert result["changes"] == ("+owned change" if pending else "")


@pytest.mark.parametrize("options,parameters", [
    ({"force": True}, {}),
    ({"regenerate_frr": True}, {"regenerate-frr": 1}),
    ({"force": True, "regenerate_frr": False}, {"regenerate-frr": 0}),
])
def test_explicit_reload_and_frr_flags_reach_the_native_api(environment, monkeypatch, options, parameters):
    module, client, api = environment(iface=None, state="applied", **options)
    api.put.side_effect = None
    api.put.return_value = "UPID:pve01:1:2:srvreload:"
    monkeypatch.setattr(action.ProxmoxTask, "wait_for_task", Mock())
    assert execute(module, client)["changed"] is True
    api.put.assert_called_once_with("nodes/pve01/network", **parameters)


@pytest.mark.parametrize("state", ["applied", "reverted"])
@pytest.mark.parametrize("options", [{"iface": "eno1"}, {"type": "bridge"}, {"comments": "x"}, {"reset": ["mtu"]}, {"node": "bad/node"}])
def test_node_wide_operations_refuse_ambiguous_or_invalid_scope(environment, state, options):
    module, client, api = environment(**dict({"iface": None, "state": state}, **options))
    subject = action.ProxmoxNodeNetworkModule(module, client)
    with pytest.raises(module.Fail):
        subject.execute()
    api.put.assert_not_called()
    api.delete.assert_not_called()
    api.get.assert_not_called()


@pytest.mark.parametrize("stage", ["request", "invalid_task", "wait", "readback"])
def test_node_reload_failures_preserve_completed_mutation(environment, monkeypatch, stage):
    module, client, api = environment(iface=None, state="applied")
    api.changes = "+owned"
    api.put.side_effect = None
    api.put.return_value = "bad" if stage == "invalid_task" else "UPID:pve01:1:2:srvreload:"
    if stage == "request":
        api.put.side_effect = RuntimeError("request failed")
    wait = Mock(side_effect=lambda *args, **kw: client.fail_request("timeout") if stage == "wait" else None)
    monkeypatch.setattr(action.ProxmoxTask, "wait_for_task", wait)
    subject = action.ProxmoxNodeNetworkModule(module, client)
    with pytest.raises(module.Fail) as result:
        subject.execute()
    assert result.value.args[0].get("changed", False) is (stage != "request")


@pytest.mark.parametrize("handler", [action.ProxmoxNodeNetworkModule, info.ProxmoxNodeNetworkInfoModule])
@pytest.mark.parametrize("changes", [None, 1, [], {}])
def test_malformed_pending_diff_is_not_silently_treated_as_noop(environment, handler, changes):
    module, client, api = environment()
    api.changes = changes
    subject = handler(module, client)
    with pytest.raises(module.Fail, match="invalid pending changes"):
        subject.execute()
    api.put.assert_not_called()


def test_absent_ignores_reconciliation_settings_but_still_checks_dependencies(environment):
    module, client, api = environment(records=[{"iface": "vmbr100", "type": "bridge", "priority": 2}], state="absent", type="bond", mtu=1, reset=["mtu"])
    assert execute(module, client)["changed"] is True
    api.delete.assert_called_once()


@pytest.mark.parametrize("handler", [action.ProxmoxNodeNetworkModule, info.ProxmoxNodeNetworkInfoModule])
@pytest.mark.parametrize("check_mode", [False, True])
def test_missing_node_is_distinguished_from_request_failure(environment, handler, check_mode):
    module, client, api = environment(check_mode=check_mode, node="missing")
    if handler is info.ProxmoxNodeNetworkInfoModule:
        assert execute(module, client, handler) == {"changed": False, "interfaces": [], "changes": ""}
    else:
        subject = handler(module, client)
        with pytest.raises(module.Fail, match="does not exist"):
            subject.execute()
    api.post.assert_not_called()


@pytest.mark.parametrize("handler", [action.ProxmoxNodeNetworkModule, info.ProxmoxNodeNetworkInfoModule])
def test_duplicate_records_cannot_be_treated_as_a_valid_selection(environment, handler):
    module, client, api = environment(records=[{"iface": "eno1", "type": "eth"}] * 2)
    subject = handler(module, client)
    with pytest.raises(module.Fail, match="duplicate"):
        subject.execute()
    api.put.assert_not_called()


@pytest.mark.parametrize("record,options,message", [
    ({"iface": "vmbr100", "type": "fabric"}, {}, "owning API"),
    ({"iface": "vmbr100", "type": "bridge"}, {"type": "bond"}, "Changing an existing"),
    ({"iface": "vmbr100", "type": "bridge", "netmask": {}}, {}, "invalid netmask"),
    ({"iface": "vmbr100", "type": "bridge", "ovs_ports": []}, {}, "invalid ovs_ports"),
    ({"iface": "vmbr100", "type": "bridge"}, {"force": False}, "state=applied"),
    ({"iface": "vmbr100", "type": "bridge"}, {"regenerate_frr": False}, "state=applied"),
    ({"iface": "vmbr100", "type": "bridge"}, {"address": "", "netmask": "24"}, "cleared address"),
    ({"iface": "vmbr100", "type": "bridge"}, {"bridge_ports": ["missing"]}, "unavailable"),
    ({"iface": "vmbr100", "type": "bridge"}, {"bridge_vids": "2 4-8"}, "VLAN-aware"),
    ({"iface": "bond100", "type": "bond"}, {"iface": "bond100", "bond_mode": "active-backup", "bond_xmit_hash_policy": "layer2"}, "hash_policy requires"),
    ({"iface": "bond100", "type": "bond"}, {"iface": "bond100", "bond_primary": "eno1", "bond_mode": "active-backup"}, "effective slave"),
    ({"iface": "vmbr100", "type": "bridge", "gateway": "invalid"}, {"comments": "new"}, "safely compared"),
])
@pytest.mark.parametrize("check_mode", [False, True])
def test_additional_preflight_failures_remain_structured_and_read_only(environment, record, options, message, check_mode):
    module, client, api = environment(check_mode=check_mode, records=[record], **options)
    subject = action.ProxmoxNodeNetworkModule(module, client)
    with pytest.raises(module.Fail, match=message):
        subject.execute()
    api.post.assert_not_called()
    api.put.assert_not_called()


@pytest.mark.parametrize("options,message", [
    ({"type": None}, "type is required"),
    ({"type": "OVSBond", "ovs_bridge": "vmbr200"}, "OVS bond names"),
    ({"type": "OVSPort", "vrf": "vrf-blue"}, "not supported on OVS"),
    ({"type": "bridge", "gateway6": "fd53:7c9e:47::ff"}, "requires an IPv6 address"),
    ({"type": "bridge", "cidr": "192.0.2.1/0"}, "zero prefix"),
    ({"type": "bridge", "cidr6": "fd53:7c9e:47::1/0"}, "zero prefix"),
])
def test_unpersistable_new_configurations_are_rejected(environment, options, message):
    module, client, api = environment(records=[{"iface": "vmbr200", "type": "OVSBridge"}], **options)
    subject = action.ProxmoxNodeNetworkModule(module, client)
    with pytest.raises(module.Fail, match=message):
        subject.execute()
    api.post.assert_not_called()


@pytest.mark.parametrize("options", [{"force": True}, {"regenerate_frr": False}])
def test_revert_rejects_reload_only_options(environment, options):
    module, client, api = environment(iface=None, state="reverted", **options)
    subject = action.ProxmoxNodeNetworkModule(module, client)
    with pytest.raises(module.Fail, match="state=applied"):
        subject.execute()
    api.delete.assert_not_called()


@pytest.mark.parametrize("check_mode", [False, True])
def test_explicit_addresses_and_masks_update_together(environment, check_mode):
    module, client, api = environment(check_mode=check_mode, type="bridge", address="192.0.2.9", netmask="255.255.255.128",
                                      address6="fd53:7c9e:47::9", netmask6=80)
    result = execute(module, client)
    assert result["interface"]["address"] == "192.0.2.9"
    assert int(result["interface"]["netmask"]) == 25
    assert result["interface"]["cidr6"] == "fd53:7c9e:47::9/80"
    if check_mode:
        api.post.assert_not_called()
    else:
        assert execute(module, client)["changed"] is False


def test_native_vlan_ranges_preserve_gaps_and_contiguous_sets(environment):
    module, client, api = environment(type="bridge", bridge_vlan_aware=True, bridge_vids="2 4-8 42")
    assert execute(module, client)["interface"]["bridge_vids"] == "2 4-8 42"
    module.params["bridge_vids"] = "2 4 5 6 7 8 42"
    assert execute(module, client)["changed"] is False
    api.post.assert_called_once()


@pytest.mark.parametrize("bad", [None, [], {"type": None}, {"type": ""}, {"type": "eth", "iface": "other"}])
def test_invalid_detail_response_is_an_error(environment, bad):
    module, client, api = environment(records=[{"iface": "eno1", "type": "eth"}], iface="eno1")
    original = api.get.side_effect
    api.get.side_effect = lambda path, **kw: bad if path.endswith("/eno1") else original(path, **kw)
    subject = info.ProxmoxNodeNetworkInfoModule(module, client)
    with pytest.raises(module.Fail, match="invalid interface details"):
        subject.execute()


@pytest.mark.parametrize("kind", ["vnet", "fabric"])
def test_generated_sdn_observations_do_not_use_a_nonexistent_detail_endpoint(environment, kind):
    module, client, api = environment(records=[{"iface": "sdn100", "type": kind}], iface="sdn100", type=kind)
    result = execute(module, client, info.ProxmoxNodeNetworkInfoModule)
    assert result["interfaces"][0]["type"] == kind
    assert api.get.call_count == 2


def test_info_rejects_invalid_node_before_discovery(environment):
    module, client, api = environment(node="bad/node")
    subject = info.ProxmoxNodeNetworkInfoModule(module, client)
    with pytest.raises(module.Fail, match="node must"):
        subject.execute()
    api.get.assert_not_called()


def test_vrf_detail_failure_does_not_write(environment):
    module, client, api = environment(records=[{"iface": "eno1", "type": "eth"}], iface="eno1", vrf="vrf-blue")
    original = api.get.side_effect
    api.get.side_effect = lambda path, **kw: None if path.endswith("/eno1") else original(path, **kw)
    subject = action.ProxmoxNodeNetworkModule(module, client)
    with pytest.raises(module.Fail, match="invalid interface details"):
        subject.execute()
    api.put.assert_not_called()


def test_ovs_parent_reassignment_requires_explicit_detach(environment):
    records = [{"iface": "int100", "type": "OVSIntPort", "ovs_bridge": "vmbr200"},
               {"iface": "vmbr200", "type": "OVSBridge", "ovs_ports": "int100"}, {"iface": "vmbr300", "type": "OVSBridge"}]
    module, client, api = environment(records=records, iface="int100", ovs_bridge="vmbr300")
    subject = action.ProxmoxNodeNetworkModule(module, client)
    with pytest.raises(module.Fail, match="Detach and recreate"):
        subject.execute()
    api.put.assert_not_called()


def test_native_serializer_dependencies_in_other_stanzas_are_not_ignored(environment):
    records = [{"iface": "vmbr100", "type": "bridge"}, {"iface": "vmbr200", "type": "bridge", "bridge_ports": "missing"}]
    module, client, api = environment(records=records, comments="new")
    subject = action.ProxmoxNodeNetworkModule(module, client)
    with pytest.raises(module.Fail, match="unavailable"):
        subject.execute()
    api.put.assert_not_called()


def test_ovs_options_can_be_explicitly_cleared_and_repeated(environment):
    module, client, api = environment(records=[{"iface": "vmbr100", "type": "OVSBridge", "ovs_options": "stp_enable=true"}], ovs_options="  ")
    assert "ovs_options" not in execute(module, client)["interface"]
    assert execute(module, client)["changed"] is False
    api.put.assert_called_once()


def test_ignored_deletion_preserves_changed(environment):
    module, client, api = environment(records=[{"iface": "vmbr100", "type": "bridge", "priority": 2}], state="absent")
    api.delete.side_effect = lambda *args, **kw: None
    subject = action.ProxmoxNodeNetworkModule(module, client)
    with pytest.raises(module.Fail, match="remains present") as failure:
        subject.execute()
    assert failure.value.args[0]["changed"] is True


def test_malformed_value_after_write_uses_shared_failure_path(environment):
    module, client, api = environment(type="bridge", comments="new")
    api.post.side_effect = lambda *args, **kw: api.records.append({"iface": "vmbr100", "type": "bridge", "gateway": "invalid"})
    subject = action.ProxmoxNodeNetworkModule(module, client)
    with pytest.raises(module.Fail, match="safely compared") as failure:
        subject.execute()
    assert failure.value.args[0]["changed"] is True


@pytest.mark.parametrize("kind,mode,default", [("bond", "active-backup", "balance-rr"), ("OVSBond", "lacp-balance-tcp", "active-backup")])
def test_bond_mode_reset_has_native_defaults_and_repeated_noop(environment, kind, mode, default):
    records = [{"iface": "bond100", "type": kind, "bond_mode": mode}]
    if kind == "OVSBond":
        records[0]["ovs_bridge"] = "vmbr200"
        records.append({"iface": "vmbr200", "type": "OVSBridge", "ovs_ports": "bond100"})
    module, client, api = environment(records=records, iface="bond100", reset=["bond_mode"])
    assert execute(module, client)["interface"]["bond_mode"] == default
    assert execute(module, client)["changed"] is False


@pytest.mark.parametrize("setting,value", [("comments", "old"), ("gateway", "192.0.2.254"), ("vrf", "vrf-blue")])
@pytest.mark.parametrize("check_mode", [False, True])
def test_explicit_empty_scalar_clears_then_becomes_noop(environment, setting, value, check_mode):
    record = {"iface": "vmbr100", "type": "bridge", setting: value}
    module, client, api = environment(check_mode=check_mode, records=[record], **{setting: ""})
    assert setting not in execute(module, client)["interface"]
    if check_mode:
        api.put.assert_not_called()
    else:
        assert execute(module, client)["changed"] is False
        api.put.assert_called_once()


@pytest.mark.parametrize("module", [action, info])
def test_module_entrypoint_rejects_invalid_interface_before_connecting(environment, monkeypatch, module):
    import runpy
    import sys

    fake, _client, api = environment(iface="bad/path")
    monkeypatch.setattr(basic, "AnsibleModule", Mock(return_value=fake))
    monkeypatch.delitem(sys.modules, module.__name__)
    with pytest.raises(fake.Fail, match="interface name"):
        runpy.run_module(module.__name__, run_name="__main__")
    api.get.assert_not_called()


@pytest.mark.parametrize("state,options", [
    ("present", {"iface": "vmbr100", "type": "bridge", "comments6": "combined"}),
    ("applied", {"regenerate_frr": False, "force": True}),
    ("reverted", {}),
])
def test_real_arguments_support_comment_alias_and_node_wide_states(monkeypatch, state, options):
    args = dict(api_host="pve.example.com", node="pve01", state=state, **options)
    monkeypatch.setattr(basic, "_load_params", lambda: args)
    captured = {}
    monkeypatch.setattr(action.ProxmoxNodeNetworkModule, "execute", lambda self: captured.update(self.module.params))
    action.main()
    assert captured["state"] == state
    assert captured["iface"] == options.get("iface")
    if "comments6" in options:
        assert captured["comments"] == "combined"


@pytest.mark.parametrize("status", [400, 401, 403, 404, 500])
@pytest.mark.parametrize("check_mode", [False, True])
def test_detail_endpoint_errors_never_become_empty_success(environment, status, check_mode):
    module, client, api = environment(check_mode=check_mode, records=[{"iface": "eno1", "type": "eth"}], iface="eno1")
    original = api.get.side_effect

    def get(path, **kw):
        if path.endswith("/eno1"):
            raise ResourceException(status, "failed", "native detail error")
        return original(path, **kw)

    api.get.side_effect = get
    subject = info.ProxmoxNodeNetworkInfoModule(module, client)
    with pytest.raises(module.Fail) as result:
        subject.execute()
    assert result.value.args[0]["status_code"] == status
    assert "native detail error" in result.value.args[0]["api_error"]
    api.put.assert_not_called()


@pytest.mark.parametrize("outcome", ["success", "warnings", "error", "timeout"])
def test_network_reload_uses_real_shared_task_completion(environment, monkeypatch, outcome):
    from ansible_collections.ansible.proxmox.plugins.module_utils import proxmox_task

    module, client, api = environment(iface=None, state="applied", task_timeout=1)
    module.warn = Mock()
    api.changes = "+owned"

    def reload(*args, **kw):
        api.changes = ""
        return "UPID:pve01:1:2:srvreload:"

    api.put.side_effect = reload
    task = api.nodes.return_value.tasks.return_value
    exit_status = {"success": "OK", "warnings": "WARNINGS: 1", "error": "reload failed", "timeout": None}[outcome]
    task.status.get.return_value = {"status": "running" if outcome == "timeout" else "stopped", "exitstatus": exit_status}
    task.log.get.return_value = [{"t": "WARN: test warning"}] if outcome == "warnings" else []
    monkeypatch.setattr(proxmox_task.time, "monotonic", Mock(side_effect=[100, 101]))
    subject = action.ProxmoxNodeNetworkModule(module, client)
    if outcome in ("error", "timeout"):
        with pytest.raises(module.Fail) as result:
            subject.execute()
        assert result.value.args[0]["changed"] is True
        assert result.value.args[0]["task"] == "UPID:pve01:1:2:srvreload:"
    else:
        with pytest.raises(module.Exit) as result:
            subject.execute()
        assert result.value.args[0]["changed"] is True
        assert result.value.args[0]["changes"] == ""
        if outcome == "warnings":
            module.warn.assert_called_once_with("test warning")
    task.status.get.assert_called_once()


@pytest.mark.parametrize("check_mode", [False, True])
def test_selected_loopback_uses_native_detail_despite_list_omission(environment, check_mode):
    module, client, api = environment(check_mode=check_mode, records=[{"iface": "lo", "type": "loopback", "method": "loopback"}], iface="lo")
    result = execute(module, client, info.ProxmoxNodeNetworkInfoModule)
    assert result["interfaces"] == [{"iface": "lo", "type": "loopback", "method": "loopback"}]
    assert result["changed"] is False
    api.get.assert_any_call("nodes/pve01/network/lo")
    api.put.assert_not_called()


def test_selected_interface_is_not_declared_absent_only_because_list_hides_it(environment):
    module, client, api = environment(records=[{"iface": "vmbr100", "type": "bridge"}])
    original = api.get.side_effect
    api.get.side_effect = lambda path, **kw: [] if path.endswith("/network") else original(path, **kw)
    result = execute(module, client, info.ProxmoxNodeNetworkInfoModule)
    assert result["interfaces"] == [{"iface": "vmbr100", "type": "bridge"}]


def test_type_filter_is_preserved_when_selecting_an_omitted_loopback(environment):
    module, client, api = environment(records=[{"iface": "lo", "type": "loopback"}], iface="lo", type="eth")
    assert execute(module, client, info.ProxmoxNodeNetworkInfoModule)["interfaces"] == []
    assert api.get.call_count == 2


@pytest.mark.parametrize("check_mode", [False, True])
def test_native_vlan_parent_type_and_mtu_constraints_are_checked(environment, check_mode):
    records = [{"iface": "vmbr200", "type": "OVSBridge"}]
    module, client, api = environment(check_mode=check_mode, records=records, iface="custom42", type="vlan", vlan_raw_device="vmbr200", vlan_id=42)
    subject = action.ProxmoxNodeNetworkModule(module, client)
    with pytest.raises(module.Fail, match="VLAN parent must"):
        subject.execute()
    api.post.assert_not_called()
    api.records[0]["type"] = "bridge"
    module.params["mtu"] = 9000
    with pytest.raises(module.Fail, match="MTU"):
        subject.execute()
    api.post.assert_not_called()


@pytest.mark.parametrize("check_mode", [False, True])
def test_parent_mtu_update_validates_existing_vlan_children(environment, check_mode):
    records = [{"iface": "eno1", "type": "eth", "mtu": 9000}, {"iface": "eno1.42", "type": "vlan", "mtu": 9000}]
    module, client, api = environment(check_mode=check_mode, records=records, iface="eno1", mtu=1500)
    subject = action.ProxmoxNodeNetworkModule(module, client)
    with pytest.raises(module.Fail, match="MTU"):
        subject.execute()
    api.put.assert_not_called()


@pytest.mark.parametrize("check_mode", [False, True])
@pytest.mark.parametrize("options", [{"vrf": "0"}, {"ovs_options": " 0 "}])
def test_literal_zero_cannot_clear_existing_vrf_or_ovs_metadata(environment, check_mode, options):
    records = [{"iface": "vmbr100", "type": "OVSBridge", "vrf": "vrf-old", "ovs_options": "stp_enable=true"}]
    module, client, api = environment(check_mode=check_mode, records=records, **options)
    subject = action.ProxmoxNodeNetworkModule(module, client)
    with pytest.raises(module.Fail, match="cannot be persisted"):
        subject.execute()
    assert api.records == records
    api.put.assert_not_called()


@pytest.mark.parametrize("prefix,mask", [(1, "128.0.0.0"), (8, "255.0.0.0"), (24, "255.255.255.0"), (32, "255.255.255.255")])
def test_create_and_partial_updates_use_native_dotted_ipv4_masks(environment, prefix, mask):
    module, client, api = environment(type="bridge", cidr="192.0.2.9/{0}".format(prefix))
    assert execute(module, client)["changed"] is True
    assert api.post.call_args.kwargs["netmask"] == mask
    assert execute(module, client)["changed"] is False
    module.params.update(cidr=None, comments="metadata")
    assert execute(module, client)["changed"] is True
    assert api.put.call_args.kwargs["netmask"] == mask
    assert execute(module, client)["changed"] is False


@pytest.mark.parametrize("check_mode", [False, True])
@pytest.mark.parametrize("addressing", [
    {"address": "192.0.2.1"},
    {"address": "192.0.2.1", "netmask": "0.0.0.0"},
    {"address6": "fd53:7c9e:47::1", "netmask6": 0},
])
def test_unpersistable_existing_addressing_fails_before_partial_writes(environment, check_mode, addressing):
    record = dict(iface="vmbr100", type="bridge", method="static", method6="static", **addressing)
    module, client, api = environment(check_mode=check_mode, records=[record], comments="metadata")
    subject = action.ProxmoxNodeNetworkModule(module, client)
    with pytest.raises(module.Fail, match="Cannot serialize native addressing"):
        subject.execute()
    api.put.assert_not_called()


@pytest.mark.parametrize("check_mode", [False, True])
def test_loopback_alias_lifecycle_uses_the_omitted_native_parent(environment, check_mode):
    loopback = {"iface": "lo", "type": "loopback", "method": "loopback", "autostart": 1}
    module, client, api = environment(check_mode=check_mode, records=[loopback], iface="lo:42", type="alias", cidr="203.0.113.10/32")
    assert execute(module, client)["changed"] is True
    api.get.assert_any_call("nodes/pve01/network/lo")
    if check_mode:
        api.post.assert_not_called()
    else:
        assert execute(module, client)["changed"] is False
        module.params["state"] = "absent"
        assert execute(module, client)["changed"] is True
        assert api.records == [loopback]


def test_malformed_loopback_parent_is_not_fabricated(environment):
    module, client, api = environment(iface="lo:42", type="alias")
    original = api.get.side_effect
    api.get.side_effect = lambda path, **kw: [] if path.endswith("/lo") else original(path, **kw)
    subject = action.ProxmoxNodeNetworkModule(module, client)
    with pytest.raises(module.Fail, match="invalid loopback alias parent"):
        subject.execute()
    api.post.assert_not_called()


@pytest.mark.parametrize("check_mode", [False, True])
@pytest.mark.parametrize("mtu", [None, 9000])
def test_native_implicit_vlan_bridge_ports_do_not_create_extra_stanzas(environment, check_mode, mtu):
    parent = {"iface": "eno1", "type": "eth", "exists": 1, "method": "manual"}
    if mtu:
        parent["mtu"] = mtu
    module, client, api = environment(check_mode=check_mode, records=[parent], type="bridge", bridge_ports=["eno1.71"], mtu=mtu)
    result = execute(module, client)
    assert result["changed"] is True
    assert result["interface"]["bridge_ports"] == "eno1.71"
    assert not any(entry["iface"] == "eno1.71" for entry in api.records)
    if not check_mode:
        assert execute(module, client)["changed"] is False


@pytest.mark.parametrize("check_mode", [False, True])
@pytest.mark.parametrize("port,message", [
    ("missing.71", "unavailable"), ("eno1.0", "tag between"),
    ("eno1.4095", "tag between"), ("vmbr100.71", "dependency cycle"),
])
def test_implicit_vlan_ports_still_validate_the_parent_tag_and_cycles(environment, check_mode, port, message):
    module, client, api = environment(check_mode=check_mode, records=[{"iface": "eno1", "type": "eth"}],
                                      type="bridge", bridge_ports=[port])
    subject = action.ProxmoxNodeNetworkModule(module, client)
    with pytest.raises(module.Fail, match=message):
        subject.execute()
    api.post.assert_not_called()
    api.put.assert_not_called()


@pytest.mark.parametrize("check_mode", [False, True])
def test_implicit_vlan_reference_prevents_deleting_its_parent(environment, check_mode):
    records = [{"iface": "eno1", "type": "eth", "priority": 1, "comments": "owned"},
               {"iface": "vmbr100", "type": "bridge", "bridge_ports": "eno1.71"}]
    module, client, api = environment(check_mode=check_mode, records=records, iface="eno1", state="absent")
    subject = action.ProxmoxNodeNetworkModule(module, client)
    with pytest.raises(module.Fail, match="referenced"):
        subject.execute()
    api.delete.assert_not_called()


@pytest.mark.parametrize("check_mode", [False, True])
@pytest.mark.parametrize("parameters,methods", [
    ({"cidr": "192.0.2.10/24", "cidr6": "fd53:7c9e:47::10/64"}, ("static", "static")),
    ({"address": "192.0.2.10", "netmask": "24", "address6": "fd53:7c9e:47::10", "netmask6": 64}, ("static", "static")),
    ({"cidr": "", "cidr6": ""}, ("manual", "manual")),
    ({"reset": ["address", "address6"]}, ("manual", "manual")),
    ({"reset": ["cidr", "cidr6"]}, ("manual", "manual")),
])
def test_explicit_dynamic_address_conversions_are_idempotent(environment, check_mode, parameters, methods):
    record = {"iface": "eth10000", "type": "eth", "priority": 2, "method": "dhcp", "method6": "auto"}
    module, client, api = environment(check_mode=check_mode, records=[record], iface="eth10000", **parameters)
    result = execute(module, client)
    assert result["changed"] is True
    assert result["interface"]["method"] == methods[0]
    assert result["interface"]["method6"] == methods[1]
    if check_mode:
        api.put.assert_not_called()
        assert api.records == [record]
    else:
        assert execute(module, client)["changed"] is False


@pytest.mark.parametrize("check_mode", [False, True])
def test_explicit_conversion_does_not_silently_clear_the_other_dynamic_family(environment, check_mode):
    record = {"iface": "eth10000", "type": "eth", "priority": 2, "method": "dhcp", "method6": "auto"}
    module, client, api = environment(check_mode=check_mode, records=[record], iface="eth10000", cidr="192.0.2.10/24")
    subject = action.ProxmoxNodeNetworkModule(module, client)
    with pytest.raises(module.Fail, match="omitted DHCP/SLAAC"):
        subject.execute()
    api.put.assert_not_called()


def test_ignored_dynamic_method_conversion_fails_fresh_readback(environment):
    record = {"iface": "eth10000", "type": "eth", "priority": 2, "method": "dhcp", "method6": "auto"}
    module, client, api = environment(records=[record], iface="eth10000", cidr="", cidr6="")
    api.put.side_effect = None
    subject = action.ProxmoxNodeNetworkModule(module, client)
    with pytest.raises(module.Fail, match="method"):
        subject.execute()
    assert client._changed is True
    assert api.records == [record]


def test_null_reset_does_not_authorize_clearing_dynamic_methods(environment):
    record = {"iface": "eth10000", "type": "eth", "priority": 2, "method": "dhcp"}
    module, client, api = environment(records=[record], iface="eth10000", comments="new", reset=None)
    subject = action.ProxmoxNodeNetworkModule(module, client)
    with pytest.raises(module.Fail, match="omitted DHCP/SLAAC"):
        subject.execute()
    api.put.assert_not_called()


@pytest.mark.parametrize("check_mode", [False, True])
@pytest.mark.parametrize("kind", ["vnet", "fabric"])
def test_generated_sdn_ports_cannot_be_claimed_by_local_bridges(environment, check_mode, kind):
    module, client, api = environment(check_mode=check_mode, records=[{"iface": "sdn100", "type": kind}],
                                      type="bridge", bridge_ports=["sdn100"])
    subject = action.ProxmoxNodeNetworkModule(module, client)
    with pytest.raises(module.Fail, match="owning API"):
        subject.execute()
    api.get.assert_any_call("nodes/pve01/network", type="include_sdn")
    api.post.assert_not_called()
    api.put.assert_not_called()


@pytest.mark.parametrize("check_mode", [False, True])
@pytest.mark.parametrize("kind", ["vnet", "fabric"])
@pytest.mark.parametrize("state", ["present", "absent"])
def test_generated_names_are_not_local_stanzas_even_without_priority(environment, check_mode, kind, state):
    module, client, api = environment(check_mode=check_mode, records=[{"iface": "sdn100", "type": kind}],
                                      iface="sdn100", type="unknown", state=state)
    subject = action.ProxmoxNodeNetworkModule(module, client)
    with pytest.raises(module.Fail, match="owning API"):
        subject.execute()
    api.get.assert_any_call("nodes/pve01/network", type="include_sdn")
    api.post.assert_not_called()
    api.put.assert_not_called()
    api.delete.assert_not_called()
