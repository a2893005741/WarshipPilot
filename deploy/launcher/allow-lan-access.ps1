#Requires -RunAsAdministrator
<#
.SYNOPSIS
  Allow the WarshipPilot WebUI on the local network or public internet (run once as administrator).
.DESCRIPTION
  The launcher runs as the desktop user and cannot change Windows Firewall. When
  WebUI.Host is 0.0.0.0, other devices need an inbound rule for the WebUI port.
  By default this script allows LocalSubnet only; pass -Public to allow Any
  remote address (both IPv4 and IPv6) after configuring a strong AccessCode.
.EXAMPLE
  powershell -ExecutionPolicy Bypass -File deploy\launcher\allow-lan-access.ps1
  powershell -ExecutionPolicy Bypass -File deploy\launcher\allow-lan-access.ps1 -Public
#>
[CmdletBinding()]
param(
    [string]$Root = (Split-Path (Split-Path $PSScriptRoot -Parent) -Parent),
    [int]$Port = 22680,
    [switch]$Public
)
$ErrorActionPreference = 'Stop'
$Root = [IO.Path]::GetFullPath($Root).TrimEnd('\')
if (!(Test-Path -LiteralPath "$Root\gui.py")) { throw "Not a WarshipPilot installation: $Root" }
$blocked = Get-NetFirewallRule -Action Block -ErrorAction SilentlyContinue | Where-Object {
    ($_ | Get-NetFirewallApplicationFilter).Program -like "$Root\*"
}
foreach ($rule in @($blocked)) {
    Write-Output ("Removing block rule {0} for {1}" -f $rule.DisplayName, ($rule | Get-NetFirewallApplicationFilter).Program)
    $rule | Remove-NetFirewallRule
}
Get-NetFirewallRule -Name 'WarshipPilot-WebUI-LAN' -ErrorAction SilentlyContinue | Remove-NetFirewallRule
Get-NetFirewallRule -Name 'WarshipPilot-WebUI-Public' -ErrorAction SilentlyContinue | Remove-NetFirewallRule

if ($Public) {
    New-NetFirewallRule -Name 'WarshipPilot-WebUI-Public' -DisplayName 'WarshipPilot WebUI (Public)' -Direction Inbound `
        -Action Allow -Protocol TCP -LocalPort $Port -RemoteAddress Any -Profile Any `
        -Description 'WarshipPilot WebUI, public and LAN inbound (ensure a strong WebUI.AccessCode is set).' | Out-Null
    Write-Output "Allowed TCP $Port from Any address (rule WarshipPilot-WebUI-Public). Ensure WebUI.AccessCode is strong."
} else {
    New-NetFirewallRule -Name 'WarshipPilot-WebUI-LAN' -DisplayName 'WarshipPilot WebUI (LAN)' -Direction Inbound `
        -Action Allow -Protocol TCP -LocalPort $Port -RemoteAddress LocalSubnet -Profile Any `
        -Description 'WarshipPilot WebUI, local subnet only (port rule: survives Python path changes).' | Out-Null
    Write-Output "Allowed TCP $Port from the local subnet (rule WarshipPilot-WebUI-LAN)."
}
