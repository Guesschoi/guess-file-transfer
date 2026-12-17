#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
电脑 <-> 手机 文件互传 - 本地服务器
运行后在浏览器打开提示的地址即可

- 手机 -> 电脑：手机扫码上传，文件存入 uploads/
- 电脑 -> 手机：电脑在网页选择文件（或直接放入 share/），手机扫码下载
"""

import os
import sys
import socket
import threading
import subprocess
import webbrowser
import re
from pathlib import Path
from datetime import datetime

from flask import Flask, request, jsonify, send_from_directory, render_template_string

# 兼容 Windows 控制台 GBK 编码，避免 emoji 输出导致崩溃
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

# ── 配置 ──────────────────────────────────────────────
if getattr(sys, "frozen", False):
    # PyInstaller 打包后 __file__ 指向临时解压目录，改用 exe 所在目录
    BASE_DIR = Path(sys.executable).parent
else:
    BASE_DIR = Path(__file__).parent
SAVE_DIR = BASE_DIR / "uploads"   # 手机 -> 电脑 接收目录
SHARE_DIR = BASE_DIR / "share"    # 电脑 -> 手机 共享目录
PORT = 5500                       # 服务端口
# ──────────────────────────────────────────────────────

SAVE_DIR.mkdir(exist_ok=True)
SHARE_DIR.mkdir(exist_ok=True)

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 2 * 1024 * 1024 * 1024  # 最大 2 GB


def get_local_ips():
    """枚举全部有效局域网 IPv4（排除回环与 169.254 自动地址）"""
    ips = []
    seen = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip in seen:
                continue
            seen.add(ip)
            if ip.startswith("127.") or ip.startswith("169.254."):
                continue
            ips.append(ip)
    except Exception:
        pass
    if not ips:
        # 兜底：用 UDP 探测出口 IP
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            s.close()
            if ip and not ip.startswith(("127.", "169.254.")):
                ips.append(ip)
        except Exception:
            pass
    return ips or ["127.0.0.1"]


def get_ip_label(ip):
    """根据网段推断网卡用途，便于用户辨认扫哪个码"""
    if ip.startswith("192.168.137."):
        return "热点网（手机连电脑热点扫这个）"
    if ip.startswith("192.168."):
        return "局域网（手机连同一个路由器扫这个）"
    if ip.startswith("10.") or ip.startswith("172."):
        return "内网"
    return "本机"


# ── 电脑端主页（二维码 + 发送文件 + 打开目录 + 双向文件列表）─────────
PC_PAGE = r"""
<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>电脑与手机文件互传</title>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body {
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", sans-serif;
    background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
    min-height: 100vh;
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 20px;
  }
  .card {
    background: #fff;
    border-radius: 20px;
    box-shadow: 0 20px 60px rgba(0,0,0,0.3);
    padding: 40px;
    max-width: 520px;
    width: 100%;
    text-align: center;
  }
  .title {
    font-size: 24px;
    font-weight: 700;
    color: #2d3748;
    margin-bottom: 8px;
  }
  .subtitle {
    font-size: 14px;
    color: #718096;
    margin-bottom: 32px;
  }
  .qr-wrap {
    background: #f7fafc;
    border: 2px dashed #cbd5e0;
    border-radius: 16px;
    padding: 24px;
    margin-bottom: 24px;
    display: inline-block;
    width: 100%;
  }
  .qr-wrap img {
    width: 220px;
    height: 220px;
    border-radius: 8px;
  }
  .url-badge {
    background: #edf2f7;
    border-radius: 8px;
    padding: 10px 16px;
    font-size: 13px;
    color: #4a5568;
    word-break: break-all;
    margin-bottom: 24px;
  }
  .url-badge a { color: #667eea; text-decoration: none; font-weight: 600; }
  .btn {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    padding: 14px 28px;
    border: none;
    border-radius: 12px;
    font-size: 15px;
    font-weight: 600;
    cursor: pointer;
    transition: all 0.2s;
  }
  .btn-primary {
    background: linear-gradient(135deg, #667eea, #764ba2);
    color: #fff;
    width: 100%;
    justify-content: center;
    margin-bottom: 12px;
  }
  .btn-primary:hover { opacity: 0.9; transform: translateY(-1px); }
  .btn-secondary {
    background: #edf2f7;
    color: #4a5568;
    width: 100%;
    justify-content: center;
    margin-bottom: 12px;
  }
  .btn-secondary:hover { background: #e2e8f0; }
  .btn-send {
    background: #48bb78;
    color: #fff;
    width: 100%;
    justify-content: center;
    margin-bottom: 12px;
  }
  .btn-send:hover { opacity: 0.9; }
  .files-section { margin-top: 28px; text-align: left; }
  .files-title {
    font-size: 15px;
    font-weight: 600;
    color: #4a5568;
    margin-bottom: 12px;
    display: flex;
    align-items: center;
    gap: 6px;
  }
  .file-list { max-height: 240px; overflow-y: auto; }
  .file-item {
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 10px 12px;
    border-radius: 8px;
    background: #f7fafc;
    margin-bottom: 6px;
    font-size: 13px;
    color: #2d3748;
  }
  .file-item .icon { font-size: 18px; }
  .file-item .name { flex: 1; word-break: break-all; }
  .file-item .size { color: #a0aec0; white-space: nowrap; }
  .file-item .time { color: #a0aec0; font-size: 11px; white-space: nowrap; }
  .empty-hint { text-align: center; color: #a0aec0; font-size: 13px; padding: 20px; }
  .pulse {
    display: inline-block;
    width: 8px; height: 8px;
    background: #48bb78;
    border-radius: 50%;
    animation: pulse 1.5s infinite;
    margin-right: 4px;
  }
  @keyframes pulse {
    0%, 100% { opacity: 1; }
    50% { opacity: 0.3; }
  }
  .refresh-hint { font-size: 12px; color: #a0aec0; margin-top: 8px; }
  .status { font-size: 12px; color: #4a5568; margin-bottom: 12px; min-height: 16px; }
  .net-block {
    border: 1px solid #e2e8f0;
    border-radius: 14px;
    padding: 16px;
    margin-bottom: 16px;
  }
  .net-label {
    font-size: 14px;
    font-weight: 700;
    color: #2b6cb0;
    margin-bottom: 10px;
  }
  .net-block .qr-wrap { margin-bottom: 12px; padding: 16px; }
  .net-block .qr-wrap img { width: 160px; height: 160px; }
  .net-block .url-badge { margin-bottom: 0; }
</style>
</head>
<body>
<div class="card">
  <div class="title">📂 电脑 ⇄ 手机 文件互传</div>
  <div class="subtitle"><span class="pulse"></span>服务运行中 · 检测到 {{ ips|length }} 个网络，手机连哪个网就扫对应的码</div>

  {% for item in ip_items %}
  <div class="net-block">
    <div class="net-label">{{ item.label }}</div>
    <div class="qr-wrap">
      <img src="/qrcode?ip={{ item.ip }}" alt="二维码">
    </div>
    <div class="url-badge">
      <a href="{{ item.url }}" target="_blank">{{ item.url }}</a>
    </div>
  </div>
  {% endfor %}

  <button class="btn btn-send" onclick="document.getElementById('pc-file-input').click()">
    ➕ 选择文件发送给手机
  </button>
  <input type="file" id="pc-file-input" multiple hidden>
  <div class="status" id="pc-status"></div>

  <button class="btn btn-primary" onclick="openDir()">
    📂 打开接收目录（手机发来的）</button>
  <button class="btn btn-secondary" onclick="openShareDir()">
    📁 打开发送目录（发给手机的）</button>
  <button class="btn btn-secondary" onclick="refreshFiles()">
    🔄 刷新文件列表</button>

  <div class="files-section">
    <div class="files-title">📥 已接收文件（手机 → 电脑）</div>
    <div class="file-list" id="received-list">
      <div class="empty-hint">暂无文件，等待手机上传…</div>
    </div>
  </div>

  <div class="files-section">
    <div class="files-title">📤 待发送文件（电脑 → 手机）</div>
    <div class="file-list" id="share-list">
      <div class="empty-hint">暂无文件，点击上方按钮添加…</div>
    </div>
    <div class="refresh-hint">每 3 秒自动刷新</div>
  </div>
</div>

<script>
const pcStatus = document.getElementById('pc-status');
document.getElementById('pc-file-input').addEventListener('change', e => {
  sendFilesToPhone(Array.from(e.target.files));
  e.target.value = '';
});

async function sendFilesToPhone(files) {
  if (!files.length) return;
  let ok = 0, fail = [];
  for (const file of files) {
    const fd = new FormData();
    fd.append('file', file);
    try {
      const res = await fetch('/pc_upload', { method: 'POST', body: fd });
      const data = await res.json();
      if (data.ok) ok++; else fail.push(file.name + ': ' + data.msg);
    } catch (err) {
      fail.push(file.name + ': 网络错误');
    }
  }
  pcStatus.textContent = fail.length === 0
    ? '✅ 已放入发送目录 ' + ok + ' 个文件，手机扫码即可下载'
    : '⚠️ 成功 ' + ok + ' 个，失败：' + fail.join('; ');
  refreshFiles();
}

function openDir() {
  fetch('/open_dir').then(r => r.json()).then(d => {
    if (!d.ok) alert('打开接收目录失败：' + d.msg);
  });
}
function openShareDir() {
  fetch('/open_share_dir').then(r => r.json()).then(d => {
    if (!d.ok) alert('打开发送目录失败：' + d.msg);
  });
}

function formatSize(bytes) {
  if (bytes < 1024) return bytes + ' B';
  if (bytes < 1024*1024) return (bytes/1024).toFixed(1) + ' KB';
  if (bytes < 1024*1024*1024) return (bytes/1024/1024).toFixed(1) + ' MB';
  return (bytes/1024/1024/1024).toFixed(2) + ' GB';
}

function fileIcon(name) {
  const ext = name.split('.').pop().toLowerCase();
  const map = {
    jpg:'🖼️', jpeg:'🖼️', png:'🖼️', gif:'🖼️', webp:'🖼️', svg:'🖼️',
    mp4:'🎬', mov:'🎬', avi:'🎬', mkv:'🎬',
    mp3:'🎵', wav:'🎵', flac:'🎵', aac:'🎵',
    pdf:'📄', doc:'📝', docx:'📝', xls:'📊', xlsx:'📊', ppt:'📑', pptx:'📑',
    zip:'🗜️', rar:'🗜️', '7z':'🗜️', tar:'🗜️', gz:'🗜️',
    txt:'📃', md:'📃', json:'📃', xml:'📃', csv:'📃',
  };
  return map[ext] || '📁';
}

function renderList(url, elId, emptyText) {
  fetch(url).then(r => r.json()).then(data => {
    const el = document.getElementById(elId);
    if (!data.files || data.files.length === 0) {
      el.innerHTML = '<div class="empty-hint">' + emptyText + '</div>';
      return;
    }
    el.innerHTML = data.files.map(f => `
      <div class="file-item">
        <span class="icon">${fileIcon(f.name)}</span>
        <span class="name">${f.name}</span>
        <span class="size">${formatSize(f.size)}</span>
        <span class="time">${f.time}</span>
      </div>
    `).join('');
  }).catch(() => {});
}

function refreshFiles() {
  renderList('/list_files', 'received-list', '暂无文件，等待手机上传…');
  renderList('/list_share_files', 'share-list', '暂无文件，点击上方按钮添加…');
}

refreshFiles();
setInterval(refreshFiles, 3000);
</script>
</body>
</html>
"""


# ── 手机端页面（上传到电脑 + 从电脑下载）─────────────────────────
MOBILE_PAGE = r"""
<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>手机与电脑文件互传</title>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body {
    font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", sans-serif;
    background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
    min-height: 100vh;
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 16px;
  }
  .card {
    background: #fff;
    border-radius: 20px;
    padding: 32px 24px;
    width: 100%;
    max-width: 420px;
    box-shadow: 0 20px 60px rgba(0,0,0,0.3);
  }
  .title { font-size: 22px; font-weight: 700; color: #2d3748; text-align: center; margin-bottom: 6px; }
  .subtitle { font-size: 13px; color: #718096; text-align: center; margin-bottom: 28px; }

  .drop-zone {
    border: 2px dashed #cbd5e0;
    border-radius: 16px;
    padding: 40px 20px;
    text-align: center;
    cursor: pointer;
    transition: all 0.2s;
    margin-bottom: 20px;
    background: #f7fafc;
  }
  .drop-zone.dragover { border-color: #667eea; background: #ebf4ff; }
  .drop-icon { font-size: 48px; margin-bottom: 12px; }
  .drop-text { font-size: 15px; color: #4a5568; font-weight: 600; margin-bottom: 4px; }
  .drop-hint { font-size: 12px; color: #a0aec0; }
  #file-input { display: none; }

  .selected-files { margin-bottom: 16px; }
  .sel-item {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 8px 12px;
    background: #edf2f7;
    border-radius: 8px;
    margin-bottom: 6px;
    font-size: 13px;
  }
  .sel-item .sname { flex: 1; word-break: break-all; color: #2d3748; }
  .sel-item .ssize { color: #a0aec0; white-space: nowrap; }

  .btn-upload {
    width: 100%;
    padding: 16px;
    background: linear-gradient(135deg, #667eea, #764ba2);
    color: #fff;
    border: none;
    border-radius: 12px;
    font-size: 16px;
    font-weight: 700;
    cursor: pointer;
    transition: all 0.2s;
    margin-bottom: 12px;
  }
  .btn-upload:disabled { opacity: 0.5; cursor: not-allowed; }
  .btn-upload:not(:disabled):hover { opacity: 0.9; }

  .progress-wrap { display: none; margin-bottom: 12px; }
  .progress-bar-bg {
    background: #edf2f7;
    border-radius: 99px;
    height: 10px;
    overflow: hidden;
    margin-bottom: 6px;
  }
  .progress-bar {
    height: 100%;
    background: linear-gradient(90deg, #667eea, #764ba2);
    border-radius: 99px;
    transition: width 0.3s;
    width: 0%;
  }
  .progress-text { font-size: 13px; color: #4a5568; text-align: center; }

  .result-msg {
    text-align: center;
    font-size: 14px;
    padding: 10px;
    border-radius: 8px;
    display: none;
  }
  .result-msg.success { background: #f0fff4; color: #276749; }
  .result-msg.error { background: #fff5f5; color: #c53030; }

  .files-section { margin-top: 28px; text-align: left; }
  .files-title {
    font-size: 15px;
    font-weight: 600;
    color: #4a5568;
    margin-bottom: 12px;
    display: flex;
    align-items: center;
    gap: 6px;
  }
  .file-list { max-height: 320px; overflow-y: auto; }
  .file-item {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 10px 12px;
    border-radius: 8px;
    background: #f7fafc;
    margin-bottom: 6px;
    font-size: 13px;
    color: #2d3748;
    text-decoration: none;
  }
  .file-item .icon { font-size: 18px; }
  .file-item .name { flex: 1; word-break: break-all; }
  .file-item .size { color: #a0aec0; white-space: nowrap; font-size: 11px; }
  .file-item .time { color: #a0aec0; font-size: 11px; white-space: nowrap; }
  .empty-hint { text-align: center; color: #a0aec0; font-size: 13px; padding: 20px; }
  .refresh-hint { font-size: 12px; color: #a0aec0; margin-top: 8px; }
</style>
</head>
<body>
<div class="card">
  <div class="title">📱 手机 ⇄ 电脑 文件互传</div>
  <div class="subtitle">上方上传文件到电脑 · 下方点按下载电脑发来的文件</div>

  <div class="drop-zone" id="drop-zone" onclick="document.getElementById('file-input').click()">
    <div class="drop-icon">📂</div>
    <div class="drop-text">点击选择文件，上传到电脑</div>
    <div class="drop-hint">或将文件拖到此处<br>支持任意格式 · 单文件最大 2 GB</div>
  </div>
  <input type="file" id="file-input" multiple hidden>

  <div class="selected-files" id="selected-files"></div>

  <div class="progress-wrap" id="progress-wrap">
    <div class="progress-bar-bg"><div class="progress-bar" id="progress-bar"></div></div>
    <div class="progress-text" id="progress-text">准备上传…</div>
  </div>

  <button class="btn-upload" id="btn-upload" onclick="startUpload()" disabled>
    🚀 开始上传</button>

  <div class="result-msg" id="result-msg"></div>

  <div class="files-section">
    <div class="files-title">📥 从电脑下载文件</div>
    <div class="file-list" id="share-list">
      <div class="empty-hint">暂无文件，等待电脑发送…</div>
    </div>
    <div class="refresh-hint">每 5 秒自动刷新 · 点按文件名下载</div>
  </div>
</div>

<script>
let selectedFiles = [];

const fileInput = document.getElementById('file-input');
const dropZone = document.getElementById('drop-zone');
const selDiv = document.getElementById('selected-files');
const btnUpload = document.getElementById('btn-upload');
const progressWrap = document.getElementById('progress-wrap');
const progressBar = document.getElementById('progress-bar');
const progressText = document.getElementById('progress-text');
const resultMsg = document.getElementById('result-msg');

fileInput.addEventListener('change', () => setFiles(Array.from(fileInput.files)));

dropZone.addEventListener('dragover', e => { e.preventDefault(); dropZone.classList.add('dragover'); });
dropZone.addEventListener('dragleave', () => dropZone.classList.remove('dragover'));
dropZone.addEventListener('drop', e => {
  e.preventDefault();
  dropZone.classList.remove('dragover');
  setFiles(Array.from(e.dataTransfer.files));
});

function formatSize(b) {
  if (b < 1024) return b + ' B';
  if (b < 1048576) return (b/1024).toFixed(1) + ' KB';
  if (b < 1073741824) return (b/1048576).toFixed(1) + ' MB';
  return (b/1073741824).toFixed(2) + ' GB';
}

function fileIcon(name) {
  const ext = name.split('.').pop().toLowerCase();
  const map = {
    jpg:'🖼️', jpeg:'🖼️', png:'🖼️', gif:'🖼️', webp:'🖼️',
    mp4:'🎬', mov:'🎬', avi:'🎬', mkv:'🎬',
    mp3:'🎵', wav:'🎵', flac:'🎵',
    pdf:'📄', doc:'📝', docx:'📝', xls:'📊', xlsx:'📊', ppt:'📑', pptx:'📑',
    zip:'🗜️', rar:'🗜️', '7z':'🗜️',
    txt:'📃', md:'📃', json:'📃', csv:'📃',
  };
  return map[ext] || '📁';
}

function setFiles(files) {
  selectedFiles = files;
  if (!files.length) { selDiv.innerHTML = ''; btnUpload.disabled = true; return; }
  selDiv.innerHTML = files.map(f => `
    <div class="sel-item">
      <span class="sname">${f.name}</span>
      <span class="ssize">${formatSize(f.size)}</span>
    </div>
  `).join('');
  btnUpload.disabled = false;
  resultMsg.style.display = 'none';
}

async function startUpload() {
  if (!selectedFiles.length) return;
  btnUpload.disabled = true;
  progressWrap.style.display = 'block';
  resultMsg.style.display = 'none';

  const total = selectedFiles.length;
  let done = 0;
  let errors = [];

  for (const file of selectedFiles) {
    progressText.textContent = `正在上传 ${file.name} (${done+1}/${total})…`;
    const fd = new FormData();
    fd.append('file', file);
    try {
      const res = await fetch('/upload', { method: 'POST', body: fd });
      const data = await res.json();
      if (!data.ok) errors.push(file.name + ': ' + data.msg);
    } catch(e) {
      errors.push(file.name + ': 网络错误');
    }
    done++;
    progressBar.style.width = (done / total * 100) + '%';
  }

  progressText.textContent = '完成！';
  btnUpload.disabled = false;
  resultMsg.style.display = 'block';
  if (errors.length === 0) {
    resultMsg.className = 'result-msg success';
    resultMsg.textContent = `✅ 全部 ${total} 个文件上传成功！`;
  } else {
    resultMsg.className = 'result-msg error';
    resultMsg.textContent = '⚠️ 部分失败：' + errors.join('; ');
  }
}

function loadShareFiles() {
  fetch('/list_share_files').then(r => r.json()).then(data => {
    const el = document.getElementById('share-list');
    if (!data.files || data.files.length === 0) {
      el.innerHTML = '<div class="empty-hint">暂无文件，等待电脑发送…</div>';
      return;
    }
    el.innerHTML = data.files.map(f => `
      <a class="file-item" href="/download/${encodeURIComponent(f.name)}" download>
        <span class="icon">${fileIcon(f.name)}</span>
        <span class="name">${f.name}</span>
        <span class="size">${formatSize(f.size)}<br>${f.time}</span>
      </a>
    `).join('');
  }).catch(() => {});
}

loadShareFiles();
setInterval(loadShareFiles, 5000);
</script>
</body>
</html>
"""


# ── 工具函数 ─────────────────────────────────────────────

def list_files(directory):
    """列出目录中的文件（按修改时间倒序）"""
    files = []
    for p in sorted(directory.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True):
        if p.is_file():
            stat = p.stat()
            mtime = datetime.fromtimestamp(stat.st_mtime).strftime("%m-%d %H:%M")
            files.append({"name": p.name, "size": stat.st_size, "time": mtime})
    return files


def save_uploaded_file(f, target_dir):
    """保存上传文件，同名自动加时间戳；返回 (文件名, 错误信息)"""
    safe_name = Path(f.filename).name  # 防止路径穿越
    if not safe_name:
        return None, "文件名为空"
    save_path = target_dir / safe_name
    if save_path.exists():
        stem = Path(safe_name).stem
        suffix = Path(safe_name).suffix
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        safe_name = f"{stem}_{ts}{suffix}"
        save_path = target_dir / safe_name
    f.save(str(save_path))
    return safe_name, None


def open_folder(path):
    """在系统文件管理器中打开目录"""
    try:
        if sys.platform == "win32":
            os.startfile(str(path))
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(path)])
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "msg": str(e)})


# ── 路由 ─────────────────────────────────────────────

@app.route("/")
def index():
    ips = get_local_ips()
    ip_items = [
        {"ip": ip, "url": f"http://{ip}:{PORT}/upload_page", "label": get_ip_label(ip)}
        for ip in ips
    ]
    return render_template_string(PC_PAGE, ips=ips, ip_items=ip_items)


@app.route("/upload_page")
def upload_page():
    return render_template_string(MOBILE_PAGE)


@app.route("/upload", methods=["POST"])
def upload():
    """手机 -> 电脑"""
    if "file" not in request.files:
        return jsonify({"ok": False, "msg": "没有文件字段"})
    f = request.files["file"]
    name, err = save_uploaded_file(f, SAVE_DIR)
    if err:
        return jsonify({"ok": False, "msg": err})
    return jsonify({"ok": True, "name": name})


@app.route("/pc_upload", methods=["POST"])
def pc_upload():
    """电脑 -> 手机（把文件放入发送目录）"""
    if "file" not in request.files:
        return jsonify({"ok": False, "msg": "没有文件字段"})
    f = request.files["file"]
    name, err = save_uploaded_file(f, SHARE_DIR)
    if err:
        return jsonify({"ok": False, "msg": err})
    return jsonify({"ok": True, "name": name})


@app.route("/download/<path:name>")
def download(name):
    """手机从发送目录下载文件"""
    safe_name = Path(name).name
    if not safe_name or not (SHARE_DIR / safe_name).is_file():
        return "File not found", 404
    return send_from_directory(SHARE_DIR, safe_name, as_attachment=True)


@app.route("/qrcode")
def qrcode_img():
    import qrcode
    import io
    # 仅允许生成本机已识别网卡的二维码，防止被构造任意地址
    ip = request.args.get("ip", "")
    if ip not in get_local_ips():
        ip = get_local_ips()[0]
    url = f"http://{ip}:{PORT}/upload_page"
    qr = qrcode.QRCode(box_size=8, border=2)
    qr.add_data(url)
    qr.make(fit=True)
    img = qr.make_image(fill_color="#2d3748", back_color="white")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    from flask import Response
    return Response(buf.read(), mimetype="image/png")


@app.route("/list_files")
def list_received_files():
    return jsonify({"files": list_files(SAVE_DIR)})


@app.route("/list_share_files")
def list_share_files():
    return jsonify({"files": list_files(SHARE_DIR)})


@app.route("/open_dir")
def open_dir():
    return open_folder(SAVE_DIR)


@app.route("/open_share_dir")
def open_share_dir():
    return open_folder(SHARE_DIR)


# ── 入口 ─────────────────────────────────────────────

if __name__ == "__main__":
    ips = get_local_ips()
    print("=" * 60)
    print("  ✅ 服务已启动！")
    print(f"  📺 电脑打开：http://localhost:{PORT}")
    for ip in ips:
        print(f"  📱 [{get_ip_label(ip)}] http://{ip}:{PORT}/upload_page")
    print(f"  📥 手机→电脑接收目录：{SAVE_DIR}")
    print(f"  📤 电脑→手机共享目录：{SHARE_DIR}")
    print("=" * 60)
    # 延迟自动打开浏览器
    threading.Timer(1.5, lambda: webbrowser.open(f"http://localhost:{PORT}")).start()
    app.run(host="0.0.0.0", port=PORT, debug=False)
