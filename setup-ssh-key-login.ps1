#requires -Version 5.1

$ErrorActionPreference = 'Stop'

function Read-RequiredValue {
    param(
        [Parameter(Mandatory)]
        [string]$Prompt
    )

    do {
        $value = Read-Host $Prompt
    } while ([string]::IsNullOrWhiteSpace($value))

    return $value.Trim()
}

Write-Host '=== SSH 免密登录配置 ===' -ForegroundColor Cyan
Write-Host '远程系统需要是 Linux 或其他支持 ~/.ssh/authorized_keys 的 Unix 系统。'
Write-Host ''

$remoteHost = Read-RequiredValue '请输入远程地址（IP 或域名）'
$portText = Read-Host '请输入 SSH 端口（直接回车使用 22）'
$port = 22
if (-not [string]::IsNullOrWhiteSpace($portText)) {
    if (-not [int]::TryParse($portText, [ref]$port) -or $port -lt 1 -or $port -gt 65535) {
        throw '端口必须是 1 到 65535 之间的数字。'
    }
}

$remoteUser = Read-RequiredValue '请输入远程用户名'
$remotePassword = Read-Host '请输入远程密码' -AsSecureString
$credential = [System.Management.Automation.PSCredential]::new($remoteUser, $remotePassword)

$sshKeygen = Get-Command ssh-keygen.exe -ErrorAction SilentlyContinue
if ($null -eq $sshKeygen) {
    throw '未找到 ssh-keygen.exe。请先安装 Windows OpenSSH Client。'
}

$sshDirectory = Join-Path $env:USERPROFILE '.ssh'
$privateKey = Join-Path $sshDirectory 'id_ed25519'
$publicKey = "$privateKey.pub"

New-Item -ItemType Directory -Path $sshDirectory -Force | Out-Null

if (-not (Test-Path -LiteralPath $privateKey) -or -not (Test-Path -LiteralPath $publicKey)) {
    Write-Host '正在生成 Ed25519 密钥。' -ForegroundColor Yellow
    # Windows PowerShell 5.1 会丢弃真正的空字符串参数。
    # 传入两个引号字符，让 Windows 参数解析器将其还原为空参数。
    & $sshKeygen.Source -t ed25519 -f $privateKey -N '""'
    if ($LASTEXITCODE -ne 0) {
        throw 'SSH 密钥生成失败。'
    }
}

if (-not (Get-Module -ListAvailable -Name Posh-SSH)) {
    Write-Host '首次运行需要安装 Posh-SSH 模块。' -ForegroundColor Yellow
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    if (-not (Get-PackageProvider -Name NuGet -ListAvailable -ErrorAction SilentlyContinue)) {
        Install-PackageProvider -Name NuGet -MinimumVersion 2.8.5.201 -Scope CurrentUser -Force | Out-Null
    }
    Import-PackageProvider -Name NuGet -Force -ErrorAction Stop | Out-Null
    Install-Module -Name Posh-SSH -Scope CurrentUser -Force -AllowClobber -Repository PSGallery
}
Import-Module Posh-SSH

$session = $null

try {
    Write-Host '正在连接远程服务器。' -ForegroundColor Yellow
    $session = New-SSHSession -ComputerName $remoteHost -Port $port -Credential $credential -AcceptKey
    if ($null -eq $session -or $session.Count -eq 0 -or $session[0].SessionId -lt 0) {
        throw '无法建立 SSH 连接。'
    }

    $sessionId = $session[0].SessionId
    Write-Host '正在写入公钥。' -ForegroundColor Yellow
    $publicKeyText = (Get-Content -LiteralPath $publicKey -Raw).Trim()
    $publicKeyBase64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($publicKeyText))
    $command = "mkdir -p ~/.ssh && chmod 700 ~/.ssh && printf '%s' '$publicKeyBase64' | base64 -d >> ~/.ssh/authorized_keys && printf '\n' >> ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys"
    $result = Invoke-SSHCommand -SessionId $sessionId -Command $command
    if ($result.ExitStatus -ne 0) {
        throw "远程写入 authorized_keys 失败：$($result.Error)"
    }
}
finally {
    if ($null -ne $session) {
        Remove-SSHSession -SessionId $session[0].SessionId | Out-Null
    }
}

Write-Host '正在验证密钥登录。' -ForegroundColor Yellow
$target = "$remoteUser@$remoteHost"
$verifyOutput = & ssh.exe -i $privateKey -p $port -o BatchMode=yes -o PasswordAuthentication=no -o StrictHostKeyChecking=accept-new -o LogLevel=ERROR $target 'echo SSH_KEY_LOGIN_OK' 2>&1
if ($LASTEXITCODE -ne 0) {
    Write-Host ($verifyOutput -join [Environment]::NewLine) -ForegroundColor Red
    throw '公钥登录验证失败。'
}

Write-Host ''
Write-Host '配置完成，已验证免密登录。' -ForegroundColor Green
Write-Host "测试命令：ssh -i `"$privateKey`" -p $port $target"
