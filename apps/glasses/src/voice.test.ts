import { describe, expect, it, vi } from "vitest"
import { AudioEvent, AudioInputSource } from "@evenrealities/even_hub_sdk"
import type { EvenAppBridge } from "@evenrealities/even_hub_sdk"
import { characters, nativeBody, wrap } from "./layout"
import { microphone } from "./microphone"
import { voiceScreen } from "./voice"

describe("Voice notes", () => {
  it("asks for an explicit confirmation after showing the whole transcript", () => {
    const draft = "Check the cable and close the door when the test is finished. ".repeat(15)
    const pages = Math.ceil(wrap(draft, 508).length / 3)
    const first = voiceScreen({ kind: "review", draft, page: 0 })
    const last = voiceScreen({ kind: "review", draft, page: pages - 1 })
    expect(first.choices.map(choice => choice.action)).toEqual(["voice-next", "voice-start", "voice-cancel"])
    expect(first.context).toContain("Not yet saved")
    expect(last.choices.map(choice => choice.action)).toEqual(["voice-confirm", "voice-start", "voice-cancel"])
    expect(last.detail.trim()).not.toBe("")
  })

  it("captures only glasses audio while recording and clears it on discard", async () => {
    const audioControl = vi.fn(async () => true)
    const mic = microphone({ audioControl } as unknown as EvenAppBridge, () => {})
    const glasses = new AudioEvent({ audioPcm: Uint8Array.of(1, 2), source: AudioInputSource.Glasses })
    const phone = new AudioEvent({ audioPcm: Uint8Array.of(3, 4), source: AudioInputSource.Phone })
    mic.append(glasses)
    await mic.start()
    mic.append(glasses)
    mic.append(phone)
    await mic.stop()
    mic.append(glasses)
    expect(mic.encode()).toBe("AQI=")
    expect(audioControl.mock.calls).toEqual([[true, AudioInputSource.Glasses], [false, AudioInputSource.Glasses]])
    mic.clear()
    expect(mic.encode()).toBe("")
  })
})

describe("Fixed display layout", () => {
  it("wraps long tokens without sacrificing graphemes or the end of a resolution", () => {
    const token = "M".repeat(140) + "e\u0301".repeat(60)
    expect(wrap(token, 508).join("")).toBe(token)
    expect(characters("e\u0301")).toHaveLength(1)
    expect(nativeBody(token).split("\n")).toHaveLength(3)
    expect(nativeBody(token)).toMatch(/\.\.\.$/)
  })
})
