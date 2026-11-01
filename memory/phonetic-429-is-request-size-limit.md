---
type: project
title: Phonetic 429 means request too large
created: 2026-11-01
---

Since 2026-09-18, OpenRouter's Voxtral provider answers large request bodies with HTTP 429 "Provider returned error" and "temporarily rate-limited upstream". It is a request-size limit, so retrying does not help.

- WAV chunks up to 1.3 MB passed and from 2.1 MB failed. MP3 up to 893 KB passed. The exact limit is not known.
- Phonetic sends 32 kbps MP3 from upstream `c730630`. It falls back to WAV if ffmpeg is missing, which would bring the 429s back.
- Unreleased upstream commits keep version 1.0.1, so compare the `flake.lock` rev, not `phonetic --version`.
- Journal entries from before 2026-09-18 show large WAVs passing. Do not use them as evidence against the limit.
