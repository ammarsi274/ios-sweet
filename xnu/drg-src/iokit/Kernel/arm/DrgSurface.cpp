/*
 * Built-in IOSurface for DRG.
 *
 * Apple's IOSurface kext is closed. IOSurface.framework (iOS 27) finds
 * IOServiceNameMatching("IOCoreSurfaceRoot"), opens it with type 0 and
 * talks to the user client below:
 *
 *   sel 13  limits: struct out 0x28, u16 at +0x22 must be 1 (ABI version),
 *           +0 offset alignment mask, +4 bytes-per-row alignment mask,
 *           +8/+0x10/+0x18 max bytes per row / width / height, +0x20 detach mode
 *   sel 0   create: scalar [parent id], struct in = serialized property
 *           dictionary (binary or XML), struct out = lock result (0xc68)
 *   sel 4   lookup by id: scalar [id], struct out = lock result
 *   sel 34  lookup by mach port: scalar [port name], struct out = lock result
 *   sel 35  create mach port: scalars [id, options], scalar out [port name]
 *   traps   0/1 use count +/- (id, category), 2 lock / 3 unlock
 *           (id, options, &seed), 4/5 release (id)
 *
 * The lock result tells the library where the surface lives in the
 * caller's address space: +0 pixels, +8 shared state page (registry id,
 * seed at +0xc), +0x10 timestamps, then id, sizes and geometry (layout in
 * drg_surface_fill_result). Every surface is wired kernel memory mapped
 * into each task that creates or looks it up; mappings are counted per
 * client and dropped on release or close.
 *
 * Values, notifications, accelerators and shared events are accepted and
 * ignored (logged once per selector).
 */
#include "DrgSurface.h"

#if defined(DRG)
#include <IOKit/IOService.h>
#include <IOKit/IOUserClient.h>
#include <IOKit/IOKitKeys.h>
#include <IOKit/IOLib.h>
#include <IOKit/IOLocks.h>
#include <IOKit/system.h>
#include <libkern/c++/OSArray.h>
#include <libkern/c++/OSDictionary.h>
#include <libkern/c++/OSNumber.h>
#include <libkern/c++/OSUnserialize.h>
#include <sys/proc.h>

enum {
	kDrgSurfaceCreate             = 0,
	kDrgSurfaceLookup             = 4,
	kDrgSurfaceLimits             = 13,
	kDrgSurfaceLookupFromPort     = 34,
	kDrgSurfaceCreatePort         = 35,
	/* answered with a lock result the framework builds a client from (patch 0920) */
	kDrgSurfaceCreateChild        = 1,
	kDrgSurfaceWrapClientImage    = 6,
	kDrgSurfaceWrapClientMemory   = 7,
};

enum {
	kDrgSurfaceTrapIncrementUse   = 0,
	kDrgSurfaceTrapDecrementUse   = 1,
	kDrgSurfaceTrapLock           = 2,
	kDrgSurfaceTrapUnlock         = 3,
	kDrgSurfaceTrapRelease        = 4,
	kDrgSurfaceTrapReleaseFailed  = 5,
};

#define DRG_SURFACE_RESULT_SIZE       0xc68   /* iOS 27; iOS 16.7 was 0xa68 */
#define DRG_SURFACE_RESULT_PLANES     0x88    /* first plane record in the lock result */
#define DRG_SURFACE_RESULT_PLANE_SIZE 0x98
#define DRG_SURFACE_MAX_ID            4096
#define DRG_SURFACE_MAX_DIM           16384
#define DRG_SURFACE_MAX_ALLOC         (256u << 20)
#define DRG_SURFACE_MAX_PROPS         (64u << 10)
/*
 * Row (and plane offset) alignment told to IOSurface.framework (sel 13) and used for default rows. Boots #60-#64:
 * backboardd's 1125-wide display surfaces got 4544-byte rows (1136 px) with 64, and Nokia's Adreno driver renders
 * NOTHING into a 1136 px pitch (TWRP 2026-11-26, bench -gbufstride 1136: 0 of 2,806,784 words written; 1152 px:
 * every texel exactly in place; Nokia's gralloc itself picks 1152 px for width 1125). 256 bytes = 64 px makes
 * CoreAnimation choose 4608-byte rows (1152 px).
 */
#define DRG_SURFACE_ROW_ALIGN         256
#define DRG_SURFACE_TIMESTAMPS        0x800   /* offset in the state page */
#define DRG_SURFACE_STATE_SEED        0xc     /* u32 in the state page */
#define kIOSurfaceLockReadOnly          0x1

static IOLock       *drg_surface_lock;
static DrgSurface *drg_surface_table[DRG_SURFACE_MAX_ID];
static uint32_t      drg_surface_users[DRG_SURFACE_MAX_ID];
static uint32_t      drg_surface_next_id = 1;
static uint32_t      drg_surface_creates_logged;
static uint64_t      drg_surface_wired;       /* bytes of buffer surfaces */
#define DRG_SURFACE_WIRED_MAX         (1536ull << 20)

OSDefineMetaClassAndStructors(DrgSurface, OSObject);

void
DrgSurface::free()
{
	if (OSDynamicCast(IOBufferMemoryDescriptor, memory) != NULL) {
		OSAddAtomic64(-(SInt64)allocSize, (volatile SInt64 *)&drg_surface_wired);
	}
	OSSafeReleaseNULL(kernelMap);
	OSSafeReleaseNULL(memory);
	OSSafeReleaseNULL(state);
	OSObject::free();
}

uintptr_t
DrgSurface::kernelAddress()
{
	IOBufferMemoryDescriptor *buffer = OSDynamicCast(IOBufferMemoryDescriptor, memory);
	if (buffer != NULL) {
		return (uintptr_t)buffer->getBytesNoCopy();
	}
	IOLockLock(drg_surface_lock);
	if (kernelMap == NULL && memory != NULL) {
		kernelMap = memory->map(kIOMapWriteCombineCache);
	}
	IOLockUnlock(drg_surface_lock);
	return kernelMap != NULL ? (uintptr_t)kernelMap->getVirtualAddress() : 0;
}

static uint32_t *
drg_surface_seed(DrgSurface *s)
{
	return (uint32_t *)((uint8_t *)s->state->getBytesNoCopy() + DRG_SURFACE_STATE_SEED);
}

/*
 * Give the surface an id and a table slot; the table holds one retain and a
 * user count (creators, client mappings, kernel holders). Lock held.
 */
static bool
drg_surface_insert_locked(DrgSurface *s)
{
	for (uint32_t n = 0; n < DRG_SURFACE_MAX_ID - 1; n++) {
		uint32_t id = drg_surface_next_id;
		drg_surface_next_id = id + 1 < DRG_SURFACE_MAX_ID ? id + 1 : 1;
		if (drg_surface_table[id] == NULL) {
			s->id = id;
			s->retain();
			drg_surface_table[id] = s;
			drg_surface_users[id] = 1;
			*(uint64_t *)s->state->getBytesNoCopy() = id;   /* registry id */
			return true;
		}
	}
	return false;
}

/* Add a user to a surface that may have left the table (port lookups). */
static bool
drg_surface_get(DrgSurface *s)
{
	bool ok = true;
	IOLockLock(drg_surface_lock);
	if (drg_surface_table[s->id] == s) {
		drg_surface_users[s->id]++;
	} else if (drg_surface_table[s->id] == NULL) {
		s->retain();
		drg_surface_table[s->id] = s;
		drg_surface_users[s->id] = 1;
	} else {
		ok = false;
	}
	IOLockUnlock(drg_surface_lock);
	return ok;
}

/* Drop a user; the last one removes the surface from the table. */
static void
drg_surface_put(DrgSurface *s)
{
	bool drop = false;
	IOLockLock(drg_surface_lock);
	if (drg_surface_table[s->id] == s && --drg_surface_users[s->id] == 0) {
		drg_surface_table[s->id] = NULL;
		drop = true;
	}
	IOLockUnlock(drg_surface_lock);
	if (drop) {
		s->release();
	}
}

DrgSurface *
drg_surface_copy(uint32_t id)
{
	DrgSurface *s = NULL;
	if (id == 0 || id >= DRG_SURFACE_MAX_ID || drg_surface_lock == NULL) {
		return NULL;
	}
	IOLockLock(drg_surface_lock);
	s = drg_surface_table[id];
	if (s != NULL) {
		s->retain();
	}
	IOLockUnlock(drg_surface_lock);
	return s;
}

/* The table lock; the framebuffer may publish a surface before the root starts. */
static void
drg_surface_init_lock(void)
{
	if (drg_surface_lock == NULL) {
		IOLock *lock = IOLockAlloc();
		if (!OSCompareAndSwapPtr(NULL, lock, &drg_surface_lock)) {
			IOLockFree(lock);
		}
	}
}

static DrgSurface *
drg_surface_alloc(void)
{
	drg_surface_init_lock();
	DrgSurface *s = OSTypeAlloc(DrgSurface);
	if (s == NULL || !s->init()) {
		OSSafeReleaseNULL(s);
		return NULL;
	}
	s->state = IOBufferMemoryDescriptor::inTaskWithOptions(kernel_task,
	    kIODirectionInOut | kIOMemoryKernelUserShared, page_size, page_size);
	if (s->state == NULL) {
		s->release();
		return NULL;
	}
	bzero(s->state->getBytesNoCopy(), page_size);
	return s;
}

static bool
drg_surface_publish(DrgSurface *s)
{
	bool ok;
	IOLockLock(drg_surface_lock);
	ok = drg_surface_insert_locked(s);
	IOLockUnlock(drg_surface_lock);
	return ok;
}

DrgSurface *
drg_surface_create_physical(uint64_t phys, uint32_t width, uint32_t height,
    uint32_t bytesPerRow, uint32_t pixelFormat)
{
	DrgSurface *s = drg_surface_alloc();
	if (s == NULL) {
		return NULL;
	}
	s->width = width;
	s->height = height;
	s->bytesPerRow = bytesPerRow;
	s->bytesPerElement = 4;
	s->elementWidth = s->elementHeight = 1;
	s->pixelFormat = pixelFormat;
	s->allocSize = (uint32_t)round_page(bytesPerRow * height);
	s->memory = IOMemoryDescriptor::withPhysicalAddress(phys, s->allocSize, kIODirectionInOut);
	s->mapCache = kIOMapWriteCombineCache;
	if (s->memory == NULL || !drg_surface_publish(s)) {
		s->release();
		return NULL;
	}
	return s;
}

mach_port_name_t
drg_surface_port_in_task(DrgSurface *s, task_t task)
{
	mach_port_name_t name = 0;
	IOUserClient::copyPortNameForObjectInTask(task, s, &name);
	return name;
}

static uint32_t
drg_dict_u32(OSDictionary *dict, const char *key, uint32_t def)
{
	OSNumber *n = OSDynamicCast(OSNumber, dict->getObject(key));
	return n != NULL ? n->unsigned32BitValue() : def;
}

static uint32_t
drg_div_up(uint32_t a, uint32_t b)
{
	return b > 1 ? (a + b - 1) / b : a;
}

static uint32_t
drg_row_bytes(uint32_t width, uint32_t ew, uint32_t bpe)
{
	uint64_t row = (uint64_t)drg_div_up(width, ew) * bpe;
	return (uint32_t)((row + DRG_SURFACE_ROW_ALIGN - 1) & ~(uint64_t)(DRG_SURFACE_ROW_ALIGN - 1));
}

/* Geometry from the creation properties (IOSurface.h keys). */
static IOReturn
drg_surface_layout(DrgSurface *s, OSDictionary *props)
{
	uint64_t end;

	s->width = drg_dict_u32(props, "IOSurfaceWidth", 0);
	s->height = drg_dict_u32(props, "IOSurfaceHeight", 0);
	s->bytesPerElement = (uint16_t)drg_dict_u32(props, "IOSurfaceBytesPerElement", 4);
	s->elementWidth = (uint8_t)drg_dict_u32(props, "IOSurfaceElementWidth", 1);
	s->elementHeight = (uint8_t)drg_dict_u32(props, "IOSurfaceElementHeight", 1);
	s->pixelFormat = drg_dict_u32(props, "IOSurfacePixelFormat", 0);
	s->cacheMode = drg_dict_u32(props, "IOSurfaceCacheMode", 0);
	s->offset = drg_dict_u32(props, "IOSurfaceOffset", 0);
	if (s->width > DRG_SURFACE_MAX_DIM || s->height > DRG_SURFACE_MAX_DIM ||
	    s->bytesPerElement > 64 || s->elementWidth == 0 || s->elementHeight == 0) {
		return kIOReturnBadArgument;
	}
	s->bytesPerRow = drg_dict_u32(props, "IOSurfaceBytesPerRow",
	    drg_row_bytes(s->width, s->elementWidth, s->bytesPerElement));
	if (s->bytesPerRow < (uint64_t)drg_div_up(s->width, s->elementWidth) * s->bytesPerElement) {
		return kIOReturnBadArgument;
	}
	end = (uint64_t)s->offset + (uint64_t)s->bytesPerRow * drg_div_up(s->height, s->elementHeight);

	OSArray *planes = OSDynamicCast(OSArray, props->getObject("IOSurfacePlaneInfo"));
	s->planeCount = 0;
	if (planes != NULL) {
		uint64_t next = s->offset;
		if (planes->getCount() > DRG_SURFACE_MAX_PLANES) {
			return kIOReturnBadArgument;
		}
		for (unsigned int i = 0; i < planes->getCount(); i++) {
			OSDictionary *pd = OSDynamicCast(OSDictionary, planes->getObject(i));
			struct drg_surface_plane *p = &s->planes[i];
			if (pd == NULL) {
				return kIOReturnBadArgument;
			}
			p->width = drg_dict_u32(pd, "IOSurfacePlaneWidth", s->width);
			p->height = drg_dict_u32(pd, "IOSurfacePlaneHeight", s->height);
			p->bytesPerElement = (uint16_t)drg_dict_u32(pd, "IOSurfacePlaneBytesPerElement", 1);
			p->elementWidth = (uint8_t)drg_dict_u32(pd, "IOSurfacePlaneElementWidth", 1);
			p->elementHeight = (uint8_t)drg_dict_u32(pd, "IOSurfacePlaneElementHeight", 1);
			if (p->width > DRG_SURFACE_MAX_DIM || p->height > DRG_SURFACE_MAX_DIM ||
			    p->bytesPerElement > 64 || p->elementWidth == 0 || p->elementHeight == 0) {
				return kIOReturnBadArgument;
			}
			p->bytesPerRow = drg_dict_u32(pd, "IOSurfacePlaneBytesPerRow",
			    drg_row_bytes(p->width, p->elementWidth, p->bytesPerElement));
			p->offset = drg_dict_u32(pd, "IOSurfacePlaneOffset", (uint32_t)next);
			p->size = drg_dict_u32(pd, "IOSurfacePlaneSize",
			    p->bytesPerRow * drg_div_up(p->height, p->elementHeight));
			next = round_page((uint64_t)p->offset + p->size);
			if ((uint64_t)p->offset + p->size > end) {
				end = (uint64_t)p->offset + p->size;
			}
		}
		s->planeCount = planes->getCount();
	}

	uint64_t alloc = drg_dict_u32(props, "IOSurfaceAllocSize", 0);
	if (alloc < end) {
		alloc = end;
	}
	alloc = round_page(alloc);
	if (alloc == 0 || alloc > DRG_SURFACE_MAX_ALLOC) {
		return kIOReturnNoMemory;
	}
	s->allocSize = (uint32_t)alloc;
	return kIOReturnSuccess;
}

/* Per-client mapping of one surface. */
class DrgSurfaceRef : public OSObject {
	OSDeclareDefaultStructors(DrgSurfaceRef);

public:
	DrgSurface *surface;
	IOMemoryMap  *data;
	IOMemoryMap  *state;
	uint32_t      count;

	bool init() APPLE_KEXT_OVERRIDE { return OSObject::init(); }
	void free() APPLE_KEXT_OVERRIDE;
};

OSDefineMetaClassAndStructors(DrgSurfaceRef, OSObject);

void
DrgSurfaceRef::free()
{
	OSSafeReleaseNULL(data);
	OSSafeReleaseNULL(state);
	if (surface != NULL) {
		drg_surface_put(surface);
		surface->release();
		surface = NULL;
	}
	OSObject::free();
}

class IOCoreSurfaceRoot : public IOService {
	OSDeclareDefaultStructors(IOCoreSurfaceRoot);

public:
	bool start(IOService *provider) APPLE_KEXT_OVERRIDE;
};

OSDefineMetaClassAndStructors(IOCoreSurfaceRoot, IOService);

bool
IOCoreSurfaceRoot::start(IOService *provider)
{
	if (!IOService::start(provider)) {
		return false;
	}
	drg_surface_init_lock();
	setProperty(kIOUserClientClassKey, "IOSurfaceRootUserClient");
	registerService();
	IOLog("DRG SURF: IOCoreSurfaceRoot registered\n");
	return true;
}

class IOSurfaceRootUserClient : public IOUserClient {
	OSDeclareDefaultStructors(IOSurfaceRootUserClient);

	task_t   fTask;
	IOLock  *fLock;
	OSArray *fRefs;

	DrgSurfaceRef *findRef(uint32_t id, unsigned int *index);
	IOReturn addRef(DrgSurface *s, DrgSurfaceRef **refOut, bool *existing);
	IOReturn returnSurface(DrgSurface *s, IOExternalMethodArguments *args);
	IOReturn create(IOExternalMethodArguments *args);

public:
	bool initWithTask(task_t owningTask, void *securityID, UInt32 type) APPLE_KEXT_OVERRIDE;
	void free() APPLE_KEXT_OVERRIDE;
	IOReturn clientClose(void) APPLE_KEXT_OVERRIDE;
	IOReturn externalMethod(uint32_t selector, IOExternalMethodArguments *args,
	    IOExternalMethodDispatch *dispatch, OSObject *target,
	    void *reference) APPLE_KEXT_OVERRIDE;
	IOExternalTrap *getTargetAndTrapForIndex(IOService **targetP, UInt32 index) APPLE_KEXT_OVERRIDE;

	IOReturn trapUseCount(void *id, void *category, void *, void *, void *, void *);
	IOReturn trapLock(void *id, void *options, void *seedOut, void *, void *, void *);
	IOReturn trapUnlock(void *id, void *options, void *seedOut, void *, void *, void *);
	IOReturn trapRelease(void *id, void *, void *, void *, void *, void *);
};

OSDefineMetaClassAndStructors(IOSurfaceRootUserClient, IOUserClient);

static uint64_t drg_surf_logged;      /* selectors / traps already logged (< 64) */

static void
drg_surf_log_once(const char *what, uint32_t n)
{
	uint32_t bit = (what[0] == 't' ? 48 : 0) + n;
	if (bit >= 64 || (drg_surf_logged & (1ULL << bit))) {
		return;
	}
	drg_surf_logged |= 1ULL << bit;
	char name[32];
	proc_selfname(name, sizeof(name));
	IOLog("DRG SURF: %s %s %u\n", name, what, n);
}

bool
IOSurfaceRootUserClient::initWithTask(task_t owningTask, void *securityID, UInt32 type)
{
	if (!IOUserClient::initWithTask(owningTask, securityID, type)) {
		return false;
	}
	fTask = owningTask;
	fLock = IOLockAlloc();
	fRefs = OSArray::withCapacity(16);
	return fLock != NULL && fRefs != NULL;
}

void
IOSurfaceRootUserClient::free()
{
	OSSafeReleaseNULL(fRefs);
	if (fLock != NULL) {
		IOLockFree(fLock);
		fLock = NULL;
	}
	IOUserClient::free();
}

IOReturn
IOSurfaceRootUserClient::clientClose(void)
{
	IOLockLock(fLock);
	fRefs->flushCollection();
	IOLockUnlock(fLock);
	terminate();
	return kIOReturnSuccess;
}

/* Lock held. */
DrgSurfaceRef *
IOSurfaceRootUserClient::findRef(uint32_t id, unsigned int *index)
{
	for (unsigned int i = 0; i < fRefs->getCount(); i++) {
		DrgSurfaceRef *ref = (DrgSurfaceRef *)fRefs->getObject(i);
		if (ref->surface->id == id) {
			if (index != NULL) {
				*index = i;
			}
			return ref;
		}
	}
	return NULL;
}

/*
 * Count one more create/lookup of s by this client, mapping it into the
 * task the first time. Takes over the caller's user count on s.
 *
 * A lookup of a surface this client already has maps nothing and counts
 * nothing (*existing): IOSurface.framework then gets base address -1 in the
 * lock result and reuses its cached IOSurfaceClient. Counting it instead
 * made the framework build a second client for the same id; releasing that
 * one (traps 4 + 5) unmapped the memory under the first (backboardd
 * snapshot crash in CGDataProviderCreateWithData).
 */
IOReturn
IOSurfaceRootUserClient::addRef(DrgSurface *s, DrgSurfaceRef **refOut, bool *existing)
{
	*existing = false;
	IOLockLock(fLock);
	DrgSurfaceRef *ref = findRef(s->id, NULL);
	if (ref != NULL && ref->surface == s) {
		IOLockUnlock(fLock);
		drg_surface_put(s);
		*refOut = ref;
		*existing = true;
		return kIOReturnSuccess;
	}
	IOLockUnlock(fLock);

	ref = OSTypeAlloc(DrgSurfaceRef);
	if (ref == NULL || !ref->init()) {
		OSSafeReleaseNULL(ref);
		drg_surface_put(s);
		return kIOReturnNoMemory;
	}
	s->retain();
	ref->surface = s;
	ref->count = 1;
	ref->data = s->memory->createMappingInTask(fTask, 0, kIOMapAnywhere | s->mapCache);
	ref->state = s->state->createMappingInTask(fTask, 0, kIOMapAnywhere | kIOMapReadOnly);
	if (ref->data == NULL || ref->state == NULL) {
		ref->release();
		return kIOReturnVMError;
	}
	IOLockLock(fLock);
	DrgSurfaceRef *raced = findRef(s->id, NULL);
	if (raced != NULL && raced->surface == s) {
		/* Another thread mapped it meanwhile: count there, drop ours. */
		raced->count++;
		IOLockUnlock(fLock);
		ref->release();
		*refOut = raced;
		return kIOReturnSuccess;
	}
	fRefs->setObject(ref);
	IOLockUnlock(fLock);
	ref->release();         /* fRefs holds it */
	*refOut = ref;
	return kIOReturnSuccess;
}

static void
put32(uint8_t *p, uint32_t off, uint32_t v)
{
	memcpy(p + off, &v, 4);
}

static void
put64(uint8_t *p, uint32_t off, uint64_t v)
{
	memcpy(p + off, &v, 8);
}

/*
 * IOSurface.framework's lock result (iOS 27: copied to IOSurfaceClient + 0x70; the
 * IOSurfaceClientGet* accessors read client offset = result offset + 0x70). Plane record
 * +0x6c (compression type) stays 0: 1 makes GetBaseAddress / GetBytesPerRow return 0.
 */
static void
drg_surface_fill_result(DrgSurface *s, DrgSurfaceRef *ref, uint8_t *out)
{
	bzero(out, DRG_SURFACE_RESULT_SIZE);
	put64(out, 0x00, ref->data->getAddress());
	put64(out, 0x08, ref->state->getAddress());
	put64(out, 0x10, ref->state->getAddress() + DRG_SURFACE_TIMESTAMPS);
	put32(out, 0x18, s->id);
	put64(out, 0x20, s->allocSize);
	put64(out, 0x28, s->width);
	put64(out, 0x30, s->height);
	put64(out, 0x38, s->bytesPerRow);
	put64(out, 0x40, s->offset);
	put32(out, 0x48, s->pixelFormat);
	put32(out, 0x58, s->planeCount);
	memcpy(out + 0x60, &s->bytesPerElement, 2);
	out[0x62] = s->elementWidth;
	out[0x63] = s->elementHeight;
	put32(out, 0x64, s->cacheMode);
	put32(out, 0x70, s->parentID);
	put32(out, 0x74, 1);                    /* slice count */
	for (uint32_t i = 0; i < s->planeCount && i < DRG_SURFACE_MAX_PLANES; i++) {
		uint8_t *p = out + DRG_SURFACE_RESULT_PLANES + i * DRG_SURFACE_RESULT_PLANE_SIZE;
		const struct drg_surface_plane *pl = &s->planes[i];
		put64(p, 0x00, pl->width);
		put64(p, 0x08, pl->height);
		put64(p, 0x18, pl->offset);
		put64(p, 0x20, pl->bytesPerRow);
		put64(p, 0x28, pl->size);
		memcpy(p + 0x30, &pl->bytesPerElement, 2);
		p[0x32] = pl->elementWidth;
		p[0x33] = pl->elementHeight;
	}
}

static IOReturn
drg_struct_out(IOExternalMethodArguments *args, const void *buf, uint32_t len)
{
	if (args->structureOutputDescriptor != NULL) {
		if (len > args->structureOutputDescriptor->getLength()) {
			return kIOReturnNoSpace;
		}
		args->structureOutputDescriptor->writeBytes(0, buf, len);
		args->structureOutputDescriptorSize = len;
		return kIOReturnSuccess;
	}
	if (args->structureOutput == NULL || len > args->structureOutputSize) {
		return kIOReturnNoSpace;
	}
	memcpy(args->structureOutput, buf, len);
	args->structureOutputSize = len;
	return kIOReturnSuccess;
}

/* Map s for this client and answer with its lock result. Takes s's user count. */
IOReturn
IOSurfaceRootUserClient::returnSurface(DrgSurface *s, IOExternalMethodArguments *args)
{
	DrgSurfaceRef *ref = NULL;
	bool existing = false;
	IOReturn ret = addRef(s, &ref, &existing);
	if (ret != kIOReturnSuccess) {
		return ret;
	}
	uint8_t *out = (uint8_t *)IOMallocZeroData(DRG_SURFACE_RESULT_SIZE);
	if (out == NULL) {
		ret = kIOReturnNoMemory;
	} else {
		drg_surface_fill_result(s, ref, out);
		if (existing) {
			put64(out, 0x00, ~0ULL);        /* "already yours": use the cached client */
		}
		ret = drg_struct_out(args, out, DRG_SURFACE_RESULT_SIZE);
		IOFreeData(out, DRG_SURFACE_RESULT_SIZE);
	}
	if (ret != kIOReturnSuccess && !existing) {
		/* The caller never learns the id: undo this create/lookup. */
		trapRelease((void *)(uintptr_t)s->id, NULL, NULL, NULL, NULL, NULL);
	}
	return ret;
}

IOReturn
IOSurfaceRootUserClient::create(IOExternalMethodArguments *args)
{
	const char *buf = (const char *)args->structureInput;
	uint32_t len = args->structureInputSize;
	char *copy = NULL;
	IOReturn ret;

	if (args->structureInputDescriptor != NULL) {
		len = (uint32_t)args->structureInputDescriptor->getLength();
		if (len == 0 || len > DRG_SURFACE_MAX_PROPS) {
			return kIOReturnBadArgument;
		}
		copy = (char *)IOMallocData(len);
		if (copy == NULL) {
			return kIOReturnNoMemory;
		}
		args->structureInputDescriptor->readBytes(0, copy, len);
		buf = copy;
	}
	OSObject *obj = (buf != NULL && len > 0) ? OSUnserializeXML(buf, len) : NULL;
	if (copy != NULL) {
		IOFreeData(copy, len);
	}
	OSDictionary *props = OSDynamicCast(OSDictionary, obj);
	if (props == NULL) {
		OSSafeReleaseNULL(obj);
		IOLog("DRG SURF: create: bad property dictionary (%u bytes)\n", len);
		return kIOReturnBadArgument;
	}

	DrgSurface *s = drg_surface_alloc();
	if (s == NULL) {
		props->release();
		return kIOReturnNoMemory;
	}
	s->parentID = args->scalarInputCount > 0 ? (uint32_t)args->scalarInput[0] : 0;
	ret = drg_surface_layout(s, props);
	if (ret == kIOReturnSuccess) {
		IOBufferMemoryDescriptor *mem = NULL;
		if ((uint64_t)OSAddAtomic64(s->allocSize, (volatile SInt64 *)&drg_surface_wired) +
		    s->allocSize <= DRG_SURFACE_WIRED_MAX) {
			mem = IOBufferMemoryDescriptor::inTaskWithOptions(kernel_task,
			    kIODirectionInOut | kIOMemoryKernelUserShared, s->allocSize, page_size);
		}
		if (mem == NULL) {
			OSAddAtomic64(-(SInt64)s->allocSize, (volatile SInt64 *)&drg_surface_wired);
			ret = kIOReturnNoMemory;
		} else {
			bzero(mem->getBytesNoCopy(), s->allocSize);
			s->memory = mem;
			s->mapCache = kIOMapDefaultCache;
			if (!drg_surface_publish(s)) {
				ret = kIOReturnNoResources;
			}
		}
	}
	if (ret != kIOReturnSuccess || drg_surface_creates_logged < 64) {
		char name[32];
		proc_selfname(name, sizeof(name));
		drg_surface_creates_logged++;
		IOLog("DRG SURF: %s create id %u %ux%u fmt 0x%x bpe %u bpr %u planes %u size %u keys %u -> 0x%x\n",
		    name, s->id, s->width, s->height, s->pixelFormat, s->bytesPerElement,
		    s->bytesPerRow, s->planeCount, s->allocSize, props->getCount(), ret);
	}
	props->release();
	if (ret != kIOReturnSuccess) {
		s->release();
		return ret;
	}
	ret = returnSurface(s, args);   /* takes the creator's user count */
	s->release();
	return ret;
}

IOReturn
IOSurfaceRootUserClient::externalMethod(uint32_t selector, IOExternalMethodArguments *args,
    __unused IOExternalMethodDispatch *dispatch, __unused OSObject *target,
    __unused void *reference)
{
	uint64_t arg0 = args->scalarInputCount > 0 ? args->scalarInput[0] : 0;

	switch (selector) {
	case kDrgSurfaceLimits: {
		/*
		 * iOS 27 (__ioSurfaceConnectInternal_block_invoke): 0x28 bytes, u16 +0x22 == 1 or the
		 * framework closes the connection ("version mismatch", boot #16). +0x20 detach mode
		 * stays 0: with 1 the framework writes detach codes and timestamps through the
		 * timestamps pointer into our read-only state page.
		 */
		uint8_t limits[0x28] = { 0 };
		put32(limits, 0x0, DRG_SURFACE_ROW_ALIGN - 1);
		put32(limits, 0x4, DRG_SURFACE_ROW_ALIGN - 1);
		put64(limits, 0x08, (uint64_t)DRG_SURFACE_MAX_DIM * 16);   /* max bytes per row */
		put64(limits, 0x10, DRG_SURFACE_MAX_DIM);                   /* max width */
		put64(limits, 0x18, DRG_SURFACE_MAX_DIM);                   /* max height */
		limits[0x22] = 1;
		drg_surf_log_once("sel", selector);
		return drg_struct_out(args, limits, sizeof(limits));
	}
	case kDrgSurfaceCreate:
		return create(args);
	case kDrgSurfaceLookup: {
		DrgSurface *s = drg_surface_copy((uint32_t)arg0);
		IOReturn ret = kIOReturnNotFound;
		if (s != NULL) {
			ret = drg_surface_get(s) ? returnSurface(s, args) : kIOReturnNotFound;
			s->release();
		}
		drg_surf_log_once("sel", selector);
		return ret;
	}
	case kDrgSurfaceLookupFromPort: {
		OSObject *obj = NULL;
		IOReturn ret = IOUserClient::copyObjectForPortNameInTask(fTask, (mach_port_name_t)arg0, &obj);
		DrgSurface *s = OSDynamicCast(DrgSurface, obj);
		if (ret == kIOReturnSuccess) {
			ret = (s != NULL && drg_surface_get(s)) ? returnSurface(s, args) : kIOReturnBadArgument;
		}
		OSSafeReleaseNULL(obj);
		drg_surf_log_once("sel", selector);
		return ret;
	}
	case kDrgSurfaceCreatePort: {
		DrgSurface *s = drg_surface_copy((uint32_t)arg0);
		if (s == NULL || args->scalarOutputCount < 1) {
			OSSafeReleaseNULL(s);
			return kIOReturnNotFound;
		}
		args->scalarOutput[0] = drg_surface_port_in_task(s, fTask);
		args->scalarOutputCount = 1;
		s->release();
		drg_surf_log_once("sel", selector);
		return kIOReturnSuccess;
	}
	case kDrgSurfaceCreateChild:
	case kDrgSurfaceWrapClientImage:
	case kDrgSurfaceWrapClientMemory:
		/*
		 * Not supported: refuse, never "succeed" with a zero lock result. IOSurface.framework
		 * (iOS 16.7: IOSurfaceClientWrapClientImage 0x1a3986580, ...Memory 0x1a3986834,
		 * ...CreateChild 0x1a398107c) copies the result into a new IOSurfaceClient at +0x68;
		 * a zero result left its state page (+0x70) NULL, and CoreAnimation's GL path then read
		 * it in IOSurfaceClientGetBulkAttachments (iosurface_get_edr_factor): backboardd SIGSEGV
		 * at 0x30, boot #58. On an error the framework returns NULL, and CA's retain_image skips
		 * the wrap (cbz before wrap_buffer).
		 */
		drg_surf_log_once("sel", selector);
		return kIOReturnUnsupported;
	default:
		/* Values, notifications, ownership, timestamps...: accept and ignore. */
		for (uint32_t i = 0; i < args->scalarOutputCount; i++) {
			args->scalarOutput[i] = 0;
		}
		if (args->structureOutput != NULL) {
			bzero(args->structureOutput, args->structureOutputSize);
		}
		drg_surf_log_once("sel", selector);
		return kIOReturnSuccess;
	}
}

IOReturn
IOSurfaceRootUserClient::trapUseCount(__unused void *id, __unused void *category,
    void *, void *, void *, void *)
{
	return kIOReturnSuccess;
}

static IOReturn
drg_surface_seed_out(DrgSurface *s, void *seedOut, bool bump)
{
	uint32_t seed = bump ? OSIncrementAtomic((volatile SInt32 *)drg_surface_seed(s)) + 1 :
	    *drg_surface_seed(s);
	if (seedOut != NULL && copyout(&seed, (user_addr_t)seedOut, sizeof(seed)) != 0) {
		return kIOReturnBadArgument;
	}
	return kIOReturnSuccess;
}

/* Retained surface this client created or looked up, or NULL. */
static DrgSurface *
drg_surface_held(IOLock *lock, OSArray *refs, uint32_t id)
{
	DrgSurface *s = NULL;
	IOLockLock(lock);
	for (unsigned int i = 0; i < refs->getCount(); i++) {
		DrgSurfaceRef *ref = (DrgSurfaceRef *)refs->getObject(i);
		if (ref->surface->id == id) {
			s = ref->surface;
			s->retain();
			break;
		}
	}
	IOLockUnlock(lock);
	return s;
}

IOReturn
IOSurfaceRootUserClient::trapLock(void *id, __unused void *options, void *seedOut,
    void *, void *, void *)
{
	DrgSurface *s = drg_surface_held(fLock, fRefs, (uint32_t)(uintptr_t)id);
	if (s == NULL) {
		return kIOReturnNotFound;
	}
	IOReturn ret = drg_surface_seed_out(s, seedOut, false);
	s->release();
	return ret;
}

IOReturn
IOSurfaceRootUserClient::trapUnlock(void *id, void *options, void *seedOut,
    void *, void *, void *)
{
	DrgSurface *s = drg_surface_held(fLock, fRefs, (uint32_t)(uintptr_t)id);
	if (s == NULL) {
		return kIOReturnNotFound;
	}
	IOReturn ret = drg_surface_seed_out(s, seedOut,
	    !((uintptr_t)options & kIOSurfaceLockReadOnly));
	s->release();
	return ret;
}

IOReturn
IOSurfaceRootUserClient::trapRelease(void *id, void *, void *, void *, void *, void *)
{
	unsigned int index;
	IOLockLock(fLock);
	DrgSurfaceRef *ref = findRef((uint32_t)(uintptr_t)id, &index);
	if (ref != NULL && --ref->count == 0) {
		fRefs->removeObject(index);     /* unmaps and drops the user count */
	}
	IOLockUnlock(fLock);
	return ref != NULL ? kIOReturnSuccess : kIOReturnNotFound;
}

static IOExternalTrap drg_surface_traps[] = {
	[kDrgSurfaceTrapIncrementUse]  = { NULL, (IOTrap) & IOSurfaceRootUserClient::trapUseCount },
	[kDrgSurfaceTrapDecrementUse]  = { NULL, (IOTrap) & IOSurfaceRootUserClient::trapUseCount },
	[kDrgSurfaceTrapLock]          = { NULL, (IOTrap) & IOSurfaceRootUserClient::trapLock },
	[kDrgSurfaceTrapUnlock]        = { NULL, (IOTrap) & IOSurfaceRootUserClient::trapUnlock },
	[kDrgSurfaceTrapRelease]       = { NULL, (IOTrap) & IOSurfaceRootUserClient::trapRelease },
	[kDrgSurfaceTrapReleaseFailed] = { NULL, (IOTrap) & IOSurfaceRootUserClient::trapRelease },
};

IOExternalTrap *
IOSurfaceRootUserClient::getTargetAndTrapForIndex(IOService **targetP, UInt32 index)
{
	if (index >= sizeof(drg_surface_traps) / sizeof(drg_surface_traps[0])) {
		drg_surf_log_once("trap", index);
		return NULL;
	}
	drg_surf_log_once("trap", index);
	*targetP = this;
	return &drg_surface_traps[index];
}
#endif /* DRG */
