import { BODY_LINES, BODY_WIDTH, wrap } from "./layout"
import { voiceScreen } from "./voice"
import type { VoiceAction, VoiceState } from "./voice"

export interface CaseState {
  case_id: string
  workflow_id: string
  workflow_name: string
  step_number: number
  step: {
    id: string
    title: string
    prompt: string
    prompt_without_voice?: string | null
    recheck_prompt: string
    symbol: "task" | "signal"
    choices: { id: string; label: string; voice_note?: boolean }[]
    assignment_role: string | null
  }
  status: "CHECK_READY" | "CHECK_PASSED" | "SYNC_PENDING" | "WAITING_RESOLUTION"
    | "RECHECK_REQUIRED" | "SYNC_PENDING_RECHECK" | "SYNC_PENDING_CLOSE"
    | "CLOSED" | "STALE_VERSION_BLOCKED"
  revision: number
  procedure_version: string
  remote_page_id: string | null
  last_remote_sync_at: string | null
  sync_issue: string | null
  resolution?: { summary: string; origin: "authorized_supervisor" | "demo_supervisor" } | null
}

export type Action = "retry" | "reload" | "refresh" | "retest" | "recheck-pass" | "recheck-fail"
  | "home" | "show-workflows" | "show-runs" | "next-item" | "start-run" | "open-run"
  | "next-page" | "read-again" | DecisionAction | VoiceAction
type DecisionAction = `decision/${string}`
export type Choice = { action: Action; label: string }
export type Mark = "loop" | "verified" | "warning"

export interface Screen {
  title: string
  detail: string
  context?: string
  progress?: string
  mark?: Mark
  choices: Choice[]
  gesture?: string
}

export interface WorkflowSummary { id: string; name: string }
export interface RunSummary { run_id: string; workflow_name: string; step_title: string; step_number: number }

export type Page =
  | { mode: "HOME" }
  | { mode: "WORKFLOWS"; items: WorkflowSummary[]; index: number }
  | { mode: "RESUME"; items: RunSummary[]; index: number }
  | { mode: "CASE"; run: CaseState }

const home: Choice = { action: "home", label: "Back to Home" }
const reload: Choice = { action: "reload", label: "Check status" }
const refresh: Choice = { action: "refresh", label: "Check updates" }
const retry: Choice = { action: "retry", label: "Retry sync" }

export function screenFor(
  page: Page, busy: Action | null, retesting: boolean, failed: Action | null, proposalPage = 0, voiceAvailable = false, voice?: VoiceState,
): Screen {
  const run = page.mode === "CASE" ? page.run : null
  if (busy) {
    return {
      title: busy === "voice-confirm" ? "Saving your note" : busy.startsWith("voice-") ? "Preparing voice note"
        : run ? "Checking work" : "Opening work",
      detail: "Please wait.",
      context: run?.workflow_name, choices: [],
    }
  }
  if (failed) {
    return {
      title: "Connection interrupted",
      detail: run ? "Latest result unconfirmed. Try again." : "Could not reach the work server.",
      context: run?.workflow_name, mark: "warning", choices: [{ label: "Try again", action: failed }, home],
    }
  }
  if (voice) return voiceScreen(voice)
  if (page.mode === "CASE") return view(page.run, retesting, proposalPage, voiceAvailable)
  if (page.mode === "HOME") {
    return {
      title: "EviLoop", detail: "Act. Verify. Close.", mark: "loop",
      choices: [
        { action: "show-workflows", label: "Start New Work" },
        { action: "show-runs", label: "Resume Work" },
      ],
    }
  }
  const count = page.items.length
  if (!count) {
    return {
      title: page.mode === "RESUME" ? "No unfinished work" : "No workflows available",
      detail: page.mode === "RESUME" ? "Start a new workflow from Home." : "Ask your lead which workflow to use.",
      choices: [home],
    }
  }
  const progress = count > 1 ? (page.index + 1) + " of " + count : undefined
  const alternative: Choice = count > 1
    ? { action: "next-item", label: page.mode === "RESUME" ? "Next saved run" : "Next workflow" } : home
  const gesture = count > 1 ? "Swipe / Tap / Double-tap for Home" : undefined
  if (page.mode === "WORKFLOWS") {
    return {
      context: "Choose a workflow", title: page.items[page.index].name, detail: "Start a new run.",
      progress, choices: [{ action: "start-run", label: "Start workflow" }, alternative], gesture,
    }
  }
  const runToResume = page.items[page.index]
  return {
    context: "Resume Work  /  " + runToResume.run_id.slice(0, 8), title: runToResume.workflow_name,
    detail: "Step " + runToResume.step_number + ": " + runToResume.step_title,
    progress, choices: [{ action: "open-run", label: "Resume this run" }, alternative], gesture,
  }
}

function throttled(issue: string | null): boolean {
  return issue === "notion_rate_limited" || issue === "notion_http_429" || issue === "notion_http_529"
}

function proposal(resolution: NonNullable<CaseState["resolution"]>, page: number): Screen {
  const lines = wrap(resolution.summary, BODY_WIDTH)
  const total = Math.ceil(lines.length / BODY_LINES)
  const index = Math.min(page, total - 1)
  const last = index === total - 1
  const provenance = resolution.origin === "demo_supervisor" ? "Demo-role reviewer" : "Authorized reviewer"
  return {
    title: "Fix proposed",
    detail: lines.slice(index * BODY_LINES, (index + 1) * BODY_LINES).join("\n"),
    context: provenance, progress: total > 1 ? (index + 1) + " of " + total : undefined,
    choices: last
      ? [{ action: "retest", label: "Verify the fix" }, total > 1 ? { action: "read-again", label: "Read again" } : refresh]
      : [{ action: "next-page", label: "Read next page" }, refresh],
  }
}

export function view(state: CaseState, retesting = false, proposalPage = 0, voiceAvailable = false): Screen {
  const context = state.workflow_name
  const progress = "Step " + state.step_number
  switch (state.status) {
    case "CHECK_READY":
      return {
        title: state.step.title, context, progress,
        detail: (!voiceAvailable && state.step.prompt_without_voice) || state.step.prompt,
        choices: state.step.choices.filter(choice => voiceAvailable || !choice.voice_note)
          .map(({ id, label, voice_note }) => ({ action: voice_note ? "voice-start" : ("decision/" + id) as DecisionAction, label })),
      }
    case "CHECK_PASSED":
      return {
        title: "Work complete", detail: "Your confirmation is saved in EviLoop.",
        context, mark: "verified", choices: [home],
      }
    case "SYNC_PENDING":
      return {
        title: "Problem saved locally",
        detail: state.sync_issue === "notion_not_configured"
          ? "Notion is not connected. Ask your lead."
          : throttled(state.sync_issue) ? "Notion is busy. Wait, then retry." : "Notion has not confirmed the report.",
        context, progress, choices: state.sync_issue === "notion_not_configured" ? [home] : [retry, home],
      }
    case "WAITING_RESOLUTION":
      if (!state.remote_page_id || !state.last_remote_sync_at) {
        return {
          title: "Report unconfirmed", detail: "Check whether the report was saved.",
          context, progress, mark: "warning", choices: [reload, home],
        }
      }
      return {
        title: "Waiting for a fix",
        detail: throttled(state.sync_issue) ? "Notion is busy. Wait, then check again."
          : state.sync_issue ? "The report is saved. Updates are unavailable."
            : "Report confirmed in Notion.\n" + (state.step.assignment_role
              ? "Reviewer role: " + state.step.assignment_role : "Waiting for a proposal."),
        context, progress, choices: [refresh, home],
      }
    case "RECHECK_REQUIRED":
      if (!state.resolution || state.sync_issue) {
        return {
          title: "Proposal unconfirmed", detail: "Check for the latest proposal before verifying.",
          context, progress, mark: "warning", choices: [refresh, home],
        }
      }
      return retesting ? {
        title: "Verify the fix", detail: state.step.recheck_prompt, context: state.step.title, progress,
        choices: [{ action: "recheck-pass", label: "Fix worked" }, { action: "recheck-fail", label: "Still broken" }],
      } : proposal(state.resolution, proposalPage)
    case "SYNC_PENDING_RECHECK":
    case "SYNC_PENDING_CLOSE":
      return {
        title: "Result saved locally",
        detail: state.sync_issue === "notion_status_conflict"
          ? "The Notion record changed. Ask your lead."
          : throttled(state.sync_issue) ? "Notion is busy. Wait, then retry." : "Notion has not confirmed the result.",
        context, progress, choices: state.sync_issue === "notion_status_conflict" ? [home] : [retry, home],
      }
    case "CLOSED":
      return {
        title: "Work complete", detail: "You verified the fix.\nClosure confirmed in Notion.",
        context, mark: "verified", choices: [home],
      }
    case "STALE_VERSION_BLOCKED":
      return {
        title: "Workflow changed", detail: "Ask your lead which procedure to use.",
        context, mark: "warning", choices: [home],
      }
  }
}
