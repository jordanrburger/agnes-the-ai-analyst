declare module 'katex' {
  export interface KatexOptions {
    displayMode?: boolean
    throwOnError?: boolean
    trust?: boolean
    strict?: boolean | string
    maxExpand?: number
    maxSize?: number
    output?: 'html' | 'mathml' | 'htmlAndMathml'
  }
  const katex: {
    render(tex: string, element: HTMLElement, options?: KatexOptions): void
  }
  export default katex
}
