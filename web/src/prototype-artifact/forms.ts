const SUBMITTERS =
  'button:not([type]), button[type="submit"], input[type="submit"], input[type="image"]'
const IMPLICIT_FIELDS = new Set(['text', 'search', 'email', 'url', 'tel', 'password', 'number'])

const disabled = (submitter: HTMLElement | null) =>
  (submitter instanceof HTMLButtonElement || submitter instanceof HTMLInputElement) &&
  submitter.disabled

const fire = (form: HTMLFormElement, submitter: HTMLElement | null) => {
  if (disabled(submitter) || !form.isConnected) return
  form.dispatchEvent(new SubmitEvent('submit', { bubbles: true, cancelable: true, submitter }))
}

const later = (form: HTMLFormElement, submitter: HTMLElement | null) =>
  window.setTimeout(() => fire(form, submitter), 0)

const onClick = (event: MouseEvent) => {
  const submitter =
    event.target instanceof Element ? event.target.closest<HTMLElement>(SUBMITTERS) : null
  const form =
    submitter instanceof HTMLButtonElement || submitter instanceof HTMLInputElement
      ? submitter.form
      : null
  if (!form || disabled(submitter)) return
  event.preventDefault()
  later(form, submitter)
}

const onKey = (event: KeyboardEvent) => {
  if (event.key !== 'Enter' || event.isComposing) return
  const field = event.target
  if (!(field instanceof HTMLInputElement) || !IMPLICIT_FIELDS.has(field.type) || !field.form)
    return
  event.preventDefault()
  later(field.form, field.form.querySelector<HTMLElement>(SUBMITTERS))
}

export const submitFormsInPlace = () => {
  HTMLFormElement.prototype.requestSubmit = function requestSubmit(
    this: HTMLFormElement,
    submitter?: HTMLElement | null,
  ) {
    fire(this, submitter ?? null)
  }
  HTMLFormElement.prototype.submit = function submit(this: HTMLFormElement) {
    fire(this, null)
  }
  document.addEventListener('click', onClick, { capture: true })
  document.addEventListener('keydown', onKey, { capture: true })
}
