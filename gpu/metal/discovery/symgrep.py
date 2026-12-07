#!/usr/bin/env python3
"""symgrep.py SYMS.pkl IMAGE REGEX: symbols of one cache image (unslid VA, name) matching REGEX."""
import pickle, sys, re, bisect
D = pickle.load(open(sys.argv[1], 'rb'))
ims = sorted(D['names'].items())
starts = [a for a, n in ims]
img, rx = sys.argv[2], re.compile(sys.argv[3])
for a, n in D['syms']:
    j = bisect.bisect_right(starts, a) - 1
    if j >= 0 and ims[j][1] == img and rx.search(n):
        print(hex(a), n)
