# Hardware acceptance on a New Nintendo 3DS XL

**Full acceptance is pending on every release.** The [13.4 Observer trial](VERIFICATION.md#physical-observer-trial) records individual results. Use a fresh copy of this checklist for each authorized run. An SD file check or a CIA transfer alone does not verify installation or boot. A successful build, simulated deployment or CPU test does not satisfy any item. Do not use valuable applications or saves as test fixtures.

## Prepare a recoverable trial

- [ ] Have a known-good, tested spare SD copy, a reader, charged battery, reliable power, a trusted private Wi-Fi network and a PC with the matching tool version. Retain a separate off-device backup. Verify that the operator can boot the original setup with no managed module.
- [ ] Record the model, region, OS, exact Luma release, launch path and local build checksums. Use the [matrix](COMPATIBILITY.md#release-matrix). Complete each release's acceptance independently. **Never change the Luma version with the module installed.**
- [ ] Check `3ds-mcp check_sd PATH_TO_COPY` first. Inspect other external FIRMs/modules and config manually. Stop for any unexplained override, collision or incompatible boot. Verify the manager ID `000400000f73d000`, sample ID `000400000f73d100` and archive ID `000400000e735a00` are unused before installing any of them. Do not overwrite a user title with an example.
- [ ] If a trusted DS-mode `TwlBg.cxi` is already enabled, record its checksum and the original external loading setting. Check both again after setup and removal. Verify DS mode and the return to native HOME independently. Never activate a dormant override just to pass a check.
- [ ] Keep the [power-off recovery procedure](MANAGER.md#recovery) accessible independently of the console. Do not remove SD while powered or interrupt a file write. Do not test deliberate corruption or a mismatched KIP on a handheld.

## Install and boot

- [ ] Follow [the manager guide](MANAGER.md). Install **only** the manager CIA with FBI on the spare setup. Confirm it identifies the exact release and flags. Cancel an install once. Verify it has made no module change.
- [ ] Select Observer for the first trial. Confirm initialization physically. Check the key is hidden on input and after a minute. Keep it private. Reboot once and leave the system on HOME without reopening the manager. Verify normal controls, Rosalina access and the 3ds-mcp status page.
- [ ] Pair with the key using the interactive PC prompt and a dedicated private profile. Try a wrong key once with a separate path. It must not yield a profile or usable session. Confirm discovery and explicit IP. Check the status page when Wi-Fi is disabled and after reconnect. Record any native result code.
- [ ] Inspect `doctor`, `diagnostics` and `firmware`. Verify the claimed backend is `rosalina`, exact version, commit and config match the matrix, and role is Observer. Verify a Player action is denied. Reopen the manager physically and verify that an existing session stops and new screen or input requests cannot reach the key display. Leave the manager and reconnect.
- [ ] Verify key revocation and rotation physically before testing with a more powerful slot. The old profile must fail. Never include pairing secrets or private screenshots in results.

## Record a lifecycle checkpoint

[The read-only helper](../scripts/hardware_acceptance.py) authenticates with the specified profile, checks the selected release, reads status before and after a native image pair, and compares the foreground to the operator's expectation. It does not send input, change apps, reboot, update the SD or retain screen pixels. Each report includes title IDs, state, hashes and timings. Keep it private. The operator verifies the physical transition and that the images match the screens.

```sh
# Set PROFILE to the private pairing and WORKSPACE to a private directory outside the checkout.
# Substitute the exact installed release and disposable SD title ID.
record_3ds_checkpoint() {
    .venv/bin/python scripts/hardware_acceptance.py --config "$PROFILE" \
        --workspace "$WORKSPACE" --release 13.4 "$@"
}
record_3ds_checkpoint --expect HOME --home-title none --name cold-boot
# Physically open the sample.
record_3ds_checkpoint --expect 000400000f73d100 --name in-sample
# Tap HOME without closing it.
record_3ds_checkpoint --expect HOME --home-title 000400000f73d100 --name suspended
# Follow the prompts to resume, press HOME again, then close the sample.
record_3ds_checkpoint --expect HOME --home-title 000400000f73d100 --watch-cycle 120 --name cycle
record_3ds_checkpoint --expect HOME --home-title none --name closed
```

Use unique names. Without `--home-title`, HOME accepts either an idle menu or a suspended title. Every check requires the title, medium and process ID to agree before, during and after the capture. Use `--home-title none` after wake on an idle menu and a specific SD title ID when expecting it to remain suspended.

The optional `--watch-cycle SECONDS` begins after a successful suspended checkpoint. Wait for each prompt before acting on the device. It polls status about twice a second on the same connection, without further screen capture. The cycle must complete within the selected window (1–300 seconds). A reconnect, process replacement, unexpected title or out-of-order transition fails the check. An interrupted connection can end the command with an error before a report is written.

Exit code 0 indicates the observed backend, release, image sizes and requested state matched. Exit code 1 records an inconsistent state. Exit code 2 indicates an input, connection, release or file error. Only a loopback profile with `--release simulator` can produce a simulator report. A supplied backend label is not remote attestation.

| Physical step | Pass condition |
| --- | --- |
| Cold boot, idle HOME | Service binds without starting the manager, applet reports HOME with no current application, normal physical controls work |
| Open a known SD title manually | Same pairing, accurate foreground, media, ID, PID and matching top and bottom images |
| Press physical HOME | HOME foreground, suspended application remains identified if still running |
| Resume, close and open a different title | Correct new identity and pixels each time, no input leak to the next title |
| Repeat with a supported game | Capture, permitted input and status still work. Use no save-affecting actions. |
| Close the lid during a held input, wake later | Session ends, physical controls are neutral, pairing reconnects without a new key |
| Disable Wi-Fi during an idle session and during a hold | Input watchdog releases, service rebinds after reconnect. Test a changed address with discovery and explicit override. |
| Open the Rosalina overlay | LAN session stops. Local menu and physical buttons remain functional. Close and check reconnection. |
| Hold physical L + R + START + SELECT | Session ends and new connections fail until reboot. Repeat with the status page's stop action. |
| Reboot twice more, including a full power cycle | Stock HOME remains functional. Service automatically returns and the original valid profile still works. |

Capture each checkpoint independently and also keep one SDK or MCP session open across normal application transitions. Check that an interrupted action returns an error and the client does not replay the request automatically.

## Input, capture and recovery

- [ ] On a disposable screen, compare both PNGs with the displays. Check orientation, color, top left eye, bottom touch position, 3D on/off, different framebuffer formats and a title that changes resolution. Inspect for tearing, stale cache data, black images or overlay remnants. Do not capture private keys or credentials.
- [ ] With the sample CIA in front and a developer profile, run the [controller exercise](DEVELOPMENT.md#controller-exercise). Record any missing channels and inspect both images. Compare a manual run to the remote run.
- [ ] Verify A/B, X/Y, L/R, ZL/ZR, D-pad, START, SELECT, simultaneous chords, timed presses, physical and remote HOME, hold/release and release_all. Check both analog controls at center and extremes, taps, a diagonal swipe and an explicit keyboard map without submitting text. Compare a locally timed sequence with an individual press. Check `observe_after`, settling, change/stability waits, a short recording and cancellation.
- [ ] Disconnect the client while holding a safe control. Test graceful exit, abrupt termination and an interrupted network. Verify neutral input after the lease expires, physical controls restored and no held buttons after a new session. Verify a remote chord cannot access local service administration.
- [ ] Run `benchmark samples=10 capture=true` on static and moving content. Preserve individual results and network conditions. Check battery, temperature, UI responsiveness, sleep, repeated captures and recovery after a busy or failed request. Stop on unexpected behavior. Leave a failure unresolved rather than retrying a mutation blindly.

## Development applications and saves

Read [the application safeguards](APPLICATIONS.md) first. Confirm all changes individually. Keep independent known-good copies even for disposable tests.

1. Verify an ordinary non-project SD title is visible with the expected ID and version and, where available, its SMDH text. Test launch, exact-ID close and restart on a title with no unsaved work. Check HOME behavior, applet transitions and failures with conflicting running apps. Check that the manager, system categories and cartridge operations are excluded.
2. On a dedicated Developer profile test scoped file creation, read-back and hash, free space, move, download, verified replacement, incremental sync and consent-bound delete. Test a wrong previous hash. Check interruption on a temporary file and review any partials on a copy of the SD before retrying.
3. Deploy the disposable sample v1 CIA. Test `debug_status`, `read_logs`, pause, step, resume, watchdog, break at update, both test outcomes, timing and artifact manifests using [the SDK guide](DEVELOPMENT.md). Confirm it remains responsive to the physical exit key. Close the app. Test the developer v2 upgrade and decline of a downgrade. Check failed operations leave the currently installed app usable.
4. Separately test a 3DSX only if an existing, approved SD hb:ldr host is configured. Check its identity, launch and fresh SDK session. Do not change a system title or assume a foreground host is evidence that the intended 3DSX executed.
5. To test existing titles on the **general** path, physically install archive-v1 with FBI on a clean sample ID. Verify it lists as unregistered. Press X in the archive demo to create the marker, confirm it reads back and close normally. Reopen to verify persistence. If the application archive is missing or unusable, stop. This demo intentionally never formats an archive.
6. With Admin, export and independently verify the marker save, inspect the update preview with no adoption requirement and test rejection for a wrong phrase. Then test optional adoption and confirm it changes neither save nor title and confers no Developer shortcut. Keep the v1 CIA. Confirm archive-v2 overwrite only when identity, capacity, access, version and backup checks agree. Re-export and compare the exact previous digest before launching. Verify the sample still sees the marker. **Do not use a delete-then-reinstall workaround.**
7. Exercise same-layout restore with a verified backup of the disposable marker only. Check the current save is backed up first and verified afterward. Confirm unsupported layouts and secure or uncertain archives are declined for mutation. Test removal only on a disposable fixture with a verified copy and separate consent. A backup cannot guarantee restoration into an absent archive.
8. For diagnostics, use only an existing authorized test crash from the owner's application. Reboot through the console's normal recovery UI and compare symbols with the exact ELF. Do not cause a crash to complete this checklist.
9. On an idle device with all writes complete, verify the two explicit power actions individually, with owner consent. Observe the physical effect separately from the protocol acknowledgment.

## Disable, update and remove

- [ ] Disable via X, close and reboot. Confirm normal local operation and no paired connection. Enable physically, reboot if instructed and check role persistence.
- [ ] Test a reviewed higher manager version with an independently known hash and a **different matching module**. Stage locally, confirm via FBI, apply in the CIA and reboot. Check the previous module and saved config on a powered-off SD copy. Test L to roll back, then L+A to resume the verified version after reboot. Do not force a rollback across Luma versions.
- [ ] Uninstall with L+R+X. Verify the managed override and credentials are removed, the prior external-module flag and unrelated settings are intact, private application files are retained and stock Rosalina boots without the service. Only then remove the manager itself if desired. Check the original boot file digest is unchanged.
- [ ] Keep a per-release failure log. Mark incomplete cases **untested**, including any operation refused by safety checks. Do not call a release hardware-verified based on a subset.
