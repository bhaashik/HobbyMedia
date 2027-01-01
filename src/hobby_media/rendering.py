"""FFmpeg caption-only or visual-background rendering; source audio untouched."""
from pathlib import Path
import subprocess
import tempfile

WIDTH, HEIGHT = 1920, 1080

def compose(audio,base,total,visual_input,*,width=WIDTH,height=HEIGHT,fps=30,visual=False):
    """Overlay existing ASS; use only audio from the singer's source file."""
    video=base.with_suffix(".mp4")
    sx,sy=width/WIDTH,height/HEIGHT
    x,y,w,h=round(84*sx),round(392*sy),round(1752*sx),round(296*sy)
    line=max(1,round(2*sy)); bottom=round(686*sy)
    if visual:
        # Keep the same caption positions and clock; dim photos behind muted
        # context rows and add a stronger translucent panel for the active group.
        filters=(f"fps={fps},setpts=N/({fps}*TB),format=yuv444p,drawbox=x=0:y=0:w=iw:h=ih:color=black@0.30:t=fill,"
                 f"drawbox=x=0:y={y}:w=iw:h={h}:color=black@0.47:t=fill,"
                 f"drawbox=x={x}:y={y}:w={w}:h={line}:color=0xB3B7B0@0.4:t=fill,"
                 f"drawbox=x={x}:y={bottom}:w={w}:h={line}:color=0xB3B7B0@0.4:t=fill,format=yuv420p,subtitles=")
    else:
        filters=(f"drawbox=x=0:y={y}:w=iw:h={h}:color=0x1b2733:t=fill,"
                 f"drawbox=x={x}:y={y}:w={w}:h={line}:color=0x344454:t=fill,"
                 f"drawbox=x={x}:y={bottom}:w={w}:h={line}:color=0x344454:t=fill,ass=")
    filters+=str(base.with_suffix(".ass").name)
    if visual:
        # Add only a thin outline/shadow; the ASS timing, positions and colors
        # remain unchanged. Blend in 4:4:4 before chroma subsampling.
        filters+=":force_style='Outline=0.8,Shadow=0.8,OutlineColour=&H60000000'"
    # Encode atomically, preserving any earlier good output if encoding fails.
    with tempfile.NamedTemporaryFile(dir=base.parent,suffix=".mp4",delete=False) as f:
        temp=Path(f.name)
    try:
        cmd=["ffmpeg","-y","-v","warning","-filter_threads","2",*visual_input,
             "-i",str(audio.resolve()),"-vf",filters,"-map","0:v:0","-map","1:a:0","-t",str(total),
             "-c:v","libx264","-preset","veryfast" if visual else "fast","-crf","19","-threads","4","-pix_fmt","yuv420p",
             "-c:a","aac","-b:a","256k","-movflags","+faststart",str(temp.resolve())]
        subprocess.run(cmd,cwd=base.parent,check=True)
        temp.replace(video)
    finally:
        temp.unlink(missing_ok=True)
    return video

def render(audio,base,total,*,width=WIDTH,height=HEIGHT,fps=30):
    return compose(audio,base,total,["-f","lavfi","-i",f"color=c=0x101922:s={width}x{height}:r={fps}"],
                   width=width,height=height,fps=fps)
