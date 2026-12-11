<script setup lang="ts">
/**
 * 本体关系图的 3D 星系渲染内核（对比验证用）。
 * 与 ECharts 内核同契约：只负责绘制、相机和选中态；工具栏、详情面板、全屏由外层 shell 负责。
 *
 * 刻意不引入 three.js：对象类型只有几十个，用 Canvas 2D 自己做透视投影即可，
 * 既能验证「3D 星系是否适合读本体关系」这个真问题，又不增加前端产物体积和 WebGL 兼容风险。
 */
import { onBeforeUnmount, onMounted, ref, watch, type PropType } from 'vue'
import { ONTOLOGY_STATUS_META } from './ontologyMeta'
import { ONTOLOGY_GRAPH_STATUS_ORDER, ontologyGraphIdentityColor } from './ontologyGraphOption'
import type { OntologySchemaGraphModel } from './ontologySchemaGraphData'
import type { OntologyObjectTypeStatus } from '../../types'

const props = defineProps({
  model: { type: Object as PropType<OntologySchemaGraphModel>, required: true },
  selectedName: { type: String, default: '' }
})

const emit = defineEmits(['select', 'zoomChange'])

const containerRef = ref<HTMLDivElement | null>(null)

/** 状态色：与 ECharts 浅色系同语义，换成深空背景上能发光的版本 */
const STATUS_COLOR: Record<OntologyObjectTypeStatus, string> = {
  certified: '#46d4dc',
  experimental: '#f0a83c',
  draft: '#8b9bb4',
  deprecated: '#5b6579'
}

const STATUS_ORDER: OntologyObjectTypeStatus[] = ['certified', 'experimental', 'draft', 'deprecated']

const LABEL_FONT = '500 11px ui-sans-serif, system-ui, "PingFang SC", "Microsoft YaHei", sans-serif'
const LABEL_FONT_FOCUS = '600 12px ui-sans-serif, system-ui, "PingFang SC", "Microsoft YaHei", sans-serif'

// 相机常量：FOCAL 决定透视强度，BASE_DIST 是 100% 缩放对应的机位距离
const FOCAL = 760
const BASE_DIST = 330
const MIN_DIST = 150
const MAX_DIST = 960
const PHI_LIMIT = 1.25

interface Node3D {
  id: string
  name: string
  status: OntologyObjectTypeStatus
  degree: number
  x: number
  y: number
  z: number
  vx: number
  vy: number
  vz: number
  /** 最近一帧的投影结果 */
  sx: number
  sy: number
  depth: number
  scale: number
}

interface Edge3D {
  source: number
  target: number
  label: string
}

interface Star {
  x: number
  y: number
  z: number
  size: number
}

let canvas: HTMLCanvasElement | null = null
let ctx: CanvasRenderingContext2D | null = null
let resizeObserver: ResizeObserver | null = null
let raf = 0
let lastFrameAt = 0
// 按需渲染：只有镜头还在缓动、力导还在跑，或有显式请求时才继续排帧；空闲时彻底停掉 rAF
let needsRender = true
// 背景渐变与尺寸绑定，resize 时置空重建
let bgGradient: CanvasGradient | null = null
// 光球贴图缓存：按颜色预生成一次，避免每帧重建径向渐变
const glowSprites = new Map<string, HTMLCanvasElement>()
let viewW = 0
let viewH = 0
let dpr = 1

let nodes: Node3D[] = []
let edges: Edge3D[] = []
let adjacency: number[][] = []
let stars: Star[] = []

// 力导只在开头跑几百帧，沉降后停算；渲染循环另有按需停止，见 requestRender
let layoutHeat = 0
// 多状态才用状态色；只有一种状态时按对象 id 分配身份色，避免整张图糊成一个颜色
let useStatusColor = false
let selectedIndex = -1
let hoverIndex = -1

// 相机：cam 是当前值，goal 是目标值，每帧插值 → 所有镜头运动自带缓动
const cam = { theta: 0.72, phi: 0.34, dist: BASE_DIST }
const goal = { theta: 0.72, phi: 0.34, dist: BASE_DIST }

const clamp = (value: number, min: number, max: number) => Math.min(max, Math.max(min, value))

const hexToRgba = (hex: string, alpha: number) => {
  const value = hex.replace('#', '')
  const red = parseInt(value.slice(0, 2), 16)
  const green = parseInt(value.slice(2, 4), 16)
  const blue = parseInt(value.slice(4, 6), 16)
  return `rgba(${red}, ${green}, ${blue}, ${alpha})`
}

const notifyZoom = () => emit('zoomChange', Math.round((BASE_DIST / cam.dist) * 100))

const GLOW_SPRITE_SIZE = 256

/** 预生成一张光球贴图（外晕 + 白热内核）：每帧只做 drawImage 缩放，不再创建渐变对象 */
const glowSprite = (color: string): HTMLCanvasElement => {
  const cached = glowSprites.get(color)
  if (cached) return cached
  const size = GLOW_SPRITE_SIZE
  const sprite = document.createElement('canvas')
  sprite.width = size
  sprite.height = size
  const context = sprite.getContext('2d')
  if (context) {
    const center = size / 2
    const halo = context.createRadialGradient(center, center, 0, center, center, center)
    halo.addColorStop(0, hexToRgba(color, 0.5))
    halo.addColorStop(0.42, hexToRgba(color, 0.14))
    halo.addColorStop(1, hexToRgba(color, 0))
    context.fillStyle = halo
    context.fillRect(0, 0, size, size)

    // 内核半径取贴图的 0.28：贴图按外晕 3.4 倍缩放时，内核正好落在节点半径上
    const coreRadius = center * 0.28
    const core = context.createRadialGradient(
      center - coreRadius * 0.2,
      center - coreRadius * 0.25,
      coreRadius * 0.1,
      center,
      center,
      coreRadius
    )
    core.addColorStop(0, hexToRgba('#ffffff', 0.94))
    core.addColorStop(0.42, hexToRgba(color, 0.96))
    core.addColorStop(1, hexToRgba(color, 0.72))
    context.fillStyle = core
    context.beginPath()
    context.arc(center, center, coreRadius, 0, Math.PI * 2)
    context.fill()
  }
  glowSprites.set(color, sprite)
  return sprite
}

/** 黄金螺旋球面分布：确定性初始位置，同一个库每次打开形状一致，不会每次重新洗牌 */
const seedNodes = (count: number): Node3D[] => {
  const radius = 96 + Math.min(count, 60) * 1.6
  const golden = Math.PI * (3 - Math.sqrt(5))
  const seeded: Node3D[] = []
  for (let index = 0; index < count; index += 1) {
    const ratio = count === 1 ? 0 : index / (count - 1)
    const y = 1 - ratio * 2
    const ring = Math.sqrt(Math.max(0, 1 - y * y))
    const theta = golden * index
    const meta = props.model.nodes[index]
    if (!meta) continue
    const nodeData = meta.data
    seeded.push({
      id: nodeData.objectTypeName,
      name: nodeData.displayName || nodeData.objectTypeName,
      status: nodeData.status,
      degree: nodeData.degree,
      x: Math.cos(theta) * ring * radius,
      // 压扁 Y 轴 → 银河盘观感，比正球体更容易读出中心与外环
      y: y * radius * 0.46,
      z: Math.sin(theta) * ring * radius,
      vx: 0,
      vy: 0,
      vz: 0,
      sx: 0,
      sy: 0,
      depth: 0,
      scale: 1
    })
  }
  return seeded
}

const buildGraph = () => {
  nodes = seedNodes(props.model.nodes.length)
  const indexById = new Map<string, number>()
  nodes.forEach((node, index) => indexById.set(node.id, index))

  adjacency = nodes.map(() => [])
  edges = []
  for (const edge of props.model.edges) {
    const source = indexById.get(edge.source)
    const target = indexById.get(edge.target)
    if (source === undefined || target === undefined || source === target) continue
    edges.push({ source, target, label: edge.data.label || edge.data.relationName })
    adjacency[source]?.push(target)
    adjacency[target]?.push(source)
  }
  layoutHeat = 1
  useStatusColor =
    ONTOLOGY_GRAPH_STATUS_ORDER.filter(status => nodes.some(node => node.status === status)).length > 1
  selectedIndex = resolveSelectedIndex()
}

const resolveSelectedIndex = () => {
  if (!props.selectedName) return -1
  return nodes.findIndex(node => node.id === props.selectedName)
}

/** 背景星尘：固定伪随机，保证同一份数据每次看到的星空一致 */
const buildStars = () => {
  let seed = 20260101
  const random = () => {
    seed = (seed * 1103515245 + 12345) % 2147483648
    return seed / 2147483648
  }
  const generated: Star[] = []
  for (let index = 0; index < 240; index += 1) {
    const theta = random() * Math.PI * 2
    const phi = Math.acos(random() * 2 - 1)
    const radius = 760 + random() * 520
    generated.push({
      x: Math.sin(phi) * Math.cos(theta) * radius,
      y: Math.cos(phi) * radius,
      z: Math.sin(phi) * Math.sin(theta) * radius,
      size: 0.6 + random() * 1.2
    })
  }
  stars = generated
}

/** 世界坐标 → 屏幕坐标（绕 Y 转 theta，再绕 X 倾斜 phi，最后透视除法） */
const project = (x: number, y: number, z: number) => {
  const cosT = Math.cos(cam.theta)
  const sinT = Math.sin(cam.theta)
  const cosP = Math.cos(cam.phi)
  const sinP = Math.sin(cam.phi)
  const x1 = x * cosT - z * sinT
  const z1 = x * sinT + z * cosT
  const y2 = y * cosP - z1 * sinP
  const z2 = y * sinP + z1 * cosP
  const depth = z2 + cam.dist
  if (depth < 12) return null
  const scale = FOCAL / depth
  return {
    sx: viewW / 2 + x1 * scale,
    sy: viewH / 2 - y2 * scale,
    depth,
    scale
  }
}

/** 一小步力导：斥力 + 边弹簧 + 中心引力，几十个节点 O(n²) 完全够用 */
const stepLayout = () => {
  if (layoutHeat <= 0) return
  layoutHeat = Math.max(0, layoutHeat - 0.006)
  const count = nodes.length
  for (let i = 0; i < count; i += 1) {
    const a = nodes[i]
    if (!a) continue
    for (let j = i + 1; j < count; j += 1) {
      const b = nodes[j]
      if (!b) continue
      const dx = a.x - b.x
      const dy = a.y - b.y
      const dz = a.z - b.z
      const squared = dx * dx + dy * dy + dz * dz + 0.01
      const distance = Math.sqrt(squared)
      const push = 2600 / squared
      a.vx += (dx / distance) * push
      a.vy += (dy / distance) * push
      a.vz += (dz / distance) * push
      b.vx -= (dx / distance) * push
      b.vy -= (dy / distance) * push
      b.vz -= (dz / distance) * push
    }
  }
  for (const edge of edges) {
    const a = nodes[edge.source]
    const b = nodes[edge.target]
    if (!a || !b) continue
    const dx = b.x - a.x
    const dy = b.y - a.y
    const dz = b.z - a.z
    const distance = Math.hypot(dx, dy, dz) || 1
    const pull = (distance - 86) * 0.012
    a.vx += (dx / distance) * pull
    a.vy += (dy / distance) * pull
    a.vz += (dz / distance) * pull
    b.vx -= (dx / distance) * pull
    b.vy -= (dy / distance) * pull
    b.vz -= (dz / distance) * pull
  }
  for (const node of nodes) {
    node.vx -= node.x * 0.0028
    node.vy -= node.y * 0.0028
    node.vz -= node.z * 0.0028
    node.vx *= 0.86
    node.vy *= 0.86
    node.vz *= 0.86
    node.x += node.vx
    node.y += node.vy
    node.z += node.vz
  }
}

const drawBackground = (context: CanvasRenderingContext2D) => {
  if (!bgGradient) {
    bgGradient = context.createRadialGradient(viewW / 2, viewH * 0.46, 0, viewW / 2, viewH * 0.46, Math.max(viewW, viewH) * 0.72)
    bgGradient.addColorStop(0, '#121c30')
    bgGradient.addColorStop(0.55, '#080d18')
    bgGradient.addColorStop(1, '#04070d')
  }
  context.fillStyle = bgGradient
  context.fillRect(0, 0, viewW, viewH)

  for (const star of stars) {
    const point = project(star.x, star.y, star.z)
    if (!point) continue
    const alpha = clamp(1 - point.depth / 2400, 0.06, 0.6)
    context.fillStyle = `rgba(200, 220, 255, ${alpha})`
    context.fillRect(point.sx, point.sy, star.size, star.size)
  }
}

/** 边：背离球心弯曲的二次贝塞尔，末端补一个箭头，让方向在 3D 里也读得出来 */
const drawEdges = (context: CanvasRenderingContext2D) => {
  const focusActive = selectedIndex >= 0
  const neighbors = new Set<number>(focusActive ? adjacency[selectedIndex] || [] : [])
  if (selectedIndex >= 0) neighbors.add(selectedIndex)

  const painted: { source: Node3D; target: Node3D; label: string; active: boolean }[] = []
  for (const edge of edges) {
    const source = nodes[edge.source]
    const target = nodes[edge.target]
    if (!source || !target) continue
    const active = !focusActive || (neighbors.has(edge.source) && neighbors.has(edge.target))
    painted.push({ source, target, label: edge.label, active })
  }
  // 远边先画，近边后画，避免近处被远处盖住
  painted.sort((a, b) => (a.source.depth + a.target.depth) - (b.source.depth + b.target.depth))

  for (const edge of painted) {
    const alpha = edge.active ? 0.62 : 0.1
    context.strokeStyle = edge.active ? `rgba(140, 176, 226, ${alpha})` : `rgba(120, 140, 175, ${alpha})`
    context.lineWidth = edge.active ? 1.15 : 0.8
    const midX = (edge.source.sx + edge.target.sx) / 2
    const midY = (edge.source.sy + edge.target.sy) / 2
    // 控制点沿「中点相对画面中心」方向外推 → 弧线背离星系核心
    const awayX = midX - viewW / 2
    const awayY = midY - viewH / 2
    const awayLength = Math.hypot(awayX, awayY) || 1
    const bow = Math.hypot(edge.target.sx - edge.source.sx, edge.target.sy - edge.source.sy) * 0.16
    const controlX = midX + (awayX / awayLength) * bow
    const controlY = midY + (awayY / awayLength) * bow

    context.beginPath()
    context.moveTo(edge.source.sx, edge.source.sy)
    context.quadraticCurveTo(controlX, controlY, edge.target.sx, edge.target.sy)
    context.stroke()

    if (!edge.active) continue
    // 箭头指向 target，取曲线末端切线方向
    const tangentX = edge.target.sx - controlX
    const tangentY = edge.target.sy - controlY
    const tangentLength = Math.hypot(tangentX, tangentY) || 1
    const unitX = tangentX / tangentLength
    const unitY = tangentY / tangentLength
    const tipX = edge.target.sx - unitX * (edge.target.scale * 6 + 3)
    const tipY = edge.target.sy - unitY * (edge.target.scale * 6 + 3)
    const size = 4.4
    context.fillStyle = 'rgba(150, 188, 235, 0.78)'
    context.beginPath()
    context.moveTo(tipX, tipY)
    context.lineTo(tipX - unitX * size - unitY * size * 0.62, tipY - unitY * size + unitX * size * 0.62)
    context.lineTo(tipX - unitX * size + unitY * size * 0.62, tipY - unitY * size - unitX * size * 0.62)
    context.closePath()
    context.fill()
  }
}

const nodeColor = (node: Node3D): string =>
  useStatusColor ? STATUS_COLOR[node.status] ?? '#8b9bb4' : ontologyGraphIdentityColor(node.id)

const drawNodes = (context: CanvasRenderingContext2D) => {
  const focusActive = selectedIndex >= 0
  const neighbors = new Set<number>(focusActive ? adjacency[selectedIndex] || [] : [])
  if (selectedIndex >= 0) neighbors.add(selectedIndex)

  const ordered = nodes
    .map((node, index) => ({ node, index }))
    .sort((a, b) => b.node.depth - a.node.depth)
  for (const { node, index } of ordered) {
    const isFocus = index === selectedIndex
    const isNeighbor = neighbors.has(index)
    const dimmed = focusActive && !isNeighbor
    const radius = (7 + Math.min(node.degree, 6) * 1.7) * node.scale * (isFocus ? 1.3 : 1)
    const color = nodeColor(node)
    const alpha = dimmed ? 0.22 : node.status === 'deprecated' ? 0.72 : 1

    // 外晕 + 内核：用预生成的光球贴图缩放绘制，替代每帧创建径向渐变
    const haloRadius = radius * 3.4
    context.globalAlpha = alpha
    context.drawImage(glowSprite(color), node.sx - haloRadius, node.sy - haloRadius, haloRadius * 2, haloRadius * 2)
    context.globalAlpha = 1

    if (isFocus) {
      context.strokeStyle = 'rgba(147, 197, 253, 0.92)'
      context.lineWidth = 1.6
      context.beginPath()
      context.arc(node.sx, node.sy, radius + 4, 0, Math.PI * 2)
      context.stroke()
    }
  }
}

/** 标签：屏幕矩形贪心去重，度数高的先占位；选中节点强制显示且不参与去重 */
const drawLabels = (context: CanvasRenderingContext2D) => {
  const focusActive = selectedIndex >= 0
  const neighbors = new Set<number>(focusActive ? adjacency[selectedIndex] || [] : [])
  if (selectedIndex >= 0) neighbors.add(selectedIndex)

  const placed: { left: number; top: number; right: number; bottom: number }[] = []
  const ordered = [...nodes]
    .map((node, index) => ({ node, index }))
    .sort((a, b) => b.node.degree - a.node.degree)

  for (const { node, index } of ordered) {
    const isFocus = index === selectedIndex
    if (focusActive && !isFocus && !neighbors.has(index)) continue
    context.font = isFocus ? LABEL_FONT_FOCUS : LABEL_FONT
    const width = context.measureText(node.name).width
    const left = node.sx - width / 2
    const top = node.sy + node.scale * 9 + 6
    const right = left + width
    const bottom = top + 14

    if (!isFocus) {
      const overlapped = placed.some(rect => left < rect.right && right > rect.left && top < rect.bottom && bottom > rect.top)
      if (overlapped) continue
    }
    placed.push({ left, top, right, bottom })
    context.fillStyle = isFocus ? 'rgba(191, 219, 254, 0.98)' : 'rgba(224, 232, 244, 0.82)'
    context.textAlign = 'center'
    context.textBaseline = 'top'
    context.fillText(node.name, node.sx, top)
  }
}

/** 左下角状态图例：3D 里状态色是否还能分辨，是这次验证的关键判据之一 */
const drawLegend = (context: CanvasRenderingContext2D) => {
  const startX = 14
  context.font = '500 10.5px ui-sans-serif, system-ui, "PingFang SC", "Microsoft YaHei", sans-serif'
  context.textAlign = 'left'
  context.textBaseline = 'middle'
  if (!useStatusColor) {
    // 单状态时颜色不再表达状态，图例必须换口径，否则会误导
    context.fillStyle = 'rgba(150, 166, 190, 0.62)'
    context.fillText('颜色用于区分对象类型', startX, viewH - 16)
    return
  }
  let startY = viewH - 16 - STATUS_ORDER.length * 16
  for (const status of STATUS_ORDER) {
    context.fillStyle = STATUS_COLOR[status]
    context.beginPath()
    context.arc(startX + 4, startY, 3.4, 0, Math.PI * 2)
    context.fill()
    context.fillStyle = 'rgba(190, 204, 224, 0.78)'
    context.fillText(ONTOLOGY_STATUS_META[status].label, startX + 14, startY)
    startY += 16
  }
}

const render = () => {
  const context = ctx
  if (!context) return
  needsRender = false
  context.setTransform(dpr, 0, 0, dpr, 0, 0)
  context.clearRect(0, 0, viewW, viewH)

  // 相机缓动：所有点击/按钮触发的镜头变化都走这里，天然带缓动
  cam.theta += (goal.theta - cam.theta) * 0.16
  cam.phi += (goal.phi - cam.phi) * 0.16
  cam.dist += (goal.dist - cam.dist) * 0.16

  stepLayout()

  for (const node of nodes) {
    const point = project(node.x, node.y, node.z)
    if (point) {
      node.sx = point.sx
      node.sy = point.sy
      node.depth = point.depth
      node.scale = point.scale
    } else {
      node.sx = -1e4
      node.sy = -1e4
      node.depth = Number.MAX_SAFE_INTEGER
      node.scale = 0
    }
  }

  drawBackground(context)
  drawEdges(context)
  drawNodes(context)
  drawLabels(context)
  drawLegend(context)
}

/** 镜头是否已收敛到目标位：收敛后就不必再排帧 */
const cameraSettled = () =>
  Math.abs(goal.theta - cam.theta) < 0.0005 &&
  Math.abs(goal.phi - cam.phi) < 0.0005 &&
  Math.abs(goal.dist - cam.dist) < 0.2

const frame = (now: number) => {
  raf = 0
  // 限帧到 ~60fps：隐藏标签页回来时 first delta 不可信，直接丢弃
  if (now - lastFrameAt < 12) {
    raf = window.requestAnimationFrame(frame)
    return
  }
  lastFrameAt = now
  render()
  // 镜头还在缓动、力导还在跑，或这一帧期间有新请求时才继续；否则彻底停机，空闲 CPU 归零
  if (needsRender || layoutHeat > 0 || !cameraSettled()) {
    raf = window.requestAnimationFrame(frame)
    return
  }
  cam.theta = goal.theta
  cam.phi = goal.phi
  cam.dist = goal.dist
}

/** 唯一的渲染入口：置脏并在没有排帧时启动循环 */
const requestRender = () => {
  needsRender = true
  if (!raf) raf = window.requestAnimationFrame(frame)
}

const resize = (width: number, height: number) => {
  if (!canvas || width < 2 || height < 2) return
  viewW = width
  viewH = height
  dpr = Math.min(window.devicePixelRatio || 1, 2)
  canvas.width = Math.round(width * dpr)
  canvas.height = Math.round(height * dpr)
  canvas.style.width = `${width}px`
  canvas.style.height = `${height}px`
  // 背景渐变与画布尺寸绑定，换尺寸后必须重建
  bgGradient = null
  requestRender()
}

const hitTest = (clientX: number, clientY: number) => {
  const rect = canvas?.getBoundingClientRect()
  if (!rect) return -1
  const x = clientX - rect.left
  const y = clientY - rect.top
  let best = -1
  let bestDistance = Number.POSITIVE_INFINITY
  for (let index = 0; index < nodes.length; index += 1) {
    const node = nodes[index]
    if (!node || node.depth <= 0) continue
    const distance = Math.hypot(node.sx - x, node.sy - y)
    const radius = Math.max(14, (7 + Math.min(node.degree, 6) * 1.7) * node.scale)
    if (distance <= radius && distance < bestDistance) {
      bestDistance = distance
      best = index
    }
  }
  return best
}

// ---------- 指针交互：拖拽旋转 / 滚轮缩放 / 点击选中 ----------

let pointerDownAt: { x: number; y: number; theta: number; phi: number } | null = null

const onPointerDown = (event: PointerEvent) => {
  if (event.button !== 0) return
  pointerDownAt = { x: event.clientX, y: event.clientY, theta: goal.theta, phi: goal.phi }
  canvas?.setPointerCapture(event.pointerId)
}

const onPointerMove = (event: PointerEvent) => {
  // 指针序列可能被系统接管（触控手势、切窗、capture 丢失）只派发 cancel 不派发 up，
  // 因此这里用 buttons 兜底，避免未按键移动时仍持续旋转视角。
  if (pointerDownAt && event.buttons === 0) {
    pointerDownAt = null
    if (canvas) canvas.style.cursor = 'grab'
  }
  if (pointerDownAt) {
    const deltaX = event.clientX - pointerDownAt.x
    const deltaY = event.clientY - pointerDownAt.y
    goal.theta = pointerDownAt.theta - deltaX * 0.006
    goal.phi = clamp(pointerDownAt.phi + deltaY * 0.006, -PHI_LIMIT, PHI_LIMIT)
    requestRender()
    return
  }
  const index = hitTest(event.clientX, event.clientY)
  if (index === hoverIndex) return
  hoverIndex = index
  if (canvas) canvas.style.cursor = index >= 0 ? 'pointer' : 'grab'
}

const onPointerUp = (event: PointerEvent) => {
  const start = pointerDownAt
  pointerDownAt = null
  if (canvas?.hasPointerCapture(event.pointerId)) canvas.releasePointerCapture(event.pointerId)
  if (!start || event.button !== 0) return
  // 拖动超过阈值不当作点击，避免旋转时误选
  if (Math.hypot(event.clientX - start.x, event.clientY - start.y) > 4) return
  const index = hitTest(event.clientX, event.clientY)
  const node = index >= 0 ? nodes[index] : undefined
  if (node) emit('select', node.id)
}

/** 拖拽被浏览器/系统取消时不会派发 pointerup，必须显式复位拖拽态 */
const onPointerCancel = (event: PointerEvent) => {
  const hadDrag = pointerDownAt !== null
  pointerDownAt = null
  if (canvas?.hasPointerCapture(event.pointerId)) canvas.releasePointerCapture(event.pointerId)
  // 正常抬起也会触发 lostpointercapture，此时不应打断悬停光标
  if (!hadDrag) return
  hoverIndex = -1
  if (canvas) canvas.style.cursor = 'grab'
}

const onWheel = (event: WheelEvent) => {
  event.preventDefault()
  goal.dist = clamp(goal.dist * Math.exp(event.deltaY * 0.0012), MIN_DIST, MAX_DIST)
  cam.dist = goal.dist
  notifyZoom()
  requestRender()
}

const fitView = () => {
  let radius = 0
  for (const node of nodes) radius = Math.max(radius, Math.hypot(node.x, node.y, node.z))
  goal.dist = clamp(radius * 2.4 + 140, MIN_DIST, MAX_DIST)
  cam.dist = goal.dist
  notifyZoom()
  requestRender()
}

const resetCamera = () => {
  goal.theta = 0.72
  goal.phi = 0.34
  fitView()
}

// ---------- 对外契约：与 ECharts 内核保持一致 ----------

const relayout = () => {
  // 回到确定性螺旋种子再重新力导：与「自动布局」按钮语义一致
  nodes = seedNodes(props.model.nodes.length)
  layoutHeat = 1
  requestRender()
}

const zoomBy = (factor: number) => {
  goal.dist = clamp(goal.dist / factor, MIN_DIST, MAX_DIST)
  cam.dist = goal.dist
  notifyZoom()
  requestRender()
}

const focusNode = (name: string) => {
  const index = nodes.findIndex(node => node.id === name)
  if (index < 0) return
  const node = nodes[index]
  if (!node) return
  // 把相机转向该节点所在方位并靠近：验证 3D 里「找到并看清一个对象」的成本
  goal.theta = Math.atan2(node.x, node.z) + Math.PI * 0.2
  goal.phi = clamp(-node.y / 400, -PHI_LIMIT, PHI_LIMIT)
  goal.dist = clamp(BASE_DIST * 0.72, MIN_DIST, MAX_DIST)
  requestRender()
}

defineExpose({
  relayout,
  resetView: resetCamera,
  zoomIn: () => zoomBy(1.2),
  zoomOut: () => zoomBy(1 / 1.2),
  focusNode
})

watch(
  () => props.model,
  () => {
    buildGraph()
    fitView()
    requestRender()
  }
)

watch(
  () => props.selectedName,
  () => {
    selectedIndex = resolveSelectedIndex()
    requestRender()
  }
)

onMounted(() => {
  const container = containerRef.value
  if (!container) return
  canvas = document.createElement('canvas')
  canvas.style.display = 'block'
  canvas.style.cursor = 'grab'
  container.appendChild(canvas)
  ctx = canvas.getContext('2d')

  canvas.addEventListener('pointerdown', onPointerDown)
  canvas.addEventListener('pointermove', onPointerMove)
  canvas.addEventListener('pointerup', onPointerUp)
  canvas.addEventListener('pointercancel', onPointerCancel)
  canvas.addEventListener('lostpointercapture', onPointerCancel)
  canvas.addEventListener('wheel', onWheel, { passive: false })

  buildStars()
  buildGraph()
  resize(container.clientWidth, container.clientHeight)
  fitView()
  notifyZoom()

  if (typeof ResizeObserver !== 'undefined') {
    resizeObserver = new ResizeObserver(() => {
      if (!container) return
      resize(container.clientWidth, container.clientHeight)
    })
    resizeObserver.observe(container)
  }

  requestRender()
})

onBeforeUnmount(() => {
  if (raf) window.cancelAnimationFrame(raf)
  raf = 0
  resizeObserver?.disconnect()
  resizeObserver = null
  canvas?.removeEventListener('pointerdown', onPointerDown)
  canvas?.removeEventListener('pointermove', onPointerMove)
  canvas?.removeEventListener('pointerup', onPointerUp)
  canvas?.removeEventListener('pointercancel', onPointerCancel)
  canvas?.removeEventListener('lostpointercapture', onPointerCancel)
  canvas?.removeEventListener('wheel', onWheel)
  canvas?.remove()
  canvas = null
  ctx = null
  nodes = []
  edges = []
  adjacency = []
})
</script>

<template>
  <div ref="containerRef" class="relative h-full w-full overflow-hidden bg-[#04070d]"></div>
</template>
