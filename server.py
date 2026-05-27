#!/usr/bin/env python3
"""会议记录工具 - 本地服务器"""

import json
import sqlite3
import urllib.parse
from http.server import HTTPServer, BaseHTTPRequestHandler
from datetime import datetime

DB_PATH = "meetings.db"
VALID_ITEM_TYPES = ("decision", "todo", "discussion")


def init_db():
    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS meetings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            date TEXT NOT NULL,
            attendees TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            meeting_id INTEGER NOT NULL,
            type TEXT NOT NULL CHECK(type IN ('decision', 'todo', 'discussion')),
            content TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY (meeting_id) REFERENCES meetings(id) ON DELETE CASCADE
        )
    """)
    conn.commit()
    conn.close()


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def meetings_to_dict(rows):
    return [dict(r) for r in rows]


def meeting_to_dict(row):
    return dict(row)


def item_to_dict(row):
    return dict(row)


def export_markdown(meeting_id):
    conn = get_db()
    m = conn.execute("SELECT * FROM meetings WHERE id=?", (meeting_id,)).fetchone()
    if not m:
        conn.close()
        return None
    items = conn.execute(
        "SELECT * FROM items WHERE meeting_id=? ORDER BY id", (meeting_id,)
    ).fetchall()
    conn.close()

    md = f"# {m['title']}\n\n"
    md += f"**日期**: {m['date']}  \n"
    md += f"**参会人**: {m['attendees']}  \n"
    md += f"**创建时间**: {m['created_at']}\n\n"

    VALID_TYPES = set(VALID_ITEM_TYPES)
    type_labels = {"decision": "决定事项", "todo": "待办事项", "discussion": "讨论记录"}
    grouped = {"decision": [], "todo": [], "discussion": []}
    for item in items:
        if item["type"] in VALID_TYPES:
            grouped[item["type"]].append(item)

    for t, label in type_labels.items():
        if grouped[t]:
            md += f"## {label}\n\n"
            for item in grouped[t]:
                lines = item["content"].split("\n")
                quoted = "\n> ".join(lines)
                if t == "todo":
                    md += f"- [ ] {quoted}\n"
                else:
                    md += f"- {quoted}\n"
            md += "\n"

    return md


class Handler(BaseHTTPRequestHandler):
    def _send_json(self, code, data):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def _send_html(self, code, html):
        body = html.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_text(self, code, text, filename=None):
        body = text.encode("utf-8")
        self.send_response(code)
        if filename:
            self.send_header("Content-Type", "text/markdown; charset=utf-8")
            try:
                self.send_header(
                    "Content-Disposition",
                    f'attachment; filename="{filename}"',
                )
            except Exception:
                self.send_header(
                    "Content-Disposition",
                    f"attachment; filename*=UTF-8''{urllib.parse.quote(filename)}",
                )
        else:
            self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_body(self):
        length = int(self.headers.get("Content-Length", 0))
        if length == 0:
            return {}
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"

        if path == "/" or path == "/index.html":
            self._serve_index()
            return

        if path == "/api/meetings":
            conn = get_db()
            rows = conn.execute(
                "SELECT * FROM meetings ORDER BY date DESC, id DESC"
            ).fetchall()
            conn.close()
            self._send_json(200, meetings_to_dict(rows))
            return

        if path.startswith("/api/meetings/"):
            parts = path[len("/api/meetings/"):].split("/")
            try:
                meeting_id = int(parts[0])
            except ValueError:
                self._send_json(400, {"error": "invalid meeting id"})
                return

            if len(parts) == 1:
                conn = get_db()
                m = conn.execute(
                    "SELECT * FROM meetings WHERE id=?", (meeting_id,)
                ).fetchone()
                if not m:
                    conn.close()
                    self._send_json(404, {"error": "not found"})
                    return
                items = conn.execute(
                    "SELECT * FROM items WHERE meeting_id=? ORDER BY id",
                    (meeting_id,),
                ).fetchall()
                conn.close()
                data = meeting_to_dict(m)
                data["items"] = [item_to_dict(i) for i in items]
                self._send_json(200, data)
                return

            if len(parts) == 2 and parts[1] == "export":
                md = export_markdown(meeting_id)
                if md is None:
                    self._send_json(404, {"error": "not found"})
                    return
                conn = get_db()
                m = conn.execute(
                    "SELECT title FROM meetings WHERE id=?", (meeting_id,)
                ).fetchone()
                conn.close()
                title = m["title"] if m else "meeting"
                safe = "".join(c for c in title if c.isalnum() or c in " _-")
                filename = f"{safe}.md"
                self._send_text(200, md, filename=filename)
                return

        self._send_json(404, {"error": "not found"})

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path.rstrip("/")

        if path == "/api/meetings":
            body = self._read_body()
            title = body.get("title", "").strip()
            date = body.get("date", "").strip()
            attendees = body.get("attendees", "").strip()
            if not title or not date:
                self._send_json(400, {"error": "title and date required"})
                return
            now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            conn = get_db()
            cur = conn.execute(
                "INSERT INTO meetings (title, date, attendees, created_at) VALUES (?,?,?,?)",
                (title, date, attendees, now),
            )
            conn.commit()
            mid = cur.lastrowid
            m = conn.execute("SELECT * FROM meetings WHERE id=?", (mid,)).fetchone()
            conn.close()
            self._send_json(201, meeting_to_dict(m))
            return

        if path.startswith("/api/meetings/") and path.endswith("/items"):
            parts = path[len("/api/meetings/"):].split("/")
            try:
                meeting_id = int(parts[0])
            except ValueError:
                self._send_json(400, {"error": "invalid meeting id"})
                return
            body = self._read_body()
            itype = body.get("type", "").strip()
            content = body.get("content", "").strip()
            if itype not in VALID_ITEM_TYPES:
                self._send_json(400, {"error": "invalid type"})
                return
            if not content:
                self._send_json(400, {"error": "content required"})
                return
            now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            conn = get_db()
            cur = conn.execute(
                "INSERT INTO items (meeting_id, type, content, created_at) VALUES (?,?,?,?)",
                (meeting_id, itype, content, now),
            )
            conn.commit()
            iid = cur.lastrowid
            item = conn.execute("SELECT * FROM items WHERE id=?", (iid,)).fetchone()
            conn.close()
            self._send_json(201, item_to_dict(item))
            return

        self._send_json(404, {"error": "not found"})

    def do_DELETE(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path.rstrip("/")

        if path.startswith("/api/meetings/") and "/items/" in path:
            prefix = "/api/meetings/"
            rest = path[len(prefix):]
            parts = rest.split("/items/")
            try:
                meeting_id = int(parts[0])
                item_id = int(parts[1])
            except ValueError:
                self._send_json(400, {"error": "invalid id"})
                return
            conn = get_db()
            conn.execute(
                "DELETE FROM items WHERE id=? AND meeting_id=?", (item_id, meeting_id)
            )
            conn.commit()
            conn.close()
            self._send_json(200, {"ok": True})
            return

        if path.startswith("/api/meetings/"):
            parts = path[len("/api/meetings/"):].split("/")
            try:
                meeting_id = int(parts[0])
            except ValueError:
                self._send_json(400, {"error": "invalid meeting id"})
                return
            conn = get_db()
            conn.execute("DELETE FROM meetings WHERE id=?", (meeting_id,))
            conn.commit()
            conn.close()
            self._send_json(200, {"ok": True})
            return

        self._send_json(404, {"error": "not found"})

    def _serve_index(self):
        html = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>会议记录</title>
<style>
* { margin: 0; padding: 0; box-sizing: border-box; }
body {
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
    background: #f5f7fa;
    color: #333;
    min-height: 100vh;
}
.container { max-width: 960px; margin: 0 auto; padding: 24px; }
header {
    background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
    color: white;
    padding: 32px 0;
    margin-bottom: 24px;
    border-radius: 12px;
    text-align: center;
}
header h1 { font-size: 28px; margin-bottom: 8px; }
header p { opacity: 0.9; font-size: 14px; }

.card {
    background: white;
    border-radius: 10px;
    padding: 24px;
    box-shadow: 0 2px 8px rgba(0,0,0,0.06);
    margin-bottom: 20px;
}
.card h2 { font-size: 18px; margin-bottom: 16px; color: #444; }

.form-row { display: flex; gap: 12px; margin-bottom: 12px; flex-wrap: wrap; }
.form-row label { display: flex; flex-direction: column; flex: 1; min-width: 180px; font-size: 13px; color: #666; }
.form-row input {
    padding: 10px 12px;
    border: 1px solid #ddd;
    border-radius: 6px;
    font-size: 14px;
    margin-top: 4px;
}
.form-row input:focus { outline: none; border-color: #667eea; }

.btn {
    padding: 10px 20px;
    border: none;
    border-radius: 6px;
    font-size: 14px;
    cursor: pointer;
    transition: all 0.2s;
}
.btn-primary { background: #667eea; color: white; }
.btn-primary:hover { background: #5568d3; }
.btn-secondary { background: #e8eaf0; color: #555; }
.btn-secondary:hover { background: #d4d6dd; }
.btn-danger { background: #ff6b6b; color: white; }
.btn-danger:hover { background: #ee5a5a; }
.btn-sm { padding: 6px 12px; font-size: 12px; }

.tabs { display: flex; gap: 8px; margin-bottom: 20px; }
.tab {
    padding: 10px 20px;
    background: white;
    border: 1px solid #ddd;
    border-radius: 6px;
    cursor: pointer;
    font-size: 14px;
}
.tab.active { background: #667eea; color: white; border-color: #667eea; }

.tab-content { display: none; }
.tab-content.active { display: block; }

/* Meeting list */
.meeting-list { list-style: none; }
.meeting-item {
    display: flex;
    justify-content: space-between;
    align-items: center;
    padding: 14px 16px;
    border: 1px solid #eee;
    border-radius: 8px;
    margin-bottom: 8px;
    cursor: pointer;
    transition: all 0.2s;
}
.meeting-item:hover { border-color: #667eea; background: #f8f9ff; }
.meeting-info h3 { font-size: 16px; margin-bottom: 4px; }
.meeting-info p { font-size: 13px; color: #888; }
.meeting-actions { display: flex; gap: 8px; }
.empty { text-align: center; color: #999; padding: 40px; }

/* Active meeting */
.meeting-header {
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    margin-bottom: 20px;
    padding-bottom: 16px;
    border-bottom: 2px solid #f0f0f0;
}
.meeting-header h2 { font-size: 22px; margin-bottom: 6px; }
.meeting-header .meta { font-size: 13px; color: #888; }

.item-type-group { margin-bottom: 24px; }
.item-type-group h3 {
    font-size: 15px;
    color: #667eea;
    margin-bottom: 12px;
    display: flex;
    align-items: center;
    gap: 8px;
}
.item-type-group h3 .badge {
    background: #667eea;
    color: white;
    font-size: 11px;
    padding: 2px 8px;
    border-radius: 10px;
}

.item-add { display: flex; gap: 8px; margin-bottom: 12px; }
.item-add input {
    flex: 1;
    padding: 10px 12px;
    border: 1px solid #ddd;
    border-radius: 6px;
    font-size: 14px;
}
.item-add input:focus { outline: none; border-color: #667eea; }

.item-list { list-style: none; }
.item-entry {
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    padding: 10px 12px;
    background: #f9fafb;
    border-radius: 6px;
    margin-bottom: 6px;
    font-size: 14px;
}
.item-entry .text { flex: 1; word-break: break-word; }
.item-entry .time { font-size: 11px; color: #aaa; margin-left: 12px; white-space: nowrap; }
.item-entry .del {
    margin-left: 8px;
    background: none;
    border: none;
    color: #ccc;
    cursor: pointer;
    font-size: 16px;
}
.item-entry .del:hover { color: #ff6b6b; }
.item-entry.todo .text { text-decoration: none; }
.item-entry.todo .text::before { content: "☐ "; }

.decision { border-left: 3px solid #51cf66; }
.todo { border-left: 3px solid #ffd43b; }
.discussion { border-left: 3px solid #74c0fc; }

/* Modal */
.modal-overlay {
    display: none;
    position: fixed;
    inset: 0;
    background: rgba(0,0,0,0.5);
    z-index: 100;
    justify-content: center;
    align-items: center;
}
.modal-overlay.active { display: flex; }
.modal {
    background: white;
    border-radius: 12px;
    padding: 28px;
    max-width: 500px;
    width: 90%;
}
.modal h2 { font-size: 20px; margin-bottom: 16px; }
</style>
</head>
<body>
<div class="container">
    <header>
        <h1>📝 会议记录</h1>
        <p>快速记录会议要点 · 自动保存 · 一键导出</p>
    </header>

    <div class="tabs">
        <div class="tab active" data-tab="new">新建会议</div>
        <div class="tab" data-tab="history">历史会议</div>
    </div>

    <div id="tab-new" class="tab-content active">
        <div class="card">
            <h2>创建新会议</h2>
            <div class="form-row">
                <label>会议主题
                    <input type="text" id="new-title" placeholder="例如：产品周会">
                </label>
                <label>会议日期
                    <input type="date" id="new-date">
                </label>
            </div>
            <div class="form-row">
                <label>参会人
                    <input type="text" id="new-attendees" placeholder="例如：张三、李四、王五">
                </label>
            </div>
            <button class="btn btn-primary" onclick="createMeeting()">创建会议</button>
        </div>
    </div>

    <div id="tab-history" class="tab-content">
        <div class="card">
            <h2>历史会议</h2>
            <div id="meeting-list" class="empty">加载中...</div>
        </div>
    </div>

    <div id="active-meeting" style="display:none;">
        <div class="card">
            <div class="meeting-header">
                <div>
                    <h2 id="am-title"></h2>
                    <div class="meta">
                        <span id="am-date"></span> ·
                        <span id="am-attendees"></span>
                    </div>
                </div>
                <div style="display:flex;gap:8px;">
                    <button class="btn btn-secondary btn-sm" onclick="exportMeeting()">导出Markdown</button>
                    <button class="btn btn-secondary btn-sm" onclick="backToList()">返回列表</button>
                </div>
            </div>

            <div class="item-type-group">
                <h3>✅ 决定事项 <span class="badge" id="count-decision">0</span></h3>
                <div class="item-add">
                    <input type="text" id="input-decision" placeholder="输入决定事项，回车添加">
                    <button class="btn btn-primary" onclick="addItem('decision')">添加</button>
                </div>
                <div id="list-decision" class="item-list"></div>
            </div>

            <div class="item-type-group">
                <h3>📋 待办事项 <span class="badge" id="count-todo">0</span></h3>
                <div class="item-add">
                    <input type="text" id="input-todo" placeholder="输入待办事项，回车添加">
                    <button class="btn btn-primary" onclick="addItem('todo')">添加</button>
                </div>
                <div id="list-todo" class="item-list"></div>
            </div>

            <div class="item-type-group">
                <h3>💬 讨论记录 <span class="badge" id="count-discussion">0</span></h3>
                <div class="item-add">
                    <input type="text" id="input-discussion" placeholder="输入讨论内容，回车添加">
                    <button class="btn btn-primary" onclick="addItem('discussion')">添加</button>
                </div>
                <div id="list-discussion" class="item-list"></div>
            </div>
        </div>
    </div>
</div>

<div class="modal-overlay" id="modal">
    <div class="modal">
        <h2 id="modal-title">提示</h2>
        <p id="modal-body" style="color:#666;margin-bottom:20px;"></p>
        <div style="text-align:right;">
            <button class="btn btn-secondary" onclick="closeModal()">取消</button>
            <button class="btn btn-danger" id="modal-confirm" style="margin-left:8px;">确定</button>
        </div>
    </div>
</div>

<script>
const API = "http://localhost:8080";
let currentMeetingId = null;
let currentItems = [];
let confirmCallback = null;

document.querySelectorAll(".tab").forEach(tab => {
    tab.addEventListener("click", () => {
        document.querySelectorAll(".tab").forEach(t => t.classList.remove("active"));
        tab.classList.add("active");
        document.querySelectorAll(".tab-content").forEach(c => c.classList.remove("active"));
        document.getElementById("tab-" + tab.dataset.tab).classList.add("active");
        if (tab.dataset.tab === "history") loadMeetings();
    });
});

document.getElementById("new-date").valueAsDate = new Date();

document.querySelectorAll(".item-add input").forEach(inp => {
    inp.addEventListener("keydown", e => {
        if (e.key === "Enter") {
            const type = inp.id.replace("input-", "");
            addItem(type);
        }
    });
});

async function createMeeting() {
    const title = document.getElementById("new-title").value.trim();
    const date = document.getElementById("new-date").value;
    const attendees = document.getElementById("new-attendees").value.trim();
    if (!title || !date) {
        alert("请填写会议主题和日期");
        return;
    }
    const res = await fetch(API + "/api/meetings", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({title, date, attendees})
    });
    const m = await res.json();
    document.getElementById("new-title").value = "";
    document.getElementById("new-attendees").value = "";
    openMeeting(m.id);
}

async function loadMeetings() {
    const res = await fetch(API + "/api/meetings");
    const list = await res.json();
    const el = document.getElementById("meeting-list");
    if (!list.length) {
        el.className = "empty";
        el.textContent = "暂无会议记录";
        return;
    }
    el.className = "meeting-list";
    el.innerHTML = list.map(m => `
        <div class="meeting-item" onclick="openMeeting(${m.id})">
            <div class="meeting-info">
                <h3>${escapeHtml(m.title)}</h3>
                <p>${m.date} · ${escapeHtml(m.attendees || "无参会人")}</p>
            </div>
            <div class="meeting-actions">
                <button class="btn btn-secondary btn-sm" onclick="event.stopPropagation();exportMeeting(${m.id})">导出</button>
                <button class="btn btn-danger btn-sm" onclick="event.stopPropagation();deleteMeeting(${m.id})">删除</button>
            </div>
        </div>
    `).join("");
}

async function openMeeting(id) {
    currentMeetingId = id;
    const res = await fetch(API + "/api/meetings/" + id);
    const m = await res.json();
    currentItems = m.items || [];
    document.getElementById("am-title").textContent = m.title;
    document.getElementById("am-date").textContent = m.date;
    document.getElementById("am-attendees").textContent = m.attendees || "无参会人";
    renderItems();
    document.querySelectorAll(".tab-content").forEach(c => c.classList.remove("active"));
    document.getElementById("active-meeting").style.display = "block";
}

function backToList() {
    currentMeetingId = null;
    document.getElementById("active-meeting").style.display = "none";
    document.querySelectorAll(".tab-content").forEach(c => c.classList.remove("active"));
    document.getElementById("tab-history").classList.add("active");
    document.querySelectorAll(".tab").forEach(t => t.classList.remove("active"));
    document.querySelector('.tab[data-tab="history"]').classList.add("active");
    loadMeetings();
}

function renderItems() {
    const types = ["decision", "todo", "discussion"];
    types.forEach(t => {
        const list = currentItems.filter(i => i.type === t);
        const el = document.getElementById("list-" + t);
        const countEl = document.getElementById("count-" + t);
        countEl.textContent = list.length;
        el.innerHTML = list.map(i => `
            <div class="item-entry ${i.type}">
                <span class="text">${escapeHtml(i.content)}</span>
                <span style="display:flex;align-items:center;">
                    <span class="time">${i.created_at.slice(11,16)}</span>
                    <button class="del" onclick="deleteItem(${i.id})" title="删除">✕</button>
                </span>
            </div>
        `).join("");
    });
}

async function addItem(type) {
    const inp = document.getElementById("input-" + type);
    const content = inp.value.trim();
    if (!content) return;
    const res = await fetch(API + "/api/meetings/" + currentMeetingId + "/items", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({type, content})
    });
    const item = await res.json();
    currentItems.push(item);
    inp.value = "";
    renderItems();
}

async function deleteItem(id) {
    await fetch(API + "/api/meetings/" + currentMeetingId + "/items/" + id, {
        method: "DELETE"
    });
    currentItems = currentItems.filter(i => i.id !== id);
    renderItems();
}

function exportMeeting(id) {
    const mid = id || currentMeetingId;
    if (!mid) return;
    window.open(API + "/api/meetings/" + mid + "/export", "_blank");
}

function deleteMeeting(id) {
    showModal("删除会议", "确定要删除这个会议吗？此操作不可恢复。", async () => {
        await fetch(API + "/api/meetings/" + id, {method: "DELETE"});
        closeModal();
        loadMeetings();
    });
}

function showModal(title, body, onConfirm) {
    document.getElementById("modal-title").textContent = title;
    document.getElementById("modal-body").textContent = body;
    document.getElementById("modal").classList.add("active");
    confirmCallback = onConfirm;
}

function closeModal() {
    document.getElementById("modal").classList.remove("active");
    confirmCallback = null;
}

document.getElementById("modal-confirm").addEventListener("click", () => {
    if (confirmCallback) confirmCallback();
});

function escapeHtml(s) {
    const div = document.createElement("div");
    div.textContent = s;
    return div.innerHTML;
}
</script>
</body>
</html>"""
        self._send_html(200, html)

    def log_message(self, format, *args):
        pass


def main():
    init_db()
    server = HTTPServer(("127.0.0.1", 8080), Handler)
    print("会议记录工具已启动: http://localhost:8080")
    print("按 Ctrl+C 停止服务器")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n服务器已停止")
        server.shutdown()


if __name__ == "__main__":
    main()
