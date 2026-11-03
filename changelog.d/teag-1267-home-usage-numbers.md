### Added
- Home's **Add a number** dialog can offer a **Usage** group of counted numbers that need no artifact: your questions and your agent runs finished, and for people who can see the admin usage figures the same counts for the whole instance plus active people. Each counts the last 30 days against the 30 before and says on the tile whether it counts just you or everyone. Behind the `home_usage_numbers` switch (off by default); Postgres-backed instances only.

### Changed
- Home's **Add a number** tile offers two buttons: **Pick one** opens the "Add numbers to Home" dialog, and **Ask Agnes to build one** puts the build request straight in the Home box. Without chat it opens the dialog as before. Start here's number card is called **Add a number** too and leaves once a number is pinned, and a pinned number no longer suggests a "Why did it go up N%?" question when its previous value is under 5.
