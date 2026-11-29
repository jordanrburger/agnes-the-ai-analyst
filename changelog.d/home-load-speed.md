### Fixed
- **Home loads faster and no longer flickers between loading states.** The first paint is now a Home-shaped outline instead of a table outline, the page no longer fades out and back in once it is ready, the numbers section shows one loading state instead of two, and the Artifacts page is only prepared after Home has its data.
- **Home's requests no longer slow each other down on the server.** The chat suggestions request stopped blocking every other request while it runs, and the Needs you list looks up each number, check and person once per request instead of once per item.
