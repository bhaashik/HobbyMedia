"""FFmpeg caption-only rendering. Audio input remains unmodified."""
from pathlib import Path
import subprocess

WIDTH, HEIGHT = 1920, 1080

def render(audio, base, total, *, width=WIDTH, height=HEIGHT, fps=30):
    # AAC for broadly compatible MP4 playback. No pitch, tempo, or volume effects.
    video=base.with_suffix(".mp4")
    sx,sy=width/WIDTH,height/HEIGHT
    x,y,w,h=round(84*sx),round(392*sy),round(1752*sx),round(296*sy)
    line=max(1,round(2*sy)); bottom=round(686*sy)
    filters = f"drawbox=x=0:y={y}:w=iw:h={h}:color=0x1b2733:t=fill,drawbox=x={x}:y={y}:w={w}:h={line}:color=0x344454:t=fill,drawbox=x={x}:y={bottom}:w={w}:h={line}:color=0x344454:t=fill,ass="+str(base.with_suffix(".ass").name)
    cmd=["ffmpeg","-y","-v","warning","-f","lavfi","-i",f"color=c=0x101922:s={width}x{height}:r={fps}",
         "-i",str(audio.resolve()),"-vf",filters,"-map","0:v:0","-map","1:a:0","-t",str(total),
         "-c:v","libx264","-preset","fast","-crf","19","-threads","4","-pix_fmt","yuv420p",
         "-c:a","aac","-b:a","256k","-movflags","+faststart",str(video.resolve())]
    subprocess.run(cmd,cwd=base.parent,check=True)
    return video
