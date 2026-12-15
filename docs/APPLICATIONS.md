# Applications, deployment and saves

Use only legitimate packages and applications you have permission to manage. A CIA can contain powerful native code. Establish its source and expected title ID before staging it. The checks here detect damage or ambiguity and enforce a supported profile. They do not establish publisher authenticity. Physical AM, filesystem and applet behavior remains unverified.

## Working with installed titles

Commands below are also MCP tool names and Python methods. Use `3ds-mcp tools NAME` to see the exact arguments. CLI arguments can be positional, `field=value` or a single JSON object. Keep the workspace local and specific to this task. Examples use the included **disposable archive demo** ID. Substitute an ID you actually inspected.

```sh
3ds-mcp list_titles
3ds-mcp list_titles names=false
3ds-mcp get_title_info 000400000e735a00
3ds-mcp preview_title 000400000e735a00
3ds-mcp device_status
```

The list covers AM's installed SD applications, without a project registry requirement. Rows include title ID, installed size, version and, when available, a localized name, description and publisher. Language codes are 0 Japanese, 1 English, 2 French, 3 German, 4 Italian, 5 Spanish, 6 Simplified Chinese, 7 Korean, 8 Dutch, 9 Portuguese, 10 Russian, 11 Traditional Chinese. A label can be missing, misleading or different between CIA metadata and installed ExeFS. The ID and version govern operations. `names=false` skips icon reads. A detail query also checks product code, registration and save indicators. A running title's archive is reported as uncertain.

| Intent | CLI example or MCP arguments | Conditions |
| --- | --- | --- |
| Start | `3ds-mcp launch 000400000e735a00 observe_after=true` | Player, HOME foreground with no running application |
| Close | `3ds-mcp close_title 000400000e735a00 000400000e735a00` | Player, exact running SD application and confirmation ID |
| Restart | `3ds-mcp restart 000400000e735a00 000400000e735a00` | Same guard, wait for HOME, launch, wait for foreground |
| Adopt | `adopt_title(app_id, confirm)` | Admin, use the reviewed `adopt_confirm` from `preview_title` |
| Remove | `uninstall(app_id, confirm)` | Admin, inactive application, reviewed `uninstall_confirm`, save protection must succeed |

**Close can lose unsaved work.** Pressing HOME can suspend an app without closing it. Check the running ID as well as the foreground applet. The implementation uses PM to confirm the running application and media and request termination. Launch asks APT to perform an application jump. These IPC calls from a resident process, including idle-HOME launch, require hardware verification. The SDK waits for the expected foreground. If the operation times out, inspect the display and `device_status` before deciding what to do. A successful IPC return alone cannot prove that a title started.

Adoption writes a version- and size-bound private note on the SD. It changes no title or save bytes and grants no developer privilege. Applications already installed by another tool can be launched, updated, backed up or removed without adoption. Changes outside this project may invalidate a note. Treat registration as workflow metadata, never proof of authorship.

## Install and update

1. Keep the original application installer and a separate known-good backup. Finish and close the title. Do not start it or change the SD during the operation.
2. Run `3ds-mcp inspect_cia builds/my-app.cia` offline. Check the exact ID, numeric title version, product code, content list, save declaration and SHA-256 from a trusted source.
3. Run `3ds-mcp preview_cia builds/my-app.cia` while paired. This is read-only. Review the current and incoming identities, registration, required role, version, save capacity, backup requirement, existing staged candidate, space, warnings and blockers. Changes to product code require extra scrutiny. A matching ID can belong to unrelated builds.
4. For a general application, obtain the operator's explicit approval after presenting the preview. Supply its exact `confirm` string to the corresponding operation. The string binds the ID, relevant versions and first 12 hexadecimal SHA-256 digits. Never assume an agent returning the string is independent human consent. Stop on a changed plan.
5. For an update use the installed numeric `current_version` from the preview. Verify the resulting ID, version and any `save_preservation_verified` result before launching. A response lost after commit can mean success. Inspect the installed state, archive and local backups before retrying.

```sh
# The supplied sample is save-free, with a dedicated development ID.
3ds-mcp preview_cia build/console/sample-v1.cia
3ds-mcp install_cia build/console/sample-v1.cia 000400000f73d100
3ds-mcp update_cia build/console/sample-v2.cia 000400000f73d100 1

# The archive demo uses the general path. Supply only the exact reviewed text.
3ds-mcp preview_cia build/console/archive-v1.cia
3ds-mcp install_cia build/console/archive-v1.cia 000400000e735a00 confirm="$APPROVED_INSTALL"
3ds-mcp preview_cia build/console/archive-v2.cia
3ds-mcp update_cia build/console/archive-v2.cia 000400000e735a00 1 confirm="$APPROVED_UPDATE"
```

### What the service accepts

- SD application category `00040000xxxxxxxx` with a nonzero low word. No manager mutations, system applications, system modules, NAND, cards, TWL/AGB firmware handling, tickets as independent targets, DLC, separate retail update titles, downgrades or same-version installs. The manager has ID `000400000f73d000`. The dedicated manager staging operation never installs it remotely.
- The general path is admin-only and works outside the development range. The developer shortcut accepts save-free `000400000f73xx00` builds, excluding the manager. For an update it requires its own matching install note, unchanged product code and no save. A previously unknown installed application in that range still takes the general path. Uninstall always needs admin. Uninstall of a tracked development title uses the exact ID as confirmation. Other applications use an ID and version phrase.
- The parser currently accepts standard, complete, unencrypted CIA containers smaller than 4 GiB with RSA-2048/SHA-256 **layout**, one application CXI at index 0, and optional data-only manual and download-play archives at indices 1 and 2. Ticket and TMD IDs and versions, primary partition, application, exheader identities, save sizes, content masks, record counts, content bounds and exheader shape must agree. Archives with other indices, encryption, unsupported flags, missing content or mismatched metadata are declined. Some legitimate packages fall outside this profile.
- The PC additionally verifies the TMD content-info chain, SHA-256 of each content and the executable exheader, then hashes the whole package. The service checks the staged file digest and independently parses the structure, checks the installed version again and asks AM for identity and required storage. Neither component authenticates Nintendo signatures. No content keys, download service or decryption are provided.
- Staging under `packages/<id>/v<version>-<digest-prefix>.cia` is create-only. An identical file can be reused. Free space must cover any new staging, another full package, declared save size and a 1 MiB reserve. The resident rechecks space after staging and honors AM's required allocation. Upload and install timeouts can affect large packages. An AM list larger than 1024 SD entries is rejected.
- The resident calls AM's regular install for a new title and **in-place overwrite** for an update. It hashes the bytes streamed to AM again before finishing. A read error, changed digest, target launch or detected disconnect cancels an unfinished stream. It does not delete the old title as a fallback. It rechecks installed version and any backed-up save after success. If AM declines overwrite or the archive changes, stop. The project has no automatic title downgrade or rollback. A cut during the final AM operation can leave the outcome uncertain.
- Explicit uninstall calls `AM_DeleteUserTitle` for the checked SD ID. It can delete the user archive. The client verifies the title is absent. This is not ticket cleanup, a guarantee about extdata, or a promise that every byte will be reclaimed. Staged packages and local backups remain.

### Build and deploy

Compile in the PC shell. Use `deploy` to combine checks, optional prior artifact backup, authorized replacement and foreground verification. It supports a local CIA with `app_id`, or a local 3DSX with a managed `destination`. Default behavior launches, settles, waits for stability and returns an observation. For animated scenes set `wait_stable=false`. For installation alone set `launch=false`. Use `observe_after=false` for a compact result.

```sh
3ds-mcp deploy build/console/sample-v1.cia app_id=000400000f73d100
3ds-mcp deploy build/console/sample-v2.cia app_id=000400000f73d100 replace=true backup=true close_running=000400000f73d100
3ds-mcp deploy build/console/sample-v1.3dsx destination=apps/sample.3dsx launch=false
3ds-mcp list_homebrew
3ds-mcp run_3dsx apps/sample.3dsx
```

- Replacing an existing deployment requires `replace=true`. To let the tool terminate an active title, separately supply its exact ID as `close_running`. The service checks again after closing. If a save is inaccessible while running, the preview cannot predict whether deployment will pass once closed.
- With the default backup setting, a staged prior version is downloaded and verified when available. Missing or ambiguous prior development builds block replacement. An externally installed title may have no staged CIA. The preview warns and the result reports the missing copy. Set `backup=true` to require a unique prior staged artifact. Set `backup=false` only if an independent copy is available. This setting never disables save protection. A previously staged CIA is a candidate, not an extraction of the installed title.
- `list_homebrew` searches the managed directory, up to 256 subdirectories. `run_3dsx` checks a basic 3DSX header and uses Luma's hb:ldr with an existing configured **SD application** host. No global host selection is changed. Native mode may require manually configuring a suitable host. The default system applet host is excluded. The client waits for that exact SD host to reach the foreground. Use a screenshot or fresh telemetry to confirm the program actually ran. A failed or interrupted request can leave transient loader state. Reboot before using a host with an uncertain target.

## Save protection

These operations require admin and an inactive SD application. They cover its user-save archive only. Extdata, encryption keys, secure values, game cards, NAND, cloud data and arbitrary host directories are excluded.

```sh
3ds-mcp list_saves
3ds-mcp backup_save 000400000e735a00
3ds-mcp export_save 000400000e735a00 copies/before.m3save
3ds-mcp verify_save 3ds-artifacts/copies/before.m3save 000400000e735a00
3ds-mcp preview_restore 000400000e735a00 3ds-artifacts/copies/before.m3save
3ds-mcp restore_save 000400000e735a00 3ds-artifacts/copies/before.m3save "$APPROVED_RESTORE"
```

- Backups and exports are identical M3SV files. They contain plaintext private data. Protect them separately. Only readable archives can be exported. A secure value or uncertain format restricts use to export. The code never clears secure values or formats a save.
- For an update or removal with a save, the client streams the entire archive, validates it, writes and syncs a new local file, reopens it and verifies the digest. The resident compares a fresh snapshot against the exact digest before proceeding. A save capacity change blocks an update. The resident and PC compare the digest again after overwrite. A filesystem or network failure may happen after AM has committed. If the result is uncertain, leave the application closed and inspect the backup.
- `import_save` and `restore_save` perform the same operation. The review binds both the current and incoming hashes. They require the exact title ID and the same initialized, unprotected layout, capacity, entry order, names, types and file sizes. The PC backs up the current archive, stages a private copy and the service checks the entire layout before applying bytes to existing files. It requests commit only after the complete traversal and checks the digest afterward.
- Restoration cannot create an archive, reconstruct missing files, resize entries, transplant a save to another title or fix corruption. A reinstall may produce a different layout. **Export alone cannot guarantee that this tool can restore after uninstall.** Keep an independent known-working backup before any removal. On a write or power failure, assume a partial result until verified. The simulator uses ordinary files and has no transactional OS commit.
- The archive is bounded to 64 MiB, 1024 entries, eight directory levels and the same conservative ASCII path policy as managed files. Some games require Unicode, hidden files or layouts this version declines. If FS refuses access or reports a different capacity from the CIA, leave the title unchanged. See the [archive format](PROTOCOL.md#applications-saves-and-diagnostics).

## Files and sync

```sh
3ds-mcp sd_free_space
3ds-mcp sd_mkdir apps/demo
3ds-mcp upload builds/demo.3dsx apps/demo/demo.3dsx
3ds-mcp sd_list apps/demo
3ds-mcp sd_hash apps/demo/demo.3dsx
3ds-mcp download apps/demo/demo.3dsx backup/demo.3dsx
3ds-mcp sync assets apps/demo/assets dry_run=true
3ds-mcp sync assets apps/demo/assets replace=true
```

Local inputs are workspace-relative and outputs go under `3ds-artifacts/`. The remote root is `/3ds/3ds-mcp/`. Use `sd_read` and `sd_write` for short UTF-8 or base64 payloads up to 64 KiB. Larger transfers use upload/download. Replacement requires the exact current BLAKE2b-256 `previous_hash`. `sd_move` takes a new unoccupied destination. `sd_delete` needs the current digest and a confirmation equal to the path. There is no recursive deletion. Sync compares hashes, skips hidden local paths, rejects links and case collisions and only adds or explicitly replaces files. Review dry runs. Individual files are staged and checked separately. A failed sync can leave an already completed subset.
