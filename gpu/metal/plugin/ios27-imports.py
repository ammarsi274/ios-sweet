#!/usr/bin/env python3
"""ios27-imports.py MACHO [EXTRA_DYLIB=NAME ...]: check every import of an iOS Mach-O against the export tries of
the phone's iOS 27 dyld cache (/root/dsc27r, re-exports followed). Uses scratch/sym/mk-ios-tbd.py's trie reader
(names only, nothing of Apple's is copied).

Each import is read with `llvm-nm-21 -m -u`: "(undefined) external _x (from Foundation)" must be exported by that
dylib; "(dynamically looked up)" (flat namespace, e.g. ld -U) must be exported by some image in EXTRA_DYLIB or the
two-level dylibs the file names. "(from NAME)" names that are not cache images are resolved with EXTRA_DYLIB=NAME
pairs, e.g. libDrgAir.dylib=/root/fdk/ios-out/libDrgAir.dylib (its own exports, read with llvm-nm-21 -gU).
Exit 1 if anything is missing.
"""
import os, re, subprocess, sys

MK = '/mnt/f/Nokia-HackiOs/scratch/sym/mk-ios-tbd.py'
src = open(MK).read().split('os.makedirs(outdir')[0]
sys_argv, sys.argv = sys.argv, [MK, '/nonexistent']
g = {'__name__': 'mkios'}
exec(src, g)
sys.argv = sys_argv
image, collect, rev, ims = g['image'], g['collect'], g['rev'], g['ims']

path = sys.argv[1]
extra = dict(a.split('=', 1) for a in sys.argv[2:])
# install name -> cache image name (by LC_ID_DYLIB), for the dylibs the file loads
loads = re.findall(r'^\s+(/\S+) \(compat', subprocess.run(['llvm-otool-21', '-L', path], capture_output=True,
                                                          text=True, check=True).stdout, re.M)
by_install = {}
# every image by base address (ims), not rev: rev keeps one image per name and the cache index has two
# named IOKit (0x18f578000 is the framework)
for base in sorted({a for a, _ in ims if a}):
    try:
        inst = image(base)[2]
    except Exception:
        continue
    if inst:
        by_install.setdefault(inst, []).append(base)


def nm_short(inst):
    """llvm-nm's (from NAME) for an install name: framework name, else basename up to the first '.'"""
    m = re.search(r'/([^/]+)\.framework/', inst)
    return m.group(1) if m else os.path.basename(inst).split('.')[0]


exports = {}


def exports_of(short):
    if short in exports:
        return exports[short]
    if short in extra:
        out = subprocess.run(['llvm-nm-21', '-gU', extra[short]], capture_output=True, text=True, check=True).stdout
        names = {ln.split()[-1] for ln in out.splitlines() if ln.strip()}
    else:
        inst = next((i for i in loads if nm_short(i) == short), None)
        bases = by_install.get(inst) if inst else None
        if bases:
            names = set()
            for b in bases:
                names |= collect(b, set())
        else:
            names = None
    exports[short] = names
    return names


out = subprocess.run(['llvm-nm-21', '-m', '-u', path], capture_output=True, text=True, check=True).stdout
missing, flat, total = [], [], 0
for ln in out.splitlines():
    m = re.match(r'\s*\(undefined\)\s+(?:weak\s+)?external\s+(\S+)\s+\((.*)\)\s*$', ln)
    if not m:
        continue
    total += 1
    sym, where = m.groups()
    if where == 'dynamically looked up':
        flat.append(sym)
        continue
    lib = where[len('from '):] if where.startswith('from ') else where
    names = exports_of(lib)
    if names is None:
        missing.append(f'{sym} (no image for {lib})')
    elif sym not in names:
        missing.append(f'{sym} (not exported by {lib})')
for sym in flat:
    if not any(sym in (exports_of(nm_short(i)) or set()) for i in loads) and \
            not any(sym in (exports_of(k) or set()) for k in extra):
        missing.append(f'{sym} (flat lookup: in no loaded image)')
print(f'{path}: {total} imports, {len(flat)} flat; loads: ' + ' '.join(os.path.basename(i) for i in loads))
for x in missing:
    print('MISSING', x)
print('all imports are iOS 27 exports' if not missing else f'{len(missing)} missing')
sys.exit(1 if missing else 0)
