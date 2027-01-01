import sys
import subprocess
import importlib.util

import os
import re
import shutil
import socket
import sqlite3
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

from flask import Flask, jsonify, render_template_string, request, send_file
import yt_dlp

app = Flask(__name__)
FFMPEG_OK = shutil.which("ffmpeg") is not None

BASE_DIR = Path(os.environ.get("UNIDOWNLOADER_HOME", str(Path.home() / "UniDownloader")))
BASE_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = BASE_DIR / "unidownloader.db"
DEFAULT_DOWNLOAD_DIR = BASE_DIR / "Downloads"
DEFAULT_DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)

# In-memory job tracker for live progress
JOBS = {}
JOBS_LOCK = threading.Lock()


# ---------------- Database (Settings + History) ----------------
def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with get_db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT,
                url TEXT,
                platform TEXT,
                mode TEXT,
                quality TEXT,
                filename TEXT,
                created_at TEXT
            )
        """)
        defaults = {
            "default_mode": "video",
            "default_video_quality": "best",
            "default_audio_format": "mp3",
            "default_audio_bitrate": "192",
            "auto_fetch": "1",
            "embed_thumbnail": "0",
            "no_playlist": "1",
            "filename_template": "%(title).80s",
            "download_dir": str(DEFAULT_DOWNLOAD_DIR),
        }
        for k, v in defaults.items():
            conn.execute("INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)", (k, v))
        conn.commit()


def load_settings():
    with get_db() as conn:
        rows = conn.execute("SELECT key, value FROM settings").fetchall()
        return {r["key"]: r["value"] for r in rows}


def save_settings(updates: dict):
    allowed = {
        "default_mode",
        "default_video_quality",
        "default_audio_format",
        "default_audio_bitrate",
        "auto_fetch",
        "embed_thumbnail",
        "no_playlist",
        "filename_template",
        "download_dir",
    }
    with get_db() as conn:
        for k, v in updates.items():
            if k in allowed:
                conn.execute(
                    "INSERT INTO settings (key, value) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (k, str(v)),
                )
        conn.commit()


def add_history(title, url, platform, mode, quality, filename):
    with get_db() as conn:
        conn.execute(
            "INSERT INTO history (title, url, platform, mode, quality, filename, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (title, url, platform, mode, quality, filename, datetime.now().strftime("%Y-%m-%d %H:%M")),
        )
        conn.commit()


init_db()


# ---------------- Helpers ----------------
def get_local_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


def extract_first_url(text: str) -> str:
    if not text:
        return ""
    match = re.search(r"https?://\S+", text)
    return match.group(0).strip() if match else text.strip()


def format_duration(seconds):
    if not seconds:
        return "—"
    seconds = int(seconds)
    m, s = divmod(seconds, 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def format_number(n):
    if not n:
        return "—"
    n = int(n)
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M"
    if n >= 1_000:
        return f"{n / 1_000:.1f}K"
    return str(n)


def strip_ansi(text: str) -> str:
    return re.sub(r"\x1b\[[0-9;]*m", "", text or "")


# ---------------- HTML Mobile UI ----------------
HTML_UI = r"""
<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no" />
  <meta name="theme-color" content="#0B0E14" />
  <link rel="manifest" href="/manifest.json" />
  <title>UniDownloader</title>
  <style>
    :root {
      --bg: #0B0E14;
      --card: #151923;
      --card-2: #10141D;
      --border: #252B3B;
      --text: #F8FAFC;
      --muted: #94A3B8;
      --accent: #3B82F6;
      --accent-2: #2563EB;
      --green: #16A34A;
      --green-light: #4ADE80;
      --red: #F87171;
      --amber: #FCD34D;
    }
    * { box-sizing: border-box; margin: 0; padding: 0; font-family: system-ui, -apple-system, BlinkMacSystemFont, sans-serif; }
    body {
      background: var(--bg);
      color: var(--text);
      min-height: 100vh;
      display: flex;
      justify-content: center;
      padding: 16px 14px 86px;
    }
    .app { width: 100%; max-width: 460px; display: flex; flex-direction: column; gap: 14px; }

    /* Header */
    .header { display: flex; justify-content: space-between; align-items: flex-start; gap: 10px; }
    .header h1 { font-size: 23px; font-weight: 800; letter-spacing: -0.4px; }
    .header p { font-size: 12px; color: var(--muted); margin-top: 2px; }
    .badge {
      font-size: 10px; font-weight: 700; padding: 5px 9px; border-radius: 999px; white-space: nowrap;
      background: {{ '#14532D' if ffmpeg_ok else '#451A03' }};
      color: {{ '#86EFAC' if ffmpeg_ok else '#FCD34D' }};
      border: 1px solid {{ '#166534' if ffmpeg_ok else '#78350F' }};
    }

    /* Tabs */
    .tab-panel { display: none; flex-direction: column; gap: 12px; }
    .tab-panel.active { display: flex; }

    /* Cards & Inputs */
    .card {
      background: var(--card); border: 1px solid var(--border);
      border-radius: 16px; padding: 15px; display: flex; flex-direction: column; gap: 11px;
    }
    .card-title { font-size: 13px; font-weight: 700; color: #CBD5E1; letter-spacing: 0.2px; }
    label { font-size: 12px; font-weight: 600; color: #CBD5E1; display: block; margin-bottom: 5px; }
    input[type="text"], input[type="url"], select {
      width: 100%; background: var(--bg); color: var(--text);
      border: 1px solid #334155; border-radius: 11px; padding: 12px 13px; font-size: 14px; outline: none;
    }
    input:focus, select:focus { border-color: var(--accent); }

    .row { display: flex; gap: 9px; }
    button {
      border: none; border-radius: 11px; padding: 12px 14px; font-size: 14px; font-weight: 700;
      cursor: pointer; color: #FFF; transition: transform 0.08s, opacity 0.15s;
    }
    button:active { transform: scale(0.98); opacity: 0.85; }
    button:disabled { opacity: 0.45; cursor: not-allowed; }
    .btn-sec { background: #2D3548; flex: 1; }
    .btn-primary { background: var(--accent-2); width: 100%; }
    .btn-success { background: var(--green); width: 100%; font-size: 15px; padding: 14px; }
    .btn-danger { background: #7F1D1D; color: #FECACA; font-size: 12px; padding: 8px 12px; }
    .btn-small { font-size: 12px; padding: 7px 11px; border-radius: 8px; }

    /* Mode Segmented Switch */
    .segmented {
      display: grid; grid-template-columns: 1fr 1fr; gap: 6px;
      background: var(--bg); padding: 5px; border-radius: 12px; border: 1px solid var(--border);
    }
    .seg-btn {
      background: transparent; color: var(--muted); padding: 9px; border-radius: 8px; font-size: 13px; font-weight: 700;
    }
    .seg-btn.active { background: var(--accent-2); color: #FFF; }

    /* Preview */
    .preview {
      display: none; background: var(--card-2); border: 1px solid var(--border);
      border-radius: 14px; padding: 12px; gap: 10px; flex-direction: column;
    }
    .preview img { width: 100%; border-radius: 9px; max-height: 205px; object-fit: cover; background: #1E2433; }
    .preview-title { font-size: 14px; font-weight: 700; line-height: 1.35; }
    .preview-meta { font-size: 12px; color: var(--muted); display: flex; flex-wrap: wrap; gap: 8px; }
    .chip { background: #1E2433; padding: 3px 8px; border-radius: 6px; font-size: 11px; color: #CBD5E1; }

    /* Progress Bar */
    .progress-wrap { display: none; flex-direction: column; gap: 6px; margin-top: 4px; }
    .progress-track { width: 100%; height: 10px; background: var(--bg); border-radius: 999px; overflow: hidden; border: 1px solid var(--border); }
    .progress-fill { height: 100%; width: 0%; background: linear-gradient(90deg, #3B82F6, #22C55E); transition: width 0.2s ease; }
    .progress-stats { display: flex; justify-content: space-between; font-size: 11px; color: var(--muted); }

    .status { font-size: 12px; color: var(--muted); text-align: center; min-height: 16px; word-break: break-word; }
    .status.ok { color: var(--green-light); }
    .status.err { color: var(--red); }

    /* Toggle Row */
    .toggle-row {
      display: flex; justify-content: space-between; align-items: center; padding: 8px 0;
      border-bottom: 1px solid #1E2433;
    }
    .toggle-row:last-child { border-bottom: none; padding-bottom: 0; }
    .toggle-info strong { font-size: 13px; display: block; }
    .toggle-info span { font-size: 11px; color: var(--muted); }
    .switch { position: relative; width: 44px; height: 24px; flex-shrink: 0; }
    .switch input { opacity: 0; width: 0; height: 0; }
    .slider {
      position: absolute; cursor: pointer; inset: 0; background: #334155;
      border-radius: 999px; transition: 0.2s;
    }
    .slider:before {
      content: ""; position: absolute; height: 18px; width: 18px; left: 3px; bottom: 3px;
      background: #FFF; border-radius: 50%; transition: 0.2s;
    }
    .switch input:checked + .slider { background: var(--accent-2); }
    .switch input:checked + .slider:before { transform: translateX(20px); }

    /* History List */
    .history-item {
      background: var(--card-2); border: 1px solid var(--border); border-radius: 12px;
      padding: 11px; display: flex; flex-direction: column; gap: 6px;
    }
    .history-title { font-size: 13px; font-weight: 700; line-height: 1.3; }
    .history-meta { font-size: 11px; color: var(--muted); display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
    .history-actions { display: flex; gap: 8px; margin-top: 2px; }
    .empty-state { text-align: center; color: var(--muted); font-size: 13px; padding: 28px 10px; }

    /* Bottom Navigation */
    .bottom-nav {
      position: fixed; bottom: 0; left: 50%; transform: translateX(-50%);
      width: 100%; max-width: 460px; background: rgba(17, 21, 30, 0.96);
      backdrop-filter: blur(10px); border-top: 1px solid var(--border);
      display: grid; grid-template-columns: repeat(3, 1fr); padding: 8px 10px 10px; z-index: 50;
    }
    .nav-btn {
      background: transparent; color: var(--muted); display: flex; flex-direction: column;
      align-items: center; gap: 3px; padding: 6px; font-size: 11px; font-weight: 700; border-radius: 10px;
    }
    .nav-btn .icon { font-size: 17px; }
    .nav-btn.active { color: #60A5FA; background: rgba(59, 130, 246, 0.12); }
  </style>
</head>
<body>
  <div class="app">
    <!-- Top Header -->
    <div class="header">
      <div>
        <h1>UniDownloader</h1>
        <p>YouTube • TikTok • Instagram • Pinterest</p>
      </div>
      <span class="badge">{{ 'FFmpeg Ready' if ffmpeg_ok else 'No FFmpeg (Fallback)' }}</span>
    </div>

    <!-- TAB 1: DOWNLOAD -->
    <div id="tab-download" class="tab-panel active">
      <div class="card">
        <div>
          <label for="urlInput">Video / Audio URL</label>
          <input id="urlInput" type="url" placeholder="Paste link here..." value="{{ shared_url }}" />
        </div>
        <div class="row">
          <button class="btn-sec" onclick="pasteLink()">📋 Paste Link</button>
          <button class="btn-sec" onclick="clearAll()">✕ Clear</button>
        </div>
        <button id="fetchBtn" class="btn-primary" onclick="fetchInfo()">Fetch Preview & Info</button>
      </div>

      <div id="previewBox" class="preview">
        <img id="thumbImg" src="" alt="Thumbnail" />
        <div class="preview-title" id="videoTitle"></div>
        <div class="preview-meta" id="videoMeta"></div>
      </div>

      <div class="card">
        <div class="segmented">
          <button id="modeVideoBtn" class="seg-btn active" onclick="setMode('video')">🎬 Video</button>
          <button id="modeAudioBtn" class="seg-btn" onclick="setMode('audio')">🎵 Audio Only</button>
        </div>

        <!-- Video Options -->
        <div id="videoOptions">
          <label for="videoQualitySelect">Video Quality</label>
          <select id="videoQualitySelect">
            <option value="best">Best Available (MP4)</option>
            <option value="1080">1080p (Full HD)</option>
            <option value="720">720p (HD)</option>
            <option value="480">480p (SD)</option>
            <option value="360">360p (Data Saver)</option>
          </select>
        </div>

        <!-- Audio Options -->
        <div id="audioOptions" style="display:none;">
          <div class="row">
            <div style="flex:1;">
              <label for="audioFormatSelect">Audio Format</label>
              <select id="audioFormatSelect">
                <option value="mp3">MP3</option>
                <option value="m4a">M4A</option>
                <option value="wav">WAV</option>
              </select>
            </div>
            <div style="flex:1;">
              <label for="audioBitrateSelect">Bitrate</label>
              <select id="audioBitrateSelect">
                <option value="320">320 kbps (HQ)</option>
                <option value="192">192 kbps (Standard)</option>
                <option value="128">128 kbps (Small)</option>
              </select>
            </div>
          </div>
        </div>

        <button id="downloadBtn" class="btn-success" onclick="startDownload()">Download to Device</button>

        <div id="progressWrap" class="progress-wrap">
          <div class="progress-track"><div id="progressFill" class="progress-fill"></div></div>
          <div class="progress-stats">
            <span id="progressPct">0%</span>
            <span id="progressSpeed">—</span>
            <span id="progressEta">ETA: —</span>
          </div>
        </div>

        <div id="status" class="status">Ready</div>
      </div>
    </div>

    <!-- TAB 2: HISTORY -->
    <div id="tab-history" class="tab-panel">
      <div class="card">
        <div style="display:flex; justify-content:space-between; align-items:center;">
          <span class="card-title">Download History</span>
          <button class="btn-danger" onclick="clearHistory()">Clear All</button>
        </div>
        <div id="historyList" style="display:flex; flex-direction:column; gap:9px;"></div>
      </div>
    </div>

    <!-- TAB 3: SETTINGS -->
    <div id="tab-settings" class="tab-panel">
      <div class="card">
        <span class="card-title">Default Download Preferences</span>

        <div>
          <label for="setDefaultMode">Default Mode</label>
          <select id="setDefaultMode">
            <option value="video">Video</option>
            <option value="audio">Audio Only</option>
          </select>
        </div>

        <div>
          <label for="setDefaultVideoQ">Default Video Quality</label>
          <select id="setDefaultVideoQ">
            <option value="best">Best Available (MP4)</option>
            <option value="1080">1080p (Full HD)</option>
            <option value="720">720p (HD)</option>
            <option value="480">480p (SD)</option>
            <option value="360">360p (Data Saver)</option>
          </select>
        </div>

        <div class="row">
          <div style="flex:1;">
            <label for="setDefaultAudioFmt">Default Audio Format</label>
            <select id="setDefaultAudioFmt">
              <option value="mp3">MP3</option>
              <option value="m4a">M4A</option>
              <option value="wav">WAV</option>
            </select>
          </div>
          <div style="flex:1;">
            <label for="setDefaultAudioBit">Default Bitrate</label>
            <select id="setDefaultAudioBit">
              <option value="320">320 kbps</option>
              <option value="192">192 kbps</option>
              <option value="128">128 kbps</option>
            </select>
          </div>
        </div>

        <div>
          <label for="setFilenameTemplate">Filename Template</label>
          <input id="setFilenameTemplate" type="text" placeholder="%(title).80s" />
        </div>

        <div>
          <label for="setDownloadDir">Server Save Folder</label>
          <input id="setDownloadDir" type="text" />
        </div>
      </div>

      <div class="card">
        <span class="card-title">Behavior Toggles</span>

        <div class="toggle-row">
          <div class="toggle-info">
            <strong>Auto-Fetch on Paste</strong>
            <span>Link paste karte hi info aur thumbnail load ho</span>
          </div>
          <label class="switch">
            <input id="setAutoFetch" type="checkbox" />
            <span class="slider"></span>
          </label>
        </div>

        <div class="toggle-row">
          <div class="toggle-info">
            <strong>Single Video Only</strong>
            <span>Playlist URL se sirf current video download ho</span>
          </div>
          <label class="switch">
            <input id="setNoPlaylist" type="checkbox" />
            <span class="slider"></span>
          </label>
        </div>

        <div class="toggle-row">
          <div class="toggle-info">
            <strong>Embed Thumbnail (Audio)</strong>
            <span>MP3/M4A mein cover art save ho (needs FFmpeg)</span>
          </div>
          <label class="switch">
            <input id="setEmbedThumb" type="checkbox" />
            <span class="slider"></span>
          </label>
        </div>

        <button class="btn-primary" style="margin-top:6px;" onclick="saveSettingsUI()">Save Settings</button>
        <div id="settingsStatus" class="status"></div>
      </div>

      <div class="card">
        <span class="card-title">System Status</span>
        <div style="font-size:12px; color:var(--muted); line-height:1.6;">
          <div><strong>FFmpeg:</strong> {{ 'Installed (MP3, WAV, 1080p+ Merge OK)' if ffmpeg_ok else 'Not Found (Install FFmpeg for MP3/WAV & 1080p+ merge)' }}</div>
          <div><strong>Database:</strong> SQLite (Settings & History persistent)</div>
        </div>
      </div>
    </div>
  </div>

  <!-- Bottom Navigation Bar -->
  <nav class="bottom-nav">
    <button class="nav-btn active" onclick="switchTab('download', this)">
      <span class="icon">⬇️</span><span>Download</span>
    </button>
    <button class="nav-btn" onclick="switchTab('history', this)">
      <span class="icon">🕘</span><span>History</span>
    </button>
    <button class="nav-btn" onclick="switchTab('settings', this)">
      <span class="icon">⚙️</span><span>Settings</span>
    </button>
  </nav>

  <script>
    let currentMode = "video";
    let appSettings = {};
    let pollTimer = null;

    const urlInput = document.getElementById("urlInput");
    const statusEl = document.getElementById("status");
    const previewBox = document.getElementById("previewBox");

    function setStatus(msg, type = "") {
      statusEl.textContent = msg;
      statusEl.className = "status " + type;
    }

    function switchTab(tabName, btn) {
      document.querySelectorAll(".tab-panel").forEach(p => p.classList.remove("active"));
      document.querySelectorAll(".nav-btn").forEach(b => b.classList.remove("active"));
      document.getElementById("tab-" + tabName).classList.add("active");
      btn.classList.add("active");
      if (tabName === "history") loadHistory();
      if (tabName === "settings") loadSettings();
    }

    function setMode(mode) {
      currentMode = mode;
      document.getElementById("modeVideoBtn").classList.toggle("active", mode === "video");
      document.getElementById("modeAudioBtn").classList.toggle("active", mode === "audio");
      document.getElementById("videoOptions").style.display = mode === "video" ? "block" : "none";
      document.getElementById("audioOptions").style.display = mode === "audio" ? "block" : "none";
      document.getElementById("downloadBtn").textContent =
        mode === "audio" ? "Download Audio" : "Download Video";
    }

    async function loadSettings() {
      try {
        const res = await fetch("/api/settings");
        appSettings = await res.json();

        document.getElementById("videoQualitySelect").value = appSettings.default_video_quality || "best";
        document.getElementById("audioFormatSelect").value = appSettings.default_audio_format || "mp3";
        document.getElementById("audioBitrateSelect").value = appSettings.default_audio_bitrate || "192";
        setMode(appSettings.default_mode || "video");

        document.getElementById("setDefaultMode").value = appSettings.default_mode || "video";
        document.getElementById("setDefaultVideoQ").value = appSettings.default_video_quality || "best";
        document.getElementById("setDefaultAudioFmt").value = appSettings.default_audio_format || "mp3";
        document.getElementById("setDefaultAudioBit").value = appSettings.default_audio_bitrate || "192";
        document.getElementById("setFilenameTemplate").value = appSettings.filename_template || "%(title).80s";
        document.getElementById("setDownloadDir").value = appSettings.download_dir || "";
        document.getElementById("setAutoFetch").checked = appSettings.auto_fetch === "1";
        document.getElementById("setNoPlaylist").checked = appSettings.no_playlist === "1";
        document.getElementById("setEmbedThumb").checked = appSettings.embed_thumbnail === "1";
      } catch {}
    }

    async function saveSettingsUI() {
      const sStatus = document.getElementById("settingsStatus");
      const payload = {
        default_mode: document.getElementById("setDefaultMode").value,
        default_video_quality: document.getElementById("setDefaultVideoQ").value,
        default_audio_format: document.getElementById("setDefaultAudioFmt").value,
        default_audio_bitrate: document.getElementById("setDefaultAudioBit").value,
        filename_template: document.getElementById("setFilenameTemplate").value.trim() || "%(title).80s",
        download_dir: document.getElementById("setDownloadDir").value.trim(),
        auto_fetch: document.getElementById("setAutoFetch").checked ? "1" : "0",
        no_playlist: document.getElementById("setNoPlaylist").checked ? "1" : "0",
        embed_thumbnail: document.getElementById("setEmbedThumb").checked ? "1" : "0",
      };
      try {
        const res = await fetch("/api/settings", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
        if (!res.ok) throw new Error("Failed to save");
        appSettings = payload;
        sStatus.textContent = "Settings saved!";
        sStatus.className = "status ok";
      } catch (e) {
        sStatus.textContent = e.message;
        sStatus.className = "status err";
      }
    }

    async function pasteLink() {
      try {
        const text = await navigator.clipboard.readText();
        if (text) {
          urlInput.value = text.trim();
          setStatus("Link pasted.", "ok");
          if (appSettings.auto_fetch === "1") fetchInfo();
        } else {
          setStatus("Clipboard is empty.", "err");
        }
      } catch {
        setStatus("Long-press inside the URL box to paste.", "err");
      }
    }

    function clearAll() {
      urlInput.value = "";
      previewBox.style.display = "none";
      document.getElementById("progressWrap").style.display = "none";
      setStatus("Ready");
    }

    async function fetchInfo() {
      const url = urlInput.value.trim();
      if (!url) return setStatus("Pehle link paste karein.", "err");

      const btn = document.getElementById("fetchBtn");
      btn.disabled = true;
      setStatus("Fetching info...");

      try {
        const res = await fetch("/api/info", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ url }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || "Could not fetch info");

        document.getElementById("thumbImg").src = data.thumbnail || "";
        document.getElementById("videoTitle").textContent = data.title;
        document.getElementById("videoMeta").innerHTML = `
          <span class="chip">${data.platform}</span>
          <span class="chip">⏱ ${data.duration}</span>
          <span class="chip">👁 ${data.views}</span>
          <span class="chip">👤 ${data.uploader}</span>
        `;
        previewBox.style.display = "flex";
        setStatus("Ready to download!", "ok");
      } catch (err) {
        setStatus(err.message, "err");
      } finally {
        btn.disabled = false;
      }
    }

    async function startDownload() {
      const url = urlInput.value.trim();
      if (!url) return setStatus("Pehle link paste karein.", "err");

      const dlBtn = document.getElementById("downloadBtn");
      const progressWrap = document.getElementById("progressWrap");
      const progressFill = document.getElementById("progressFill");
      const progressPct = document.getElementById("progressPct");
      const progressSpeed = document.getElementById("progressSpeed");
      const progressEta = document.getElementById("progressEta");

      dlBtn.disabled = true;
      progressWrap.style.display = "flex";
      progressFill.style.width = "0%";
      progressPct.textContent = "0%";
      progressSpeed.textContent = "—";
      progressEta.textContent = "ETA: —";
      setStatus("Starting download job...");

      const payload = {
        url,
        mode: currentMode,
        video_quality: document.getElementById("videoQualitySelect").value,
        audio_format: document.getElementById("audioFormatSelect").value,
        audio_bitrate: document.getElementById("audioBitrateSelect").value,
      };

      try {
        const res = await fetch("/api/download/start", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || "Failed to start job");

        const jobId = data.job_id;
        pollTimer = setInterval(async () => {
          try {
            const pr = await fetch(`/api/progress/${jobId}`);
            const st = await pr.json();

            progressFill.style.width = `${st.percent}%`;
            progressPct.textContent = `${st.percent.toFixed(1)}%`;
            progressSpeed.textContent = st.speed || "—";
            progressEta.textContent = st.eta ? `ETA: ${st.eta}` : "ETA: —";
            setStatus(st.message || "Working...");

            if (st.state === "done") {
              clearInterval(pollTimer);
              dlBtn.disabled = false;
              setStatus("Download complete! Saving to device...", "ok");

              // Trigger browser download
              const a = document.createElement("a");
              a.href = `/api/download/file/${jobId}`;
              a.download = st.filename || "";
              document.body.appendChild(a);
              a.click();
              a.remove();
            } else if (st.state === "error") {
              clearInterval(pollTimer);
              dlBtn.disabled = false;
              setStatus("Error: " + st.message, "err");
            }
          } catch {
            clearInterval(pollTimer);
            dlBtn.disabled = false;
            setStatus("Lost connection to server.", "err");
          }
        }, 700);
      } catch (err) {
        dlBtn.disabled = false;
        setStatus(err.message, "err");
      }
    }

    async function loadHistory() {
      const box = document.getElementById("historyList");
      box.innerHTML = `<div class="empty-state">Loading...</div>`;
      try {
        const res = await fetch("/api/history");
        const items = await res.json();
        if (!items.length) {
          box.innerHTML = `<div class="empty-state">Abhi koi download history nahi hai.</div>`;
          return;
        }
        box.innerHTML = items.map(item => `
          <div class="history-item">
            <div class="history-title">${escapeHtml(item.title || "Untitled")}</div>
            <div class="history-meta">
              <span class="chip">${item.mode === 'audio' ? '🎵' : '🎬'} ${escapeHtml(item.quality)}</span>
              <span class="chip">${escapeHtml(item.platform || '')}</span>
              <span>${escapeHtml(item.created_at || '')}</span>
            </div>
            <div class="history-actions">
              <button class="btn-sec btn-small" onclick='reuseLink(${JSON.stringify(item.url)}, ${JSON.stringify(item.mode)})'>Use Again</button>
              <button class="btn-sec btn-small" onclick='navigator.clipboard.writeText(${JSON.stringify(item.url)})'>Copy URL</button>
            </div>
          </div>
        `).join("");
      } catch {
        box.innerHTML = `<div class="empty-state">Could not load history.</div>`;
      }
    }

    function escapeHtml(str) {
      return String(str).replace(/[&<>"']/g, m => ({
        "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
      }[m]));
    }

    function reuseLink(url, mode) {
      urlInput.value = url;
      setMode(mode || "video");
      switchTab("download", document.querySelectorAll(".nav-btn")[0]);
      setStatus("Loaded from history. Tap Download or Fetch.", "ok");
    }

    async function clearHistory() {
      await fetch("/api/history/clear", { method: "POST" });
      loadHistory();
    }

    loadSettings().then(() => {
      if (urlInput.value.trim()) fetchInfo();
    });
  </script>
</body>
</html>
"""


# ---------------- Flask Routes ----------------
@app.route("/manifest.json")
def manifest():
    return jsonify({
        "name": "UniDownloader",
        "short_name": "UniDownloader",
        "start_url": "/",
        "display": "standalone",
        "background_color": "#0B0E14",
        "theme_color": "#0B0E14",
        "share_target": {
            "action": "/",
            "method": "GET",
            "params": {"title": "title", "text": "text", "url": "url"},
        },
    })


@app.route("/")
def index():
    raw_shared = request.args.get("url") or request.args.get("text") or ""
    return render_template_string(HTML_UI, ffmpeg_ok=FFMPEG_OK, shared_url=extract_first_url(raw_shared))


@app.route("/api/settings", methods=["GET", "POST"])
def api_settings():
    if request.method == "POST":
        save_settings(request.get_json(silent=True) or {})
    return jsonify(load_settings())


@app.route("/api/history", methods=["GET"])
def api_history():
    with get_db() as conn:
        rows = conn.execute("SELECT * FROM history ORDER BY id DESC LIMIT 50").fetchall()
        return jsonify([dict(r) for r in rows])


@app.route("/api/history/clear", methods=["POST"])
def api_history_clear():
    with get_db() as conn:
        conn.execute("DELETE FROM history")
        conn.commit()
    return jsonify({"ok": True})


@app.route("/api/info", methods=["POST"])
def api_info():
    data = request.get_json(silent=True) or {}
    url = extract_first_url(data.get("url", ""))
    if not url:
        return jsonify({"error": "Invalid URL"}), 400
    try:
        opts = {"quiet": True, "no_warnings": True, "noplaylist": True}
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
        return jsonify({
            "title": info.get("title", "Untitled"),
            "platform": info.get("extractor_key", "Unknown"),
            "duration": format_duration(info.get("duration")),
            "views": format_number(info.get("view_count")),
            "uploader": info.get("uploader", "Unknown"),
            "thumbnail": info.get("thumbnail", ""),
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


def _run_download_job(job_id, url, mode, video_quality, audio_format, audio_bitrate):
    settings = load_settings()
    save_dir = Path(settings.get("download_dir") or DEFAULT_DOWNLOAD_DIR)
    try:
        save_dir.mkdir(parents=True, exist_ok=True)
    except Exception:
        save_dir = DEFAULT_DOWNLOAD_DIR

    template = settings.get("filename_template") or "%(title).80s"
    no_playlist = settings.get("no_playlist", "1") == "1"
    embed_thumb = settings.get("embed_thumbnail", "0") == "1"

    def progress_hook(d):
        with JOBS_LOCK:
            job = JOBS.get(job_id)
            if not job:
                return
            if d["status"] == "downloading":
                total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                downloaded = d.get("downloaded_bytes") or 0
                pct = (downloaded / total * 100.0) if total else 0.0
                job["percent"] = round(min(99.5, pct), 1)
                job["speed"] = strip_ansi(d.get("_speed_str", "")).strip()
                job["eta"] = strip_ansi(d.get("_eta_str", "")).strip()
                job["message"] = "Downloading..."
            elif d["status"] == "finished":
                job["percent"] = 99.5
                job["message"] = "Finalizing / converting file..."

    opts = {
        "outtmpl": str(save_dir / f"{template}.%(ext)s"),
        "noplaylist": no_playlist,
        "quiet": True,
        "no_warnings": True,
        "progress_hooks": [progress_hook],
    }

    quality_label = ""
    if mode == "audio":
        if FFMPEG_OK:
            opts["format"] = "bestaudio/best"
            postprocessors = [{
                "key": "FFmpegExtractAudio",
                "preferredcodec": audio_format,
                "preferredquality": audio_bitrate if audio_format == "mp3" else "0",
            }]
            if embed_thumb and audio_format in {"mp3", "m4a"}:
                opts["writethumbnail"] = True
                postprocessors.append({"key": "FFmpegMetadata"})
                postprocessors.append({"key": "EmbedThumbnail"})
            opts["postprocessors"] = postprocessors
            quality_label = f"{audio_format.upper()} {audio_bitrate}k" if audio_format == "mp3" else audio_format.upper()
        else:
            opts["format"] = "bestaudio[ext=m4a]/bestaudio/best"
            quality_label = "M4A (Fallback)"
    else:
        if video_quality in {"1080", "720", "480", "360"}:
            h = int(video_quality)
            if FFMPEG_OK:
                opts["format"] = f"bestvideo[height<={h}]+bestaudio/best[height<={h}]/best"
                opts["merge_output_format"] = "mp4"
            else:
                opts["format"] = f"best[height<={h}]/best"
            quality_label = f"{video_quality}p"
        else:
            if FFMPEG_OK:
                opts["format"] = "bestvideo[ext=mp4]+bestaudio[ext=m4a]/bestvideo+bestaudio/best"
                opts["merge_output_format"] = "mp4"
            else:
                opts["format"] = "best[ext=mp4]/best"
            quality_label = "Best MP4"

    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=True)
            prepared = Path(ydl.prepare_filename(info))

        # Find final output path (accounts for MP3/WAV/MP4 post-processing)
        target = prepared
        if mode == "audio" and FFMPEG_OK:
            alt = prepared.with_suffix(f".{audio_format}")
            if alt.exists():
                target = alt
        elif FFMPEG_OK and mode == "video":
            alt = prepared.with_suffix(".mp4")
            if alt.exists():
                target = alt

        if not target.exists():
            candidates = sorted(save_dir.glob("*"), key=lambda p: p.stat().st_mtime, reverse=True)
            if not candidates:
                raise FileNotFoundError("Output file not found.")
            target = candidates[0]

        add_history(
            info.get("title", "Untitled"),
            url,
            info.get("extractor_key", "Unknown"),
            mode,
            quality_label,
            target.name,
        )

        with JOBS_LOCK:
            JOBS[job_id].update({
                "state": "done",
                "percent": 100.0,
                "message": "Complete!",
                "filepath": str(target),
                "filename": target.name,
                "eta": "0s",
            })
    except Exception as e:
        with JOBS_LOCK:
            JOBS[job_id].update({
                "state": "error",
                "message": str(e),
            })


@app.route("/api/download/start", methods=["POST"])
def api_download_start():
    data = request.get_json(silent=True) or {}
    url = extract_first_url(data.get("url", ""))
    if not url:
        return jsonify({"error": "Invalid URL"}), 400

    job_id = uuid.uuid4().hex
    with JOBS_LOCK:
        JOBS[job_id] = {
            "state": "running",
            "percent": 0.0,
            "speed": "",
            "eta": "",
            "message": "Initializing...",
            "filepath": "",
            "filename": "",
            "created": time.time(),
        }

    t = threading.Thread(
        target=_run_download_job,
        args=(
            job_id,
            url,
            data.get("mode", "video"),
            data.get("video_quality", "best"),
            data.get("audio_format", "mp3"),
            data.get("audio_bitrate", "192"),
        ),
        daemon=True,
    )
    t.start()
    return jsonify({"job_id": job_id})


@app.route("/api/progress/<job_id>", methods=["GET"])
def api_progress(job_id):
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if not job:
            return jsonify({"state": "error", "message": "Job not found"}), 404
        return jsonify({
            "state": job["state"],
            "percent": job["percent"],
            "speed": job["speed"],
            "eta": job["eta"],
            "message": job["message"],
            "filename": job["filename"],
        })


@app.route("/api/download/file/<job_id>", methods=["GET"])
def api_download_file(job_id):
    with JOBS_LOCK:
        job = JOBS.get(job_id)
    if not job or not job.get("filepath") or not Path(job["filepath"]).exists():
        return jsonify({"error": "File not available"}), 404
    return send_file(job["filepath"], as_attachment=True, download_name=job["filename"])



_SERVER_THREAD = None
_SERVER_LOCK = threading.Lock()

def start_server(port=8765):
    """Start Flask inside the Android app process; safe to call more than once."""
    global _SERVER_THREAD
    with _SERVER_LOCK:
        if _SERVER_THREAD is not None and _SERVER_THREAD.is_alive():
            return True
        def run():
            app.run(host="127.0.0.1", port=int(port), debug=False,
                    use_reloader=False, threaded=True)
        _SERVER_THREAD = threading.Thread(target=run, name="UniDownloaderFlask", daemon=True)
        _SERVER_THREAD.start()
    return True

if __name__ == "__main__":
    start_server(8765)
