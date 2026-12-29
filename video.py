"""Encode generated frames with FFmpeg and publish the completed file atomically."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from imageio_ffmpeg import get_ffmpeg_exe


def encode_mp4(target, frames, size, fps, frame_count, audio=None, maxrate="430k", crf=23):
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg = shutil.which("ffmpeg") or get_ffmpeg_exe()
    duration = frame_count / fps

    with tempfile.TemporaryDirectory(prefix=".render-", dir=target.parent) as scratch:
        staging = Path(scratch) / "video.mp4"
        command = [
            ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
            "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{size[0]}x{size[1]}",
            "-framerate", str(fps), "-i", "pipe:0",
        ]
        if audio is not None:
            command += [
                "-stream_loop", "-1", "-i", str(audio), "-map", "0:v:0", "-map", "1:a:0",
                "-af", f"volume=0.78,afade=t=in:d=0.6,afade=t=out:st={max(0,duration-2):.3f}:d=2",
                "-c:a", "aac", "-b:a", "48k", "-t", str(duration),
            ]
        else:
            command += ["-an"]
        command += [
            "-c:v", "libx264", "-preset", "veryfast", "-threads", "2",
            "-filter_threads", "1", "-pix_fmt", "yuv420p", "-crf", str(crf),
            "-maxrate", maxrate, "-bufsize", "900k", "-movflags", "+faststart",
            str(staging),
        ]
        with subprocess.Popen(command, stdin=subprocess.PIPE) as encoder:
            try:
                for index, frame in enumerate(frames, start=1):
                    encoder.stdin.write(frame.tobytes())
                    if index % (fps * 20) == 0:
                        print(f"  {index}/{frame_count} frames", flush=True)
                encoder.stdin.close()
                if encoder.wait():
                    raise RuntimeError("FFmpeg could not encode the video.")
            except BrokenPipeError as error:
                raise RuntimeError("FFmpeg stopped encoding. Check its error above.") from error
            except BaseException:
                encoder.kill()
                raise
        os.replace(staging, target)
    print(f"Saved {target}", flush=True)
