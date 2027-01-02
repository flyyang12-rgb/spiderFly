[CmdletBinding()]
param(
    [string]$OutputDir = (Join-Path ([IO.Path]::GetTempPath()) ('SpiderFly-share-' + [IO.Path]::GetRandomFileName())),
    [string]$ObsidianPath,
    [string]$Commit = 'HEAD',
    [switch]$Zip
)

$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.IO.Compression.FileSystem
$project = (Get-Item -LiteralPath $PSScriptRoot).Parent.FullName
$sources = @($project)
$output = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($OutputDir)
if (-not $PSBoundParameters.ContainsKey('ObsidianPath')) {
    $sibling = Join-Path (Split-Path -Parent $project) 'Obsidian'
    if (Test-Path -LiteralPath $sibling -PathType Container) { $ObsidianPath = $sibling }
}
if ($ObsidianPath) {
    $vault = Get-Item -LiteralPath $ObsidianPath -Force
    if (-not $vault.PSIsContainer -or ($vault.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw '请指定 Obsidian 的实际目录。'
    }
    $ObsidianPath = $vault.FullName
    $sources += $ObsidianPath.TrimEnd('\','/')
}

# Stage beside the destination. Never copy into a source tree or follow a junction back to it.
for ($dir = [IO.DirectoryInfo]::new($output); $dir; $dir = $dir.Parent) {
    if ($dir.FullName.TrimEnd('\','/') -in $sources -or
        ($dir.Exists -and ($dir.Attributes -band [IO.FileAttributes]::ReparsePoint))) {
        throw '输出目录必须在 SpiderFly 和 Obsidian 之外，请使用实际路径。'
    }
}
$destination = Join-Path $output '自动化工具箱'
if ((Test-Path -LiteralPath $destination) -or (Test-Path -LiteralPath "$destination.zip")) {
    throw '输出目录已包含同名工具箱或 ZIP，请另选输出目录。'
}

function Test-PrivateItem([IO.FileSystemInfo]$Item) {
    $name = $Item.Name
    return ($name -in @('.git', '.venv', 'venv', 'node_modules', '本机凭据', 'data', '.env', 'credentials.json', '.claude') -or
        ($name -like '.env.*' -and $name -ne '.env.example') -or
        $name -match '\.(dpapi|credential\.xml|db|sqlite3?|pem|key|pfx)$' -or
        $name -match '\.(db|sqlite3?)-(wal|shm|journal)$' -or
        ($Item.Attributes -band [IO.FileAttributes]::ReparsePoint))
}

function Export-Commit([string]$Repository, [string]$Revision, [string]$Target) {
    $prefix = git -C $Repository rev-parse --show-prefix
    if ($LASTEXITCODE -ne 0 -or $prefix) { throw "请在 Git 仓库根目录导出 $Repository" }
    $hash = git -C $Repository rev-parse --verify --end-of-options "$Revision^{commit}"
    if ($LASTEXITCODE -ne 0) { throw "无法定位提交 $Revision" }
    $archive = "$Target.zip"
    git -C $Repository archive --format=zip "--output=$archive" $hash
    if ($LASTEXITCODE -ne 0) { throw "Git 导出失败 $Repository" }
    [IO.Compression.ZipFile]::ExtractToDirectory($archive, $Target, [Text.Encoding]::UTF8)
    Remove-Item -LiteralPath $archive
    Write-Output "$(Split-Path -Leaf $Target)  $hash"
}

function Copy-Vault([string]$Source, [string]$Target) {
    [void][IO.Directory]::CreateDirectory($Target)
    foreach ($item in Get-ChildItem -LiteralPath $Source -Force) {
        if ((Test-PrivateItem $item) -or $item.Name -in @('.obsidian', '.trash', '__pycache__')) { continue }
        $to = Join-Path $Target $item.Name
        if ($item.PSIsContainer) { Copy-Vault $item.FullName $to }
        else { Copy-Item -LiteralPath $item.FullName -Destination $to }
    }
}

function Write-GuideFile([string]$Path, [string]$Text) {
    [IO.File]::WriteAllText($Path, $Text + [Environment]::NewLine, [Text.UTF8Encoding]::new($false))
}

$stage = Join-Path $output ('.bundle-' + [guid]::NewGuid().ToString('N'))
$bundle = Join-Path $stage '自动化工具箱'
[void][IO.Directory]::CreateDirectory($bundle)
try {
    Export-Commit $project $Commit (Join-Path $bundle 'SpiderFly')
    if ($ObsidianPath) {
        $target = Join-Path $bundle 'Obsidian'
        if (Test-Path -LiteralPath (Join-Path $ObsidianPath '.git')) {
            Export-Commit $ObsidianPath 'HEAD' $target
        } else {
            Copy-Vault $ObsidianPath $target
        }
    }

    [void][IO.Directory]::CreateDirectory((Join-Path $bundle 'Workspace'))
    $mainDiagram = Join-Path $bundle 'SpiderFly\00_新手上手流程图.png'
    if (Test-Path -LiteralPath $mainDiagram -PathType Leaf) {
        Copy-Item -LiteralPath $mainDiagram -Destination (Join-Path $bundle '00_新手上手流程图.png')
    }
    $guideAssets = Join-Path $bundle 'SpiderFly\scripts\share_bundle'
    if (Test-Path -LiteralPath $guideAssets -PathType Container) {
        foreach ($asset in Get-ChildItem -LiteralPath $guideAssets -File) {
            Copy-Item -LiteralPath $asset.FullName -Destination (Join-Path $bundle $asset.Name)
        }
    }
    if (-not (Test-Path -LiteralPath (Join-Path $bundle '开始使用.md'))) {
        Write-GuideFile (Join-Path $bundle '开始使用.md') @'
# 新手上手指南（零基础照着点就行）

1. **解压放好**。完整解压到固定位置，保持 SpiderFly、Obsidian 和 Workspace 在同一级。
2. **双击启动主控**。双击 SpiderFly\安装并启动主控.bat，确认 64 位 Python 3.12 已就绪，端口保持默认 8383，点击「准备环境并启动」。浏览器打开后用 SpiderFly\data\首次登录信息.txt 登录即可新建和运行任务。
3. **接入知识库与自动维护（可选）**。在 T3（推荐 Codex）打开同级自动化工具箱文件夹，让 AI 按 Obsidian\知识库\番外篇\01_SpiderFly与T3首次接入.md 接入知识库并在 Workspace 下建好部门和项目目录；T3 打开部门文件夹，SpiderFly 任务填写项目完整路径并开启自动维护。
'@
    }

    # Scan even Git exports: ignore rules do not protect a file that was committed.
    foreach ($item in Get-ChildItem -LiteralPath $bundle -Force -Recurse) {
        if (Test-PrivateItem $item) { throw "隐私体检未通过，禁止分享 $($item.FullName.Substring($bundle.Length + 1))" }
    }
    if ($Zip) {
        [IO.Compression.ZipFile]::CreateFromDirectory($bundle, "$bundle.zip", 'Optimal', $true, [Text.Encoding]::UTF8)
        [IO.File]::Move("$bundle.zip", "$destination.zip")
    }
    [IO.Directory]::Move($bundle, $destination)
    Write-Output "隐私体检通过，已生成 $destination"
    if ($Zip) { Write-Output "ZIP 已生成 $destination.zip" }
} finally {
    if ((Split-Path -Parent $stage).TrimEnd('\','/') -eq $output.TrimEnd('\','/') -and
        (Split-Path -Leaf $stage) -match '^\.bundle-[0-9a-f]{32}$') {
        Remove-Item -LiteralPath $stage -Recurse -Force
    }
}
