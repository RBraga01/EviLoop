# Run the event workflow with Notion

1. Create a dedicated private test page and an internal connection with Read content, Insert content, Update content, Read comments and user information without email addresses. Grant the connection access to the test page. [Notion internal connection guide](https://developers.notion.com/guides/connections-and-tokens/internal-connections)
2. Copy `.env.example` to `.env__ at the repository root. Set `NOTION_TOKEN` and `NOTION_PARENT_PAGE_ID` locally, then add allowed human user IDs to `NOTION_SUPERVISOR_IDS`. Choose `NOTION_DEMO_ROLES=1` if one person plays both roles.
3. Set a random `EVILOOP_ACCESS_PASSWORD` of at least 24 printable ASCII characters. The hosted app and API require the account name `eviloop` and that password. Keep the service on loopback for simulator tests.

For a scripted run in the official simulator, build the client and run the following from the repository root with the backend environment active. This creates a private test record and keeps the original run data for follow-up.

~~~powershell
$env:PYTHONPATH = "apps/api"
python tests/simulator_workflow.py --live-notion --output .local/notion-run
~~~

Open the newly created child page in the test workspace. From an allowed human account, add a page comment such as `Resolution: Replace the HDMI adapter and reconnect the cable.` Then continue the same run and capture the readback.

~~~powershell
python tests/simulator_resolution.py .local/notion-run/LIVE-readback.json --output .local/notion-run
~~~

The continuation uses a scripted passing gesture for the fictional setup. On the display, **Check updates** reveals the proposal and **Verify the fix** opens the recheck. **Work complete** with **Closure confirmed in Notion** appears after the server reads back the passing result. A failed recheck keeps the exception open and requires a new proposal.

The automation uses a disposable, authenticated loopback bridge so the simulator can connect to the protected work server. The bridge is test tooling. [Package and hosting audit](package-audit.md)
