# Copyright: (c) 2026, Ansible Proxmox Collection contributors
# GNU General Public License v3.0+ (see COPYING or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

"""Network-module-specific API response handling."""

from __future__ import absolute_import, division, print_function

__metaclass__ = type

import json

from .proxmox import ProxmoxClient


class _ResponseSerializer:
    """Retain response metadata while delegating proxmoxer's error decoding."""

    def __init__(self, serializer):
        self.serializer = serializer

    def loads(self, response):
        result = json.loads(response.content.decode("utf-8"))
        if not isinstance(result, dict) or "data" not in result:
            raise ValueError("Proxmox API returned an invalid response envelope.")
        return result

    def loads_errors(self, response):
        return self.serializer.loads_errors(response)


class ProxmoxNodeNetworkClient(ProxmoxClient):
    """Read complete network API envelopes without changing shared client behavior."""

    def get_response(self, path, **parameters):
        """Return response data and metadata using the configured authenticated session.

        Proxmoxer 2.3 discards response attributes such as pending changes.
        Replace the serializer only on this derived network resource, preserving
        normal authentication, TLS configuration, and proxmoxer error decoding.
        """
        resource = self.api(path)
        resource._store["serializer"] = _ResponseSerializer(resource._store["serializer"])
        return resource.get(**parameters)
