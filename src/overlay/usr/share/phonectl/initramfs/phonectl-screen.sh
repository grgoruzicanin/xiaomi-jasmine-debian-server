# The screens of the boot script, in the style of tui.py. They are written to
# standard output for a console of 33 x 33 characters; one character on each
# side stays free because the display has round corners.
WHITE='0;1' PLAIN=0 GREY='0;90' RED='0;91' GREEN='0;92' YELLOW='0;93' CYAN='0;96'
ON_ORANGE='1;37;43' ON_CYAN='30;46'

clear_screen() { printf '\033%%G\033[?25l\033[0m\033[2J\033[H\n'; } # UTF-8, no cursor

ink() { printf ' \033[%sm%s\033[0m\n' "$1" "$2"; } # colour, text

plain() { printf ' %s\n' "$@"; }

pair() { printf ' \033[%sm%s\033[%sm%*s\033[0m\n' "$1" "$2" "$3" $((31 - ${#2})) "$4"; } # colour, left, colour, right

rule() { # length
	printf '\033[%sm' "$GREY"
	i=0
	while [ $i -lt "$1" ]; do printf '─'; i=$((i + 1)); done
	printf '\033[0m\n'
}

section() {
	printf ' \033[%sm%s ' "$CYAN" "$1"
	rule $((30 - ${#1}))
}

center() { # colour, text
	printf '%*s\033[%sm%s\033[0m\n' $((1 + (31 - ${#2}) / 2)) '' "$1" "$2"
}

footer() { # lines at the bottom, the first one in yellow
	printf '\033[%d;1H ' $((32 - $#))
	rule 31
	ink "$YELLOW" "$1"
	[ $# -lt 2 ] || plain "$2"
}

usb_error() { # message of usb-net
	ink "$RED" "USB network unavailable"
	case "$1" in
	*"no USB device controller"*) plain "No USB device controller." "Check for USB host mode." ;;
	*) plain "${1#usb-net: }" ;;
	esac
	echo
}

rescue_screen() { # reason, login methods or nothing, fingerprint, USB error or nothing
	clear_screen
	ink "$ON_ORANGE" " RESCUE SYSTEM "
	echo
	ink "$WHITE" "$1"
	echo
	[ -z "$4" ] || usb_error "$4"
	if [ -n "$2" ] && [ -z "$4" ]; then
		section "USB LOGIN"
		plain "1. Connect USB to a computer." "2. Then run:" ""
		ink "$GREEN" "ssh root@172.16.42.1"
		echo
		pair "$PLAIN" "Login" "$WHITE" "$2"
		echo
		section "HOST KEY"
		plain "ED25519 / SHA256"
		fp=${3#SHA256:}
		ink "$WHITE" "$(echo "$fp" | cut -c1-24)"
		ink "$WHITE" "$(echo "$fp" | cut -c25-)"
		echo
		section "COMMANDS"
		pair "$WHITE" "phonectl-mount" "$PLAIN" "Open the disk"
		pair "$WHITE" "reboot-to bootloader" "$PLAIN" "Fastboot"
		pair "$WHITE" "reboot -f" "$PLAIN" "Restart phone"
	else
		[ -n "$2" ] || { ink "$YELLOW" "No stored login"; echo; }
		if [ -z "$4" ]; then
			section "USB INSTALL"
			plain "1. Connect USB to a computer." "2. Open the installer there." ""
			section "FASTBOOT"
			plain "If the phone is not detected:" "Hold Vol- and Power until" "FASTBOOT appears."
		else
			section "FASTBOOT"
			plain "Hold Vol- and Power until" "FASTBOOT appears." "Then run the USB installer on" "the computer."
		fi
	fi
	if [ -n "$2" ]; then
		footer "Restarts after 10 minutes" "without a login."
	else
		footer "Restarts after 10 minutes"
	fi
}

checking_screen() {
	clear_screen
	printf '\033[14;1H'
	center "$ON_CYAN" " HARDWARE CHECK "
	echo
	center "$WHITE" "Testing hardware..."
	echo
	center "$PLAIN" "Read only. No writes."
}

result_screen() { # report file, USB error or nothing
	failed=$(grep -c '^FAIL' "$1")
	total=$(grep -cE '^(ok|FAIL) ' "$1")
	clear_screen
	ink "$ON_CYAN" " HARDWARE CHECK "
	echo
	if [ "$failed" = 0 ]; then
		ink "$GREEN" "All $total checks passed"
	else
		ink "$RED" "$failed of $total checks failed"
	fi
	plain "Nothing was written." ""
	if [ "$failed" != 0 ]; then
		section "FAILED CHECKS"
		grep '^FAIL' "$1" | while IFS= read -r line; do
			line=${line#FAIL }
			name=${line%%:*}
			pair "$RED" "$name" "$PLAIN" "$(echo "${line#*: }" | cut -c1-$((30 - ${#name})))"
		done
		echo
	fi
	[ -z "$2" ] || usb_error "$2"
	section "NEXT STEP"
	if [ -z "$2" ]; then
		ink "$WHITE" "Continue on the computer."
	else
		ink "$WHITE" "Check USB and retry the test."
	fi
	footer "Restarts in 10 minutes"
}
