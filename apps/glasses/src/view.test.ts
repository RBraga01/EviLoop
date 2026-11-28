import { describe, expect, it } from "vitest"
import { view } from "./view"
import type { CaseState } from "./view"

const pending: CaseState = {
  case_id: "case",
  workflow_id: "event-setup",
  workflow_name: "Event equipment setup",
  step: {
    id: "hdmi-signal", title: "HDMI signal", prompt: "Is the monitor showing a stable picture?",
    recheck_prompt: "Is the monitor showing a stable picture?", symbol: "signal",
    choices: [{ id: "pass", label: "Pass" }, { id: "fail", label: "Fail" }], assignment_role: "AV supervisor",
  },
  status: "SYNC_PENDING",
  revision: 1,
  procedure_version: "av-kit-v1",
  remote_page_id: null,
  last_remote_sync_at: null,
  sync_issue: null,
}

const recorded: CaseState = {
  ...pending,
  status: "WAITING_RESOLUTION",
  remote_page_id: "remote",
  last_remote_sync_at: "2026-11-28T16:00:00Z",
}

describe("EviLoop workflow screens", () => {
  it("leads with the task and the operator choices", () => {
    const screen = view({ ...pending, status: "CHECK_READY" })
    expect(screen.title).toBe("HDMI signal")
    expect(screen.mark).toBe("signal")
    expect(screen.stage).toBe(0)
    expect(screen.choices.map(choice => choice.label)).toEqual(["Pass", "Fail"])
  })

  it("renders branch labels from a second workflow", () => {
    const screen = view({
      ...pending, status: "CHECK_READY", workflow_name: "Team handoff",
      step: {
        ...pending.step, id: "review-handoff", title: "Review handoff", prompt: "Does this need an extra note?",
        symbol: "task", assignment_role: null, choices: [{ id: "extra-note", label: "Extra note" }],
      },
    })
    expect(screen.title).toBe("Review handoff")
    expect(screen.mark).toBe("task")
    expect(screen.choices).toEqual([{ action: "decision/extra-note", label: "Extra note" }])
  })

  it("keeps the failure pending until the Notion write is confirmed", () => {
    const screen = view({ ...pending, remote_page_id: "remote" })
    expect(screen.title).toBe("Saving exception")
    expect(screen.mark).toBe("sync")
    expect(screen.choices.map(choice => choice.action)).toEqual(["retry"])
  })

  it("shows a recorded failure and refresh only after readback", () => {
    expect(view({ ...recorded, last_remote_sync_at: null }).mark).toBe("warning")
    const next = view(recorded)
    expect(next.title).toBe("Waiting for resolution")
    expect(next.stage).toBe(1)
    expect(next.detail).toBe("Recorded in Notion.")
    expect(next.choices[0].action).toBe("refresh")
  })

  it("puts the actual fix on screen before asking the operator to confirm a result", () => {
    const resolution: CaseState = {
      ...recorded, status: "RECHECK_REQUIRED",
      resolution: { summary: "Replace the HDMI adapter and reseat the cable.", origin: "demo_supervisor" },
    }
    const proposal = view(resolution)
    expect(proposal.stage).toBe(2)
    expect(proposal.mark).toBe("fix")
    expect(proposal.detail).toBe(resolution.resolution?.summary)
    expect(proposal.context).toBe("Demo supervisor")
    expect(proposal.choices[0].action).toBe("retest")
    expect(view(resolution, false, true).choices.map(choice => choice.action))
      .toEqual(["recheck-pass", "recheck-fail"])
  })

  it("reserves the verified mark for a confirmed result", () => {
    const waiting = view({ ...recorded, status: "SYNC_PENDING_CLOSE" })
    expect(waiting.title).toBe("Saving result")
    expect(waiting.mark).toBe("sync")
    const closed = view({ ...recorded, status: "CLOSED" })
    expect(closed.title).toBe("Verified closed")
    expect(closed.mark).toBe("verified")
    expect(closed.choices).toEqual([])
  })

  it("offers recovery actions for connection loss and rate limits", () => {
    expect(view(null).choices[0].action).toBe("reload")
    expect(view(pending, true).choices).toEqual([])
    expect(view({ ...pending, sync_issue: "notion_http_429" }).detail).toContain("Wait")
  })
})
