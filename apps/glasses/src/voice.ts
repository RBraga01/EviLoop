import { BODY_LINES, BODY_WIDTH, wrap } from "./layout"
import type { Choice, Screen } from "./view"
import { recordingSeconds } from "./microphone"

export type VoiceAction = "voice-start" | "voice-stop" | "voice-review" | "voice-cancel"
  | "voice-next" | "voice-confirm" | "voice-limit"
export type VoiceState =
  | { kind: "recording" }
  | { kind: "recorded" }
  | { kind: "review"; draft: string; page: number }
  | { kind: "error"; reason: string }

const cancel: Choice = { action: "voice-cancel", label: "Cancel" }
const retry: Choice = { action: "voice-start", label: "Retry" }

export function voiceScreen(state: VoiceState): Screen {
  switch (state.kind) {
    case "recording":
      return {
        context: "Voice note", title: "Listening", detail: "Speak for up to " + recordingSeconds + " seconds.",
        choices: [{ action: "voice-stop", label: "Stop and review" }, cancel],
      }
    case "recorded":
      return {
        context: "Voice note", title: "Recording stopped", detail: "Transcribe to check what EviLoop heard.",
        choices: [{ action: "voice-review", label: "Transcribe" }, cancel],
      }
    case "error":
      return {
        context: "Voice note", title: "Could not transcribe", detail: state.reason, mark: "warning",
        choices: [retry, cancel],
      }
    case "review": {
      const lines = wrap(state.draft, BODY_WIDTH)
      const pages = Math.ceil(lines.length / BODY_LINES)
      const last = state.page + 1 >= pages
      return {
        title: "Review your note", context: "Voice note / Not yet saved",
        detail: lines.slice(state.page * BODY_LINES, (state.page + 1) * BODY_LINES).join("\n"),
        progress: pages === 1 ? undefined : (state.page + 1) + " of " + pages,
        choices: [last ? { action: "voice-confirm", label: "Confirm" } : { action: "voice-next", label: "Next page" },
          retry, cancel],
      }
    }
  }
}
