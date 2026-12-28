# Native Ubuntu Home Server

## Device-specific information (replace for each phone)
| Property | Value |
|---|---|
| Device and model | Xiaomi Mi A2 |
| Codename | jasmine |
| Bootloader status | Unlocked |
| Target OS | Latest Ubuntu LTS ARM64 |

Convert the specified phone into a reliable, headless mini home server running the target OS natively from the bootloader, without Android, Termux, proot, or virtualization.

## 1. Hardware support
- Cellular networking via SIM, Wi-Fi, Bluetooth, internal storage and display must remain functional.
- Prefer Ethernet, then Wi-Fi, then mobile data, with automatic failover. Select an available SIM automatically and boot normally without one.
- Recover from Wi-Fi firmware hangs and retry lost connections unless deliberately disconnected. Support `hostname.local` discovery.
- Preserve factory radio addresses and Bluetooth pairings across reboots. Use the phone's own firmware and calibration data where needed.
- Support USB-C docks with simultaneous power delivery, Ethernet, USB peripherals, external drives and SD card readers, within hardware limitations.
- Restore USB networking after reconnection and recover stalled powered docks without resetting active peripherals.
- Enable hardware-accelerated video encoding and decoding where supported, without unnecessary background GPU activity or preinstalled media-server software.
- Camera, audio, gyroscope and other unnecessary peripherals are not needed. Implement additional features only if useful for server operation and reasonably straightforward.
- Ensure kernel compatibility with Docker, but do not preinstall Docker.

## 2. Battery and power management
- Use the battery exclusively as a built-in UPS, prioritizing battery longevity.
- Maintain charge between **40–55%**, with configurable thresholds.
- Run directly from external USB-C power whenever connected, within hardware limitations. Avoid deliberately discharging the battery after reaching the upper threshold; recharge only when necessary.
- Prioritize slow, configurable charging without limiting system power. Choose a safe default for each phone based on battery capacity and charger capabilities.
- Pause charging outside safe temperatures and use an independent firmware charge cap where available.
- Where true battery bypass is unavailable, switch charging off in the charger while external power stays in use. Only if that is impossible, use measured battery current to keep net flow near zero under changing loads.
- Safely shut down after a configurable delay (**default: 5 minutes**) following external power loss. Do not start the timer when booting on battery.
- If power returns, cancel pending shutdown or automatically restart if shutdown is already underway or complete.
- Preserve the countdown across service restarts and never mistake missing sensor readings for cable changes.
- Safely shut down on sustained low charge (**default: 10%**) or low voltage while discharging, even with a weak charger connected. Ignore brief dips.
- After low-battery or thermal shutdown, wait for external power and sufficient charge or cooling before restarting.
- Automatically recover from unintentional outages, including kernel freezes, using a hardware watchdog where available.
- Stay off after intentional shutdown by button or `poweroff`, even across cable changes. If firmware forces a charging boot, use a low-power mode without networking or logins.
- Implement configurable thermal protection, including thermal throttling and safe shutdown if battery, CPU or PMIC temperatures remain dangerously high. Preserve existing hardware safety mechanisms.
- Implement charging control, thermal throttling and automatic power-on within verified hardware and firmware capabilities.

## 3. Display and physical controls
- Display a readable, non-interactive status TUI showing battery level, charging state, actual battery current and power, temperatures, CPU/RAM utilization, storage usage, uptime, IP addresses and live network speeds.
- Configure physical buttons as follows:
  - **Power tap:** Toggle display on/off.
  - **Power long press:** Initiate safe shutdown.
  - **Power press while off:** Boot the system.
  - **Volume up/down:** Adjust display brightness.
  - **Hold both volume buttons:** Enter emergency maintenance mode, enable USB networking and display connection instructions.
- Automatically turn off the display after a configurable timeout (**default: 60 seconds**).
- Wake the display for cable changes and power alerts. Limit repeated wakes from loose cables. Show the shutdown countdown, cause and restart conditions.
- Fit validation, maintenance and rescue instructions to the screen without truncating commands or fingerprints. Power down the panel if initialization fails.
- Automatically enable USB maintenance after **5 minutes** offline at startup. Show the SSH host fingerprint and time out maintenance without interrupting active sessions.
- Offer always-on USB networking. Assign the computer an address automatically without changing its default route or DNS.
- Avoid standard fastboot button combinations where technically possible without compromising recovery.

## 4. Installation, updates and recovery
- Verify the exact device variant, SoC, bootloader unlock status, partition layout and recovery mechanism before making any persistent changes.
- Completely replace Android with a minimal Ubuntu LTS installation containing only essential packages and explicitly requested functionality.
- Provide a reproducible installation and build process from a Linux computer over USB.
- Provide one Raspberry Pi Imager-style installer for Linux and Windows. Preconfigure hostname, time zone, account, SSH, Wi-Fi credentials, country and hidden networks, static IP/DNS, cellular APN, SIM PIN and roaming.
- Provide a local-only browser interface and CLI, SSH key import or generation, optional password login and explicit confirmation before erasing data.
- Provide a non-destructive temporary boot or hardware validation stage before permanently flashing, wherever supported.
- Verify all checksums before writing. Reject mismatched releases, devices and partition layouts using checks independent of the release manifest.
- After installation, the phone must automatically boot, connect to the configured network and accept SSH connections without requiring interaction with its display.
- Generate unique host keys, disable root SSH on the normal system and have the installer confirm SSH actually responds.
- Enable automatic Ubuntu security updates. Package device software and kernels as `.deb` files.
- Support complete reinstallation over both USB and remotely through SSH over Wi-Fi, with appropriate automatic rollback and recovery safeguards if installation fails.
- Keep the running system intact during remote installation and clean up interrupted uploads. Preserve settings, `/home`, `/srv` and SSH host keys by default; defer requested data wipes until health checks pass.
- Trial system, kernel and initramfs updates. Roll back on repeated boot failures or sustained network, SSH or battery supervision failures. Also allow manual rollback.
- Verify whether the device uses an A/B partition layout and leverage it where appropriate for reliable updates, reinstallation and recovery. Use an appropriate alternative if A/B partitions are unavailable.
- Provide a USB-only SSH rescue system accessible by buttons or automatically on boot failure, even with a damaged root filesystem. Reuse server credentials and host identity where possible.
- Refresh rescue credentials on normal boot, allow file recovery and retry normal boot after an unattended rescue timeout.
- Preserve USB reflashing for failures before software rollback can run. Verify that the bootloader actually counts failed boots.
- Preserve essential device-specific firmware, calibration data and modem partitions necessary for hardware functionality and recovery.

## 5. Implementation requirements
- All operational settings, including charging thresholds, charging speed, shutdown delays, emergency battery level, thermal protection and display timeout, must be configurable from Linux.
- Use native Ubuntu configuration tools, interfaces and mechanisms wherever possible, while ensuring device-specific functionality is also configurable from Linux.
- Keep `phonectl` commands, packages and services consistent across ports. Centralize device-specific settings and validate configuration changes before applying them live.
- Provide human-readable and JSON status, safe defaults for invalid settings and remote commands for maintenance, rollback and fastboot.
- Expand the filesystem on first boot. Prefer compressed RAM swap (zram), filesystem compression and TRIM to reduce flash wear.
- Avoid suspend if it interrupts networking or battery supervision. Allow offline boot without waiting for a network.
- Leave additional storage protection and management, backup and restore to standard Ubuntu software, which I will configure later.
- Prioritize reliability, minimal resource consumption, battery longevity, security, unattended operation and maintainability.
- Optimize idle power consumption, performance, memory usage, temperatures and long-term stability for continuous server operation.
- Investigate device-specific kernel, firmware, modem, bootloader, charging controller and USB hardware capabilities.
- Prefer maintained mainline Linux support where practical, and pin kernel, firmware and build dependencies for reproducible builds.
- Avoid unnecessary modifications, background services, dependencies and preinstalled software.
- Provide a complete, reproducible implementation rather than just a conceptual guide.
- Clearly document any hardware or firmware limitations that prevent a requirement from being fully implemented. Do not simulate unsupported hardware functionality or compromise hardware safety to achieve it.

## 6. Diagnostics, testing and verification
- Provide a separate, read-only hardware diagnostics and testing utility that generates shareable reports for troubleshooting with other coding agents, while preserving ordinary device testing.
- Include saved kernel crash logs and offer timestamped recording of physical tests. Redact credentials, personal names, network details and device identifiers.
- Thoroughly test all features, failure scenarios and recovery procedures in the available development environment.
- Test power-management behavior, charging thresholds, thermal protection, physical controls, networking, unattended boot, installation, reinstallation and rollback mechanisms wherever possible.
- Simulate power cuts at every update and partition-table write. Verify a bootable fallback remains and test rollback when SSH fails despite a successful boot.
- Test simultaneous dock charging, storage and Ethernet, Bluetooth tethering after reboot, and Docker resource limits and port forwarding.
- Compare hardware decoding against software, including 4K, 10-bit and mid-stream resolution changes where supported. Test concurrent video jobs.
- Clearly distinguish verified software behavior from capabilities that still require physical hardware testing.
- List tests requiring physical user interaction under **Not tested** in `docs/verification.md` until performed and verified.
- Provide straightforward instructions for performing any remaining physical hardware tests and collecting diagnostic reports.
- Iteratively improve the implementation based on testing results, prioritizing stability and reliability over unnecessary features.

## 7. Documentation
Provide concise, polished, offline HTML guides covering:
- Installation and initial configuration.
- Building the image and installation utility from source.
- Normal operation and configuration of all implemented features.
- Battery, power and thermal management.
- Physical buttons and emergency maintenance mode.
- USB and remote SSH reinstallation.
- Updates, rollback and emergency recovery.
- Hardware diagnostics, testing and troubleshooting.
- Known limitations.

Keep a per-device verification record separating hardware results, automated tests, untested features and known failures. Never reuse another phone's recovery files or test results.

Include all steps that must be performed physically on the phone. Keep documentation clear, practical and concise, without unnecessary explanations.

## 8. Execution and deliverables
Start working on this now. Thoroughly investigate, implement, test, iterate and improve the solution. Make the best possible use of the available development environment and tools.

Deliver a complete, maintainable and reproducible implementation, including all source code, build scripts, configuration files, installation utility, diagnostics utility, installation artifacts, documentation and verification results necessary to deploy and operate the server.

**Prioritize a fully functional, reliable implementation over a quick or superficial solution. Be transparent about anything that cannot be implemented.**