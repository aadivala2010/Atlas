@echo off
REM One-time setup: allow the phone to reach Atlas Phone through Windows Firewall.
REM Right-click this file and choose "Run as administrator".
netsh advfirewall firewall add rule name="Atlas Phone (TCP 5050)" dir=in action=allow protocol=TCP localport=5050
pause
