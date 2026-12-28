# Verification

Version 1.0.0, kernel 7.3.11-5, tested on 28 December 2026 on one Xiaomi Mi A2
("jasmine", 4 GB RAM), with a USB charger.

"Phone" means observed on the real phone, with its log as evidence. "Test" means
an automated test (`tests/`). Open tests are listed under "Not tested".

## Works

| Function | Evidence |
|---|---|
| Building on x86-64 | Packages and image built on Ubuntu 26.04, with the kernel package built there before; the image runs on the phone |
| Login with only a password, no SSH key | Phone: server; a login without the password is refused. Rescue system: not tested |
| Refusal of other phones, partition layouts, damaged files | Test |
| Reinstallation over SSH | Phone, with `phonectl reinstall` on the server; `/home` and SSH identity kept |
| Update that starts but whose SSH is broken | Phone: noticed, previous system back by itself after the deadline (default 600 s), 676 s in total |
| Emergency shutdown on an empty battery | Test: shuts down at 10 % or low voltage, starts again only when charged |
| Battery held between thresholds | Phone: holding at 54 %, 4 mA |
| Processor clocks | Phone: every step measured with a counted loop, up to 1843 and 2208 MHz; no wrong results |
| Kernel crash | Phone: restarts by itself, reachable again after 35 s |
| Wi-Fi | Phone: 2.4 GHz; country correct from the first start after a reinstallation over SSH |
| Hardware video decoding | Phone: H.264, 120 of 120 pictures identical to software in 1920x1088 and 1280x736 |
| Hardware video encoding | Phone: H.264 (6 of 6 conversions complete) and HEVC, with the commands in `operate.html` |
| Docker | Phone: container with limits, port forwarding, access from the network; removed again |
| Diagnostics report | Phone: 28 of 29 checks, no SIM card |
| Start time, memory, storage | Phone: about 15 s to start, about 400 MB in use |

## Not tested

| Function | How to test |
|---|---|
| Hardware check from memory, nothing written | `install.html`: choose the check before installing |
| Installation over USB, through the browser page | `install.html` |
| Installation over USB, from the command line | `install.html`, "command line" |
| Interrupted upload | Close the installer during the upload of a reinstallation over SSH |
| Update that does not start | Cut the first three starts of an update short |
| Kernel that cannot start at all | Install a boot image with a damaged kernel |
| Rollback, back and forth | `sudo phonectl rollback` after an update with a different boot image, twice |
| Power fails and returns within 60 s | `power.html` |
| Power fails for longer | `power.html` |
| Power returns during the shutdown | `power.html` |
| Started on battery | Start without a cable |
| Off with the power button | `power.html` |
| Heat shutdown | `power.html`, with a lowered limit |
| Throttling | Full load for 15 minutes |
| Battery supervision restarted, cable pulled and connected again | Restart `phonectl-powerd`, then replug the cable |
| Slow charging | Let the battery fall below the lower threshold |
| Frozen kernel | Stop all processors; the hardware watchdog has to restart the phone |
| Display, brightness, buttons, maintenance mode | `operate.html`; switching maintenance mode on and off over SSH works |
| Maintenance mode by itself after 5 minutes without network | Switch the access point off |
| Rescue system with SSH login over USB | `recovery.html` |
| Mobile data | Needs a SIM card; the modem is found |
| Wi-Fi fails, mobile data takes over, and back | Needs a SIM card |
| Ethernet fails, Wi-Fi takes over, and back | Pull the cable of a USB Ethernet adapter |
| USB-C dock with its power supply | Needs a dock |
| Restart with the dock connected | Needs a dock |
| Restart on a computer's USB port | Restart while connected to a computer |
| USB Ethernet adapter | Needs an adapter |
| USB drives | Needs a drive |
| Bluetooth | Pair a device; the adapter is on and has its factory address |
| Hardware video decoding: HEVC and VP9 | Compare with software decoding, picture by picture |
| 4K video, resolution changes | `operate.html`, with GStreamer |
