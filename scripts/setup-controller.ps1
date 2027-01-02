param()

$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
[System.Windows.Forms.Application]::EnableVisualStyles()

$projectRoot = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$envPath = Join-Path $projectRoot '.env'
$startPath = Join-Path $projectRoot 'start.bat'
$lanPath = Join-Path $projectRoot 'configure_lan_access.ps1'

function Get-Python312Version {
    $candidates = @()
    if ($env:LOCALAPPDATA) { $candidates += Join-Path $env:LOCALAPPDATA 'Programs\Python\Python312\python.exe' }
    if ($env:ProgramFiles) { $candidates += Join-Path $env:ProgramFiles 'Python312\python.exe' }
    $candidates += 'python'
    foreach ($candidate in $candidates) {
        try {
            $version = & $candidate -I -c 'import sys; print(sys.version.split()[0]) if sys.version_info[:2] == (3,12) and sys.maxsize > 2**32 else sys.exit(1)' 2>$null
            if ($LASTEXITCODE -eq 0 -and $version) { return $version }
        } catch { }
    }
}

function Get-OptionalChecks {
    $t3 = [IO.File]::Exists($env:T3CODE_CLI_PATH) -or [IO.File]::Exists("$HOME\.t3\bin\t3.cmd") -or
        (Get-Command t3 -CommandType Application -ErrorAction SilentlyContinue)
    $lark = (Get-Command lark-cli.exe -CommandType Application -ErrorAction SilentlyContinue) -or
        [IO.File]::Exists("$env:APPDATA\npm\node_modules\@larksuite\cli\bin\lark-cli.exe")
    $parent = [IO.Directory]::GetParent($projectRoot)
    $workspace = ($null -ne $parent) -and [IO.Directory]::Exists((Join-Path $parent.FullName 'Workspace'))
    while ($parent -and -not $workspace) {
        $workspace = $parent.Name -eq 'Workspace'
        $parent = $parent.Parent
    }
    if ($t3) { 'T3 命令行　已就绪' } else { 'T3 命令行　未检测到，普通任务可照常使用' }
    if ($workspace) { 'Workspace　已就绪' } else { 'Workspace　未找到，建议在 SpiderFly 同级创建 Workspace 目录' }
    if ($lark) { '飞书 CLI　已就绪' } else { '飞书 CLI　未安装（可选，已跳过）' }
}

function Set-EnvValues([hashtable]$Values) {
    $lines = New-Object 'System.Collections.Generic.List[string]'
    if (Test-Path -LiteralPath $envPath) {
        foreach ($line in Get-Content -LiteralPath $envPath -Encoding UTF8) { [void]$lines.Add([string]$line) }
    }
    # An explicit blank is a configuration choice too. Never replace either T3 key.
    if (-not ($lines -match '^\s*SPIDERFLY_T3_(ENVIRONMENT_ID|REMOTE_HOST)\s*=')) {
        $lines.Add('SPIDERFLY_T3_ENVIRONMENT_ID=local')
    }
    foreach ($name in $Values.Keys) {
        $replaced = $false
        for ($index = 0; $index -lt $lines.Count; $index++) {
            if ($lines[$index] -match ('^\s*' + [regex]::Escape($name) + '\s*=')) {
                $lines[$index] = "$name=$($Values[$name])"
                $replaced = $true
            }
        }
        if (-not $replaced) { $lines.Add("$name=$($Values[$name])") }
    }
    if (Test-Path -LiteralPath $envPath) {
        Copy-Item -LiteralPath $envPath -Destination ($envPath + '.before-setup-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
    }
    [System.IO.File]::WriteAllLines($envPath, $lines, [System.Text.UTF8Encoding]::new($false))
}

$form = [System.Windows.Forms.Form]::new()
$form.Text = '配置并启动 SpiderFly 主控'
$form.ClientSize = [System.Drawing.Size]::new(560, 540)
$form.StartPosition = 'CenterScreen'
$form.FormBorderStyle = 'FixedDialog'
$form.MaximizeBox = $false
$form.BackColor = [System.Drawing.Color]::White
$form.Font = [System.Drawing.Font]::new('Microsoft YaHei UI', 9)

$title = [System.Windows.Forms.Label]::new(); $title.Text = '配置并启动主控'; $title.Font = [System.Drawing.Font]::new('Microsoft YaHei UI', 17, [System.Drawing.FontStyle]::Bold); $title.ForeColor = [System.Drawing.ColorTranslator]::FromHtml('#221814'); $title.SetBounds(28, 24, 500, 34)
$intro = [System.Windows.Forms.Label]::new(); $intro.Text = "检测 Python 后，程序会创建 SpiderFly 独立运行环境并安装项目依赖。`r`n首次准备可能需要几分钟，以后直接启动即可。"; $intro.ForeColor = [System.Drawing.ColorTranslator]::FromHtml('#656d65'); $intro.SetBounds(30, 66, 500, 48)
$checksTitle = [System.Windows.Forms.Label]::new(); $checksTitle.Text = '开箱环境自检'; $checksTitle.SetBounds(30, 120, 500, 22)
$pythonState = [System.Windows.Forms.Label]::new(); $pythonState.SetBounds(30, 146, 500, 24)
$optionalState = [System.Windows.Forms.Label]::new(); $optionalState.ForeColor = $intro.ForeColor; $optionalState.SetBounds(30, 170, 500, 80)
$portLabel = [System.Windows.Forms.Label]::new(); $portLabel.Text = '访问端口'; $portLabel.SetBounds(30, 266, 120, 22)
$port = [System.Windows.Forms.TextBox]::new(); $port.Text = '8383'; $port.SetBounds(30, 290, 500, 34)
$lan = [System.Windows.Forms.CheckBox]::new(); $lan.Text = '允许局域网其他电脑访问'; $lan.Checked = $true; $lan.SetBounds(30, 344, 500, 28)
$hint = [System.Windows.Forms.Label]::new(); $hint.Text = '勾选后会为当前端口创建 Windows 防火墙入站规则。'; $hint.ForeColor = [System.Drawing.ColorTranslator]::FromHtml('#757a75'); $hint.SetBounds(52, 374, 475, 36)
$status = [System.Windows.Forms.Label]::new(); $status.Text = '准备就绪。'; $status.ForeColor = [System.Drawing.ColorTranslator]::FromHtml('#656d65'); $status.SetBounds(30, 426, 500, 30)
$pythonButton = [System.Windows.Forms.Button]::new(); $pythonButton.Text = '下载 Python 3.12'; $pythonButton.SetBounds(30, 474, 150, 38); $pythonButton.FlatStyle = 'Flat'; $pythonButton.FlatAppearance.BorderColor = [System.Drawing.ColorTranslator]::FromHtml('#dfe3df'); $pythonButton.BackColor = [System.Drawing.Color]::White
$install = [System.Windows.Forms.Button]::new(); $install.Text = '准备环境并启动'; $install.SetBounds(360, 474, 170, 38); $install.FlatStyle = 'Flat'; $install.FlatAppearance.BorderSize = 0; $install.BackColor = [System.Drawing.ColorTranslator]::FromHtml('#009139'); $install.ForeColor = [System.Drawing.Color]::White

$refresh = {
    try {
        $optionalState.Text = (Get-OptionalChecks) -join "`r`n"
    } catch {
        $optionalState.Text = '可选环境检查已跳过，普通任务可照常使用'
    }
    $version = Get-Python312Version
    if ($version) {
        $pythonState.Text = "✓ Python $version（64 位）已就绪"
        $pythonState.ForeColor = [System.Drawing.ColorTranslator]::FromHtml('#007a31')
        $pythonButton.Text = 'Python 已就绪'
        $pythonButton.Enabled = $false
        $install.Enabled = $true
    } else {
        $pythonState.Text = '× 未检测到 Python 3.12，请先下载安装并勾选“Add Python to PATH”'
        $pythonState.ForeColor = [System.Drawing.ColorTranslator]::FromHtml('#c34f3a')
        $pythonButton.Text = '下载 Python 3.12'
        $pythonButton.Enabled = $true
        $install.Enabled = $false
    }
}
$pythonButton.Add_Click({ Start-Process 'https://www.python.org/downloads/release/python-31210/' })
$install.Add_Click({
    $parsedPort = 0
    if (-not [int]::TryParse($port.Text.Trim(), [ref]$parsedPort) -or $parsedPort -lt 1 -or $parsedPort -gt 65535) {
        [System.Windows.Forms.MessageBox]::Show('端口必须是 1 到 65535 之间的数字。', '请检查端口', 'OK', 'Warning') | Out-Null; return
    }
    try {
        $install.Enabled = $false; $status.Text = '正在保存配置…'; [System.Windows.Forms.Application]::DoEvents()
        Set-EnvValues @{ SPIDERFLY_PORT = $parsedPort; SPIDERFLY_HOST = $(if ($lan.Checked) { '0.0.0.0' } else { '127.0.0.1' }) }
        if ($lan.Checked) {
            $status.Text = '请在 Windows 提示中允许管理员权限…'; [System.Windows.Forms.Application]::DoEvents()
            $process = Start-Process powershell.exe -Verb RunAs -Wait -PassThru -ArgumentList @('-NoProfile','-ExecutionPolicy','Bypass','-File',('"' + $lanPath + '"'),'-Port',$parsedPort)
            if ($process.ExitCode -ne 0) { throw '局域网访问配置未完成；可以取消勾选后仅在本机使用，或重新尝试。' }
        }
        $status.Text = '正在启动，随后会自动打开浏览器…'; [System.Windows.Forms.Application]::DoEvents()
        Start-Process cmd.exe -WorkingDirectory $projectRoot -ArgumentList @('/k', ('"' + $startPath + '"'))
        $form.Close()
    } catch {
        $status.Text = '未完成：' + $_.Exception.Message; $status.ForeColor = [System.Drawing.ColorTranslator]::FromHtml('#c34f3a'); $install.Enabled = $true
    }
})

$form.Controls.AddRange(@($title,$intro,$checksTitle,$pythonState,$optionalState,$portLabel,$port,$lan,$hint,$status,$pythonButton,$install))
& $refresh
[void]$form.ShowDialog()
