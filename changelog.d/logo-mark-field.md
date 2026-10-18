### Fixed
- **A web address pasted as the square logo mark is refused instead of showing as
  text in the side menu and on the chat welcome, and the review before saving
  keeps Save on screen.** The field now says it takes SVG code, and a save that
  changes it to anything but SVG code or an `<img>` tag answers 422, from the
  editor, Import and `agnes admin config apply` alike. SVG code and embedded
  images show as their kind and size ("SVG, 55 KB") in the Review and Import
  dialogs, whose lists scroll inside the dialog, and a dialog taller than the
  window scrolls instead of being cut off.
