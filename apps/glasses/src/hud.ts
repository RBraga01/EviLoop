import {
  CreateStartUpPageContainer,
  ImageContainerProperty,
  ImageRawDataUpdate,
  ImageRawDataUpdateResult,
  RebuildPageContainer,
  TextContainerProperty,
  TextContainerUpgrade,
} from "@evenrealities/even_hub_sdk"
import type { EvenAppBridge } from "@evenrealities/even_hub_sdk"
import { nativeBody, shorten, wrap } from "./layout"
import type { Mark, Screen } from "./view"

const margin = 24
const panelWidth = 528
const tileWidth = panelWidth / 2
const headingHeight = 76

function drawMark(ctx: CanvasRenderingContext2D, mark: Mark) {
  ctx.save()
  ctx.translate(panelWidth - 33, 12)
  ctx.strokeStyle = "#ffffff"
  ctx.lineWidth = 2.5
  ctx.lineCap = "round"
  ctx.lineJoin = "round"
  ctx.beginPath()
  if (mark === "verified") {
    ctx.moveTo(4, 13)
    ctx.lineTo(12, 21)
    ctx.lineTo(28, 5)
  } else if (mark === "warning") {
    ctx.moveTo(3, 24)
    ctx.lineTo(15, 4)
    ctx.lineTo(27, 24)
    ctx.closePath()
    ctx.moveTo(15, 11)
    ctx.lineTo(15, 16)
    ctx.moveTo(15, 20)
    ctx.lineTo(15, 20.5)
  } else {
    ctx.arc(15, 13, 11, 0.1 * Math.PI, 1.85 * Math.PI)
    ctx.lineTo(28, 3)
    ctx.moveTo(28, 3)
    ctx.lineTo(26, 12)
    ctx.moveTo(9, 13)
    ctx.lineTo(14, 18)
    ctx.lineTo(21, 9)
  }
  ctx.stroke()
  ctx.restore()
}

function heading(screen: Screen): string[] {
  const canvas = document.createElement("canvas")
  canvas.width = panelWidth
  canvas.height = headingHeight
  const ctx = canvas.getContext("2d")
  if (!ctx) throw new Error("Canvas is unavailable")
  ctx.font = "600 31px sans-serif"
  ctx.textBaseline = "top"
  ctx.fillStyle = "#ffffff"
  const width = screen.mark ? panelWidth - 49 : panelWidth
  const measure = (line: string) => ctx.measureText(line).width
  const lines = wrap(screen.title, width - 4, measure)
  if (lines.length > 2) lines[1] = shorten(lines[1] + "...", width - 4, measure)
  for (const [index, line] of lines.slice(0, 2).entries()) ctx.fillText(line, 0, 4 + index * 35)
  if (screen.mark) drawMark(ctx, screen.mark)

  return [0, tileWidth].map(x => {
    const tile = document.createElement("canvas")
    tile.width = tileWidth
    tile.height = headingHeight
    tile.getContext("2d")!.drawImage(canvas, x, 0, tileWidth, headingHeight, 0, 0, tileWidth, headingHeight)
    return tile.toDataURL("image/png").split(",")[1]
  })
}

function text(
  name: string, id: number, x: number, y: number, width: number, height: number,
  content: string, textColor: number, extra: Partial<TextContainerProperty> = {},
) {
  return new TextContainerProperty({
    containerName: name, containerID: id, xPosition: x, yPosition: y,
    width, height, content, textColor, isEventCapture: 0, ...extra,
  })
}

function buttonLabel(label: string, focused: boolean, width: number) {
  return shorten((focused ? ">  " : "") + label, width - 20)
}

const actionIds = [5, 6, 11]

function actionWidth(screen: Screen) {
  return screen.choices.length < 2 ? panelWidth
    : Math.floor((panelWidth - 16 * (screen.choices.length - 1)) / screen.choices.length)
}

function textLayout(screen: Screen, selected: number, graphics: boolean) {
  const buttonWidth = actionWidth(screen)
  const controls = screen.choices.map(({ label }, index) => text(
    "action-" + index, actionIds[index], margin + (buttonWidth + 16) * index, 199, buttonWidth, 46,
    buttonLabel(label, index === selected, buttonWidth), index === selected ? 4 : 2,
    { borderWidth: 1, borderColor: 10, borderRadius: 5, paddingLength: 8 },
  ))
  const direction = screen.gesture ?? (screen.choices.length > 1 ? "Swipe to select / Tap to choose"
    : screen.choices.length === 1 ? "Tap to choose" : "")
  const joinProgress = !graphics && screen.choices.length === 3
  const contextWidth = screen.progress && !joinProgress ? 388 : panelWidth
  const context = joinProgress && screen.progress ? screen.progress + " / " + (screen.context ?? "") : screen.context
  const nodes = [
    text("input", 7, 0, 0, 576, 288, "", 0, { isEventCapture: 1 }),
    text("context", 1, margin, 15, contextWidth, 34, shorten(context ?? "", contextWidth - 6), 2),
    text("detail", 3, margin, 115, panelWidth, 83, nativeBody(screen.detail), 4),
    text("gesture", 10, margin, 249, panelWidth, 38, shorten(direction, 514), 2),
    ...controls,
  ]
  if (screen.progress && !joinProgress) {
    nodes.push(text("progress", 4, 435, 15, 117, 34, shorten(screen.progress, 111), 4))
  }
  if (!graphics) {
    nodes.push(text("title", 2, margin, 54, panelWidth, 62,
      nativeBody(screen.title).split("\n").slice(0, 2).join("\n"), 4))
  }
  return nodes
}

const imageLayout = [0, tileWidth].map((offset, index) => new ImageContainerProperty({
  containerName: "heading-" + index, containerID: 8 + index,
  xPosition: margin + offset, yPosition: 47, width: tileWidth, height: headingHeight,
}))

export function createHud(bridge: EvenAppBridge) {
  let started = false
  let graphics = true

  async function mount(screen: Screen, selected: number) {
    const textObject = textLayout(screen, selected, graphics)
    const imageObject = graphics ? imageLayout : []
    const layout = { containerTotalNum: textObject.length + imageObject.length, textObject, imageObject }
    if (!started) {
      const result = await bridge.createStartUpPageContainer(new CreateStartUpPageContainer(layout))
      if (result !== 0) throw new Error("Even Hub startup returned " + result)
      started = true
    } else if (!await bridge.rebuildPageContainer(new RebuildPageContainer(layout))) {
      throw new Error("Even Hub did not rebuild the display")
    }
  }

  return async function draw(screen: Screen, selected: number, focusOnly = false) {
    if (focusOnly && started) {
      let updated = true
      for (const [index, { label }] of screen.choices.entries()) {
        const focused = index === selected
        updated = await bridge.textContainerUpgrade(new TextContainerUpgrade({
          containerID: actionIds[index], containerName: "action-" + index,
          content: buttonLabel(label, focused, actionWidth(screen)), textColor: focused ? 4 : 2,
          contentOffset: 0, contentLength: 0,
        })) && updated
      }
      if (updated) return
    }
    try {
      await mount(screen, selected)
      if (!graphics) return
      for (const [index, imageData] of heading(screen).entries()) {
        const { containerID, containerName } = imageLayout[index]
        const result = await bridge.updateImageRawData(new ImageRawDataUpdate({
          imageData, containerID, containerName,
        }))
        if (!ImageRawDataUpdateResult.isSuccess(result)) throw new Error("Even Hub did not display the title")
      }
      console.info("[verified-loop] HUD graphics accepted")
    } catch (error) {
      if (!graphics) throw error
      graphics = false
      console.warn("[verified-loop] using native text fallback")
      await mount(screen, selected)
    }
  }
}
