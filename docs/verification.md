# Verification

Version 1.0.0, kernel 7.3.11-6, tested on 28 and 29 December 2026 on one Xiaomi Mi A2
("jasmine", 4 GB RAM), with a USB charger.
The tests ran on kernel 7.3.11-5. Revision 6 differs only in the CPU sleep timings in the
device tree.

"Phone" means observed on the real phone, with its log as evidence. "Test" means
an automated test (`tests/`). Open tests are listed under "Not tested".

## Works

| Function | Evidence |
|---|---|
| Building on x86-64 | Packages and image built on Ubuntu 26.04, with the kernel package built there before; the image runs on the phone |
| Login with only a password, no SSH key | Phone: server and rescue system; a login without the password is refused |
| Refusal of other phones, partition layouts, damaged files | Test. Phone: a boot image with a damaged kernel is refused before anything is written |
| Hardware check from memory, nothing written | Phone: 10 of 10 checks, with an earlier build; not repeated with this one |
| Installation over USB, through the browser page | Tested on the Xiaomi 12, with the same installer; on this phone only from the command line |
| Installation over USB, from the command line | Phone: from an x86-64 Linux computer, with an earlier build; not repeated with this one |
| Reinstallation over SSH | Phone, with `phonectl reinstall` on the server; `/home` and SSH identity kept |
| Interrupted upload | Phone: installer closed and connection cut during the upload; partial file removed, running system unchanged |
| Update that does not start | Phone: three starts cut short, previous image restored on the fourth, 77 s in total |
| Kernel that cannot start at all | Phone: a kernel that dies at once is given up after five attempts and the previous version starts by itself, 106 s in total |
| Update that starts but whose SSH is broken | Phone: noticed, previous system back by itself after the deadline (default 600 s), 676 s in total |
| Rollback, back and forth | Phone: to the previous boot image and back again, each confirmed after the restart |
| Heat shutdown | Phone, with the limit lowered to 50 °C: shutdown after 20 s, cooling in off mode, start by itself, 68 s in total |
| Throttling | Phone: 15 minutes of full load without a calculation error reach at most 74 °C, so it is not needed at the normal limit. With the limit lowered to 55 °C full load stays at about 54 °C |
| Emergency shutdown on an empty battery | Phone: clean shutdown at 3.27 V with an Ethernet adapter running from the battery. Test: also at 10 %; starts again only when charged |
| Start by itself from off mode | Phone, with the shutdown for an empty battery and the signal for returning power simulated: three starts of three with network and Bluetooth, 33 to 35 s including the shutdown |
| Power fails and returns within 60 s | Phone: 37 s without power; the battery takes over, the display shows the countdown, and it is cancelled when power returns |
| Power fails for longer | Phone, with the countdown set to 60 s: clean shutdown after 60 s, starts by itself when power returns |
| Started on battery | Phone: starts without a cable, no shutdown countdown; external power recognised when connected later. With the worn battery of this phone one start in three misread the charge as 2 % and shut down again |
| Power returns during the shutdown | Phone: restarts instead of switching off |
| Cable pulled and connected again after a restart of the battery supervision | Phone: both recognised, countdown started and cancelled |
| Off with the power button | Phone: switched off on battery; stays off when the cable is connected; a short press starts the server |
| Battery held between thresholds | Phone: holding at 54 %, 4 mA |
| Battery supervision restarted | Phone: restarted and killed; charging stays off |
| Slow charging | Phone, with the thresholds raised to 54 and 56 %: charged and switched off at the upper threshold. About 290 mA at a setting of 500 mA, because the battery was close to the 4.0 V limit of the charger |
| Processor clocks | Phone: every step measured with a counted loop, up to 1843 and 2208 MHz; no wrong results |
| Kernel crash | Phone: restarts by itself, reachable again after 35 s |
| Frozen kernel | Phone: all processors stopped with interrupts off; the hardware watchdog restarts it, reachable again after 80 s |
| Display, brightness, buttons, maintenance mode | Phone: status screen, brightness in steps, display on and off, maintenance mode with both volume buttons; every press logged |
| Maintenance mode by itself after 5 minutes without network | Phone: saved networks switched off before a start; USB network on after 300 s, Wi-Fi works again afterwards |
| Rescue system with SSH login over USB | Phone, requested by software: reachable after 17 s; login with the password, refused without it; disk opened, files listed |
| Rescue system, started with the volume buttons | Phone: after a forced restart with the power button; login over USB, disk opened, server back afterwards |
| Restart on a computer's USB port | Phone: reachable again after about 30 s; the maintenance network works |
| USB-C dock with its power supply | Phone: Dell WD19TB; powers the phone while it uses the USB devices, battery at rest, 100 MB on a flash drive read back identical |
| Restart with the dock connected | Phone: twice; reachable after 32 s, power, dock and flash drive back by themselves |
| USB drives | Phone: flash drive in an unpowered dock, run from the battery; 200 MB written, read back identical, 7 and 14 MB/s with a USB 2.0 drive |
| USB Ethernet adapter | Phone: ASIX AX88179A, 1000 Mbit/s link, address by DHCP, preferred over Wi-Fi; 12.3 MB/s from the internet |
| Ethernet fails, Wi-Fi takes over, and back | Phone: network cable pulled twice; Wi-Fi within 1 s, back on Ethernet 2 s after the link returns |
| Wi-Fi | Phone: 2.4 GHz; country correct from the first start after a reinstallation over SSH |
| Mobile data | Phone: LTE in the home network, connects by itself after the start; no lost packets, 270 KB/s |
| Wi-Fi fails, mobile data takes over, and back | Phone: Wi-Fi switched off; internet over mobile data after 0.4 s, back on Wi-Fi 3 s after it is switched on. 2 of 287 pings lost |
| Bluetooth, between the two phones | Phone: found, paired, 200 data exchanges without an error |
| Bluetooth headphones | Phone: music, after installing `bluez-alsa-utils`; the first playback after pairing needs a reconnection. No microphone, see `limits.html` |
| Bluetooth tethering | Phone: internet through an iPhone; connected in 4 s, no lost packets, 136 KB/s |
| Hardware video decoding | Phone: H.264, HEVC and VP9, 120 of 120 pictures each identical to software in 1920x1088 and 1280x736, HEVC and VP9 also in 1920x1080 |
| 4K video, resolution changes | Phone, with GStreamer: H.264, HEVC and VP9 in 4K and resolution changes in H.264 and HEVC identical to software, after removing the 8 extra lines in 1080p |
| Hardware video encoding | Phone: H.264 (6 of 6 conversions complete) and HEVC, with the commands in `operate.html` |
| Docker | Phone: container with limits, port forwarding, access from the network; removed again |
| Diagnostics report | Phone: 29 of 29 checks, with a SIM card |
| Start time, memory, storage | Phone: about 15 s to start, about 400 MB in use |

## Not tested

Nothing is open.
