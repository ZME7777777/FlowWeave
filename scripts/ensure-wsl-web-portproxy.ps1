$ErrorActionPreference = 'Stop'

$listenAddress = '0.0.0.0'
$listenPort = 8088
$connectPort = 8088
$distribution = 'Ubuntu'

$wslOutput = & wsl.exe -d $distribution -- hostname -I 2>$null
if ($LASTEXITCODE -ne 0 -or -not $wslOutput) {
  throw "Unable to read the WSL IPv4 address for distribution '$distribution'."
}

$connectAddress = ($wslOutput -split '\s+' | Where-Object { $_ -match '^\d{1,3}(\.\d{1,3}){3}$' } | Select-Object -First 1)
if (-not $connectAddress) {
  throw "WSL distribution '$distribution' did not return an IPv4 address."
}

$existing = netsh.exe interface portproxy show v4tov4
$expected = "${listenAddress}\s+${listenPort}\s+${connectAddress}\s+${connectPort}"
if ($existing -match $expected) {
  exit 0
}

netsh.exe interface portproxy delete v4tov4 listenaddress=$listenAddress listenport=$listenPort 2>$null | Out-Null
netsh.exe interface portproxy add v4tov4 listenaddress=$listenAddress listenport=$listenPort connectaddress=$connectAddress connectport=$connectPort
if ($LASTEXITCODE -ne 0) {
  throw "Failed to configure the Windows port proxy for TCP $listenPort."
}

$ruleName = 'FlowWeave Web LAN (8088)'
$firewallRule = Get-NetFirewallRule -ErrorAction SilentlyContinue | Where-Object DisplayName -eq $ruleName | Select-Object -First 1
if ($firewallRule) {
  $firewallRule | Set-NetFirewallRule -Enabled True -Profile Any -Action Allow
} else {
  New-NetFirewallRule -DisplayName $ruleName -Direction Inbound -Protocol TCP -LocalPort $listenPort -Action Allow -Profile Any | Out-Null
}

Write-Output "FlowWeave Web port proxy: ${listenAddress}:${listenPort} -> ${connectAddress}:${connectPort}"
