# Gold CPU speed on the Nokia 6.1 Plus (DRG, SDM636): facts so far

iOS runs on the 4 Gold cores (Silver cannot run XNU: no 16K granule). They run at **614.4 MHz** because nothing
programs the frequency manager: ABL leaves the Gold PLL at L = 0x20 (32 × 19.2 MHz) and OSM off with an empty table
(shim readout, boot #19). Under Linux (TWRP, 2026-11-01) the same cores run at up to **1,804.8 MHz**. Every panel
refresh costs ~27–29 ms of CPU at 614 MHz (DRG PERF fb, boots #39/#44), so the CPU speed is the main lag lever.

## Measured in TWRP (Linux, governor `performance`, Gold at 1,804.8 MHz)

- cpufreq Gold (cpu4–7): 1,113,600 / 1,401,600 / 1,747,200 / **1,804,800 kHz**. Silver (cpu0–3): 633.6 … 1,612.8 MHz.
- CPR (debugfs cpr3-regulator/apc1, this chip's fuses): speed bin 3, CPR revision 2, fuse combo 26;
  hardware closed loop on (`use_hw_closed_loop 1`). Regulator `apc1_perfcl_corner` at corner 5.
- Gold corners (µV), this chip:

  | corner | floor | open-loop = ceiling |
  |---|---|---|
  | 1, 2 | 640000 | 680000 |
  | 3 | 696000 | 736000 |
  | 4 | 768000 | 808000 |
  | **5** | 768000 | **824000** |
  | 6 | 856000 | 920000 |
  | 7 | 888000 | 928000 |
  | 8 | 872000 | 872000 |

- TWRP has no /dev/mem: SAW/OSM registers cannot be read there.

## Device tree (device-info/fdt.dts)

- OSM `qcom,perfcl-speedbin3-v0` rows (freq, freq_data, override, mem-acc, corner); freq_data's low byte is the PLL L:

  | MHz | L | corner |
  |---|---|---|
  | 300 | (GPLL0 source) | 1 |
  | 1,113.6 | 0x3a = 58 | 2 |
  | 1,401.6 | 0x49 = 73 | 3 |
  | 1,747.2 | 0x5b = 91 | 4 |
  | **1,804.8** | **0x5e = 94** | **5** |

- CPRh `cprh-ctrl@179c4000` ("apc1", cpr_ctrl 0x179c4000, fuses 0x784000): `qcom,cpr-hw-closed-loop`,
  `voltage-base 0x61a80` (400 mV), `voltage-step 0xfa0` (4 mV), `qcom,cpr-saw-use-unit-mV`, APM threshold/crossover
  0xd4e40 (872 mV); panic regs PERF_CPRH_STATUS 0x179c7aa4, APCLUS1_L2_SAW4_PMIC_STS 0x17812c18.
- SAW `qcom,spm@178120000` "gold-l2", reg 0x17812000: vctl-port 0, phase-port 1, pfm-port 2, vctl-timeout 500 µs,
  avs-ctl 0x01010031, avs-limit 0x04580458 (0x458 = 1112: consistent with mV levels).

## HMD sources (research/hmd-ref, research/hmd-drg-kernel)

- SAW v4 register offsets (msm-spm.c `msm_spm_reg_offsets_saw2_v4_1`): ID 0xC04, SPM_STS 0xC0C, STS2 0xC10, AVS_STS 0xC14,
  **PMIC_STS 0xC18**, RST 0xC1C, **VCTL 0x900**, AVS_CTL 0x904, AVS_LIMIT 0x908, PMIC_DATA_0..5 0x40..0x54, VERSION 0xFD0.
- `msm_spm_drv_set_vdd`: AVS off, RST = 1, VCTL / PMIC_DATA_3 low byte = level (port 0), poll PMIC_STS until bits 16–17
  are 0 and the low byte equals the level. This generic path holds an **8-bit** level, which cannot be a mV value
  like 824, so on this chip the Gold voltage is driven by OSM + CPRh hardware, not by this path.

## Read-only probe, boot #46 (shim 49e621e, under iOS, from the boot core)

- Gold clock measured **600.1 MHz** (PMCCNTR 0x92839 kHz over 10 ms); PLL L = 0x20 (614.4 MHz nominal).
- Gold PLL 0x17816000, raw (offsets not yet mapped to names): +0x00 0x7, +0x04 (L) 0x20, +0x08 0, +0x0c 0xf,
  +0x10 0x200d4828, +0x14 0x6, +0x18 0x1c000000, +0x1c 0x4000, +0x2c 0x10000, the rest 0.
- SAW4 gold-l2 0x17812000: ID 0x2020016f, VERSION 0x40010001 (v4.1), SPM_CTL 0x0020000d, 0x04 0x3c11840a,
  0x0c 0x14, **VCTL 0, AVS_CTL 0, AVS_LIMIT 0, 0x90c 0**, PMIC_DATA_0 0x03030080, PMIC_DATA_1 0x00030000, 2..5 0,
  SPM_STS 0xd97b3000, STS2 0, AVS_STS 0, **PMIC_STS 0**.
  So under iOS nothing has driven the Gold rail through the SAW since reset (no level ever sent, AVS off), and
  OSM/CPRh are idle: the rail is at the level ABL/RPM left it at. That level is not visible from the SAW.
- TWRP: no `/sys/kernel/debug/spmi`; the Gold CPR regulator only reports corner 5 and `use_hw_closed_loop 1`.

## Voltage encoding (Nokia/HMD sources, research/hmd-ref)

- `cpr3-regulator.c`: with `qcom,cpr-saw-use-unit-mV` (set for apc1) the CPRh PMIC step size is step_volt/1000 =
  4, i.e. the SAW carries **millivolts**.
- `spm-regulator.c`: PM660-class FTS426 bucks (TYPE 0x1C, SUBTYPE 0x0A) take the level in mV
  (`roundup(uV, 4000)/1000`), 16 bits: VOLTAGE_LB/UB 0x40/0x41, VOLTAGE_VALID_LB/UB 0x42/0x43; range 320–1352 mV,
  4 mV step. That matches AVS_LIMIT 0x458 = 1112 mV.
- Still to measure: which PM660 buck feeds Gold (TYPE/SUBTYPE scan of the bucks over SPMI) and its current
  VOLTAGE_VALID (read-only SPMI read in the shim, arbiter `qcom,spmi@800f000`, sources in research/hmd-drg-kernel).

## PMIC buck scan, boot #47 (shim af656d9)

- PM660 S1/S2/S3 (peripherals 0x14/0x17/0x1a, FTS426, owner EE 0) are the CPU rails (no RPM resource, no other
  node). S1 off (872 mV set); **S2 and S3 on at 868 mV** (setpoint = valid). Units confirmed as mV against the RPM
  rails (S4 1,840, S5 1,296). So the Gold rail is at 868 mV, above the 824 mV this chip needs at 1,804.8 MHz.
- Image #48 (shim 147ccda) raises the PLL to L 0x5e at boot, voltage unchanged, via the Gold RCG
  (0x17811050/54) and GPLL0, per HMD's clk-cpu-osm.c; see BOOTLOG.

## Done, boot #49 (shim 7f33117): Gold at 1,805.1 MHz

- ABL runs Gold on GPLL0 (RCG CFG 0x401 = source 4, 600.1 MHz); the Gold PLL is idle at L 0x20.
- The shim sets the idle PLL to L 0x5e (MODE 0 → L → 2 → 10 µs → 6 → 75 µs → 7), then the RCG to PLL early (0x501:
  1,805,110 kHz measured) and PLL main (0x301: **1,805,138 kHz**). Rail unchanged at 868 mV (S2/S3).
- Not done: OSM/CPRh/LMh (no frequency scaling, no hardware thermal throttling by OSM; XNU idles the cores with WFI).

## Open (no guessing on the CPU rail)

1. The PMIC data format the Gold SAW sends, and the voltage ABL leaves at 614 MHz.
2. The rail behind it (which PM660 buck) and its register format.
3. The Gold PLL's safe update sequence (clk-alpha-pll.c / clk-cpu-osm.c), or a switch to a safe source while reprogramming.

Next step: one **read-only** shim run (no writes) that prints SAW4 (ID, VERSION, VCTL, PMIC_DATA_0..5, PMIC_STS, AVS_*),
the Gold PLL registers, OSM state and CPRh status, and a timed loop to measure the real CPU clock. From those values:
voltage path and encoding, then a second run that raises voltage first (verified), then frequency.
