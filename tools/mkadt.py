#!/usr/bin/env python3
"""Build the minimal Apple Device Tree that the SWEET xnu needs to boot.

Only what the early boot path actually reads (see NOTES.md); every MMIO
address comes from the sweet live FDT. Usage:  mkadt.py OUT.adt [--dump] [--qemu [--smp N]] [--highmem] [--board drg [--cpus8]]

--board drg: Nokia 6.1 Plus (SDM636). Addresses from the DRG live FDT; XNU
runs on the four Gold cores only (16K granule), the shim hands over to 0x100.
"""
import hashlib, os, struct, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import adt  # noqa: E402

# Kernel-managed RAM: above every Qualcomm XPU carve-out (see NOTES.md)
PHYS_BASE = 0xb0000000
MEM_SIZE = 0x4d000000
# Panic log buffer, carved from the TOP of the dram range and exposed to XNU as
# /pram + /chosen/embedded-panic-log-size. Without it, pe_init.c's
# check_for_panic_log() leaves gPanicBase == 0, debug_log_init() bails out twice
# and the kernel hangs right after "kdp_core zlib memory" — reproduced on QEMU
# and independently on ios-fajita.
PANIC_LOG_SIZE = 0x100000
# --highmem (phone only): the whole upper DDR bank. The live FDT memory node is
# <0x80000000 2G>, <0x1_00000000 0xfcc00000>; every fixed reserved-memory
# carve-out is in the low bank and the dynamic pools are limited below 4G.
HIGH_PHYS_BASE = 0x100000000
HIGH_MEM_SIZE = 0xfcc00000
# /arm-io children are relative to this; it must not be 0 (serial_init bails)
SOC_BASE = 0x01000000

GICD, GICD_SIZE = 0x17a00000, 0x10000
GICR, GICR_SIZE = 0x17a60000, 0x100000
FB, FB_SIZE = 0x9c000000, 0x1700000
SWEET_ECID = 0x5357454554000001  # 'SWEET' + 1, synthetic
FB_W, FB_H, FB_STRIDE = 1080, 2400, 1080 * 4
# Internal UFS host (ufshc@1d84000 "ufs_mem"); QEMU virt has none
UFS, UFS_SIZE = 0x01d84000, 0x3000
TIMEBASE = 19200000
VTIMER_INTID = 19
# QEMU virt (-M virt,gic-version=3 -cpu cortex-a76): GICD/GICR and the generic timer's CNTFRQ
QEMU_GICD, QEMU_GICR, QEMU_TIMEBASE = 0x08000000, 0x080a0000, 62500000
QEMU_VTIMER_INTID = 27

# Nokia 6.1 Plus (DRG, SDM636). RAM banks <0x80000000 2G>, <0x1_00000000 0x7e4c0000>;
# every reserved-memory carve-out is in the low bank. GICD and the timer match sweet.
# Kernel RAM: Linux on this phone has one contiguous System RAM range
# acd00000-17e4bffff (device-info/iomem.txt; the last fixed carve-out, pstore,
# ends at 0xacd00000). XNU's RAM must start on a 32 MiB boundary (16K-granule
# L2 block, tools/mkpayload.py virt_base), so it starts at 0xae000000: 3.26 GB.
# Below it stay the shim, the payload window, the eMMC DMA range and the panel.
DRG_PHYS_BASE = 0xae000000
DRG_MEM_SIZE = 0x17e4c0000 - DRG_PHYS_BASE
DRG_GICR = 0x17b00000
DRG_FB, DRG_FB_SIZE = 0x9d400000, 0x2400000   # splash_region, video-mode panel
DRG_FB_H = 2280
DRG_ECID = 0x4452470000000001  # 'DRG' + 1, synthetic
# Gold cluster only: Silver lacks the 16K granule. MPIDR Aff1 = cluster, Aff0 = core.
DRG_GOLD_MPIDRS = (0x100, 0x101, 0x102, 0x103)
# --cpus8 (4 KB-page kernel, patch 0944): every core, Silver CPU0 first (the shim boots XNU there, DRG_BOOT_SILVER).
DRG_ALL_MPIDRS = (0x0, 0x1, 0x2, 0x3, 0x100, 0x101, 0x102, 0x103)
# eMMC host (sdhci@c0c4000 hc_mem / cmdq_mem) and the low-bank DMA range, see the drg-emmc node
DRG_EMMC_HC, DRG_EMMC_CQ = 0x0c0c4000, 0x0c0c5000
DRG_EMMC_DMA, DRG_EMMC_DMA_SIZE = 0x84800000, 0x200000
# Taken next in the low bank: 0x84a00000+2 MiB, DrgGPU's zap window (DRG_GPU_TZ_WINDOW in DrgGPU.cpp)

BOOT_MANIFEST_HASH = hashlib.sha384(b'sweet boot manifest').digest()

# The iOS userland is the iPhone X (iPhone10,3 / D22AP) IPSW. MobileGestalt
# derives product type, device class, home-button-less UI, artwork etc. from
# the root identity and /product of the real D22AP device tree. That tree is
# an Apple artifact (kept out of git): extract it from the IPSW with
#   tools/remotezip.py URL DeviceTree.d22ap.im4p DIR
#   ipsw img4 im4p extract DIR/Firmware/all_flash/DeviceTree.d22ap.im4p -o d22ap.adt
D22AP_ADT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '../research/ipsw-x/d22ap.adt')
# --ios27: the userland is the iPhone 11 (iPhone12,1 / N104AP) iOS 27.2.1 IPSW; its tree is
# Firmware/all_flash/DeviceTree.n104ap.im4p (LZFSE payload), decoded to research/ipsw-27/n104ap.adt (2026-11-30).
N104AP_ADT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '../research/ipsw-27/n104ap.adt')
# root identity (compatible[0..1], model, target-type, target-sub-type), as read from the real trees
IDENTITY = {
    D22AP_ADT: ('D22AP', 'iPhone10,3', 'D22', 'D22AP'),
    N104AP_ADT: ('N104AP', 'iPhone12,1', 'N104', 'N104AP'),
}
PRODUCT_ADT = D22AP_ADT
SEED_LEN = 64       # /chosen/random-seed bytes; 256 with --ios27 (xnu-12377)
# xnu-12377 asserts on use when iBoot did not write /chosen/kernel-ctrr-to-be-enabled (machine_routines.c
# ml_unsafe_kernel_text: assert(_unsafe_kernel_text_initialized); iOS 27 boot #4 panic, caller
# dtrace_sdt_probes_restricted). Its only users on DRG are DTrace and platform tests (PPL is XNU_MONITOR only).
# 1 = what iBoot writes on production iPhones: DTrace treats kernel text as locked and never patches it.
CHOSEN_IOS27 = []


def d22ap_product(path=None):
    path = path or PRODUCT_ADT
    """/product properties of the real D22AP tree, without the syscfg
    placeholders iBoot would fill in (flag bit set) and the node bookkeeping."""
    if not os.path.exists(path):
        print(f'warning: {path} missing, no /product node', file=sys.stderr)
        return None
    root, _ = adt.parse(open(path, 'rb').read())
    for c in root.children:
        if dict((k, v) for k, f, v in c.props).get('name') == b'product\0':
            return [(k, v) for k, f, v in c.props if not f and k not in ('name', 'AAPL,phandle')]
    raise SystemExit(f'{path}: no /product node')

u32 = lambda *v: struct.pack('<%dI' % len(v), *v)
u64 = lambda *v: struct.pack('<%dQ' % len(v), *v)
cstr = lambda s: s.encode() + b'\0'


def node(name, props=(), children=()):
    n = adt.Node()
    n.props = [('name', 0, cstr(name))] + [(k, 0, v) for k, v in props]
    n.children = list(children)
    return n


def build(seed=None, qemu=False, highmem=False, board='sweet', cpus8=False, qemu_smp=1):
    """qemu=True: same tree, but with QEMU virt's GIC addresses and CNTFRQ (tools/qemu-sweet.py)."""
    drg = board == 'drg'
    if drg:
        phys_base, mem_size = DRG_PHYS_BASE, DRG_MEM_SIZE
    else:
        phys_base, mem_size = (HIGH_PHYS_BASE, HIGH_MEM_SIZE) if highmem else (PHYS_BASE, MEM_SIZE)
    # Carve the panic log off the top so the kernel never allocates over it.
    panic_base = phys_base + mem_size - PANIC_LOG_SIZE
    mem_size -= PANIC_LOG_SIZE
    gicd, gicr, timebase = (QEMU_GICD, QEMU_GICR, QEMU_TIMEBASE) if qemu else (GICD, GICR, TIMEBASE)
    if drg and not qemu:
        gicr = DRG_GICR
    fb, fb_size, fb_h = (DRG_FB, DRG_FB_SIZE, DRG_FB_H) if drg else (FB, FB_SIZE, FB_H)
    shim_name = 'drg-shim' if drg else 'sweet-shim'
    # xnu-12377 asks the bootloader for 4 * SHA512_DIGEST_LENGTH = 256 seed bytes and panics with fewer
    # (prng_random.c bootseed_init_bootloader; iOS 27 boot #1: "Expected 256 seed bytes ... but got 64");
    # xnu-8796 (iOS 16) took 64.
    seed = seed if seed is not None else os.urandom(SEED_LEN)
    phandle = iter(range(1, 1000))
    ph = lambda: ('AAPL,phandle', u32(next(phandle)))

    chosen = node('chosen', [
        ph(),
        ('dram-base', u64(phys_base)),
        ('dram-size', u64(mem_size)),
        ('random-seed', seed),
    ] + CHOSEN_IOS27 + [
        ('debug-enabled', u32(1)),
        ('embedded-panic-log-size', u32(PANIC_LOG_SIZE)),
        ('firmware-version', cstr(shim_name)),
        ('system-firmware-version', cstr(shim_name)),
        # iBoot's SHA-384 of the boot manifest; /sbin/mount -P 1 exits unless
        # it exists (bind mounts /private/preboot/<hex>/usr/standalone/firmware,
        # tolerating a missing directory). Fixed stand-in value.
        ('boot-manifest-hash', BOOT_MANIFEST_HASH),
        # libimg4 (cryptexd) aborts "failed to get crypto algorithm" without
        # it; real A11+ device trees say sha2-384.
        ('crypto-hash-method', cstr('sha2-384')),
        # MobileGestalt's screen class: display-scale (u32, default 0) comes
        # from /chosen, the pixel size from IOMobileFramebuffer. Scale 0 makes
        # SpringBoard's FBSDisplayMode "infxinf@0x" invalid. 1080x2400 @3x =
        # 360x800 points (like iPhone X class devices).
        ('display-scale', u32(3)),
        # XNU derives IOPlatformUUID (gethostuuid) from these on arm; without
        # them CFPreferences cannot use kCFPreferencesCurrentHost (no ByHost
        # files), so e.g. DataMigration never records LastSystemVersion and
        # migrates on every boot. Synthetic ECID (not the phone's); chip-id
        # of the A11 that the iPhone X userland expects.
        ('unique-chip-id', struct.pack('<Q', DRG_ECID if drg else SWEET_ECID)),
        ('chip-id', u32(0x8015)),
        # Security status as on a dev-fused, undemoted board (tuple 0,0,1,1):
        # MobileGestalt reads these from /chosen, and mobileactivationd's
        # DeviceType then takes its native "Hactivation" branch (state
        # Activated without an activation record; no SEP, no baseband here).
        ('certificate-production-status', u32(0)),
        ('effective-production-status-ap', u32(0)),
        ('certificate-security-mode', u32(1)),
        ('effective-security-mode-sep', u32(1)),
    ], [node('memory-map', [ph()]),
        # Local boot policy (kern_csr.c): SIP relaxed like `csrutil disable`
        # (lp-sip0: untrusted kexts, unrestricted FS, task_for_pid, kernel
        # debugger, dtrace, nvram), lp-sip1: unauthenticated (unsealed) root.
        # The iOS shared cache is in no trust cache, so dyld can only map it
        # with CSR_ALLOW_UNRESTRICTED_FS (vm_unix.c shared region checks).
        node('asmb', [ph(), ('lp-sip0', u64(0x6f)), ('lp-sip1', u32(1))])])

    # SWEET SMP: all eight cores in physical-core order (0-5 Cortex-A55,
    # 6-7 Cortex-A76), one homogeneous cluster. The kernel defaults to one
    # and uses cpus=N to select an initial prefix (N <= 8).
    # QEMU retains its original single-CPU tree: its MPIDRs differ from sweet.
    # DRG: the four Gold cores (Kryo 260 Gold, one cluster); cpu0 = 0x100 is
    # the core the shim hands the boot to.
    cpu_nodes = []
    # --cpus8: Silver 0x0-0x3 then Gold 0x100-0x103, booted on Silver CPU0. --qemu --smp N: QEMU virt's MPIDRs 0..N-1.
    ncpu = qemu_smp if qemu else 8 if cpus8 else 4 if drg else 8
    for core in range(ncpu):
        # --qemu: QEMU virt's single CPU has MPIDR 0 (else ml_get_cpu_number() = -1 -> assertion)
        mpidr = core if qemu else DRG_ALL_MPIDRS[core] if cpus8 else DRG_GOLD_MPIDRS[core] if drg else core << 8
        cpu_nodes.append(node(f'cpu{core}', [
            ph(),
            ('device_type', cstr('cpu')),
            ('compatible', cstr('qcom,kryo260' if drg else 'qcom,kryo470') + cstr('ARM,v8')),
            ('reg', u32(mpidr)),  # actual MPIDR Aff1:Aff0, NOT logical ID
            ('cpu-id', u32(core)),   # descriptive: XNU assigns IDs by DT order
            ('cluster-id', u32(0)),  # descriptive; see ml_parse_cpu_topology
            ('cluster-type', u32(0)),  # homogeneous CLUSTER_TYPE_SMP, not AMP
            ('die-cluster-id', u32(0)),
            ('cluster-core-id', u32(core)),
            # sweet: distinct per-core L2 nodes in live FDT; DRG Gold: one shared L2
            ('l2-cache-id', u32(0 if drg else core)),
            ('l3-cache-id', u32(0)),     # shared L3
            ('state', cstr('running' if core == 0 else 'stopped')),
            ('timebase-frequency', u32(timebase)),
            # DRG Gold max 1.8 GHz, Silver 1.6 GHz
            ('clock-frequency', u32((1612800000 if cpus8 and mpidr < 0x100 else 1804800000) if drg else
                                    2304000000 if core >= 6 else 1804800000)),
            ('bus-frequency', u32(100000000)),
            ('memory-frequency', u32(1866000000)),
            ('peripheral-frequency', u32(timebase)),
            ('fixed-frequency', u32(timebase)),
        ]))
    cpus = node('cpus', [ph(), ('#address-cells', u32(1)),
                         ('#size-cells', u32(0))], cpu_nodes)

    gic = node('gic', [
        ph(),
        ('compatible', cstr('arm,gic-v3')),
        ('interrupt-controller', b''),
        ('virtual-timer-intid', u32(QEMU_VTIMER_INTID if qemu else VTIMER_INTID)),
        ('reg', u64(gicd - SOC_BASE, GICD_SIZE, gicr - SOC_BASE, GICR_SIZE)),
    ])
    # DRG node names and match strings are Nokia ones; the DRG kernel overlay
    # (xnu/patches-drg/D005) makes the platform expert, CPU, display and
    # console drivers look for them instead of the sweet names.
    io_name = 'drg-io' if drg else 'sweet-io'
    arm_io = node('arm-io', [
        ph(),
        ('device_type', cstr(io_name)),
        ('compatible', cstr(io_name) + cstr('arm-io')),
        ('#address-cells', u32(2)),
        ('#size-cells', u32(2)),
        ('ranges', u64(0, SOC_BASE, 0x100000000 - SOC_BASE)),
    ], [gic,
        # No hardware: watchdogd checks IODeviceTree:/arm-io/wdt for no-pmu and
        # otherwise crashes trying to set the PMU boot stage (customer builds
        # ignore the -wdt_no_pmu boot-arg).
        node('wdt', [ph(), ('no-pmu', u32(1))]),
        # Main display: IOMobileFramebuffer.framework counts /arm-io children
        # with this device_type and reads the canvas size from the node
        # (the presented iPhone X size, see SweetFramebuffer.cpp);
        # the kernel's AppleCLCD matches the compatible string.
        node('disp0', [
            ph(),
            ('device_type', cstr('display-subsystem')),
            ('compatible', cstr('nokia,drg-display' if drg else 'sweet,display')),
            ('canvas-width', u32(1125)),
            ('canvas-height', u32(2436)),
        ])])

    fbcon = node('drg-fbcon' if drg else 'sweet-fbcon', [
        ph(),
        ('reg', u64(fb, fb_size)),
        ('width', u32(FB_W)),
        ('height', u32(fb_h)),
        ('stride', u32(FB_STRIDE)),
    ])

    # bsd/dev/sweet_ufs.c: the UFS host ABL leaves running (absolute physical reg).
    ufs = node('sweet-ufs', [
        ph(),
        ('compatible', cstr('qcom,ufshc')),
        ('reg', u64(UFS, UFS_SIZE)),
    ])

    # pmap_compute_max_asids requires the node even when no overrides are set.
    # An absent pmap-max-asids property selects XNU's own MAX_ASIDS default.
    # No effaceable storage: keybagd then reads /private/var/keybags/systembag.kb
    # as a plain plist instead of decrypting it with the effaceable key.
    defaults = node('defaults', [ph(), ('no-effaceable-storage', u32(1))])

    # MobileGestalt HomeButtonType = IODeviceTree:/buttons home-button-type
    # (D22AP: 2, no Home button; absent = 0 = Home-button device).
    buttons = node('buttons', [
        ph(),
        ('button-names', cstr('volup') + cstr('voldown') + cstr('hold')),
        ('home-button-type', u32(2)),
        ('opposed-power-vol-buttons', u32(1)),
    ])

    product_props = d22ap_product()
    product = [node('product', [ph()] + product_props)] if product_props else []

    # Panic log region. /pram reg = <phys size>; it sits just above the
    # dram-size we expose, so XNU maps it but never allocates into it.
    pram = node('pram', [ph(), ('reg', u64(panic_base) + u64(PANIC_LOG_SIZE))])

    # DRG: eMMC (bsd/dev/drg_emmc.c), not UFS. reg = hc_mem, cmdq_mem of
    # sdhci@c0c4000 in the phone's FDT. dma = a low-bank range outside XNU's
    # RAM: above where ABL puts the ramdisk (ends 0x8441e8c0, boot #8) and
    # below the first reserved region (wlan_msa_guard@85600000); ADMA2 into
    # the low bank is what the shim probe measured working (boot #12).
    emmc = node('drg-emmc', [
        ph(),
        ('compatible', cstr('qcom,sdhci-msm-v5')),
        ('reg', u64(DRG_EMMC_HC, 0x1000, DRG_EMMC_CQ, 0x1000)),
        ('dma', u64(DRG_EMMC_DMA, DRG_EMMC_DMA_SIZE)),
    ]) if drg else None

    # Identity of the iPhone X whose userland runs here: compatible[0] is
    # hw.model/hw.target (D22AP), model is hw.machine/hw.product
    # (iPhone10,3). The board string ('xiaomi,sweet' / 'nokia,drg') is what
    # the platform expert matches.
    soc_compat = (cstr('nokia,drg') + cstr('qcom,sdm636') if drg
                  else cstr('xiaomi,sweet') + cstr('qcom,sm7150'))
    hw_target, hw_model, target_type, target_sub = IDENTITY[PRODUCT_ADT]
    return node('device-tree', [
        ph(),
        ('compatible', cstr(hw_target) + cstr(hw_model) + soc_compat + cstr('AppleARM')),
        ('model', cstr(hw_model)),
        ('target-type', cstr(target_type)),
        ('target-sub-type', cstr(target_sub)),
        ('manufacturer', cstr('Apple Inc.')),
        ('#address-cells', u32(2)),
        ('#size-cells', u32(2)),
    ], [chosen, defaults, cpus, arm_io, fbcon, buttons, pram] + product + ([] if qemu else [emmc] if drg else [ufs]))


if __name__ == '__main__':
    board = sys.argv[sys.argv.index('--board') + 1] if '--board' in sys.argv else 'sweet'
    if board not in ('sweet', 'drg'):
        sys.exit(f'unknown board {board!r} (sweet, drg)')
    if '--ios27' in sys.argv:
        PRODUCT_ADT = N104AP_ADT
        SEED_LEN = 256
        CHOSEN_IOS27 = [('kernel-ctrr-to-be-enabled', u32(1))]
        if not os.path.exists(PRODUCT_ADT):
            sys.exit(f'{PRODUCT_ADT} missing: decode DeviceTree.n104ap.im4p from the iOS 27 IPSW')
    smp = int(sys.argv[sys.argv.index('--smp') + 1]) if '--smp' in sys.argv else 1
    root = build(qemu='--qemu' in sys.argv, highmem='--highmem' in sys.argv, board=board,
                 cpus8='--cpus8' in sys.argv, qemu_smp=smp)
    blob = adt.serialize(root)
    open(sys.argv[1], 'wb').write(blob)
    if '--dump' in sys.argv:
        adt.dump(adt.parse(blob)[0])
    print(f'{sys.argv[1]}: {len(blob)} bytes', file=sys.stderr)
