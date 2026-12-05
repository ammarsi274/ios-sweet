"""MIG routine numbers as the kernel server sees them: migtab.py IDS FILE.defs... (KERNEL_SERVER branches)."""
import re, sys

def table(path):
    txt = re.sub(r'/\*.*?\*/', '', open(path).read(), flags=re.S)
    m = re.search(r'subsystem[\s\S]*?(\w+)\s+(\d+)\s*;', txt)
    base, n, out = int(m.group(2)), 0, {}
    body = txt[m.end():]
    active, pending = [True], None
    for raw in body.split('\n'):
        t = raw.strip()
        if t.startswith('#if'):
            neg = '!' in t
            v = any(k in t for k in ('KERNEL_SERVER', 'KOBJECT_SERVER', 'SANDBOX')) or t.split()[-1] == 'IOKIT' or t.split()[-1] == 'KERNEL'
            active.append(v != neg if 'SANDBOX' not in t else True); continue
        if t.startswith('#else'): active[-1] = not active[-1]; continue
        if t.startswith('#endif'): active.pop(); continue
        if not all(active): continue
        t = re.sub(r'PREFIX\((\w+)\)', r'\1', t)
        r = re.match(r'(routine|simpleroutine|skip)\b\s*(\w*)', t)
        if r:
            if r.group(1) == 'skip': out[base + n] = 'skip'; n += 1
            elif r.group(2): out[base + n] = r.group(2); n += 1
            else: pending = base + n; n += 1
            continue
        if pending is not None:
            w = re.match(r'(\w+)', t)
            if w: out[pending] = w.group(1); pending = None
    return out

if __name__ == '__main__':
    ids = list(map(int, sys.argv[1].split(',')))
    for p in sys.argv[2:]:
        t = table(p)
        for k in ids:
            if k in t: print(k, t[k], p.split('/')[-1])
