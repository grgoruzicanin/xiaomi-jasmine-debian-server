# Porting a fork to one phone

Keep `phonectl` for commands, services, packages, paths and release filenames.
Change the hardware assumptions in the fork, not the user interface.

1. **Recovery first.** Never use another phone's partition table or recovery
   files. Rewrite `docs/src/recovery.html` from the target's verified recovery
   procedure. If it includes a partition table (GPT) repair, use the target's
   own official file, with its download link and checksum. Omit the repair if
   you cannot verify it. `tools/mkdocs.py` requires the reviewed guide's literal
   heading to name the configured model and product.
2. **Identity and storage.** Set `src/phonectl/device.py` from the bootloader,
   device tree and stock partition table. Compare `installer/core.py`'s USB
   writes and order with the new layout, including blanked partitions, AVB
   (`tools/mkvbmeta.py`) and the minimum `userdata` size. Review slot attributes,
   disk selection and retry handling in `src/phonectl/gpt.py` and `slots.py`.
   The GPT logical block size is independent of the boot image page size
   (`bootimg.py`) and Android sparse blocks (`tools/mksparse.py`, `put_seed`).
3. **Boot and kernel.** Verify image format, offsets and DTB placement in
   `src/phonectl/bootimg.py` and the command line in `src/overlay/etc/phonectl/`.
   Review `kernel/dts/`, `kernel/config/`, `kernel/patches/` and
   `tests/kernel-config.sh` for the SoC, panel, battery and charging drivers.
   Measure the real CPU clock (a counted loop, not `scaling_cur_freq`): without
   a working frequency driver the cores stay at whatever the bootloader set.
   Compare the voltage each clock rate needs with the stock kernel. Missing
   requests show up as rare wrong results under load, not as errors.
4. **Firmware and peripherals.** Check which firmware the target needs and where
   it comes from: the phone's own partitions (`src/phonectl/wifi.py`), or pinned
   sources in `versions.env` that `packages/build.sh` puts into a package. Prefer
   the phone's own; nothing proprietary is then part of a release. Check the
   board data in `wifi.py`, and `hw.py`, `buttons.py`, `screen.py` and `power.py`
   against actual input, display, thermal and charging interfaces before
   enabling automatic power controls. Some modem firmware restarts every few
   seconds without a diagnostics (DIAG) service on the Linux side.
   Screen proportions differ between phones: check the layout and padding of all
   screens on the target and adjust them.
5. **Buttons.** First list what the phone's firmware does with its buttons by
   itself, during start and while the system runs: fastboot, recovery, other
   download modes, forced restart, and how long each has to be held. These differ
   between phones and usually cannot be turned off. Never give such a button or
   combination a function of the server, and keep the server's hold times well
   below that of the forced restart. If a gesture collides, choose another one
   for the server, also when the phone has other or fewer buttons.
   Gestures are in `src/phonectl/buttons.py`; the names of the input devices are
   in `panel.py`, `phonectl-diag`, `phonectl-validate.sh` and the initramfs
   script `phonectl`, which also reads the buttons for the rescue system. Update
   the button table in `operate.html` and the steps in `install.html` and
   `recovery.html`.
6. **Validate before writing.** Review CPU count, RAM, partition labels and
   peripheral checks in `src/overlay/usr/share/phonectl/initramfs/phonectl-validate.sh`.
   Update hardware fixtures in `tests/unit/`, run `python3 -m pytest tests/unit`
   and `sh tests/integration/select.sh`, then verify the RAM-only hardware
   check on the target if its bootloader supports it.
7. **Test what differs between phones.** Do not assume these from this phone:
   - whether the bootloader counts failed starts, with a kernel that cannot start;
   - every button combination of the firmware, with the server running and during start;
   - whether the rescue system notices the volume buttons in time;
   - restarts with a dock, a charger and a computer already connected;
   - a freeze that only the hardware watchdog can end;
   - hardware video, picture by picture against software decoding, and ffmpeg's
     behaviour with it.
8. **Publish only verified claims.** Replace `docs/verification.md` with results
   for the new phone. Keep its sections and the names and order of its rows, and
   list what has no result under "Not tested".
   In the guides, keep the shared sentences and change only what is different:

   | Guide in `docs/src/` | Specific to the phone |
   |---|---|
   | `install.html` | Model numbers, similar phones, key combinations |
   | `operate.html` | Buttons and firmware combinations, wireless charging, firmware, hardware video |
   | `power.html` | How charging is controlled, safety limit of the charger |
   | `reinstall.html` | What happens when a kernel cannot start |
   | `recovery.html` | Heading, volume buttons, slot repair, way back to Android |
   | `build.html` | Firmware packages and pinned firmware |
   | `limits.html` | All of it |

   Regenerate the guides with `python3 tools/mkdocs.py`.
