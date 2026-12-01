#!/bin/bash
# Live kernel log of a booting DRG phone, armed BEFORE the phone's iOS USB function appears (Git Bash on Windows).
#   tools/drg-livelog-armed.sh [LOGFILE] [BUSID]    defaults: logs/live-<time>.txt, busid 1-4 (the phone's port)
# Why: iOS 27 boot #5 (2026-11-30) showed 1209:0001 for only 9 s (Windows arrival 23:25:11, removal 23:25:20);
# drg-livelog.sh waits for the device, then loads modules and sets the IP, and the attach hit "Device in error
# state". Here everything in WSL runs first (modules, UDP listener, a loop that configures the cdc_ether interface
# the moment it appears), then usbipd attaches with --auto-attach --unplugged as soon as Windows sees the device.
# The phone sends the last 64 KiB of its console first (bsd/dev/drg_usb.c), so a late link still gets the boot.
# Needs WSL running (keep `wsl -u root -- sleep infinity` open). Stop with Ctrl-C / kill.
set -uo pipefail
LOG=${1:-/f/Nokia-HackiOs/logs/live-$(date +%Y%m%d-%H%M%S).txt}
BUSID=${2:-1-4}
U="/c/Program Files/usbipd-win/usbipd.exe"
WLOG=$(echo "$LOG" | sed 's#^/\([a-z]\)/#/mnt/\1/#')	# /f/... -> /mnt/f/...
MSYS_NO_PATHCONV=1 wsl -u root -- modprobe -a usbip-core vhci-hcd cdc_ether 2>/dev/null
# WSL side: UDP listener + interface setup loop, both before the attach
MSYS_NO_PATHCONV=1 wsl -u root -- bash -s "$WLOG" <<'W' &
command -v nc >/dev/null || { echo "nc missing in WSL"; exit 1; }
nc -ukl 5140 > "$1" &
NC=$!
echo "listener up (udp 5140) -> $1"
while kill -0 $NC 2>/dev/null; do
	for d in /sys/class/net/*; do
		[ "$(basename "$(readlink -f $d/device/driver 2>/dev/null)")" = cdc_ether ] || continue
		IF=$(basename $d)
		if ! ip -4 addr show dev $IF | grep -q 192.168.7.1/; then
			ip addr replace 192.168.7.1/24 dev $IF && ip link set $IF up && echo "$(date +%H:%M:%S) interface $IF up (192.168.7.1)"
		fi
	done
	sleep 0.2
done
W
sleep 2
# --auto-attach --unplugged needs an admin `usbipd bind --busid`; the phone is shared by an AutoBind policy for
# 1209:0001 instead, so poll fast and retry the attach while the device is present (2026-11-30: a single attach
# right after arrival got "Device in error state").
echo "waiting for 1209:0001 (busid $BUSID), attach retried every 0.3 s"
until "$U" list 2>/dev/null | grep -qi '1209:0001'; do sleep 0.2; done
echo "$(date +%H:%M:%S) device present"
for i in $(seq 1 100); do
	"$U" attach --wsl --hardware-id 1209:0001 >/tmp/usbipd-attach.txt 2>&1 && { echo "$(date +%H:%M:%S) attached (try $i)"; break; }
	"$U" list 2>/dev/null | grep -qi '1209:0001' || { echo "$(date +%H:%M:%S) device gone after $i tries: $(tail -1 /tmp/usbipd-attach.txt)"; break; }
	sleep 0.3
done
wait
