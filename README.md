# Debian home server for the Xiaomi Mi A2 (jasmine)

Turns a Xiaomi Mi A2 into a small home server. It replaces Android with
Debian 13, a kernel patched for this phone, and **phonectl**, the tools that
install and manage the server.

This is an unofficial project, not affiliated with Debian or Xiaomi.

> **Warning:** installing this erases the phone and can leave it unbootable.
> It is only for the Xiaomi Mi A2 (jasmine), not the Mi A2 Lite or other models.

- **Guides:** run `python3 tools/mkdocs.py` and open `docs/index.html` in a browser. They work offline.
- **Build:** `./build.sh` creates the installer and the system image in `release/`. See `docs/build.html`.
- **Install:** after building, run `python3 release/phonectl-installer.pyz` (keep it next to the `.zip`)
- **Emergencies:** `docs/recovery.html`
- **What is tested:** [Verification](docs/verification.md)

## Forking for another phone

Each fork targets one phone. Keep `phonectl` as the command, package and
service prefix. Start with [device.py](src/phonectl/device.py) for the model,
fastboot product, device tree, firmware path and partition requirements.
The installer, release manifest and installed system use those same values.

Changing the identity alone is not a port. Follow the [porting checklist](PORTING.md)
before building or flashing for another phone.

## Credits

This project builds on the work of others:

- [sdm660-mainline](https://github.com/sdm660-mainline/linux): most of the hardware
  support, including the USB-C work in the `alexeymin` branch and the mobile data
  work in the `setotau` branch
- Joe Mason: the original Mi A2 device tree
- AngeloGioacchino Del Regno, Konrad Dybcio and the other authors named in the
  patch: CPU frequency scaling
- The Linux kernel and Debian projects

## License

The project's own code and documentation are under the [MIT license](LICENSE).
The kernel patches, device tree and configuration in `kernel/` are under
[GPL-2.0](kernel/COPYING), unless a file's own header says otherwise. They
contain work by others, who keep their copyright.

Software and firmware downloaded during the build keep their own licenses.
