const ENGLISH = {
  'kind.not-recorded': 'Not recorded',
  'kind.simulated': 'Simulated',
  'mark.other-sites': 'other sites cannot be reached from the prototype',
  'mark.part-missing': 'this part was not recorded, so it shows no data',
  'mark.answered': 'answered from the recording; nothing was saved',
  'mark.live-server': 'this would be sent to the server; in the prototype nothing is sent or saved',
  'mark.live-off': 'live answers are off in the prototype, so chat and agents cannot reply',
  'mark.frame': 'an embedded document cannot be shown in the prototype',
  'mark.page': 'this page is not part of the prototype',
  'mark.reload': 'reloading is off in the prototype; the screen stays as it is',
  'mark.confirm-undo': 'the app would confirm "{text}", but nothing is saved, so it is put back',
  'mark.confirm': 'the app would confirm "{text}", but nothing was saved',
  'menu.button': 'What is simulated ({count})',
  'menu.button-empty': 'What is simulated',
  'menu.label': 'What this prototype simulates and which screens it recorded',
  'menu.intro':
    'This is a prototype on recorded demo data. Saving, sending, deleting and anything else that would change data is simulated, so nothing is saved or sent, and chat and agents cannot reply. Screens that were not recorded show Not recorded.',
  'menu.screens': 'Recorded screens',
  'menu.marks': 'Simulated or not recorded so far',
  'menu.nothing': 'Nothing yet.',
  'menu.show': 'Show what this prototype simulates',
  'missing.heading': 'This screen is not part of the prototype',
  'missing.body':
    'Only the screens this prototype is about were recorded, so this one cannot be shown. Nothing is wrong with it in the real app.',
  'missing.back': 'Back',
  'missing.screens': 'Recorded screens',
  'composer.locked':
    'In this prototype chat and agents cannot reply: they need a live server, so this box stays read-only.',
  'composer.open':
    'Try typing: in this prototype a message is not sent, and chat and agents cannot reply.',
  'chat.not-sent': 'Not sent: simulated in this prototype',
  'reply.simulated': 'Simulated in this prototype: nothing was saved.',
  'reply.not-recorded': 'Not recorded in this prototype: {path}',
  'reply.other-sites': 'This prototype cannot reach other sites.',
  'search.not-recorded':
    'Not recorded: this search is not part of the prototype, so it finds nothing here.',
  'chat.undelivered':
    'This is a prototype: messages are simulated and never sent, so nobody replies. Retry or Discard changes nothing.',
} as const

export type WordKey = keyof typeof ENGLISH

const CZECH: Record<WordKey, string> = {
  'kind.not-recorded': 'Nenahráno',
  'kind.simulated': 'Simulováno',
  'mark.other-sites': 'jiné weby nejsou z prototypu dostupné',
  'mark.part-missing': 'tahle část nebyla nahraná, proto neukazuje data',
  'mark.answered': 'odpověď z nahrávky; nic se neuložilo',
  'mark.live-server': 'tohle by šlo na server; v prototypu se nic neodešle ani neuloží',
  'mark.live-off': 'živé odpovědi jsou v prototypu vypnuté, chat a agenti proto neodpovídají',
  'mark.frame': 'vložený dokument v prototypu nejde zobrazit',
  'mark.page': 'tahle stránka není součástí prototypu',
  'mark.reload': 'obnovení stránky je v prototypu vypnuté; obrazovka zůstává',
  'mark.confirm-undo': 'aplikace by potvrdila „{text}“, ale nic se neuloží, takže se to vrací zpět',
  'mark.confirm': 'aplikace by potvrdila „{text}“, ale nic se neuložilo',
  'menu.button': 'Co je simulované ({count})',
  'menu.button-empty': 'Co je simulované',
  'menu.label': 'Co prototyp simuluje a které obrazovky nahrál',
  'menu.intro':
    'Tohle je prototyp nad nahranými demo daty. Ukládání, odesílání, mazání a cokoli dalšího, co by měnilo data, je simulované: nic se neuloží ani neodešle a chat ani agenti neodpovídají. Obrazovky, které nahrané nejsou, ukážou Nenahráno.',
  'menu.screens': 'Nahrané obrazovky',
  'menu.marks': 'Zatím simulované nebo nenahrané',
  'menu.nothing': 'Zatím nic.',
  'menu.show': 'Ukázat, co prototyp simuluje',
  'missing.heading': 'Tahle obrazovka není součástí prototypu',
  'missing.body':
    'Nahrané jsou jen obrazovky, o kterých prototyp je, takže tuhle nejde ukázat. Ve skutečné aplikaci je s ní všechno v pořádku.',
  'missing.back': 'Zpět',
  'missing.screens': 'Nahrané obrazovky',
  'composer.locked':
    'V prototypu chat ani agenti neodpovídají: potřebují živý server, proto se sem nedá psát.',
  'composer.open': 'Zkuste psát: v prototypu se zpráva neodešle a chat ani agenti neodpovídají.',
  'chat.not-sent': 'Neodesláno: v prototypu simulované',
  'reply.simulated': 'V prototypu simulované: nic se neuložilo.',
  'reply.not-recorded': 'V prototypu nenahráno: {path}',
  'reply.other-sites': 'Prototyp se nedostane na jiné weby.',
  'search.not-recorded': 'Nenahráno: toto hledání v prototypu není, takže tady nic nenajde.',
  'chat.undelivered':
    'Tohle je prototyp: zprávy jsou simulované a nikdy se neodešlou, takže nikdo neodpoví. Retry ani Discard nic nezmění.',
}

const WORDS: Record<string, Record<WordKey, string>> = { en: ENGLISH, cs: CZECH }
const LANGUAGE_EVENT = 'agnes-prototype-language'

let current = 'en'

export const setLanguage = (language: string) => {
  const next = language in WORDS ? language : 'en'
  if (next === current) return
  current = next
  window.dispatchEvent(new Event(LANGUAGE_EVENT))
}

export const word = (key: WordKey, values: Record<string, string> = {}) =>
  Object.entries(values).reduce(
    (text, [name, value]) => text.replaceAll(`{${name}}`, value),
    (WORDS[current] ?? ENGLISH)[key] ?? ENGLISH[key],
  )

export const onLanguage = (listener: () => void) =>
  window.addEventListener(LANGUAGE_EVENT, listener)

export const isWordKey = (key: string): key is WordKey => key in ENGLISH
