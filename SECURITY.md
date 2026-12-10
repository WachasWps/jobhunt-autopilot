# Security

This tool holds a Gmail app password and drives a logged-in browser, so please report anything that could leak them, send mail the user did not intend, or let a web page reach the dashboard.

Report privately through GitHub's "Report a vulnerability" (Security tab) rather than a public issue.

What the code promises:
- The dashboard binds to `127.0.0.1` only.
- The Gmail app password is read from `GMAIL_APP_PASSWORD` or `~/.gmail-app-pass` and is never printed or logged.
- Nothing is sent, submitted or messaged while the example profile is in use.
