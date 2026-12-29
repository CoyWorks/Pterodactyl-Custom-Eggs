# Security policy

## Reporting a vulnerability

Please do not open a public issue. Use **Security → Report a vulnerability** on GitHub to send a private report.

Describe what an attacker could do, the affected egg and version, and the steps to reproduce it. Remove API keys, passwords, webhook addresses and server addresses from logs and configuration files.

This is a volunteer project, so there is no guaranteed response time.

## Supported versions

Only the newest release of each egg receives security fixes.

## If a key has leaked

Replace it at the source first: delete the API key in the panel, change the RCON password, or delete the Discord webhook. Then store the new value in the key file. For the dashboard, delete `webui.key` and restart the controller.
