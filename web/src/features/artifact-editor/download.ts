export function downloadMarkdown(title: string, markdown: string): void {
  const name =
    (title.trim() || 'document').replace(/[^\w.-]+/g, '-').replace(/^-+|-+$/g, '') || 'document'
  const url = URL.createObjectURL(new Blob([markdown], { type: 'text/markdown;charset=utf-8' }))
  const link = document.createElement('a')
  link.href = url
  link.download = `${name}.md`
  document.body.appendChild(link)
  link.click()
  link.remove()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}
