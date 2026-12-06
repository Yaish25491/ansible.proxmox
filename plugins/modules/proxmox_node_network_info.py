#!/usr/bin/python
# Copyright: (c) 2026, Ansible Proxmox Collection contributors
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import absolute_import, division, print_function

__metaclass__ = type

DOCUMENTATION = r"""
module: proxmox_node_network_info
short_description: Retrieve effective Proxmox VE node network configuration
version_added: 1.0.0
description:
- Lists effective node interface configuration, including pending changes, without modifying the node.
- Provides independent observations for M(ansible.proxmox.proxmox_node_network).
options:
  node:
    description: Node to query. A missing discovered node returns an empty list.
    type: str
    required: true
  iface:
    description:
    - Exact interface name. Without a type filter, reads native details, including loopback and interfaces hidden
      from the list.
    - With a type filter, returns only interfaces admitted by that native filter. Generated SDN vnets and fabrics
      retain their list observations.
    type: str
  type:
    description: Native server-side type filter. Omission lists interfaces excluding loopback. Available filters
      depend on the installed PVE 9 package.
    type: str
    choices:
    - bridge
    - bond
    - eth
    - alias
    - vlan
    - OVSBridge
    - OVSBond
    - OVSPort
    - OVSIntPort
    - vnet
    - fabric
    - any_bridge
    - any_local_bridge
    - include_sdn
extends_documentation_fragment:
- ansible.proxmox.proxmox_base
- ansible.proxmox.proxmox_https_options
attributes:
  check_mode:
    support: full
    description: Retrieves current observations without writes.
notes:
- Requires Proxmox VE 9 and Administrator propagated on /nodes/{node}.
- The native list endpoint additionally filters bridge visibility by SDN access permissions. Selected unfiltered
  reads follow the native detail endpoint permissions.
- Permission and API failures are errors. Only the native interface-does-not-exist response is translated into an
  empty unfiltered selection.
- Effective configuration can come from /etc/network/interfaces.new. The active and exists observations do not prove
  pending changes were applied.
- changes is the native node-wide pending diff, regardless of selection. Empty diff does not establish whether an
  identical pending file exists.
"""

EXAMPLES = r"""
- name: Independently inspect staged bridge configuration
  ansible.proxmox.proxmox_node_network_info:
    api_host: pve.example.com
    api_token_id: ansible@pve!automation
    api_token_secret: "{{ vault_proxmox_token_secret }}"
    node: pve01
    iface: vmbr100
  register: network_info

- name: Read Linux bonds
  ansible.proxmox.proxmox_node_network_info:
    api_host: pve.example.com
    api_token_id: ansible@pve!automation
    api_token_secret: "{{ vault_proxmox_token_secret }}"
    node: pve01
    type: bond
"""

RETURN = r"""
interfaces:
  description:
  - Native effective configuration; additional native fields may be included.
  - The active and exists observations do not prove pending configuration was applied.
  - 'Native key C(bond-primary) (str): Primary Linux bond slave. Use bracket notation to access it.'
  - 'Native key C(vlan-raw-device) (str): VLAN parent. Use bracket notation to access it.'
  - 'Native key C(vlan-id) (int): VLAN identifier. Use bracket notation to access it.'
  - 'Native key C(vrf-readonly) (bool): Whether an SDN fabric prevents VRF assignment; detail reads only. Use bracket
    notation to access it.'
  - 'Native key C(ip-forward) (bool): Explicit IPv4 forwarding setting. Use bracket notation to access it.'
  type: list
  returned: always
  elements: dict
  contains:
    iface:
      description: Native interface identifier. Fabric observations use logical fabric IDs, rather than kernel link names.
      type: str
      returned: when provided by the server
    type:
      description: Native interface type.
      type: str
      returned: when provided by the server
    active:
      description: Native active-link observation, not proof that pending changes were applied.
      type: bool
      returned: when provided by the server
    exists:
      description: Physical-device existence, independent of a configuration stanza.
      type: bool
      returned: when provided by the server
    priority:
      description: Native stanza ordering.
      type: int
      returned: when provided by the server
    method:
      description: IPv4 configuration method.
      type: str
      returned: when provided by the server
    method6:
      description: IPv6 configuration method.
      type: str
      returned: when provided by the server
    families:
      description: Configured address families.
      type: list
      returned: when provided by the server
      elements: str
    address:
      description: IPv4 address.
      type: str
      returned: when provided by the server
    netmask:
      description: IPv4 mask or prefix as returned by the server.
      type: str
      returned: when provided by the server
    cidr:
      description: IPv4 address and prefix.
      type: str
      returned: when provided by the server
    gateway:
      description: IPv4 default gateway.
      type: str
      returned: when provided by the server
    address6:
      description: IPv6 address.
      type: str
      returned: when provided by the server
    netmask6:
      description: IPv6 prefix length.
      type: int
      returned: when provided by the server
    cidr6:
      description: IPv6 address and prefix.
      type: str
      returned: when provided by the server
    gateway6:
      description: IPv6 default gateway.
      type: str
      returned: when provided by the server
    bridge_ports:
      description: Whitespace-separated Linux bridge ports.
      type: str
      returned: when provided by the server
    bridge_vlan_aware:
      description: Native Linux bridge VLAN filtering flag.
      type: bool
      returned: when provided by the server
    bridge_vids:
      description: Allowed VLAN identifiers and ranges.
      type: str
      returned: when provided by the server
    bridge_stp:
      description: Observed STP setting; not writable through this API.
      type: str
      returned: when provided by the server
    slaves:
      description: Whitespace-separated Linux bond slaves.
      type: str
      returned: when provided by the server
    bond_mode:
      description: Linux or OVS bond mode.
      type: str
      returned: when provided by the server
    bond_xmit_hash_policy:
      description: Linux bond transmit hash policy.
      type: str
      returned: when provided by the server
    mtu:
      description: Native MTU.
      type: int
      returned: when provided by the server
    autostart:
      description: Native start-on-boot observation.
      type: bool
      returned: when provided by the server
    comments:
      description: Combined native interface comment.
      type: str
      returned: when provided by the server
    vrf:
      description: VRF master.
      type: str
      returned: when provided by the server
    ovs_ports:
      description: Whitespace-separated OVS bridge ports.
      type: str
      returned: when provided by the server
    ovs_bonds:
      description: Whitespace-separated OVS bond slaves.
      type: str
      returned: when provided by the server
    ovs_tag:
      description: OVS VLAN tag.
      type: int
      returned: when provided by the server
    ovs_bridge:
      description: OVS parent bridge.
      type: str
      returned: when provided by the server
    ovs_options:
      description: Additional native OVS options.
      type: str
      returned: when provided by the server
    altnames:
      description: Alternative interface names.
      type: list
      returned: when provided by the server
      elements: str
changes:
  description: Native node-wide pending configuration diff; empty when the server reports no diff.
  type: str
  returned: always
"""

import re
from urllib.parse import quote

from ansible.module_utils.basic import AnsibleModule

from ansible_collections.ansible.proxmox.plugins.module_utils.proxmox import (
    proxmox_argument_spec,
    proxmox_mutually_exclusive,
    proxmox_required_together,
)
from ansible_collections.ansible.proxmox.plugins.module_utils.proxmox_info import ProxmoxInfoModule
from ansible_collections.ansible.proxmox.plugins.module_utils.proxmox_node_network import ProxmoxNodeNetworkClient


class ProxmoxNodeNetworkInfoModule(ProxmoxInfoModule):
    """Read the native network list and optionally select an exact interface."""

    result_key = "interfaces"

    def __init__(self, module, client=None):
        super().__init__(module, client if client is not None else ProxmoxNodeNetworkClient(module))

    def prepare_result(self, changed, resource=None, **values):
        values["changes"] = getattr(self, "_changes", "")
        return super().prepare_result(changed, resource, **values)

    def get_info(self):
        params = self.module.params
        node = params["node"]
        if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]*", node) is None:
            self.module.fail_json(msg="node must be a nonempty node name without path separators.")
        iface = params.get("iface")
        if iface is not None and (not 2 <= len(iface) <= 20 or re.fullmatch(r"[a-zA-Z]\w{1,20}([:.]\d+)?", iface, flags=re.ASCII) is None):
            self.module.fail_json(msg="iface must be a valid interface name.")
        self.client.validate_pve_permissions(self.api, "/nodes/{0}".format(node))
        nodes = self.call_api("Listing Proxmox nodes", self.api.get, "nodes")
        if not isinstance(nodes, list) or any(not isinstance(entry, dict) or not isinstance(entry.get("node"), str) or not entry["node"] for entry in nodes):
            return self.client.fail_request("Node discovery returned an invalid node list.")
        if not self.validate_proxmox_resource_exist("node", node, lambda: nodes, resource_key="node", fail_on_missing=False):
            return []
        parameters = {"type": params["type"]} if params.get("type") is not None else {}
        endpoint = "nodes/{0}/network".format(quote(node, safe=""))
        response = self.call_api("Reading effective network configuration", self.client.get_response, endpoint, **parameters)
        records = self._validate_response(response)
        if iface is None:
            return records
        selected = next((entry for entry in records if entry["iface"] == iface), None)
        if selected is not None and selected["type"] in ("vnet", "fabric"):
            return [selected]
        if params.get("type") is not None and selected is None:
            return []
        return self._read_interface(endpoint, iface)

    def _read_interface(self, endpoint, iface):
        try:
            detail = self.api.get("{0}/{1}".format(endpoint, quote(iface, safe="")))
        except Exception as exception:
            errors = getattr(exception, "errors", None)
            if self.client.exception_status(exception) == 400 and isinstance(errors, dict) and errors.get("iface") == "interface does not exist":
                return []
            return self.client.fail_request("Reading interface configuration", exception)
        if not isinstance(detail, dict) or not isinstance(detail.get("type"), str) or not detail["type"] or detail.get("iface", iface) != iface:
            return self.client.fail_request("Network API returned invalid interface details.")
        return [dict(detail, iface=iface)]

    def _validate_response(self, response):
        records = response.get("data")
        self._changes = response.get("changes", "")
        if not isinstance(self._changes, str):
            return self.client.fail_request("Network API returned invalid pending changes.")
        if not isinstance(records, list) or any(not isinstance(entry, dict) or not isinstance(entry.get("iface"), str) or not entry["iface"]
                                                or not isinstance(entry.get("type"), str) or not entry["type"] for entry in records):
            return self.client.fail_request("Network API returned an invalid interface list.")
        if len({entry["iface"] for entry in records}) != len(records):
            return self.client.fail_request("Network API returned duplicate interface names.")
        return records


def main():
    module = AnsibleModule(
        argument_spec=proxmox_argument_spec({
            "node": {"type": "str", "required": True}, "iface": {"type": "str"},
            "type": {"type": "str", "choices": [
                "bridge", "bond", "eth", "alias", "vlan", "OVSBridge", "OVSBond", "OVSPort", "OVSIntPort", "vnet",
                "fabric", "any_bridge", "any_local_bridge", "include_sdn",
            ]},
        }),
        supports_check_mode=True,
        required_together=proxmox_required_together(),
        mutually_exclusive=proxmox_mutually_exclusive(),
    )
    ProxmoxNodeNetworkInfoModule(module).execute()


if __name__ == "__main__":
    main()
