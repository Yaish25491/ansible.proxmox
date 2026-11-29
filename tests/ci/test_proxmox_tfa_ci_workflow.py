# Copyright: (c) 2026, Ansible Proxmox Collection contributors
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import absolute_import, division, print_function

__metaclass__ = type

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

import pytest
import yaml


ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = yaml.safe_load((ROOT / ".github/workflows/integration.yml").read_text())
STEPS = WORKFLOW["jobs"]["integration"]["steps"]
CONFIG_STEP = next(step for step in STEPS if step["name"] == "Generate integration config")
TARGET_STEP = next(step for step in STEPS if step.get("id") == "targets")
TOKEN_STEP = next(step for step in STEPS if step["name"] == "Run integration tests")
TFA_STEP = next(step for step in STEPS if step["name"] == "Run password-authenticated TFA integration tests")
CLEANUP_STEP = next(step for step in STEPS if step["name"] == "Clean integration files")


@pytest.fixture
def workflow_runner(tmp_path):
    """Execute workflow Bash and real config generation, stubbing network/live calls."""
    root = tmp_path / "ansible_collections/ansible/proxmox"
    integration = root / "tests/integration"
    integration.mkdir(parents=True)
    shutil.copyfile(ROOT / "Makefile", root / "Makefile")
    for filename in ("generate_integration_config.sh", "integration_config.yml.tpl"):
        shutil.copyfile(ROOT / "tests/integration" / filename, integration / filename)
    activation = tmp_path / "activation/bin"
    activation.mkdir(parents=True)
    (activation / "activate").write_text("# Inert fixture for the shared CI environment.\n")
    executable = tmp_path / "bin"
    executable.mkdir()
    scripts = {
        "make": """
import os
import shlex
import subprocess
import sys

arguments = sys.argv[1:]
if "generate-integration-config" in arguments:
    sys.exit(subprocess.run([os.environ["REAL_MAKE"], *arguments], check=False).returncode)
if arguments[0] != "integration":
    raise SystemExit("Unexpected make target")
options = dict(argument.split("=", 1) for argument in arguments[1:])
sys.exit(subprocess.run(["ansible-test", "integration", *shlex.split(options["INTEGRATION_TARGETS"]),
                        *shlex.split(options["CLI_ARGS"])], check=False).returncode)
""",
        "git": """
import os
import sys

if sys.argv[1] == "diff":
    print(os.environ["CHANGED_FILES"], end="")
""",
        "ansible-test": """
import json
import os
from pathlib import Path
import sys
import yaml

arguments = sys.argv[1:]
if "--list-targets" in arguments:
    with Path(os.environ["DISCOVERY_RECORDS"]).open("a") as output:
        output.write(json.dumps(arguments) + "\\n")
    if int(os.environ["DISCOVERY_EXIT"]):
        raise SystemExit(int(os.environ["DISCOVERY_EXIT"]))
    print(os.environ["SELECTED_TFA"] if "proxmox_tfa" in arguments else os.environ["SELECTED_TARGETS"], end="")
    raise SystemExit(0)
config = yaml.safe_load(Path("tests/integration/integration_config.yml").read_text())
record = {
    "targets": arguments[1],
    "cli_args": " ".join(arguments[2:]),
    "user": config["proxmox_api_user"],
    "password": bool(config["proxmox_api_password"]),
    "token": bool(config["proxmox_api_token_secret"]),
    "enrollment": config["tfa_test_allow_enrollment"],
}
with Path(os.environ["WORKFLOW_RECORDS"]).open("a") as output:
    output.write(json.dumps(record) + "\\n")
sys.exit(int(os.environ["INTEGRATION_EXIT"]))
""",
    }
    for name, source in scripts.items():
        recorder = executable / name
        recorder.write_text("#!" + sys.executable + "\n" + source)
        recorder.chmod(0o700)
    records = tmp_path / "records.jsonl"
    environment = {key: value for key, value in os.environ.items() if not key.startswith("PROXMOX_")}
    environment.update(
        PATH=str(executable) + os.pathsep + os.environ["PATH"],
        INTEGRATION_VENV=str(activation.parent),
        REAL_MAKE=shutil.which("make"),
        WORKFLOW_RECORDS=str(records),
        RUNNER_TEMP=str(tmp_path),
        GITHUB_OUTPUT=str(tmp_path / "outputs"),
        DISCOVERY_RECORDS=str(tmp_path / "discovery.jsonl"),
        SELECTED_TARGETS="proxmox_user\n",
        SELECTED_TFA="proxmox_tfa\n",
        DISCOVERY_EXIT="0",
        CHANGED_FILES="plugins/modules/proxmox_tfa.py\n",
        # Simulate stale process credentials; each config step must override them.
        PROXMOX_PASSWORD="EXAMPLE-stale",
        PROXMOX_TOKEN_ID="stale",
        PROXMOX_TOKEN_SECRET="EXAMPLE-stale",
        PROXMOX_TFA_ALLOW_ENROLLMENT="true",
    )
    contexts = {
        "secrets": {
            "PROXMOX_HOST": "pve.example.invalid",
            "PROXMOX_USER": "ci@pve",
            "PROXMOX_TOKEN_ID": "automation",
            "PROXMOX_TOKEN_SECRET": "EXAMPLE-token",
            "PROXMOX_VALIDATE_CERTS": "true",
            "PROXMOX_CA_PATH": "",
        },
        "github": {"workspace": str(root.parents[2])},
        "matrix": {"ansible_version": "stable-2.16"},
    }

    def run(step, password="EXAMPLE-root-password", integration_exit=0, **overrides):
        contexts["secrets"]["PROXMOX_PASSWORD"] = password
        values = dict(environment, INTEGRATION_EXIT=str(integration_exit))
        for key, value in step.get("env", {}).items():
            reference = re.fullmatch(r"\$\{\{\s*(\w+)\.(\w+)\s*\}\}", str(value))
            values[key] = contexts[reference[1]].get(reference[2], "") if reference else str(value)
        values.update(overrides)
        return subprocess.run(["bash", "-c", step["run"]], cwd=root, env=values, capture_output=True, text=True, check=False)

    return root, records, run


@pytest.mark.parametrize("stale_password", [False, True])
def test_tfa_replaces_cached_configuration_and_runs_only_its_target(workflow_runner, stale_password):
    root, records, run = workflow_runner
    config = root / "tests/integration/integration_config.yml"
    config.write_text(
        yaml.safe_dump(
            {
                "proxmox_api_user": "stale",
                "proxmox_api_password": "EXAMPLE-stale" if stale_password else "",
                "proxmox_api_token_secret": "" if stale_password else "EXAMPLE-stale",
                "tfa_test_allow_enrollment": False,
            }
        )
    )
    config.chmod(0o644)
    tfa = run(TFA_STEP)
    assert tfa.returncode == 0, tfa.stderr
    assert json.loads(records.read_text()) == {
        "targets": "proxmox_tfa",
        "cli_args": "--allow-disabled -v --color",
        "user": "root@pam",
        "password": True,
        "token": False,
        "enrollment": True,
    }
    assert config.stat().st_mode & 0o777 == 0o600
    assert "EXAMPLE-root-password" not in tfa.stdout + tfa.stderr
    assert "EXAMPLE-token" not in tfa.stdout + tfa.stderr


def test_token_and_tfa_batches_keep_credentials_separate_across_regeneration(workflow_runner):
    root, records, run = workflow_runner
    (root / "targets.txt").write_text("proxmox_user\n")
    for step in [CONFIG_STEP, TOKEN_STEP, TFA_STEP, CONFIG_STEP, TOKEN_STEP]:
        result = run(step)
        assert result.returncode == 0, result.stderr
        assert "EXAMPLE-root-password" not in result.stdout + result.stderr
        assert "EXAMPLE-token" not in result.stdout + result.stderr
    results = [json.loads(line) for line in records.read_text().splitlines()]
    assert [entry["targets"] for entry in results] == ["proxmox_user", "proxmox_tfa", "proxmox_user"]
    assert [entry["user"] for entry in results] == ["ci@pve", "root@pam", "ci@pve"]
    assert [entry["password"] for entry in results] == [False, True, False]
    assert [entry["token"] for entry in results] == [True, False, True]
    assert [entry["enrollment"] for entry in results] == [False, True, False]
    assert (root / "tests/integration/integration_config.yml").stat().st_mode & 0o777 == 0o600


def test_tfa_refuses_missing_password_before_running(workflow_runner):
    root, records, run = workflow_runner
    result = run(TFA_STEP, password="")
    assert result.returncode != 0
    assert "PROXMOX_PASSWORD" in result.stdout
    assert not records.exists()
    assert not (root / "tests/integration/integration_config.yml").exists()


@pytest.mark.parametrize("event", ["pull_request_target", "schedule", "workflow_dispatch"])
@pytest.mark.parametrize("selected", [False, True])
def test_discovery_separates_tfa_from_normal_targets(workflow_runner, event, selected):
    root, records, run = workflow_runner
    result = run(TARGET_STEP, EVENT_NAME=event, BASE_REF="main", PR_NUMBER="43", SELECTED_TFA="proxmox_tfa\n" if selected else "")
    assert result.returncode == 0, result.stderr
    assert (root / "targets.txt").read_text() == "proxmox_user\n"
    assert (root / "tfa-targets.txt").read_text() == ("proxmox_tfa\n" if selected else "")
    assert (root.parents[2] / "outputs").read_text() == "tfa=" + str(selected).lower() + "\n"
    discovery = [json.loads(line) for line in (root.parents[2] / "discovery.jsonl").read_text().splitlines()]
    assert "--allow-disabled" not in discovery[0]
    assert discovery[1][:3] == ["integration", "proxmox_tfa", "--allow-disabled"]
    if event == "pull_request_target":
        assert all("--changed-from" in call for call in discovery)
    else:
        assert all("--changed-from" not in call for call in discovery)
    assert not records.exists()


def test_no_relevant_changes_does_not_schedule_tfa(workflow_runner):
    root, records, run = workflow_runner
    result = run(TARGET_STEP, EVENT_NAME="pull_request_target", BASE_REF="main", PR_NUMBER="43", CHANGED_FILES="")
    assert result.returncode == 0, result.stderr
    assert (root.parents[2] / "outputs").read_text() == "tfa=false\n"
    assert not (root / "targets.txt").read_text()
    assert not records.exists()


def test_workflow_only_change_selects_tfa_without_module_change_filter(workflow_runner):
    root, records, run = workflow_runner
    result = run(TARGET_STEP, EVENT_NAME="pull_request_target", BASE_REF="main", PR_NUMBER="43", CHANGED_FILES=".github/workflows/integration.yml\n")
    assert result.returncode == 0, result.stderr
    assert (root.parents[2] / "outputs").read_text() == "tfa=true\n"
    discovery = [json.loads(line) for line in (root.parents[2] / "discovery.jsonl").read_text().splitlines()]
    assert "--changed-from" in discovery[0]
    assert "--changed-from" not in discovery[1]
    assert not records.exists()


def test_discovery_failure_does_not_report_no_tests(workflow_runner):
    root, records, run = workflow_runner
    result = run(TARGET_STEP, EVENT_NAME="schedule", DISCOVERY_EXIT="2")
    assert result.returncode == 2
    assert not (root.parents[2] / "outputs").exists()
    assert not records.exists()


@pytest.mark.parametrize("integration_exit", [0, 1])
def test_cleanup_removes_credentials_and_environment_after_success_or_failure(workflow_runner, integration_exit):
    root, records, run = workflow_runner
    result = run(TFA_STEP, integration_exit=integration_exit)
    assert result.returncode == integration_exit
    assert records.exists()
    for name in ["targets.txt", "tfa-targets.txt"]:
        (root / name).touch()
    assert CLEANUP_STEP["if"] == "always()"
    cleanup = run(CLEANUP_STEP)
    assert cleanup.returncode == 0, cleanup.stderr
    assert not (root / "tests/integration/integration_config.yml").exists()
    assert not (root / "targets.txt").exists()
    assert not (root / "tfa-targets.txt").exists()
    assert not (root.parents[2] / "activation").exists()


def test_workflow_retains_shared_approval_matrix_and_cleanup_on_ordinary_failure():
    assert not (ROOT / ".github/workflows/proxmox_tfa.yml").exists()
    assert WORKFLOW["jobs"]["approve"]["environment"] == "eco-proxmox-protected"
    assert WORKFLOW["jobs"]["integration"]["needs"] == ["approve"]
    assert "needs.approve.result == 'success'" in WORKFLOW["jobs"]["integration"]["if"]
    assert WORKFLOW["jobs"]["integration"]["strategy"]["max-parallel"] == 1
    assert WORKFLOW["concurrency"]["cancel-in-progress"] is False
    assert TFA_STEP["if"] == "${{ !cancelled() && steps.targets.outputs.tfa == 'true' }}"
    for step in STEPS:
        if "run" in step:
            result = subprocess.run(["bash", "-n"], input=step["run"], capture_output=True, text=True, check=False)
            assert result.returncode == 0, step["name"] + ": " + result.stderr
