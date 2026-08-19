from Tools import shell
from Tools import news
from Tools import search
from Tools import music

from utils.logger import log


AVAILABLE_TOOLS = {
    "shell": shell,
    "news": news,
    "search": search,
    "music":music
}


TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "shell",
            "description": (
                "Execute shell commands inside the Vortex environment. "
                "Use it to work with files, directories, Python, scripts, "
                "packages, and installed command-line tools."
                "Always work within the WORKSPACE directory"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {
                        "type": "string",
                        "description": "The shell command to execute."
                    }
                },
                "required": ["command"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "news",
            "description": (
                "Get the latest available news articles worldwide"
            ),
            "parameters": {
                "type": "object",
                "properties": {}
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "search",
            "description": (
                "Use Shell with Python web-scraping scripts to search "
                "the internet and inspect websites for current "
                "information, including live time-sensitive information. "
                "The primary search site is Bing: "
                "https://bing.com/search?q="
                "We're in year 2026"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {
                        "type": "string",
                        "description": (
                            "The Python web-scraping script to execute."
                        )
                    }
                },
                "required": ["command"]
            }
        }
    },
    {
    "type": "function",
    "function": {
        "name": "music",
        "description": (
            "Search for music on YouTube or process a YouTube URL provided by user. "
            "Returns music information and an audio download URL."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "command": {
                    "type": "string",
                    "description": (
                        "A song name, artist and song "
                        "or a YouTube URL. as produced by user"
                    )
                }
            },
            "required": ["command"]
        }
    }
}
]


def execute_tool(tool_name, arguments):

    if tool_name not in AVAILABLE_TOOLS:
        return {
            "value": {
                "success": False,
                "error": f"Unknown tool: {tool_name}"
            },
            "optional": {}
        }

    tool = AVAILABLE_TOOLS[tool_name]

    log("Tool", tool_name)

    if arguments:
        log("Execute", arguments)

    try:
        result = tool.run(**arguments)

        log("Result", "Completed")

        return result

    except Exception as error:

        log("Result", f"Failed: {error}")

        return {
            "value": {
                "success": False,
                "error": str(error)
            },
            "optional": {}
        }