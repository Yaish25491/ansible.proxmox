#!/usr/bin/python
# Copyright (c) Ansible Project
# GNU General Public License v3.0+ (see LICENSES/GPL-3.0-or-later.txt or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import absolute_import, division, print_function

__metaclass__ = type

DOCUMENTATION = r"""
module: proxmox_node_network_sdn_fixture
short_description: Prepare owned SDN observations in a disposable single-node cluster
description:
- Role-local support for populated vnet and fabric information tests.
- Acquires the native SDN lock only without pending changes and retains it through cleanup.
- Activation reloads the cluster, so only a designated disposable single-node cluster is admitted.
version_added: 1.0.0
options:
  node:
    description: The sole node in the designated disposable cluster.
    type: str
    required: true
  zone:
    description: Generated zone identifier with nz followed by five digits.
    type: str
    required: true
  vnet:
    description: Generated vnet identifier with nv followed by five digits.
    type: str
    required: true
  fabric:
    description: Generated fabric identifier with nf followed by five digits.
    type: str
    required: true
  marker:
    description: Ownership alias for the test vnet.
    type: str
    required: true
  allow_reload:
    description: Explicit disposable-cluster activation authorization with independent recovery access.
    type: bool
    default: false
  operation:
    description: Fixture operation, separate from the public network module's API.
    type: str
    required: true
    choices: [acquire, present, absent, activate, release]
  resource:
    description: Owned fixture kind for present or absent.
    type: str
    choices: [zone, vnet, fabric, fabric_node]
  lock_token:
    description: Native SDN lock token returned by acquire; hide tasks that acquire or consume it.
    type: str
    no_log: true
extends_documentation_fragment:
- ansible.proxmox.proxmox_base
- ansible.proxmox.proxmox_https_options
- ansible.proxmox.proxmox_task
"""

EXAMPLES = r"""
- name: Acquire the clean disposable cluster for owned SDN fixtures
  proxmox_node_network_sdn_fixture:
    node: pve-test
    zone: nz18000
    vnet: nv18000
    fabric: nf18000
    marker: Ansible owned network 18000-28000
    allow_reload: true
    operation: acquire
  register: sdn_lock
  no_log: true
"""

RETURN = r"""
fixture:
  description: Observed fixture configuration, when applicable.
  type: dict
  returned: always
lock_token:
  description: Native lock token for subsequent operations; keep the acquiring task under no_log.
  type: str
  returned: after acquire
"""

import re
from urllib.parse import quote

from ansible.module_utils.basic import AnsibleModule

from ansible_collections.ansible.proxmox.plugins.module_utils.proxmox import (
    proxmox_mutually_exclusive,
    proxmox_required_together,
    proxmox_task_argument_spec,
)
from ansible_collections.ansible.proxmox.plugins.module_utils.proxmox_base import ProxmoxBase
from ansible_collections.ansible.proxmox.plugins.module_utils.proxmox_task import ProxmoxTask


class SDNFixture(ProxmoxBase):
    """Manage only generated fixtures while holding the native global SDN lock."""

    result_key = "fixture"

    def _validate_scope(self):
        params = self.module.params
        if not params["allow_reload"] or not params["marker"].startswith("Ansible owned network "):
            self.client.fail_request("SDN fixture activation requires explicit disposable-cluster authorization and ownership.")
        for key, prefix in (("zone", "nz"), ("vnet", "nv"), ("fabric", "nf")):
            if re.fullmatch(prefix + r"[0-9]{5}", params[key], flags=re.ASCII) is None:
                self.client.fail_request("Refusing a non-generated SDN fixture identifier.")
        self.client.validate_pve_permissions(self.api, "/")
        nodes = self.call_api("Checking disposable SDN cluster", self.api.get, "nodes")
        if not isinstance(nodes, list) or len(nodes) != 1 or not isinstance(nodes[0], dict) or nodes[0].get("node") != params["node"]:
            self.client.fail_request("SDN activation is cluster-wide; this fixture requires a disposable single-node cluster.")
        if params["operation"] != "acquire" and not params.get("lock_token"):
            self.client.fail_request("The native SDN lock token is required for fixture mutations.")

    def _definition(self, kind):
        params = self.module.params
        definitions = {
            "zone": ("cluster/sdn/zones", "zone", params["zone"], {"type": "simple", "nodes": params["node"]}),
            "vnet": ("cluster/sdn/vnets", "vnet", params["vnet"], {"zone": params["zone"], "alias": params["marker"]}),
            "fabric": ("cluster/sdn/fabrics/fabric", "id", params["fabric"], {"protocol": "openfabric", "ip_prefix": "198.18.47.0/24"}),
            "fabric_node": ("cluster/sdn/fabrics/node/" + quote(params["fabric"], safe=""), "node_id", params["node"],
                            {"protocol": "openfabric", "ip": "198.18.47.1"}),
        }
        return definitions[kind]

    def _read(self, kind):
        if kind == "fabric_node" and self._read("fabric") is None:
            return None
        collection, key, identifier, _expected = self._definition(kind)
        entries = self.call_api("Listing owned SDN fixture candidates", self.api.get, collection)
        if not isinstance(entries, list) or any(not isinstance(entry, dict) or not isinstance(entry.get(key), str) or not entry[key] for entry in entries):
            return self.client.fail_request("SDN fixture discovery returned an invalid list.")
        if not any(entry.get(key) == identifier for entry in entries):
            return None
        return self.call_api("Reading owned SDN fixture", self.api.get, collection + "/" + quote(identifier, safe=""))

    def _owned(self, kind, current):
        if not isinstance(current, dict):
            return False
        expected = self._definition(kind)[3]
        for key, value in expected.items():
            actual = current.get(key)
            if key == "nodes":
                actual = ",".join(sorted(actual)) if isinstance(actual, (dict, list)) else actual
            if actual != value:
                return False
        return True

    def _resource_operation(self, operation):
        kind = self.module.params["resource"]
        current = self._read(kind)
        collection, key, identifier, expected = self._definition(kind)
        token = {"lock-token": self.module.params["lock_token"]}
        if operation == "present":
            if current is not None:
                return self.client.fail_request("Refusing to claim an existing SDN fixture.")
            parameters = dict(expected, **token)
            parameters[key] = identifier
            self.call_mutation("Creating owned SDN fixture", self.api.post, collection, **parameters)
            current = self._read(kind)
            if not self._owned(kind, current):
                return self.client.fail_request("Created SDN fixture failed independent ownership verification.")
            return self.exit(True, current)
        if current is None:
            return self.exit(False, None)
        if not self._owned(kind, current):
            return self.client.fail_request("Refusing to remove an SDN fixture with changed ownership attributes.")
        self.call_mutation("Removing owned SDN fixture", self.api.delete, collection + "/" + quote(identifier, safe=""), **token)
        if self._read(kind) is not None:
            return self.client.fail_request("Removed SDN fixture is still present.")
        self.exit(True, None)

    def execute(self):
        self._validate_scope()
        operation = self.module.params["operation"]
        if self.module.check_mode:
            return self.exit(False, None)
        if operation == "acquire":
            if any(self._read(kind) is not None for kind in ("zone", "vnet", "fabric")):
                return self.client.fail_request("An SDN fixture identifier already exists; nothing was claimed.")
            token = self.call_mutation("Acquiring clean SDN fixture lock", self.api.post, "cluster/sdn/lock", **{"allow-pending": 0})
            return self.exit(True, None, lock_token=token)
        if operation == "activate":
            upid = self.call_mutation("Activating owned SDN fixture changes", self.api.put, "cluster/sdn",
                                      **{"lock-token": self.module.params["lock_token"], "release-lock": 0})
            ProxmoxTask(self.module, client=self.client).wait_for_task(upid, include_log_on_failure=True)
            return self.exit(True, None)
        if operation == "release":
            self.call_mutation("Releasing owned SDN fixture lock", self.api.delete, "cluster/sdn/lock",
                               **{"lock-token": self.module.params["lock_token"]})
            return self.exit(True, None)
        self._resource_operation(operation)


def main():
    module = AnsibleModule(
        argument_spec=proxmox_task_argument_spec({
            "node": {"type": "str", "required": True}, "zone": {"type": "str", "required": True},
            "vnet": {"type": "str", "required": True}, "fabric": {"type": "str", "required": True},
            "marker": {"type": "str", "required": True}, "allow_reload": {"type": "bool", "default": False},
            "lock_token": {"type": "str", "no_log": True},
            "operation": {"type": "str", "required": True, "choices": ["acquire", "present", "absent", "activate", "release"]},
            "resource": {"type": "str", "choices": ["zone", "vnet", "fabric", "fabric_node"]},
        }),
        required_if=[["operation", "present", ["resource"]], ["operation", "absent", ["resource"]]],
        supports_check_mode=True,
        required_together=proxmox_required_together(),
        mutually_exclusive=proxmox_mutually_exclusive(),
    )
    SDNFixture(module).execute()


if __name__ == "__main__":
    main()
