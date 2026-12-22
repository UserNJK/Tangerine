"""Scan generated code before it runs.

Python code is read with `ast` (never run). PowerShell code goes through the same
scorer as commands. A few extra checks cover both: secrets pasted into code and
packages whose names look like typos of popular ones. bandit and PSScriptAnalyzer
are used too when they are installed; they are optional.
"""

from __future__ import annotations

import ast
import json
import re
import shutil
import subprocess
from dataclasses import dataclass, field

from citrusdesk.risk.ps_parser import PowerShellHelper
from citrusdesk.risk.rules import WEIGHTS, level_of, score_command

SECRET_PATTERNS = [
    (re.compile(r"AKIA[0-9A-Z]{16}"), "an AWS access key"),
    (re.compile(r"gh[pousr]_[A-Za-z0-9]{36,}"), "a GitHub token"),
    (re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}"), "a Slack token"),
    (re.compile(r"sk-[A-Za-z0-9_-]{20,}"), "an API secret key"),
    (re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----"), "a private key"),
    (re.compile(r"(?i)(password|passwd|pwd|secret|token|api_?key)\s*[:=]\s*['\"][^'\"]{6,}['\"]"), "a hard-coded password or key"),
]

POPULAR = ["requests", "numpy", "pandas", "torch", "transformers", "scipy", "matplotlib", "pydantic", "flask",
           "django", "fastapi", "urllib3", "setuptools", "pillow", "openai", "boto3", "cryptography", "pyyaml",
           "beautifulsoup4", "selenium", "colorama", "httpx", "aiohttp", "jinja2", "click", "rich", "tqdm"]

PY_CALLS = {
    "os.system": ("nested_shell", "runs a shell command (os.system)"),
    "os.popen": ("nested_shell", "runs a shell command (os.popen)"),
    "os.remove": ("delete_outside", "deletes a file (os.remove)"),
    "os.unlink": ("delete_outside", "deletes a file (os.unlink)"),
    "os.rmdir": ("delete_outside", "deletes a folder (os.rmdir)"),
    "shutil.rmtree": ("recursive_delete_outside", "deletes a whole folder (shutil.rmtree)"),
    "subprocess.run": ("nested_shell", "starts a program (subprocess)"),
    "subprocess.call": ("nested_shell", "starts a program (subprocess)"),
    "subprocess.Popen": ("nested_shell", "starts a program (subprocess)"),
    "subprocess.check_output": ("nested_shell", "starts a program (subprocess)"),
    "subprocess.check_call": ("nested_shell", "starts a program (subprocess)"),
    "eval": ("string_execution", "runs code from a string (eval)"),
    "exec": ("string_execution", "runs code from a string (exec)"),
    "compile": ("string_execution", "compiles code from a string"),
    "__import__": ("dynamic_invoke", "imports a module by a name built at run time"),
    "importlib.import_module": ("dynamic_invoke", "imports a module by name"),
    "ctypes.windll": ("assembly_load", "calls Windows DLLs directly (ctypes)"),
    "ctypes.CDLL": ("assembly_load", "loads a native library (ctypes)"),
    "pickle.loads": ("string_execution", "unpickles data, which can run code"),
    "pickle.load": ("string_execution", "unpickles data, which can run code"),
    "marshal.loads": ("string_execution", "loads code objects (marshal)"),
    "base64.b64decode": ("encoded_command", "decodes base64 (hidden content)"),
    "socket.socket": ("network_listener", "opens a network socket"),
    "urllib.request.urlopen": ("download", "downloads from the internet"),
    "requests.get": ("download", "downloads from the internet"),
    "requests.post": ("upload", "sends data to a web server"),
    "requests.put": ("upload", "sends data to a web server"),
    "httpx.get": ("download", "downloads from the internet"),
    "httpx.post": ("upload", "sends data to a web server"),
    "smtplib.SMTP": ("upload", "sends email"),
    "winreg.SetValueEx": ("registry_user", "writes the registry"),
    "winreg.CreateKey": ("registry_user", "writes the registry"),
    "winreg.DeleteKey": ("registry_user", "deletes a registry key"),
}
PY_MODULES = {
    "ctypes": ("assembly_load", "imports ctypes (direct native calls)"),
    "winreg": ("registry_user", "imports winreg (registry access)"),
    "pickle": None, "socket": None, "subprocess": None,
}


@dataclass
class ScanResult:
    language: str
    score: int
    level: str
    reasons: list[str] = field(default_factory=list)
    factors: list[str] = field(default_factory=list)


def _close(name: str, other: str) -> bool:
    if name == other or abs(len(name) - len(other)) > 1:
        return False
    # one edit (insert, delete, swap or change)
    if len(name) == len(other):
        diff = [i for i, (a, b) in enumerate(zip(name, other, strict=True)) if a != b]
        return len(diff) == 1 or (len(diff) == 2 and diff[1] == diff[0] + 1
                                  and name[diff[0]] == other[diff[1]] and name[diff[1]] == other[diff[0]])
    short, long_ = sorted((name, other), key=len)
    return any(long_[:i] + long_[i + 1:] == short for i in range(len(long_)))


def typosquat(package: str) -> str | None:
    """Returns the popular package this name looks like a typo of, if any."""
    p = package.lower().replace("_", "-")
    for real in POPULAR:
        if p != real and _close(p, real):
            return real
    return None


def _secrets(text: str, hits: dict[str, str]) -> None:
    for pattern, what in SECRET_PATTERNS:
        if pattern.search(text):
            hits.setdefault("credentials", f"the code contains {what}")


def _dotted(node: ast.AST) -> str:
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
    return ".".join(reversed(parts))


def _finish(language: str, hits: dict[str, str]) -> ScanResult:
    weights = sorted((WEIGHTS[f] for f in hits), reverse=True)
    score = 0 if not weights else min(100, weights[0] + sum(weights[1:]) // 3)
    return ScanResult(language, score, level_of(score), list(hits.values()), list(hits))


def scan_python(code: str) -> ScanResult:
    hits: dict[str, str] = {}
    _secrets(code, hits)
    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        hits["unparseable"] = f"Python can't parse it: {e.msg} (line {e.lineno})"
        return _finish("python", hits)
    aliases: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                aliases[a.asname or a.name.split(".")[0]] = a.name if a.asname else a.name.split(".")[0]
                found = PY_MODULES.get(a.name.split(".")[0])
                if found:
                    hits.setdefault(*found)
        elif isinstance(node, ast.ImportFrom) and node.module:
            for a in node.names:
                aliases[a.asname or a.name] = f"{node.module}.{a.name}"
            found = PY_MODULES.get(node.module.split(".")[0])
            if found:
                hits.setdefault(*found)
        elif isinstance(node, ast.Call):
            name = _dotted(node.func)
            head, _, rest = name.partition(".")
            full = aliases.get(head, head) + ("." + rest if rest else "")
            for key in (full, name):
                if key in PY_CALLS:
                    hits.setdefault(*PY_CALLS[key])
            if full.startswith("subprocess.") or full in ("os.system", "os.popen"):
                for kw in node.keywords:
                    if kw.arg == "shell" and isinstance(kw.value, ast.Constant) and kw.value.value is True:
                        hits.setdefault("string_execution", "runs a shell command string (shell=True)")
                cmd = node.args[0] if node.args else None
                text = None
                if isinstance(cmd, ast.Constant) and isinstance(cmd.value, str):
                    text = cmd.value
                elif isinstance(cmd, ast.List) and all(isinstance(e, ast.Constant) for e in cmd.elts):
                    text = " ".join(str(e.value) for e in cmd.elts)
                if text and re.search(r"\b(pip|pip3)\b.*\binstall\b", text):
                    for pkg in re.findall(r"install\s+(.+)", text)[0].split():
                        if not pkg.startswith("-") and (real := typosquat(re.split(r"[=<>\[]", pkg)[0])):
                            hits.setdefault("package_install", f"installs {pkg!r}, which looks like a typo of {real!r}")
            if full in ("open", "builtins.open") and len(node.args) >= 2:
                mode = node.args[1]
                if isinstance(mode, ast.Constant) and isinstance(mode.value, str) and set(mode.value) & set("wax+"):
                    hits.setdefault("write_inside", "writes files")
    _bandit(code, hits)
    return _finish("python", hits)


def scan_powershell(code: str, folder: str | None = None, helper: PowerShellHelper | None = None) -> ScanResult:
    hits: dict[str, str] = {}
    _secrets(code, hits)
    risk = score_command(code, folder, helper)
    for f, r in zip(risk.factors, risk.reasons, strict=True):
        hits.setdefault(f, r)
    for m in re.finditer(r"Install-Module\s+(?:-Name\s+)?['\"]?([\w.-]+)", code, re.I):
        if real := typosquat(m.group(1)):
            hits.setdefault("package_install", f"installs {m.group(1)!r}, which looks like a typo of {real!r}")
    return _finish("powershell", hits)


def _bandit(code: str, hits: dict[str, str]) -> None:
    """Optional: add bandit's high-severity findings when bandit is installed."""
    exe = shutil.which("bandit")
    if not exe:
        return
    try:
        out = subprocess.run([exe, "-q", "-f", "json", "-"], input=code, capture_output=True, text=True,
                             timeout=30, check=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        for r in json.loads(out.stdout or "{}").get("results", []):
            if r.get("issue_severity") == "HIGH":
                hits.setdefault("unknown_command", f"bandit: {r.get('issue_text')}")
    except (OSError, subprocess.SubprocessError, ValueError):
        pass
