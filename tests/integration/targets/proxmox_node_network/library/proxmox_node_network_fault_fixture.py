#!/usr/bin/python
# Copyright: (c) 2026, Ansible Proxmox Collection contributors
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import absolute_import, division, print_function

__metaclass__ = type

DOCUMENTATION = r"""
module: proxmox_node_network_fault_fixture
short_description: Inject bounded network integration faults on an owned bridge
description:
- Runs the production network handler with the shared authenticated client.
- Only a comment update on the checked owned bridge can reach the real API.
- Reload responses and task failures are injected; no real node-wide request is sent.
version_added: 1.0.0
options:
  node:
    description: Integration node.
    type: str
    required: true
  iface:
    description: Existing owned bridge with a generated five-digit suffix.
    type: str
    required: true
  owned_ifaces:
    description: Fixture identifiers checked unused by preparation.
    type: list
    elements: str
    required: true
  marker:
    description: Ownership comment used by this invocation.
    type: str
    required: true
  fault:
    description: Fault injected at the API boundary.
    type: str
    required: true
    choices: [reject_write, ignore_write, readback_error, ignore_delete, task_failed, task_timeout, invalid_task]
  production_module_path:
    description: Production source located by the role-local action plugin; controller-local integration only.
    type: path
    required: true
extends_documentation_fragment:
- ansible.proxmox.proxmox_base
- ansible.proxmox.proxmox_https_options
- ansible.proxmox.proxmox_task
"""

EXAMPLES = r"""
- name: Exercise a readback failure after an owned comment update
  proxmox_node_network_fault_fixture:
    node: pve01
    iface: vmbr18000
    owned_ifaces: [vmbr18000]
    marker: Ansible owned network 18000-28000
    fault: readback_error
  register: injected_failure
  ignore_errors: true
"""

RETURN = r"""
interface:
  description: The production handler's interface result, when successful.
  returned: on success
  type: dict
"""

import importlib.util
import re
from pathlib import Path
from urllib.parse import quote

from ansible.module_utils.basic import AnsibleModule

from ansible_collections.ansible.proxmox.plugins.module_utils.proxmox import (
    ProxmoxClient,
    proxmox_mutually_exclusive,
    proxmox_required_together,
    proxmox_task_argument_spec,
)
from ansible_collections.ansible.proxmox.plugins.module_utils.proxmox_resource import ProxmoxResourceModule
from ansible_collections.ansible.proxmox.plugins.module_utils.proxmox_task import ProxmoxTask


class InjectedFault(Exception):
    """A deterministic failure at the production API boundary."""


class TaskFixture:
    """Only the synthetic UPID can be polled; no real task is contacted."""

    def __init__(self, api):
        self.api = api

    def tasks(self, upid):
        if upid != self.api.upid:
            raise InjectedFault("Refusing a task outside the injected fixture.")
        return self

    @property
    def status(self):
        return self

    @property
    def log(self):
        return self

    def get(self, **parameters):
        if parameters:
            return [{"t": "Injected integration task failure"}]
        if self.api.fault == "task_timeout":
            return {"status": "running"}
        return {"status": "stopped", "exitstatus": "ERROR: injected integration task failure"}


class FaultAPI:
    """Forward reads and one bounded comment write; intercept all other mutations."""

    def __init__(self, module, client, api):
        self.module, self.client, self.real = module, client, api
        self.fault = module.params["fault"]
        self.root = "nodes/{0}/network".format(quote(module.params["node"], safe=""))
        self.path = self.root + "/" + quote(module.params["iface"], safe="")
        self.upid = "UPID:{0}:00000000:00000000:00000000:srvreload:network:root@pam:".format(module.params["node"])
        self.written = False
        self.real_response = client.get_response

    def __getattr__(self, name):
        return getattr(self.real, name)

    def __call__(self, path):
        return self.real(path)

    def get(self, path, **parameters):
        return self.real.get(path, **parameters)

    def response(self, path, **parameters):
        if self.written and self.fault == "readback_error":
            raise InjectedFault("Injected integration readback failure after a completed write.")
        return self.real_response(path, **parameters)

    def nodes(self, node):
        if node != self.module.params["node"] or not self.fault.startswith("task_"):
            raise InjectedFault("Refusing a node outside the injected task fixture.")
        return TaskFixture(self)

    def post(self, path, **parameters):
        raise InjectedFault("Fixture creation must use the normal production module.")

    def put(self, path, **parameters):
        if path == self.root:
            if self.fault in ("task_failed", "task_timeout"):
                return self.upid
            if self.fault == "invalid_task":
                return "injected-invalid-upid"
            raise InjectedFault("Refusing a node-wide write outside the injected task fixture.")
        if path != self.path or parameters.get("comments") != self.module.params["marker"] + " updated":
            raise InjectedFault("Refusing a write outside the owned comment fixture.")
        if self.fault == "reject_write":
            raise InjectedFault("Injected integration rejection before writing.")
        if self.fault == "ignore_write":
            return None
        if self.fault != "readback_error":
            raise InjectedFault("Refusing an unexpected fixture mutation.")
        result = self.real.put(path, **parameters)
        self.written = True
        return result

    def delete(self, path, **parameters):
        if self.fault == "ignore_delete" and path == self.path and not parameters:
            return None
        raise InjectedFault("Refusing deletion outside the injected ignored-delete fixture.")


def load_handler(path):
    """Load the real module without copying resource logic into the fixture."""
    source = Path(path)
    if source.name != "proxmox_node_network.py" or source.parent.name != "modules":
        raise ValueError("Expected the production network module source.")
    spec = importlib.util.spec_from_file_location("network_fixture_production", str(source))
    production = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(production)
    if production.ProxmoxResourceModule is not ProxmoxResourceModule or production.ProxmoxTask is not ProxmoxTask:
        raise ValueError("The fixture must use the production lifecycle and task framework.")
    return production.ProxmoxNodeNetworkModule


def run_fixture(module, client=None):
    """Check real ownership before enabling the bounded fault adapter."""
    params = module.params
    iface = params["iface"]
    client = client or ProxmoxClient(module)
    if (iface not in params["owned_ifaces"] or re.fullmatch(r"vmbr[0-9]{5}", iface, flags=re.ASCII) is None
            or not params["marker"].startswith("Ansible owned network ")):
        return client.fail_request("Refusing a bridge outside the generated owned fixture set.")
    api = client.api
    subject = load_handler(params["production_module_path"])(module, client)
    current = subject.call_api("Checking fault fixture ownership", api.get,
                               "nodes/{0}/network/{1}".format(quote(params["node"], safe=""), quote(iface, safe="")))
    comment = current.get("comments") if isinstance(current, dict) else None
    if not isinstance(comment, str) or current.get("type") != "bridge" or comment.strip() != params["marker"]:
        return client.fail_request("Fault fixture ownership comment or interface type does not match.")
    adapter = FaultAPI(module, client, api)
    client._api = adapter
    client.get_response = adapter.response
    params.update(state="present", reset=[], comments=params["marker"] + " updated")
    if params["fault"] == "ignore_delete":
        params["state"] = "absent"
    if params["fault"] in ("task_failed", "task_timeout", "invalid_task"):
        params.update(state="applied", iface=None, comments=None, force=True, task_timeout=1)
    subject.execute()


def main():
    module = AnsibleModule(
        argument_spec=proxmox_task_argument_spec({
            "node": {"type": "str", "required": True}, "iface": {"type": "str", "required": True},
            "owned_ifaces": {"type": "list", "elements": "str", "required": True},
            "marker": {"type": "str", "required": True},
            "production_module_path": {"type": "path", "required": True},
            "fault": {"type": "str", "required": True, "choices": [
                "reject_write", "ignore_write", "readback_error", "ignore_delete", "task_failed", "task_timeout", "invalid_task",
            ]},
        }),
        supports_check_mode=True,
        required_together=proxmox_required_together(),
        mutually_exclusive=proxmox_mutually_exclusive(),
    )
    run_fixture(module)


if __name__ == "__main__":
    main()
