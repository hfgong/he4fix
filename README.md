# he4fix

Tools for DVR ".HE4" recordings: MPEG-4 Part 2 (352x288, P+B VOPs) inside a vendor wrapper
(`00 00 01 C6 "MPG4"` file header, `00 00 01 C7` per-chunk headers carrying a 90 kHz timestamp).

The DVR writes `vop_time_increment = 0` on every VOP, so ffmpeg drops all B-VOPs (half the frames).
`he4fix.py` rewrites the VOP times from the chunk timestamps and strips the wrapper;
`he4_convert.py` decodes, places frames on a 25 fps grid by timestamp (repeating frames where the DVR skipped)
and encodes AV1 with SVT-AV1, one chapter per input file.

Usage:
```
python3 he4_convert.py --ffmpeg ffmpeg --out out.mkv --work tmpdir --crf 33 rec1.HE4 rec2.HE4 ...
python3 he4fix.py out.m4v times.txt rec.HE4        # just the repaired elementary stream + frame times
```
Needs an ffmpeg with libsvtav1. Inputs within one call should be consecutive recordings.

## License
LGPL-2.1-or-later (see `LICENSE`).
