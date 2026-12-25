# Forward DecisionContext dev ports from this PC's Wi-Fi/LAN address into WSL2 (Windows 10 NAT mode).
# Run elevated; normally invoked by scripts/lan-share.sh. -Remove undoes everything.
param(
  [string]$WslIp,
  [string]$LanIp,
  [string]$Ports = '8443',
  [switch]$Remove
)
$ruleName = 'DecisionContext dev'
$PortList = [int[]]($Ports -split ',' | Where-Object { $_ -match '^\d+$' })
# Every port this tooling has ever forwarded, so stale forwards are always cleaned up.
$knownPorts = @(3001, 8001, 8443, 3478)
$log = Join-Path $env:TEMP 'decisioncontext-lan-share.log'
Start-Transcript -Path $log -Force | Out-Null
try {
  # Drop previous forwards (the WSL IP changes on every WSL restart).
  $existing = netsh interface portproxy show v4tov4
  foreach ($p in ($knownPorts + $PortList | Select-Object -Unique)) {
    foreach ($line in $existing) {
      if ($line -match "^\s*(\S+)\s+$p\s+\S+\s+$p\s*$") {
        netsh interface portproxy delete v4tov4 listenport=$p listenaddress=$($Matches[1]) | Out-Null
      }
    }
  }
  Get-NetFirewallRule -DisplayName $ruleName -ErrorAction SilentlyContinue | Remove-NetFirewallRule
  if ($Remove) {
    Write-Output 'Removed DecisionContext LAN forwarding and firewall rule.'
    return
  }
  foreach ($p in $PortList) {
    netsh interface portproxy add v4tov4 listenport=$p listenaddress=$LanIp connectport=$p connectaddress=$WslIp | Out-Null
  }
  # Private profile only: not reachable on networks Windows marks as Public.
  New-NetFirewallRule -DisplayName $ruleName -Direction Inbound -Protocol TCP `
    -LocalPort $PortList -Action Allow -Profile Private | Out-Null
  Write-Output "Forwarding ${LanIp}:$($PortList -join ',') -> WSL ${WslIp}"
  netsh interface portproxy show v4tov4
} finally {
  Stop-Transcript | Out-Null
}
