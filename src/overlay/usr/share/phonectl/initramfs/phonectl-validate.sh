# Hardware validation from a temporary boot (fastboot boot). Reads only: no
# partition is mounted or written. The installer fetches the report from
# http://172.16.42.1/report.txt and then sends the phone back to fastboot.

R=$W/report.txt

check() { # name, command: writes "ok|FAIL name: detail"
	name=$1
	shift
	if out=$("$@" 2>&1); then echo "ok   $name: $out"; else echo "FAIL $name: $out"; fi >>$R
}

info() { echo "info $1: $2" >>$R; }

read -r compatible soc_id soc </usr/lib/phonectl/device
v_device() { tr '\0' '\n' </proc/device-tree/compatible | grep -Fx "$compatible"; }
v_soc() { [ "$(cat /sys/devices/soc0/soc_id)" = "$soc_id" ] && echo "$soc, revision $(cat /sys/devices/soc0/revision)"; }
v_cpu() { n=$(grep -c ^processor /proc/cpuinfo); echo "$n cores"; [ "$n" = 8 ]; }
v_ram() { m=$(awk '/MemTotal/{print int($2/1024)}' /proc/meminfo); echo "$m MiB"; [ "$m" -gt 3300 ]; }
v_storage() {
	s=$(cat /sys/class/block/"$(basename "$(readlink -f /dev/disk/by-partlabel/userdata)")"/size) || return 1
	echo "userdata $((s / 2097152)) GiB"
	dd if=/dev/disk/by-partlabel/userdata of=/dev/null bs=1M count=64 2>/dev/null
}
v_partitions() {
	for p in boot_a boot_b vbmeta_a vbmeta_b userdata persist modem_a modem_b vendor_a vendor_b bluetooth_a bluetooth_b; do
		[ -b "$(readlink -f /dev/disk/by-partlabel/$p)" ] || { echo "$p is missing"; return 1; }
	done
	echo "all present"
}
v_display() { cat /sys/class/graphics/fb0/virtual_size && ls /sys/class/backlight; }
v_buttons() {
	n=$(cat /sys/class/input/event*/device/name | tr '\n' ' ')
	echo "$n"
	case "$n" in *pm8941_pwrkey*) ;; *) return 1 ;; esac
	case "$n" in *pm8941_resin*) ;; *) return 1 ;; esac
	case "$n" in *gpio-keys*) ;; *) return 1 ;; esac
}
v_usb() { ls /sys/class/udc; }
v_thermal() {
	n=0
	for z in /sys/class/thermal/thermal_zone*; do [ -r "$z/temp" ] && n=$((n + 1)); done
	echo "$n sensors"
	[ $n -ge 10 ]
}
v_watchdog() { cat /sys/class/watchdog/watchdog0/identity; }

validate() {
	dmesg -n 1 # the display is for the result
	mkdir -p $W
	setfont -d -C /dev/tty1 /usr/share/consolefonts/rescue.psf.gz 2>/dev/null
	echo "phonectl: hardware check" >/dev/kmsg
	display checking_screen
	{
		echo "PHONECTL-VALIDATION 1"
		echo "info kernel: $(uname -r)"
		echo "info slot: $(arg androidboot.slot_suffix)"
		echo "info model: $(tr -d '\0' </proc/device-tree/model)"
	} >$R
	check device v_device
	check soc v_soc
	check cpu v_cpu
	check memory v_ram
	check partitions v_partitions
	check storage v_storage
	check display v_display
	check buttons v_buttons
	check usb v_usb
	check thermal v_thermal
	v_watchdog >/dev/null 2>&1 && info watchdog "$(v_watchdog)" || info watchdog "not available"
	info "kernel errors" "$(dmesg -r | grep -cE '^<[0-3]>')"
	echo "END" >>$R
	start_usb
	web_server
	display result_screen $R "$err"
	sleep 600
	reboot -f
}
