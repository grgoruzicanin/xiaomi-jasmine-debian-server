# Xiaomi Mi A2 Home Server

Ubuntu 26.04 LTS running directly on a Xiaomi Mi A2 ("jasmine"), without Android.

- **Guides:** run `python3 tools/mkdocs.py` and open `docs/index.html` in a browser. They work offline.
- **Install:** `python3 release/phonectl-installer.pyz` (keep it next to the `.zip`)
- **Emergencies:** `docs/recovery.html`
- **What is tested:** [Verification](docs/verification.md)
- **Build from source:** `./build.sh`, see `docs/build.html`

## Forking for another phone

Each fork targets one phone. Keep `phonectl` as the command, package and
service prefix. Start with [device.py](src/phonectl/device.py) for the model,
fastboot product, device tree, firmware path and partition requirements.
The installer, release manifest and installed system use those same values.

Changing the identity alone is not a port. Follow the [porting checklist](PORTING.md)
before building or flashing for another phone.
