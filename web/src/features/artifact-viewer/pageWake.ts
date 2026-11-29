const nextFrame = (callback: () => void) => window.requestAnimationFrame(callback)

let waking = false

export function wakePageScroll(root: HTMLElement = document.documentElement): void {
  if (waking) return
  waking = true
  const value = root.style.getPropertyValue('padding-bottom')
  const priority = root.style.getPropertyPriority('padding-bottom')
  const current = Number.parseFloat(window.getComputedStyle(root).paddingBottom) || 0
  root.style.setProperty('padding-bottom', `${current + 1}px`, 'important')
  void root.offsetHeight
  nextFrame(() =>
    nextFrame(() => {
      if (value) root.style.setProperty('padding-bottom', value, priority)
      else root.style.removeProperty('padding-bottom')
      if (!root.getAttribute('style')) root.removeAttribute('style')
      void root.offsetHeight
      waking = false
    }),
  )
}
