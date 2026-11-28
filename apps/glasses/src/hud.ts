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
import type { Mark, Screen } from "./view"

const stages = ["ACT", "FIX", "VERIFY", "CLOSE"]

function tile(width: number, height: number) {
  const canvas = document.createElement("canvas")
  canvas.width = width
  canvas.height = height
  const context = canvas.getContext("2d")
  if (!context) throw new Error("Canvas is unavailable")
  return { context, png: () => canvas.toDataURL("image/png").split(",")[1] }
}

function path(ctx: CanvasRenderingContext2D, points: [number, number][]) {
  ctx.beginPath()
  ctx.moveTo(...points[0])
  for (const point of points.slice(1)) ctx.lineTo(...point)
  ctx.stroke()
}

function heading(screen: Screen) {
  const { context: ctx, png } = tile(288, 104)
  ctx.font = "bold 13px sans-serif"
  ctx.lineWidth = 2
  for (const [index, label] of stages.entries()) {
    const x = 5 + index * 72
    const active = index === screen.stage
    const complete = index < screen.stage || (screen.stage === 3 && screen.mark === "verified" && active)
    ctx.fillStyle = active || complete ? "#ffffff" : "#a0a0a0"
    ctx.fillText(label, x + 10, 13)
    ctx.strokeStyle = active || complete ? "#dedede" : "#606060"
    ctx.beginPath()
    ctx.arc(x + 3, 28, active ? 4 : 3, 0, Math.PI * 2)
    if (complete) ctx.fill()
    else ctx.stroke()
    if (index !== 3) {
      ctx.strokeStyle = complete ? "#a0a0a0" : "#606060"
      path(ctx, [[x + 12, 28], [x + 66, 28]])
    }
  }
  ctx.fillStyle = "#ffffff"
  ctx.font = "bold 37px sans-serif"
  ctx.fillText(screen.title, 0, 84, 284)
  return png()
}

function symbol(mark: Mark) {
  const { context: ctx, png } = tile(168, 128)
  ctx.lineCap = "round"
  ctx.lineJoin = "round"
  ctx.lineWidth = 2
  ctx.strokeStyle = "#a0a0a0"
  ctx.beginPath()
  ctx.roundRect(5, 12, 158, 90, 9)
  ctx.stroke()
  if (mark === "signal") {
    path(ctx, [[78, 102], [78, 115], [59, 115], [109, 115], [90, 115], [90, 102]])
    ctx.fillStyle = "#a0a0a0"
    ctx.fillRect(139, 91, 12, 2)
  }

  ctx.strokeStyle = "#ffffff"
  ctx.lineWidth = 5
  switch (mark) {
    case "task":
      path(ctx, [[52, 44], [63, 55], [79, 36]])
      path(ctx, [[92, 48], [116, 48]])
      path(ctx, [[52, 69], [116, 69]])
      break
    case "signal":
      path(ctx, [[30, 59], [52, 59], [62, 42], [78, 78], [93, 52], [103, 64], [138, 64]])
      break
    case "waiting":
      ctx.beginPath()
      ctx.arc(84, 56, 26, 0, Math.PI * 2)
      ctx.stroke()
      path(ctx, [[84, 41], [84, 56], [98, 63]])
      break
    case "sync":
    case "retest":
      ctx.beginPath()
      ctx.arc(84, 56, 25, 0.08 * Math.PI, 0.88 * Math.PI)
      ctx.stroke()
      ctx.beginPath()
      ctx.arc(84, 56, 25, 1.08 * Math.PI, 1.88 * Math.PI)
      ctx.stroke()
      path(ctx, [[111, 33], [108, 47], [94, 43]])
      path(ctx, [[57, 79], [60, 65], [74, 69]])
      if (mark === "retest") {
        ctx.lineWidth = 3
        path(ctx, [[72, 54], [80, 62], [96, 49]])
      }
      break
    case "fix":
      path(ctx, [[98, 36], [108, 30], [109, 41], [99, 52], [88, 52], [67, 75], [58, 67], [80, 44], [80, 33], [89, 27], [91, 38], [98, 36]])
      break
    case "verified":
      ctx.lineWidth = 8
      path(ctx, [[58, 55], [77, 74], [112, 38]])
      break
    case "warning":
      path(ctx, [[84, 27], [113, 77], [55, 77], [84, 27]])
      path(ctx, [[84, 43], [84, 57]])
      ctx.fillStyle = "#ffffff"
      ctx.fillRect(82, 65, 4, 4)
      break
  }
  return png()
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

function buttonLabel(label: string, focused: boolean) {
  return focused ? ">  " + label : label
}

function textLayout(screen: Screen, selected: number, graphics: boolean) {
  const controls = screen.choices.map(({ label }, index) => text(
    "action-" + index, 5 + index, 24 + 272 * index, 198, 256, 48,
    buttonLabel(label, index === selected), index === selected ? 4 : 2,
    { borderWidth: 2, borderColor: 11, borderRadius: 5, paddingLength: 8 },
  ))
  const direction = screen.choices.length > 1 ? "Scroll to select / Tap to confirm"
    : screen.choices.length === 1 ? "Tap to confirm" : "Double-tap to exit"
  const nodes = [
    text("input", 7, 0, 0, 576, 288, "", 0, { isEventCapture: 1 }),
    text("detail", 3, 24, 116, graphics ? 340 : 528, 58, screen.detail, 4),
    text("context", 4, 24, 165, 340, 33, screen.context ?? "", 2),
    text("gesture", 10, 24, 251, 528, 37, direction, 2),
    ...controls,
  ]
  if (!graphics) {
    nodes.unshift(
      text("step", 1, 24, 20, 528, 32, stages[screen.stage], 2),
      text("title", 2, 24, 70, 528, 36, screen.title, 4),
    )
  }
  return nodes
}

const imageLayout = [
  new ImageContainerProperty({
    containerName: "heading", containerID: 8, xPosition: 24, yPosition: 20, width: 288, height: 104,
  }),
  new ImageContainerProperty({
    containerName: "symbol", containerID: 9, xPosition: 384, yPosition: 38, width: 168, height: 128,
  }),
]

export function createHud(bridge: EvenAppBridge) {
  let started = false
  let graphics = true

  async function mount(screen: Screen, selected: number) {
    const textObject = textLayout(screen, selected, graphics)
    const imageObject = graphics ? imageLayout : []
    const layout = { containerTotalNum: textObject.length + imageObject.length, textObject, imageObject }
    if (!started) {
      const result = await bridge.createStartUpPageContainer(new CreateStartUpPageContainer(layout))
      if (result !== 0) throw new Error(`Even Hub startup returned ${result}`)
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
          containerID: 5 + index, containerName: "action-" + index,
          content: buttonLabel(label, focused), textColor: focused ? 4 : 2,
          contentOffset: 0, contentLength: 0,
        })) && updated
      }
      if (updated) return
    }
    try {
      await mount(screen, selected)
      if (!graphics) return
      const images = [heading(screen), symbol(screen.mark)]
      for (const [index, imageData] of images.entries()) {
        const { containerID, containerName } = imageLayout[index]
        const result = await bridge.updateImageRawData(new ImageRawDataUpdate({
          imageData, containerID, containerName,
        }))
        if (!ImageRawDataUpdateResult.isSuccess(result)) throw new Error("Even Hub did not display the image")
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
