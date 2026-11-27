# Analisa repo tools buat YouTube — 27 Nov 2026

Sumber: `applied-repos-github-links.md` (45 tool, dicek hidup 27 Nov 2026).
Lingkungan: VM CPU-only (tanpa GPU), venv `~/workspace/venvs/clip-tools`, ffmpeg 8.1.2.
Channel: Fadil eko utomo (@fadilekoutomo), 985 subs, target 1 Short/hari, global (US/UK/AU/CA).

## A. Sudah jalan, langsung ngaruh — pakai terus

1. **vidIQ** (terhubung) — riset tren + keyword + outlier kompetitor. Bukti: Miko Penasaran lahir
   dari "Curious Cat" Blooptz (3,3 jt views, 44.838 views/jam). Pakai SEBELUM tiap video:
   trending cat Shorts + rising keyword niche "cat". Biaya 5 kredit/call riset.
2. **custom.youtube** (konektor sendiri) — upload + jadwal + `channel-info` + `video-stats`
   (baru). Monitoring harian: subs, views, likes, komentar per video. CATATAN: token mati
   27 Nov ~23:02 WIB (401) — monitoring tertahan sampai authorize ulang.
3. **CLIP open-clip + scikit-image SSIM + YAMNet** (ter-install) — cek kualitas klip:
   CLIP = frame mirip lock karakter atau tidak; SSIM = cut mulus atau lompat;
   YAMNet = meow beneran meow vs ucapan manusia vs senyap. Dijadikan skrip otomatis
   `~/workspace/tools/cek-klip.py` (dibangun 27 Nov 2026).
4. **Kokoro TTS** — suara "Hello!" + narasi pendek (0,44x real-time CPU, frasa pendek saja).
5. **Clip Factory** (PySceneDetect, WhisperX, ffmpeg, mediapipe, RIFE, Remotion) — potong +
   rakit + caption UGC. Hanya video milik sendiri.

## B. Siap dipakai, belum dimanfaatin — gas sekarang

6. **Ide AutoClip (word-index)** — referensi saja, jangan install aplikasinya. Idenya: cari
   momen dari kata di transkrip (word-index highlight), bukan nonton manual. Terapkan ke
   video panjang sendiri via WhisperX + Clip Factory.
7. **RIFE safetensors** — interpolasi frame (~8 dtk/frame 720p CPU). Pakai buat slow-mo
   halus / perbaiki gerakan patah di klip generate. JANGAN repo ECCV2022-RIFE (flownet.pkl
   diblokir permanen).

## C. Butuh Colab T4 gratis — siapin notebook, jalanin di Colab

8. **Qwen3-VL 2B/4B/8B** — tanya video: "di detik berapa anak menoleh / ikan ada berapa /
   jelaga ada nggak?" Gantiin cek frame manual per 0,5 detik. Ini yang paling ngaruh buat
   standar tinggi fadil (cek karakter + hitung ikan + jelaga).
9. **VACE-1.3B** — edit klip yang 90% bagus (mis. ubah warna ikan golden jadi hitam)
   TANPA regenerate. Obat buat masalah grill "regenerate vs edit".
10. **Wan 2.2 TI2V-5B (first+last frame)** — jalan keluar plafon grill: handover (a)->(b)
    sebagai first+last frame beneran, bukan saran teks. Butuh setup Colab + dataset lock.
11. **SeedVR2** — upscale final 704x1248 -> 1080x1920 (1-step diffusion).

## D. Jangan dipakai

- **FLUX.1 Fill [dev], InsightFace (bobot), ProPainter** — lisensi NON-KOMERSIAL, bentrok
  monetisasi YouTube. Jangan sentuh buat konten.
- **Clips Kitty** — Windows 10/11 saja. **LongShot** — lisensi belum terverifikasi.
- **Chatterbox** — proyek retired Agt 2026. **Voice-Pro** — kloning suara, belum perlu +
  rawan consent. **vocal-ai** — server, SSPL.
- **mcp-video / vibevideo-mcp** — MCP server, tidak ada MCP client di sini.
- **open-higgsfield-skills** — generasi jalan di server berbayar.

## E. Tidak relevan buat YT (sudah ada yang gantiin)

- Wan2GP (launcher), Mix Studio, ComfyUI-Angelo, Hyperframes/Revideo (alternatif Remotion),
  DINOv2 (CLIP sudah cukup), OpenClip (alur YouTube->klip bentrok aturan video sendiri).

## F. Tambahan dari paste riset 27 Nov 2026 (evaluasi + cek freshness via GitHub API)

- **youtube-transcript-api** (jdepoix, MIT, push 9 Nov 2026 — FRESH, 8.668 stars): BERGUNA.
  Tarik transkrip Shorts kompetitor buat riset hook. Batasan: hanya jalan kalau videonya
  ada caption; banyak Shorts tidak ada caption. CPU, tanpa API key. Masuk ke kit riset.
- **MoviePy** (MIT, push 26 Agu 2026 — FRESH, 15.222 stars): TIDAK PERLU. ffmpeg sudah
  menutup semua kebutuhan edit; MoviePy lebih lambat/berat.
- **google-api-python-client** (freshness BELUM terverifikasi — GitHub API rate-limit dari
  IP egress ini): TIDAK PERLU sebagai pengganti helper (custom.youtube sudah jalan end-to-end
  pakai stdlib urllib). TAPI paste ini mengungkap gap nyata: **YouTube Analytics API** —
  satu-satunya sumber retention + swipe-away rate + views per jam pertama. video-stats
  sekarang cuma views/likes/komen. AKSI: tambah scope `yt-analytics.readonly` saat
  authorize ulang berikutnya (token sedang mati, re-auth sedang jalan).
- **ShortGPT** (RayVentura, MIT, push TERAKHIR 10 Feb 2025 — STALE ~21 bulan, 8.214 stars):
  SKIP. Alat produksi massal faceless + tidak terawat.
- **MoneyPrinterTurbo** (harry0703): freshness BELUM terverifikasi (rate-limit GitHub).
  Kalaupun fresh: alat produksi massal faceless (script+voice+footage+subtitle otomatis) —
  SKIP buat Si Gemoy (bentrokan standar kualitas + risiko repetitive YPP).
- **TubeBuddy / Social Blade** (bukan repo): vidIQ sudah menutup riset; Social Blade tier
  gratis bisa jadi cross-check subs/views kompetitor. Prioritas rendah.
- **Koreksi angka monetisasi di paste:** 1.000 subs + 4.000 jam / 10 jt views adalah ambang
  SAAT INI (benar sampai 31 Jan 2027). Mulai 1 Feb 2027 naik 2x lipat: 8.000 jam / 20 jt
  views (terverifikasi vs YouTube Help). Target daftar tetap akhir Des 2026. Tier bawah
  (500 subs + 3.000 jam / 3 jt views) tidak berubah.
- **Koreksi rencana 90 hari di paste:** strukturnya bagus, tapi fadil BUKAN day-1 — channel
  sudah ada (985 subs), karakter lock, pipeline jadi, video pertama terjadwal. Dia sudah
  di fase iterasi. "1-2 Shorts/hari" di paste bentrok aturan 1/hari (ide beda tiap video);
  2/hari maksimal di hari ramai saja. Niche + bahasa (pertanyaan penutup paste): kucing
  Persian (Si Gemoy/Miko), target global, caption/hashtag Inggris — sudah diketahui,
  tidak perlu ditanya lagi.
