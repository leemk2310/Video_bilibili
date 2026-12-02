#!/usr/bin/env python
"""bilisub - Bilibili -> Vietsub pipeline.

Commands:
  doctor                       check dependencies
  download URL  --work DIR     download video with yt-dlp -> DIR/source.mp4
  ocr           --work DIR     find every Chinese text on screen (subs + remarks)
                               -> events.json, translate.json, zh.srt
  render        --work DIR     blur Chinese text, burn Vietnamese subs -> out.mp4
                               (reads translate.json, or --srt your_vi.srt)
"""
import argparse
import difflib
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

CJK = re.compile(r"[㐀-鿿豈-﫿]")


def run(cmd, cwd=None):
    print(">", " ".join(str(c) for c in cmd), flush=True)
    subprocess.run([str(c) for c in cmd], check=True, cwd=cwd)


def probe(path):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=width,height,avg_frame_rate:format=duration",
         "-of", "json", str(path)],
        capture_output=True, text=True, check=True).stdout
    j = json.loads(out)
    s = j["streams"][0]
    n, d = s["avg_frame_rate"].split("/")
    fps = float(n) / float(d) if float(d) else 25.0
    return dict(w=int(s["width"]), h=int(s["height"]), fps=fps,
                duration=float(j["format"].get("duration", 0)))


def find_source(work):
    for ext in ("mp4", "mkv", "webm", "flv", "mov"):
        p = work / f"source.{ext}"
        if p.exists():
            return p
    sys.exit(f"Khong tim thay source.* trong {work}. Chay 'download' truoc "
             f"hoac copy video vao {work / 'source.mp4'}")


def fmt_srt(t):
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02}:{m:02}:{s:02},{ms:03}"


def fmt_ass(t):
    cs = int(round(t * 100))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h}:{m:02}:{s:02}.{cs:02}"


def write_srt(path, cues):
    with open(path, "w", encoding="utf-8") as f:
        for i, (s, e, text) in enumerate(cues, 1):
            f.write(f"{i}\n{fmt_srt(s)} --> {fmt_srt(e)}\n{text}\n\n")


def parse_srt(path):
    raw = Path(path).read_text(encoding="utf-8-sig")
    cues = []
    for block in re.split(r"\n\s*\n", raw.replace("\r", "")):
        lines = [l for l in block.strip().split("\n") if l.strip()]
        for i, l in enumerate(lines):
            m = re.match(r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)", l)
            if m:
                g = [int(x) for x in m.groups()]
                s = g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000
                e = g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000
                cues.append((s, e, "\n".join(lines[i + 1:])))
                break
    return cues


# --------------------------------------------------------------------- doctor
def cmd_doctor(a):
    ok = True
    for tool in ("ffmpeg", "ffprobe"):
        p = shutil.which(tool)
        print(f"{tool:10} {'OK ' + p if p else 'THIEU (cai: winget install Gyan.FFmpeg)'}")
        ok &= bool(p)
    for mod, pkg in (("yt_dlp", "yt-dlp"), ("rapidocr_onnxruntime", "rapidocr-onnxruntime"),
                     ("cv2", "opencv-python-headless")):
        try:
            __import__(mod)
            print(f"{mod:10} OK")
        except ImportError:
            ok = False
            print(f"{mod:10} THIEU (cai: python -m pip install -U {pkg})")
    sys.exit(0 if ok else 1)


# ------------------------------------------------------------------- download
def cmd_download(a):
    work = Path(a.work)
    work.mkdir(parents=True, exist_ok=True)
    h = a.max_height
    cmd = [sys.executable, "-m", "yt_dlp", "--no-playlist",
           "-f", f"bv*[height<={h}]+ba/b[height<={h}]/bv*+ba/b",
           "--merge-output-format", "mp4",
           "-o", str(work / "source.%(ext)s")]
    if a.cookies_from_browser:
        cmd += ["--cookies-from-browser", a.cookies_from_browser]
    if a.cookies:
        cmd += ["--cookies", a.cookies]
    cmd.append(a.url)
    run(cmd)
    src = find_source(work)
    print(json.dumps({"source": str(src), **probe(src)}, ensure_ascii=False))


# ------------------------------------------------------------------------ ocr
def iou(a, b):
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    ua = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / ua if ua > 0 else 0


def union(a, b):
    return [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]


def cmd_ocr(a):
    import cv2
    from rapidocr_onnxruntime import RapidOCR

    work = Path(a.work)
    video = find_source(work)
    info = probe(video)
    engine = RapidOCR()
    cap = cv2.VideoCapture(str(video))
    vfps = cap.get(cv2.CAP_PROP_FPS) or info["fps"]
    step = max(1, round(vfps / a.fps))
    dt = step / vfps
    scale = min(1.0, a.ocr_width / info["w"])
    idx = 0
    if a.start:
        idx = int(a.start * vfps)
        cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
    end_t = a.end or info["duration"]

    tracks, done = [], []
    prev_small, prev_dets = None, []
    last_pct = -1

    def close(tr):
        if tr["end"] - tr["start"] + dt >= a.min_dur:
            done.append(tr)

    while True:
        if idx % step:
            if not cap.grab():
                break
            idx += 1
            continue
        ok, frame = cap.read()
        if not ok:
            break
        t = idx / vfps
        idx += 1
        if t > end_t:
            break

        small = cv2.resize(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), (160, 90))
        if prev_small is not None and cv2.absdiff(small, prev_small).mean() < a.skip_diff:
            dets = prev_dets
        else:
            img = cv2.resize(frame, None, fx=scale, fy=scale) if scale < 1 else frame
            H, W = img.shape[:2]
            res, _ = engine(img)
            dets = []
            for box, text, score in res or []:
                score = float(score)
                text = text.strip()
                if score < a.min_score or not CJK.search(text):
                    continue
                xs = [p[0] for p in box]
                ys = [p[1] for p in box]
                dets.append(dict(text=text, score=score,
                                 box=[min(xs) / W, min(ys) / H, max(xs) / W, max(ys) / H]))
            prev_small, prev_dets = small, dets

        for d in dets:
            hit = None
            for tr in tracks:
                if tr["seen"] == t:
                    continue
                if iou(tr["last_box"], d["box"]) > 0.2 and \
                        difflib.SequenceMatcher(None, tr["last"], d["text"]).ratio() >= 0.6:
                    hit = tr
                    break
            if hit is None:
                hit = dict(start=t, end=t, texts={}, box=d["box"])
                tracks.append(hit)
            hit.update(end=t, seen=t, last=d["text"], last_box=d["box"])
            hit["box"] = union(hit["box"], d["box"])
            hit["texts"][d["text"]] = hit["texts"].get(d["text"], 0) + d["score"]

        alive = []
        for tr in tracks:
            if t - tr["end"] <= a.gap:
                alive.append(tr)
            else:
                close(tr)
        tracks = alive

        pct = int(100 * t / max(end_t, 0.001))
        if pct // 5 != last_pct // 5:
            last_pct = pct
            print(f"  OCR {pct:3d}%  t={t:7.1f}s  dong chu dang theo doi={len(tracks)}", flush=True)

    for tr in tracks:
        close(tr)
    cap.release()

    # ---- classify + build events
    raw = []
    for tr in done:
        box = tr["box"]
        cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
        kind = "sub" if cy >= a.sub_zone and abs(cx - 0.5) < 0.22 else "remark"
        raw.append(dict(kind=kind, start=max(0.0, tr["start"] - dt / 2), end=tr["end"] + dt / 2,
                        box=box, zh=max(tr["texts"], key=tr["texts"].get)))

    # merge stacked sub lines shown together (2-line subs) and flicker splits
    subs = sorted((e for e in raw if e["kind"] == "sub"), key=lambda e: e["start"])
    merged = []
    for e in subs:
        m = None
        for c in merged[-4:]:
            ov = min(c["end"], e["end"]) - max(c["start"], e["start"])
            short = min(c["end"] - c["start"], e["end"] - e["start"])
            if short > 0 and ov / short > 0.6:
                m = c
                break
            if c["zh"] == e["zh"] and 0 <= e["start"] - c["end"] < 0.35:
                m = c
                break
        if m is None:
            e["lines"] = [(e["box"][1], e["zh"])]
            merged.append(e)
        else:
            if e["zh"] not in [l[1] for l in m["lines"]]:
                m["lines"].append((e["box"][1], e["zh"]))
            m["start"], m["end"] = min(m["start"], e["start"]), max(m["end"], e["end"])
            m["box"] = union(m["box"], e["box"])
    for m in merged:
        m["zh"] = "\n".join(t for _, t in sorted(m.pop("lines")))

    remarks = [e for e in raw if e["kind"] == "remark"]
    events = sorted(merged + remarks, key=lambda e: (e["start"], e["kind"]))
    for i, e in enumerate(events, 1):
        e["id"] = i
        e["start"], e["end"] = round(e["start"], 2), round(e["end"], 2)
        e["box"] = [round(v, 4) for v in e["box"]]

    # ---- blur band from sub boxes
    if merged:
        y0s = sorted(e["box"][1] for e in merged)
        y1s = sorted(e["box"][3] for e in merged)
        band = [max(0.0, y0s[int(len(y0s) * 0.05)] - a.band_pad),
                min(1.0, y1s[min(len(y1s) - 1, int(len(y1s) * 0.95))] + a.band_pad)]
    else:
        band = [0.82, 0.96]

    data = dict(video=dict(info, source=video.name), band=[round(v, 4) for v in band],
                ocr=dict(fps=a.fps, sub_zone=a.sub_zone), events=events)
    (work / "events.json").write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")

    tpath = work / "translate.json"
    old = {}
    if tpath.exists() and not a.overwrite_translate:
        old = {x["id"]: x.get("vi", "") for x in json.loads(tpath.read_text(encoding="utf-8"))}
    lines = [json.dumps(dict(id=e["id"], kind=e["kind"], t=f'{fmt_srt(e["start"])[:-4]}',
                             zh=e["zh"], vi=old.get(e["id"], "")), ensure_ascii=False)
             for e in events]
    tpath.write_text("[\n" + ",\n".join(lines) + "\n]\n", encoding="utf-8")
    write_srt(work / "zh.srt", [(e["start"], e["end"], e["zh"]) for e in merged])
    print(f"Xong: {len(merged)} cau sub, {len(remarks)} remark. Dai blur y={band[0]:.3f}-{band[1]:.3f}")
    print(f"-> {work / 'translate.json'}  (dien truong 'vi' roi chay render)")


# --------------------------------------------------------------------- render
def ass_text(s):
    return s.replace("{", "(").replace("}", ")").replace("\r", "").replace("\n", "\\N")


def even(v):
    return int(v) // 2 * 2


def cmd_render(a):
    work = Path(a.work).resolve()
    data = json.loads((work / "events.json").read_text(encoding="utf-8"))
    W, H = data["video"]["w"], data["video"]["h"]
    src = find_source(work)
    events = {e["id"]: e for e in data["events"]}
    vi = {}
    tpath = work / "translate.json"
    if tpath.exists():
        vi = {x["id"]: (x.get("vi") or "").strip() for x in json.loads(tpath.read_text(encoding="utf-8"))}

    if a.srt:
        sub_cues = parse_srt(a.srt)
    else:
        sub_cues = [(e["start"], e["end"], vi.get(e["id"], ""))
                    for e in data["events"] if e["kind"] == "sub"]
        missing = sum(1 for c in sub_cues if not c[2])
        if missing:
            print(f"Canh bao: {missing}/{len(sub_cues)} cau sub chua co 'vi' (van se bi blur).")
    sub_cues = [c for c in sub_cues if c[2]]
    remarks = [e for e in data["events"] if e["kind"] == "remark"]
    if a.no_remarks:
        remarks = []

    band = data["band"]
    if a.band:
        band = [float(v) for v in a.band.split(",")]
    by0, by1 = even(band[0] * H), even(band[1] * H)
    band_cy = (by0 + by1) / 2

    # ---------------- ASS
    fs = round(H * a.font_scale)
    ol = max(2, round(fs * 0.08))
    bfs = round(H * 0.032)
    font = a.font
    ass = [
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {W}", f"PlayResY: {H}",
        "WrapStyle: 0", "ScaledBorderAndShadow: yes", "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, "
        "Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Sub,{font},{fs},&H00FFFFFF,&H000000FF,&H00000000,&H96000000,-1,0,0,0,100,100,0,0,1,{ol},1,5,{W // 20},{W // 20},0,1",
        f"Style: Remark,{font},{fs},&H00FFFFFF,&H000000FF,&H00000000,&H96000000,-1,0,0,0,100,100,0,0,1,{max(2, ol - 1)},0,5,0,0,0,1",
        f"Style: Banner,{font},{bfs},&H00000000,&H000000FF,&H0000E5FF,&H0000E5FF,0,0,0,0,100,100,0,0,3,{max(3, bfs // 5)},0,7,{W // 60},{W // 60},{H // 40},1",
        "", "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    for s, e, text in sub_cues:
        ass.append(f"Dialogue: 2,{fmt_ass(s)},{fmt_ass(e)},Sub,,0,0,0,,{{\\pos({W // 2},{band_cy:.0f})}}{ass_text(text)}")
    for r in remarks:
        t = vi.get(r["id"], "")
        if not t:
            continue
        x0, y0, x1, y1 = r["box"]
        rfs = max(round(H * 0.024), min(round((y1 - y0) * H * 0.8), round(H * 0.045)))
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2 * H
        m = W // 50  # keep text inside the frame: anchor to the nearer edge
        if cx < 0.3:
            pos = f"\\an4\\pos({max(m, x0 * W):.0f},{cy:.0f})"
        elif cx > 0.7:
            pos = f"\\an6\\pos({min(W - m, x1 * W):.0f},{cy:.0f})"
        else:
            pos = f"\\an5\\pos({cx * W:.0f},{cy:.0f})"
        ass.append(f"Dialogue: 1,{fmt_ass(r['start'])},{fmt_ass(r['end'])},Remark,,0,0,0,,"
                   f"{{\\fs{rfs}{pos}}}{ass_text(t)}")
    if a.banner:
        ass.append(f"Dialogue: 3,0:00:00.00,9:59:59.00,Banner,,0,0,0,,{ass_text(a.banner)}")
    (work / "vi.ass").write_text("\n".join(ass) + "\n", encoding="utf-8-sig")
    write_srt(work / "vi.srt", sub_cues)

    # ---------------- filter graph
    parts = []
    cur = "0:v"
    n = 0
    dim = f",eq=brightness={-a.dim:.3f}" if a.dim else ""

    def blur(x, y, w, h, enable=None):
        nonlocal cur, n
        x, y = max(0, even(x)), max(0, even(y))
        w, h = even(min(w, W - x)), even(min(h, H - y))
        if w < 8 or h < 8:
            return
        lr = max(1, min(a.blur, w // 2 - 1, h // 2 - 1))
        cr = max(1, min(a.blur, w // 4 - 1, h // 4 - 1))
        en = f":enable='{enable}'" if enable else ""
        parts.append(f"[{cur}]split[m{n}][s{n}];[s{n}]crop={w}:{h}:{x}:{y},"
                     f"boxblur={lr}:{a.blur_pass}:{cr}:{a.blur_pass}{dim}[b{n}];"
                     f"[m{n}][b{n}]overlay={x}:{y}{en}[v{n}]")
        cur = f"v{n}"
        n += 1

    if a.band_mode == "always":
        blur(0, by0, W, by1 - by0)
    else:  # only while a Chinese sub is on screen
        spans = [(e["start"], e["end"]) for e in data["events"] if e["kind"] == "sub"]
        for i in range(0, len(spans), 60):  # keep each enable expression short
            expr = "+".join(f"between(t,{s:.2f},{e:.2f})" for s, e in spans[i:i + 60])
            if expr:
                blur(0, by0, W, by1 - by0, expr)
    pad = a.remark_pad
    for r in remarks:
        x0, y0, x1, y1 = r["box"]
        if y0 * H >= by0 and y1 * H <= by1 and a.band_mode == "always":
            continue  # already inside the band
        blur((x0 - pad) * W, (y0 - pad) * H, (x1 - x0 + 2 * pad) * W, (y1 - y0 + 2 * pad) * H,
             f"between(t,{r['start']:.2f},{r['end']:.2f})")

    inputs = ["-i", str(src)]
    if a.logo:
        inputs += ["-i", str(Path(a.logo).resolve())]
        lh = even(H * 0.08)
        parts.append(f"[1:v]scale=-2:{lh}[lg];[{cur}][lg]overlay=W-w-{W // 60}:{H // 40}[vl]")
        cur = "vl"
    parts.append(f"[{cur}]ass=vi.ass[vout]")
    (work / "filter.txt").write_text(";\n".join(parts), encoding="utf-8")

    out = Path(a.output).resolve() if a.output else work / ("preview.mp4" if a.preview else "out.mp4")
    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "warning", "-stats", *inputs,
           "-/filter_complex", "filter.txt", "-map", "[vout]", "-map", "0:a?",
           "-c:v", "libx264", "-preset", a.preset, "-crf", str(a.crf), "-pix_fmt", "yuv420p",
           "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart"]
    if a.preview:
        cmd += ["-t", str(a.preview)]
    cmd.append(str(out))
    run(cmd, cwd=work)
    print(f"Xong -> {out}")


# ----------------------------------------------------------------------- main
def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = p.add_subparsers(dest="cmd", required=True)

    sp.add_parser("doctor").set_defaults(fn=cmd_doctor)

    d = sp.add_parser("download")
    d.add_argument("url")
    d.add_argument("--work", required=True)
    d.add_argument("--max-height", type=int, default=1080)
    d.add_argument("--cookies-from-browser", help="vd: chrome, edge, firefox (de lay 1080p+)")
    d.add_argument("--cookies", help="file cookies.txt")
    d.set_defaults(fn=cmd_download)

    o = sp.add_parser("ocr")
    o.add_argument("--work", required=True)
    o.add_argument("--fps", type=float, default=4, help="so frame quet moi giay (cao = chinh xac hon, cham hon)")
    o.add_argument("--ocr-width", type=int, default=960)
    o.add_argument("--min-score", type=float, default=0.6)
    o.add_argument("--skip-diff", type=float, default=0.6, help="bo qua OCR neu frame gan nhu khong doi")
    o.add_argument("--gap", type=float, default=0.5, help="giay mat chu toi da truoc khi ngat dong")
    o.add_argument("--min-dur", type=float, default=0.3)
    o.add_argument("--sub-zone", type=float, default=0.70, help="chu co tam y >= gia tri nay (0-1) va o giua = sub")
    o.add_argument("--band-pad", type=float, default=0.015)
    o.add_argument("--start", type=float, default=0)
    o.add_argument("--end", type=float, default=0)
    o.add_argument("--overwrite-translate", action="store_true")
    o.set_defaults(fn=cmd_ocr)

    r = sp.add_parser("render")
    r.add_argument("--work", required=True)
    r.add_argument("--srt", help="dung file .srt tieng Viet co san thay cho translate.json")
    r.add_argument("--output")
    r.add_argument("--preview", type=float, default=0, help="chi render N giay dau de xem thu")
    r.add_argument("--band", help="ghi de dai blur, vd 0.80,0.95 (ti le chieu cao)")
    r.add_argument("--band-mode", choices=["always", "sub"], default="always")
    r.add_argument("--blur", type=int, default=20)
    r.add_argument("--blur-pass", type=int, default=2)
    r.add_argument("--dim", type=float, default=0.06, help="lam toi vung blur (0 = khong)")
    r.add_argument("--remark-pad", type=float, default=0.008)
    r.add_argument("--no-remarks", action="store_true")
    r.add_argument("--font", default="Arial")
    r.add_argument("--font-scale", type=float, default=0.052)
    r.add_argument("--banner", help="dong chu nen vang goc trai tren, vd canh bao noi dung")
    r.add_argument("--logo", help="file png logo goc phai tren")
    r.add_argument("--crf", type=int, default=20)
    r.add_argument("--preset", default="medium")
    r.set_defaults(fn=cmd_render)

    a = p.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
