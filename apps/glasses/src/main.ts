import { OsEventTypeList, waitForEvenAppBridge } from "@evenrealities/even_hub_sdk"
import type { EvenAppBridge } from "@evenrealities/even_hub_sdk"
import { createHud } from "./hud"
import { view } from "./view"
import type { Action, CaseState } from "./view"

async function request(path: string, payload?: object): Promise<CaseState> {
  const response = await fetch(`/api/${path}`, payload ? {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
    signal: AbortSignal.timeout(20_000),
  } : { signal: AbortSignal.timeout(8_000) })
  if (response.status === 409 && payload) return request("case")
  if (!response.ok) throw new Error(`Case API returned ${response.status}`)
  return response.json()
}

async function run(bridge: EvenAppBridge) {
  let current: CaseState | null = null
  let busy = true
  let selected = 0
  let retesting = false
  let decision: { action: Action; id: string; revision: number; caseId: string } | null = null
  let drawing = Promise.resolve()

  const paint = createHud(bridge)

  function draw(focusOnly = false) {
    const screen = view(current, busy, retesting)
    const selection = selected
    const status = busy ? "UPDATING" : current?.status ?? "OFFLINE"
    drawing = drawing.catch(() => undefined).then(async () => {
      await paint(screen, selection, focusOnly)
      console.info(`[verified-loop] screen ${status}`)
    })
    return drawing
  }

  async function apply(action: Action) {
    if (busy) return
    if (action === "retest") {
      retesting = true
      selected = 0
      await draw()
      console.info("[verified-loop] recheck choices ready")
      return
    }
    retesting = false
    busy = true
    await draw()
    try {
      if (action === "reload" || !current) {
        current = await request("case")
      } else {
        const { case_id, revision, procedure_version } = current
        const payload = { case_id, revision, procedure_version }
        if (action === "retry" || action === "refresh") {
          current = await request(action, payload)
        } else {
          if (decision?.action !== action || decision.revision !== revision || decision.caseId !== case_id) {
            decision = { action, id: crypto.randomUUID(), revision, caseId: case_id }
          }
          current = await request(action, { ...payload, event_id: decision.id })
          decision = null
        }
      }
    } catch {
      current = null
    } finally {
      selected = 0
      busy = false
      await draw()
    }
  }

  await draw()
  bridge.onEvenHubEvent(event => {
    const input = event.textEvent ?? event.sysEvent
    if (!input) return
    const type = input.eventType
    console.info(`[verified-loop] input ${event.textEvent ? "text" : "system"} ${type}`)
    const report = () => console.error("[verified-loop] display update failed")
    if (type === OsEventTypeList.DOUBLE_CLICK_EVENT) {
      void bridge.shutDownPageContainer(1).then(accepted => {
        if (!accepted) throw new Error("Even Hub rejected the exit request")
        console.info("[verified-loop] exit request accepted")
      }).catch(report)
      return
    }
    const { choices } = view(current, busy, retesting)
    if (!choices.length) return
    if (type === OsEventTypeList.SCROLL_TOP_EVENT || type === OsEventTypeList.SCROLL_BOTTOM_EVENT) {
      const direction = type === OsEventTypeList.SCROLL_TOP_EVENT ? -1 : 1
      selected = Math.max(0, Math.min(choices.length - 1, selected + direction))
      void draw(true).catch(report)
    } else if (type === OsEventTypeList.CLICK_EVENT || type === undefined) {
      // The simulator sends a system tap with the default (zero) event type omitted.
      void apply(choices[selected].action).catch(report)
    }
  })

  try {
    current = await request("case")
  } catch {
    current = null
  }
  busy = false
  await draw()
  document.querySelector("#connection")!.textContent = "Connected. Use the glasses display to follow your workflow."
  console.info("[verified-loop] ready")
}

void waitForEvenAppBridge().then(run).catch(() => {
  document.querySelector("#connection")!.textContent = "The Even Hub display could not start."
  console.error("[verified-loop] startup failed")
})
