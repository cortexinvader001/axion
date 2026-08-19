import json
import os
import sqlite3
import time

from dotenv import load_dotenv
from openai import OpenAI

from utils.command_register import TOOLS, execute_tool
from utils.logger import log


load_dotenv()


VORTEX = os.path.abspath(
    os.path.dirname(__file__)
)

STORAGE = os.path.join(
    VORTEX,
    "storage"
)

DATABASE = os.path.join(
    STORAGE,
    "sqlite.db"
)


os.makedirs(
    STORAGE,
    exist_ok=True
)


API_KEY = os.getenv("AGNES_API_KEY")
client = None


def configure_api_key(api_key):
    global API_KEY, client
    API_KEY = api_key.strip() if api_key else None
    client = (
        OpenAI(
            api_key=API_KEY,
            base_url="https://apihub.agnes-ai.com/v1",
        )
        if API_KEY
        else None
    )


configure_api_key(API_KEY)


AGENT_NAME = "Axion"
DEFAULT_CONVERSATION = "default"
DEFAULT_MODEL = "agnes-2.0-flash"
AVAILABLE_MODELS = ["agnes-2.0-flash", "agnes-2.5-flash","agnes-2.5-pro-alpha","agnes-2.5-pro"]

SYSTEM_PROMPT = (
    "You are Axion, a capable personal AI command center with access to "
    "tools (shell, search, news, music). Be direct, useful, and warm. "
    "Use short paragraphs and markdown when it improves readability. "
    "Do not use emojis."
)


def init_memory():

    with sqlite3.connect(DATABASE) as db:

        db.execute("""
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                conversation_id TEXT NOT NULL DEFAULT 'default',
                role TEXT NOT NULL,
                content TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # Backfill for older DBs created before conversation_id existed.
        columns = [
            row[1]
            for row in db.execute("PRAGMA table_info(messages)").fetchall()
        ]

        if "conversation_id" not in columns:
            db.execute(
                "ALTER TABLE messages ADD COLUMN conversation_id TEXT "
                "NOT NULL DEFAULT 'default'"
            )

        db.execute(
            "CREATE INDEX IF NOT EXISTS idx_messages_conversation "
            "ON messages (conversation_id, id)"
        )

        # Every tool call the agent makes is persisted here — this is the
        # data the "expandable tool log" in the chat UI is built from.
        # message_id links a tool call to the assistant message it was
        # made in service of (that message's id, once saved).
        db.execute("""
            CREATE TABLE IF NOT EXISTS tool_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                conversation_id TEXT NOT NULL,
                message_id INTEGER,
                tool_name TEXT NOT NULL,
                arguments TEXT,
                result TEXT,
                success INTEGER NOT NULL DEFAULT 1,
                duration_ms INTEGER,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)

        db.execute(
            "CREATE INDEX IF NOT EXISTS idx_tool_logs_conversation "
            "ON tool_logs (conversation_id, id)"
        )
        db.execute(
            "CREATE INDEX IF NOT EXISTS idx_tool_logs_message "
            "ON tool_logs (message_id)"
        )

        db.commit()


def save_message(role, content, conversation_id=DEFAULT_CONVERSATION):

    if not content:
        return None

    with sqlite3.connect(DATABASE) as db:

        cursor = db.execute(
            """
            INSERT INTO messages (conversation_id, role, content)
            VALUES (?, ?, ?)
            """,
            (
                conversation_id,
                role,
                content
            )
        )

        db.commit()

        return cursor.lastrowid


def load_memory(conversation_id=DEFAULT_CONVERSATION):

    with sqlite3.connect(DATABASE) as db:

        rows = db.execute(
            """
            SELECT role, content
            FROM messages
            WHERE conversation_id = ?
            ORDER BY id DESC
            LIMIT 50
            """,
            (conversation_id,)
        ).fetchall()

    rows.reverse()

    return [
        {
            "role": role,
            "content": content
        }
        for role, content in rows
        if content
    ]


def save_tool_log(
    conversation_id,
    tool_name,
    arguments,
    result,
    duration_ms,
    message_id=None
):

    success = bool(
        isinstance(result, dict)
        and result.get("value", {}).get("success", False)
    )

    with sqlite3.connect(DATABASE) as db:

        cursor = db.execute(
            """
            INSERT INTO tool_logs (
                conversation_id, message_id, tool_name,
                arguments, result, success, duration_ms
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                conversation_id,
                message_id,
                tool_name,
                json.dumps(arguments or {}, ensure_ascii=False),
                json.dumps(result or {}, ensure_ascii=False),
                1 if success else 0,
                duration_ms,
            )
        )

        db.commit()

        return cursor.lastrowid


def attach_tool_logs_to_message(log_ids, message_id):

    if not log_ids or message_id is None:
        return

    with sqlite3.connect(DATABASE) as db:

        db.executemany(
            "UPDATE tool_logs SET message_id = ? WHERE id = ?",
            [(message_id, log_id) for log_id in log_ids]
        )

        db.commit()


def get_tool_logs(message_id):

    with sqlite3.connect(DATABASE) as db:

        rows = db.execute(
            """
            SELECT id, tool_name, arguments, result, success,
                   duration_ms, created_at
            FROM tool_logs
            WHERE message_id = ?
            ORDER BY id ASC
            """,
            (message_id,)
        ).fetchall()

    return [
        {
            "id": row[0],
            "toolName": row[1],
            "arguments": json.loads(row[2]) if row[2] else {},
            "result": json.loads(row[3]) if row[3] else {},
            "success": bool(row[4]),
            "durationMs": row[5],
            "createdAt": row[6],
        }
        for row in rows
    ]


def agent(query, conversation_id=DEFAULT_CONVERSATION, model=None, on_tool_event=None):

    query = query.strip()

    if not query:
        return None

    model = model if model in AVAILABLE_MODELS else DEFAULT_MODEL

    messages = load_memory(conversation_id)

    messages.insert(
        0,
        {
            "role": "system",
            "content": SYSTEM_PROMPT
        }
    )

    messages.append(
        {
            "role": "user",
            "content": query
        }
    )

    save_message(
        "user",
        query,
        conversation_id
    )

    if client is None:
        content = (
            "AXION is running in local mode. Add AGNES_API_KEY to enable "
            "live model responses. Your message has been saved to this thread."
        )
        message_id = save_message("assistant", content, conversation_id)
        return {
            "content": content,
            "messageId": message_id,
            "model": model,
            "toolLogs": [],
        }

    tool_log_ids = []

    while True:

        response = client.chat.completions.create(
            model=model,
            messages=messages,
            tools=TOOLS,
            tool_choice="auto",
        )

        message = response.choices[0].message

        if message.tool_calls:

            assistant_message = {
                "role": "assistant",
                "content": message.content or "",
                "tool_calls": [
                    {
                        "id": tool_call.id,
                        "type": "function",
                        "function": {
                            "name": tool_call.function.name,
                            "arguments": (
                                tool_call.function.arguments
                            ),
                        },
                    }
                    for tool_call in message.tool_calls
                ],
            }

            messages.append(
                assistant_message
            )

            for tool_call in message.tool_calls:

                tool_name = (
                    tool_call.function.name
                )

                started_at = time.monotonic()

                try:

                    arguments = json.loads(
                        tool_call.function.arguments
                    )

                except json.JSONDecodeError as error:

                    arguments = {}

                    result = {
                        "value": {
                            "success": False,
                            "error": (
                                "Invalid tool arguments: "
                                f"{error}"
                            )
                        },
                        "optional": {}
                    }

                else:

                    if on_tool_event:
                        on_tool_event(tool_name, arguments, None, 0, "running")

                    result = execute_tool(
                        tool_name,
                        arguments
                    )

                duration_ms = int(
                    (time.monotonic() - started_at) * 1000
                )

                tool_log_ids.append(
                    save_tool_log(
                        conversation_id,
                        tool_name,
                        arguments,
                        result,
                        duration_ms,
                    )
                )

                if on_tool_event:
                    on_tool_event(tool_name, arguments, result, duration_ms, "complete")

                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tool_call.id,
                        "content": json.dumps(
                            result.get(
                                "value",
                                {}
                            ),
                            ensure_ascii=False
                        )
                    }
                )

            continue

        content = message.content

        if not content:
            content = (
                "I received an empty response "
                "from the model."
            )

        message_id = save_message(
            "assistant",
            content,
            conversation_id
        )

        attach_tool_logs_to_message(tool_log_ids, message_id)

        return {
            "content": content,
            "messageId": message_id,
            "model": model,
            "toolLogs": get_tool_logs(message_id) if message_id else [],
        }


def main():

    init_memory()

    while True:

        try:

            query = input("You: ")

        except (
            KeyboardInterrupt,
            EOFError
        ):

            print()
            break

        if query.strip().lower() in {
            "exit",
            "quit"
        }:
            break

        if not query.strip():
            continue

        result = agent(query)

        if result:
            print(
                f"{AGENT_NAME}:",
                result["content"]
            )

            for entry in result["toolLogs"]:
                log(
                    "Tool",
                    f"{entry['toolName']} ({entry['durationMs']}ms, "
                    f"success={entry['success']})"
                )


if __name__ == "__main__":
    main()
