# Voice notes

Dictation is optional. Enable it on the same protected work server that runs EviLoop. It needs a local recognition model and requires no transcription credentials.

1. Install `python -m pip install -r apps/api/requirements-voice.txt` in the backend environment.
2. Download and extract an appropriate [Vosk model](https://alphacephei.com/vosk/models). The tested model is `vosk-model-small-en-us-0.15`.
3. Set `EVILOOP_STT_MODEL` to the model directory in the server environment and restart the API. The model is read from disk and kept on the server.
4. Open **Team handoff**, choose **Add note first**, then **Dictate a note**. Read the text on the glasses. **Confirm** saves the note in the run and moves to the next step. **Retry** and **Cancel** discard the draft.

Recording stops after at most 15 seconds. Choosing **Stop and review** sends audio to the work server for transcription. A timed-out recording waits for you to choose **Transcribe**. Audio and draft text stay in memory. EviLoop stores only the confirmed text in SQLite. It sends neither notes nor transcripts to Notion. At a step with an external note option, **I wrote the note** records only the wearer's confirmation.

The package declares `g2-microphone`. The client calls the official SDK with the glasses as the source and does not ask for phone microphone access. The simulator's audio path and the physical glasses microphone are separate test surfaces. [Even Hub audio API and permissions](https://github.com/even-realities/everything-evenhub/blob/main/plugins/everything-evenhub/skills/device-features/SKILL.md)

The official simulator review test supplies a synthetic speech fixture through the SDK event shape and simulates the stop acknowledgement. The actual Vosk model produces the draft. The test checks recording errors, Retry, Cancel and saving the exact reviewed text. The simulator did not reliably acknowledge the native stop command during automated testing. The physical microphone and phone package path remain unverified.
