# UniDownloader Android (standalone)

This project packages the supplied `main2.py` Flask + yt-dlp application inside an Android APK using Chaquopy. The Flask server starts automatically inside the app process on `127.0.0.1:8765`; the user does not need a PC or to start a server manually.

## Build the APK with GitHub

1. Create a new GitHub repository named `UniDownloader-Android`.
2. Upload the **contents** of this project (keep the `.github/workflows/build-apk.yml` path).
3. Open the repository's **Actions** tab.
4. Select **Build UniDownloader APK**, then press **Run workflow**. A push to `main` also starts a build.
5. Open the completed workflow run and download the `UniDownloader-debug-apk` artifact.
6. Extract the artifact ZIP and install `app-debug.apk` on your Android phone. Allow installation from the file manager if Android asks.

The APK is a debug-signed APK for testing and personal installation. A Play Store release needs a separately configured release signing key.

## Android implementation

- Chaquopy embeds Python 3.12, Flask and yt-dlp in the app.
- An Android foreground service starts the local Flask server automatically.
- WebView displays the existing UniDownloader interface.
- Completed files are handed to Android Download Manager and saved in the public **Downloads** folder.
- The Python database and working files are stored in the app's private data directory.

## Known limitations to test

- The supplied app detects FFmpeg with `shutil.which("ffmpeg")`. This Android package does not bundle FFmpeg, so the existing fallback behavior is used. MP3/WAV extraction and merging separate high-resolution video/audio streams may therefore be unavailable; the app may fall back to formats such as M4A or a single combined video stream.
- Site extractors can change over time. Update yt-dlp and rebuild if a supported site changes its interface.
- The app targets 64-bit ARM Android phones (`arm64-v8a`) and x86_64 emulators, with Android 7.0/API 24 or newer.
- Android may stop background work under battery restrictions. Keep the app open while a download is active during initial testing.
- Download only material you own or are authorized to save, and follow each platform's terms.

## Project layout

```text
.
├── app/
│   ├── build.gradle
│   └── src/main/
│       ├── AndroidManifest.xml
│       ├── java/com/unidownloader/app/
│       │   ├── MainActivity.java
│       │   └── ServerService.java
│       └── python/main2.py
├── .github/workflows/build-apk.yml
├── build.gradle
├── settings.gradle
└── gradle.properties
```
