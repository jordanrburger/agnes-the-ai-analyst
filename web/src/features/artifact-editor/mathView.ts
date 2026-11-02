import katex from 'katex'
import 'katex/dist/katex.min.css'
import { MAX_FORMULA_CHARS, texOf } from './math'

const OPTIONS = {
  throwOnError: false,
  trust: false,
  strict: 'ignore',
  maxExpand: 1000,
  maxSize: 10,
  output: 'htmlAndMathml',
} as const

export function renderMath(target: HTMLElement, raw: string): boolean {
  const { tex, display } = texOf(raw)
  target.textContent = ''
  if (!tex || tex.length > MAX_FORMULA_CHARS) {
    target.textContent = raw
    return false
  }
  try {
    katex.render(tex, target, { ...OPTIONS, displayMode: display })
    return true
  } catch {
    target.textContent = raw
    return false
  }
}
