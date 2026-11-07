### Fixed

- Sharing with everyone or making an artifact public from an agent's sandbox or chat credential is now refused by the server unless you approved that action on an approval card, so a script an agent writes cannot do it on its own, whatever approval level you chose. Your own sharing in the web app is unchanged. Behind the `approval_levels` switch.
