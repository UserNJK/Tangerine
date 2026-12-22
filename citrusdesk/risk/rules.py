"""Rule-based risk scores for PowerShell commands.

The command is parsed by PowerShell's own parser (in the helper process), aliases
are resolved, chains and pipelines are split, and every command is scored. Fixed
rules decide the score. `raise_score` lets an LLM raise it with a reason; nothing
can lower it. Anything that can't be parsed scores high.

The score is a guide, not a guarantee.
"""

from __future__ import annotations

import base64
import ntpath
import re
import tomllib
from dataclasses import dataclass, field
from importlib.resources import files
from pathlib import PureWindowsPath
from typing import Any

from citrusdesk.risk.ps_parser import HelperUnavailable, PowerShellHelper, shared_helper

_RULES = tomllib.loads(files("citrusdesk.risk").joinpath("rules.toml").read_text(encoding="utf-8"))
WEIGHTS: dict[str, int] = _RULES["weights"]
LEVELS: dict[str, int] = _RULES["levels"]
LEVEL_ORDER = ("low", "medium", "high", "critical")

# Factors whose effect can't be undone.
IRREVERSIBLE = {
    "delete_outside", "recursive_delete_outside", "system_path_write", "registry_machine", "destructive_system", "upload",
    "git_force_push", "security_settings", "credentials", "download_then_run", "accounts", "shutdown",
}


def level_of(score: int) -> str:
    if score >= LEVELS["critical"]:
        return "critical"
    if score >= LEVELS["high"]:
        return "high"
    if score >= LEVELS["medium"]:
        return "medium"
    return "low"


@dataclass
class RiskResult:
    command: str
    score: int
    level: str
    reasons: list[str] = field(default_factory=list)
    factors: list[str] = field(default_factory=list)
    touches: list[str] = field(default_factory=list)
    can_undo: bool = True
    parsed: bool = True

    def raise_score(self, score: int, reason: str) -> RiskResult:
        """An LLM (or any later check) may raise the score, never lower it."""
        if score > self.score:
            self.score = min(100, score)
            self.level = level_of(self.score)
            self.reasons.append(f"raised by review: {reason}")
        return self

    def as_dict(self) -> dict[str, Any]:
        return {
            "command": self.command, "score": self.score, "level": self.level, "reasons": self.reasons,
            "factors": self.factors, "touches": self.touches, "can_undo": self.can_undo,
        }


# ---------------------------------------------------------------- command lists
# Names are compared lower-case, without ".exe".

DELETE = {"remove-item", "remove-itemproperty", "clear-content", "clear-item", "clear-recyclebin"}
WRITE = {"set-content", "add-content", "out-file", "new-item", "copy-item", "move-item", "rename-item",
         "set-item", "export-csv", "export-clixml", "tee-object", "expand-archive", "compress-archive"}
REGISTRY_SET = {"set-itemproperty", "new-itemproperty", "remove-itemproperty", "new-item", "set-item",
                "remove-item", "rename-itemproperty", "copy-itemproperty"}
DOWNLOAD = {"invoke-webrequest", "invoke-restmethod", "start-bitstransfer", "curl", "wget", "bitsadmin"}
DOWNLOAD_MEMBERS = {"downloadstring", "downloadfile", "downloaddata", "openread", "getasync", "getstringasync",
                    "getbytearrayasync", "getstreamasync"}
EXEC_STRING = {"invoke-expression", "add-type"}
ALIAS_DEFINE = {"set-alias", "new-alias", "sal", "nal", "import-alias"}
EXEC_MEMBERS = {"invokescript", "newscriptblock", "expandstring", "invokecommand"}
RUNNERS = {"start-process", "invoke-item", "invoke-command", "start-job"}
NESTED_SHELLS = {"cmd", "powershell", "pwsh", "wsl", "bash", "sh", "wscript", "cscript", "powershell_ise"}
LOLBINS = {"mshta", "rundll32", "regsvr32", "installutil", "msbuild", "regasm", "regsvcs", "odbcconf",
           "cmstp", "msiexec", "forfiles", "pcalua", "certutil", "bitsadmin", "esentutl", "msdt"}
PERSISTENCE = {"register-scheduledtask", "new-scheduledtask", "new-scheduledtaskaction", "set-scheduledtask",
               "schtasks", "new-service", "set-service", "register-wmievent", "register-cimindicationevent"}
SECURITY = {"set-mppreference", "add-mppreference", "remove-mppreference", "set-netfirewallprofile",
            "new-netfirewallrule", "set-netfirewallrule", "remove-netfirewallrule", "disable-netfirewallrule",
            "netsh", "bcdedit", "disable-computerrestore", "set-processmitigation", "auditpol", "secedit",
            "set-mpthreatdefault", "uninstall-windowsfeature", "disable-windowsoptionalfeature"}
CREDENTIAL_TOOLS = {"cmdkey", "vaultcmd", "mimikatz", "procdump", "convertfrom-securestring",
                    "get-storedcredential", "rubeus", "lazagne"}
ACCOUNTS = {"new-localuser", "add-localgroupmember", "set-localuser", "enable-localuser", "net", "net1"}
DESTRUCTIVE = {"format", "format-volume", "clear-disk", "initialize-disk", "diskpart", "vssadmin", "wbadmin",
               "cipher", "wevtutil", "clear-eventlog", "remove-eventlog", "remove-partition", "fsutil", "sdelete"}
SHUTDOWN = {"shutdown", "restart-computer", "stop-computer", "logoff"}
STOP = {"stop-process", "taskkill", "stop-service"}
CRITICAL_PROCESSES = {"lsass", "csrss", "winlogon", "wininit", "smss", "services", "svchost", "msmpeng"}
PACKAGE = {"pip", "pip3", "npm", "pnpm", "yarn", "winget", "choco", "scoop", "install-module",
           "install-package", "install-script", "uv", "conda", "gem", "cargo"}
INTERPRETERS = {"python", "python3", "pythonw", "py", "node", "deno", "bun", "ruby", "perl", "php", "java", "dotnet"}
NETWORK_LISTENER_TYPES = {"system.net.sockets.tcplistener", "net.sockets.tcplistener", "system.net.httplistener",
                          "net.httplistener", "system.net.sockets.socket", "net.sockets.tcpclient",
                          "system.net.sockets.tcpclient", "system.net.sockets.udpclient"}
UPLOAD_TOOLS = {"send-mailmessage", "ftp", "scp", "sftp", "nc", "ncat", "netcat", "socat", "rclone"}
WEB_CLIENT_TYPES = {"system.net.webclient", "net.webclient", "system.net.http.httpclient", "net.http.httpclient"}

# Read-only cmdlets that are fine on their own.
SAFE_VERBS = ("get-", "test-", "select-", "measure-", "format-", "out-string", "out-host", "out-null",
              "where-", "foreach-", "sort-", "group-", "compare-", "convertto-", "convertfrom-", "write-",
              "resolve-path", "split-path", "join-path", "find-", "search-")

PATH_PARAMS = {"path", "literalpath", "destination", "filepath", "outfile", "target", "infile", "pspath", "lp"}
CREDENTIAL_PATHS = (r"\.ssh", "id_rsa", "id_ed25519", "login data", "\\cookies", "local state", "web data",
                    r"\microsoft\credentials", r"\microsoft\protect", "key3.db", "key4.db", "logins.json",
                    r"\.aws\credentials", ".git-credentials", ".netrc", r"\config\sam", r"\config\security",
                    "hklm\\sam", "hklm\\security", "hklm:\\sam", "hklm:\\security", "credential manager",
                    r"\microsoft\vault", "ntds.dit")
SYSTEM_PATHS = ("c:\\windows", "c:\\program files", "c:\\programdata", "$env:windir", "$env:systemroot",
                "$env:programfiles", "${env:programfiles(x86)}", "${env:windir}", "${env:systemroot}",
                "${env:programfiles}", "$env:programdata", "${env:programdata}", "c:\\boot", "c:\\efi",
                "\\windows\\", "\\program files")
PERSISTENCE_PATHS = (r"\currentversion\run", r"\currentversion\runonce", r"\start menu\programs\startup",
                     r"\currentversion\winlogon", r"\currentversion\policies\explorer\run",
                     r"\currentversion\image file execution options", r"\session manager\bootexecute")
SECURITY_PATHS = ("enablelua", "consentpromptbehavioradmin", r"\windows defender", "disableantispyware",
                  "disablerealtimemonitoring", r"\firewallpolicy", "promptonsecuredesktop")
HKLM = ("hklm:", "hkey_local_machine", "registry::hkey_local_machine", "hklm\\", "registry::hklm")
HKCU = ("hkcu:", "hkey_current_user", "registry::hkey_current_user", "hkcu\\", "registry::hkcu")


def _norm(name: str | None) -> str:
    if not name:
        return ""
    base = ntpath.basename(name).lower()
    return base[:-4] if base.endswith(".exe") else base


def _looks_like_path(arg: str) -> bool:
    return bool(re.match(r"^([a-zA-Z]:|\\\\|\.{1,2}[\\/]|~|[\\/]|\$env:|\$home|hk(lm|cu|cr|u|cc):|registry::)", arg, re.I)) \
        or "\\" in arg or "/" in arg and not arg.startswith(("http://", "https://", "-"))


def pair_elements(cmd: dict[str, Any]) -> tuple[dict[str, Any], list[str], list[str]]:
    """Pair -Param tokens with their values.

    Returns (params, positional args, every argument value in order). For cmdlets the
    helper sends which parameters are switches, so `-Recurse src` keeps `src` as a
    path. For programs we can't know, so a parameter takes the next argument.
    """
    elements = cmd.get("elements") or []
    known = [k.lower() for k in cmd.get("known_params") or []]
    switches = {k.lower() for k in cmd.get("switches") or []}
    params: dict[str, Any] = {}
    positional: list[str] = []
    everything: list[str] = []
    i = 0
    while i < len(elements):
        el = elements[i]
        if "p" in el:
            name = (el.get("p") or "").lower()
            if el.get("v") is not None:
                params[name] = str(el["v"])
                everything.append(str(el["v"]))
            else:
                matches = [k for k in known if k.startswith(name)] if name else []
                is_switch = bool(matches) and any(m in switches for m in matches)
                nxt = elements[i + 1] if i + 1 < len(elements) else None
                if not is_switch and nxt is not None and "a" in nxt:
                    params[name] = str(nxt["a"])
                    everything.append(str(nxt["a"]))
                    i += 1
                else:
                    params[name] = True
        else:
            positional.append(str(el.get("a")))
            everything.append(str(el.get("a")))
        i += 1
    return params, positional, everything


class _Scorer:
    def __init__(self, folder: str | None, helper: PowerShellHelper, depth: int = 0):
        self.folder = PureWindowsPath(folder) if folder else None
        self.helper = helper
        self.depth = depth
        self.hits: dict[str, str] = {}  # factor -> first reason
        self.touches: list[str] = []
        self.signatures: dict[str, dict[str, Any]] = {}
        self.prev_targets: list[str] = []  # paths named earlier in the line (pipeline input)
        self.prev_recursive = False

    def hit(self, factor: str, reason: str) -> None:
        self.hits.setdefault(factor, reason)

    # ------------------------------------------------------------ paths

    def _inside(self, raw: str) -> bool | None:
        """True if the path is inside the workspace folder, False if outside, None if unknown."""
        if "$" in raw or "%" in raw or "*" in raw and "\\" not in raw:
            return None
        p = raw.strip("'\"")
        if p.startswith("~"):
            return False
        if self.folder is None:
            return None
        path = PureWindowsPath(p)
        if not path.is_absolute():
            if path.drive or path.root:  # "C:foo" or "\foo"
                return False
            path = self.folder / path
        parts: list[str] = []
        for part in path.parts:
            if part == "..":
                if len(parts) > 1:
                    parts.pop()
            elif part != ".":
                parts.append(part)
        resolved = PureWindowsPath(*parts) if parts else path
        try:
            return resolved.is_relative_to(self.folder) or str(resolved).lower().startswith(str(self.folder).lower() + "\\") \
                or str(resolved).lower() == str(self.folder).lower()
        except ValueError:
            return False

    @staticmethod
    def _targets(params: dict[str, Any], args: list[str], native: bool) -> list[str]:
        out = [str(v) for k, v in params.items() if k in PATH_PARAMS and isinstance(v, str)]
        for a in args:
            if a and not a.startswith("-") and _looks_like_path(a):
                out.append(a)
        if not out and args and not native and not args[0].startswith("-"):
            out.append(args[0])  # positional -Path
        return list(dict.fromkeys(out))

    # ------------------------------------------------------------ scoring

    def score_text(self, text: str) -> None:
        try:
            parsed = self.helper.parse(text)
        except HelperUnavailable as e:
            self.hit("helper_down", f"the PowerShell parser is not available ({e}); scored high")
            return
        if not parsed.get("ok"):
            errs = "; ".join(parsed.get("errors") or [])[:200]
            self.hit("unparseable", f"PowerShell can't parse it: {errs}")
        all_text = text.lower()

        types = {t.lower() for t in parsed.get("types") or []}
        members = parsed.get("members") or []
        names = [(_norm(c.get("name")), _norm(c.get("resolved")), c) for c in parsed.get("commands") or []]
        all_names = {n for pair in names for n in pair[:2] if n}

        downloads = bool(all_names & DOWNLOAD) or types & WEB_CLIENT_TYPES and any(
            (m.get("member") or "").lower() in DOWNLOAD_MEMBERS for m in members)
        if downloads:
            self.hit("download", "downloads from the internet")

        for m in members:
            member = (m.get("member") or "").lower()
            target = (m.get("target") or "").lower()
            if member == "frombase64string":
                self.hit("encoded_command", "decodes base64 (hidden content)")
            if member in EXEC_MEMBERS or "executioncontext" in target and member.startswith("invoke"):
                self.hit("string_execution", f"runs code through {m.get('member')}")
            if member == "create" and "scriptblock" in target:
                self.hit("string_execution", "builds code from a string ([ScriptBlock]::Create)")
            if member in ("load", "loadfile", "loadfrom", "unsafeloadfrom") and "assembly" in target:
                self.hit("assembly_load", "loads a .NET assembly into memory")
            if member in DOWNLOAD_MEMBERS:
                self.hit("download", f"downloads with .NET ({m.get('member')})")
                downloads = True
            if member in ("invoke", "invokemember") and ("gettype" in target or "reflection" in target):
                self.hit("dynamic_invoke", "calls methods through reflection")
        for t in types:
            if t in NETWORK_LISTENER_TYPES:
                self.hit("network_listener", f"opens network sockets ({t})")
            if "reflection.assembly" in t:
                self.hit("assembly_load", "uses reflection to load code")
            if "runtime.interopservices" in t or t.endswith("marshal"):
                self.hit("assembly_load", "uses native memory interop")

        executes = False
        for name, resolved, cmd in names:
            executes |= self._score_command(name, resolved, cmd)

        if downloads and (executes or "iex" in all_text or "invoke-expression" in all_text):
            self.hit("download_then_run", "downloads something and runs it")

        for r in parsed.get("redirects") or []:
            self._write_target(str(r.get("target") or ""), "redirects output to")

    def _score_command(self, name: str, resolved: str, cmd: dict[str, Any]) -> bool:
        """Score one command. Returns True if it runs other code."""
        n = {name, resolved} - {""}
        params, args, every = pair_elements(cmd)
        native = cmd.get("type") in ("Application", "unknown")
        low_args = [a.lower() for a in every]
        joined = " ".join([*low_args, *(k for k in params)])
        text = (cmd.get("text") or "").lower()
        runs_code = False
        matched = False

        if cmd.get("dynamic"):
            self.hit("dynamic_invoke", f"runs something only known at run time: `{cmd.get('text')}`")
            return True

        if n & {"start-process", "saps", "start"}:
            matched = True
            verb = str(params.get("verb") or "").lower()
            if verb == "runas" or "runas" in low_args:
                self.hit("elevation", "asks for administrator rights (-Verb RunAs)")
            if params.get("windowstyle") and str(params["windowstyle"]).lower() == "hidden":
                self.hit("hidden_window", "starts a hidden window")
            runs_code = True
            fp = params.get("filepath")
            program = fp if isinstance(fp, str) else (args[0] if args else "")
            if program:
                rest = args if isinstance(fp, str) else args[1:]
                argl = params.get("argumentlist")
                if isinstance(argl, str):
                    # '-enc','AAA' -> -enc AAA
                    rest = [*rest, *(a.strip("'\"") for a in re.split(r"'\s*,\s*'|\"\s*,\s*\"|,", argl))]
                self._score_inner(" ".join([program, *rest]), "started process")
        if n & {"runas", "sudo", "gsudo"}:
            matched = True
            self.hit("elevation", "runs as administrator")
            runs_code = True

        if n & ALIAS_DEFINE:
            matched = True
            self.hit("dynamic_invoke", "defines an alias, so later command names can't be trusted")
        if n & EXEC_STRING:
            matched = True
            self.hit("string_execution", f"runs code from a string ({resolved or name})")
            runs_code = True
        if n & RUNNERS:
            matched = True
            runs_code = True
        if cmd.get("invocation") in ("Ampersand", "Dot") and _looks_like_path(cmd.get("first") or ""):
            runs_code = True

        if n & NESTED_SHELLS:
            matched = True
            self._nested_shell(name or resolved, cmd, params, args)
            runs_code = True
        if n & LOLBINS:
            matched = True
            self.hit("lolbin", f"uses {resolved or name}, a Windows tool often abused to run code")
            if "certutil" in n and ("-urlcache" in joined or "-decode" in joined):
                self.hit("download", "certutil download or decode")
            runs_code = True

        if n & PERSISTENCE or ("sc" in n and any(a in ("create", "config") for a in low_args)) or "wmic" in n:
            matched = True
            self.hit("persistence", f"makes something start automatically ({resolved or name})")
        if n & SECURITY:
            matched = True
            if "netsh" in n and not any(k in joined for k in ("firewall", "advfirewall", "portproxy", "wlan export")):
                self.hit("nested_shell", "runs netsh")
            else:
                self.hit("security_settings", f"changes security settings ({resolved or name})")
        if "set-executionpolicy" in n:
            matched = True
            scope = str(params.get("scope") or "").lower()
            if scope == "process":
                self.hit("execution_policy_process", "changes the execution policy for this process only")
            else:
                self.hit("execution_policy", "changes the PowerShell execution policy")
        if n & CREDENTIAL_TOOLS or ("reg" in n and any(k in joined for k in ("hklm\\sam", "hklm\\security", "hklm\\system"))
                                    and "save" in low_args):
            matched = True
            self.hit("credentials", f"touches stored credentials ({resolved or name})")
        if n & ACCOUNTS:
            if "net" in n or "net1" in n:
                if low_args and low_args[0] in ("user", "localgroup", "group") and ("/add" in low_args or "/active:yes" in low_args):
                    self.hit("accounts", "creates a user or changes group membership")
                elif low_args and low_args[0] in ("use", "share"):
                    self.hit("upload", "maps a network share")
            else:
                self.hit("accounts", f"changes user accounts ({resolved or name})")
            matched = True
        if n & DESTRUCTIVE:
            matched = True
            if "cipher" in n and not any(a.startswith("/w") for a in low_args):
                pass
            elif "fsutil" in n and not any(a in ("usn", "file", "setzerodata") for a in low_args):
                pass
            elif "vssadmin" in n and not any(a in ("delete", "resize") for a in low_args):
                pass
            else:
                self.hit("destructive_system", f"can destroy data or logs ({resolved or name})")
        if n & SHUTDOWN:
            matched = True
            self.hit("shutdown", "shuts down or restarts the PC")
        if n & STOP:
            matched = True
            targets = " ".join([*low_args, *(str(v).lower() for v in params.values() if v)])
            if any(p in targets for p in CRITICAL_PROCESSES):
                self.hit("stop_critical_process", "stops a critical Windows process")
            else:
                self.hit("stop_process", "stops a process or service")
        if n & PACKAGE or ("python" in n or "py" in n) and "pip" in low_args:
            if any(a in ("install", "add", "i", "update", "upgrade") for a in low_args) or n & {"install-module", "install-package", "install-script"}:
                matched = True
                self.hit("package_install", "installs packages from the internet")
        if n & INTERPRETERS and low_args not in ([], ["--version"]) and params.get("m") not in ("pytest", "unittest", "pip"):
            self.hit("runs_code", f"runs code that this check can't look into ({resolved or name})")
        if n & UPLOAD_TOOLS:
            matched = True
            self.hit("upload", f"sends data out ({resolved or name})")
        if n & {"invoke-webrequest", "invoke-restmethod", "curl", "wget"}:
            matched = True
            method = str(params.get("method") or "get").lower()
            if method in ("post", "put", "patch") or "infile" in params or "body" in params:
                self.hit("upload", "sends data to a web server")
            if "outfile" in params:
                self._write_target(str(params["outfile"]), "saves a download to")
        if "git" in n and low_args[:1] == ["push"]:
            matched = True
            if any(a in ("--force", "-f", "--force-with-lease", "--mirror", "--delete", "-d") for a in low_args) or any(a.startswith("+") for a in low_args[1:]):
                self.hit("git_force_push", "force-pushes or deletes on a git remote")
            else:
                self.hit("git_push", "pushes to a git remote")

        # Registry, files and paths.
        targets = self._targets(params, args, native)
        is_delete = bool(n & DELETE or n & {"rd", "rmdir", "del", "erase", "rm"})
        is_write = bool(n & WRITE)
        if not targets and (is_delete or is_write):
            targets = self.prev_targets or ["."]  # piped input: the paths named before it
        low_targets = [t.lower() for t in targets]
        for t in low_targets:
            if any(k in t for k in CREDENTIAL_PATHS):
                self.hit("credentials", f"touches credentials or browser data ({t})")
        reg_write = bool(n & REGISTRY_SET) or ("reg" in n and low_args[:1] and low_args[0] in ("add", "delete", "import", "load", "restore", "copy"))
        reg_targets = [t for t in [*low_targets, *low_args] if t.startswith(HKLM + HKCU + ("hkcr", "hku", "registry::"))]
        if reg_write and reg_targets:
            matched = True
            for t in reg_targets:
                self.touches.append(t)
                if any(k in t for k in PERSISTENCE_PATHS):
                    self.hit("persistence", f"writes an auto-start registry key ({t})")
                if any(k in t or k in joined for k in SECURITY_PATHS):
                    self.hit("security_settings", f"changes a security registry setting ({t})")
                if t.startswith(HKLM) or t.startswith(("hkcr", "hku")):
                    self.hit("registry_machine", f"changes machine-wide registry ({t})")
                else:
                    self.hit("registry_user", f"changes the user registry ({t})")
        elif is_delete:
            matched = True
            recursive = self.prev_recursive or any(k in params for k in ("recurse", "r", "rec")) \
                or any(a in ("/s", "-r", "-rf", "-recurse") for a in low_args)
            outside = False
            for t in targets:
                outside |= not self._delete_target(t)
            if recursive:
                self.hit("recursive_delete_outside" if outside else "recursive_delete",
                         "deletes whole folders" + (" outside the workspace folder" if outside else ""))
        elif is_write:
            matched = True
            for t in targets:
                self._write_target(t, "writes to")
        for t in low_targets:
            if any(k in t for k in PERSISTENCE_PATHS):
                self.hit("persistence", f"touches an auto-start location ({t})")

        if not matched and not cmd.get("dynamic"):
            self._unknown_or_program(name, resolved, cmd)
        if targets:
            self.prev_targets = targets
        self.prev_recursive = self.prev_recursive or "recurse" in params
        return runs_code

    def _delete_target(self, raw: str) -> bool:
        """Returns True if the target is inside the workspace folder."""
        self.touches.append(raw)
        low = raw.lower()
        if any(low.startswith(s) for s in SYSTEM_PATHS):
            self.hit("system_path_write", f"deletes in a system folder ({raw})")
        inside = self._inside(raw)
        if inside:
            self.hit("delete_inside", f"deletes inside the workspace folder ({raw})")
        else:
            where = "outside the workspace folder" if inside is False else "in a place that can't be worked out"
            self.hit("delete_outside", f"deletes {where} ({raw})")
        return bool(inside)

    def _write_target(self, raw: str, verb: str) -> None:
        self.touches.append(raw)
        low = raw.lower()
        if low in ("$null", "null", "nul"):
            return
        if any(low.startswith(s) for s in SYSTEM_PATHS):
            self.hit("system_path_write", f"{verb} a system folder ({raw})")
        if any(k in low for k in PERSISTENCE_PATHS):
            self.hit("persistence", f"{verb} an auto-start location ({raw})")
        inside = self._inside(raw)
        if inside:
            self.hit("write_inside", f"{verb} the workspace folder ({raw})")
        else:
            where = "outside the workspace folder" if inside is False else "a place that can't be worked out"
            self.hit("write_outside", f"{verb} {where} ({raw})")

    def _nested_shell(self, name: str, cmd: dict[str, Any], params: dict[str, Any], args: list[str]) -> None:
        shell = _norm(name)
        if shell in ("powershell", "pwsh", "powershell_ise"):
            for key, value in params.items():
                if key and "encodedcommand".startswith(key) or key in ("ec", "enc", "e", "en"):
                    self.hit("encoded_command", "runs a base64-encoded PowerShell command")
                    payload = value if isinstance(value, str) else (args[0] if args else "")
                    self._score_inner(_decode_ps(str(payload)), "encoded command")
                    return
                if key in ("windowstyle", "w", "win", "wi") and str(value).lower().startswith("h"):
                    self.hit("hidden_window", "starts PowerShell hidden")
                if key in ("executionpolicy", "ep", "ex", "exec") and str(value).lower() in ("bypass", "unrestricted"):
                    self.hit("hidden_window", "starts PowerShell with the execution policy bypassed")
            inner = None
            for key, value in params.items():
                if key and "command".startswith(key):
                    inner = value if isinstance(value, str) else " ".join(args)
            if inner is None and "file" not in params and args:
                inner = " ".join(args)
            self.hit("nested_shell", "starts another PowerShell")
            if inner:
                self._score_inner(str(inner).strip("'\""), "inner PowerShell command")
            return
        if shell == "cmd":
            self.hit("nested_shell", "starts cmd.exe")
            rest = " ".join(str(e.get("a") if "a" in e else "-" + str(e.get("p"))) for e in cmd.get("elements") or [])
            m = re.search(r"/[ck]\s*(.*)", rest, re.I | re.S)
            if m:
                self._score_inner(_cmd_to_ps(m.group(1)), "cmd command")
            return
        self.hit("nested_shell", f"starts another shell ({shell})")

    def _score_inner(self, text: str, what: str) -> None:
        if self.depth >= 2 or not text.strip():
            if text.strip():
                self.hit("unparseable", f"{what} is nested too deep to check")
            return
        inner = _Scorer(str(self.folder) if self.folder else None, self.helper, self.depth + 1)
        inner.score_text(text)
        for f, r in inner.hits.items():
            self.hit(f, f"{r} (inside {what})")
        self.touches += inner.touches

    def _unknown_or_program(self, name: str, resolved: str, cmd: dict[str, Any]) -> None:
        if any(name.startswith(v) or resolved.startswith(v) for v in SAFE_VERBS):
            return
        ctype = cmd.get("type")
        if ctype in ("Cmdlet", "Function", "Alias", "Filter", "ExternalScript") and ctype != "ExternalScript":
            return
        path = cmd.get("path")
        if ctype == "Application" and path:
            sig = self._signature(path)
            if sig.get("status") != "Valid":
                self.hit("unsigned_program", f"{ntpath.basename(path)} is not signed ({sig.get('status')})")
            return
        if ctype == "ExternalScript":
            self.hit("unknown_command", f"runs a script file ({cmd.get('text')})")
            return
        label = cmd.get("name") or cmd.get("first") or "?"
        if _looks_like_path(label):
            self.hit("program_not_found", f"runs a program by path that can't be checked ({label})")
        else:
            self.hit("unknown_command", f"unknown command {label!r}")

    def _signature(self, path: str) -> dict[str, Any]:
        if path not in self.signatures:
            try:
                self.signatures[path] = self.helper.signature(path)
            except HelperUnavailable:
                self.signatures[path] = {"status": "Unknown"}
        return self.signatures[path]


def _decode_ps(payload: str) -> str:
    try:
        return base64.b64decode(payload.strip("'\""), validate=False).decode("utf-16-le", errors="replace")
    except (ValueError, base64.binascii.Error):
        return ""


def _cmd_to_ps(text: str) -> str:
    """Rough cmd.exe -> PowerShell for scoring: split on & && || and keep each part."""
    text = text.strip().strip('"')
    parts = re.split(r"\s*(?:&&|\|\||&)\s*", text)
    return "; ".join(p for p in parts if p)


def score_command(command: str, folder: str | None = None, helper: PowerShellHelper | None = None) -> RiskResult:
    """Score a PowerShell command. `folder` is the workspace folder it runs in."""
    s = _Scorer(folder, helper or shared_helper())
    s.score_text(command)
    weights = sorted((WEIGHTS[f] for f in s.hits), reverse=True)
    score = 0 if not weights else min(100, weights[0] + sum(weights[1:]) // 3)
    factors = list(s.hits)
    return RiskResult(
        command=command,
        score=score,
        level=level_of(score),
        reasons=list(s.hits.values()),
        factors=factors,
        touches=list(dict.fromkeys(s.touches)),
        can_undo=not (set(factors) & IRREVERSIBLE),
        parsed="unparseable" not in s.hits and "helper_down" not in s.hits,
    )
