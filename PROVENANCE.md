# Attribution and hackathon disclosure

EviLoop was built during the 2026 Heads Up Hackathon. The project code, workflow definitions and demo assets were written for this entry. No EviLoop application code predates November 23. The event equipment and shift handoff scenarios are fictional.

The project uses the public [Even Hub Web SDK](https://hub.evenrealities.com/docs/get-started/quickstart) 0.0.16 and official [Even Hub Simulator](https://hub.evenrealities.com/docs/test) 0.9.5. The screenshots are original simulator captures. The captioned demo identifies the source of the Notion evidence and distinguishes test sessions. Editing used Pillow and FFmpeg. The voice verification fixture uses Windows speech synthesis solely as test input. Optional transcription uses the open-source [Vosk API](https://github.com/alphacep/vosk-api) and a separately installed model.

The operational integration is the [Notion API](https://developers.notion.com/reference/versioning), version `2026-03-11`. The repository uses pre-existing third-party packages, listed in the [frontend lockfile](apps/glasses/package-lock.json) and [Python requirements](apps/api/requirements-dev.txt). These packages retain their own terms. The [Even Hub SDK notice](apps/glasses/public/notices/even-hub-sdk.txt) applies to that dependency.

[Heads Up Hackathon rules](https://dorahacks.io/hackathon/even-realities/detail)
