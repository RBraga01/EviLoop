# Even Hub package and network audit

This candidate was run in the official desktop simulator as a web app served by FastAPI. The desktop session used the built client and API at the same HTTP loopback origin. On first launch it offered Start New Work and Resume Work. Testing a packaged app on a paired phone and G2 is a separate path. [Official test modes](https://hub.evenrealities.com/docs/test)

## Package boundary

The official CLI can build the local inspection file without uploading it. From `apps/glasses`, run `npm run build`, then `npm exec --yes --package @evenrealities/evenhub-cli@0.2.0 -- evenhub pack app.json dist -o EviLoop-audit.ehpk --sdk-ver 0.0.16 --json`. The package uses the built assets and the manifest entry point `index.html`. [Even Hub pack command](https://hub.evenrealities.com/docs/cli/builds)

The manifest requests **g2-microphone** for opt-in dictation. It has no outbound network permission and no phone microphone permission. The client fetches relative `/api/` URLs. They reach FastAPI from the hosted build. The packed frontend does not carry FastAPI, a configured HTTPS backend URL, a Notion token, a transcription model or a client credential. Installing the archive alone would not provide a verified path to the work server.

For a connected device build, verify the actual packaged WebView origin on the target phone, use one approved HTTPS host in the manifest's network whitelist, and configure the backend for that exact origin and authentication flow. The Even Hub whitelist and browser CORS are independent gates. This candidate does not add cross-origin CORS or pass a shared credential in its JavaScript. [Even Realities manifest and CORS reference](https://github.com/even-realities/everything-evenhub/blob/main/plugins/everything-evenhub/skills/build-and-deploy/SKILL.md)

## Backend boundary

- A fresh simulator instance can run local work over loopback without credentials when no Notion connection is configured. The peer address must be loopback. Launch Uvicorn with `--no-proxy-headers` and one worker.
- Notion setup and public-origin configuration fail startup without `EVILOOP_ACCESS_PASSWORD`. HTTP Basic authentication covers both the hosted UI and API. Non-loopback HTTP is rejected, and browser writes from another origin are rejected without CORS permission. Credentials stay server-side and the Notion token is sent only by the server to the configured Notion API.
- To deploy behind a gateway, use TLS, set `EVILOOP_ORIGIN` to the exact HTTPS origin, forward the original Host and bind the backend to loopback. Use a dedicated Notion page and an access-controlled gateway. The HTTP loopback hop stays private.
- Hardware and Even Hub phone authentication were not tested. The package is for inspection only. No public backend or Even Hub upload was performed.

The voice endpoint uses the same origin and access rules as work decisions. It accepts at most 15 seconds of PCM, does not cache responses, and runs the configured Vosk model locally. Only the separate confirmation action persists a note.
