const ACTED_WITHIN_MS = 3000

let lastAct = 0

for (const type of ['pointerdown', 'keydown', 'click', 'submit'] as const) {
  window.addEventListener(
    type,
    (event) => {
      if (event.isTrusted) lastAct = Date.now()
    },
    { capture: true },
  )
}

export const userJustActed = () => Date.now() - lastAct < ACTED_WITHIN_MS
