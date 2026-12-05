/*
 * DRG (Nokia 6.1 Plus) screen brightness for iOS (research/reports/backlight.md).
 *
 * iOS side (CoreBrightness in backboardd, 20H392): -[BLControl findBacklight]
 * matches {IOPropertyMatch: {backlight-control: true}}; the brightness
 * modules are built only if the service conforms to "AppleARMBacklight";
 * _DisplayCreateWithID reads IODisplayParameters -> brightness -> value/min/
 * max (SInt32); without "new-backlight-architecture" the legacy path sets
 * IORegistryEntrySetCFProperties(svc, {brightness: int32, FadePeriod: int32})
 * with min + (max - min) * x. No user client.
 *
 * Hardware: the panel (CTC OTM1911A) uses the PM660L WLED (bl_ctrl_wled,
 * 1..0xfff). PM660L = SPMI SID 3, sink block 0xd900 (PPID 0x3d9): per string
 * 0..2 brightness LSB 0xd957/67/77 = L & 0xff, MSB 0xd958/68/78 = L >> 8,
 * then SYNC 0xd947 = 0x0f, >= 1000 us, 0x00 (HMD leds-qpnp-wled.c). The
 * module setup ABL did (enable, sinks, current) is left alone.
 *
 * SPMI arbiter v3 (as drg_keys.c and the shim's drg_l6_enable): APID map at
 * core 0x800f000 + 0x800 + 4n, observer reads at 0x9400000 + 0x8000 * apid,
 * writes through the channel at 0x8400000 + 0x8000 * apid (WDATA0 +0x10,
 * CMD +0 = addr << 4, STATUS +8), only if the arbiter's ownership table
 * (0x800a000 + 0x700 + 4 * apid, bits 2:0) gives the channel to EE 0. Not
 * measured on this phone yet: logged at start; if not ours, the service is
 * still published (so CoreBrightness runs) but writes are skipped.
 * Boot #53: apid 6, owner EE 0, level 2047 as ABL left it.
 *
 * Display off/on (patch 0919): the panel is an LCD, so black pixels still
 * burn the backlight (#53: 400-900 mA drawn, the screen "off" 22 % of the
 * time). DrgFramebuffer calls drg_backlight_display(): off clears MODULE_EN
 * (ctrl block 0xd800 = PPID 0x3d8, reg 0x46 bit 7, then >= 5 ms), on writes
 * the level, sets MODULE_EN and waits >= 10 ms for the soft start
 * (qpnp_wled_module_en; this phone's node has no lcd-psm-ctrl, so no PSM
 * step). TWRP with its screen timed out reads 0xd846 = 0x00.
 */
#if defined(ARM64_BOARD_CONFIG_DRG)
#include <device/device_types.h>
#include <IOKit/IOLib.h>
#include <IOKit/IOService.h>
#include <libkern/c++/OSData.h>
#include <libkern/c++/OSDictionary.h>
#include <libkern/c++/OSNumber.h>

extern "C" vm_offset_t ml_io_map(vm_offset_t phys_addr, vm_size_t size);   /* as DrgGPU.cpp */

#define BL_CORE_PA      0x0800f000u
#define BL_CNFG_PA      0x0800a000u
#define BL_CHNLS_PA     0x08400000u
#define BL_OBS_PA       0x09400000u
#define BL_STRIDE       0x8000u
#define BL_SINK_PPID    0x3d9u          /* PM660L SID 3, peripheral 0xd9 */
#define BL_CTRL_PPID    0x3d8u          /* PM660L SID 3, peripheral 0xd8 */
#define BL_MODULE_EN    0x46u           /* ctrl block: bit 7 */
#define BL_MIN          16
#define BL_MAX          4095

class AppleARMBacklight : public IOService {
	OSDeclareDefaultStructors(AppleARMBacklight);
public:
	bool start(IOService *provider) APPLE_KEXT_OVERRIDE;
	IOReturn setProperties(OSObject *properties) APPLE_KEXT_OVERRIDE;
	void display(bool on);
private:
	bool spmiSetup(void);
	bool rd(uint8_t reg, uint8_t *v);
	bool wr(uint8_t reg, uint8_t v);
	bool wrCtrl(uint8_t reg, uint8_t v);
	void publish(SInt32 value);
	void publishCalibration(void);
	void apply(SInt32 level);

	vm_offset_t fObs = 0, fChan = 0, fCtrlObs = 0, fCtrl = 0;
	bool fWritable = false, fOff = false;
	SInt32 fValue = BL_MAX;
	unsigned fChanges = 0;
	IOLock *fLock = NULL;
};
OSDefineMetaClassAndStructors(AppleARMBacklight, IOService);

static AppleARMBacklight *gDrgBacklight;

static uint32_t
bl_apid(vm_offset_t core, uint32_t ppid)
{
	for (uint32_t n = 0; n < 512; n++) {
		if (((*(volatile uint32_t *)(core + 0x800u + 4u * n) >> 8) & 0xfffu) == ppid) {
			return n;
		}
	}
	return 0xffff;
}

bool
AppleARMBacklight::spmiSetup(void)
{
	vm_offset_t core = ml_io_map(BL_CORE_PA, 0x1000), cnfg = ml_io_map(BL_CNFG_PA, 0x1000);
	if (!core || !cnfg || *(volatile uint32_t *)core != 0x30000000u) {
		return false;
	}
	uint32_t apid = bl_apid(core, BL_SINK_PPID);
	if (apid == 0xffff) {
		IOLog("DRG BACKLIGHT: WLED sink (PPID 0x3d9) not in the arbiter's map\n");
		return false;
	}
	uint32_t owner = *(volatile uint32_t *)(cnfg + 0x700u + 4u * apid) & 7u;
	fObs = ml_io_map(BL_OBS_PA + BL_STRIDE * apid, 0x1000);
	fChan = owner == 0 ? ml_io_map(BL_CHNLS_PA + BL_STRIDE * apid, 0x1000) : 0;
	fWritable = fChan != 0;
	IOLog("DRG BACKLIGHT: WLED sink apid %u, owner EE %u: %s\n", apid, owner,
	    fWritable ? "brightness control on" : "not ours, read only");
	uint32_t capid = bl_apid(core, BL_CTRL_PPID);
	uint32_t cowner = capid == 0xffff ? 7 : *(volatile uint32_t *)(cnfg + 0x700u + 4u * capid) & 7u;
	if (capid != 0xffff && cowner == 0) {
		fCtrlObs = ml_io_map(BL_OBS_PA + BL_STRIDE * capid, 0x1000);
		fCtrl = ml_io_map(BL_CHNLS_PA + BL_STRIDE * capid, 0x1000);
	}
	IOLog("DRG BACKLIGHT: WLED ctrl apid %u, owner EE %u: %s\n", capid, cowner,
	    fCtrl && fCtrlObs ? "backlight off with the display" : "not ours, stays on");
	return fObs != 0;
}

static bool
bl_wait(vm_offset_t ch)
{
	for (unsigned i = 0; i < 1000; ++i) {
		uint32_t st = *(volatile uint32_t *)(ch + 0x08u);
		__asm__ volatile("dmb oshld" ::: "memory");
		if (st & 1u) {
			return !(st & 0x0eu);
		}
		IODelay(1);
	}
	return false;
}

bool
AppleARMBacklight::rd(uint8_t reg, uint8_t *v)
{
	*(volatile uint32_t *)fObs = (1u << 27) | ((uint32_t)reg << 4);
	__asm__ volatile("dsb osh" ::: "memory");
	if (!bl_wait(fObs)) {
		return false;
	}
	*v = (uint8_t)*(volatile uint32_t *)(fObs + 0x18u);
	return true;
}

bool
AppleARMBacklight::wr(uint8_t reg, uint8_t v)
{
	*(volatile uint32_t *)(fChan + 0x10u) = v;
	__asm__ volatile("dsb osh" ::: "memory");
	*(volatile uint32_t *)fChan = (uint32_t)reg << 4;      /* EXT_WRITEL (0), one byte */
	__asm__ volatile("dsb osh" ::: "memory");
	return bl_wait(fChan);
}

bool
AppleARMBacklight::wrCtrl(uint8_t reg, uint8_t v)
{
	*(volatile uint32_t *)(fCtrl + 0x10u) = v;
	__asm__ volatile("dsb osh" ::: "memory");
	*(volatile uint32_t *)fCtrl = (uint32_t)reg << 4;
	__asm__ volatile("dsb osh" ::: "memory");
	return bl_wait(fCtrl);
}

void
AppleARMBacklight::apply(SInt32 level)
{
	if (!fWritable) {
		return;
	}
	uint8_t lo = (uint8_t)(level & 0xff), hi = (uint8_t)((level >> 8) & 0xf);
	bool ok = true;
	for (uint8_t s = 0; s < 3; s++) {
		ok = wr((uint8_t)(0x57 + 0x10 * s), lo) && ok;
		ok = wr((uint8_t)(0x58 + 0x10 * s), hi) && ok;
	}
	ok = wr(0x47, 0x0f) && ok;
	IODelay(1000);
	ok = wr(0x47, 0x00) && ok;
	if (!ok) {
		IOLog("DRG BACKLIGHT: WLED write failed at level %d\n", (int)level);
	}
}

void
AppleARMBacklight::publish(SInt32 value)
{
	OSDictionary *params = OSDictionary::withCapacity(1);
	OSDictionary *b = OSDictionary::withCapacity(3);
	OSNumber *vmin = OSNumber::withNumber((unsigned long long)BL_MIN, 32);
	OSNumber *vmax = OSNumber::withNumber((unsigned long long)BL_MAX, 32);
	OSNumber *vcur = OSNumber::withNumber((unsigned long long)(UInt32)value, 32);
	if (params && b && vmin && vmax && vcur) {
		b->setObject("min", vmin);
		b->setObject("max", vmax);
		b->setObject("value", vcur);
		params->setObject("brightness", b);
		setProperty("IODisplayParameters", params);
	}
	OSSafeReleaseNULL(vcur);
	OSSafeReleaseNULL(vmax);
	OSSafeReleaseNULL(vmin);
	OSSafeReleaseNULL(b);
	OSSafeReleaseNULL(params);
}

IOReturn
AppleARMBacklight::setProperties(OSObject *properties)
{
	OSDictionary *d = OSDynamicCast(OSDictionary, properties);
	OSNumber *n = d ? OSDynamicCast(OSNumber, d->getObject("brightness")) : NULL;
	if (!n) {
		return kIOReturnSuccess;        /* FadePeriod etc.: accepted, nothing to do */
	}
	SInt32 level = (SInt32)n->unsigned32BitValue();
	if (level < BL_MIN) {
		level = BL_MIN;
	}
	if (level > BL_MAX) {
		level = BL_MAX;
	}
	if (level != fValue) {
		IOLockLock(fLock);
		apply(level);
		fValue = level;
		IOLockUnlock(fLock);
		publish(level);
		if (fChanges++ < 8 || fChanges % 50 == 0) {
			IOLog("DRG BACKLIGHT: level %d (change %u)\n", (int)level, fChanges);
		}
	}
	return kIOReturnSuccess;
}

void
AppleARMBacklight::display(bool on)
{
	if (!fCtrl || !fCtrlObs || !fWritable) {
		return;
	}
	IOLockLock(fLock);
	if (on == !fOff) {
		IOLockUnlock(fLock);
		return;
	}
	bool ok;
	if (on) {
		apply(fValue);
		ok = wrCtrl(BL_MODULE_EN, 0x80);
		IOSleep(10);
	} else {
		ok = wrCtrl(BL_MODULE_EN, 0x00);
		IOSleep(5);
	}
	fOff = !on;
	uint8_t en = 0xee;
	*(volatile uint32_t *)fCtrlObs = (1u << 27) | ((uint32_t)BL_MODULE_EN << 4);
	__asm__ volatile("dsb osh" ::: "memory");
	if (bl_wait(fCtrlObs)) {
		en = (uint8_t)*(volatile uint32_t *)(fCtrlObs + 0x18u);
	}
	IOLockUnlock(fLock);
	IOLog("DRG BACKLIGHT: display %s, MODULE_EN 0x%02x%s\n", on ? "on" : "off", en,
	    ok ? "" : " (write failed)");
}

/*
 * Patch 0932: iOS 27 CoreBrightness needs both to build its display (container):
 * backlight-calibration-parameters {lMax/lMid/lMinProduct, lMax/lMid/lMinPanel: 16.16 nits} and
 * backlight-marketing-table (OSData, uint32 16.16 nits; [0] = min, [50] = mid, [100] = max).
 * LCD-class estimate 2 / 100 / 450 nits (not measured); geometric between the three points.
 */
#define BL_NITS_MIN     (2u << 16)
#define BL_NITS_MID     (100u << 16)
#define BL_NITS_MAX     (450u << 16)
static const uint32_t bl_marketing_table[101] = {
	0x00020000, 0x000229ab, 0x000256ba, 0x00028774, 0x0002bc25, 0x0002f520,
	0x000332be, 0x0003755f, 0x0003bd6d, 0x00040b58, 0x00045f9a, 0x0004bab8,
	0x00051d40, 0x000587cd, 0x0005fb06, 0x0006779f, 0x0006fe5c, 0x00079010,
	0x00082da0, 0x0008d803, 0x00099043, 0x000a5782, 0x000b2ef8, 0x000c17f7,
	0x000d13ec, 0x000e2463, 0x000f4b06, 0x001089a3, 0x0011e22f, 0x001356c5,
	0x0014e9ad, 0x00169d5f, 0x00187486, 0x001a7206, 0x001c98fc, 0x001eecc9,
	0x00217114, 0x002429cd, 0x00271b39, 0x002a49f7, 0x002dbb02, 0x003173c2,
	0x00357a0b, 0x0039d42c, 0x003e88fa, 0x00439fd4, 0x004920b6, 0x004f1441,
	0x005583c9, 0x005c7965, 0x00640000, 0x00670dca, 0x006a3373, 0x006d71b7,
	0x0070c956, 0x00743b16, 0x0077c7c4, 0x007b7031, 0x007f3537, 0x008317b6,
	0x00871894, 0x008b38be, 0x008f7928, 0x0093dad0, 0x00985eb9, 0x009d05ef,
	0x00a1d185, 0x00a6c299, 0x00abda4e, 0x00b119d4, 0x00b68262, 0x00bc1537,
	0x00c1d3a0, 0x00c7bef0, 0x00cdd886, 0x00d421cd, 0x00da9c39, 0x00e1494a,
	0x00e82a8d, 0x00ef4198, 0x00f69012, 0x00fe17ab, 0x0105da21, 0x010dd942,
	0x011616e6, 0x011e94f7, 0x0127556e, 0x01305a4f, 0x0139a5b3, 0x014339c1,
	0x014d18b1, 0x015744cc, 0x0161c06e, 0x016c8e04, 0x0177b00f, 0x01832923,
	0x018efbe9, 0x019b2b1e, 0x01a7b995, 0x01b4aa36, 0x01c20000
};

void
AppleARMBacklight::publishCalibration(void)
{
	static const struct {
		const char *key;
		uint32_t    v;
	} cal[] = {
		{ "lMaxProduct", BL_NITS_MAX }, { "lMidProduct", BL_NITS_MID }, { "lMinProduct", BL_NITS_MIN },
		{ "lMaxPanel", BL_NITS_MAX }, { "lMidPanel", BL_NITS_MID }, { "lMinPanel", BL_NITS_MIN },
	};
	OSDictionary *d = OSDictionary::withCapacity(sizeof(cal) / sizeof(cal[0]));
	if (d) {
		for (unsigned i = 0; i < sizeof(cal) / sizeof(cal[0]); i++) {
			OSNumber *n = OSNumber::withNumber((unsigned long long)cal[i].v, 32);
			if (n) {
				d->setObject(cal[i].key, n);
				n->release();
			}
		}
		setProperty("backlight-calibration-parameters", d);
		d->release();
	}
	OSData *t = OSData::withBytes(bl_marketing_table, sizeof(bl_marketing_table));
	if (t) {
		setProperty("backlight-marketing-table", t);
		t->release();
	}
	IOLog("DRG BACKLIGHT: calibration %u/%u/%u nits, marketing table %u points\n",
	    BL_NITS_MIN >> 16, BL_NITS_MID >> 16, BL_NITS_MAX >> 16,
	    (unsigned)(sizeof(bl_marketing_table) / sizeof(bl_marketing_table[0])));
}

/* DrgFramebuffer (patch 0919): RequestPowerChange from backboardd. */
extern "C" void
drg_backlight_display(int on)
{
	if (gDrgBacklight) {
		gDrgBacklight->display(on != 0);
	}
}

bool
AppleARMBacklight::start(IOService *provider)
{
	if (!IOService::start(provider)) {
		return false;
	}
	fLock = IOLockAlloc();
	if (!fLock) {
		return false;
	}
	if (spmiSetup()) {
		uint8_t lo = 0, hi = 0;
		if (rd(0x57, &lo) && rd(0x58, &hi)) {
			fValue = (SInt32)(lo | (hi & 0xf) << 8);
			if (fValue < BL_MIN) {
				fValue = BL_MIN;
			}
		}
		IOLog("DRG BACKLIGHT: string 0 level %d (as ABL left it)\n", (int)fValue);
	} else {
		IOLog("DRG BACKLIGHT: SPMI not reachable; published without control\n");
	}
	setProperty("backlight-control", kOSBooleanTrue);
	publish(fValue);
	publishCalibration();
	gDrgBacklight = this;
	registerService();
	return true;
}
#endif /* ARM64_BOARD_CONFIG_DRG */
