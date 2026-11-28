export interface CaseState {
  case_id: string
  workflow_id: string
  workflow_name: string
  step: {
    id: string
    title: string
    prompt: string
    recheck_prompt: string
    symbol: "task" | "signal"
    choices: { id: string; label: string }[]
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

export type Action = `decision/${string}` | "retry" | "reload" | "refresh" | "retest" | "recheck-pass" | "recheck-fail"
export type Mark = "task" | "signal" | "sync" | "waiting" | "fix" | "retest" | "verified" | "warning"
export type Choice = { action: Action; label: string }

export interface Screen {
  title: string
  detail: string
  context?: string
  stage: 0 | 1 | 2 | 3
  mark: Mark
  choices: Choice[]
}

const reload: Choice = { action: "reload", label: "Reload" }
const refresh: Choice = { action: "refresh", label: "Refresh" }
const retry: Choice = { action: "retry", label: "Retry" }

const stages: Record<CaseState["status"], Screen["stage"]> = {
  CHECK_READY: 0, CHECK_PASSED: 3, SYNC_PENDING: 0, WAITING_RESOLUTION: 1,
  RECHECK_REQUIRED: 2, SYNC_PENDING_RECHECK: 2, SYNC_PENDING_CLOSE: 3,
  CLOSED: 3, STALE_VERSION_BLOCKED: 0,
}

function throttled(issue: string | null): boolean {
  return issue === "notion_rate_limited" || issue === "notion_http_429" || issue === "notion_http_529"
}

function abridge(summary: string): string {
  const characters = Array.from(summary)
  return characters.length <= 72 ? summary : characters.slice(0, 69).join("").trimEnd() + "..."
}

export function view(state: CaseState | null, busy = false, retesting = false): Screen {
  const stage = state ? stages[state.status] : 0
  if (busy) {
    return { title: "Working", detail: "Syncing the latest case status.", stage, mark: "sync", choices: [] }
  }
  if (!state) {
    return {
      title: "Offline",
      detail: "Reconnect to load your workflow.",
      stage, mark: "warning", choices: [reload],
    }
  }

  switch (state.status) {
    case "CHECK_READY":
      return {
        title: state.step.title,
        detail: state.step.prompt,
        context: state.workflow_name,
        stage, mark: state.step.symbol,
        choices: state.step.choices.map(({ id, label }) => ({ action: `decision/${id}`, label })),
      }
    case "CHECK_PASSED":
      return {
        title: "Workflow complete", detail: "Your confirmation has been recorded.",
        context: state.step.title,
        stage, mark: "verified", choices: [],
      }
    case "SYNC_PENDING":
      return {
        title: "Saving exception",
        detail: state.sync_issue === "notion_not_configured"
          ? "Connect Notion, then retry."
          : throttled(state.sync_issue) ? "Notion is busy. Wait, then retry." : "Waiting for confirmation from Notion.",
        context: state.step.title,
        stage, mark: "sync", choices: [retry],
      }
    case "WAITING_RESOLUTION":
      if (!state.remote_page_id || !state.last_remote_sync_at) {
        return {
          title: "Sync unconfirmed", detail: "Reload to check the saved status.",
          stage, mark: "warning", choices: [reload],
        }
      }
      return {
        title: "Waiting for resolution",
        detail: throttled(state.sync_issue) ? "Notion is busy. Wait, then refresh."
          : state.sync_issue ? "Could not read the proposed resolution." : "Recorded in Notion.",
        context: state.step.assignment_role ? `Assigned role · ${state.step.assignment_role}` : state.step.title,
        stage, mark: "waiting", choices: [refresh],
      }
    case "RECHECK_REQUIRED": {
      if (!state.resolution || state.sync_issue) {
        return {
          title: "Check the fix", detail: "Refresh to confirm the latest proposal.",
          stage, mark: "warning", choices: [refresh],
        }
      }
      const author = state.resolution.origin === "demo_supervisor" ? "Demo supervisor" : "Authorized supervisor"
      return retesting ? {
        title: "Verify again", detail: state.step.recheck_prompt,
        context: state.step.title,
        stage, mark: "retest",
        choices: [{ action: "recheck-pass", label: "Pass" }, { action: "recheck-fail", label: "Fail" }],
      } : {
        title: "Fix proposed", detail: abridge(state.resolution.summary), context: author,
        stage, mark: "fix", choices: [{ action: "retest", label: "Retest" }, refresh],
      }
    }
    case "SYNC_PENDING_RECHECK":
    case "SYNC_PENDING_CLOSE":
      return {
        title: "Saving result",
        detail: state.sync_issue === "notion_status_conflict"
          ? "The record changed. Check Notion."
          : throttled(state.sync_issue) ? "Notion is busy. Wait, then retry." : "Waiting for confirmation from Notion.",
        context: state.step.title,
        stage, mark: "sync", choices: [retry],
      }
    case "CLOSED":
      return {
        title: "Verified closed", detail: `${state.step.title} · Verification passed.`,
        context: "Confirmed in Notion",
        stage, mark: "verified", choices: [],
      }
    case "STALE_VERSION_BLOCKED":
      return {
        title: "Workflow changed",
        detail: "Ask your lead for the latest procedure.",
        stage, mark: "warning", choices: [],
      }
  }
}
