#!/usr/bin/env python3
"""selgap.py SYMS.pkl SELCALLS.txt PLUGIN.m: for each selector in a selcalls.py list, who implements it:
- 'apple:<classes>'  Metal.framework classes other than the driver base classes (descriptors etc.)
- 'base:<classes>'   Metal's _MTL* driver base classes (a plug-in subclass inherits these)
- 'plugin'           a method the plug-in source defines
- 'foundation'       not in Metal; assumed Foundation/CF/other (NSString etc.)
Prints rows grouped; selectors in no group but whose receivers are driver objects are the gap."""
import pickle, sys, re, bisect
D = pickle.load(open(sys.argv[1], 'rb'))
ims = sorted(D['names'].items()); starts = [a for a, n in ims]
metal = dict((n, a) for a, n in ims)['Metal']
j = starts.index(metal); metal_end = starts[j + 1]
impl = {}
for a, n in D['syms']:
    if metal <= a < metal_end:
        m = re.match(r'^[-+]\[(\S+?)(?:\(\S+\))? (\S+)\]$', n)
        if m: impl.setdefault(m.group(2), set()).add(m.group(1))
sels = [l.split()[1] for l in open(sys.argv[2]) if l.strip() and not l.startswith('#')]
src = open(sys.argv[3], encoding='utf-8', errors='replace').read()
plug = set()
for m in re.finditer(r'^[-+]\s*\([^)]*\)\s*([^{;]+?)\s*\{', src, re.M):
    parts = re.findall(r'(\w+)\s*:', m.group(1))
    plug.add(''.join(p + ':' for p in parts) if parts else m.group(1).strip().split()[0])
base_rx = re.compile(r'^_MTL(Device|CommandQueue|CommandBuffer|CommandEncoder|Resource|Texture|Buffer|Heap|'
                     r'ComputePipelineState|RenderPipelineState|SamplerState|DepthStencilState|ObjectWithLabel|'
                     r'SharedEvent|Event|Fence|Function|Library)\b')
rows = {'plugin': [], 'base': [], 'apple': [], 'none': []}
for s in sels:
    cls = impl.get(s, set())
    basec = sorted(c for c in cls if base_rx.match(c))
    other = sorted(c for c in cls if not base_rx.match(c))
    if s in plug: rows['plugin'].append((s, basec + other))
    elif basec: rows['base'].append((s, basec))
    elif other: rows['apple'].append((s, other))
    else: rows['none'].append((s, []))
for k in ('plugin', 'base', 'apple', 'none'):
    print(f'== {k}: {len(rows[k])}')
    for s, c in rows[k]: print(f'  {s}  {" ".join(c[:4])}')
