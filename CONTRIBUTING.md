# Contributing

Refer to the [Ansible community guide](https://docs.ansible.com/projects/ansible/devel/community/index.html).

## Node DNS integration tests

The `proxmox_node_dns` target tests DNS configuration together with
`proxmox_node_info`. DNS mutation scenarios run by default and temporarily replace
and clear DNS settings for the entire node. Use a disposable node with recovery
access independent of the Proxmox API.

Generate `tests/integration/integration_config.yml` as described in the
[integration test instructions](README.md#integration-tests), set `proxmox_node`
in that file to the designated node, then run from the collection root:

```bash
ansible-test integration proxmox_node_dns
```

For read-only execution, add this setting to
`tests/integration/integration_config.yml` after generating it:

```yaml
dns_test_allow_reconfiguration: false
```

Information retrieval and check-mode scenarios always run. Setting the flag to
`false` skips DNS mutations and restoration.

The target captures the original API settings before making changes, restores
them in `always`, and independently verifies restoration. Recovery depends on
continued API access; resolver comments and formatting are not backed up by the
API. The DNS target's defaults enable mutation scenarios in both local and CI
runs; the shared configuration generator has no DNS-specific behavior.

## Node time integration tests

The `proxmox_node_time` target uses `proxmox_node_info` to verify timezone
updates. Use a designated test node: mutations run by default and temporarily
change the timezone for the entire node, affecting local scheduling and time
presentation. The target does not set the system clock or configure NTP.
Coordinate with other users and avoid concurrent timezone changes.

Generate the integration configuration using the
[integration test instructions](README.md#integration-tests), set `proxmox_node`
to the test node, then run from the collection root:

```bash
ansible-test integration proxmox_node_time
```

For read-only execution, add this setting to
`tests/integration/integration_config.yml` after generating it:

```yaml
time_test_allow_reconfiguration: false
```

Information retrieval, check-mode predictions, and rejected-input checks still
run. Full execution tests two different timezones, repeated updates, check-mode
no-ops and server rejection of an unavailable timezone. The node must support
the names in the target's `time_test_timezones` defaults; override that list with
at least two alternatives to the original timezone if needed.

Cleanup regression scenarios reuse the target's own timezone setting to verify
that ownership refusal and a restore request rejected before writing both allow
an independent final read and report unresolved restoration. The outer `always`
then restores with the normal ownership list and connection settings.

The target captures the original timezone, restores it in `always` only when the
current value belongs to the run's known settings, and independently verifies
restoration. UTC and local timestamps are observations that advance naturally;
they are never restored or compared for exact equality. Recovery requires API
access, and the API has no concurrency digest. The role-local defaults apply to
both local and CI runs; the shared generator and workflow require no changes.

## Node hosts integration tests

The `proxmox_node_hosts` target uses `proxmox_node_info` to verify complete hosts
contents and digests. Set `proxmox_node` in the private integration configuration
to a disposable node with independent recovery access, then run:

```bash
ansible-test integration proxmox_node_hosts
```

Mutation scenarios run by default. They preserve existing entries and append a
unique test mapping, change that mapping, exercise digest conflicts and restore
the original contents in `always`. Cleanup checks ownership and supplies the
current digest; it fails verification rather than overwriting unrecognized
concurrent edits. API access is still required for restoration.

The target also verifies the missing-node error path, cleanup refusal for an
unrecognized version of its own fixture, and continued verification after a
restore-module failure caused by an invalid request timeout. The outer cleanup
then restores and verifies the original file with normal connection options.

For information, validation and check-mode scenarios without writes, add this
setting to `tests/integration/integration_config.yml` after generating it:

```yaml
hosts_test_allow_reconfiguration: false
```

The live target never empties the hosts file. Empty-file replacement is covered
by unit tests and check-mode predictions. Target defaults apply equally to local
and CI runs; the shared configuration generator and workflow need no host-specific
configuration.

## Node network configuration integration tests

Run from the collection checkout with the shared private integration configuration:

```bash
ansible-test integration proxmox_node_network --local --python 3.11 --no-temp-workdir
```

Preparation uses the existing API identity with Administrator propagated on `/`
to create a uniquely named, ownership-checked VM on `proxmox_node`.
It downloads a checksum-verified Debian cloud image, installs Proxmox VE, OVS
and FRR inside the guest, and creates dummy NICs and a VRF there. QEMU user-mode NAT
provides outbound access without attaching the VM to an existing bridge.
The hosting node needs 10 GiB available RAM, disk space for a 32 GiB guest,
and outbound Debian/Proxmox repository access. Storage defaults are
`network_test_guest_storage: local-lvm` and `network_test_media_storage: local`
(the latter needs `iso` and `import` content enabled).

The guest installs the originating controller's exact Ansible-core release or
Git revision and matching Python family. The complete paired action/info suite
runs inside this guest, including Linux
and OVS interface types, addressing, reconciliation, resets, all native filters,
populated SDN observations, permission denial, apply/reload/FRR and discard.
Controlled fault scenarios exercise ignored writes, readback errors and task
failure/timeout handling; these are distinct from real kernel reloads.
The guest-agent channel remains available independently of guest networking.
Hosting API credentials stay on the controller; the guest uses its own token.

Cleanup runs in `always`, removes the owned guest, media and allocated volumes,
and independently checks their absence and the unchanged hosting-node network.
Guest logs are saved under ignored `tests/output/network-guest/`. Existing
`vmbr0` and `vmbr1` are never selected as fixtures. The internal
`network_test_in_guest` flag prevents recursive preparation and must not be set
in the hosting-node configuration.

## Shared LXC integration test prerequisites

The `proxmox_lxc_template`, `proxmox_lxc_clone`, `proxmox_lxc_snapshot`, and
`proxmox_lxc_migrate` integration targets create LXC containers from
`fedora-44-default_20260713_amd64.tar.xz` by default. The `proxmox_lxc` module
looks up an unqualified template in `local:vztmpl` on the selected
`proxmox_node`; it does not download the archive. Stage the default template on
that node before running these targets, or container creation fails because the
OS template does not exist in storage.

To use another template, set `proxmox_lxc_template` in
`tests/integration/integration_config.yml` to its filename or volume ID. The
override must already be available as `vztmpl` content on the selected node.
The same override is also used by the `proxmox_lxc` and
`proxmox_lxc_powerstate` integration targets.

These targets hardcode `rootfs: local-lvm:8`. Each test node must have an
enabled `local-lvm` storage that supports container root filesystems and enough
free space for the 8 GiB fixture volume.

## LXC template integration tests

The `proxmox_lxc_template` target creates, starts, converts, updates, deletes and
recreates an LXC container on `proxmox_node`, then cleans it up. Use a disposable
node and generate the private configuration using the
[integration test instructions](README.md#integration-tests). See the shared
[LXC prerequisites](#shared-lxc-integration-test-prerequisites) before running
the target. Set `proxmox_node` to the test node, then run from the collection
root:

```bash
ansible-test integration proxmox_lxc_template
```

## LXC clone integration tests

The `proxmox_lxc_clone` target creates an LXC source container before exercising
the clone operation. See the shared
[LXC prerequisites](#shared-lxc-integration-test-prerequisites) before running
the target. Generate the private integration configuration using the
[integration test instructions](README.md#integration-tests), set
`proxmox_node` to the test node, then run from the collection root:

```bash
ansible-test integration proxmox_lxc_clone
```

## LXC migration integration tests

The `proxmox_lxc_migrate` target checks migration preconditions, verifies that a
running container requires `restart` in both normal and check mode,
then predicts and performs a restart migration between two cluster nodes. Use
the shared [LXC prerequisites](#shared-lxc-integration-test-prerequisites),
generate the private integration configuration, and set
`lxc_migrate_source_node` and `lxc_migrate_target_node` if the defaults do not
match the test cluster. Run from the collection root:

```bash
ansible-test integration proxmox_lxc_migrate
```

## Node syslog information integration tests

The `proxmox_node_syslog_info` target makes read-only queries against the
configured `proxmox_node`. Generate the private configuration using the
[integration test instructions](README.md#integration-tests), then run:

```bash
ansible-test integration proxmox_node_syslog_info
```

The target covers default and explicit pagination, service and date-time
filters, repeated reads, check mode, missing nodes and rejected inputs. Raw
journal contents are hidden from test output. It creates no resources, writes
no configuration and requires no cleanup. Logs may rotate between calls, so
pagination checks do not assume a stable journal snapshot. Override the target's
`syslog_test_service` default to query a different service if needed.

## User identity integration tests

The `proxmox_user` target tests the lifecycle module together with
`proxmox_user_info`, using the shared private integration configuration.
Run `ansible-test integration proxmox_user` from the collection root.
The target creates uniquely named, ownership-checked identity fixtures and
removes them in `always`, continuing cleanup after individual errors and
independently verifying removal. It does not assign ACLs or alter the
controller's authentication identity. Fixtures are passwordless PVE-realm users;
the primary user's lifecycle briefly exercises enable and disable operations.
The target checks literal percent signs, question marks and number signs in user
identifiers, including isolation from a separate account whose name resembles a
decoded percent escape. It also checks list-all and selected information reads
in normal and check mode. Full user listings are hidden from test output.
Run only with explicit authorization to create and remove these test identities.

## Group identity integration tests

The `proxmox_group` target tests the lifecycle module together with
`proxmox_group_info`, using the shared private integration configuration.
Run `ansible-test integration proxmox_group` from the collection root.
The target creates uniquely named, ownership-checked identity fixtures and
removes them in `always`, continuing cleanup after individual errors and
independently verifying removal. It does not assign ACLs or alter the
controller's authentication identity. Fixture users, where needed, are disabled
PVE-realm accounts without passwords. Coverage includes literal special user
identifiers, sibling-account isolation, membership reconciliation and omission,
list-all and selected information reads in check mode, creation/deletion
predictions, removal of a user's last group, deletion of a populated group while
preserving member accounts, and rejection of reserved group path segments.
Run only with explicit authorization to create and remove these test identities.

## Firewall resource integration tests

Run `ansible-test integration proxmox_firewall_alias proxmox_firewall_ipset
proxmox_firewall_security_group` with the shared private integration configuration.
Each target pairs its lifecycle module with its independent info module, claims
only absent names, creates unused definitions, and verifies cleanup after errors.
Tests cover creation, reconciliation, omission/empty values, rename, no-ops,
check mode, stale digests and nonempty deletion guards. Groups remain unattached
and their test rules are disabled; the targets never enable a firewall.

Alias/IP-set targets require existing QEMU and LXC guests. They discover one of
each on `proxmox_node`, or use `proxmox_firewall_test_guests` entries containing
`scope`, `node` and `vmid`. Both guest types are required. Only owned unused
firewall definitions are changed; no guest is created, started or stopped.
Run only with authorization to create and remove these temporary definitions.

## Role identity integration tests

The `proxmox_role` target tests the lifecycle module together with
`proxmox_role_info`, using the shared private integration configuration.
Run `ansible-test integration proxmox_role` from the collection root.
The target creates uniquely named, ownership-checked identity fixtures and
removes them in `always`, continuing cleanup after individual errors and
independently verifying removal. It does not assign ACLs or alter the
controller's authentication identity. Coverage includes omitted-privilege creation, privilege replacement,
populated omission, explicit empty sets, list-all and selected information reads
in check mode, reserved role identifiers, and built-in update/deletion protection
with independent verification that built-in privileges remain unchanged.
Run only with explicit authorization to create and remove these test identities.

## Token identity integration tests

The `proxmox_token` target tests the lifecycle module together with
`proxmox_token_info`, using the shared private integration configuration.
Run `ansible-test integration proxmox_token` from the collection root.
The target creates uniquely named, ownership-checked identity fixtures and
removes them in `always`, continuing cleanup after individual errors and
independently verifying removal. It does not assign ACLs or alter the
controller's authentication identity. Fixture users, where needed, are disabled
PVE-realm accounts without passwords. Token secrets are hidden from output.
Coverage includes literal percent escapes, number signs and question marks in
owner identifiers, preservation of a separate decoded-looking sibling account,
and empty-string comment updates. Literal `0` is rejected before writes in
normal and check mode because Proxmox configuration persistence drops it and
would clear an existing comment. Older servers that ignore empty-string updates
must fail readback verification and preserve the original metadata; the target
reports that outcome separately from successful clearing and repeated no-op
coverage on supported servers.
Run only with explicit authorization to create and remove these test identities.
## Authentication realm integration tests

The `proxmox_realm` target tests configuration lifecycle together with
`proxmox_realm_info`, then independently verifies synchronized identities with
`proxmox_user_info` and `proxmox_group_info`. Run
`ansible-test integration proxmox_realm` using the shared private integration
configuration, only with authorization to create and remove temporary realms,
disabled users, groups and nonpropagating NoAccess ACL fixtures. It refuses
pre-existing realms, imported identities, suffixed groups and related orphaned
ACLs before claiming ownership.

Configuration scenarios use reserved `.invalid` provider addresses and cover
LDAP, AD and OpenID creation, reconciliation, omission, explicit removal,
idempotency, digest updates, check mode and deletion. Synchronization scenarios
start an owned, read-only LDAP fixture on an ephemeral controller port. The
Proxmox node must be able to reach that address and port. The target discovers
the controller's address from its route to `proxmox_api_host`; override
`realm_test_ldap_advertise_host` for runners behind NAT or with multiple network
interfaces. The target does not change firewall rules or network configuration.

Both LDAP and AD scenarios exercise bind connectivity, native dry runs,
users/groups/both scopes, disabled-user imports, repeated synchronization,
property removal, ACL cleanup, vanished-entry removal and stored bind-password
removal. The fixture contains only synthetic records and a dummy bind password;
it does not authenticate real users or validate OpenID login flows. Built-in
realm configuration and reset are predicted only in check mode. No test changes
the controller's realm or the cluster login default.

Cleanup attempts every owned binding, group and user before deleting the owned
realms, continues after individual errors and independently verifies removal.
An outer `always` also stops the owned LDAP service and verifies removal of its
allocated directory. A failed verification remains a test failure.

Provider tests verify LDAP/AD transport, fallback servers, boolean defaults,
and OpenID claim/group/userinfo settings with independent reads. Bind passwords
and client keys are dummy values for disconnected owned fixtures, and secret
fields are excluded from results. Additional OpenID audience tests require
`libpve-access-control >= 9.1.1`; enable them explicitly with
`realm_test_audiences_supported: true` only on a compatible server.

## Two-factor authentication integration tests

The `proxmox_tfa` target exercises `proxmox_tfa` and `proxmox_tfa_info`
together, including `state: configured` and `state: unlocked` operations. It
creates one uniquely named disabled, passwordless PVE user and a disconnected
LDAP realm definition.
Both identifiers are preflighted absent before claiming ownership. Authentication
is shared through group module defaults; the role-local realm helper reuses the
resource framework. It never changes the controller's identity or an existing
realm. The target uses root@pam password authentication for factor deletion;
non-root DELETE confirmation is intentionally not sent in a URL.

The target uses password-authenticated `root@pam` for its API calls. Set the
`PROXMOX_PASSWORD` environment variable before running
`ansible-test integration proxmox_tfa`; the target refuses to make API requests
if the password is missing or token credentials are set in the environment. The
password also serves as the explicit opt-in for its owned user, realm and TFA fixtures.
Other integration targets continue to use the credentials in the generated
integration configuration.

The shared `.github/workflows/integration.yml` passes the repository secret
`PROXMOX_PASSWORD` to its normal integration run. TFA is discovered and run as
an ordinary integration target; it is no longer disabled or handled in a
separate workflow step. Its target-local module defaults select `root@pam` and
the password, without changing credentials used by other targets.

Because this workflow uses `pull_request_target`, GitHub runs the base branch's
workflow definition for pull requests. The one-line workflow change that passes
`PROXMOX_PASSWORD` must reach the base branch before the TFA target can use the
secret in an automatic PR integration run. This PR does not create secrets or
approve live tests.

Default scenarios cover TOTP lifecycle, recovery-code creation and one-time
returns, native user/realm type reads, conditional unlock on an unlocked owned
user, and realm TOTP/Yubico property reconciliation. The Yubico configuration
uses a reserved `.invalid` validation URL and dummy API key on the unused owned
realm; it does not call a Yubico provider or enroll a device. Cluster WebAuthn/U2F
configuration is read and predicted in check mode only. Existing cluster settings
are independently verified unchanged. Actual lockout reset and cluster-setting
writes have unit coverage; these scenarios do not force account lockouts or
change the existing cluster's authentication settings.

Sensitive tasks use `no_log: true`. Recovery codes are never printed or
persisted by the target. Cleanup removes owned factors before users, attempts
realm cleanup even after individual errors, and independently verifies final
absence. Failed cleanup is exposed. The test realm has no users and provider
connection checks are disabled.

Hardware and real Yubico enrollment require external fixtures. To exercise them,
set `tfa_test_allow_provider_enrollment: true` and provide `tfa_test_provider_cases`
as a list of mappings containing `type` (`webauthn`, `u2f` or `yubico`), `userid`
and `response_command` (an argument list, not a shell command). Owners must be
existing disabled `ansible-` test accounts marked with the exact comment
`Owned Ansible TFA provider fixture`, with the required realm/cluster provider
settings already configured. They must not be root or the operator, and must
already have an enabled factor and the modern TFA marker. A read-only role-local
helper verifies that marker without returning legacy keys. This prevents failed
hardware registration from enabling TFA on an account that previously had none.
The command receives the native serialized registration request on standard
input for hardware types and returns the serialized authenticator response on
standard output. For Yubico it receives empty input and returns a fresh device
OTP. It must implement the authenticator's physical interaction externally.

Each provider case preflights its unique type/description selector, claims only
that absent factor, exercises enrollment and a repeated no-op, then removes only
that factor and independently verifies the owner's original factors are intact.
The original user attributes and modern TFA marker are also independently
verified after cleanup. The existing owner is never created, changed or removed.
Hardware challenges can expire server-side and there is no cancel/list-pending API; starting a challenge
is reported as pending, not as a completed factor. With the provider gate disabled,
the target explicitly reports hardware/Yubico live coverage as unexecuted.

## proxmox_permission_info integration tests

ACA-5631 explicitly defines this read-only reader separately from ACL lifecycle
(ACA-5629). ACL assignments are managed by `proxmox_acl`; this target verifies
their calculated effect without adding another writer.

Run `ansible-test integration proxmox_permission_info` with the shared private
integration configuration. This target makes read-only requests, verifies normal
and check-mode result shapes, and exercises rejected inputs. It creates no
resources and requires no cleanup. API results are hidden from test output.

The target independently discovers the configured administrative user, then
queries the authenticated identity, that user and the configured full API token
in normal and check mode. At the default `/access` path it compares concrete
privileges with each subject's full tree and verifies known propagated privileges.
For a custom path, comparison applies when the API enumerates that path in the
full tree; the native tree does not enumerate every possible descendant path.
A zero propagation
flag still grants the privilege at that path; it does not mean denied.

The shared `prepare_tests` dependency generates unique identifiers only. A unique
missing user ID is independently verified absent, then queried in both modes to
verify an empty tree and a selected path with an empty privilege mapping. No
user, ACL or token is created or changed, so cleanup is inapplicable. Invalid
user/path requests are also exercised in both modes.

Password-authenticated runs must provide `permission_test_tokenid` for an existing
test token with matching administrative access; a missing token fixture fails
clearly. Password authentication can use the shared `proxmox_api_otp` setting.
All authentication and TLS options come from the shared private configuration.

Selected and returned paths must belong to supported PVE 9 ACL namespaces.
Unsupported paths, malformed privilege maps and invalid propagation flags fail
explicitly in both modes. Path validity does not establish object existence;
valid paths for not-yet-created objects retain their native inheritance semantics.
## ACL integration tests

Configured ACL entries and effective permissions are distinct APIs: this pair
manages and reads individual role assignments (`access/acl`), while effective
permission queries evaluate inherited roles, group membership and token limits
into privilege flags (`access/permissions`). They share the collection's client,
authentication and error handling, while keeping their resource-specific logic
and result models separate. ACA-5629 covers ACL lifecycle; ACA-5631 explicitly
requires a read-only effective-permission module.

The `proxmox_acl` target tests individual bindings together with
`proxmox_acl_info`. Run `ansible-test integration proxmox_acl` with the shared
private integration configuration. It creates a uniquely named disabled,
passwordless PVE user, group and token. It assigns the built-in `PVEAuditor`
and `NoAccess` roles only to these owned subjects on `/vms`, and never changes
the controller's identity.
Run only with authorization to create/remove these fixtures and ACL entries.

The target checks absence before claiming ownership, then exercises lifecycle,
propagation, omission, no-ops, check-mode immutability, independent reads and
rejected requests. Cleanup attempts all owned bindings before the user,
continues after errors and independently verifies removal. Group fixtures reuse
the public group lifecycle/info modules. The role-local token helper verifies a
matching owned identifier, ownership comment and disabled parent before writes;
token creation secrets are discarded. Supporting ACLs are removed before the
token/group and parent user, and removal is independently verified. Group and
token cases also cover propagation reconciliation, omission, subject-only reads
and preservation of the unrelated user binding. No external identity provider
or unmerged public role/token module is needed.

The ACL target also verifies unsupported path families fail without changes in
both normal and check mode, including `/no_path`, while preserving the owned
neighboring binding. Native ACL deletion still requires existing subjects and
roles; remove their bindings first. Arbitrary syntactically valid paths remain
readable and removable to support bindings under obsolete path families.

## proxmox_firewall_log_info integration tests

Run `ansible-test integration proxmox_firewall_log_info` with the shared private
integration configuration. Set `proxmox_node` to the designated node (default
`pve01`). The target makes read-only requests and creates no resources, so it
requires no cleanup. Raw logs and guest identifiers are hidden from test output.

The target independently verifies the node and existing QEMU/LXC fixtures.
Provide `proxmox_firewall_log_info_test_guests` as a list of
`{type: qemu, node: pve01, vmid: 100}` records (or `type: lxc`), including both
types. When omitted, it automatically discovers one guest of each type on the
designated node and fails clearly if either type is unavailable.

Coverage includes native record fields and guest ownership, first/nonzero-offset
pages, inclusive epoch bounds, zero sentinels, missing selections, wrong guest
types and rejected inputs, in both normal and check mode. Each query is bounded;
unbounded `limit=0` forwarding is covered by units to avoid collecting all logs.
Pagination does not assume an immutable snapshot. Zero epoch bounds disable the
corresponding comparison but still request the native rotated-log search.

By default, `firewall_log_require_content: true` requires at least one native
formatted node record. Set it to `false` in the private integration configuration
to exercise empty pages and backend diagnostics on a node without populated
logs. Missing content is reported as unverified coverage; it never counts as
proof of timestamp filtering. Available formatted records still undergo the
pagination, timestamp and ownership assertions. The target never enables
logging, generates traffic or modifies firewall rules. Populated guest and
rotated-log coverage requires existing fixtures and must be reported separately.
