# Copyright (c) Ansible Project
# GNU General Public License v3.0+ (see LICENSES/GPL-3.0-or-later.txt or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

"""Run the guest playbook independently of guest-agent and networking restarts."""

import json
import os
from pathlib import Path
import subprocess
import sys

import yaml
from ansible.module_utils.common.parameters import remove_values


GUEST_ROOT = Path("/root/ansible-net-fixture")


def sanitized_log(raw_log, config_path):
    """Remove guest credentials before making completed phase logs collectible."""
    try:
        config = yaml.safe_load(config_path.read_text()) if config_path.exists() else {}
        if not isinstance(config, dict):
            raise ValueError("Invalid integration configuration")
        secrets = [value for key, value in config.items() if str(key).endswith(("_password", "_secret", "_otp")) and value is not None]
        if any(not isinstance(value, str) for value in secrets):
            raise ValueError("Invalid credential value")
        return remove_values(raw_log.read_text(), set(filter(None, secrets)))
    except (OSError, ValueError, yaml.YAMLError):
        return "Guest diagnostics withheld because credential redaction could not be completed.\n"


def main():
    phase = sys.argv[1]
    if phase not in ("install", "tests"):
        raise SystemExit("Unknown guest phase")
    root = GUEST_ROOT
    playbook = Path(__file__).with_name("guest_bootstrap.yml")
    raw_log = root / (phase + ".raw.log")
    with raw_log.open("w") as stream:
        raw_log.chmod(0o600)
        result = subprocess.run(["ansible-playbook", "-i", "localhost,", "-c", "local", str(playbook),
                                 "--tags", phase], stdout=stream, stderr=subprocess.STDOUT, check=False)
    config = root / "ansible_collections/ansible/proxmox/tests/integration/integration_config.yml"
    (root / (phase + ".log")).write_text(sanitized_log(raw_log, config))
    raw_log.unlink()
    # The controller may reboot immediately after observing phase completion.
    os.sync()
    temporary = root / (phase + ".status.tmp")
    temporary.write_text(json.dumps({"exited": True, "exitcode": result.returncode}))
    temporary.replace(root / (phase + ".status.json"))


if __name__ == "__main__":
    main()
