import { useEffect, useRef, useState } from 'react'
import { useMotionEnv } from './motionEnv'

const VERTEX = `
attribute vec2 position;
varying vec2 vUv;
void main() {
  vUv = position * 0.5 + 0.5;
  gl_Position = vec4(position, 0.0, 1.0);
}
`

const FRAGMENT = `
precision mediump float;
varying vec2 vUv;
uniform float uTime;
uniform float uStrength;
uniform float uAspect;
uniform float uDetail;
uniform float uWarp;
uniform float uSheen;
uniform float uFollow;
uniform float uDark;
uniform vec2 uMouse;
uniform vec3 uColorA;
uniform vec3 uColorB;
uniform vec3 uColorC;

vec3 ramp(float x) {
  x = abs(fract(x) * 2.0 - 1.0);
  return x < 0.5 ? mix(uColorA, uColorB, x * 2.0) : mix(uColorB, uColorC, x * 2.0 - 1.0);
}

void main() {
  float t = uTime * 0.08;
  vec2 p = vUv * 2.0 - 1.0;
  p.x *= uAspect;
  vec2 m = uMouse;
  m.x *= uAspect;
  vec2 toward = p - m;
  float near = exp(-dot(toward, toward) * 1.2);
  p += toward * 0.45 * uFollow * near;
  vec2 q = p;
  for (int i = 1; i < 5; i++) {
    float f = float(i);
    q += uWarp * 0.32 / f * vec2(
      sin(q.y * f * 1.3 + t * f * 0.9 + f),
      cos(q.x * f * 1.1 - t * f * 0.7 + f * 1.7)
    );
  }
  float folds = sin(q.x * uDetail * 0.45 + q.y * uDetail * 0.3 + t * 1.6);
  float film = 0.5 + 0.5 * sin(dot(q, vec2(1.7, 2.3)) * 1.3 + t * 1.4);
  vec3 colour = ramp(0.35 * (0.5 + 0.5 * folds) + 0.45 * film);
  colour = mix(colour, uColorB, near * 0.25 * uFollow);
  float crest = pow(smoothstep(0.25, 1.0, 1.0 - abs(folds)), 2.0);
  float sheen = clamp(crest * uSheen * 2.0 + near * 0.25 * uFollow, 0.0, 1.0);
  vec3 lightBase = mix(colour, vec3(1.0), 0.5);
  vec3 darkBase = mix(colour, vec3(0.02, 0.025, 0.05), 0.55);
  colour = mix(lightBase, darkBase, uDark);
  colour = mix(colour, vec3(1.0), sheen * mix(0.7, 0.4, uDark));
  float alpha = uStrength;
  gl_FragColor = vec4(colour * alpha, alpha);
}
`

const TOKENS = ['--ai-light-a', '--ai-light-b', '--ai-light-c'] as const

function readColours(host: HTMLElement): [number, number, number][] {
  const probe = document.createElement('span')
  host.appendChild(probe)
  const ctx = document.createElement('canvas').getContext('2d', { willReadFrequently: true })
  const out = TOKENS.map((token) => {
    probe.style.color = `var(${token})`
    const css = getComputedStyle(probe).color
    if (!ctx) return [0.4, 0.5, 1] as [number, number, number]
    ctx.clearRect(0, 0, 1, 1)
    ctx.fillStyle = css
    ctx.fillRect(0, 0, 1, 1)
    const [r = 0, g = 0, b = 0] = ctx.getImageData(0, 0, 1, 1).data
    return [r / 255, g / 255, b / 255] as [number, number, number]
  })
  probe.remove()
  return out
}

function compile(gl: WebGLRenderingContext, type: number, source: string) {
  const shader = gl.createShader(type)
  if (!shader) return null
  gl.shaderSource(shader, source)
  gl.compileShader(shader)
  return gl.getShaderParameter(shader, gl.COMPILE_STATUS) ? shader : null
}

interface Look {
  strength: number
  detail: number
  warp: number
  sheen: number
  follow: number
}

const FRAME_MS = 66
const PIXEL_BUDGET = 120_000

function startIridescence(canvas: HTMLCanvasElement, look: Look, still: boolean) {
  const gl = canvas.getContext('webgl', { premultipliedAlpha: true, antialias: false })
  if (!gl) return null
  const vs = compile(gl, gl.VERTEX_SHADER, VERTEX)
  const fs = compile(gl, gl.FRAGMENT_SHADER, FRAGMENT)
  const program = gl.createProgram()
  if (!vs || !fs || !program) return null
  gl.attachShader(program, vs)
  gl.attachShader(program, fs)
  gl.linkProgram(program)
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) return null
  gl.useProgram(program)
  const buffer = gl.createBuffer()
  gl.bindBuffer(gl.ARRAY_BUFFER, buffer)
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW)
  const position = gl.getAttribLocation(program, 'position')
  gl.enableVertexAttribArray(position)
  gl.vertexAttribPointer(position, 2, gl.FLOAT, false, 0, 0)
  gl.enable(gl.BLEND)
  gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA)
  const u = (name: string) => gl.getUniformLocation(program, name)
  const uTime = u('uTime')
  const uMouse = u('uMouse')
  const uAspect = u('uAspect')
  const uDark = u('uDark')
  const colourUniforms = [u('uColorA'), u('uColorB'), u('uColorC')]
  gl.uniform1f(u('uStrength'), look.strength)
  gl.uniform1f(u('uDetail'), look.detail)
  gl.uniform1f(u('uWarp'), look.warp)
  gl.uniform1f(u('uSheen'), look.sheen)
  gl.uniform1f(u('uFollow'), look.follow)

  const host = canvas.parentElement ?? canvas
  const setColours = () => {
    readColours(host).forEach((rgb, i) => gl.uniform3f(colourUniforms[i] ?? null, ...rgb))
    gl.uniform1f(uDark, document.documentElement.dataset.theme === 'dark' ? 1 : 0)
  }
  setColours()

  let frame = 0
  let timer = 0
  let visible = true
  const mouse = { x: 0.4, y: 0.6 }
  const target = { x: 0.4, y: 0.6 }
  let last = 0
  const started = performance.now()

  const resize = () => {
    const area = Math.max(1, canvas.clientWidth * canvas.clientHeight)
    const scale = Math.min(0.5, Math.sqrt(PIXEL_BUDGET / area))
    const w = Math.max(1, Math.round(canvas.clientWidth * scale))
    const h = Math.max(1, Math.round(canvas.clientHeight * scale))
    if (canvas.width !== w || canvas.height !== h) {
      canvas.width = w
      canvas.height = h
      gl.viewport(0, 0, w, h)
      gl.uniform1f(uAspect, w / Math.max(1, h))
    }
  }

  const draw = (now: number) => {
    frame = 0
    resize()
    mouse.x += (target.x - mouse.x) * 0.09
    mouse.y += (target.y - mouse.y) * 0.09
    gl.uniform1f(uTime, still ? 12 : (now - started) / 1000)
    gl.uniform2f(uMouse, mouse.x, mouse.y)
    gl.clearColor(0, 0, 0, 0)
    gl.clear(gl.COLOR_BUFFER_BIT)
    gl.drawArrays(gl.TRIANGLES, 0, 3)
    last = now
    if (!still) schedule()
  }

  const tick = (now: number) => {
    frame = 0
    draw(now)
  }

  const cancel = () => {
    clearTimeout(timer)
    timer = 0
    if (frame) cancelAnimationFrame(frame)
    frame = 0
  }

  const schedule = () => {
    if (frame || timer || !visible || document.visibilityState === 'hidden') return
    timer = window.setTimeout(
      () => {
        timer = 0
        frame = requestAnimationFrame(tick)
      },
      Math.max(0, FRAME_MS - (performance.now() - last)),
    )
  }

  const onPointer = (e: PointerEvent) => {
    const box = canvas.getBoundingClientRect()
    target.x = ((e.clientX - box.left) / Math.max(1, box.width)) * 2 - 1
    target.y = 1 - ((e.clientY - box.top) / Math.max(1, box.height)) * 2
  }
  const onVisibility = () => (document.visibilityState === 'hidden' ? cancel() : schedule())
  const io = new IntersectionObserver(([entry]) => {
    visible = Boolean(entry?.isIntersecting)
    if (visible) schedule()
    else cancel()
  })
  io.observe(canvas)
  const themeWatch = new MutationObserver(() => {
    setColours()
    if (still) draw(performance.now())
  })
  themeWatch.observe(document.documentElement, {
    attributes: true,
    attributeFilter: ['data-theme', 'data-palette'],
  })
  const ro = new ResizeObserver(() => (still ? draw(performance.now()) : schedule()))
  ro.observe(canvas)
  if (!still) window.addEventListener('pointermove', onPointer, { passive: true })
  document.addEventListener('visibilitychange', onVisibility)
  draw(performance.now())

  return () => {
    cancel()
    io.disconnect()
    ro.disconnect()
    themeWatch.disconnect()
    window.removeEventListener('pointermove', onPointer)
    document.removeEventListener('visibilitychange', onVisibility)
    gl.getExtension('WEBGL_lose_context')?.loseContext()
  }
}

export interface IridescenceProps {
  strength?: number
  detail?: number
  warp?: number
  sheen?: number
  follow?: number
  fade?: 'circle' | 'none'
  className?: string
}

export function Iridescence({
  strength = 0.85,
  detail = 4,
  warp = 1.15,
  sheen = 0.14,
  follow = 1,
  fade = 'circle',
  className,
}: IridescenceProps) {
  const env = useMotionEnv()
  const canvas = useRef<HTMLCanvasElement>(null)
  const [painted, setPainted] = useState(true)
  useEffect(() => {
    if (!env.look || !canvas.current) return
    const stop = startIridescence(
      canvas.current,
      { strength, detail, warp, sheen, follow },
      env.reduced,
    )
    setPainted(Boolean(stop))
    return stop ?? undefined
  }, [env.look, env.reduced, strength, detail, warp, sheen, follow])
  if (!env.look) return null
  const classes = [
    'iridescence',
    painted ? '' : 'iridescence--static',
    fade === 'none' ? 'iridescence--unmasked' : '',
    className ?? '',
  ].filter(Boolean)
  return (
    <div className={classes.join(' ')} aria-hidden>
      <canvas ref={canvas} className="iridescence__canvas" />
    </div>
  )
}
