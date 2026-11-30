# DRG (Nokia 6.1 Plus) on iOS 16: what a regular phone user would hit (2026-11-26)

Status words: **works** (seen on the phone), **fixed, not booted** (in source/image, waiting for the next boot),
**started** (hardware answers in a test, nothing in iOS), **not started**, **not possible** (blocked by Apple's
security hardware or services, no way around it on this phone).

## Screen, touch, speed
| Item | Status | Facts | Next |
|---|---|---|---|
| Lock screen / home screen | works | SpringBoard draws, unlock works (boot #31 on) | - |
| Wallpaper drawing on the GPU | fixed, not booted | boot #60: GPU drew ~15 min then backboardd crashed (gralloc1 Lock missing); boot #61: CoreAnimation's rectangle-texture shader did not compile. Both fixed (562d62a, 0e9f40b); the shader fix PASSES on Nokia's driver in TWRP (b8cd79e). libdrgeagl 52bf966b, root r31 | kernel CI + r31 + one boot |
| Smoothness | partly | CPU drawing burns backboardd ~76 s CPU per minute; GPU path skips empty frames and syncs only dirty surfaces (562d62a) | measure on the GPU boot |
| iOS redraws 24 times a second when idle | open | seen with CPU and GPU drawing (boots #59, #60, #61); cause not measured | counters in the next boot's log |
| Ghost touches (bottom-right corner) | fixed, not booted | 2nd+ finger read one byte off (corner clamp 1079,2279); patch 0922 (prechecked) | kernel CI |
| Blur / frosted glass | depends on GPU | none with CPU drawing | check on the GPU boot |
| Rotation (accelerometer), auto-brightness, proximity | not started | no sensor drivers | sensor hub/I2C survey |

## Power and battery
| Item | Status | Facts | Next |
|---|---|---|---|
| Battery percentage | works | DrgBattery: % / mV / mA / temperature in the log | - |
| Charging while on | works | charger state 3, current into the battery measured | - |
| Charging screen when off | works | 2026-11-26: phone off, cable in -> black screen with %; Power 2 s starts iOS | - |
| Power-off slider | not working | needs SpringBoard reverse engineering (REA tool failed to connect) | - |
| Battery drain / heat | open | 43-45 C while idle on CPU drawing (24 redraws/s) | GPU boot should lower it; then measure |
| Boot time | ~72 s to iOS USB | measured #58/#59 | - |

## Radios and media
| Item | Status | Facts | Next |
|---|---|---|---|
| Bluetooth | **firmware load proven in TWRP** | WCN3990 answers; **the full firmware download PASSES in TWRP** through Linux's UART (a3dd0b8): last segment acked 140 ms after it, BD_ADDR read. The shim's own UART receive lost that ack (boot #57). In iOS: Apple's bluetoothd expects Apple's chip, so a whole driver/daemon layer is needed | fix shim UART receive (one diagnostic boot with DRG_HW_TESTS), then an iOS HCI transport |
| Wi-Fi | started | Modem runs in TWRP with Nokia's `rmt_storage` + `tftp_server` (EFS service) and `pd-mapper`; icnss finds "msm/modem/wlan_pd". The WLAN host driver (qca_cld) is not in TWRP's kernel nor in vendor_b, so the radio could not be switched on; the only other kernels on hand are custom-ROM builds (not used). Earlier: modem authenticated under our loader (#56); SMEM read rc -4 (#57) | iOS: modem PIL + EFS server + service locator + a WLAN host (qca_cld protocol over QMI/WMI): large |
| Cellular / SIM / calls / SMS | started | same modem as Wi-Fi; Apple's CommCenter expects Apple's baseband protocol | very large |
| Audio (speaker, earpiece, mic, headphones) | **chain proven in TWRP** | 2026-11-26 under Nokia's kernel: ADSP up, `pd-mapper` (service locator) -> sound card `sdm660-snd-card-drg`; TAS2557 (i2c-7 0x4c) firmware DRG_DVT_v05 loaded; 2 s tone on Nokia's speaker route (TERT_MI2S, MultiMedia1) played to the end, amp rate matched; audible output not confirmed yet. Shim A1's I2C probe failure (#57) is its own bus setup | iOS: ADSP boot (PIL via TZ, as the modem) + APR/GLINK + an IOAudio driver; or the simpler path below |
| Camera | started (data) | **Decoded from Nokia's sensor modules (sensor_open_lib -> sensor_lib_t, 2026-11-26):** main S5K3P9SX I2C 0x10 (8-bit 0x20), front S5K3P9SX 0x10 (other CCI master), aux S5K5E9 0x2d (0x5a); all 400 kHz, 16-bit register addresses, chip ID at register 0x0000 = 0x3109 / 0x3109 / 0x559B. Nokia's sensor modules in vendor_b (libmmcamera_s5k3p9sx_drg_main/front, s5k5e9_drg_aux + EEPROM modules) hold the I2C address, ID register and power sequences; no camera daemon (Android 10 HAL, 32-bit test app only) | read the sensor tables on the PC, then a sensor power-up + ID read |
| GPS | not started | through the modem | after the modem |
| Vibration | not started | - | PMIC haptics survey |
| Flashlight | not started | camera-flash driver exists in TWRP | small, after camera survey |

## Apple services and security hardware
| Item | Status | Why |
|---|---|---|
| Apple ID, iCloud, App Store, iMessage/FaceTime | not possible | need a genuine Apple device identity (SEP, activation); this phone has none |
| Touch ID / Face ID (fingerprint) | not possible | needs Apple's Secure Enclave paired sensor |
| Metal | not possible | Apple GPU only; we use OpenGL ES on Nokia's Adreno driver |
| Clock/date (not Apple-specific) | wrong | no RTC driver: file dates are 1969. On Qualcomm phones the PMIC RTC usually counts from an arbitrary base and Android's time daemon keeps the offset in /data (not measured on this phone); without Wi-Fi/cellular time, a PMIC RTC read alone may not give the real date |

## Order of work (one batch per CI/boot, user rule 2026-11-26)
1. Next boot: kernel CI (0922 touch) + root r31 (GPU fixes). Everything for it is ready; CI needs the user to start it
   (the permission system refused `gh workflow run` while the user was away).
2. Shim: Bluetooth UART receive (diagnostics + Linux msm_serial re-arm), then the hardware tests on in one boot.
3. TWRP studies (no boot): Wi-Fi (icnss + modem), camera sensors, audio I2C, sensors.

## TWRP survey 2026-11-26 (Nokia's kernel 4.4.78, read-only; logs/twrp-survey-1.txt)
- Cameras (msm_sensor DT): main `s5k3p9sx_drg_main`, aux `s5k5e9_drg_aux`, front `s5k3p9sx_drg_front`; CSIPHY x3,
  CSID x4, VFE x2, CPP, EEPROM x3, actuator, flash x3. Sensors are only powered by the camera daemon (regulators
  disabled at 1.7 s).
- Audio: no sound card in TWRP (the codec/DSP path needs the ADSP running).
- Sensors: no accelerometer/light/proximity input device; on SDM636 they sit behind the ADSP sensor hub.
- Wi-Fi: icnss probed (18800000.qcom,icnss), MSA memory 0x85700000 (1 MiB) + guard 0x85600000; WLAN firmware
  runs inside the modem (wcss_msa0).
- RTC: rtc0 = qpnp_rtc reads 1,597,397 s (1970-01-19): an arbitrary base, so a real date needs an offset or network time.
