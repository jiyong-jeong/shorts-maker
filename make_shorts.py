#!/usr/bin/env python3
"""
이미지 + 설명 텍스트로 세로형 쇼츠(1080x1920) 영상을 만드는 엔진.

대시보드(app.py)에서 build_video()를 불러 쓰고, 명령줄에서도 쓸 수 있음.
명령줄 사용: python3 make_shorts.py script.txt -o out.mp4 [--bgm music.mp3] [--no-tts]

script.txt 형식
---------------
제목: 영상 상단에 계속 표시할 제목 (생략 가능)
음성: Yuna            (생략 가능)
속도: 190             (생략 가능, 분당 단어 수)

images/1.jpg
첫 장면 설명. 문장 단위로 자막이 바뀜.

images/2.jpg
두 번째 장면 설명.
"""
import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile

W, H, FPS = 1080, 1920, 30
FONT = "Apple SD Gothic Neo"


class BuildError(Exception):
    pass


def run(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise BuildError(f"{os.path.basename(cmd[0])} 실행 실패\n{r.stderr[-1500:]}")
    return r.stdout


def duration(path):
    out = run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
               "-of", "default=nw=1:nk=1", path])
    return float(out.strip())


def korean_voices():
    """say 명령에서 쓸 수 있는 한국어 음성 목록."""
    try:
        out = subprocess.run(["say", "-v", "?"], capture_output=True, text=True).stdout
    except FileNotFoundError:
        return []
    voices = []
    for line in out.splitlines():
        m = re.match(r"^(.+?)\s+(ko_KR)\s+#", line)
        if m:
            voices.append(m.group(1).strip())
    return voices or ["Yuna"]


def split_sentences(text, max_len=38):
    """문장 단위로 나누고, 너무 긴 문장은 쉼표/공백 기준으로 다시 나눔."""
    parts = [p.strip() for p in re.split(r"(?<=[.!?。…])\s+", text) if p.strip()]
    out = []
    for p in parts:
        while len(p) > max_len:
            cut = max(p.rfind(",", 0, max_len), p.rfind(" ", 0, max_len))
            if cut <= 0:
                cut = max_len
            out.append(p[:cut + 1].strip())
            p = p[cut + 1:].strip()
        if p:
            out.append(p)
    return out or [""]


def tts(text, path, voice, rate):
    aiff = path + ".aiff"
    run(["say", "-v", voice, "-r", str(rate), "-o", aiff, text])
    run(["ffmpeg", "-y", "-i", aiff, "-ar", "44100", "-ac", "2", path])
    os.remove(aiff)


def silence(path, sec):
    run(["ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo",
         "-t", f"{sec:.3f}", path])


def ass_time(t):
    h, t = divmod(t, 3600)
    m, s = divmod(t, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def ass_escape(s):
    return s.replace("\\", "\\\\").replace("{", "(").replace("}", ")").replace("\n", "\\N")


def ensure_readable_image(img, tmp, idx):
    """HEIC 등은 macOS sips로 JPG 변환."""
    if os.path.splitext(img)[1].lower() in (".heic", ".heif"):
        out = os.path.join(tmp, f"conv{idx}.jpg")
        run(["sips", "-s", "format", "jpeg", img, "--out", out])
        return out
    return img


def render_clip(img, dur, out, zoom_in):
    frames = int(dur * FPS)
    z = (f"min(1+0.10*on/{frames},1.10)" if zoom_in
         else f"max(1.10-0.10*on/{frames},1.0)")
    vf = (
        f"[0]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},"
        f"gblur=sigma=40,eq=brightness=-0.12[bg];"
        f"[0]scale={W}:{H}:force_original_aspect_ratio=decrease[fg];"
        f"[bg][fg]overlay=(W-w)/2:(H-h)/2,scale={W*2}:{H*2},"
        f"zoompan=z='{z}':d={frames}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
        f":s={W}x{H}:fps={FPS},"
        f"fade=t=in:d=0.25,fade=t=out:st={dur-0.25:.3f}:d=0.25,format=yuv420p"
    )
    run(["ffmpeg", "-y", "-i", img, "-filter_complex", vf, "-frames:v", str(frames),
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-an", out])


def build_video(scenes, output, title="", voice="Yuna", rate=190, bgm=None,
                bgm_volume=0.12, no_tts=False, progress=None):
    """
    scenes: [{"image": 경로, "text": 설명}, ...]
    progress(percent, message): 진행 상황 콜백
    반환값: 영상 길이(초)
    """
    def report(pct, msg):
        if progress:
            progress(int(pct), msg)
        else:
            print(f"[{int(pct):3d}%] {msg}")

    if not scenes:
        raise BuildError("장면이 없습니다.")
    tmp = tempfile.mkdtemp(prefix="shorts_")
    n = len(scenes)
    try:
        clips, audios, events = [], [], []
        t = 0.0
        for i, sc in enumerate(scenes):
            report(5 + 80 * i / n, f"{i+1}/{n}번 장면 만드는 중")
            img = ensure_readable_image(sc["image"], tmp, i)
            lead = 0.3
            pad = os.path.join(tmp, f"lead{i}.wav")
            silence(pad, lead)
            scene_audio = [pad]
            st = lead
            for j, sent in enumerate(split_sentences(sc.get("text", ""))):
                a = os.path.join(tmp, f"s{i}_{j}.wav")
                if no_tts or not sent:
                    d = max(1.5, len(sent) / 7.0)
                    silence(a, d)
                else:
                    tts(sent, a, voice, rate)
                    d = duration(a)
                gap = os.path.join(tmp, f"g{i}_{j}.wav")
                silence(gap, 0.25)
                scene_audio += [a, gap]
                if sent:
                    events.append((t + st, t + st + d + 0.2, sent))
                st += d + 0.25
            dur = max(st + 0.3, 2.5)
            tail = os.path.join(tmp, f"tail{i}.wav")
            silence(tail, dur - st)
            scene_audio.append(tail)
            audios += scene_audio

            clip = os.path.join(tmp, f"clip{i}.mp4")
            render_clip(img, dur, clip, zoom_in=(i % 2 == 0))
            clips.append(clip)
            t += dur

        report(88, "장면 이어 붙이는 중")
        vlist = os.path.join(tmp, "v.txt")
        alist = os.path.join(tmp, "a.txt")
        with open(vlist, "w") as f:
            f.writelines(f"file '{c}'\n" for c in clips)
        with open(alist, "w") as f:
            f.writelines(f"file '{a}'\n" for a in audios)
        video = os.path.join(tmp, "video.mp4")
        voice_wav = os.path.join(tmp, "voice.wav")
        run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", vlist, "-c", "copy", video])
        run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", alist, "-c", "copy", voice_wav])

        ass = os.path.join(tmp, "sub.ass")
        with open(ass, "w", encoding="utf-8") as f:
            f.write(
                "[Script Info]\nScriptType: v4.00+\n"
                f"PlayResX: {W}\nPlayResY: {H}\nWrapStyle: 0\n\n"
                "[V4+ Styles]\n"
                "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
                "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, "
                "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
                f"Style: Cap,{FONT},68,&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,"
                "1,0,0,0,100,100,0,0,1,5,2,2,90,90,420,1\n"
                f"Style: Title,{FONT},76,&H00FFFFFF,&H00FFFFFF,&H00000000,&H90000000,"
                "1,0,0,0,100,100,0,0,1,6,2,8,80,80,230,1\n\n"
                "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
            )
            if title:
                f.write(f"Dialogue: 0,{ass_time(0)},{ass_time(t)},Title,,0,0,0,,{ass_escape(title)}\n")
            for s, e, txt in events:
                f.write(f"Dialogue: 0,{ass_time(s)},{ass_time(e)},Cap,,0,0,0,,{ass_escape(txt)}\n")

        report(92, "자막과 음악 넣는 중")
        cmd = ["ffmpeg", "-y", "-i", video, "-i", voice_wav]
        sub = ass.replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")
        if bgm:
            cmd += ["-stream_loop", "-1", "-i", bgm]
            fc = (f"[0:v]subtitles='{sub}'[v];"
                  f"[2:a]volume={bgm_volume},afade=t=out:st={max(t-1.5,0):.2f}:d=1.5[b];"
                  f"[1:a][b]amix=inputs=2:duration=first:normalize=0[a]")
        else:
            fc = f"[0:v]subtitles='{sub}'[v];[1:a]anull[a]"
        cmd += ["-filter_complex", fc, "-map", "[v]", "-map", "[a]", "-t", f"{t:.3f}",
                "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", output]
        run(cmd)
        report(100, "완료")
        return t
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def parse_script(path):
    meta, scenes = {}, []
    base = os.path.dirname(os.path.abspath(path))
    with open(path, encoding="utf-8") as f:
        blocks = re.split(r"\n\s*\n", f.read().strip())
    for block in blocks:
        lines = [l.strip() for l in block.splitlines() if l.strip() and not l.strip().startswith("#")]
        if not lines:
            continue
        if all(re.match(r"^(제목|음성|속도)\s*:", l) for l in lines):
            for l in lines:
                k, v = l.split(":", 1)
                meta[k.strip()] = v.strip()
            continue
        img = lines[0]
        if not os.path.isabs(img):
            img = os.path.join(base, img)
        if not os.path.exists(img):
            raise SystemExit(f"이미지를 찾을 수 없음: {img}")
        scenes.append({"image": img, "text": " ".join(lines[1:])})
    return meta, scenes


def main():
    ap = argparse.ArgumentParser(description="이미지+설명으로 쇼츠 영상 만들기")
    ap.add_argument("script")
    ap.add_argument("-o", "--output", default="shorts.mp4")
    ap.add_argument("--bgm", help="배경음악 파일 (자동 반복, 작은 볼륨)")
    ap.add_argument("--bgm-volume", type=float, default=0.12)
    ap.add_argument("--no-tts", action="store_true", help="음성 없이 자막만")
    args = ap.parse_args()

    meta, scenes = parse_script(args.script)
    try:
        t = build_video(scenes, args.output, title=meta.get("제목", ""),
                        voice=meta.get("음성", "Yuna"), rate=int(meta.get("속도", "190")),
                        bgm=args.bgm, bgm_volume=args.bgm_volume, no_tts=args.no_tts)
    except BuildError as e:
        sys.exit(str(e))
    print(f"완료: {args.output} ({t:.1f}초, 장면 {len(scenes)}개)")


if __name__ == "__main__":
    main()
