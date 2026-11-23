#!/usr/bin/python
# Copyright (c) Ansible Project
# GNU General Public License v3.0+ (see LICENSES/GPL-3.0-or-later.txt or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import absolute_import, division, print_function

__metaclass__ = type

DOCUMENTATION = r"""
module: proxmox_node_network_guest_fixture
short_description: Prepare and inspect only an owned isolated network test guest
description:
- Controller-local support for the paired network integration target.
- Public VM modules create, power and remove the guest; this helper handles its media, image import and guest-agent transport.
- Never executes a command on the hosting node or writes its network configuration.
version_added: 1.0.0
options:
  node:
    description: Hosting Proxmox node.
    type: str
    required: true
  vmid:
    description: Generated five-digit identifier checked unused by preparation.
    type: int
    required: true
  name:
    description: Generated ownership name containing both integration identifiers.
    type: str
    required: true
  storage:
    description: Storage for the guest disk.
    type: str
    required: true
  media_storage:
    description: File storage supporting import and ISO content.
    type: str
    required: true
  operation:
    description: Bounded fixture operation.
    type: str
    required: true
    choices: [preflight, download, seed, configure, agent, stage, install, tests, status, collect, cleanup, verify]
  workspace:
    description: Controller temporary directory created by this role.
    type: path
  python_path:
    description: Temporary controller Python dependency directory for ISO creation.
    type: path
  collection_root:
    description: Current collection located by the role-local action plugin.
    type: path
  controller_requirement:
    description: Exact controller Ansible-core version or official source revision, located by the action plugin.
    type: str
  controller_python:
    description: Controller Python major and minor version, located by the action plugin.
    type: str
  user_data:
    description: Cloud-init data for this new guest; never contains the hosting API credentials.
    type: str
  image_url:
    description: HTTPS Debian cloud image URL.
    type: str
  image_checksum:
    description: Expected SHA512 from the Debian checksum manifest.
    type: str
  phase:
    description: Guest Ansible phase to inspect.
    type: str
    choices: [install, tests]
extends_documentation_fragment:
- ansible.proxmox.proxmox_base
- ansible.proxmox.proxmox_https_options
- ansible.proxmox.proxmox_task
"""

EXAMPLES = r"""
- name: Check only the generated VM namespace and media
  proxmox_node_network_guest_fixture:
    node: pve01
    vmid: 18000
    name: ansible-netenv-18000-28000
    storage: local-lvm
    media_storage: local
    operation: preflight
"""

RETURN = r"""
guest:
  description: Bounded fixture status.
  type: dict
  returned: always
"""

import base64
import io
import json
from pathlib import Path
import re
import sys
import time
from urllib.parse import quote

from ansible.module_utils.basic import AnsibleModule
from ansible.module_utils.common.parameters import remove_values

from ansible_collections.ansible.proxmox.plugins.module_utils.proxmox import (
    proxmox_mutually_exclusive,
    proxmox_required_together,
    proxmox_task_argument_spec,
)
from ansible_collections.ansible.proxmox.plugins.module_utils.proxmox_base import ProxmoxBase
from ansible_collections.ansible.proxmox.plugins.module_utils.proxmox_task import ProxmoxTask


GUEST_ROOT = "/root/ansible-net-fixture"
GUEST_COLLECTION = GUEST_ROOT + "/ansible_collections/ansible/proxmox"
GUEST_FILES = GUEST_COLLECTION + "/tests/integration/targets/proxmox_node_network/files"


class GuestFixture(ProxmoxBase):
    """Keep every mutation within the generated VM and its new media namespace."""

    result_key = "guest"

    def _root(self):
        return "nodes/" + quote(self.module.params["node"], safe="")

    def _vm_path(self):
        return self._root() + "/qemu/" + str(self.module.params["vmid"])

    def _storage_path(self, storage):
        return self._root() + "/storage/" + quote(storage, safe="")

    def _volumes(self):
        params = self.module.params
        media = params["media_storage"] + ":"
        return [media + "import/" + params["name"] + ".qcow2", media + "iso/" + params["name"] + "-seed.iso"]

    def _guests(self):
        entries = self.call_api("Reading fixture VM namespace", self.api.get, self._root() + "/qemu")
        if not isinstance(entries, list) or any(not isinstance(entry, dict) for entry in entries):
            return self.client.fail_request("Invalid cluster guest discovery.")
        return [entry for entry in entries if str(entry.get("vmid")) == str(self.module.params["vmid"])]

    def _require_owned_vm(self):
        matches = self._guests()
        if len(matches) != 1 or matches[0].get("type", "qemu") != "qemu" or matches[0].get("name") != self.module.params["name"]:
            return self.client.fail_request("Refusing a VM outside this invocation's checked ownership namespace.")
        config = self.call_api("Checking fixture VM ownership", self.api.get, self._vm_path() + "/config")
        if not isinstance(config, dict) or config.get("name") != self.module.params["name"]:
            return self.client.fail_request("Fixture VM ownership changed.")
        return config

    def _require_absent_vm(self):
        nodes = self.call_api("Checking the cluster guest namespace", self.api.get, "nodes")
        if (not isinstance(nodes, list) or not nodes
                or any(not isinstance(node, dict) or not isinstance(node.get("node"), str) or not node["node"] for node in nodes)
                or self.module.params["node"] not in [node["node"] for node in nodes]):
            self.client.fail_request("Invalid cluster node discovery.")
        for node in nodes:
            for kind in ("qemu", "lxc"):
                path = "nodes/" + quote(node["node"], safe="") + "/" + kind
                entries = self.call_api("Checking VM and container identifiers before cleanup", self.api.get, path)
                if not isinstance(entries, list) or any(not isinstance(entry, dict) or not str(entry.get("vmid")).isascii()
                                                        or not str(entry.get("vmid")).isdecimal() for entry in entries):
                    self.client.fail_request("Invalid cluster guest discovery.")
                if any(str(entry["vmid"]) == str(self.module.params["vmid"]) for entry in entries):
                    self.client.fail_request("The VM identifier is occupied; refusing to clean or claim its media and volumes.")

    def _content(self, storage, **parameters):
        entries = self.call_api("Reading fixture storage", self.api.get, self._storage_path(storage) + "/content", **parameters)
        if not isinstance(entries, list) or any(not isinstance(entry, dict) or not isinstance(entry.get("volid"), str) for entry in entries):
            return self.client.fail_request("Invalid fixture storage discovery.")
        return entries

    def _allocated(self):
        return self._content(self.module.params["storage"], vmid=self.module.params["vmid"])

    def _wait(self, result):
        if isinstance(result, str) and result.startswith("UPID:"):
            ProxmoxTask(self.module, client=self.client).wait_for_task(result, include_log_on_failure=True)

    def preflight(self):
        self._require_absent_vm()
        if self._allocated():
            self.client.fail_request("The generated VMID already owns storage volumes; nothing was claimed.")
        existing = {entry["volid"] for entry in self._content(self.module.params["media_storage"])}
        if existing.intersection(self._volumes()):
            self.client.fail_request("A generated media name already exists; nothing was claimed.")
        status = self.call_api("Checking test guest capacity", self.api.get, self._root() + "/status")
        memory = status.get("memory", {}) if isinstance(status, dict) else {}
        if int(memory.get("available", memory.get("free", 0))) < 10 * 1024 ** 3:
            self.client.fail_request("The isolated test guest requires 8 GiB RAM plus hosting-node headroom.")
        for storage, required in ((self.module.params["storage"], ("images",)), (self.module.params["media_storage"], ("iso", "import"))):
            info = self.call_api("Checking fixture storage capacity", self.api.get, self._storage_path(storage) + "/status")
            if not isinstance(info, dict) or not info.get("active") or int(info.get("avail", 0)) < 2 * 1024 ** 3:
                self.client.fail_request("Fixture storage is inactive or has insufficient free space.")
            config = self.call_api("Checking fixture storage capabilities", self.api.get, "storage/" + quote(storage, safe=""))
            if any(kind not in config.get("content", "").split(",") for kind in required):
                self.client.fail_request("Fixture storage lacks a required content type.")
        return {"ready": True}

    def download(self):
        params = self.module.params
        if not params["image_url"].startswith("https://") or re.fullmatch(r"[a-f0-9]{128}", params["image_checksum"]) is None:
            self.client.fail_request("A verified HTTPS cloud image and SHA512 checksum are required.")
        if self._volumes()[0] in {entry["volid"] for entry in self._content(params["media_storage"])}:
            self.client.fail_request("Refusing to overwrite existing cloud media.")
        upid = self.call_mutation("Downloading owned test guest image", self.api.post, self._storage_path(params["media_storage"]) + "/download-url",
                                  url=params["image_url"], filename=params["name"] + ".qcow2", content="import",
                                  **{"checksum": params["image_checksum"], "checksum-algorithm": "sha512"})
        self._wait(upid)
        if self._volumes()[0] not in {entry["volid"] for entry in self._content(params["media_storage"])}:
            self.client.fail_request("Downloaded guest media was not found.")
        return {"image": self._volumes()[0]}

    def seed(self):
        params = self.module.params
        sys.path.insert(0, params["python_path"])
        import pycdlib  # pylint: disable=import-outside-toplevel
        if self._volumes()[1] in {entry["volid"] for entry in self._content(params["media_storage"])}:
            self.client.fail_request("Refusing to overwrite existing seed media.")
        path = Path(params["workspace"]) / (params["name"] + "-seed.iso")
        metadata = json.dumps({"instance-id": params["name"], "local-hostname": "pvenet" + str(params["vmid"])})
        iso = pycdlib.PyCdlib()
        iso.new(interchange_level=3, joliet=3, rock_ridge="1.09", vol_ident="CIDATA")
        try:
            for filename, value in (("user-data", params["user_data"]), ("meta-data", metadata)):
                data = value.encode()
                iso.add_fp(io.BytesIO(data), len(data), iso_path="/" + filename.replace("-", "").upper() + ".;1",
                           rr_name=filename, joliet_path="/" + filename)
            iso.write(str(path))
        finally:
            iso.close()
        with path.open("rb") as stream:
            self._wait(self.call_mutation(
                "Uploading owned cloud-init seed", self.api.post,
                self._storage_path(params["media_storage"]) + "/upload", content="iso", filename=stream))
        if self._volumes()[1] not in {entry["volid"] for entry in self._content(params["media_storage"])}:
            self.client.fail_request("Uploaded seed media was not found.")
        return {"seed": self._volumes()[1]}

    def configure(self):
        params = self.module.params
        config = self._require_owned_vm()
        if config.get("scsi0"):
            self.client.fail_request("Refusing to replace an existing guest disk.")
        result = self.call_mutation(
            "Importing the owned guest disk", self.api.post, self._vm_path() + "/config",
            scsi0=params["storage"] + ":0,import-from=" + self._volumes()[0],
            ide2=self._volumes()[1] + ",media=cdrom", agent="enabled=1")
        self._wait(result)
        self._wait(self.call_mutation(
            "Growing only the owned guest disk", self.api.put, self._vm_path() + "/resize", disk="scsi0", size="32G"))
        config = self._require_owned_vm()
        if not str(config.get("scsi0", "")).startswith(params["storage"] + ":vm-" + str(params["vmid"]) + "-"):
            self.client.fail_request("Imported disk did not remain in the owned VM namespace.")
        # Disk import can rewrite the boot order; set it only after import completes.
        self._wait(self.call_mutation("Setting the owned guest boot disk", self.api.put, self._vm_path() + "/config", boot="order=scsi0"))
        if self._require_owned_vm().get("boot") != "order=scsi0":
            self.client.fail_request("The owned guest boot order did not retain scsi0; refusing to start it.")
        return {"configured": True}

    def agent(self):
        try:
            self.api.post(self._vm_path() + "/agent/ping")
        except Exception as error:
            return {"ready": False, "error_type": type(error).__name__,
                    "error": remove_values(str(error), getattr(self.module, "no_log_values", set()))}
        if self.module.params["phase"] == "tests":
            status = self._exec_wait(["/usr/bin/uname", "-r"])
            return {"ready": status.get("out-data", "").strip().endswith("-pve")}
        return {"ready": True}

    def _exec(self, command, input_data=None):
        parameters = {"command": command}
        if input_data is not None:
            parameters["input-data"] = input_data
        result = self.call_mutation("Executing inside the owned guest", self.api.post, self._vm_path() + "/agent/exec", **parameters)
        if not isinstance(result, dict) or not isinstance(result.get("pid"), int):
            self.client.fail_request("Guest agent returned an invalid execution identifier.")
        return result["pid"]

    def _exec_wait(self, command):
        pid = self._exec(command)
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            status = self.call_api("Waiting for owned guest command", self.api.get, self._vm_path() + "/agent/exec-status", pid=pid)
            if status.get("exited"):
                if status.get("exitcode") != 0:
                    self.client.fail_request("Owned guest command failed.", guest_status=status)
                return status
            time.sleep(0.25)
        return self.client.fail_request("Owned guest command timed out.")

    def stage(self):
        params = self.module.params
        source = Path(params["collection_root"])
        if not (source / "plugins/modules/proxmox_node_network.py").is_file():
            self.client.fail_request("The current production collection source is required.")
        build = Path(params["workspace"]) / "build"
        build.mkdir(exist_ok=True)
        rc, _stdout, stderr = self.module.run_command(
            [sys.executable, "-m", "ansible.cli.galaxy", "collection", "build", str(source), "--output-path", str(build), "--force"])
        if rc:
            self.client.fail_request("Building the test guest's collection failed.", build_error=stderr[-1500:])
        archives = list(build.glob("ansible-proxmox-*.tar.gz"))
        if len(archives) != 1:
            self.client.fail_request("Expected one current collection archive.")
        self._exec_wait(["/usr/bin/mkdir", "-p", GUEST_ROOT])
        self.call_mutation("Staging the controller runtime selection", self.api.post, self._vm_path() + "/agent/file-write",
                           file=GUEST_ROOT + "/controller.json", content=json.dumps({
                               "guest_core_requirement": params["controller_requirement"], "guest_python_version": params["controller_python"],
                           }))
        data = archives[0].read_bytes()
        for index, start in enumerate(range(0, len(data), 40 * 1024)):
            content = base64.b64encode(data[start:start + 40 * 1024]).decode()
            self.call_mutation("Staging owned guest collection chunk", self.api.post, self._vm_path() + "/agent/file-write",
                               file=GUEST_ROOT + "/part-{0:05d}".format(index), content=content, encode=0)
        script = (
            "from pathlib import Path; import io,tarfile;"
            "p=Path('" + GUEST_ROOT + "');"
            "data=b''.join(f.read_bytes() for f in sorted(p.glob('part-*')));"
            "d=Path('" + GUEST_COLLECTION + "');d.mkdir(parents=True,exist_ok=True);"
            "t=tarfile.open(fileobj=io.BytesIO(data),mode='r:gz');t.extractall(d,filter='data');"
            "[f.unlink() for f in p.glob('part-*')]"
        )
        self._exec_wait(["/usr/bin/python3", "-c", script])
        return {"staged": True}

    def launch(self, phase):
        self._exec_wait(["/usr/bin/rm", "-f", GUEST_ROOT + "/" + phase + ".status.json", GUEST_ROOT + "/" + phase + ".log"])
        self._exec_wait(["/usr/bin/systemd-run", "--unit=ansible-net-" + phase, "--collect", "--no-block", "--property=User=root",
                         "/usr/bin/python3", GUEST_FILES + "/guest_runner.py", phase])
        return {"phase": phase, "started": True}

    def status(self):
        phase = self.module.params["phase"]
        try:
            result = self.api.get(self._vm_path() + "/agent/file-read", file=GUEST_ROOT + "/" + phase + ".status.json")
        except Exception as error:
            return {"exited": False, "error_type": type(error).__name__}
        try:
            status = json.loads(result["content"])
        except (KeyError, TypeError, ValueError):
            return self.client.fail_request("Guest phase returned invalid status data.")
        if not isinstance(status, dict) or not isinstance(status.get("exitcode"), int):
            return self.client.fail_request("Guest phase omitted its exit status.")
        return status

    def collect(self):
        phase = self.module.params["phase"]
        result = self.call_api("Collecting owned guest evidence", self.api.get, self._vm_path() + "/agent/file-read",
                               file=GUEST_ROOT + "/" + phase + ".log", count=16 * 1024 * 1024)
        return {"log": remove_values(result.get("content", ""), getattr(self.module, "no_log_values", set())),
                "truncated": bool(result.get("truncated"))}

    def cleanup(self):
        self._require_absent_vm()
        params = self.module.params
        media = self._volumes()
        candidates = [(params["media_storage"], entry["volid"]) for entry in self._content(params["media_storage"]) if entry["volid"] in media]
        for entry in self._allocated():
            volume = entry["volid"]
            if re.fullmatch(re.escape(params["storage"]) + ":vm-" + str(params["vmid"]) + r"-disk-[0-9]+", volume) is None:
                self.client.fail_request("An unexpected volume occupies the generated VM namespace; refusing its removal.")
            candidates.append((params["storage"], volume))
        failures = []
        tasks = []
        for storage, volume in candidates:
            self._require_absent_vm()
            try:
                result = self.api.delete(self._storage_path(storage) + "/content/" + quote(volume, safe=""))
                self.client.mark_changed()
                tasks.append(result)
            except Exception:
                failures.append(volume)
        for result in tasks:
            self._wait(result)
        if failures:
            self.client.fail_request("Some owned media or disk volumes could not be removed.", remaining=failures)
        return self.verify()

    def verify(self):
        self._require_absent_vm()
        remaining = [entry["volid"] for entry in self._content(self.module.params["media_storage"]) if entry["volid"] in self._volumes()]
        if remaining or self._allocated():
            self.client.fail_request("Owned guest media or volumes remain after cleanup.", remaining_media=remaining)
        return {"absent": True}

    def execute(self):
        params = self.module.params
        if re.fullmatch("ansible-netenv-" + str(params["vmid"]) + r"-[0-9]{5}", params["name"]) is None or not 10000 <= params["vmid"] <= 19999:
            return self.client.fail_request("Refusing a guest outside the generated integration namespace.")
        self.client.validate_pve_permissions(self.api, "/")
        operation = params["operation"]
        if operation not in ("preflight", "cleanup", "verify"):
            self._require_owned_vm()
        if self.module.check_mode:
            return self.exit(False, {"prediction_only": True})
        actions = {
            "preflight": self.preflight, "download": self.download, "seed": self.seed, "configure": self.configure,
            "agent": self.agent, "stage": self.stage, "status": self.status, "collect": self.collect,
            "cleanup": self.cleanup, "verify": self.verify,
        }
        result = self.launch(operation) if operation in ("install", "tests") else actions[operation]()
        self.exit(self.client._changed, result)


def main():
    module = AnsibleModule(
        argument_spec=proxmox_task_argument_spec({
            "node": {"type": "str", "required": True}, "vmid": {"type": "int", "required": True},
            "name": {"type": "str", "required": True}, "storage": {"type": "str", "required": True},
            "media_storage": {"type": "str", "required": True},
            "operation": {"type": "str", "required": True, "choices": [
                "preflight", "download", "seed", "configure", "agent", "stage", "install", "tests", "status", "collect", "cleanup", "verify",
            ]},
            "workspace": {"type": "path"}, "python_path": {"type": "path"}, "collection_root": {"type": "path"},
            "controller_requirement": {"type": "str"}, "controller_python": {"type": "str"},
            "user_data": {"type": "str"}, "image_url": {"type": "str"}, "image_checksum": {"type": "str"},
            "phase": {"type": "str", "choices": ["install", "tests"]},
        }),
        required_if=[
            ["operation", "download", ["image_url", "image_checksum"]],
            ["operation", "seed", ["workspace", "python_path", "user_data"]],
            ["operation", "stage", ["workspace", "collection_root", "controller_requirement", "controller_python"]],
            ["operation", "status", ["phase"]], ["operation", "collect", ["phase"]],
        ],
        supports_check_mode=True,
        required_together=proxmox_required_together(),
        mutually_exclusive=proxmox_mutually_exclusive(),
    )
    GuestFixture(module).execute()


if __name__ == "__main__":
    main()
