import os
import re
import subprocess


VORTEX = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "..")
)

ALLOW_SYSTEM_FILES = False
HAS_PREVIEW = True

current_dir = VORTEX


BLOCKED_COMMANDS = {
    "shutdown",
    "restart-computer",
    "stop-computer",
    "format",
    "diskpart",
    "reagentc",
    "bcdedit",
    "cipher",
    "takeown",
    "icacls",
}


RESTRICTED_DIRECTORIES = {
    os.path.normcase(
        os.environ.get("WINDIR", r"C:\Windows")
    ),
    os.path.normcase(
        os.environ.get(
            "ProgramFiles",
            r"C:\Program Files"
        )
    ),
    os.path.normcase(
        os.environ.get(
            "ProgramFiles(x86)",
            r"C:\Program Files (x86)"
        )
    ),
}


def normalize_path(path):
    if not os.path.isabs(path):
        path = os.path.join(current_dir, path)

    return os.path.abspath(
        os.path.normpath(path)
    )


def inside_vortex(path):
    path = normalize_path(path)

    try:
        return os.path.commonpath(
            [VORTEX, path]
        ) == VORTEX

    except ValueError:
        return False


def is_restricted_directory(path):
    path = normalize_path(path)
    path = os.path.normcase(path)

    for restricted in RESTRICTED_DIRECTORIES:
        try:
            if os.path.commonpath(
                [restricted, path]
            ) == restricted:
                return True

        except ValueError:
            continue

    return False


def get_command_name(command):
    command = command.strip()

    if not command:
        return ""

    command = re.sub(
        r"^(?:cmd(?:\.exe)?\s+/[a-z]+\s+)",
        "",
        command,
        flags=re.IGNORECASE
    )

    first = command.split()[0]
    first = first.strip("\"'")

    return os.path.basename(first).lower()


def is_blocked_command(command):
    command_name = get_command_name(command)

    return command_name in BLOCKED_COMMANDS


WINDOWS_PATH_PATTERN = re.compile(
    r'(?:"([^"]+)"|'
    r"('([^']+)')|"
    r'([A-Za-z]:\\[^"\s]+)|'
    r'([A-Za-z]:/[^"\s]+)|'
    r'(\.\.?[\\/][^"\s]*)|'
    r'([\\/][^"\s]+))'
)


def extract_paths(command):
    paths = []

    for match in WINDOWS_PATH_PATTERN.finditer(command):

        for value in match.groups():

            if value:
                paths.append(value)
                break

    tokens = re.findall(
        r'[^\s"\']+|"[^"]*"|\'[^\']*\'',
        command
    )

    for token in tokens:

        token = token.strip("\"'")

        if not token:
            continue

        if (
            any(
                sep in token
                for sep in ("/", "\\", ":")
            )
            or token in (".", "..")
        ):
            paths.append(token)

    return list(dict.fromkeys(paths))


def validate_command_paths(command):

    if ALLOW_SYSTEM_FILES:
        return None

    paths = extract_paths(command)

    for path in paths:

        resolved = normalize_path(path)

        if not inside_vortex(resolved):
            return (
                "Access denied: command references "
                "a path outside Vortex."
            )

        if is_restricted_directory(resolved):
            return (
                "Access denied: restricted system "
                "directory."
            )

    return None


def handle_cd(command):

    global current_dir

    match = re.match(
        r"^\s*cd(?:\s+)(.+?)\s*$",
        command,
        re.IGNORECASE
    )

    if not match:
        return None

    requested = match.group(1).strip()
    requested = requested.strip("\"'")

    new_dir = normalize_path(requested)

    if not ALLOW_SYSTEM_FILES:

        if not inside_vortex(new_dir):
            return {
                "value": {
                    "success": False,
                    "error": (
                        "Access denied: cannot leave "
                        "the Vortex environment."
                    ),
                    "cwd": current_dir,
                },
                "optional": {
                    "preview": HAS_PREVIEW,
                    "source": "shell",
                },
            }

        if is_restricted_directory(new_dir):
            return {
                "value": {
                    "success": False,
                    "error": (
                        "Access denied: restricted "
                        "system directory."
                    ),
                    "cwd": current_dir,
                },
                "optional": {
                    "preview": HAS_PREVIEW,
                    "source": "shell",
                },
            }

    if not os.path.isdir(new_dir):
        return {
            "value": {
                "success": False,
                "error": (
                    f"Directory not found: {requested}"
                ),
                "cwd": current_dir,
            },
            "optional": {
                "preview": HAS_PREVIEW,
                "source": "shell",
            },
        }

    current_dir = new_dir

    return {
        "value": {
            "success": True,
            "stdout": "",
            "stderr": "",
            "cwd": current_dir,
        },
        "optional": {
            "preview": HAS_PREVIEW,
            "source": "shell",
        },
    }


def run(command):

    command = command.strip()

    if not command:
        return {
            "value": {
                "success": False,
                "error": "Empty command.",
                "cwd": current_dir,
            },
            "optional": {
                "preview": HAS_PREVIEW,
                "source": "shell",
            },
        }

    if is_blocked_command(command):
        return {
            "value": {
                "success": False,
                "error": (
                    "Command blocked by "
                    "Vortex security policy."
                ),
                "cwd": current_dir,
            },
            "optional": {
                "preview": HAS_PREVIEW,
                "source": "shell",
            },
        }

    cd_result = handle_cd(command)

    if cd_result is not None:
        return cd_result

    path_error = validate_command_paths(command)

    if path_error:
        return {
            "value": {
                "success": False,
                "error": path_error,
                "cwd": current_dir,
            },
            "optional": {
                "preview": HAS_PREVIEW,
                "source": "shell",
            },
        }

    try:

        result = subprocess.run(
            command,
            shell=True,
            cwd=current_dir,
            capture_output=True,
            text=True,
        )

        return {
            "value": {
                "success": result.returncode == 0,
                "returncode": result.returncode,
                "stdout": result.stdout,
                "stderr": result.stderr,
                "cwd": current_dir,
            },
            "optional": {
                "preview": HAS_PREVIEW,
                "source": "shell",
            },
        }

    except Exception as error:

        return {
            "value": {
                "success": False,
                "error": str(error),
                "cwd": current_dir,
            },
            "optional": {
                "preview": HAS_PREVIEW,
                "source": "shell",
            },
        }