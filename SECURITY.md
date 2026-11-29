# Security

Keep Notion credentials in the server environment and use an internal connection scoped to a dedicated page. Use an access-controlled HTTPS gateway for a hosted instance. A non-loopback origin or a Notion-configured service requires `EVILOOP_ACCESS_PASSWORD`. The server authenticates the UI and API and rejects non-loopback HTTP. The simulator defaults to loopback. Use `--no-proxy-headers` when starting the service. Keep SQLite and its evidence outside the static files served to the client.

Voice audio and draft transcriptions are processed in memory and never sent to Notion. Confirmed notes are work records in SQLite. Restrict access to the database and its backups, and avoid speaking sensitive data in a shared space.

Report security issues privately to the repository owner. Use [GitHub private vulnerability reporting](https://docs.github.com/en/code-security/how-tos/report-and-fix-vulnerabilities/report-privately) where available. Keep credentials and workspace data out of public issues.
