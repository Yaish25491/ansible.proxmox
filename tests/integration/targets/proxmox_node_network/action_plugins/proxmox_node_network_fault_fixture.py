# Copyright (c) Ansible Project
# GNU General Public License v3.0+ (see LICENSES/GPL-3.0-or-later.txt or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

from ansible.errors import AnsibleActionFail
from ansible.plugins.action import ActionBase
from ansible.plugins.loader import module_loader


class ActionModule(ActionBase):
    """Locate the production source for this controller-local integration helper."""

    def run(self, tmp=None, task_vars=None):
        super().run(tmp, task_vars)
        context = module_loader.find_plugin_with_context("ansible.proxmox.proxmox_node_network")
        if not context.resolved:
            raise AnsibleActionFail("Cannot locate the production network module for fault integration.")
        args = dict(self._task.args, production_module_path=context.plugin_resolved_path)
        return self._execute_module(module_name="proxmox_node_network_fault_fixture", module_args=args,
                                    task_vars=task_vars, tmp=tmp)
