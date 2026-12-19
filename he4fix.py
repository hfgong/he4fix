#!/usr/bin/env python3
# SPDX-License-Identifier: LGPL-2.1-or-later
# Copyright (C) 2026 hfgong
"""Fix DVR ".HE4" MPEG-4 recordings whose VOPs all carry time_increment 0.

With all-zero VOP times, ffmpeg's MPEG-4 decoder sees every B-VOP as out of order and drops it, so half the
frames are lost (and B direct-mode MV scaling needs correct times anyway).

File layout: 00 00 01 C6 "MPG4" header, then per capture chunk 00 00 01 C7 + header bytes (u32 LE at +9 is a
90 kHz timestamp) followed by MPEG-4 VOPs in decode order: the first chunk holds VO/VOL + I-VOP, every later
chunk a P-VOP then a B-VOP. Reference VOPs get the chunk time, a B-VOP the midpoint between the previous
reference and the current one. The wrapper bytes are dropped.

usage: he4fix.py out.m4v times.txt in1.HE4 [in2.HE4 ...]     (inputs consecutive in time)
times.txt: one display time in seconds per decoded frame, in display order.
"""
import re, struct, sys


def parse_vol(d, start):
    pos = (start + 4) * 8

    def r(n):
        nonlocal pos
        v = 0
        for _ in range(n):
            v = (v << 1) | ((d[pos >> 3] >> (7 - (pos & 7))) & 1); pos += 1
        return v
    r(1); r(8)
    if r(1): r(4); r(3)
    if r(4) == 15: r(16)
    if r(1):
        r(2); r(1)
        if r(1):
            for n in (15, 1, 15, 1, 15, 1, 3, 11, 1, 15, 1): r(n)
    if r(2) != 0: raise SystemExit('unsupported VOL shape')
    r(1); res = r(16)
    return res, max(1, (res - 1).bit_length())


def rewrite_vop(vop, nb, mod, inc):
    """vop = 00 00 01 B6 ... up to the next start code. Replace modulo_time_base/time_increment.

    mod = whole seconds since the base (one '1' bit each), inc = time_increment in VOL ticks (nb bits).
    The rest of the VOP, including its original stuffing, is copied bit-exactly after the new header and
    zero-padded to a byte boundary. (Stripping the stuffing is unsafe: some VOPs end without it.)
    """
    body = vop[4:]
    n = len(body) * 8
    val = int.from_bytes(body, 'big')
    bit = lambda p: (val >> (n - 1 - p)) & 1
    pos = 2
    while bit(pos): pos += 1
    pos += 1 + 1 + nb + 1                      # '0' ending modulo_time_base, marker, increment, marker
    tail = n                                   # keep the original bits (incl. its stuffing) untouched
    restlen = tail - pos
    rest = (val >> (n - tail)) & ((1 << restlen) - 1)
    ctype = val >> (n - 2)
    head = (ctype << (mod + 1)) | (((1 << mod) - 1) << 1)
    head = (head << (nb + 2)) | (1 << (nb + 1)) | (inc << 1) | 1
    L = 2 + mod + 1 + nb + 2 + restlen
    out = (head << restlen) | rest
    stuff = (8 - L % 8) % 8                    # the shifted tail ends mid-byte: pad with zero bits
    out = out << stuff
    return vop[:4] + out.to_bytes((L + stuff) // 8, 'big')


def main():
    out_m4v, out_times, *ins = sys.argv[1:]
    o = open(out_m4v, 'wb')
    disp = []                                  # display times
    res = nb = None
    base = None; wrap = 0; prev_raw = None
    ref_t = None; ref_sec = 0                  # last reference VOP: time, second
    prevref_sec = 0                            # second of the reference before it (base for B-VOPs)
    pending_ref = None                         # display time of the reference not yet emitted in display order
    chunk_t = None; chunk_prev_ref_t = None
    for fn in ins:
        d = open(fn, 'rb').read()
        if d[:8] != b'\x00\x00\x01\xc6MPG4': raise SystemExit(f'not an HE4 file: {fn}')
        sc = [m.start() for m in re.finditer(b'\x00\x00\x01[\x00-\x2f\xb0-\xcf]', d)] + [len(d)]
        for a, b in zip(sc, sc[1:]):
            code = d[a + 3]
            if code == 0xc6: continue
            if code == 0xc7:
                raw = struct.unpack('<I', d[a + 9:a + 13])[0]
                if prev_raw is not None and raw < prev_raw - (1 << 31): wrap += 1 << 32
                prev_raw = raw
                if base is None: base = raw + wrap
                chunk_t = (raw + wrap - base) / 90000
                chunk_prev_ref_t = ref_t
                continue
            if code == 0x20 and res is None: res, nb = parse_vol(d, a)
            if code != 0xb6:
                o.write(d[a:b]); continue
            if res is None: raise SystemExit('VOP before VOL')
            kind = d[a + 4] >> 6
            # MPEG-4 time bases: an I/P VOP's modulo_time_base counts seconds since the previous I/P VOP;
            # a B-VOP's counts from the I/P VOP before that (ffmpeg: last_time_base).
            if kind == 2:                      # B: between the previous reference and the current one
                t = (chunk_prev_ref_t + ref_t) / 2 if chunk_prev_ref_t is not None else ref_t
                ticks = round(t * res); sec, inc = divmod(ticks, res)
                o.write(rewrite_vop(d[a:b], nb, sec - prevref_sec, inc))
                disp.append(t)
            else:                              # I/P
                t = chunk_t
                ticks = round(t * res); sec, inc = divmod(ticks, res)
                if ref_t is not None and t <= ref_t: raise SystemExit(f'time not increasing in {fn} at {a}')
                o.write(rewrite_vop(d[a:b], nb, sec - ref_sec, inc))
                if pending_ref is not None: disp.append(pending_ref)
                pending_ref = t
                prevref_sec, ref_sec, ref_t = ref_sec, sec, t
    if pending_ref is not None: disp.append(pending_ref)
    o.close()
    disp.sort()
    with open(out_times, 'w') as f:
        f.write('\n'.join(f'{t:.4f}' for t in disp) + '\n')
    print(f'{len(disp)} frames, {disp[-1] - disp[0]:.1f} s', file=sys.stderr)


if __name__ == '__main__':
    main()
