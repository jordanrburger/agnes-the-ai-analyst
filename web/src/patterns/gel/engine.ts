import { GEL_FRAGMENT, GEL_VERTEX } from './shader'

export type GelState =
  | 'idle'
  | 'thinking'
  | 'working'
  | 'responding'
  | 'success'
  | 'attention'
  | 'error'
  | 'sleeping'
  | 'paused'
  | 'draft'

export interface GelOptions {
  color: string
  color2: string
  shape: number
  state: GelState
  size: number
  calm: boolean
}

export interface GelBot {
  el: HTMLCanvasElement
  update: (options: Partial<GelOptions>) => void
  destroy: () => void
}

interface Preset {
  look?: boolean
  yaw?: number
  pitch?: number
  gaze?: [number, number]
  open?: number
  glow?: [number, number, number]
  hop?: number
  mouth?: [number, number, number]
  talk?: boolean
  happy?: number
  jumpEvery?: number
  wide?: number
  wiggle?: number
  worry?: number
  desat?: number
  shake?: number
  sleep?: number
  breathe?: boolean
  still?: boolean
  alpha?: number
  sweep?: boolean
  sway?: boolean
}

const PRESETS: Record<GelState, Preset> = {
  idle: { look: true },
  thinking: {
    pitch: -0.2,
    yaw: 0.2,
    gaze: [0.7, 0.8],
    open: 0.82,
    glow: [0.05, 0.3, 2.6],
    sway: true,
  },
  working: {
    hop: 0.95,
    pitch: 0.12,
    gaze: [0, -0.55],
    open: 0.72,
    mouth: [1, 0.6, 0],
  },
  responding: {
    pitch: 0.02,
    gaze: [0, -0.1],
    talk: true,
    sweep: true,
  },
  success: { happy: 1, mouth: [1, 1, 0] },
  attention: { yaw: 0, pitch: -0.04, gaze: [0, 0], wide: 1, mouth: [1, 0, 0.55], wiggle: 4 },
  error: { pitch: 0.2, gaze: [0, -0.6], worry: 1, mouth: [1, -0.9, 0], desat: 0.35 },
  sleeping: { pitch: 0.3, yaw: 0, sleep: 1, breathe: true, desat: 0.1 },
  paused: { pitch: 0.3, yaw: 0, sleep: 1, desat: 0.85, still: true },
  draft: { look: true, alpha: 0.78, desat: 0.6 },
}

const UNIFORMS = [
  'col',
  'col2',
  'dark',
  'shape',
  'yaw',
  'pitch',
  'roll',
  'lift',
  'squash',
  'px',
  'eyeOpen',
  'eyeHappy',
  'eyeWorry',
  'eyeWide',
  'eyeSleep',
  'glow',
  'desat',
  'alpha',
  'gaze',
  'mouthAmt',
  'mouthCurve',
  'mouthOpen',
  'sweep',
  'sweepPhase',
] as const

type Uniform = (typeof UNIFORMS)[number]

interface Renderer {
  gl: WebGL2RenderingContext
  canvas: HTMLCanvasElement
  u: Record<Uniform, WebGLUniformLocation | null>
}

const MAX_PX = 512

let renderer: Renderer | null | undefined

function compile(gl: WebGL2RenderingContext, type: number, source: string): WebGLShader | null {
  const shader = gl.createShader(type)
  if (!shader) return null
  gl.shaderSource(shader, source)
  gl.compileShader(shader)
  return gl.getShaderParameter(shader, gl.COMPILE_STATUS) ? shader : null
}

function createRenderer(): Renderer | null {
  if (typeof document === 'undefined') return null
  try {
    const canvas = document.createElement('canvas')
    canvas.width = canvas.height = MAX_PX
    const gl = canvas.getContext('webgl2', {
      premultipliedAlpha: true,
      alpha: true,
      antialias: false,
      preserveDrawingBuffer: true,
    })
    if (!gl) return null
    const vs = compile(gl, gl.VERTEX_SHADER, GEL_VERTEX)
    const fs = compile(gl, gl.FRAGMENT_SHADER, GEL_FRAGMENT)
    const program = gl.createProgram()
    if (!vs || !fs || !program) return null
    gl.attachShader(program, vs)
    gl.attachShader(program, fs)
    gl.linkProgram(program)
    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) return null
    gl.useProgram(program)
    gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer())
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW)
    const at = gl.getAttribLocation(program, 'p')
    gl.enableVertexAttribArray(at)
    gl.vertexAttribPointer(at, 2, gl.FLOAT, false, 0, 0)
    const u = Object.fromEntries(
      UNIFORMS.map((n) => [n, gl.getUniformLocation(program, n)]),
    ) as Renderer['u']
    return { gl, canvas, u }
  } catch {
    return null
  }
}

function getRenderer(): Renderer | null {
  if (renderer === undefined) renderer = createRenderer()
  return renderer
}

export const gelSupported = (): boolean => getRenderer() !== null

const srgb = (hex: string): [number, number, number] => [
  parseInt(hex.slice(1, 3), 16) / 255,
  parseInt(hex.slice(3, 5), 16) / 255,
  parseInt(hex.slice(5, 7), 16) / 255,
]

const rnd = (a: number, b: number) => a + Math.random() * (b - a)
const ease = (cur: number, target: number, k: number, dt: number) =>
  cur + (target - cur) * (1 - Math.exp(-k * dt))
const pulse = (t: number, period: number) =>
  0.5 - 0.5 * Math.cos(((t % period) / period) * Math.PI * 2)

interface Bot {
  el: HTMLCanvasElement
  ctx: CanvasRenderingContext2D | null
  o: GelOptions
  rgb: [number, number, number]
  rgb2: [number, number, number]
  visible: boolean
  drawn: string
  yaw: number
  pitch: number
  ty: number
  tp: number
  nextLook: number
  blinkAt: number
  blink: number
  extraBlinks: number
  hop: number
  spinHop: boolean
  spin: number
  shakeFor: number
  clock: number
  gx: number
  gy: number
  open: number
  happy: number
  worry: number
  wide: number
  sleep: number
  glow: number
  desat: number
  alpha: number
  mAmt: number
  mCurve: number
  mOpen: number
  sweep: number
  sweepPhase: number
  lift: number
  squash: number
  roll: number
  shake: number
  life: string
  attached: boolean
  observer?: IntersectionObserver
}

const bots = new Set<Bot>()
let pointer: { x: number; y: number; t: number } | null = null
let listening = false
let frame = 0
let last = 0

const reducedMotion = () =>
  typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches

function onPointer(e: PointerEvent) {
  pointer = { x: e.clientX, y: e.clientY, t: performance.now() }
}

function lifeState(b: Bot): GelState {
  const host = b.el.closest('.avatar-life')
  const cls = host?.className ?? ''
  if (cls !== b.life) {
    if (cls.includes('is-hop') && !b.life.includes('is-hop') && b.hop < 0) {
      b.hop = 0
      b.spinHop = false
    }
    if (cls.includes('is-flinch') && !b.life.includes('is-flinch')) b.shakeFor = 0.45
    if (cls.includes('is-blink') && !b.life.includes('is-blink')) {
      b.blinkAt = 0
      b.extraBlinks = 1
    }
    b.life = cls
  }
  return cls.includes('is-dozing') && b.o.state === 'idle' ? 'sleeping' : b.o.state
}

function step(b: Bot, dt: number, now: number) {
  const state = lifeState(b)
  const S = PRESETS[state]
  b.clock += dt
  let ty = S.yaw ?? b.ty
  let tp = S.pitch ?? b.tp
  if (S.look && !b.o.calm) {
    b.nextLook -= dt
    if (b.nextLook <= 0) {
      b.ty = (Math.random() < 0.5 ? -1 : 1) * rnd(0.25, 0.6)
      b.tp = rnd(-0.25, 0.1)
      b.nextLook = rnd(2.2, 4.5)
    }
    ty = b.ty
    tp = b.tp
  } else if (S.look) {
    ty = 0.22
    tp = -0.06
  }
  let gx = S.gaze ? S.gaze[0] : ty * 0.6
  let gy = S.gaze ? S.gaze[1] : -tp * 0.6
  if (pointer && now - pointer.t < 4000 && !S.still && !S.sleep) {
    const r = b.el.getBoundingClientRect()
    const dx = pointer.x - (r.left + r.width / 2)
    const dy = pointer.y - (r.top + r.height / 2)
    const dist = Math.hypot(dx, dy)
    const reach = Math.max(150, r.width * 3.4)
    if (dist < reach) {
      const k = (1 - dist / reach) * (state === 'idle' || state === 'draft' ? 1 : 0.5)
      const py = Math.max(-0.75, Math.min(0.75, (dx / reach) * 1.7))
      const pp = Math.max(-0.5, Math.min(0.45, (dy / reach) * 1.3))
      ty = ty * (1 - k) + py * k
      tp = tp * (1 - k) + pp * k
      gx = gx * (1 - k) + py * 1.1 * k
      gy = gy * (1 - k) - pp * 1.1 * k
    }
  }
  b.yaw = ease(b.yaw, ty, 4.2, dt)
  b.pitch = ease(b.pitch, tp, 4.2, dt)
  b.gx = ease(b.gx, gx, 7, dt)
  b.gy = ease(b.gy, gy, 7, dt)
  b.happy = ease(b.happy, S.happy ?? 0, 9, dt)
  b.worry = ease(b.worry, S.worry ?? 0, 7, dt)
  b.wide = ease(b.wide, S.wide ?? 0, 7, dt)
  b.sleep = ease(b.sleep, S.sleep ?? 0, 5, dt)
  b.desat = ease(b.desat, S.desat ?? 0, 4, dt)
  b.alpha = ease(b.alpha, S.alpha ?? 1, 4, dt)
  b.glow = ease(
    b.glow,
    S.glow ? S.glow[0] + (S.glow[1] - S.glow[0]) * pulse(b.clock, S.glow[2]) : 0,
    6,
    dt,
  )
  let [mAmt, mCurve, mOpen] = S.mouth ?? [0, 0, 0]
  if (S.talk) {
    mAmt = 1
    mCurve = 0.3
    mOpen =
      0.25 + 0.75 * Math.abs(Math.sin(b.clock * 9.5)) * (Math.sin(b.clock * 1.7) > -0.6 ? 1 : 0.1)
  }
  b.mAmt = ease(b.mAmt, mAmt, 10, dt)
  b.mCurve = ease(b.mCurve, mCurve, 10, dt)
  b.mOpen = ease(b.mOpen, mOpen, 18, dt)
  b.sweep = ease(b.sweep, S.sweep ? 1 : 0, 6, dt)
  b.sweepPhase = (b.sweepPhase + dt / 1.6) % 1
  b.blinkAt -= dt
  if (!S.sleep && !S.happy) {
    if (b.blinkAt <= 0) {
      b.blink = Math.min(1, b.blink + dt / 0.06)
      if (b.blinkAt < -0.14) {
        b.blinkAt = b.extraBlinks > 0 ? 0.12 : rnd(b.o.calm ? 4 : 2.5, b.o.calm ? 8 : 5.5)
        b.extraBlinks = Math.max(0, b.extraBlinks - 1)
      }
    } else b.blink = Math.max(0, b.blink - dt / 0.07)
  } else b.blink = 0
  b.open = ease(b.open, S.open ?? 1, 9, dt) * (1 - b.blink)
  let lift = 0
  let squash = 1
  let roll = -b.yaw * 0.08
  let spin = 0
  const hopEvery = S.hop ? (b.o.calm ? S.hop * 1.7 : S.hop) : 0
  if (hopEvery && b.hop < 0 && b.clock % hopEvery < dt) b.hop = 0
  if (S.jumpEvery && b.hop < 0 && b.clock % S.jumpEvery < dt) {
    b.hop = 0
    b.spinHop = !b.o.calm
  }
  if (b.hop >= 0) {
    const dur = S.hop ? 0.5 : 0.62
    const height = S.hop ? (b.o.calm ? 0.12 : 0.18) : 0.4
    b.hop += dt
    const u = b.hop / dur
    if (u >= 1) {
      b.hop = -1
      b.spinHop = false
    } else if (u < 0.16) squash = 1 - 0.14 * Math.sin((u / 0.16) * Math.PI)
    else if (u < 0.84) {
      const v = (u - 0.16) / 0.68
      lift = Math.sin(v * Math.PI) * height
      squash = 1 + 0.07 * Math.sin(v * Math.PI)
      if (b.spinHop) spin = v * Math.PI * 2
    } else squash = 1 - 0.1 * Math.sin(((u - 0.84) / 0.16) * Math.PI)
  }
  if (S.wiggle) {
    const w = b.clock % S.wiggle
    if (w < 0.9) roll += Math.sin((w / 0.9) * Math.PI * 4) * 0.13 * Math.sin((w / 0.9) * Math.PI)
  }
  b.shake = 0
  if (b.shakeFor > 0) {
    const w = 0.45 - b.shakeFor
    b.shake = Math.sin((w / 0.45) * Math.PI * 6) * 0.12 * (1 - w / 0.45)
    b.shakeFor -= dt
  }
  if (S.breathe) squash = 1 + 0.018 * Math.sin(b.clock * 1.6)
  if (S.sway) roll += Math.sin(b.clock * 1.1) * 0.05
  if (S.talk) lift += 0.02 * Math.abs(Math.sin(b.clock * 4.8))
  b.lift = lift
  b.squash = squash
  b.roll = roll
  b.spin = spin
}

function draw(b: Bot) {
  const r = getRenderer()
  if (!r || !b.ctx) return
  const w = b.el.width
  const key =
    [
      b.yaw + b.spin + b.shake,
      b.pitch,
      b.roll,
      b.lift,
      b.squash,
      b.open,
      b.happy,
      b.worry,
      b.wide,
      b.sleep,
      b.glow,
      b.desat,
      b.alpha,
      b.gx,
      b.gy,
      b.mAmt,
      b.mCurve,
      b.mOpen,
      b.sweep,
      b.sweepPhase,
    ]
      .map((v) => v.toFixed(3))
      .join(',') + document.documentElement.dataset.theme
  if (key === b.drawn) return
  b.drawn = key
  const { gl, u, canvas } = r
  gl.viewport(0, 0, w, w)
  gl.uniform3fv(u.col, b.rgb)
  gl.uniform3fv(u.col2, b.rgb2)
  gl.uniform1f(u.dark, document.documentElement.dataset.theme === 'dark' ? 1 : 0)
  gl.uniform1f(u.shape, b.o.shape)
  gl.uniform1f(u.yaw, b.yaw + b.spin + b.shake)
  gl.uniform1f(u.pitch, b.pitch)
  gl.uniform1f(u.roll, b.roll)
  gl.uniform1f(u.lift, b.lift)
  gl.uniform1f(u.squash, b.squash)
  gl.uniform1f(u.px, 2 / w)
  gl.uniform1f(u.eyeOpen, b.open)
  gl.uniform1f(u.eyeHappy, b.happy)
  gl.uniform1f(u.eyeWorry, b.worry)
  gl.uniform1f(u.eyeWide, b.wide)
  gl.uniform1f(u.eyeSleep, b.sleep)
  gl.uniform1f(u.glow, b.glow)
  gl.uniform1f(u.desat, b.desat)
  gl.uniform1f(u.alpha, b.alpha)
  gl.uniform2f(u.gaze, b.gx, b.gy)
  gl.uniform1f(u.mouthAmt, b.mAmt)
  gl.uniform1f(u.mouthCurve, b.mCurve)
  gl.uniform1f(u.mouthOpen, b.mOpen)
  gl.uniform1f(u.sweep, b.sweep)
  gl.uniform1f(u.sweepPhase, Math.min(1, b.sweepPhase * 1.45))
  gl.clearColor(0, 0, 0, 0)
  gl.clear(gl.COLOR_BUFFER_BIT)
  gl.drawArrays(gl.TRIANGLES, 0, 3)
  b.ctx.clearRect(0, 0, w, w)
  b.ctx.drawImage(canvas, 0, MAX_PX - w, w, w, 0, 0, w, w)
}

function settle(b: Bot) {
  for (let i = 0; i < 60; i++) step(b, 1 / 15, performance.now())
  b.blink = 0
  b.open = PRESETS[b.o.state].open ?? 1
  draw(b)
}

const FRAME_MS = 33

function tick(now: number) {
  frame = 0
  if (now - last < FRAME_MS - 2) {
    schedule()
    return
  }
  const dt = Math.min(0.05, (now - last) / 1000)
  last = now
  const still = reducedMotion()
  for (const b of bots) {
    if (!b.el.isConnected) {
      if (b.attached) {
        b.observer?.disconnect()
        bots.delete(b)
      }
      continue
    }
    b.attached = true
    if (!b.visible) continue
    if (still) continue
    step(b, dt, now)
    draw(b)
  }
  if (bots.size > 0 && !still) schedule()
}

function schedule() {
  if (frame || typeof requestAnimationFrame !== 'function') return
  frame = requestAnimationFrame(tick)
}

function onVisibility() {
  if (document.hidden) {
    if (frame) cancelAnimationFrame(frame)
    frame = 0
  } else {
    last = performance.now()
    schedule()
  }
}

function listen() {
  if (listening) return
  listening = true
  addEventListener('pointermove', onPointer, { passive: true })
  document.addEventListener('visibilitychange', onVisibility)
}

export function createGelBot(options: GelOptions): GelBot | null {
  if (!getRenderer()) return null
  const dpr = Math.min(2, typeof devicePixelRatio === 'number' ? devicePixelRatio : 1)
  const el = document.createElement('canvas')
  el.className = 'gel-bot'
  const px = Math.min(MAX_PX, Math.round(options.size * dpr))
  el.width = el.height = px
  el.style.width = el.style.height = `${options.size}px`
  const b: Bot = {
    el,
    ctx: el.getContext('2d'),
    o: { ...options },
    rgb: srgb(options.color),
    rgb2: srgb(options.color2),
    visible: true,
    drawn: '',
    yaw: options.calm ? 0.22 : rnd(-0.4, 0.4),
    pitch: -0.08,
    ty: 0.3,
    tp: -0.08,
    nextLook: rnd(0.5, 3),
    blinkAt: rnd(1, 4),
    blink: 0,
    extraBlinks: 0,
    hop: -1,
    spinHop: false,
    spin: 0,
    shakeFor: 0,
    clock: rnd(0, 10),
    gx: 0,
    gy: 0,
    open: 1,
    happy: 0,
    worry: 0,
    wide: 0,
    sleep: 0,
    glow: 0,
    desat: 0,
    alpha: 1,
    mAmt: 0,
    mCurve: 0,
    mOpen: 0,
    sweep: 0,
    sweepPhase: 0,
    lift: 0,
    squash: 1,
    roll: 0,
    shake: 0,
    life: '',
    attached: false,
  }
  el.addEventListener('click', () => {
    if (b.hop < 0) {
      b.hop = 0
      b.spinHop = !b.o.calm
    }
  })
  if (typeof IntersectionObserver === 'function') {
    b.observer = new IntersectionObserver(([entry]) => {
      b.visible = Boolean(entry?.isIntersecting)
    })
    b.observer.observe(el)
  }
  bots.add(b)
  listen()
  settle(b)
  last = performance.now()
  schedule()
  return {
    el,
    update(next) {
      const before = b.o
      b.o = { ...before, ...next }
      if (next.color && next.color !== before.color) b.rgb = srgb(next.color)
      if (next.color2 && next.color2 !== before.color2) b.rgb2 = srgb(next.color2)
      if (next.state && next.state !== before.state && next.state === 'success') {
        b.hop = 0
        b.spinHop = !b.o.calm
      }
      if (next.state && next.state !== before.state && next.state === 'error') b.shakeFor = 0.45
      b.drawn = ''
      if (reducedMotion()) settle(b)
      else schedule()
    },
    destroy() {
      b.observer?.disconnect()
      bots.delete(b)
    },
  }
}
