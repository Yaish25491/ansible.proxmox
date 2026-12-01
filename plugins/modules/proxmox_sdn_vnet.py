#!/usr/bin/python
# Copyright: (c) 2026, Ansible Proxmox Collection contributors
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import absolute_import, division, print_function

__metaclass__ = type

DOCUMENTATION = r"""
---
module: proxmox_sdn_vnet
short_description: Manage Proxmox SDN VNets
description:
  - Create, update or delete an SDN VNet in the saved cluster configuration.
  - Changes remain pending until SDN configuration is applied separately in Proxmox VE.
version_added: "1.0.0"
options:
  vnet:
    description: VNet ID, 2 to 8 alphanumeric characters starting with a letter.
    type: str
    required: true
  state:
    description: Whether the VNet should exist.
    type: str
    choices: [present, absent]
    default: present
  zone:
    description:
      - SDN zone containing the VNet. Required on creation; omit on update to preserve it.
      - A VNet with subnets cannot be moved to a different zone.
    type: str
  alias:
    description:
      - VNet alias. Pass an empty string to remove an existing alias.
    type: str
  tag:
    description:
      - VLAN tag for VLAN or QinQ zones, or VNI for VXLAN or EVPN zones (1 to 16777215).
      - Required on creation in VLAN, VXLAN and EVPN zones. Omit on update to preserve the existing tag.
      - When moving a tagless VNet to a VLAN, VXLAN or EVPN zone, provide a tag in the same task.
      - Not allowed for VNets in simple zones.
      - Set to V("") on an existing VNet to remove the tag when its effective zone is simple or QinQ.
      - To move a tagged VNet to a simple zone, set O(zone) and O(tag)=V("") in the same task.
    type: raw
  isolate_ports:
    description: Isolate interfaces on the VNet bridge. V(false) resets the API default.
    type: bool
  vlanaware:
    description: Allow VLANs through the VNet. Not supported in EVPN zones. V(false) resets the API default.
    type: bool
  digest:
    description: Optional current configuration digest for concurrent-update protection. Only for existing VNets.
    type: str
  lock_token:
    description: Optional token for unlocking the global SDN configuration on writes.
    type: str
extends_documentation_fragment:
  - ansible.proxmox.proxmox_base
  - ansible.proxmox.proxmox_https_options
  - ansible.proxmox.proxmox_task
attributes:
  check_mode:
    support: full
    description: Predicts changes without writing to Proxmox.
notes:
  - The API requires C(SDN.Allocate) on the relevant zone or VNet for writes.
  - A zone change requires access to the destination zone and no subnets on the VNet; subnets are never removed automatically.
  - VNets with subnets cannot be deleted unless removed first.
  - EVPN zones do not support O(vlanaware)=V(true); use V(false) or omit the option.
  - Tag conflicts are checked against visible VNets before writes. The API remains authoritative for hidden VNets and concurrent changes.
  - The VNet API type is always C(vnet); it need not be specified.
  - O(api_timeout) controls HTTPS requests; writes are synchronous.
seealso:
  - module: ansible.proxmox.proxmox_sdn_vnet_info
"""

EXAMPLES = r"""
- name: Create a VNet
  ansible.proxmox.proxmox_sdn_vnet:
    api_host: pve.example.com
    api_token_id: ansible@pve!automation
    api_token_secret: "{{ vault_proxmox_token_secret }}"
    vnet: prodnet
    zone: vxlan1
    alias: Production
    tag: 100
    isolate_ports: true
    vlanaware: true
    lock_token: "{{ vault_sdn_lock_token }}"
    state: present

- name: Change the alias without changing other settings
  ansible.proxmox.proxmox_sdn_vnet:
    api_host: pve.example.com
    api_token_id: ansible@pve!automation
    api_token_secret: "{{ vault_proxmox_token_secret }}"
    vnet: prodnet
    alias: Production network
    digest: "{{ current_vnet_digest }}"

- name: Move a subnet-free tagged VNet to a simple zone
  ansible.proxmox.proxmox_sdn_vnet:
    api_host: pve.example.com
    api_token_id: ansible@pve!automation
    api_token_secret: "{{ vault_proxmox_token_secret }}"
    vnet: prodnet
    zone: simple1
    tag: ""

- name: Delete a VNet
  ansible.proxmox.proxmox_sdn_vnet:
    api_host: pve.example.com
    api_token_id: ansible@pve!automation
    api_token_secret: "{{ vault_proxmox_token_secret }}"
    vnet: prodnet
    state: absent
"""

RETURN = r"""
vnet:
  description: Current or predicted VNet configuration, or null when absent.
  returned: always
  type: dict
  contains:
    alias:
      description: Display alias of the VNet.
      type: str
      returned: when configured
      sample: Production
    digest:
      description: Current configuration digest, omitted for predicted changes.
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
      returned: when the VNet exists
      sample: vnet
    vnet:
      description: VNet ID.
      type: str
      returned: when the VNet exists
      sample: prodnet
    zone:
      description: Zone containing the VNet.
      type: str
      returned: when the VNet exists
      sample: evpn2
"""

import re

from ansible.module_utils.basic import AnsibleModule

from ansible_collections.ansible.proxmox.plugins.module_utils.proxmox import (
    proxmox_mutually_exclusive,
    proxmox_required_together,
    proxmox_resource_argument_spec,
)
from ansible_collections.ansible.proxmox.plugins.module_utils.proxmox_resource import ProxmoxResourceModule


VNET_OPTIONS = {"zone": "zone", "alias": "alias", "tag": "tag", "isolate_ports": "isolate-ports", "vlanaware": "vlanaware"}
VNET_DEFAULTS = {"isolate-ports": 0, "vlanaware": 0}
VNET_TAG_ERROR = "tag must be an integer from 1 to 16777215 or an empty string."


class ProxmoxSdnVnetModule(ProxmoxResourceModule):
    """Reconcile a VNet using the shared resource lifecycle."""

    result_key = "vnet"

    def _get_vnet(self):
        vnet = self.module.params["vnet"]
        vnets = self.call_api("Listing SDN VNets", self.api.cluster.sdn.vnets.get)
        if not isinstance(vnets, list) or any(not isinstance(item, dict) for item in vnets):
            self.client.fail_request("SDN VNets endpoint returned an unexpected response.")
        self._vnets = vnets
        if not any(item.get("vnet") == vnet for item in vnets):
            return None
        resource = self.call_api(
            "Reading SDN VNet {0}".format(vnet), self.api.cluster.sdn.vnets(vnet).get,
            return_none_on_404=True,
        )
        if resource is not None and not isinstance(resource, dict):
            self.client.fail_request("SDN VNet endpoint returned an unexpected response.")
        return resource

    def get_resource(self):
        params = self.module.params
        self._validate_vnet_id(params["vnet"])
        self._validate_state(params)
        resource = self._get_vnet()
        if params["state"] == "present":
            self._validate_present_request(params, resource)
        return resource

    def _validate_vnet_id(self, vnet):
        """Reject malformed VNet IDs before making API requests."""
        if re.fullmatch(r"[A-Za-z][A-Za-z0-9]{0,6}[A-Za-z0-9]", vnet) is None:
            self.module.fail_json(msg="vnet must be 2 to 8 alphanumeric characters and start with a letter.")

    def _validate_state(self, params):
        """Reject parameters incompatible with deletion."""
        if params["state"] == "absent" and params.get("digest") is not None:
            self.module.fail_json(msg="digest cannot be supplied with state=absent.")

    def _validate_present_request(self, params, resource):
        """Validate requested options before planning or applying a present state."""
        if resource is None:
            self._validate_new_vnet(params)
        else:
            self._validate_vnet_digest(params, resource)
        if params.get("zone") == "":
            self.module.fail_json(msg="zone cannot be empty.")
        desired, _clears = self._configuration()
        self._validate_zone_options(resource, desired)

    def _validate_new_vnet(self, params):
        """Check the required creation options."""
        if not params.get("zone"):
            self.module.fail_json(msg="zone is required when creating an SDN VNet.")
        if params.get("digest") is not None:
            self.module.fail_json(msg="digest can only be used when updating an existing VNet.")
        if params.get("tag") == "":
            self.module.fail_json(msg="tag cannot be cleared on creation; omit it for a tagless VNet.")

    def _validate_vnet_digest(self, params, resource):
        """Reject updates based on a stale caller-supplied digest."""
        if params.get("digest") is not None and params["digest"] != resource.get("digest"):
            self.module.fail_json(msg="SDN VNet digest does not match; read the current configuration before retrying.")

    def _validate_zone_options(self, resource, desired):
        """Check visible tag conflicts and EVPN options before Proxmox wraps errors in a 500."""
        context = self._zone_validation_context(resource, desired)
        if not self._needs_zone_validation(context):
            return
        zone_types = self._get_zone_types()
        zone_type = zone_types.get(context["zone"])
        self._validate_zone_type(context, zone_type)
        self._validate_tag_conflicts(context, zone_type, zone_types)
        if context["zone_changed"]:
            self._validate_zone_move(context["vnet"], context["zone"])

    def _zone_validation_context(self, resource, desired):
        """Collect requested and current values used by the zone-specific checks."""
        params = self.module.params
        current = resource or {}
        zone = params.get("zone") or current.get("zone")
        tag = desired.get("tag") if params.get("tag") is not None else current.get("tag")
        zone_changed = resource is not None and zone != current.get("zone")
        tag_changed = resource is None or zone_changed or self._requested_tag_changed(params, resource, tag)
        return {
            "params": params,
            "resource": resource,
            "vnet": params["vnet"],
            "zone": zone,
            "zone_changed": zone_changed,
            "tag": tag,
            "tag_changed": tag_changed,
            "check_clear_tag": params.get("tag") == "",
            "check_required_tag": tag is None and (resource is None or zone_changed),
            "check_vlanaware": self._requested_vlanaware(params, current),
            "conflicts": self._visible_tag_conflicts(params["vnet"], tag, tag_changed),
        }

    @staticmethod
    def _requested_vlanaware(params, current):
        """Return whether VLAN-aware mode is requested or already enabled and preserved."""
        current_vlanaware = current.get("vlanaware") in (True, 1, "1")
        return params.get("vlanaware") is True or (params.get("vlanaware") is None and current_vlanaware)

    def _requested_tag_changed(self, params, resource, tag):
        """Compare a supplied tag to the current API value."""
        return params.get("tag") is not None and not self.parameter_values_equal(resource.get("tag"), tag)

    def _visible_tag_conflicts(self, vnet, tag, tag_changed):
        """Find other visible VNets sharing a changed requested tag."""
        if tag is None or not tag_changed:
            return []
        return [
            item for item in self._vnets
            if item.get("vnet") and item["vnet"] != vnet and self.parameter_values_equal(item.get("tag"), tag)
        ]

    @staticmethod
    def _needs_zone_validation(context):
        """Avoid an extra zones request when no zone-specific option needs checking."""
        return any((
            context["check_vlanaware"], context["check_required_tag"], context["zone_changed"],
            context["check_clear_tag"], context["tag"] is not None and context["tag_changed"],
        ))

    def _get_zone_types(self):
        """Return the visible SDN zone IDs and their types."""
        zones = self.call_api("Listing SDN zones", self.api.cluster.sdn.zones.get)
        if not isinstance(zones, list) or any(not isinstance(item, dict) for item in zones):
            self.client.fail_request("SDN zones endpoint returned an unexpected response.")
        return {item.get("zone"): item.get("type") for item in zones}

    def _validate_zone_type(self, context, zone_type):
        """Validate destination visibility and VNet options supported by its zone type."""
        zone = context["zone"]
        if context["zone_changed"] and zone_type is None:
            self.module.fail_json(msg="Destination SDN zone {0} does not exist or is not accessible.".format(zone))
        if context["check_clear_tag"] and zone_type not in ("simple", "qinq"):
            self.module.fail_json(
                msg="tag can only be cleared in a simple or QinQ zone; zone {0} has type {1}.".format(
                    zone, zone_type or "unknown"
                )
            )
        if zone_type == "simple" and context["tag"] is not None:
            self.module.fail_json(
                msg=(
                    "SDN VNet {0} has tag {1}, which is not allowed in simple zone {2}; "
                    "set tag to an empty string when moving it, or omit tag when creating it."
                ).format(
                    context["vnet"], context["tag"], zone,
                )
            )
        if context["check_required_tag"] and zone_type in ("vlan", "vxlan", "evpn"):
            if context["resource"] is None:
                self.module.fail_json(msg="tag is required when creating a VNet in {0} zone {1}.".format(zone_type, zone))
            self.module.fail_json(
                msg="tag is required when moving VNet {0} to {1} zone {2}; supply a tag in the same task.".format(
                    context["vnet"], zone_type, zone
                )
            )
        if context["check_vlanaware"] and zone_type == "evpn":
            self.module.fail_json(msg="vlanaware=true is not supported for VNets in EVPN zone {0}; omit it or set false.".format(zone))

    def _validate_tag_conflicts(self, context, zone_type, zone_types):
        """Reject tags that conflict within the destination zone's uniqueness scope."""
        for other in context["conflicts"]:
            other_zone = other.get("zone")
            if self._tag_conflicts_in_zone(context["zone"], zone_type, other_zone, zone_types):
                self.module.fail_json(
                    msg="Tag {0} is already used by VNet {1} in zone {2}.".format(
                        context["tag"], other["vnet"], other_zone
                    )
                )

    @staticmethod
    def _tag_conflicts_in_zone(zone, zone_type, other_zone, zone_types):
        """Apply Proxmox's cross-zone VNI and same-zone VLAN/QinQ uniqueness rules."""
        other_type = zone_types.get(other_zone)
        overlay_conflict = zone_type in ("vxlan", "evpn") and other_type in ("vxlan", "evpn")
        vlan_conflict = zone_type in ("vlan", "qinq") and other_zone == zone
        return overlay_conflict or vlan_conflict

    def _validate_zone_move(self, vnet, zone):
        """Proxmox cannot move a VNet that already owns subnets."""
        subnets = self.call_api(
            "Listing subnets for SDN VNet {0}".format(vnet),
            self.api.cluster.sdn.vnets(vnet).subnets.get,
        )
        if not isinstance(subnets, list):
            self.client.fail_request("SDN subnets endpoint returned an unexpected response.")
        if subnets:
            self.module.fail_json(
                msg="Cannot move SDN VNet {0} to zone {1} while it has subnets; remove the subnets first.".format(
                    vnet, zone
                )
            )

    def _configuration(self):
        """Build API fields from supplied values, tracking explicit clears."""
        values, clears = {}, []
        for option, api_name in VNET_OPTIONS.items():
            value = self.module.params.get(option)
            if value is None:
                continue
            if self._option_requests_clear(option, value):
                clears.append(api_name)
                continue
            values[api_name] = self._normalize_option(option, value)
        return values, clears

    @staticmethod
    def _option_requests_clear(option, value):
        """Identify clear requests for the API's optional string and tag fields."""
        return value == "" and option in ("alias", "tag")

    def _normalize_option(self, option, value):
        """Convert Python option values to their API representation."""
        if option == "tag":
            return self._normalize_tag(value)
        if option in ("isolate_ports", "vlanaware"):
            return int(value)
        return value

    def _normalize_tag(self, value):
        """Validate and normalize an integer tag supplied as an int or decimal string."""
        if isinstance(value, bool) or not isinstance(value, (int, str)):
            self.module.fail_json(msg=VNET_TAG_ERROR)
        if isinstance(value, str) and not value.isdigit():
            self.module.fail_json(msg=VNET_TAG_ERROR)
        try:
            tag = int(value)
        except (TypeError, ValueError, OverflowError):
            self.module.fail_json(msg=VNET_TAG_ERROR)
        if not 1 <= tag <= 16777215:
            self.module.fail_json(msg=VNET_TAG_ERROR)
        return tag

    def get_update_parameters(self, resource):
        desired, clears = self._configuration()
        updates = self.get_parameter_updates(resource, desired, VNET_DEFAULTS)
        deletions = [key for key in updates.get("delete", "").split(",") if key]
        for key in clears:
            if resource.get(key) not in (None, "") and key not in deletions:
                deletions.append(key)
        if deletions:
            updates["delete"] = ",".join(deletions)
        return updates

    def _lock_parameters(self):
        token = self.module.params.get("lock_token")
        return {"lock-token": token} if token is not None else {}

    def _readback(self):
        resource = self._get_vnet()
        if resource is None or self.get_update_parameters(resource):
            self.client.fail_request("Written SDN VNet could not be verified.")
        return resource

    def create_resource(self):
        params = self.omit_default_parameters(self._configuration()[0], VNET_DEFAULTS)
        params.update(self._lock_parameters())
        params["vnet"] = self.module.params["vnet"]
        self.call_mutation("Creating SDN VNet {0}".format(params["vnet"]), self.api.cluster.sdn.vnets.post, **params)
        return self._readback()

    def update_resource(self, resource, updates):
        params = dict(updates, **self._lock_parameters())
        digest = self.module.params.get("digest") or resource.get("digest")
        if digest is not None:
            params["digest"] = digest
        vnet = self.module.params["vnet"]
        self.call_mutation("Updating SDN VNet {0}".format(vnet), self.api.cluster.sdn.vnets(vnet).put, **params)
        return self._readback()

    def delete_resource(self, _resource):
        vnet = self.module.params["vnet"]
        self.call_mutation("Deleting SDN VNet {0}".format(vnet), self.api.cluster.sdn.vnets(vnet).delete, **self._lock_parameters())
        if self._get_vnet() is not None:
            self.client.fail_request("SDN VNet deletion could not be verified.")
        return None

    def get_check_mode_resource(self, operation, resource=None, updates=None):
        if operation == "create":
            values = self.omit_default_parameters(self._configuration()[0], VNET_DEFAULTS)
            return dict(values, vnet=self.module.params["vnet"], type="vnet")
        predicted = super().get_check_mode_resource(operation, resource, updates)
        if operation == "update":
            predicted.pop("digest", None)
        return predicted


def main():
    module = AnsibleModule(
        argument_spec=proxmox_resource_argument_spec({
            "vnet": {"type": "str", "required": True},
            "zone": {"type": "str"},
            "alias": {"type": "str"},
            "tag": {"type": "raw"},
            "isolate_ports": {"type": "bool"},
            "vlanaware": {"type": "bool"},
            "digest": {"type": "str"},
            "lock_token": {"type": "str", "no_log": True},
        }),
        supports_check_mode=True,
        required_together=proxmox_required_together(),
        mutually_exclusive=proxmox_mutually_exclusive(),
    )
    ProxmoxSdnVnetModule(module).execute()


if __name__ == "__main__":
    main()
