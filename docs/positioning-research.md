# Product positioning research

Research date: 30 December 2026. This compares public project documentation and GitHub metadata, not download accuracy, market share or a controlled usability study. Feature coverage and project status may change.

| Project | What it emphasizes | Strength and trade-off for a visitor | Decision for trackfetch |
| --- | --- | --- | --- |
| [spotDL](https://github.com/spotDL/spotify-downloader) | Spotify playlist URLs, YouTube matching, album art and metadata. | The familiar Spotify workflow is immediately clear; its setup and provider caveats still need explanation. | Lead with text lists, clearly say Spotify is optional metadata and do not imply Spotify supplies audio. |
| [Seal](https://github.com/JunkFood02/Seal) | Android audio and video downloads powered by yt-dlp. | Screenshots, translations and several download channels make the app approachable; a link-oriented video tool serves a different job from a text-list music workflow. | Show real app screenshots, link directly to releases and state the Android ABI. |
| [YTDLnis](https://github.com/deniscerri/ytdlnis) | Full-featured Android audio/video downloads with yt-dlp. | Rich formats and distribution choices serve advanced users, but choosing among builds requires care. | Make the supported Android 8+/arm64 APK explicit and keep technical build details secondary. |
| [yt-dlp](https://github.com/yt-dlp/yt-dlp) | A general command-line audio/video downloader. | Broad extraction support and configuration give control; its long reference is more demanding for a first-time song-list user. | Show one input format and a short path to installation before the advanced reference. |
| [Sockseek, formerly slsk-batchdl](https://github.com/fiso64/sockseek) | Soulseek search and bulk downloads; its 4.0 beta describes a daemon and web UI. | Batch matching and a web UI address large collections, while Soulseek credentials and peer availability form a different setup and source model. | Describe trackfetch's own music sources precisely; do not claim Soulseek support or guaranteed matches. |

## Evidence behind the copy

- `src/trackfetch/config_pkg/constants.py` sets iTunes as the default metadata source; Spotify is optional. `src/trackfetch/core/pipeline.py` handles configured music sources and lyrics.
- `src/trackfetch/core/runner.py` uses `done.txt` and `failed.txt`; these are disabled by `--no-logs`.
- `scripts/bundle_tools.py` and the release workflow build archives containing yt-dlp, FFmpeg, FFprobe and Deno. The CLI resolves updated yt-dlp, PATH, then bundled tools (`src/trackfetch/core/tools.py`).
- Android `app/build.gradle.kts` sets minSdk 26 and arm64-v8a. Its README explicitly records remaining real-device verification. The UI imports files into the public music library through `OutputRepository.kt`.

A matching result or lyrics are not guaranteed. Source availability, user permissions and service restrictions affect downloads. The product is intended for content the user has the right to download.
