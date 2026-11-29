/** Keep native SDK text inside its fixed containers, including wide glyphs and long tokens. */
const glyphs = new Intl.Segmenter(undefined, { granularity: "grapheme" })

export function characters(value: string): string[] {
  return Array.from(glyphs.segment(value), entry => entry.segment)
}

function nativeWidth(value: string): number {
  return characters(value).reduce((width, char) => width +
    (/^[ ilI1.,:!'|]$/u.test(char) ? 7 : /^[MW@%&#]$/u.test(char) ? 17
      : /^[A-Za-z0-9?+()\/>-]$/u.test(char) ? 12 : 22), 0)
}

export function shorten(value: string, width: number, measure = nativeWidth): string {
  const line = value.replace(/\s+/gu, " ").trim()
  if (measure(line) <= width) return line
  const tail = "..."
  let result = ""
  for (const char of characters(line)) {
    if (measure(result + char + tail) > width) break
    result += char
  }
  return result.trimEnd() + tail
}

export function wrap(value: string, width: number, measure = nativeWidth): string[] {
  const lines: string[] = []
  for (const paragraph of value.split(/\r?\n/u)) {
    let line = ""
    for (const word of paragraph.trim().split(/\s+/u)) {
      const joined = line ? line + " " + word : word
      if (measure(joined) <= width) {
        line = joined
        continue
      }
      if (line) lines.push(line)
      line = ""
      for (const char of characters(word)) {
        if (line && measure(line + char) > width) {
          lines.push(line)
          line = ""
        }
        line += char
      }
    }
    lines.push(line)
  }
  return lines
}

export const BODY_WIDTH = 508
export const BODY_LINES = 3

export function nativeBody(value: string): string {
  const lines = wrap(value, BODY_WIDTH)
  if (lines.length > BODY_LINES) {
    lines[BODY_LINES - 1] = shorten(lines[BODY_LINES - 1] + "...", BODY_WIDTH)
  }
  return lines.slice(0, BODY_LINES).join("\n")
}
