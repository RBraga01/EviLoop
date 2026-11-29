import { OsEventTypeList, waitForEvenAppBridge } from "@evenrealities/even_hub_sdk"
import type { EvenAppBridge } from "@evenrealities/even_hub_sdk"
import { createHud } from "./hud"
import { microphone } from "./microphone"
import type { VoiceState } from "./voice"
import { screenFor } from "./view"
import type { Action, CaseState, Page, RunSummary, WorkflowSummary } from "./view"

class ApiError extends Error {
  constructor(readonly status: number) {
    super(`Work server returned ${status}`)
  }
}

async function request<Result>(path: string, payload?: object): Promise<Result> {
  const response = await fetch(`/api/${path}`, payload ? {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
    signal: AbortSignal.timeout(20_000),
  } : { signal: AbortSignal.timeout(8_000) })
  if (!response.ok) throw new ApiError(response.status)
  return response.json()
}

async function run(bridge: EvenAppBridge) {
  let page: Page = { mode: "HOME" }
  let busy: Action | null = null
  let proposalPage = 0
  let voice: VoiceState | undefined
  let voiceAvailable = false
  let selected = 0
  let retesting = false
  let failed: Action | null = null
  let startId: string | null = null
  let decision: { action: Action; id: string; revision: number; caseId: string } | null = null
  let drawing = Promise.resolve()

  const mic = microphone(bridge, () => {
    void apply("voice-limit").catch(() => console.error("[verified-loop] voice display failed"))
  })

  async function attachCapabilities() {
    voiceAvailable = await request<{ voice_notes: boolean }>("capabilities")
      .then(result => result.voice_notes, () => false)
  }

  const paint = createHud(bridge)

  function draw(focusOnly = false) {
    const screen = screenFor(page, busy, retesting, failed, proposalPage, voiceAvailable, voice)
    const selection = Math.min(selected, screen.choices.length - 1)
    const status = busy ? "UPDATING" : failed ? "OFFLINE" : voice ? "VOICE_" + voice.kind.toUpperCase() : page.mode === "CASE" ? page.run.status : page.mode
    drawing = drawing.catch(() => undefined).then(async () => {
      await paint(screen, selection, focusOnly)
      console.info(`[verified-loop] screen ${status}`)
    })
    return drawing
  }

  async function update(action: Action) {
    switch (action) {
      case "show-workflows":
        page = { mode: "WORKFLOWS", items: await request<WorkflowSummary[]>("workflows"), index: 0 }
        return
      case "show-runs":
        page = { mode: "RESUME", items: await request<RunSummary[]>("runs?unfinished=true"), index: 0 }
        return
      case "start-run":
        if (page.mode !== "WORKFLOWS") return
        startId ??= crypto.randomUUID()
        page = { mode: "CASE", run: await request<CaseState>("runs", {
          run_id: startId, workflow_id: page.items[page.index].id,
        }) }
        startId = null
        await attachCapabilities()
        return
      case "open-run":
        if (page.mode !== "RESUME") return
        page = { mode: "CASE", run: await request<CaseState>(`runs/${page.items[page.index].run_id}`) }
        await attachCapabilities()
        return
    }
    if (page.mode !== "CASE") return
    const { case_id, revision, procedure_version } = page.run
    const path = `runs/${case_id}`
    const payload = { case_id, revision, procedure_version }
    try {
      let state: CaseState
      if (action === "reload") {
        state = await request<CaseState>(path)
      } else if (action === "retry" || action === "refresh") {
        state = await request<CaseState>(action, payload)
      } else {
        const note = action === "voice-confirm" && voice?.kind === "review" ? voice.draft : undefined
        const voiceChoice = note && page.run.step.choices.find(choice => choice.voice_note)
        if (action === "voice-confirm" && !voiceChoice) return
        const endpoint = voiceChoice ? "decision/" + voiceChoice.id : action
        if (decision?.action !== action || decision.revision !== revision || decision.caseId !== case_id) {
          decision = { action, id: crypto.randomUUID(), revision, caseId: case_id }
        }
        state = await request<CaseState>(endpoint, { ...payload, confirmed_note: note, event_id: decision.id })
        if (note) voice = undefined
        decision = null
      }
      page = { mode: "CASE", run: state }
    } catch (error) {
      if (!(error instanceof ApiError) || error.status !== 409) throw error
      page = { mode: "CASE", run: await request<CaseState>(path) }
      decision = null
      if (action === "voice-confirm") voice = undefined
    }
  }

  async function transcribe() {
    if (page.mode !== "CASE") return
    const { case_id, revision, procedure_version } = page.run
    const pcm_base64 = mic.encode()
    mic.clear()
    if (!pcm_base64) {
      voice = { kind: "error", reason: "No audio received. Check microphone access." }
      return
    }
    try {
      const result = await request<{ text: string }>("transcribe", { case_id, revision, procedure_version, pcm_base64 })
      voice = { kind: "review", draft: result.text, page: 0 }
    } catch (error) {
      if (error instanceof ApiError && error.status === 409) {
        await update("reload")
        voice = undefined
      } else {
        voice = { kind: "error", reason: error instanceof ApiError && error.status === 422
          ? "No clear words. Try recording again." : "The speech service did not respond. Try again." }
      }
    }
  }

  async function voiceAction(action: Action) {
    switch (action) {
      case "voice-start":
        voice = undefined
        await mic.start()
        voice = { kind: "recording" }
        break
      case "voice-limit":
        await mic.stop()
        voice = { kind: "recorded" }
        break
      case "voice-stop":
        await mic.stop()
        await transcribe()
        break
      case "voice-review":
        await transcribe()
        break
      case "voice-cancel":
        try { await mic.stop() } finally { mic.clear() }
        voice = undefined
        break
      case "voice-next":
        if (voice?.kind === "review") voice = { ...voice, page: voice.page + 1 }
        break
      case "voice-confirm":
        await update(action)
        break
    }
  }

  async function apply(action: Action) {
    if (busy) return
    selected = 0
    failed = null
    retesting = action === "retest"
    if (action === "next-page" || action === "read-again") {
      proposalPage = action === "next-page" ? proposalPage + 1 : 0
      await draw()
      console.info("[verified-loop] proposal action " + action)
      return
    }
    if (action !== "retest") proposalPage = 0
    if (action === "home") {
      voice = undefined
      page = { mode: "HOME" }
      startId = null
      decision = null
      await draw()
      return
    }
    if (action === "next-item") {
      if (page.mode === "WORKFLOWS" || page.mode === "RESUME") {
        page.index = (page.index + 1) % page.items.length
      }
      await draw()
      return
    }
    if (retesting) {
      await draw()
      console.info("[verified-loop] recheck choices ready")
      console.info("[verified-loop] proposal action retest")
      return
    }

    busy = action
    try {
      if (action !== "voice-next" && action !== "voice-cancel") await draw()
      if (action.startsWith("voice-")) await voiceAction(action)
      else await update(action)
    } catch {
      if (action.startsWith("voice-") && action !== "voice-confirm") {
        mic.clear()
        voice = { kind: "error", reason: "Microphone unavailable. Check access or cancel." }
      } else {
        failed = action
      }
    } finally {
      busy = null
      await draw()
    }
  }

  window.addEventListener("pagehide", () => {
    voice = undefined
    mic.clear()
    void mic.stop().catch(() => {})
  })

  await draw()
  bridge.onEvenHubEvent(event => {
    if (event.audioEvent) {
      mic.append(event.audioEvent)
      return
    }
    const input = event.textEvent ?? event.sysEvent
    if (!input || busy) return
    const type = input.eventType
    console.info(`[verified-loop] input ${event.textEvent ? "text" : "system"} ${type}`)
    const report = () => console.error("[verified-loop] display update failed")
    if (type === OsEventTypeList.DOUBLE_CLICK_EVENT) {
      if (voice && !failed) {
        void apply("voice-cancel").catch(report)
        return
      }
      if (page.mode === "WORKFLOWS" || page.mode === "RESUME" || failed) {
        void apply("home").catch(report)
        return
      }
      void bridge.shutDownPageContainer(1).then(accepted => {
        if (!accepted) throw new Error("Even Hub rejected the exit request")
        console.info("[verified-loop] exit request accepted")
      }).catch(report)
      return
    }
    const { choices } = screenFor(page, busy, retesting, failed, proposalPage, voiceAvailable, voice)
    if (!choices.length) return
    if (type === OsEventTypeList.SCROLL_TOP_EVENT || type === OsEventTypeList.SCROLL_BOTTOM_EVENT) {
      const direction = type === OsEventTypeList.SCROLL_TOP_EVENT ? -1 : 1
      selected = Math.max(0, Math.min(choices.length - 1, selected + direction))
      void draw(true).catch(report)
    } else if (type === OsEventTypeList.CLICK_EVENT || type === undefined) {
      // The simulator omits the default event type on a system tap.
      void apply(choices[Math.min(selected, choices.length - 1)].action).catch(report)
    }
  })

  document.querySelector("#connection")!.textContent = "EviLoop is ready on the glasses display."
  console.info("[verified-loop] ready")
}

void waitForEvenAppBridge().then(run).catch(() => {
  document.querySelector("#connection")!.textContent = "The Even Hub display could not start."
  console.error("[verified-loop] startup failed")
})
