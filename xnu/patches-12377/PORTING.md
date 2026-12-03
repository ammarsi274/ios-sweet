# DRG kernel series on xnu-12377.121.6 (macOS 26.5 / iOS 27 kernel base)

Ported from xnu/patches (+ drg-overlay.py, xnu/patches-drg) on xnu-8796.141.3. Already DRG-named: no overlay.
Stage scripts pinned to the macos-265 release: libpthread-539.100.4, hfs-715.120.4 (BearSSL unchanged).

| patch | status | note |
|---|---|---|
| 0001-new-clang-drop-removed-auto-var-init-flag | DROPPED | DROPPED: flag already absent upstream |
| 0002-new-clang-backport-UIO_STACKBUF | DROPPED | DROPPED: UIO_STACKBUF upstream since xnu-10002 |
| 0003-drg-framebuffer-serial-console | PORTED | PORTED: 12377 serial_init returns early without a serial-device phandle; fbcon-only path added; enum value 0x10 |
| 0004-drg-machine-config | PORTED | PORTED: new config list (no BCM2837), trap_internal.h include context |
| 0005-non-pac-build-fixes | DROPPED | DROPPED: duplicate reserved10 field fixed upstream (now reserved11) |
| 0006-drg-master-config-open-source-asm-pmap | CLEAN |  |
| 0007-drg-stub-apple-internal-headers | PORTED | PORTED: t_kpc no longer exists in task.c; hunk dropped |
| 0008-drg-fill-closed-lib-gaps-kpc-stub | PORTED | PORTED: label placed before the new ARM64_PROLOG |
| 0009-drg-drop-apple-soc-only-exports | PORTED | PORTED: same symbols removed where present |
| 0010-drg-early-framebuffer-debug | PORTED | PORTED: arm_setup_pre_sign gone; mark before arm_slide_rebase_and_sign_image |
| 0011-drg-physmap-alignment-padding | CLEAN |  |
| 0012-drg-keep-debug-console-after-ttbr0 | CLEAN |  |
| 0013-drg-kmem-rng-without-corecrypto | PORTED | PORTED: the kmem slot RNG moved from vm_kern.c to vm_map_store.c (vm guard objects) |
| 0014-drg-kernel-hmac-prng | PORTED | PORTED: entropy/write_random moved to SHA-512 via g_crypto_funcs; DRG maps SHA512_* to built-in ccsha512_ltc_di (drg_sha512.h); DRG PRNG block kept |
| 0015-drg-unavailable-trust-cache-runtime | PORTED | PORTED: monitor dispatch now has CONFIG_SPTM branch; guards placed by hand (fuzz misplaced the query guard) |
| 0016-drg-device-tree-platform-expert | PORTED | PORTED: files.arm64 lines appended |
| 0017-drg-device-tree-virtual-timer-irq | CLEAN |  |
| 0018-drg-boot-cpu-driver | CLEAN |  |
| 0019-drg-builtin-pthread | CLEAN |  |
| 0020-drg-portable-aes-cbc | CLEAN |  |
| 0021-drg-mockfs-ramdisk-root | CLEAN |  |
| 0022-drg-ramdisk-root-without-iomedia | CLEAN |  |
| 0023-drg-builtin-sha256-for-libkern | CLEAN |  |
| 0024-drg-mockfs-virtual-ramdisk-io | CLEAN |  |
| 0025-drg-builtin-amfi-no-entitlements | CLEAN |  |
| 0026-drg-builtin-hfs | CLEAN |  |
| 0027-drg-bearssl-md5 | CLEAN |  |
| 0028-drg-ufs-root-device | CLEAN |  |
| 0029-drg-unsealed-root-volume | CLEAN |  |
| 0030-drg-ufs-writes | CLEAN |  |
| 0031-drg-read-write-root | CLEAN |  |
| 0032-drg-bearssl-sha1 | CLEAN |  |
| 0033-drg-bearssl-sha384-sha512 | CLEAN |  |
| 0034-drg-ufs-dma-above-4g | CLEAN |  |
| 0035-drg-amfi-entitlements-platform-binaries | CLEAN |  |
| 0036-drg-amfi-cs-signed | CLEAN |  |
| 0037-drg-config-bindfs | CLEAN |  |
| 0038-drg-applekeystore | CLEAN |  |
| 0039-drg-coredump-default-off | CLEAN |  |
| 0040-drg-iowatchdog | CLEAN |  |
| 0041-drg-hfs-link-notes | CLEAN |  |
| 0042-drg-short-exec-log | CLEAN |  |
| 0043-drg-console-crash-log | CLEAN |  |
| 0044-drg-crash-log-reason | CLEAN |  |
| 0045-drg-iowatchdog-pmu-primary | CLEAN |  |
| 0046-drg-iosurface-iomfb | CLEAN |  |
| 0047-drg-persistent-console-log | PORTED | PORTED: _cnputs lost its extern disableConsoleOutput line |
| 0048-drg-devnull-tee | CLEAN |  |
| 0049-drg-iokit-trace | CLEAN |  |
| 0050-drg-sandbox-policy | CLEAN |  |
| 0051-drg-crash-heap-strings | CLEAN |  |
| 0052-drg-hfs-rename-swap | CLEAN |  |
| 0053-drg-crash-scan-springboard | CLEAN |  |
| 0054-drg-process-sampler | CLEAN |  |
| 0055-drg-aks-ext-state-sampler-depth | CLEAN |  |
| 0056-drg-fb-throttled-present | CLEAN |  |
| 0057-drg-no-ext-resolver | CLEAN |  |
| 0058-drg-hid-event-services | CLEAN |  |
| 0059-drg-iphone-identity | CLEAN |  |
| 0060-drg-keys-touch-drivers | CLEAN |  |
| 0061-drg-iphone-x-display-size | CLEAN |  |
| 0062-drg-touch-power-battery | CLEAN |  |
| 0063-drg-goodix-geni-packing | CLEAN |  |
| 0064-drg-priv-work-interval | CLEAN |  |
| 0065-drg-smp-psci | PORTED | PORTED: no sysreg_restore in 12377 (TCR from TCR_EL1_BOOT); die/cluster readprop split; entry after the PV_CTRR #endif |
| 0066-drg-crash-fault-region | CLEAN |  |
| 0067-drg-console-mute | CLEAN |  |
| 0068-drg-surface-lookup-cached | CLEAN |  |
| 0069-drg-ufs-faster | CLEAN |  |
| 0070-drg-pid-hibernate | PORTED | PORTED: pid_hibernate moved to bsd/kern/kern_proc.c |
| 0071-drg-touch-edge | CLEAN |  |
| 0072-drg-usb-probe | CLEAN |  |
| 0073-drg-usb-device-ep0 | CLEAN |  |
| 0074-drg-usb-vbus-override | CLEAN |  |
| 0075-drg-usb-ecm | CLEAN |  |
| 0076-drg-usb-rx-mbuf | CLEAN |  |
| 0077-drg-usb-live-log | CLEAN |  |
| 0078-drg-smp-8-cores | CLEAN |  |
| 0079-drg-display-power | CLEAN |  |
| 0080-drg-net-trace | PORTED | PORTED: rtm is now the RTM macro over rtm_buf |
| 0081-drg-usb-link-state | CLEAN |  |
| 0900-drg-armv80-commpage-cas | CLEAN |  |
| 0901-drg-gic-are-before-gicr | CLEAN |  |
| 0902-drg-emulate-user-lse | CLEAN |  |
| 0903-drg-emmc-root-readonly | CLEAN |  |
| 0904-drg-emmc-root-writes | CLEAN |  |
| 0905-drg-amfi-ioservice | CLEAN |  |
| 0906-drg-perf-counters | CLEAN |  |
| 0907-drg-nokia-keys-layer-blend | CLEAN |  |
| 0908-drg-nokia-only | CLEAN |  |
| 0909-drg-nokia-touch | CLEAN |  |
| 0910-drg-scale-to-panel | CLEAN |  |
| 0911-drg-gpu | CLEAN |  |
| 0912-drg-pmap-page-above-4g | CLEAN |  |
| 0913-drg-emmc-multi-block | CLEAN |  |
| 0914-drg-amfi-dyld-policy | CLEAN |  |
| 0915-drg-fb-vsync-after-copy | CLEAN |  |
| 0916-drg-battery-fuel-gauge | CLEAN |  |
| 0917-drg-backlight | CLEAN |  |
| 0918-drg-usb-ecm | CLEAN |  |
| 0919-drg-power-backlight | CLEAN |  |
| 0920-drg-iosurface-wrap-refused | CLEAN |  |
| 0921-drg-live-log | CLEAN |  |
| 0922-drg-touch-fingers | CLEAN |  |
| 0923-drg-iosurface-row-align | CLEAN |  |
| 0081-drg-12377-master-config | NEW | NEW: MASTER.arm64.drg rebuilt from xnu-12377 MacOSX (PPL-less nos_arm_*, no CPU counters); no closed KDK SoC lib for DRG |
| 0924-drg-ios27-userland | NEW | NEW: arm64e exec on ARMv8.0, unsigned auth rebases (slide v3/v5), 256-byte signal red zone, iOS 27 syscall slots -> enosys (logged once per number), per-PC LSE trap counters |
| 0925-drg-12377-compile-fixes | NEW | NEW: CI runs 46369688394/46373311944/46375926131/46378185222: DRG.h MPIDR core-type fields; sleh ml_interrupt_masked_debug_*; vm_*_xnu.h / vm_map_internal.h includes; crash log via vm_map_region_recurse_64; empty amcc_rorgn_ppl_amcc.c / amcc_rorgn_pv_ctrr.c; no Tightbeam for DRG; ml_device_is_prod_fused returns TRUE; 30 Apple-SoC-only exports (IOMMU pmap, SPTM gen3 DART, IOUnifiedAddressTranslator) removed from Private.arm64.exports |
| 0926-drg-12377-wcomb-normal-nc | NEW | NEW: DRG keeps write-combine = Normal non-cacheable outside the reported DRAM (iOS 27 boot #2 panic: dc zva on the Device-GRE-mapped panic log) |
| 0927-drg-12377-no-processor-start | NEW | NEW: DrgCPU::startAll no longer calls processor_start (12377: no-op returning KERN_FAILURE; ml_processor_register boots each CPU). iOS 27 boot #3 panic: cpu=0 processor_start failed: 5 |
| 0928-drg-12377-klog-to-emmc | NEW | NEW: console ring written raw to userdata +drgklog MiB (default 40960, past the HFS volume, checked) every 2 s for 5 min then 60 s, and at kPEPanicBegin/kPEPanicDiagnosticsDone (polled); TWRP reads it (tools/drg-klog-pull.sh). iOS 27 boots end before logd and the USB log cannot be attached |
| 0929-drg-12377-shared-region-8g | NEW | NEW: DRG arm64 shared region 8 GiB (was 6): the iOS 27 cache spans 0x187948000 + max slide 0x20000000; boot #6 klog: mapping at 0x2ed9a8000 failed kr=0x1 |
| 0930-drg-12377-dyld-pager-arm64e-sandbox | NEW | NEW: DRG dyld pager applies arm64e chained fixups (format 1/9/12/SHARED_CACHE) with unsigned A-key pointers (no PAC); Sandbox op 0x43 (container expected) copies out 0/0 and succeeds. Proven offline: emu27 on iOS 27 launchd (pointer_format 12 at 0x100080000; containermanager abort). |
