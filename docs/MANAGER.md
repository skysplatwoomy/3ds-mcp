# Manager and recovery

The only manager installation artifact is `build/console/3ds-mcp.cia` (title ID `000400000f73d000`). The sample applications and raw build intermediates are separate. Never install a bare module manually or choose a nearby release. A normal CIA is suspended on HOME. The manager sets up the resident and can then exit.

## Before installation

- Use your own New Nintendo 3DS XL with a supported, official SD build launched from `sdmc:/boot.firm`. Check [compatibility](COMPATIBILITY.md). Ensure the manager title ID is unoccupied or already belongs to your earlier manager. Avoid an unrelated title collision in FBI.
- Copy the SD contents, including `boot.firm` and `luma/config.ini`, to independent storage. Keep independent application backups and a working SD reader. [Physical testing](VERIFICATION.md#physical-observer-trial) covers part of one 13.4 build. Use a spare SD copy and disposable data first.
- Optional offline check on a PC copy – `3ds-mcp check_sd /path/to/sd-copy`. Exit code 2 means missing prerequisites, unrecognized boot or a blocker. It checks a bounded set of files and SD metadata, including possible existing overrides. It never reads `peers.bin`. Use the physical manager to check the running model, actual launch path, commit, configuration and packaged payload.
- The external FIRM and modules flag has wider impact than a single file. The installer refuses the known external FIRM filenames, a Rosalina override with unknown ownership and other external CXIs except for an [already enabled DS-mode `TwlBg.cxi`](COMPATIBILITY.md#existing-ds-mode-override). Leave that file in place. If external loading is off and a DS override is present, the manager refuses to turn it on. Resolve those conflicts independently. Do not delete an unrelated override to force installation.
- Confirm the CIA's SHA-256 against the local build report or a trusted independent channel. The installer is a homebrew build. No upstream signature certifies this modification.

## First use

1. With Wi-Fi connected, install the manager CIA once using FBI. Open it. The upper display shows the live version, commit, INI format, selection and available IP address.
2. Left/right selects Observer, Player (initial default), Developer or Admin. Press A for install/update/enable. Read the preview, release the buttons, then confirm with A or cancel with B. A first install creates a random slot key. An existing slot is retained.
3. Record the key privately. Use B to hide it. It also hides after 60 seconds of active use. The manager deliberately pauses the network service. Press SELECT and confirm to reboot. Verify normal HOME behavior before connecting.
4. With the manager closed, run `3ds-mcp pair` to discover a unique candidate, or `3ds-mcp pair --ip YOUR_PRIVATE_IP`. Enter the key in the terminal prompt. Check `3ds-mcp doctor`. Pairing records the authenticated role and backend. For other roles select a different `--config PATH` and pair its corresponding key.
5. Discovery uses local UDP broadcast on port 17483. An active session, Wi-Fi client isolation or broadcast filtering can prevent discovery. In the 13.4 trial, directed UDP queries timed out while authenticated TCP on port 17483 worked. If discovery finds no console, use the displayed address with `pair --ip ADDRESS`. For an existing pairing, use `doctor --ip ADDRESS` with the same profile. Closing and reopening the manager refreshes its displayed IP. Exit the manager before connecting.

To check a specific console, run `3ds-mcp doctor --check-discovery --ip ADDRESS` with the appropriate `--config`. The PC checks the authenticated session and both screens first. It closes the session before sending a directed UDP probe. The `directed_udp.status` field reports `reply`, `no_reply` or `socket_error`. The latter two leave successful TCP results intact. The check does not rewrite the pairing or test broadcast reachability.

## Physical controls

| Control | Effect after confirmation |
| --- | --- |
| A | Install or update the selected release's managed payload and enable access |
| UP, B | Reveal selected key, then hide it. Any button dismisses the reveal. |
| Y, DOWN | Create or rotate the selected key, or revoke that role |
| X | Delete the persistent LAN enable flag, retaining settings and keys |
| L | Restore the last verified module for this exact boot release and leave LAN disabled |
| L + A | Enable the verified installed module without replacing it with the bundled version |
| R | Reconcile interrupted writes, retaining LAN disable |
| L + R + X | Remove the managed override and keys, preserving the managed homebrew directory |
| SELECT, START | Request a reboot with confirmation, or exit the app |
| Physical L + R + START + SELECT | Emergency network stop until reboot, sampled directly by the worker. Hold until disconnected. |

Release a chord before confirming. Opening the Rosalina overlay pauses remote access. **3ds-mcp status / disconnect** shows the most recent address and error and lets you latch the emergency stop with A. The worker cannot interrupt a blocking system service in the middle of an IPC request. If physical stop is unresponsive, isolate Wi-Fi and follow recovery, avoiding power loss during writes.

## Files and rollback

| SD path | Purpose |
| --- | --- |
| `/luma/sysmodules/rosalina.cxi` | Only the matching replacement. A managed update saves the previous payload before promotion. |
| `/luma/config.ini` | The sole edit is the existing single `enable_external_firm_and_modules` digit under `[boot]`. |
| `/luma/3ds-mcp/config.original` | Initial config preserved for recovery. Uninstall restores the flag only where appropriate. |
| `/luma/3ds-mcp/owner.bin` | Current, previous and boot BLAKE2b-256 digests plus the configuration ABI |
| `/luma/3ds-mcp/previous.cxi` | Last managed payload for that same boot release, when available |
| `/luma/3ds-mcp/peers.bin` | Four 16-byte role secrets. Protect the SD and all copies. A zero slot is disabled. |
| `/luma/3ds-mcp/enabled` | One byte with value 1 permits LAN startup when a key exists |
| `/3ds/3ds-mcp/` | File sandbox for applications, packages, updates, test data and SDK logs |

The manager uses same-directory `.m3new` and `.m3old` files, checks read-back hashes and retains the original while promoting each replacement. FAT and sudden power loss cannot provide an atomic transaction spanning several files. R checks recovery candidates, rejects mismatched releases or unrecognized modules and removes unused staging files. It can decline recovery. Preserve an independent backup even if rollback is available.

**Config conflict** means that both `/luma/config.ini` and `/luma/config.ini.m3old` exist and differ beyond the single managed switch, or the older copy could not be compared safely. This can happen if a new configuration was created during an interrupted rename. The manager leaves LAN disabled and preserves both files. Power down and copy both files and any `.m3new` file to separate storage. Compare your preferences, the [profile's INI format](COMPATIBILITY.md) and your independent pre-install backup. Only after saving those copies, place the intended valid file at `/luma/config.ini` and move the sidecars out of the Luma folder. Do not enable external modules until the startup file and module are verified. Reopen the manager and use R to finish recovery.

To update the service, build a manager CIA with a higher title version, review the new source and digest, then optionally call `stage_service_update` with the workspace path and trusted full SHA-256 using Admin. It stages a verified file under `/3ds/3ds-mcp/updates/`. Complete the update physically in FBI, open the manager, press A, confirm and reboot. A local staging digest establishes integrity against the supplied value. It cannot establish the supplier's identity. The PC installer updates independently via `--update` or `-Update`.

To roll back a service change within the **same** Luma release, use L, reboot, and verify the local UI. Use L+A to re-enable that verified older payload. A restores the bundled version. Rolling back the resident does not downgrade the manager CIA.

## Recovery

**Before any separate Luma update**, uninstall this service and reboot with stock Rosalina. Verify that the managed override is gone. Only then change Luma using your normal process. Check support for the new release and initialize again. Never leave an older override on the SD while changing `boot.firm`. A mismatched KIP may be loaded before any runtime check.

1. For network trouble, close other clients, check the selected role, Wi-Fi and IP, then run `doctor` and `reconnect`. Inspect Rosalina's local status. The manager, sleep, a local overlay and emergency-stop latch can all prevent a connection.
2. If a managed write was interrupted but HOME works, stop access with X and try R. Leave LAN disabled until the active and installed versions agree. If recovery reports a conflict, keep both copies for manual inspection. Do not overwrite an unknown module.
3. If boot fails, power off fully and read the SD on another machine. Preserve a copy of the current SD. Move **only the known managed** `/luma/sysmodules/rosalina.cxi` out of the module directory and remove the managed `enabled` flag. Keep the original boot file and other titles intact. Restore the previous external-module flag if you know its original value and no other overrides depend on it. Compare with your independent backup and `config.original`. Reinsert the SD and test stock boot before any reinstall.
4. To remove the service normally, use L+R+X in the manager, confirm, then reboot. It refuses unknown overrides and preserves unrelated configuration changes. Remove the manager CIA separately through FBI if desired. Removing just the CIA leaves the service on SD. Project files, some backup metadata, PC profiles, captures and save exports remain for you to review independently.
5. Exposure of an SD copy or credential requires rotation or revocation in the manager. Re-pair with a new private profile, or use `pair --replace` explicitly for the intended old profile. File removal alone cannot revoke a copied key.
