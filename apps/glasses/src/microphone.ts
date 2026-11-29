import { AudioInputSource } from "@evenrealities/even_hub_sdk"
import type { EvenAppBridge, EvenHubEvent } from "@evenrealities/even_hub_sdk"

export const recordingSeconds = 15
const maxBytes = 32_000 * recordingSeconds

export function microphone(bridge: EvenAppBridge, onLimit: () => void) {
  const pcm = new Uint8Array(maxBytes)
  let length = 0
  let active = false
  let openRequested = false
  let deadline: ReturnType<typeof setTimeout> | undefined

  function append(event: NonNullable<EvenHubEvent["audioEvent"]>) {
    if (!active || event.source !== AudioInputSource.Glasses || length >= maxBytes) return
    const data = event.audioPcm.subarray(0, maxBytes - length)
    pcm.set(data, length)
    length += data.length
  }

  async function stop() {
    active = false
    clearTimeout(deadline)
    if (!openRequested) return
    for (let attempt = 0; attempt < 2; attempt++) {
      if (await bridge.audioControl(false, AudioInputSource.Glasses).catch(() => false)) {
        openRequested = false
        return
      }
    }
    throw new Error("Microphone did not stop")
  }

  function clear() {
    pcm.fill(0, 0, length)
    length = 0
  }

  async function start() {
    await stop()
    clear()
    active = true
    openRequested = true
    try {
      if (!await bridge.audioControl(true, AudioInputSource.Glasses)) throw new Error("Microphone unavailable")
      deadline = setTimeout(onLimit, recordingSeconds * 1000)
    } catch (error) {
      await stop().catch(() => {})
      clear()
      throw error
    }
  }

  function encode() {
    const chunks: string[] = []
    const even = length - length % 2
    for (let start = 0; start < even; start += 8192) {
      chunks.push(String.fromCharCode(...pcm.subarray(start, Math.min(even, start + 8192))))
    }
    return btoa(chunks.join(""))
  }

  return { append, start, stop, clear, encode }
}
