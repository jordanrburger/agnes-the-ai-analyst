export const pickFiles = (accept: string | undefined, onFiles: (files: File[]) => void) => {
  const input = document.createElement('input')
  input.type = 'file'
  input.multiple = true
  if (accept) input.accept = accept
  input.addEventListener(
    'change',
    () => {
      const files = input.files ? [...input.files] : []
      if (files.length > 0) onFiles(files)
    },
    { once: true },
  )
  input.click()
}
