# si-gemoy-tools

Tooling for the Si Gemoy YouTube channel (AI Persian kitten Shorts).

## Contents

- **custom.youtube/** — custom YouTube Data API v3 connector (stdlib-only Python).
  Uploads and schedules Shorts with resumable uploads, plus `channel-info`,
  `video-status` and `video-stats`. Auth lives in Muse's secure connector
  storage — no credentials in this repo.
- **tools/cek-klip.py** — automatic clip checker (CPU-only): CLIP similarity of
  every 0.5s frame against the character lock, SSIM match-cut score vs the
  previous clip's last frame, and per-second YAMNet audio classes. Flags
  seconds that need a manual look.
- **docs/analisa-youtube.md** — analysis of 45 YouTube tools/repos: what is
  used live, what needs a Colab GPU, and what is rejected.

## Notes

- No API keys, client secrets or tokens are stored here. Ever.
- The uploader helper only talks to `www.googleapis.com`.
