#!/usr/bin/env python3
"""Generate two small, original synthetic videos, without downloading media."""
from pathlib import Path
import math
import subprocess

W, H, FPS = 320, 180, 24
ROOT = Path(__file__).resolve().parent / "media"
ROOT.mkdir(exist_ok=True)


def frame(t, lookout):
    data = bytearray(W * H * 3)

    def rect(x, y, w, h, color):
        x0, x1 = max(0, int(x)), min(W, int(x+w))
        y0, y1 = max(0, int(y)), min(H, int(y+h))
        for yy in range(y0, y1):
            data[(yy*W+x0)*3:(yy*W+x1)*3] = bytes(color) * (x1-x0)

    def circle(x, y, r, color):
        for yy in range(max(0, int(y-r)), min(H, int(y+r+1))):
            span = math.sqrt(max(0, r*r - (yy-y)**2))
            rect(int(x-span), yy, int(span*2+1), 1, color)

    for y in range(H):
        frac = y / H
        rect(0, y, W, 1, (int(13+39*frac), int(29+34*frac), int(67+52*frac)))
    circle(245, 38, 18, (237, 244, 215))
    for index in range(28):
        x = (index*67+11)%W
        y = (index*29+7)%68
        rect(x, y, 1, 1, (194, 218, 241))
    for x in range(W):
        ridge = int(106 + 17*math.sin(x*.038) + 11*math.cos(x*.021))
        rect(x, ridge, 1, H-ridge, (37, 66, 77))
        low = int(141 + 5*math.sin(x*.044))
        rect(x, low, 1, H-low, (31, 75, 68))
    for index in range(20):
        x = index*17 + 2
        y = 154 + (index%3)*3
        rect(x,y,2,9,(62,108,87))
        rect(x-2,y+1,6,2,(85,143,112))
    if lookout:
        x = 125 + t*2
    else:
        x = 36 + t*55
    bounce = int(3*abs(math.sin(t*7)))
    y = 141-bounce
    # Walking silhouette with readable eyes, satchel and pendulum legs.
    rect(x-6,y-20,12,15,(201,108,61))
    circle(x,y-24,7,(241,190,142))
    rect(x-6,y-30,12,5,(33,54,71))
    rect(x+2,y-25,2,2,(21,35,43))
    rect(x-7,y-16,4,11,(100,58,55))
    swing = int(math.sin(t*7)*4)
    rect(x-5+swing,y-5,4,7,(26,39,60))
    rect(x+2-swing,y-5,4,7,(26,39,60))
    if lookout:
        rect(174,105,3,35,(51,54,59))
        for r in (15,11,8):
            circle(176,106,r, (108+((15-r)*7),89+((15-r)*9),64))
        rect(171,102,10,10,(255,216,120))
    return data


for name, lookout in (("garden", False), ("lookout", True)):
    dest = ROOT / f"{name}.mp4"
    if dest.exists():
        print(f"Leaving existing {dest}")
        continue
    cmd = ["ffmpeg","-v","error","-nostdin","-n","-f","rawvideo","-pix_fmt","rgb24",
           "-s",f"{W}x{H}","-r",str(FPS),"-i","pipe:0","-an","-c:v","libx264","-threads","1",
           "-pix_fmt","yuv420p","-movflags","+faststart",str(dest)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    try:
        for i in range(FPS*3):
            proc.stdin.write(frame(i/FPS, lookout))
        proc.stdin.close()
        if proc.wait() != 0:
            raise RuntimeError(f"ffmpeg failed creating {dest.name}")
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    print(f"Generated {dest}")
