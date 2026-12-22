# CitrusDesk PowerShell parser helper.
# Runs as one long-lived process (powershell.exe -NoProfile -NonInteractive -File ps_helper.ps1).
# Reads one JSON request per line on stdin, writes one JSON reply per line on stdout.
# It only PARSES commands with PowerShell's own parser; it never runs them.
#   {"id": 1, "op": "parse", "command": "..."}
#   {"id": 2, "op": "signature", "path": "C:\\...\\tool.exe"}
#   {"id": 3, "op": "ping"}
$ErrorActionPreference = 'Stop'
# Load the core modules the helper needs, then stop autoloading: resolving a name
# like Set-MpPreference must not load (and so run) that module's code.
Import-Module Microsoft.PowerShell.Utility, Microsoft.PowerShell.Management, Microsoft.PowerShell.Security
$PSModuleAutoLoadingPreference = 'None'
$utf8 = New-Object System.Text.UTF8Encoding $false
[Console]::InputEncoding = $utf8
[Console]::OutputEncoding = $utf8

function Get-ElementValue($el) {
    if ($el -is [System.Management.Automation.Language.StringConstantExpressionAst]) { return $el.Value }
    if ($el -is [System.Management.Automation.Language.ConstantExpressionAst]) { return [string]$el.Value }
    return $el.Extent.Text
}

function Resolve-Name([string]$name) {
    $info = @{ name = $name; resolved = $name; type = 'unknown'; path = $null; switches = @(); params = @() }
    if (-not $name) { return $info }
    $seen = @{}
    $current = $name
    for ($i = 0; $i -lt 5; $i++) {
        $cmd = Get-Command -Name $current -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($null -eq $cmd) { break }
        $info.type = [string]$cmd.CommandType
        if ($cmd.CommandType -eq 'Alias') {
            if ($seen.ContainsKey($cmd.Definition)) { break }
            $seen[$cmd.Definition] = $true
            $current = $cmd.Definition
            $info.resolved = $current
            continue
        }
        $info.resolved = $cmd.Name
        if ($cmd.CommandType -eq 'Application') { $info.path = $cmd.Source }
        if ($cmd.Parameters) {
            foreach ($p in $cmd.Parameters.Values) {
                $names = @($p.Name) + @($p.Aliases)
                $info.params += $names
                if ($p.SwitchParameter) { $info.switches += $names }
            }
        }
        break
    }
    return $info
}

function Parse-Command([string]$text) {
    $tokens = $null; $errors = $null
    $ast = [System.Management.Automation.Language.Parser]::ParseInput($text, [ref]$tokens, [ref]$errors)
    $commands = @()
    foreach ($c in $ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.CommandAst] }, $true)) {
        $name = $c.GetCommandName()
        $first = $c.CommandElements[0]
        $dynamic = ($null -eq $name)
        $info = Resolve-Name $name
        # Elements in order: parameters ({p, v} where v is set only for -Name:value)
        # and arguments ({a}). Python pairs parameters with their values.
        $elements = @()
        for ($k = 1; $k -lt $c.CommandElements.Count; $k++) {
            $el = $c.CommandElements[$k]
            if ($el -is [System.Management.Automation.Language.CommandParameterAst]) {
                $value = $null
                if ($null -ne $el.Argument) { $value = Get-ElementValue $el.Argument }
                $elements += @{ p = $el.ParameterName; v = $value }
            } else {
                $elements += @{ a = (Get-ElementValue $el) }
            }
        }
        $commands += @{
            name = $name; resolved = $info.resolved; type = $info.type; path = $info.path
            switches = $info.switches; known_params = $info.params
            dynamic = $dynamic; invocation = [string]$c.InvocationOperator
            elements = $elements; text = $c.Extent.Text
            first = $first.Extent.Text
        }
    }
    $members = @()
    foreach ($m in $ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.InvokeMemberExpressionAst] }, $true)) {
        $members += @{ target = $m.Expression.Extent.Text; member = $m.Member.Extent.Text; static = $m.Static; text = $m.Extent.Text }
    }
    $types = @()
    foreach ($t in $ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.TypeExpressionAst] -or $n -is [System.Management.Automation.Language.TypeConstraintAst] }, $true)) {
        $types += $t.TypeName.FullName
    }
    $redirects = @()
    foreach ($r in $ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.FileRedirectionAst] }, $true)) {
        $redirects += @{ target = (Get-ElementValue $r.Location); append = $r.Append }
    }
    $statements = @($ast.EndBlock.Statements).Count
    return @{
        ok = ($errors.Count -eq 0)
        errors = @($errors | ForEach-Object { $_.Message })
        commands = $commands; members = $members; types = $types; redirects = $redirects
        statements = $statements
    }
}

function Get-Signature([string]$path) {
    $sig = Get-AuthenticodeSignature -LiteralPath $path
    $subject = $null
    if ($sig.SignerCertificate) { $subject = $sig.SignerCertificate.Subject }
    return @{ status = [string]$sig.Status; subject = $subject; os_binary = [bool]$sig.IsOSBinary }
}

while ($true) {
    $line = [Console]::In.ReadLine()
    if ($null -eq $line) { break }
    $reply = @{}
    try {
        $req = $line | ConvertFrom-Json
        $reply.id = $req.id
        switch ($req.op) {
            'parse' { $reply.result = Parse-Command $req.command }
            'signature' { $reply.result = Get-Signature $req.path }
            'ping' { $reply.result = @{ pong = $true; version = $PSVersionTable.PSVersion.ToString() } }
            default { $reply.error = "unknown op: $($req.op)" }
        }
    } catch {
        $reply.error = $_.Exception.Message
    }
    [Console]::Out.WriteLine((ConvertTo-Json $reply -Depth 8 -Compress))
    [Console]::Out.Flush()
}
