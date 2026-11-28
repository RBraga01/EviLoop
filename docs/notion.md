# Run the event workflow with Notion

1. Create a dedicated private page in a test workspace.
2. Create an internal connection with Read content, Insert content, Update content, Read comments and user information without email addresses. Grant the connection access to the test page. [Notion internal connection guide](https://developers.notion.com/guides/connections-and-tokens/internal-connections)
3. Copy `.env.example` to `.env` at the repository root. Set `NOTION_TOKEN` and `NOTION_PARENT_PAGE_ID` locally. Add authorized human account IDs to `NOTION_SUPERVISOR_IDS`. Set `NOTION_DEMO_ROLES=1` to label the supervisor role as a demo.
4. Set `EVILOOP_WORKFLOW` to `workflows/event-setup.json` and `EVILOOP_DB` to a fresh location such as `.local/event-setup.sqlite3` in the API terminal. Restart the API and open the simulator using the [README commands](../README.md).
5. Review the plan, confirm that you connected the fictional feed and select **Fail**. EviLoop creates a child page and displays **Waiting for resolution** after it confirms the scoped record.
6. From an authorized Notion account, comment on the child page with `Resolution: Replace the HDMI adapter and reseat the cable.` On the simulator, select **Refresh**, review the proposal, then select **Retest** and report the result.

A passing recheck appears as **Verified closed** after the API reads back the updated result. A failed recheck keeps the issue open and requires a newer proposal. The wearer reports the outcome of the physical check.
