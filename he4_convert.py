#!/usr/bin/env python3
# SPDX-License-Identifier: LGPL-2.1-or-later
# Copyright (C) 2026 hfgong
"""Convert DVR .HE4 recordings to one AV1 MKV (one chapter per input file).

Per file: he4fix.py restores the VOP times (so the B-VOPs decode), ffmpeg decodes the frames, and this script
places each frame on a 25 fps grid by its DVR timestamp (repeating the previous frame where the DVR skipped
frames), then SVT-AV1 encodes a segment. Segments are joined with the concat demuxer. Each segment's packet
count is checked against the number of frames written.

usage: he4_convert.py --ffmpeg FF --out OUT.mkv --work DIR [--crf 33] [--threads 6] [--jobs 3] f1.HE4 ...
(files are kept in the given order)
"""
import argparse, concurrent.futures as cf, json, os, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
W, H = 352, 288
FRAME = W * H * 3 // 2
STEP = 0.04


def run(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode: raise RuntimeError(f'{cmd[0]} failed: {r.stderr[-1500:]}')
    return r


def segment(a, i, fn):
    seg = os.path.join(a.work, f'{i:03d}.mkv')
    meta = seg + '.json'
    if os.path.exists(meta): return json.load(open(meta))
    m4v = os.path.join(a.work, f'{i:03d}.m4v'); tl = os.path.join(a.work, f'{i:03d}.txt')
    run([sys.executable, '-I', os.path.join(HERE, 'he4fix.py'), m4v, tl, fn])
    times = [float(x) for x in open(tl)]
    slots = [round(t / STEP) for t in times]
    dec = subprocess.Popen([a.ffmpeg, '-v', 'error', '-nostdin', '-f', 'm4v', '-i', m4v, '-fps_mode', 'passthrough',
                            '-f', 'rawvideo', '-pix_fmt', 'yuv420p', '-'], stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE)
    enc = subprocess.Popen([a.ffmpeg, '-hide_banner', '-nostdin', '-y', '-f', 'rawvideo', '-pix_fmt', 'yuv420p',
                            '-s', f'{W}x{H}', '-r', '25', '-i', '-', '-c:v', 'libsvtav1', '-preset', '5',
                            '-crf', a.crf, '-g', '250', '-svtav1-params', f'lp={a.threads}', seg],
                           stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    written = 0; decoded = 0; prev = None
    n = len(times)
    while decoded < n:
        f = dec.stdout.read(FRAME)
        if len(f) < FRAME: break
        # this frame fills the 25 fps slots up to the next frame's slot (at least one): a repeat where the DVR
        # skipped frames, so playback stays in real time
        nxt = slots[decoded + 1] if decoded + 1 < n else slots[decoded] + 1
        k = max(1, nxt - (slots[0] + written))
        for _ in range(k): enc.stdin.write(f)
        written += k; decoded += 1
    dec.stdout.read(); dec.wait(); derr = dec.stderr.read().decode(errors='replace')
    enc.stdin.close(); eerr = enc.stderr.read().decode(errors='replace'); enc.wait()
    if enc.returncode: raise RuntimeError(f'encode failed for {fn}: {eerr[-1500:]}')
    if decoded != n: raise RuntimeError(f'{fn}: decoded {decoded} frames, expected {n}')
    got = int(run([a.ffmpeg.replace('ffmpeg', 'ffprobe'), '-v', 'error', '-select_streams', 'v:0',
                   '-count_packets', '-show_entries', 'stream=nb_read_packets', '-of', 'csv=p=0', seg]).stdout)
    if got != written: raise RuntimeError(f'{fn}: segment has {got} packets, wrote {written}')
    errs = sum(1 for l in derr.splitlines() if 'concealing' in l)
    info = dict(file=fn, seg=seg, vops=n, frames=written, span=times[-1] - times[0], decode_errors=errs)
    os.remove(m4v)
    json.dump(info, open(meta, 'w'))
    return info


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--ffmpeg', required=True); ap.add_argument('--out', required=True)
    ap.add_argument('--work', required=True); ap.add_argument('--crf', default='33')
    ap.add_argument('--threads', default='6'); ap.add_argument('--jobs', type=int, default=3)
    ap.add_argument('files', nargs='+')
    a = ap.parse_args()
    a.work = os.path.abspath(a.work); a.out = os.path.abspath(a.out); os.makedirs(a.work, exist_ok=True)
    with cf.ThreadPoolExecutor(a.jobs) as ex:
        infos = list(ex.map(lambda p: segment(a, *p), enumerate(a.files)))
    lst = os.path.join(a.work, 'concat.txt'); meta = os.path.join(a.work, 'chapters.txt')
    pos = 0
    with open(lst, 'w') as L, open(meta, 'w') as M:
        M.write(';FFMETADATA1\n')
        for x in infos:
            L.write(f"file '{x['seg']}'\n")
            M.write(f"[CHAPTER]\nTIMEBASE=1/25\nSTART={pos}\nEND={pos + x['frames']}\n"
                    f"title={os.path.basename(x['file'])}\n")
            pos += x['frames']
    tmp = a.out + '.part.mkv'
    run([a.ffmpeg, '-hide_banner', '-nostdin', '-y', '-f', 'concat', '-safe', '0', '-i', lst, '-i', meta,
         '-map', '0', '-map_chapters', '1', '-c', 'copy', tmp])
    got = int(run([a.ffmpeg.replace('ffmpeg', 'ffprobe'), '-v', 'error', '-select_streams', 'v:0',
                   '-count_packets', '-show_entries', 'stream=nb_read_packets', '-of', 'csv=p=0', tmp]).stdout)
    if got != pos: raise RuntimeError(f'joined file has {got} packets, expected {pos}')
    os.replace(tmp, a.out)
    print(json.dumps(dict(out=a.out, files=len(infos), frames=pos, vops=sum(x['vops'] for x in infos),
                          decode_errors=sum(x['decode_errors'] for x in infos),
                          inputs=[os.path.basename(x['file']) for x in infos]), ensure_ascii=False))


if __name__ == '__main__':
    main()
