#!/usr/bin/env python3
"""drgmetal-adapt.py ONEIOS_METAL_AMD_DIR OUTDIR: make the DRG Metal plug-in (DrgMetal.bundle) from OneiOS's
userland/metal-amd/plugin (MIT; Jesvi-iOS a13e406's redwoodmetal.m with OneiOS's changes). Route C, phase 6.

Reads the OneiOS files as data and writes OUTDIR/{drgmetal.m, m2m.h, redwood_drawable.h, metal_argument_indices.h,
Info.plist, NOTICE}. Every change is a count-asserted replacement, so a different OneiOS revision fails here
instead of producing a different plug-in.

What changes, and why (drg/GPU-METAL-ROUTES.md phase 6):
1. Default deny. OneiOS gives the device to every process but backboardd and Jesvi's metaloff list when there is no
   <name>.clients file. Here no list = no process: the list (/System/Library/Extensions/DrgMetal.clients, one
   process name a line, "*" = all) alone decides, so what gets Metal is chosen at staging and changed by a TWRP write.
2. Load-time hooks only where served. The bundle is loaded by every Metal client, and before the device gate it runs
   +load (ensure_spi: class_addProtocol, and class_replaceMethod on Apple's _MTLFunction; rw_declare_protocols) and
   three constructors (objc_setExceptionPreprocessor; notify_register_dispatch + a timer; swizzles of
   MTLFunctionConstantValues(Internal) and _MTLLibrary). They now run only in processes the list names
   (drg_served(), the same rm_offered answer, computed once), so a declined process is left as it was.
3. Names: DrgMetal / DrgMetalDevice (the kernel's 0941 MetalPluginName / MetalPluginClassName), libDrgAir.dylib
   (gpu/metal/fd-kgsl/air/air-ios-dylib.sh), com.drg.metal (os_log subsystem, notify names), boot-arg
   drgmetal-profile= (featureProfile, default 1 as before), device name "<Mesa name> (DRG)".
4. m2m.h: each kernel row is ended with type 0x41477ffe (0941 prints a row when it ends, or at 63 characters).
"""
import os, re, sys

src_dir, out = sys.argv[1], sys.argv[2]
P = os.path.join(src_dir, 'plugin')


def rd(name):
    return open(os.path.join(P, name), encoding='utf-8').read()


def rep(s, old, new, n=1):
    c = s.count(old)
    assert c == n, f'{old[:70]!r}: {c} found, {n} expected'
    return s.replace(old, new)


def between(s, start, end, new):
    """replace s[start .. end] (both markers included, each unique) with new"""
    assert s.count(start) == 1 and s.count(end) == 1, (start[:50], s.count(start), end[:50], s.count(end))
    a = s.index(start)
    b = s.index(end) + len(end)
    assert a < b
    return s[:a] + new + s[b:]


m = rd('redwoodmetal.m')

# ---- 1. default deny --------------------------------------------------------------------------------------------
m = between(m, ' *   without it: every process but these, which Jesvi-iOS kept off its Metal on the same iOS 16.5:\n',
            'the render server on this layer; nothing here has shown that it works).\n */\n',
            ''' *   without it (DRG, the Nokia 6.1 Plus): no process gets the device. Jesvi-iOS kept backboardd (a stack
 *       overflow of its CoreAnimation render server on this layer), mediaserverd and the poster processes off its
 *       Metal on iOS 16.5; on the DRG nothing has been shown to work yet, so the list names each process that may
 *       try (DrgMetal.clients in /System/Library/Extensions, written at staging, changed by a TWRP write).
 */
''')
m = between(m, '\tfor (unsigned i = 0; i < sizeof(declined) / sizeof(declined[0]); i++) {\n',
            '''	snprintf(why, why_size, "every process but backboardd and Jesvi's metaloff list (no OneiOSRadeonMetal.clients)");
	return YES;
}
''', '''	(void)declined;
	snprintf(why, why_size, "%s: no DrgMetal.clients beside the bundle, every process is declined (DRG default)",
	    process);
	return NO;
}
''')
m = rep(m, '''static BOOL
rm_boot_arg(const char *word)
''', '''static __attribute__((unused)) BOOL
rm_boot_arg(const char *word)
''')

# ---- 2. load-time hooks only in served processes ----------------------------------------------------------------
m = rep(m, '#include "m2m.h"\n', '''#include "m2m.h"

/* DRG: this bundle is loaded by every Metal client; its +load and constructors change Apple's classes and register
 * handlers, so they run only in a process the device is offered to (rm_offered, DrgMetal.clients). */
static BOOL rm_offered(const char *process, char *why, size_t why_size);

static BOOL
drg_served(void)
{
	static int served = -1;

	if (served < 0) {
		char why[192];

		served = rm_offered(getprogname(), why, sizeof(why)) ? 1 : 0;
	}
	return served == 1;
}
''')
for fn in ('rw_exception_install', 'rw_stats_install', 'rw_fc_install'):
    m = rep(m, f'__attribute__((constructor)) static void\n{fn}(void)\n{{\n',
            f'__attribute__((constructor)) static void\n{fn}(void)\n{{\n\tif (!drg_served()) {{\n\t\treturn;\n\t}}\n')
assert m.count('__attribute__((constructor))') == 3, 'a constructor this script does not gate'
m = rep(m, '''+ (void)load
{
	ensure_spi(self);
	rw_declare_protocols();
}
''', '''+ (void)load
{
	if (!drg_served()) {
		return;
	}
	ensure_spi(self);
	rw_declare_protocols();
}
''')
m = rep(m, '''{
	ensure_spi([self class]);

	self = [super init];
''', '''{
	if (drg_served()) {
		ensure_spi([self class]);
	}

	self = [super init];
''')

# ---- 3. names ---------------------------------------------------------------------------------------------------
NAMES = [
    ('OneiOSRadeonMetalDevice', 'DrgMetalDevice', 25),
    ('libOneiOSRadeonAir.dylib', 'libDrgAir.dylib', 5),
    ('/var/tmp/oneios-radeonmetal-glir-', '/var/tmp/drgmetal-glir-', 1),
    ('com.oneios.radeonmetal', 'com.drg.metal', 13),
    ('oneios-metal-profile=', 'drgmetal-profile=', 4),
    ('oneios-radeon-backboardd=1', 'drgmetal-backboardd=1', 0),
    ('@"%s (OneiOS)"', '@"%s (DRG)"', 1),
    ('@"OneiOS Radeon (no GPU screen)"', '@"DRG Adreno 512 (no GPU screen)"', 1),
    ('OneiOSRadeonMetal', 'DrgMetal', None),
]
for old, new, n in NAMES:
    if n is None:
        n = m.count(old)
        print(f'  {old} -> {new}: {n}')
        assert n > 0
    m = rep(m, old, new, n) if n else m
    assert old not in m

h = rd('m2m.h')
h = rep(h, 'os_log_create("com.oneios.radeonmetal", "metal")', 'os_log_create("com.drg.metal", "metal")')
h = rep(h, '''			IOServiceClose(c);
		}
	}
	pthread_mutex_unlock(&lock);
''', '''			IOServiceClose(c);
		}
	}
	c = IO_OBJECT_NULL;     /* DRG: end of row (kernel 0941 prints the row now) */
	if (IOServiceOpen(m2m_service, mach_task_self(), 0x41477ffe, &c) == KERN_SUCCESS && c != IO_OBJECT_NULL) {
		IOServiceClose(c);
	}
	pthread_mutex_unlock(&lock);
''')

pl = rd('metal_plugin.plist')
pl = rep(pl, '<string>com.oneios.radeonmetal</string>', '<string>com.drg.metal</string>')
pl = rep(pl, '<string>OneiOSRadeonMetal</string>', '<string>DrgMetal</string>', 2)
pl = rep(pl, '<string>OneiOSRadeonMetalDevice</string>', '<string>DrgMetalDevice</string>')
pl = re.sub(r'<!-- OneiOSRadeonMetal\.bundle.*?-->', '<!-- DrgMetal.bundle\'s Info.plist: OneiOS\'s metal_plugin.plist '
            '(Jesvi-iOS a13e406 RedwoodMetal) with the DRG names: kernel 0941 publishes MetalPluginName=DrgMetal and '
            'MetalPluginClassName=DrgMetalDevice. -->', pl, count=1, flags=re.S)
assert 'OneiOS' not in pl.split('-->', 1)[1] and 'oneios' not in pl.split('-->', 1)[1], 'a OneiOS name left'

os.makedirs(out, exist_ok=True)
head = ('/* DRG (Nokia 6.1 Plus) Metal plug-in: generated by ios-sweet gpu/metal/plugin/drgmetal-adapt.py from OneiOS '
        'userland/metal-amd/plugin/redwoodmetal.m (MIT, see NOTICE). Do not edit; change the script. */\n')
for name, text in (('drgmetal.m', head + m), ('m2m.h', h), ('redwood_drawable.h', rd('redwood_drawable.h')),
                   ('metal_argument_indices.h', rd('metal_argument_indices.h')), ('Info.plist', pl)):
    open(os.path.join(out, name), 'w', encoding='utf-8').write(text)
lic = open(os.path.join(src_dir, '..', '..', 'LICENSE'), encoding='utf-8').read()
notice = open(os.path.join(src_dir, 'NOTICE'), encoding='utf-8').read()
open(os.path.join(out, 'NOTICE'), 'w', encoding='utf-8').write(
    'DrgMetal (ios-sweet gpu/metal/plugin/src) is generated from OneiOS userland/metal-amd/plugin by\n'
    'drgmetal-adapt.py. OneiOS\'s LICENSE and its userland/metal-amd/NOTICE follow, unchanged.\n\n'
    '==== OneiOS LICENSE ====\n' + lic + '\n==== OneiOS userland/metal-amd/NOTICE ====\n' + notice)
print('wrote', out)
