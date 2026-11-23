import { useEffect, useState } from 'react'
import { greeting } from '../chat/greeting'

export function useGreeting(): string {
  const [hour, setHour] = useState(() => new Date().getHours())
  useEffect(() => {
    const timer = window.setInterval(() => setHour(new Date().getHours()), 60_000)
    return () => window.clearInterval(timer)
  }, [])
  return greeting(hour, undefined).text
}
