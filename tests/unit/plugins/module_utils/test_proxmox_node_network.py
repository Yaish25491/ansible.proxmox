# Copyright: (c) 2026, Ansible Proxmox Collection contributors
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import absolute_import, division, print_function

__metaclass__ = type

from unittest.mock import Mock

import pytest

from ansible_collections.ansible.proxmox.plugins.module_utils.proxmox_node_network import ProxmoxNodeNetworkClient


@pytest.mark.parametrize("content", [b'{"data": [], "changes": "+owned"}', b'{"data": [], "total": 0}'])
def test_response_metadata_reuses_session_and_leaves_regular_serializer_unchanged(monkeypatch, content):
    from proxmoxer import ProxmoxAPI
    from requests import Response

    api = ProxmoxAPI("pve.example.com", user="user@pve", token_name="test", token_value="EXAMPLE-secret", verify_ssl=True, timeout=7)
    response = Response()
    response.status_code = 200
    response._content = content
    request = Mock(return_value=response)
    monkeypatch.setattr(api._store["session"], "request", request)
    client = ProxmoxNodeNetworkClient(Mock())
    client._api = api
    result = client.get_response("nodes/pve01/network", type="bridge")
    assert result["data"] == []
    assert len(result) == 2
    assert api.get("nodes/pve01/network") == []
    assert request.call_args_list[0].args == ("GET", "https://pve.example.com:8006/api2/json/nodes/pve01/network")
    assert request.call_args_list[0].kwargs["params"] == {"type": "bridge"}
    assert api._store["session"].verify is True
    assert api._store["session"].auth.timeout == 7


@pytest.mark.parametrize("content", [b'[]', b'{}', b'not-json'])
def test_response_metadata_rejects_invalid_envelopes(monkeypatch, content):
    from proxmoxer import ProxmoxAPI
    from requests import Response

    api = ProxmoxAPI("pve.example.com", user="user@pve", token_name="test", token_value="EXAMPLE-secret")
    response = Response()
    response.status_code = 200
    response._content = content
    monkeypatch.setattr(api._store["session"], "request", Mock(return_value=response))
    client = ProxmoxNodeNetworkClient(Mock())
    client._api = api
    with pytest.raises(ValueError):
        client.get_response("nodes/pve01/network")


def test_response_metadata_preserves_native_http_errors(monkeypatch):
    from proxmoxer import ProxmoxAPI
    from proxmoxer.core import ResourceException
    from requests import Response

    api = ProxmoxAPI("pve.example.com", user="user@pve", token_name="test", token_value="EXAMPLE-secret")
    response = Response()
    response.status_code = 403
    response.reason = "Permission denied"
    response._content = b'{"data": null, "errors": {"path": "denied"}}'
    monkeypatch.setattr(api._store["session"], "request", Mock(return_value=response))
    client = ProxmoxNodeNetworkClient(Mock())
    client._api = api
    with pytest.raises(ResourceException) as failure:
        client.get_response("nodes/pve01/network")
    assert failure.value.status_code == 403
    assert failure.value.errors == {"path": "denied"}
