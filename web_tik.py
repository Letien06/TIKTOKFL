#!/usr/bin/env python3
"""Web UI điều khiển tik.py trên VPS (không cần cài thêm thư viện ngoài).

Chạy:
    python3 web_tik.py --port 8080
Mở trình duyệt:
    http://<IP_VPS>:8080
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import signal
import subprocess
import sys
import threading
import time
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

WEB_PASS = os.getenv("WEB_PASS", "Tien3006@")
SESSION_SECRET = secrets.token_hex(16)
VALID_TOKENS: set[str] = set()

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
LIST_FILE = os.path.join(BASE_DIR, "tt.txt")
STATE_FILE = os.path.join(BASE_DIR, "tik_state.json")
REMOVED_FILE = os.path.join(BASE_DIR, "tik_removed.json")
GOAL_FILE = os.path.join(BASE_DIR, "tik_goals.json")
LOG_FILE = os.path.join(BASE_DIR, "tik.log")
TIK_SCRIPT = os.path.join(BASE_DIR, "tik.py")

PROC_LOCK = threading.Lock()
PROC: subprocess.Popen | None = None
PROC_WEB = "all"


def _is_running() -> bool:
    return PROC is not None and PROC.poll() is None


def _read_targets() -> list[str]:
    if not os.path.exists(LIST_FILE):
        return []
    out: list[str] = []
    try:
        with open(LIST_FILE, encoding="utf-8-sig") as f:
            for line in f:
                s = line.strip()
                if s and not s.startswith("#"):
                    out.append(s)
    except OSError:
        pass
    return out


def _write_targets(items: list[str]) -> None:
    with open(LIST_FILE, "w", encoding="utf-8") as f:
        for item in items:
            f.write(item + "\n")


def _read_state() -> dict:
    if not os.path.exists(STATE_FILE):
        return {}
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _read_removed() -> dict:
    if not os.path.exists(REMOVED_FILE):
        return {}
    try:
        with open(REMOVED_FILE, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _write_removed(data: dict) -> None:
    try:
        with open(REMOVED_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except OSError:
        pass


def _archive_removed(clean_ids: list[str]) -> None:
    """Lưu lại thống kê cuối cùng của ID bị gỡ vào tik_removed.json và xóa khỏi tik_state.json."""
    if not clean_ids:
        return
    state = _read_state()
    if not state:
        return
    removed = _read_removed()
    targets_set = {c.split(":", 1)[-1].lstrip("@").strip().lower() for c in clean_ids if c}
    new_state = {}
    for k, row in state.items():
        if not isinstance(row, dict):
            continue
        r_raw = str(row.get("raw") or "").lstrip("@").strip().lower()
        r_user = str(row.get("username") or "").lstrip("@").strip().lower()
        r_vid = str(row.get("aweme_id") or "").strip().lower()
        if any(tc == r_raw or tc == r_user or (r_vid and r_vid in tc) for tc in targets_set):
            removed[k] = row
        else:
            new_state[k] = row
    _write_removed(removed)
    try:
        with open(STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(new_state, f, ensure_ascii=False, indent=2)
    except OSError:
        pass


def _kill_stray_tik_processes() -> None:
    """Đảm bảo không còn tiến trình tik.py mồ côi nào chạy ngầm ngoài tầm kiểm soát."""
    if os.name == "nt" or not os.path.isdir("/proc"):
        return
    my_pid = os.getpid()
    pids: list[int] = []
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        pid = int(name)
        if pid == my_pid:
            continue
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                cmd = f.read().replace(b"\x00", b" ").decode("utf-8", errors="ignore")
        except Exception:
            continue
        if "tik.py" in cmd and "web_tik.py" not in cmd:
            pids.append(pid)
    for pid in pids:
        try:
            os.kill(pid, signal.SIGINT)
        except Exception:
            pass
    if pids:
        time.sleep(1.0)
    for pid in pids:
        try:
            os.kill(pid, signal.SIGKILL)
        except Exception:
            pass


def _read_goals() -> dict[str, int]:
    if not os.path.exists(GOAL_FILE):
        return {}
    try:
        with open(GOAL_FILE, encoding="utf-8") as f:
            data = json.load(f)
        return {str(k): int(v) for k, v in data.items()} if isinstance(data, dict) else {}
    except Exception:
        return {}


def _write_goals(goals: dict[str, int]) -> None:
    try:
        with open(GOAL_FILE, "w", encoding="utf-8") as f:
            json.dump(goals, f, ensure_ascii=False, indent=2)
    except OSError:
        pass


def _goal_monitor_loop() -> None:
    """Tự động tắt đơn khi đạt đủ số lượng thực tăng mục tiêu."""
    while True:
        time.sleep(5)
        if not _is_running():
            continue
        goals = _read_goals()
        active_goals = {k: v for k, v in goals.items() if v > 0}
        if not active_goals:
            continue
        state = _read_state()
        targets = _read_targets()
        if not targets or not state:
            continue

        completed: list[str] = []
        for t in targets:
            g = active_goals.get(t, 0)
            if g <= 0:
                continue
            t_clean = t.split(":", 1)[-1].lstrip("@").strip().lower()
            max_real = 0
            for row in state.values():
                if not isinstance(row, dict):
                    continue
                r_raw = str(row.get("raw") or "").lstrip("@").strip().lower()
                r_user = str(row.get("username") or "").lstrip("@").strip().lower()
                r_vid = str(row.get("aweme_id") or "").strip().lower()
                if t_clean and (t_clean == r_raw or t_clean == r_user or (r_vid and r_vid in t_clean)):
                    max_real = max(max_real, int(row.get("real_total") or 0))
            if max_real >= g:
                completed.append(t)

        if completed:
            _archive_removed(completed)
            new_targets = [x for x in targets if x not in completed]
            _write_targets(new_targets)
            for c in completed:
                goals.pop(c, None)
            _write_goals(goals)
            web_cur = PROC_WEB
            _stop_tik()
            if new_targets:
                _start_tik(web_cur)


def _read_logs(max_lines: int = 50) -> list[str]:
    if not os.path.exists(LOG_FILE):
        return []
    try:
        with open(LOG_FILE, encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
        return lines[-max_lines:]
    except OSError:
        return []


def _ensure_tik_save_fields() -> None:
    """Đảm bảo SAVE_FIELDS trong tik.py có ready_at, phase, verify_at để web đếm ngược chuẩn."""
    if not os.path.exists(TIK_SCRIPT):
        return
    try:
        with open(TIK_SCRIPT, encoding="utf-8") as f:
            txt = f.read()
        m = re.search(r"(SAVE_FIELDS\s*=\s*\([^)]*\))", txt, re.S)
        if not m or '"ready_at"' in m.group(1):
            return
        block = m.group(1)
        new_block = block.replace('"note",', '"note",\n    "ready_at",\n    "phase",\n    "verify_at",', 1)
        if new_block == block:
            new_block = block.replace('"ok",', '"ok",\n    "ready_at",\n    "phase",\n    "verify_at",', 1)
        if new_block != block:
            txt = txt[: m.start(1)] + new_block + txt[m.end(1) :]
            with open(TIK_SCRIPT, "w", encoding="utf-8") as f:
                f.write(txt)
    except Exception:
        pass


def _start_tik(web: str = "all") -> tuple[bool, str]:
    global PROC, PROC_WEB
    with PROC_LOCK:
        if _is_running():
            return False, "Tool đang chạy rồi"
        _kill_stray_tik_processes()
        if not os.path.exists(TIK_SCRIPT):
            return False, f"Không tìm thấy {TIK_SCRIPT}"
        _ensure_tik_save_fields()
        if not os.path.exists(LIST_FILE):
            _write_targets([])

        env = os.environ.copy()
        env["PYTHONUNBUFFERED"] = "1"
        cmd = [sys.executable, TIK_SCRIPT, "--plain", "-f", LIST_FILE, "--web", web]
        log_f = open(LOG_FILE, "a", encoding="utf-8", errors="replace")
        PROC = subprocess.Popen(
            cmd,
            cwd=BASE_DIR,
            stdout=log_f,
            stderr=subprocess.STDOUT,
            env=env,
            start_new_session=True,
        )
        PROC_WEB = web
        return True, f"Đã bật tik.py (PID {PROC.pid}, web={web})"


def _stop_tik() -> tuple[bool, str]:
    global PROC
    with PROC_LOCK:
        was_running = _is_running()
        if PROC is not None:
            try:
                if os.name != "nt":
                    os.killpg(PROC.pid, signal.SIGINT)
                else:
                    PROC.send_signal(signal.SIGINT)
                PROC.wait(timeout=5)
            except Exception:
                try:
                    if os.name != "nt":
                        os.killpg(PROC.pid, signal.SIGKILL)
                    else:
                        PROC.kill()
                except Exception:
                    pass
            PROC = None
        _kill_stray_tik_processes()
        return (True, "Đã dừng tik.py") if was_running else (False, "Tool đang dừng")


HTML_PAGE = r"""<!DOCTYPE html>
<html lang="vi">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>TikTok Boost Suite - Web</title>
<style>
  :root { --bg:#0b1120; --card:#111827; --border:#1f2937; --text:#e5e7eb; --muted:#9ca3af; --cyan:#22d3ee; --green:#4ade80; --yellow:#facc15; --red:#f87171; }
  * { box-sizing: border-box; font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif; }
  body { margin: 0; background: var(--bg); color: var(--text); padding: 16px; }
  .wrap { max-width: 1100px; margin: 0 auto; display: grid; gap: 14px; }
  .card { background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 14px 16px; }
  .top { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 10px; border-color: #0891b2; }
  .title { font-size: 18px; font-weight: 700; color: var(--cyan); }
  .badge { padding: 4px 10px; border-radius: 999px; font-size: 12px; font-weight: 600; }
  .on { background: rgba(74,222,128,.15); color: var(--green); border: 1px solid rgba(74,222,128,.4); }
  .off { background: rgba(248,113,113,.15); color: var(--red); border: 1px solid rgba(248,113,113,.4); }
  .row { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
  input, select, button { padding: 9px 12px; border-radius: 8px; border: 1px solid var(--border); background: #0f172a; color: var(--text); font-size: 14px; }
  input { flex: 1; min-width: 220px; }
  button { cursor: pointer; font-weight: 600; border: none; }
  .btn-cyan { background: #0891b2; color: #fff; }
  .btn-green { background: #16a34a; color: #fff; }
  .btn-red { background: #dc2626; color: #fff; }
  .btn-sm { padding: 4px 8px; font-size: 12px; background: #374151; color: #fff; }
  table { width: 100%; border-collapse: collapse; font-size: 13px; }
  th, td { padding: 8px 10px; border-bottom: 1px solid var(--border); text-align: left; }
  th { color: var(--muted); font-weight: 600; }
  .num { text-align: right; font-variant-numeric: tabular-nums; }
  .green { color: var(--green); font-weight: 700; }
  .yellow { color: var(--yellow); }
  .cyan { color: var(--cyan); }
  pre { margin: 0; background: #020617; padding: 10px; border-radius: 8px; max-height: 240px; overflow: auto; font-size: 12px; color: #cbd5e1; white-space: pre-wrap; }
</style>
</head>
<body>
<div class="wrap">
  <div class="card top">
    <div class="title">★ TIKTOK BOOST SUITE — VPS WEB</div>
    <div class="row">
      <span id="nextRunBadge" class="badge" style="background:#1e293b;color:var(--yellow);border:1px solid #334155">Chờ dữ liệu...</span>
      <span id="statusBadge" class="badge off">ĐANG DỪNG</span>
      <select id="webMode">
        <option value="all">Cả 3 web (TF + FM + LF)</option>
        <option value="tikfollowers">Chỉ TikFollowers</option>
        <option value="tikfames">Chỉ TikFames</option>
        <option value="leofame">Chỉ Leofame</option>
      </select>
      <button class="btn-green" onclick="startTool()">▶ Chạy</button>
      <button class="btn-red" onclick="stopTool()">■ Dừng</button>
      <button class="btn-sm" style="background:#334155;padding:9px 10px" onclick="clearCache()">🔄 Xóa cache</button>
    </div>
  </div>

  <div class="card">
    <div class="row">
      <select id="prefixMode">
        <option value="">Tự nhận diện</option>
        <option value="follow:">Follow</option>
        <option value="like:">Like video</option>
        <option value="view:">View video</option>
      </select>
      <input id="targetInput" placeholder="Nhập username (vd: tien2k6.0) hoặc link video TikTok..." onkeydown="if(event.key==='Enter')addTarget()">
      <input id="goalInput" type="number" min="0" placeholder="Thực tăng (0 = vĩnh viễn)" style="max-width:190px" onkeydown="if(event.key==='Enter')addTarget()">
      <button class="btn-cyan" onclick="addTarget()">+ Thêm mục tiêu</button>
    </div>
  </div>

  <div class="card">
    <div style="font-weight:600;margin-bottom:8px;color:var(--cyan)">◆ ID đang chạy</div>
    <div style="overflow-x:auto">
      <table>
        <thead>
          <tr>
            <th>Mục tiêu (ID)</th>
            <th class="num">Số FL (Gốc → Sau)</th>
            <th class="num">Thực tăng</th>
            <th class="num">API báo</th>
            <th>Trạng thái</th>
            <th></th>
          </tr>
        </thead>
        <tbody id="stateBody"></tbody>
      </table>
    </div>
  </div>

  <div class="card">
    <div style="font-weight:600;margin-bottom:8px;color:var(--muted)">◆ ID đã gỡ</div>
    <div style="overflow-x:auto">
      <table>
        <thead>
          <tr>
            <th>Mục tiêu (ID)</th>
            <th class="num">Số FL (Gốc → Sau)</th>
            <th class="num">Thực tăng</th>
            <th class="num">API báo</th>
          </tr>
        </thead>
        <tbody id="removedBody"></tbody>
      </table>
    </div>
  </div>

  <div class="card">
    <div style="font-weight:600;margin-bottom:8px">◆ Danh sách trong tt.txt</div>
    <div id="targetsList" class="row"></div>
  </div>

  <div class="card">
    <div style="font-weight:600;margin-bottom:8px">◆ Nhật ký hoạt động (tik.log)</div>
    <pre id="logBox">Đang tải...</pre>
  </div>
</div>

<script>
async function api(path, body) {
  const opt = body ? { method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify(body) } : {};
  const r = await fetch(path, opt);
  return r.json();
}
async function addTarget() {
  const inp = document.getElementById('targetInput');
  const gInp = document.getElementById('goalInput');
  const pfx = document.getElementById('prefixMode').value;
  const val = inp.value.trim();
  const goal = parseInt(gInp.value || '0', 10) || 0;
  if (!val) return;
  await api('/api/add', { target: pfx + val, goal });
  inp.value = '';
  gInp.value = '';
  refresh();
}
async function removeTarget(val) {
  await api('/api/remove', { target: val });
  refresh();
}
async function startTool() {
  const web = document.getElementById('webMode').value;
  const res = await api('/api/start', { web });
  if (!res.ok) alert(res.msg);
  refresh();
}
async function stopTool() {
  await api('/api/stop', {});
  refresh();
}
async function clearCache() {
  const res = await api('/api/clear_cache', {});
  alert(res.msg || 'Đã xóa cache');
  refresh();
}
function fmt(n) { return (n === null || n === undefined || n === '') ? '-' : Number(n).toLocaleString('vi-VN'); }
function fmtCd(remSec) {
  const rem = Math.max(0, Math.floor(remSec));
  const h = Math.floor(rem / 3600);
  const m = Math.floor((rem % 3600) / 60);
  const s = rem % 60;
  const pad = n => String(n).padStart(2, '0');
  return h > 0 ? `${pad(h)}:${pad(m)}:${pad(s)}` : `${pad(m)}:${pad(s)}`;
}
let LAST_DATA = null;
let LAST_FETCH_MS = 0;

function render() {
  const d = LAST_DATA;
  if (!d) return;
  try {
    const b = document.getElementById('statusBadge');
    b.textContent = d.running ? `ĐANG CHẠY (${d.web})` : 'ĐANG DỪNG';
    b.className = 'badge ' + (d.running ? 'on' : 'off');

    const nowSec = (d.server_time || (Date.now() / 1000)) + (Date.now() - LAST_FETCH_MS) / 1000;
    const tbody = document.getElementById('stateBody');
    const rbody = document.getElementById('removedBody');
    const activeRows = Object.values(d.state || {});
    const removedRows = Object.values(d.removed || {});
    const goals = d.goals || {};
    const activeTargets = (d.targets || []).map(t => t.split(':').pop().replace(/^@/, '').trim().toLowerCase());
    const provShort = p => ({tikfollowers:'TF', tikfames:'FM', leofame:'LF'}[p] || (p||'').slice(0,2).toUpperCase());

    const buildGroups = (rows) => {
      const groups = {};
      for (const r of rows) {
        const tid = r.target_id || (r.username ? '@' + r.username : (r.aweme_id || r.raw || 'other'));
        if (!groups[tid]) groups[tid] = [];
        groups[tid].push(r);
      }
      return groups;
    };

    const activeGroups = buildGroups(activeRows);
    let activeHtml = '';
    const overflowRemoved = {};
    let soonestWake = null;
    let soonestProv = '';
    let hasSending = false;

    for (const [tid, grp] of Object.entries(activeGroups)) {
      const rep = grp[0];
      const name = rep.username ? '@' + rep.username : (rep.aweme_id || rep.raw || tid);
      const cleanId = name.replace(/^@/, '').trim().toLowerCase();
      const isActive = activeTargets.some(a => a === cleanId || (rep.aweme_id && a.includes(rep.aweme_id)));
      if (!isActive) {
        overflowRemoved[tid] = grp;
        continue;
      }
      const baseFl = grp.find(x => x.base_fl !== null && x.base_fl !== undefined)?.base_fl;
      const curFl = grp.find(x => x.cur_fl !== null && x.cur_fl !== undefined)?.cur_fl;
      const maxReal = Math.max(...grp.map(x => Number(x.real_total || 0)));
      const totalOk = grp.reduce((s, x) => s + Number(x.ok || 0), 0);
      const apiParts = grp.map(x => `${provShort(x.provider)} +${fmt(x.api_total || 0)}`).join(' · ');
      const matchKey = Object.keys(goals).find(k => k.toLowerCase().includes(cleanId));
      const gVal = matchKey ? (goals[matchKey] || 0) : 0;
      const gLabel = gVal > 0 ? `+${fmt(gVal)}` : 'Vĩnh viễn';

      const stParts = [];
      for (const x of grp) {
        const ps = provShort(x.provider);
        const w = Number(x.ready_at || 0);
        if (x.phase === 'sending') {
          hasSending = true;
          stParts.push(`${ps} ▶Đang gửi`);
        } else if (x.phase === 'verify' && Number(x.verify_at || 0) > nowSec) {
          stParts.push(`${ps} ◎Đo ${fmtCd(Number(x.verify_at) - nowSec)}`);
        } else if (w > nowSec) {
          stParts.push(`${ps} ⏳${fmtCd(w - nowSec)}`);
          if (soonestWake === null || w < soonestWake) {
            soonestWake = w;
            soonestProv = ps;
          }
        } else if (x.note && x.note !== '-') {
          stParts.push(`${ps} ${x.note}`);
        } else if (d.running) {
          stParts.push(`${ps} ●Sẵn sàng`);
        }
      }
      const stTxt = stParts.length ? stParts.join(' · ') : (totalOk > 0 ? `Đã chạy ${totalOk} lần` : 'Đang chờ');
      const rawKey = matchKey || name;
      activeHtml += `<tr>
        <td class="cyan" style="font-weight:700">${name} <span style="color:#9ca3af;font-weight:400;font-size:12px">(${gLabel})</span></td>
        <td class="num">${fmt(baseFl)} → <b class="cyan">${fmt(curFl)}</b></td>
        <td class="num green">${maxReal > 0 ? '+'+fmt(maxReal) : '-'}</td>
        <td class="num yellow">${apiParts}</td>
        <td style="color:#cbd5e1;font-variant-numeric:tabular-nums">${stTxt}</td>
        <td class="num"><button class="btn-sm" style="background:#7f1d1d" onclick="removeTarget('${rawKey.replace(/'/g, "\\'")}')">Gỡ</button></td>
      </tr>`;
    }

    const nb = document.getElementById('nextRunBadge');
    if (!d.running) {
      nb.textContent = 'Đang dừng';
      nb.style.color = 'var(--muted)';
    } else if (hasSending) {
      nb.textContent = 'CHẠY TIẾP: Đang gửi ngay...';
      nb.style.color = 'var(--yellow)';
    } else if (soonestWake !== null) {
      const rem = soonestWake - nowSec;
      const clock = new Date(soonestWake * 1000).toLocaleTimeString('vi-VN', {hour12:false});
      nb.textContent = `CHẠY TIẾP: Còn ${fmtCd(rem)} (${clock} · ${soonestProv})`;
      nb.style.color = rem <= 60 ? 'var(--green)' : 'var(--cyan)';
    } else {
      nb.textContent = 'CHẠY TIẾP: Sẵn sàng';
      nb.style.color = 'var(--green)';
    }

    const removedGroups = Object.assign({}, buildGroups(removedRows), overflowRemoved);
    let removedHtml = '';
    for (const [tid, grp] of Object.entries(removedGroups)) {
      const rep = grp[0];
      const name = rep.username ? '@' + rep.username : (rep.aweme_id || rep.raw || tid);
      const cleanId = name.replace(/^@/, '').trim().toLowerCase();
      if (activeTargets.some(a => a === cleanId || (rep.aweme_id && a.includes(rep.aweme_id)))) {
        continue;
      }
      const baseFl = grp.find(x => x.base_fl !== null && x.base_fl !== undefined)?.base_fl;
      const curFl = grp.find(x => x.cur_fl !== null && x.cur_fl !== undefined)?.cur_fl;
      const maxReal = Math.max(...grp.map(x => Number(x.real_total || 0)));
      const apiParts = grp.map(x => `${provShort(x.provider)} +${fmt(x.api_total || 0)}`).join(' · ');
      removedHtml += `<tr style="opacity:.7">
        <td style="font-weight:600">${name}</td>
        <td class="num">${fmt(baseFl)} → ${fmt(curFl)}</td>
        <td class="num green">${maxReal > 0 ? '+'+fmt(maxReal) : '-'}</td>
        <td class="num yellow">${apiParts}</td>
      </tr>`;
    }
    tbody.innerHTML = activeHtml || '<tr><td colspan="6" style="color:#9ca3af">Không có ID đang chạy</td></tr>';
    rbody.innerHTML = removedHtml || '<tr><td colspan="4" style="color:#9ca3af">Chưa có</td></tr>';

    const tl = document.getElementById('targetsList');
    tl.innerHTML = (d.targets || []).length ? d.targets.map(t => {
      const g = goals[t] || 0;
      const gTxt = g > 0 ? `+${fmt(g)}` : 'Vĩnh viễn';
      return `
      <span class="badge" style="background:#1e293b;border:1px solid #334155">
        ${t} <span style="color:var(--cyan);margin:0 4px">(${gTxt})</span> <button class="btn-sm" onclick="removeTarget('${t.replace(/'/g, "\\'")}')">✕</button>
      </span>`;
    }).join('') : '<span style="color:#9ca3af">Trống</span>';

    const lb = document.getElementById('logBox');
    lb.textContent = (d.logs || []).join('\n') || 'Chưa có log.';
    lb.scrollTop = lb.scrollHeight;
  } catch (e) {}
}
async function refresh() {
  try {
    LAST_DATA = await api('/api/status');
    LAST_FETCH_MS = Date.now();
    render();
  } catch (e) {}
}
refresh();
setInterval(refresh, 3000);
setInterval(render, 1000);
</script>
</body>
</html>
"""


LOGIN_PAGE = r"""<!DOCTYPE html>
<html lang="vi">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Đăng nhập - TikTok Boost Suite</title>
<style>
  body { margin:0; background:#0b1120; color:#e5e7eb; font-family:system-ui,sans-serif; display:grid; place-items:center; min-height:100vh; }
  .box { background:#111827; border:1px solid #1f2937; border-radius:12px; padding:24px; width:320px; display:grid; gap:12px; }
  h2 { margin:0; color:#22d3ee; font-size:18px; text-align:center; }
  input, button { padding:10px 12px; border-radius:8px; border:1px solid #1f2937; background:#0f172a; color:#e5e7eb; font-size:14px; }
  button { background:#0891b2; color:#fff; font-weight:600; cursor:pointer; border:none; }
  .err { color:#f87171; font-size:13px; text-align:center; display:none; }
</style>
</head>
<body>
  <div class="box">
    <h2>★ TIKTOK BOOST SUITE</h2>
    <input id="pw" type="password" placeholder="Nhập mật khẩu..." onkeydown="if(event.key==='Enter')login()">
    <button onclick="login()">Đăng nhập</button>
    <div id="err" class="err">Sai mật khẩu!</div>
  </div>
<script>
async function login() {
  const pw = document.getElementById('pw').value;
  const r = await fetch('/api/login', { method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({password:pw}) });
  const d = await r.json();
  if (d.ok) location.reload();
  else document.getElementById('err').style.display = 'block';
}
</script>
</body>
</html>
"""


LOOKUP_PAGE = r"""<!DOCTYPE html>
<html lang="vi">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Tra cứu tiến độ - TikTok Boost</title>
<style>
  :root { --bg:#0b1120; --card:#111827; --border:#1f2937; --text:#e5e7eb; --muted:#9ca3af; --cyan:#22d3ee; --green:#4ade80; --yellow:#facc15; --red:#f87171; }
  * { box-sizing: border-box; font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif; }
  body { margin: 0; background: var(--bg); color: var(--text); padding: 20px; display: grid; place-items: center; min-height: 100vh; }
  .wrap { width: 100%; max-width: 560px; display: grid; gap: 14px; }
  .card { background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 18px; }
  h2 { margin: 0 0 12px; color: var(--cyan); font-size: 18px; text-align: center; }
  .row { display: flex; gap: 8px; }
  input, button { padding: 10px 12px; border-radius: 8px; border: 1px solid var(--border); background: #0f172a; color: var(--text); font-size: 14px; }
  input { flex: 1; }
  button { background: #0891b2; color: #fff; font-weight: 600; cursor: pointer; border: none; }
  .stat { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; margin-top: 12px; }
  .box { background: #0f172a; border: 1px solid var(--border); border-radius: 8px; padding: 10px 12px; }
  .lbl { font-size: 12px; color: var(--muted); }
  .val { font-size: 18px; font-weight: 700; margin-top: 2px; }
  .cyan { color: var(--cyan); }
  .green { color: var(--green); }
  .yellow { color: var(--yellow); }
  .badge { display: inline-block; padding: 3px 10px; border-radius: 999px; font-size: 12px; font-weight: 600; }
  .on { background: rgba(74,222,128,.15); color: var(--green); }
  .off { background: rgba(148,163,184,.15); color: #cbd5e1; }
</style>
</head>
<body>
<div class="wrap">
  <div class="card">
    <h2>★ TRA CỨU TIẾN ĐỘ TIKTOK</h2>
    <div class="row">
      <input id="q" placeholder="Nhập username TikTok (vd: tien2k6.0)..." onkeydown="if(event.key==='Enter')search()">
      <button onclick="search()">Tra cứu</button>
    </div>
    <div id="result" style="margin-top:14px;color:var(--muted);text-align:center;font-size:14px">Nhập username để kiểm tra trạng thái.</div>
  </div>
</div>
<script>
let CUR_Q = new URLSearchParams(location.search).get('u') || '';
if (CUR_Q) document.getElementById('q').value = CUR_Q;

function fmt(n) { return (n === null || n === undefined || n === '') ? '-' : Number(n).toLocaleString('vi-VN'); }
function fmtCd(remSec) {
  const rem = Math.max(0, Math.floor(remSec));
  const m = Math.floor(rem / 60), s = rem % 60;
  return `${String(m).padStart(2,'0')}:${String(s).padStart(2,'0')}`;
}
async function loadLookup() {
  if (!CUR_Q) return;
  try {
    const r = await fetch('/api/lookup?q=' + encodeURIComponent(CUR_Q));
    const d = await r.json();
    const box = document.getElementById('result');
    if (!d.found) {
      box.innerHTML = `<div style="color:var(--red)">Không tìm thấy dữ liệu cho <b>${CUR_Q}</b></div>`;
      return;
    }
    const nowSec = d.server_time || (Date.now() / 1000);
    let stTxt = d.status_label;
    if (d.active && d.running && d.ready_at > nowSec) {
      stTxt += ` • Chạy tiếp sau ⏳ ${fmtCd(d.ready_at - nowSec)}`;
    }
    box.innerHTML = `
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px">
        <b class="cyan" style="font-size:16px">${d.name}</b>
        <span class="badge ${d.active && d.running ? 'on' : 'off'}">${stTxt}</span>
      </div>
      <div class="stat">
        <div class="box"><div class="lbl">Số FL (Gốc → Hiện tại)</div><div class="val">${fmt(d.base_fl)} → <span class="cyan">${fmt(d.cur_fl)}</span></div></div>
        <div class="box"><div class="lbl">Thực tăng</div><div class="val green">${d.real_total > 0 ? '+'+fmt(d.real_total) : '0'}</div></div>
        <div class="box"><div class="lbl">Mục tiêu</div><div class="val yellow">${d.goal > 0 ? '+'+fmt(d.goal) : 'Vĩnh viễn'}</div></div>
        <div class="box"><div class="lbl">API đã gửi</div><div class="val">${fmt(d.api_total)}</div></div>
      </div>`;
  } catch (e) {}
}
function search() {
  CUR_Q = document.getElementById('q').value.trim().replace(/^@/, '');
  if (!CUR_Q) return;
  history.replaceState(null, '', '?u=' + encodeURIComponent(CUR_Q));
  loadLookup();
}
if (CUR_Q) loadLookup();
setInterval(loadLookup, 3000);
</script>
</body>
</html>
"""


def _lookup_target(query: str) -> dict:
    q = query.strip().lstrip("@").lower()
    if not q:
        return {"found": False}
    targets = _read_targets()
    active_list = [t.split(":", 1)[-1].lstrip("@").strip().lower() for t in targets]
    is_active = any(a == q or (len(q) >= 8 and q in a) for a in active_list)

    all_rows = list(_read_state().values()) + list(_read_removed().values())
    matched = []
    for row in all_rows:
        if not isinstance(row, dict):
            continue
        r_raw = str(row.get("raw") or "").lstrip("@").strip().lower()
        r_user = str(row.get("username") or "").lstrip("@").strip().lower()
        r_vid = str(row.get("aweme_id") or "").strip().lower()
        if q == r_raw or q == r_user or (r_vid and q == r_vid):
            matched.append(row)

    goals = _read_goals()
    goal_val = 0
    for gk, gv in goals.items():
        if gk.split(":", 1)[-1].lstrip("@").strip().lower() == q:
            goal_val = int(gv or 0)
            break

    if not matched and not is_active:
        return {"found": False}

    base_fl = next((r.get("base_fl") for r in matched if r.get("base_fl") is not None), None)
    cur_fl = next((r.get("cur_fl") for r in matched if r.get("cur_fl") is not None), None)
    real_total = max((int(r.get("real_total") or 0) for r in matched), default=0)
    api_total = sum(int(r.get("api_total") or 0) for r in matched)
    now_s = time.time()
    wakes = [float(r.get("ready_at") or 0) for r in matched if float(r.get("ready_at") or 0) > now_s]
    ready_at = min(wakes) if wakes else 0.0
    name = next(("@" + str(r["username"]) for r in matched if r.get("username")), "@" + q)
    running = _is_running()
    status_label = ("Đang chạy" if running else "Đang tạm dừng") if is_active else "Đã hoàn thành / Đã gỡ"
    return {
        "found": True,
        "name": name,
        "active": is_active,
        "running": running,
        "status_label": status_label,
        "base_fl": base_fl,
        "cur_fl": cur_fl,
        "real_total": real_total,
        "api_total": api_total,
        "goal": goal_val,
        "ready_at": ready_at,
        "server_time": now_s,
    }


class Handler(BaseHTTPRequestHandler):
    def _is_lookup_host(self) -> bool:
        host = (self.headers.get("Host") or "").split(":")[0].strip().lower()
        return host.startswith("tracuu.")

    def _is_authed(self) -> bool:
        raw = self.headers.get("Cookie") or ""
        c = SimpleCookie()
        try:
            c.load(raw)
        except Exception:
            return False
        m = c.get("tik_auth")
        return bool(m and m.value in VALID_TOKENS)
    def _send_json(self, obj: dict, code: int = 200) -> None:
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _read_json(self) -> dict:
        ln = int(self.headers.get("Content-Length") or 0)
        if ln <= 0:
            return {}
        try:
            return json.loads(self.rfile.read(ln).decode("utf-8"))
        except Exception:
            return {}

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        if self._is_lookup_host():
            if path == "/":
                body = LOOKUP_PAGE.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            elif path == "/api/lookup":
                q = (parse_qs(parsed.query).get("q") or [""])[0]
                self._send_json(_lookup_target(q))
            else:
                self._send_json({"error": "forbidden"}, 403)
            return
        if not self._is_authed():
            body = LOGIN_PAGE.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if path == "/":
            body = HTML_PAGE.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif path == "/api/status":
            self._send_json({
                "running": _is_running(),
                "web": PROC_WEB,
                "server_time": time.time(),
                "targets": _read_targets(),
                "goals": _read_goals(),
                "state": _read_state(),
                "removed": _read_removed(),
                "logs": _read_logs(50),
            })
        else:
            self._send_json({"error": "not found"}, 404)

    def do_POST(self):
        if self._is_lookup_host():
            self._send_json({"error": "forbidden"}, 403)
            return
        path = urlparse(self.path).path
        body = self._read_json()
        if path == "/api/login":
            pw = str(body.get("password") or "")
            if pw == WEB_PASS:
                tok = hashlib.sha256((SESSION_SECRET + secrets.token_hex(8)).encode()).hexdigest()
                VALID_TOKENS.add(tok)
                data = json.dumps({"ok": True}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Set-Cookie", f"tik_auth={tok}; Path=/; HttpOnly; SameSite=Lax")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            else:
                self._send_json({"ok": False}, 401)
            return
        if not self._is_authed():
            self._send_json({"error": "unauthorized"}, 401)
            return
        if path == "/api/add":
            t = str(body.get("target") or "").strip()
            goal = max(0, int(body.get("goal") or 0))
            if t:
                items = _read_targets()
                if t not in items:
                    items.append(t)
                    _write_targets(items)
                goals = _read_goals()
                goals[t] = goal
                _write_goals(goals)
                t_clean = t.split(":", 1)[-1].lstrip("@").strip().lower()
                rem = _read_removed()
                changed_rem = False
                for rk in list(rem.keys()):
                    row = rem[rk] if isinstance(rem[rk], dict) else {}
                    r_raw = str(row.get("raw") or "").lstrip("@").strip().lower()
                    r_user = str(row.get("username") or "").lstrip("@").strip().lower()
                    if t_clean and (t_clean == r_raw or t_clean == r_user):
                        rem.pop(rk, None)
                        changed_rem = True
                if changed_rem:
                    _write_removed(rem)
            self._send_json({"ok": True})
        elif path == "/api/remove":
            t = str(body.get("target") or "").strip()
            _archive_removed([t])
            t_clean = t.split(":", 1)[-1].lstrip("@").strip().lower()
            items = [
                x for x in _read_targets()
                if x != t and x.split(":", 1)[-1].lstrip("@").strip().lower() != t_clean
            ]
            _write_targets(items)
            goals = _read_goals()
            for k in list(goals.keys()):
                if k == t or k.split(":", 1)[-1].lstrip("@").strip().lower() == t_clean:
                    goals.pop(k, None)
            _write_goals(goals)
            if _is_running():
                web_cur = PROC_WEB
                _stop_tik()
                if items:
                    _start_tik(web_cur)
            self._send_json({"ok": True})
        elif path == "/api/start":
            web = str(body.get("web") or "all").strip()
            ok, msg = _start_tik(web)
            self._send_json({"ok": ok, "msg": msg})
        elif path == "/api/stop":
            ok, msg = _stop_tik()
            self._send_json({"ok": ok, "msg": msg})
        elif path == "/api/clear_cache":
            cache_path = os.path.join(BASE_DIR, "tik_token_cache.json")
            try:
                if os.path.exists(cache_path):
                    os.remove(cache_path)
            except OSError:
                pass
            if _is_running():
                web_cur = PROC_WEB
                _stop_tik()
                _start_tik(web_cur)
                self._send_json({"ok": True, "msg": "Đã xóa cache token và khởi động lại tool!"})
            else:
                self._send_json({"ok": True, "msg": "Đã xóa cache token!"})
        else:
            self._send_json({"error": "not found"}, 404)

    def log_message(self, fmt, *args):
        pass


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=int(os.getenv("PORT", "8080")))
    ap.add_argument("--host", default="0.0.0.0")
    opts = ap.parse_args()
    _kill_stray_tik_processes()
    threading.Thread(target=_goal_monitor_loop, daemon=True).start()
    srv = ThreadingHTTPServer((opts.host, opts.port), Handler)
    print(f"Web UI đang chạy tại http://{opts.host}:{opts.port}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        _stop_tik()


if __name__ == "__main__":
    main()
