"""
HTTP sidecar for the Axion agent (ai.py).

Exposes:
  GET  /health           -> liveness check
  GET  /models            -> available model ids for the frontend's model
                              picker
  GET  /tools              -> tool metadata, shaped for the AXION frontend's
                               ToolPreview cards (id, name, description,
                               status, previewType, accent)
  POST /chat                 -> { conversation_id, message, model? }
                                 -> { content, messageId, model, toolLogs }
  GET  /conversations/:id/tool-logs -> full persisted tool-log history for
                                        a conversation (sqlite-backed)

Run with:
    pip install -r requirements.txt --break-system-packages
    python server.py
Listens on AGNES_SERVER_PORT (default 8787).
"""

import os
import json
import base64
import hashlib
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from flask import Flask, jsonify, redirect, render_template, request, send_file, url_for
from flask_cors import CORS

from ai import (
    AVAILABLE_MODELS,
    DATABASE,
    DEFAULT_CONVERSATION,
    DEFAULT_MODEL,
    STORAGE,
    agent,
    configure_api_key,
    init_memory,
)
from utils.command_register import AVAILABLE_TOOLS


app = Flask(__name__)
CORS(app)
ROOT = Path(__file__).resolve().parent
WORKSPACE = ROOT.parent.resolve()
init_memory()
CHAT_JOBS = {}
CHAT_JOBS_LOCK = threading.Lock()


def ui_db():
    db = sqlite3.connect(DATABASE)
    db.row_factory = sqlite3.Row
    db.execute(
        """CREATE TABLE IF NOT EXISTS ui_conversations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            model TEXT NOT NULL,
            pinned INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )"""
    )
    db.execute(
        """CREATE TABLE IF NOT EXISTS ui_settings (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            default_model TEXT NOT NULL,
            tool_previews_enabled INTEGER NOT NULL DEFAULT 1,
            api_key_encrypted TEXT
        )"""
    )
    db.execute(
        "INSERT OR IGNORE INTO ui_settings (id, default_model) VALUES (1, ?)",
        (DEFAULT_MODEL,),
    )
    columns = {row[1] for row in db.execute("PRAGMA table_info(ui_conversations)")}
    if "pinned" not in columns:
        db.execute("ALTER TABLE ui_conversations ADD COLUMN pinned INTEGER NOT NULL DEFAULT 0")
    settings_columns = {row[1] for row in db.execute("PRAGMA table_info(ui_settings)")}
    if "api_key_encrypted" not in settings_columns:
        db.execute("ALTER TABLE ui_settings ADD COLUMN api_key_encrypted TEXT")
    db.execute(
        "UPDATE ui_conversations SET title = 'untitled' WHERE title = 'First conversation'"
    )
    db.commit()
    return db


def encryption_cipher():
    configured_key = os.getenv("AXION_ENCRYPTION_KEY")
    key_path = Path(STORAGE) / ".encryption_key"
    if configured_key:
        key = base64.urlsafe_b64encode(hashlib.sha256(configured_key.encode()).digest())
    elif key_path.exists():
        key = key_path.read_bytes()
    else:
        key = Fernet.generate_key()
        key_path.write_bytes(key)
    return Fernet(key)


def stored_api_key():
    with ui_db() as db:
        encrypted = db.execute(
            "SELECT api_key_encrypted FROM ui_settings WHERE id = 1"
        ).fetchone()[0]
    if not encrypted:
        return None
    try:
        return encryption_cipher().decrypt(encrypted.encode()).decode()
    except (InvalidToken, UnicodeDecodeError):
        return None


def ui_settings():
    with ui_db() as db:
        row = db.execute("SELECT * FROM ui_settings WHERE id = 1").fetchone()
    return {
        "defaultModel": row["default_model"],
        "toolPreviewsEnabled": bool(row["tool_previews_enabled"]),
        "apiKeyConfigured": bool(os.getenv("AGNES_API_KEY") or row["api_key_encrypted"]),
    }


if not os.getenv("AGNES_API_KEY"):
    configure_api_key(stored_api_key())


def ui_conversations():
    with ui_db() as db:
        rows = db.execute(
            "SELECT * FROM ui_conversations ORDER BY pinned DESC, updated_at DESC, id DESC"
        ).fetchall()
    result = []
    with sqlite3.connect(DATABASE) as db:
        for row in rows:
            count = db.execute(
                "SELECT COUNT(*) FROM messages WHERE conversation_id = ?", (str(row["id"]),)
            ).fetchone()[0]
            result.append({
                "id": row["id"], "title": row["title"], "model": row["model"],
                "pinned": bool(row["pinned"]),
                "messageCount": count, "createdAt": row["created_at"], "updatedAt": row["updated_at"],
            })
    return result


def create_ui_conversation(title="untitled"):
    now = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    settings = ui_settings()
    with ui_db() as db:
        cursor = db.execute(
            "INSERT INTO ui_conversations (title, model, pinned, created_at, updated_at) VALUES (?, ?, 0, ?, ?)",
            (title.strip() or "untitled", settings["defaultModel"], now, now),
        )
        db.commit()
        return int(cursor.lastrowid)


def ui_messages(conversation_id):
    with sqlite3.connect(DATABASE) as db:
        db.row_factory = sqlite3.Row
        messages = db.execute(
            "SELECT id, role, content, created_at FROM messages WHERE conversation_id = ? ORDER BY id ASC",
            (str(conversation_id),),
        ).fetchall()
        result = []
        for message in messages:
            logs = db.execute(
                "SELECT id, tool_name, arguments, result, success, duration_ms FROM tool_logs WHERE message_id = ? ORDER BY id ASC",
                (message["id"],),
            ).fetchall()
            result.append({
                "id": message["id"], "role": message["role"], "content": message["content"],
                "createdAt": message["created_at"], "toolLogs": [
                    {"id": log["id"], "toolName": log["tool_name"],
                     "arguments": json.loads(log["arguments"] or "{}"),
                     "result": json.loads(log["result"] or "{}"),
                     "success": bool(log["success"]), "durationMs": log["duration_ms"]}
                    for log in logs
                ],
            })
    return result


@app.template_filter("date_label")
def date_label(value):
    if not value:
        return "No activity yet"
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed.strftime("%b %d, %I:%M %p").replace(" 0", " ")
    except (TypeError, ValueError):
        return str(value)


@app.get("/static/axion.css")
def axion_css():
    return send_file(ROOT / "static" / "axion.css", mimetype="text/css")


@app.get("/preview")
def preview_resource():
    requested = request.args.get("path", "")
    candidate = Path(requested)
    if not candidate.is_absolute():
        candidate = WORKSPACE / candidate
    try:
        candidate = candidate.resolve()
        if os.path.commonpath([str(WORKSPACE), str(candidate)]) != str(WORKSPACE):
            return jsonify({"error": "Preview path is outside the workspace."}), 403
    except ValueError:
        return jsonify({"error": "Invalid preview path."}), 400
    if candidate.is_dir():
        return jsonify({"path": str(candidate.relative_to(WORKSPACE)), "entries": sorted(item.name for item in candidate.iterdir())})
    if candidate.is_file():
        return send_file(candidate)
    return jsonify({"error": "Preview file was not found."}), 404


@app.get("/favicon.ico")
def favicon():
    return "", 204


@app.get("/")
@app.get("/activity")
@app.get("/settings")
def page():
    if request.args.get("new") == "1":
        conversation_id = create_ui_conversation()
        return redirect(f"/?conversation={conversation_id}")
    conversations = ui_conversations()
    view = request.path.strip("/") or "home"
    if not conversations:
        create_ui_conversation()
        conversations = ui_conversations()
    active_id = request.args.get("conversation", type=int) or conversations[0]["id"]
    active = next((item for item in conversations if item["id"] == active_id), conversations[0])
    tools = [
        dict(meta, id=tool_id, status="ready" if tool_id in AVAILABLE_TOOLS else "error")
        for tool_id, meta in TOOL_PREVIEW_META.items()
    ]
    messages = ui_messages(active["id"])
    with sqlite3.connect(DATABASE) as db:
        overview = {
            "conversationCount": len(conversations),
            "messageCount": db.execute("SELECT COUNT(*) FROM messages").fetchone()[0],
            "toolCount": len(tools),
            "latestActivity": db.execute("SELECT MAX(created_at) FROM messages").fetchone()[0],
        }
    tool_prompt = request.args.get("tool", "")
    return render_template(
        "index.html", view=view, conversations=conversations, active=active,
        messages=messages, tools=tools, models=AVAILABLE_MODELS, settings=ui_settings(),
        overview=overview, tool_prompt=(f"Use {tool_prompt.lower()} to " if tool_prompt else ""),
    )


@app.patch("/api/settings")
def settings_api():
    body = request.get_json(silent=True) or {}
    model = body.get("defaultModel")
    tools_enabled = body.get("toolPreviewsEnabled")
    api_key = body.get("apiKey")
    if model not in AVAILABLE_MODELS or not isinstance(tools_enabled, bool):
        return jsonify({"error": "Invalid settings."}), 400
    with ui_db() as db:
        if api_key is not None:
            api_key = str(api_key).strip()
            encrypted = encryption_cipher().encrypt(api_key.encode()).decode() if api_key else None
        else:
            encrypted = None
        if api_key is not None:
            db.execute(
                "UPDATE ui_settings SET default_model = ?, tool_previews_enabled = ?, api_key_encrypted = ? WHERE id = 1",
                (model, 1 if tools_enabled else 0, encrypted),
            )
            configure_api_key(api_key or None)
        else:
            db.execute(
                "UPDATE ui_settings SET default_model = ?, tool_previews_enabled = ? WHERE id = 1",
                (model, 1 if tools_enabled else 0),
            )
        db.commit()
    return jsonify(ui_settings())


@app.post("/api/conversations")
def conversations_create_api():
    body = request.get_json(silent=True) or {}
    return jsonify({"id": create_ui_conversation(str(body.get("title") or "untitled"))}), 201


@app.patch("/api/conversations/<int:conversation_id>")
def conversations_update_api(conversation_id):
    body = request.get_json(silent=True) or {}
    title = body.get("title")
    pinned = body.get("pinned")
    if title is None and not isinstance(pinned, bool):
        return jsonify({"error": "No conversation changes supplied."}), 400
    with ui_db() as db:
        if db.execute("SELECT 1 FROM ui_conversations WHERE id = ?", (conversation_id,)).fetchone() is None:
            return jsonify({"error": "Conversation not found."}), 404
        if title is not None:
            db.execute("UPDATE ui_conversations SET title = ? WHERE id = ?", (str(title).strip() or "untitled", conversation_id))
        if isinstance(pinned, bool):
            db.execute("UPDATE ui_conversations SET pinned = ? WHERE id = ?", (1 if pinned else 0, conversation_id))
        db.commit()
    return jsonify(next(item for item in ui_conversations() if item["id"] == conversation_id))


@app.delete("/api/conversations/<int:conversation_id>")
def conversations_delete_api(conversation_id):
    with ui_db() as db:
        if db.execute("SELECT 1 FROM ui_conversations WHERE id = ?", (conversation_id,)).fetchone() is None:
            return jsonify({"error": "Conversation not found."}), 404
        db.execute("DELETE FROM ui_conversations WHERE id = ?", (conversation_id,))
        db.commit()
    with sqlite3.connect(DATABASE) as db:
        db.execute("DELETE FROM messages WHERE conversation_id = ?", (str(conversation_id),))
        db.commit()
    if not ui_conversations():
        create_ui_conversation()
    return jsonify({"ok": True})


@app.post("/api/wipe")
def wipe_database_api():
    with sqlite3.connect(DATABASE) as db:
        db.execute("DELETE FROM tool_logs")
        db.execute("DELETE FROM messages")
        db.commit()
    with ui_db() as db:
        db.execute("DELETE FROM ui_conversations")
        db.commit()
    create_ui_conversation()
    return jsonify({"ok": True})


@app.delete("/api/chats")
def chats_delete_all_api():
    with sqlite3.connect(DATABASE) as db:
        db.execute("DELETE FROM tool_logs")
        db.execute("DELETE FROM messages")
        db.commit()
    with ui_db() as db:
        db.execute("DELETE FROM ui_conversations")
        db.commit()
    create_ui_conversation()
    return jsonify({"ok": True})


# Same shape/order the frontend's static TOOL_PREVIEWS used, but now backed
# by whichever tools actually loaded successfully in AVAILABLE_TOOLS.
TOOL_PREVIEW_META = {
    "shell": {
        "name": "Shell",
        "description": "Run constrained terminal tasks and return the output.",
        "previewType": "terminal",
        "accent": "lime",
    },
    "search": {
        "name": "Search",
        "description": "Find useful references and summarize the strongest results.",
        "previewType": "links",
        "accent": "lavender",
    },
    "news": {
        "name": "News",
        "description": "Pull fresh headlines and present them as a readable brief.",
        "previewType": "news",
        "accent": "coral",
    },
    "music": {
        "name": "Music",
        "description": "Find audio references and collect them into a listening queue.",
        "previewType": "audio",
        "accent": "yellow",
    },
}


@app.get("/health")
def health():
    return jsonify({"status": "ok"})


@app.get("/models")
def models():
    return jsonify(AVAILABLE_MODELS)


@app.get("/tools")
def tools():
    result = []

    for tool_id, meta in TOOL_PREVIEW_META.items():
        result.append(
            {
                "id": tool_id,
                "name": meta["name"],
                "description": meta["description"],
                "previewType": meta["previewType"],
                "accent": meta["accent"],
                "status": "ready" if tool_id in AVAILABLE_TOOLS else "error",
            }
        )

    return jsonify(result)


def run_chat_job(job_id, message, conversation_id, model):
    def on_tool_event(tool_name, arguments, result, duration_ms, status):
        with CHAT_JOBS_LOCK:
            CHAT_JOBS[job_id]["events"].append({
                "type": "tool",
                "toolName": tool_name,
                "arguments": arguments,
                "result": result,
                "durationMs": duration_ms,
                "status": status,
            })

    try:
        result = agent(
            message,
            conversation_id=conversation_id,
            model=model,
            on_tool_event=on_tool_event,
        )
        with CHAT_JOBS_LOCK:
            CHAT_JOBS[job_id].update({"status": "done", "result": result})
    except Exception as error:
        with CHAT_JOBS_LOCK:
            CHAT_JOBS[job_id].update({"status": "error", "error": str(error)})


@app.post("/chat")
def chat():
    body = request.get_json(silent=True) or {}

    message = str(body.get("message") or "").strip()
    conversation_id = str(body.get("conversation_id") or DEFAULT_CONVERSATION)
    model = body.get("model")

    if not message:
        return jsonify({"error": "message is required"}), 400

    job_id = uuid.uuid4().hex
    with CHAT_JOBS_LOCK:
        CHAT_JOBS[job_id] = {"status": "running", "events": []}
    threading.Thread(
        target=run_chat_job,
        args=(job_id, message, conversation_id, model),
        daemon=True,
    ).start()
    return jsonify({"jobId": job_id}), 202


@app.get("/chat/jobs/<job_id>")
def chat_job(job_id):
    with CHAT_JOBS_LOCK:
        job = CHAT_JOBS.get(job_id)
        if job is None:
            return jsonify({"error": "Chat job not found."}), 404
        return jsonify({
            "status": job["status"],
            "events": job["events"],
            "result": job.get("result"),
            "error": job.get("error"),
        })


@app.get("/conversations/<conversation_id>/tool-logs")
def conversation_tool_logs(conversation_id):
    with sqlite3.connect(DATABASE) as db:
        rows = db.execute(
            """
            SELECT id, message_id, tool_name, arguments, result,
                   success, duration_ms, created_at
            FROM tool_logs
            WHERE conversation_id = ?
            ORDER BY id ASC
            """,
            (conversation_id,),
        ).fetchall()

    import json

    return jsonify(
        [
            {
                "id": row[0],
                "messageId": row[1],
                "toolName": row[2],
                "arguments": json.loads(row[3]) if row[3] else {},
                "result": json.loads(row[4]) if row[4] else {},
                "success": bool(row[5]),
                "durationMs": row[6],
                "createdAt": row[7],
            }
            for row in rows
        ]
    )


if __name__ == "__main__":
    init_memory()
    port = int(os.getenv("AGNES_SERVER_PORT", "8787"))
    print("AXON INITIALIZED. LISTENING ON PORT: ", port)
    print("""
 __ _  _ ___ __\ /
/  / \|_) | |_  X 
\__\_/| \ | |__/ \ 
    """)
    app.run(debug= True, host="0.0.0.0", port=port)
