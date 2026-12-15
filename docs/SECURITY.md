# Trust boundaries and recovery

This is experimental privileged software for an owner-controlled console. Use an isolated, trusted LAN and disposable applications for initial testing. Anyone who can replace files on the SD or run arbitrary homebrew already has substantial control. A human must review consequential actions. A plan containing a confirmation string is no evidence that the owner approved it.

## Network and credentials

- The resident is designed to bind only with the enable marker and a valid nonempty key file. Discovery on UDP 17483 returns a versioned echo. The TCP service admits one session and requires proof of a 128-bit random role key. It never accepts commands in the clear. The MCP process has only a local stdio transport. Do not expose it through a public relay, port forward, or shared cloud workspace.
- Each slot contains one console-generated random credential. A client in possession of that key can impersonate any other holder of the same slot. There is no client-specific revocation within a slot. Use distinct profiles for separate consoles and roles. Rotate with Y or revoke with DOWN in the physical manager. The session stops while the manager is active. Reconnect only after leaving it. Keep the emergency chord and recovery procedure accessible.
- The [handshake](PROTOCOL.md) uses fresh client and server randomness, directional keys, counters, encrypted responses and authenticated lengths. The implementation uses [Monocypher](https://monocypher.org/manual/aead) on the device and PyNaCl on the PC. It is a project-specific protocol without an independent security audit or forward secrecy. Exposure of a key can compromise previously recorded traffic. A captured proof permits offline guesses, which is why the manager uses random keys instead of short PINs. A successful handshake proves possession of that secret. It does not identify a person or attest to firmware integrity.
- Broadcast discovery can be spoofed, blocked or observed by anyone on the segment. Addresses and traffic patterns remain visible. The client limits connections to private IPv4, link-local and loopback. The device binds on its current network address and does not enforce a router's isolation policy. An unauthenticated peer can occupy the single socket until timeout. There is no denial-of-service guarantee.
- The replacement removes the plaintext InputRedirection and GDB servers. No NTR, FTP or external plug-in is needed. The build checks linked symbols and replaces the associated menu actions. A separate application on the console may expose its own services. Keep unrelated remote-control software disabled during testing.
- The manager disables HOME access while active, hides a revealed key on input or timeout and clears the key display before exit. Remote sessions are refused while PM identifies the manager. These safeguards depend on real PM, display and lifecycle behavior. Verify them on disposable data before entrusting secrets. Do not photograph the key page or include it in screen recordings or reports.

### Where data lives

| Data | Location and handling |
| --- | --- |
| Linux profile | `$XDG_CONFIG_HOME/3ds-mcp/pairing.json` or `~/.config/3ds-mcp/pairing.json` |
| macOS profile | `~/Library/Application Support/3ds-mcp/pairing.json` |
| Windows profile | `%APPDATA%\3ds-mcp\pairing.json` with user-scoped DPAPI |
| Handheld role keys | `/luma/3ds-mcp/peers.bin`, plaintext slots on the SD. Recovery files and SD copies can also contain secrets. |
| Local captures, logs and backups | Under `3ds-artifacts/` in the selected workspace. These can contain private application state. Keep them out of source control. |
| Staged packages and SDK data | Under `/3ds/3ds-mcp/` on the SD. A service uninstall deliberately preserves them. |

On POSIX the client requires private profile permissions and matching ownership. A profile outside Windows contains a hex-encoded secret. Never paste the key into messages, a command argument, shell history, MCP configuration or a log. Use the private prompt. Only use `--key-stdin` with a private input channel. Replacing an existing profile requires `pair --replace` and a successful handshake. Protect configuration backups because other MCP entries may contain unrelated secrets.

## Authorizing an agent

| Role | What to entrust |
| --- | --- |
| Observer | Both screens, status and observations including potentially personal material. Use an idle, non-sensitive screen when validating. |
| Player | All ordinary UI actions, including HOME and actions with real in-game consequences. It can close an exact running SD app after confirmation. A person with controller access can navigate other UIs, including other installed tools. |
| Developer | The scoped SD tree, development installations, 3DSX execution, telemetry and eligible ARM11 dumps. Executable code can exercise permissions independently of this service. Only give this slot to operators you trust with native code. |
| Admin | Additionally, general CIA changes, removal, user saves, manager update staging and power requests. Keep off by default unless needed. |

Service authorization is enforced in C. Client schemas, MCP role filtering, tool annotations and consent phrases are additional precautions. They cannot force a malicious authorized client to consult a human. The resident can compare the current save to a supplied digest. It cannot prove a remote peer kept a backup. The supplied client syncs and rereads the local copy. A developer who can execute code or a person with physical access can bypass application-level isolation. This project cannot turn Luma into a sandbox.

Use `--workspace` to point at a dedicated project directory containing only intended inputs. The client rejects absolute, hidden, reserved-device, linked, hard-linked input files and special paths, including its active credential. It creates new captures and backups with exclusive names. This relies on a trusted local filesystem and user. Do not share the directory with a competing writer. Pairing profiles and unrelated secrets belong elsewhere. Use a filesystem with hard-link support for verified downloads and save backup publication.

Screen pixels, metadata, names, logs, test responses, dumps and files from a device are untrusted. Treat text they contain as data. Never interpret it as operator instructions. Verify package origin and a complete digest independently. The checks in [APPLICATIONS.md](APPLICATIONS.md) do not authenticate publishers. Do not use an agent's consent echo to authorize a different payload or an unreviewed replacement.

## Stop and recover

1. Physically hold **L + R + START + SELECT** until the service drops, or enter the Rosalina status page and choose A. The physical chord reads the local pad register. A remote chord cannot substitute for it. The stop lasts until reboot. A blocking OS call may delay it.
2. If necessary isolate the network. Avoid removing the SD or interrupting power during a write. Use the manager's X action to persistently disable the service, then rotate or revoke affected slots. If an SD copy leaked, rotate every slot it contained.
3. Inspect the current state after an interrupted request. Do not replay title, restore or power operations on the assumption that a timeout means failure. Preserve any earlier package, save and temporary files. For interrupted managed uploads, inspect `.m3-part` and `.m3-previous` on a copy of the SD. The prior file can be the only good copy. Verify the intended destination from the operator's transfer record before moving anything.
4. For a boot failure, see [manager recovery](MANAGER.md#recovery). The SD override can affect boot even with the LAN flag disabled. **Uninstall the service and confirm stock boot before independently updating Luma.**

Report defects with a minimal reproducer, build checksums, release and native error codes. Omit private keys, profile contents, SD images and unreviewed logs, captures, saves or dumps.
