# Copyright: (c) 2026, Ansible Proxmox Collection contributors
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import absolute_import, division, print_function

__metaclass__ = type

from unittest.mock import Mock

import pytest
from proxmoxer.core import ResourceException

from ansible_collections.ansible.proxmox.plugins.modules import proxmox_sdn_vnet_info
from ansible_collections.ansible.proxmox.plugins.modules.proxmox_sdn_vnet_info import ProxmoxSdnVnetInfoModule


def execute_vnet_info_module(module, client):
    """Instantiate and execute the info module through one call in exception tests."""
    handler = ProxmoxSdnVnetInfoModule(module, client)
    return handler.execute()


@pytest.mark.parametrize("check_mode", [False, True])
def test_info_lists_all_vnets(sdn_vnet_environment, check_mode):
    records = {"prodnet": {"vnet": "prodnet"}, "devnet": {"vnet": "devnet"}}
    module, client, api = sdn_vnet_environment(check_mode=check_mode, records=records, vnet=None, pending=True)
    with pytest.raises(module.Exit) as result:
        execute_vnet_info_module(module, client)
    assert result.value.args[0] == {"changed": False, "vnets": list(records.values())}
    assert api.reads == [("LIST", None, {"pending": 1})]
    assert api.writes == []


@pytest.mark.parametrize("options,query", [
    ({}, {}), ({"running": True}, {"running": 1}),
    ({"pending": False}, {"pending": 0}),
    ({"running": True, "pending": True}, {"running": 1, "pending": 1}),
])
def test_info_gets_one_vnet(sdn_vnet_environment, options, query):
    record = {"vnet": "prodnet", "zone": "office"}
    module, client, api = sdn_vnet_environment(records={"prodnet": record}, **options)
    with pytest.raises(module.Exit) as result:
        execute_vnet_info_module(module, client)
    assert result.value.args[0] == {"changed": False, "vnets": [record]}
    assert api.reads == [("LIST", None, query), ("GET", "prodnet", query)]


def test_info_missing_vnet_returns_empty_list(sdn_vnet_environment):
    module, client, api = sdn_vnet_environment(vnet="missing")
    with pytest.raises(module.Exit) as result:
        execute_vnet_info_module(module, client)
    assert result.value.args[0] == {"changed": False, "vnets": []}
    assert api.reads == [("LIST", None, {})]
    assert api.writes == []


def test_info_rejects_invalid_id_without_api_call(sdn_vnet_environment):
    module, client, api = sdn_vnet_environment(vnet="bad-id")
    with pytest.raises(module.Fail, match="vnet must be"):
        execute_vnet_info_module(module, client)
    assert api.reads == []


def test_info_does_not_hide_access_denied(sdn_vnet_environment):
    module, client, api = sdn_vnet_environment()
    api.get_error = ResourceException(403, "Forbidden", "permission denied")
    with pytest.raises(module.Fail) as failure:
        execute_vnet_info_module(module, client)
    assert failure.value.args[0]["status_code"] == 403


def test_main_declares_read_only_options(monkeypatch, sdn_vnet_environment):
    module, _client, _api = sdn_vnet_environment()
    factory = Mock(return_value=module)
    monkeypatch.setattr(proxmox_sdn_vnet_info, "AnsibleModule", factory)
    execute = Mock()
    monkeypatch.setattr(ProxmoxSdnVnetInfoModule, "execute_info_module", execute)
    proxmox_sdn_vnet_info.main()
    spec = factory.call_args.kwargs
    assert spec["supports_check_mode"] is True
    assert "state" not in spec["argument_spec"]
    assert "zone" not in spec["argument_spec"]
    assert ["api_password", "api_token_id"] in spec["mutually_exclusive"]
    execute.assert_called_once()
