# Verification

Version 1.0.0, kernel 7.3.11-1 to 7.3.11-5, tested on 26 to 28 December 2026 on one Xiaomi Mi A2
("jasmine", 4 GB RAM), with a USB charger and with a computer's USB port.

"Phone" means observed on the real phone, with its log as evidence. "Test" means
an automated test (`tests/`). Open tests are listed under "Not tested".

## Works

| Function | Evidence |
|---|---|
| Hardware check from memory, nothing written | Phone: 10 of 10 checks |
| Installation over USB, from the command line | Phone, command line installer on x86-64 CachyOS |
| Building on x86-64 | Built in an Ubuntu 26.04 container; the image runs on the phone |
| Login with only a password, no SSH key | Phone: server, remote reinstallation and rescue system; a login without the password is refused |
| Refusal of other phones, partition layouts, damaged files | Test |
| Reinstallation over SSH | Phone, from the command line: 33 s plus the restart; `/home` and SSH identity kept |
| Interrupted upload | Phone: running system unchanged; the partial file stays until the next upload |
| Update that does not start | Phone: three starts cut short, previous image restored on the fourth |
| Kernel that cannot start at all | Phone: the bootloader gave up after five attempts and started the previous version, 70 s in total |
| Update that starts but whose SSH is broken | Phone: noticed, previous system back after the deadline (default 600 s) |
| Rollback, back and forth | Phone |
| Power fails and returns within 60 s | Phone: countdown cancelled |
| Power fails for longer | Phone: safe shutdown after 60 s, starts by itself when power returns |
| Power returns during the shutdown | Phone: restarted by itself |
| Emergency shutdown on an empty battery | Test: shuts down at 10 % or low voltage, starts again only when charged |
| Started on battery | Phone |
| Off with the power button | Phone: stays off after plugging in; button starts it |
| Heat shutdown | Phone, with the limit lowered to 55 °C: shutdown, cooling in off mode, start by itself |
| Throttling | Phone, with the limit lowered to 55 °C: full load settles at 52 to 55 °C. At the normal limit it is not needed: full load reaches about 73 °C |
| Battery held between thresholds | Phone: 3 mA while holding |
| Slow charging | Phone: 192 mA at a setting of 200 mA; 262 mA at a setting of 500 mA, limited by the computer's USB port |
| Processor clocks | Phone: every step measured with a counted loop, up to 1843 and 2208 MHz; no wrong results under changing load |
| Kernel crash | Phone: restarts by itself, reachable again after 35 s |
| Frozen kernel | Phone: hardware watchdog restarts it, reachable again after 80 s |
| Display, brightness, buttons, maintenance mode | Phone |
| Maintenance mode by itself after 5 minutes without network | Phone |
| Rescue system with SSH login over USB | Phone: with the password; started with the volume buttons; disk opened, files listed |
| Wi-Fi | Phone: 5 GHz, about 270 Mbit/s through SSH |
| Mobile data | Phone: Telemach (Croatia) SIM without PIN, 4G, about 15 Mbit/s |
| Wi-Fi fails, mobile data takes over, and back | Phone: 0 of 64 pings lost |
| Ethernet fails, Wi-Fi takes over, and back | Phone: 0 of 136 pings lost with the adapter switched off and on in software. Cable pulled: changes over and back, less than 1 s interruption with `ignore_routes_with_linkdown`, set by hand for the test |
| USB-C dock with its power supply | Phone: a powered Dell WD19TB supplied it while a flash drive and an Ethernet adapter were in use; everything back 6 s after reconnecting |
| Restart with the dock connected | Phone: Ethernet adapter and flash drive work again without replugging. Needs kernel 7.3.11-5 |
| Restart on a computer's USB port | Phone |
| USB Ethernet adapter | Phone: UGREEN ASIX AX88179A on the dock: connected by DHCP, reached the internet, took priority over Wi-Fi; about 210 Mbit/s through SSH |
| USB drives | Phone: detected (Verbatim flash drive) and mounted on the dock; 200 MB written and read back identical |
| Bluetooth | Phone: factory address, finds devices |
| Hardware video decoding | Phone: H.264, HEVC and VP9 identical to software. Needs kernel 7.3.11-4 |
| Hardware video encoding | Phone: H.264 and HEVC in 1080p, also while other video jobs run. Needs kernel 7.3.11-4 |
| 4K video, resolution changes | Phone: identical to software decoding; resolution changes with GStreamer |
| Docker | Phone: container with limits, port forwarding, access from the network; removed again |
| Diagnostics report | Phone: 29 of 29 checks |
| Start time, memory, storage | Phone: about 15 s to start, about 450 MB in use, about 320 MB/s writing |

## Not tested

| Function | How to test |
|---|---|
| Bluetooth data and audio | Pair a device |

## Does not work

- **No real battery bypass.** The charger can stop charging, but not disconnect the
  battery; the software uses it to keep the battery current near zero.
