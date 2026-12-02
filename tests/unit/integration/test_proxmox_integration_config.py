# Copyright: (c) 2026, Ansible Proxmox Collection contributors
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import absolute_import, division, print_function

__metaclass__ = type

import os
from pathlib import Path
import shutil
import subprocess

import pytest
import yaml

SOURCE = Path(__file__).resolve().parents[2] / "integration"


@pytest.mark.parametrize("password_auth", [False, True])
def test_generated_config_preserves_credentials_with_template_like_values(tmp_path, password_auth):
    for name in ("generate_integration_config.sh", "integration_config.yml.tpl"):
        shutil.copyfile(SOURCE / name, tmp_path / name)
    env = {key: value for key, value in os.environ.items() if not key.startswith("PROXMOX_")}
    secret = 'EXAMPLE: "quoted"\nmultiline $value ${PROXMOX_TOKEN_ID}'
    env.update(PROXMOX_HOST="pve.example.com")
    if password_auth:
        env.update(PROXMOX_USER_ROOT="root@pam", PROXMOX_PASSWORD=secret)
    else:
        env.update(PROXMOX_USER="automation@pve", PROXMOX_TOKEN_ID="automation", PROXMOX_TOKEN_SECRET=secret)
    process = subprocess.run(["bash", str(tmp_path / "generate_integration_config.sh")], env=env, capture_output=True, text=True, check=False)
    assert process.returncode == 0
    assert process.stdout == ""
    assert secret not in process.stderr
    config = yaml.safe_load((tmp_path / "integration_config.yml").read_text())
    assert config["proxmox_api_user"] == ("" if password_auth else "automation@pve")
    assert config["proxmox_api_user_root"] == ("root@pam" if password_auth else "")
    assert config["proxmox_api_password"] == (secret if password_auth else "")
    assert config["proxmox_api_token_secret"] == ("" if password_auth else secret)


def test_generator_accepts_both_authentication_credential_sets(tmp_path):
    for name in ("generate_integration_config.sh", "integration_config.yml.tpl"):
        shutil.copyfile(SOURCE / name, tmp_path / name)
    env = {key: value for key, value in os.environ.items() if not key.startswith("PROXMOX_")}
    env.update(
        PROXMOX_HOST="pve.example.com",
        PROXMOX_USER="automation@pve",
        PROXMOX_USER_ROOT="root@pam",
        PROXMOX_PASSWORD="EXAMPLE-secret",
        PROXMOX_TOKEN_ID="automation",
        PROXMOX_TOKEN_SECRET="EXAMPLE-token",
    )
    process = subprocess.run(["bash", str(tmp_path / "generate_integration_config.sh")], env=env, capture_output=True, text=True, check=False)
    assert process.returncode == 0
    assert process.stdout == ""
    assert "EXAMPLE-secret" not in process.stderr
    assert "EXAMPLE-token" not in process.stderr
    config = yaml.safe_load((tmp_path / "integration_config.yml").read_text())
    assert config["proxmox_api_user"] == "automation@pve"
    assert config["proxmox_api_user_root"] == "root@pam"
    assert config["proxmox_api_password"] == "EXAMPLE-secret"
    assert config["proxmox_api_token_id"] == "automation"
    assert config["proxmox_api_token_secret"] == "EXAMPLE-token"
