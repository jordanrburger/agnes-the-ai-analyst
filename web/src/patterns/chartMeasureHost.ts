const HOST_ID = 'recharts_measurement_span'

export function mountChartMeasureHost(): void {
  if (document.getElementById(HOST_ID)) return
  const span = document.createElement('span')
  span.id = HOST_ID
  span.setAttribute('aria-hidden', 'true')
  const { fontFamily, fontSize, lineHeight } = getComputedStyle(document.body)
  span.style.fontFamily = fontFamily
  const ratio = parseFloat(lineHeight) / parseFloat(fontSize)
  if (ratio) span.style.lineHeight = String(ratio)
  document.documentElement.appendChild(span)
}
