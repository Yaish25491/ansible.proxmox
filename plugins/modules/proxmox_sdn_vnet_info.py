#!/usr/bin/python
# Copyright: (c) 2026, Ansible Proxmox Collection contributors
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import absolute_import, division, print_function

__metaclass__ = type

DOCUMENTATION = r"""
---
module: proxmox_sdn_vnet_info
short_description: Retrieve Proxmox SDN VNet information
description:
  - List all accessible VNets or retrieve the configuration of one VNet.
  - A missing requested VNet returns an empty list.
  - O(running) and O(pending) select API configuration views, not status filters.
version_added: "1.0.0"
options:
  vnet:
    description: VNet ID. Omit to list all accessible VNets.
    type: str
  running:
    description: Show the applied configuration instead of the saved configuration.
    type: bool
  pending:
    description: Show pending changes relative to the running configuration; takes precedence over O(running).
    type: bool
extends_documentation_fragment:
  - ansible.proxmox.proxmox_base
  - ansible.proxmox.proxmox_https_options
attributes:
  check_mode:
    support: full
    description: Only reads VNet information.
notes:
  - The API requires C(SDN.Audit) or C(SDN.Allocate) on each VNet to return its configuration.
seealso:
  - module: ansible.proxmox.proxmox_sdn_vnet
"""

EXAMPLES = r"""
- name: List VNets
  ansible.proxmox.proxmox_sdn_vnet_info:
    api_host: pve.example.com
    api_token_id: ansible@pve!automation
    api_token_secret: "{{ vault_proxmox_token_secret }}"

- name: Read one VNet
  ansible.proxmox.proxmox_sdn_vnet_info:
    api_host: pve.example.com
    api_token_id: ansible@pve!automation
    api_token_secret: "{{ vault_proxmox_token_secret }}"
    vnet: prodnet
"""

RETURN = r"""
vnets:
  description: Accessible VNets, or a one-item list for the requested VNet; empty if it does not exist.
  returned: always
  type: list
  elements: dict
  contains:
    alias:
      description: Display alias of the VNet.
      type: str
      returned: when configured
      sample: Production
    digest:
      description: Current configuration digest.
      type: str
      returned: when supplied by the API
      sample: 4503f0d3a1ab3f3afdb32c48a9a1a98a667d3bd3
    tag:
      description: VLAN tag or VXLAN VNI assigned to the VNet.
      type: int
      returned: when configured
      sample: 1000
    type:
      description: VNet API type, always C(vnet).
      type: str
      returned: for each VNet
      sample: vnet
    vnet:
      description: VNet ID.
      type: str
      returned: for each VNet
      sample: prodnet
    zone:
      description: Zone containing the VNet.
      type: str
      returned: when supplied by the API
      sample: evpn2
"""

import re

from ansible.module_utils.basic import AnsibleModule

from ansible_collections.ansible.proxmox.plugins.module_utils.proxmox import (
    proxmox_argument_spec,
    proxmox_mutually_exclusive,
    proxmox_required_together,
)
from ansible_collections.ansible.proxmox.plugins.module_utils.proxmox_info import ProxmoxInfoModule


class ProxmoxSdnVnetInfoModule(ProxmoxInfoModule):
    """Retrieve SDN VNet configuration from the list or item API."""

    result_key = "vnets"

    def get_info(self):
        params = self.module.params
        vnet = params.get("vnet")
        if vnet is not None and re.fullmatch(r"[A-Za-z][A-Za-z0-9]{0,6}[A-Za-z0-9]", vnet) is None:
            self.module.fail_json(msg="vnet must be 2 to 8 alphanumeric characters and start with a letter.")
        query = {key: int(params[key]) for key in ("running", "pending") if params.get(key) is not None}
        endpoint = self.api.cluster.sdn.vnets
        vnets = self.call_api("Listing SDN VNets", endpoint.get, **query)
        if not isinstance(vnets, list) or any(not isinstance(item, dict) for item in vnets):
            self.client.fail_request("SDN VNets endpoint returned an unexpected response.")
        if vnet is not None:
            if not any(item.get("vnet") == vnet for item in vnets):
                return []
            result = self.call_api("Reading SDN VNet {0}".format(vnet), endpoint(vnet).get,
                                   return_none_on_404=True, **query)
            if result is None:
                return []
            if not isinstance(result, dict):
                self.client.fail_request("SDN VNet endpoint returned an unexpected response.")
            return [result]
        return vnets


def main():
    module = AnsibleModule(
        argument_spec=proxmox_argument_spec({
            "vnet": {"type": "str"},
            "running": {"type": "bool"},
            "pending": {"type": "bool"},
        }),
        supports_check_mode=True,
        required_together=proxmox_required_together(),
        mutually_exclusive=proxmox_mutually_exclusive(),
    )
    ProxmoxSdnVnetInfoModule(module).execute_info_module()


if __name__ == "__main__":
    main()
