# Copyright (c) Ansible Project
# GNU General Public License v3.0+ (see LICENSES/GPL-3.0-or-later.txt or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

import importlib.metadata
import json
from pathlib import Path
import re
import sys

import ansible
from ansible.release import __version__

from ansible.errors import AnsibleActionFail
from ansible.plugins.action import ActionBase
from ansible.plugins.loader import module_loader


class ActionModule(ActionBase):
    """Stage the checkout under test rather than an installed collection copy."""

    def run(self, tmp=None, task_vars=None):
        super().run(tmp, task_vars)
        context = module_loader.find_plugin_with_context("ansible.proxmox.proxmox_node_network")
        if not context.resolved:
            raise AnsibleActionFail("Cannot locate the current collection for guest integration.")
        requirement = "ansible-core==" + __version__
        # ansible-test shadows installed metadata with a synthetic distribution lacking direct_url.json.
        installed = str(Path(ansible.__file__).resolve().parents[1])
        distribution = next((item for item in importlib.metadata.distributions(name="ansible-core", path=[installed])
                             if item.version == __version__), None)
        if distribution is None:
            raise AnsibleActionFail("Cannot locate the active Ansible-core distribution for guest integration.")
        direct = distribution.read_text("direct_url.json")
        if direct:
            source = json.loads(direct)
            commit = source.get("vcs_info", {}).get("commit_id", "")
            if source.get("url") in ("https://github.com/ansible/ansible", "https://github.com/ansible/ansible.git") and re.fullmatch(r"[a-f0-9]{40}", commit):
                requirement = "ansible-core @ git+https://github.com/ansible/ansible.git@" + commit
        args = dict(self._task.args, collection_root=str(Path(context.plugin_resolved_path).parents[2]),
                    controller_requirement=requirement, controller_python="{0.major}.{0.minor}".format(sys.version_info))
        return self._execute_module(module_name="proxmox_node_network_guest_fixture", module_args=args,
                                    task_vars=task_vars, tmp=tmp)
