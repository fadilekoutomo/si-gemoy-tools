#!/usr/bin/env python3
"""cek-klip.py — cek otomatis satu klip video terhadap character lock.

Memanfaatkan tool yang SUDAH ter-install di venv ~/workspace/venvs/clip-tools
(pola dan bobot persis ~/workspace/tools-review/notes-install-cpu.md):
  - CLIP open-clip ViT-B-32 pretrained 'openai'  -> kemiripan frame vs lock
  - scikit-image 0.26.0                          -> SSIM antar frame / match-cut
  - YAMNet ONNX (scratch-install/yamnet.onnx)    -> kelas audio per detik

CPU-only. Hanya membaca file input; satu-satunya tulisan adalah laporan JSON.
Scratch (frame + audio sementara) dibuat di samping file laporan lalu dihapus.
"""
import os

# Workaround bug httpx/NO_PROXY yang sudah diverifikasi di notes-install-cpu.md:
# entri IPv6 dalam kurung di NO_PROXY bikin huggingface_hub/open_clip gagal.
# Dipasang SEBELUM import open_clip.
os.environ["NO_PROXY"] = "localhost,127.0.0.1"
os.environ["no_proxy"] = "localhost,127.0.0.1"

import argparse
import csv
import json
import math
import shutil
import subprocess
import sys
import tempfile
import time
import wave

import numpy as np

YAMNET_MODEL = "/home/hatch/workspace/tools-review/scratch-install/yamnet.onnx"
YAMNET_CLASSES = "/home/hatch/workspace/tools-review/scratch-install/yamnet_class_map.csv"

CLIP_SIM_THRESHOLD = 0.75   # di bawah ini frame ditandai untuk cek manual
MATCH_CUT_THRESHOLD = 0.60  # di bawah ini sambungan ditandai
SILENT_DB = -45.0           # RMS per detik di bawah ini = senyap


def run(cmd, what):
    """Jalankan perintah; gagal -> pesan jelas, bukan traceback mentah."""
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        err = (r.stderr or "").strip().splitlines()
        raise RuntimeError(f"{what} gagal: " + " | ".join(err[-3:]))
    return r


def probe_duration(clip):
    r = run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "csv=p=0", clip], "ffprobe durasi")
    return float(r.stdout.strip())


def extract_frames(clip, outdir):
    """Satu frame tiap 0,5 detik -> frame_000.png, frame_001.png, ..."""
    run(["ffmpeg", "-nostdin", "-v", "error", "-i", clip, "-vf", "fps=2",
         os.path.join(outdir, "frame_%03d.png")], "ffmpeg ekstrak frame")
    files = sorted(f for f in os.listdir(outdir) if f.startswith("frame_"))
    return [os.path.join(outdir, f) for f in files]


def extract_audio(clip, out_wav):
    """Audio mono 16 kHz wav untuk YAMNet. Return False kalau klip tanpa audio."""
    r = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", clip,
                        "-vn", "-ac", "1", "-ar", "16000", "-f", "wav", out_wav],
                       capture_output=True, text=True)
    if r.returncode != 0 or not os.path.exists(out_wav):
        return False
    return True


def load_wav(path):
    with wave.open(path) as w:
        sr = w.getframerate()
        data = w.readframes(w.getnframes())
    x = np.frombuffer(data, dtype=np.int16).astype(np.float32) / 32768.0
    return x, sr


# ---------------------------------------------------------------- CLIP
def clip_similarities(frame_files, lock_path):
    """Cosine similarity tiap frame vs lock (0-1). Return list float."""
    import torch
    import open_clip
    from PIL import Image

    print("  [CLIP] load model ViT-B-32 / openai ...", flush=True)
    t0 = time.time()
    model, _, preprocess = open_clip.create_model_and_transforms(
        "ViT-B-32", pretrained="openai")
    model.eval()
    print(f"  [CLIP] model load: {time.time() - t0:.1f} dtk", flush=True)

    def emb(path):
        img = preprocess(Image.open(path).convert("RGB")).unsqueeze(0)
        with torch.no_grad():
            f = model.encode_image(img)
        return f / f.norm(dim=-1, keepdim=True)

    lock_emb = emb(lock_path)
    sims = []
    for i, fp in enumerate(frame_files):
        e = emb(fp)
        sims.append(float((e @ lock_emb.T)[0, 0]))
        if (i + 1) % 8 == 0:
            print(f"  [CLIP] encode {i + 1}/{len(frame_files)}", flush=True)
    return sims


# ---------------------------------------------------------------- SSIM
def _gray(path):
    from skimage import io, color
    img = io.imread(path)
    if img.ndim == 3 and img.shape[2] == 4:  # RGBA -> buang alpha
        img = img[:, :, :3]
    if img.ndim == 3:
        return color.rgb2gray(img)
    return img.astype(np.float64) / 255.0 if img.dtype != np.float64 else img


def ssim_pair(path_a, path_b):
    """SSIM dua gambar; ukuran disamakan dulu (resize ke yang terkecil)."""
    from skimage.metrics import structural_similarity as ssim
    from skimage.transform import resize
    a, b = _gray(path_a), _gray(path_b)
    if a.shape != b.shape:
        h = min(a.shape[0], b.shape[0])
        w = min(a.shape[1], b.shape[1])
        a = resize(a, (h, w), anti_aliasing=True)
        b = resize(b, (h, w), anti_aliasing=True)
    s, _ = ssim(a, b, full=True, data_range=1.0)
    return float(s)


# ---------------------------------------------------------------- YAMNet
def yamnet_per_second(wav_path, duration):
    """Kelas audio per detik (top-3 + skor) dan RMS dB per detik."""
    import onnxruntime as ort

    labels = {}
    with open(YAMNET_CLASSES) as f:
        for row in csv.DictReader(f):
            labels[int(row["index"])] = row["display_name"]

    x, sr = load_wav(wav_path)
    assert sr == 16000, f"sample rate wav {sr}, harus 16000"
    print("  [YAMNet] session load ...", flush=True)
    t0 = time.time()
    sess = ort.InferenceSession(YAMNET_MODEL, providers=["CPUExecutionProvider"])
    print(f"  [YAMNet] session load: {time.time() - t0:.1f} dtk", flush=True)
    scores, _, _ = sess.run(None, {"waveform": x})
    # scores: [n_frames, 521]; satu frame tiap 0,48 dtk, tengah frame = i*0.48+0.48
    n_sec = max(1, int(math.ceil(duration)))
    out = []
    for sec in range(n_sec):
        idx = [i for i in range(scores.shape[0])
               if sec <= i * 0.48 + 0.48 < sec + 1]
        if idx:
            mean = scores[idx].mean(axis=0)
        else:  # detik terakhir yang tidak kebagian frame
            mean = scores[-1]
        top = np.argsort(mean)[::-1][:3]
        seg = x[int(sec * sr):int((sec + 1) * sr)]
        rms = float(np.sqrt(np.mean(seg ** 2))) if len(seg) else 0.0
        rms_db = 20 * math.log10(rms) if rms > 0 else -120.0
        out.append({
            "second": sec,
            "rms_db": round(rms_db, 1),
            "silent": rms_db < SILENT_DB,
            "top": [{"class": labels.get(int(i), str(int(i))),
                     "score": round(float(mean[i]), 3)} for i in top],
        })
    return out


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(
        description="Cek klip video vs character lock (CLIP + SSIM + YAMNet).")
    ap.add_argument("--clip", required=True, help="File video mp4.")
    ap.add_argument("--lock", required=True,
                    help="Gambar referensi karakter (lock).")
    ap.add_argument("--prev-last", default="",
                    help="Frame terakhir klip sebelumnya (jpg/png) untuk skor match-cut.")
    ap.add_argument("--out", default="",
                    help="File laporan .json (default: <nama-klip>_cek.json di samping klip).")
    args = ap.parse_args()

    for p, label in [(args.clip, "clip"), (args.lock, "lock")]:
        if not os.path.exists(p):
            print(f"error: file {label} tidak ada: {p}", file=sys.stderr)
            return 2
    if args.prev_last and not os.path.exists(args.prev_last):
        print(f"error: file prev-last tidak ada: {args.prev_last}", file=sys.stderr)
        return 2

    out_path = args.out or os.path.join(
        os.path.dirname(os.path.abspath(args.clip)),
        os.path.splitext(os.path.basename(args.clip))[0] + "_cek.json")

    t_start = time.time()
    duration = probe_duration(args.clip)
    print(f"clip: {args.clip}  durasi {duration:.2f} dtk")

    tmpdir = tempfile.mkdtemp(prefix="cek-klip-",
                              dir=os.path.dirname(os.path.abspath(out_path)))
    report = {
        "clip": os.path.abspath(args.clip),
        "lock": os.path.abspath(args.lock),
        "prev_last": os.path.abspath(args.prev_last) if args.prev_last else None,
        "duration_s": round(duration, 2),
        "thresholds": {"clip_similarity": CLIP_SIM_THRESHOLD,
                       "match_cut_ssim": MATCH_CUT_THRESHOLD,
                       "silent_db": SILENT_DB},
    }
    try:
        # 1. frame tiap 0,5 dtk
        print("[1/4] ekstrak frame tiap 0,5 dtk ...", flush=True)
        frames = extract_frames(args.clip, tmpdir)
        times = [round(i * 0.5, 1) for i in range(len(frames))]
        print(f"  {len(frames)} frame (0,0 - {times[-1]} dtk)", flush=True)

        # 2. CLIP vs lock
        print("[2/4] CLIP similarity frame vs lock ...", flush=True)
        sims = clip_similarities(frames, args.lock)
        report["clip_similarity"] = {
            "mean": round(float(np.mean(sims)), 4),
            "min": round(float(np.min(sims)), 4),
            "worst_t": times[int(np.argmin(sims))],
            "per_frame": [{"t": t, "similarity": round(s, 4)}
                          for t, s in zip(times, sims)],
        }

        # 3. SSIM
        print("[3/4] SSIM antar frame + match-cut ...", flush=True)
        pairs = []
        for i in range(len(frames) - 1):
            pairs.append({"t_from": times[i], "t_to": times[i + 1],
                          "ssim": round(ssim_pair(frames[i], frames[i + 1]), 4)})
        ssim_vals = [p["ssim"] for p in pairs]
        report["ssim_consecutive"] = {
            "mean": round(float(np.mean(ssim_vals)), 4),
            "min": round(float(np.min(ssim_vals)), 4),
            "worst_t": pairs[int(np.argmin(ssim_vals))]["t_from"] if pairs else None,
            "pairs": pairs,
        }
        if args.prev_last:
            mc = ssim_pair(args.prev_last, frames[0])
            report["match_cut_ssim"] = round(mc, 4)
            print(f"  match-cut (prev-last vs frame 0,0): {mc:.4f}", flush=True)
        else:
            report["match_cut_ssim"] = None

        # 4. audio per detik
        print("[4/4] analisa audio per detik (YAMNet) ...", flush=True)
        wav_path = os.path.join(tmpdir, "audio.wav")
        if extract_audio(args.clip, wav_path):
            report["audio_per_second"] = yamnet_per_second(wav_path, duration)
        else:
            report["audio_per_second"] = None
            report.setdefault("notes", []).append(
                "Klip tidak punya audio stream — analisa YAMNet dilewati.")

        # flag detik yang patut dicek manual
        flags = []
        for fr in report["clip_similarity"]["per_frame"]:
            if fr["similarity"] < CLIP_SIM_THRESHOLD:
                flags.append({"t": fr["t"], "type": "low_clip_similarity",
                              "value": fr["similarity"],
                              "note": "Karakter jauh dari lock — cek frame manual."})
        if report["match_cut_ssim"] is not None and \
                report["match_cut_ssim"] < MATCH_CUT_THRESHOLD:
            flags.append({"t": 0.0, "type": "low_match_cut_ssim",
                          "value": report["match_cut_ssim"],
                          "note": "Frame pertama jauh dari frame terakhir klip "
                                  "sebelumnya — sambungan akan lompat."})
        if report["audio_per_second"]:
            for a in report["audio_per_second"]:
                if a["silent"]:
                    flags.append({"t": float(a["second"]), "type": "silent_second",
                                  "value": a["rms_db"],
                                  "note": f"Detik {a['second']} senyap "
                                          f"(RMS {a['rms_db']} dB)."})
        flags.sort(key=lambda f: (f["t"], f["type"]))
        report["flags"] = flags
        report["elapsed_s"] = round(time.time() - t_start, 1)

        with open(out_path, "w") as f:
            json.dump(report, f, indent=2, ensure_ascii=False)
        print(f"laporan ditulis: {out_path} ({time.time() - t_start:.1f} dtk)")
        print(f"CLIP mean {report['clip_similarity']['mean']:.4f} | "
              f"min {report['clip_similarity']['min']:.4f} "
              f"@ {report['clip_similarity']['worst_t']} dtk | "
              f"SSIM mean {report['ssim_consecutive']['mean']:.4f} | "
              f"match-cut {report['match_cut_ssim']} | "
              f"flag: {len(flags)}")
        return 0
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
