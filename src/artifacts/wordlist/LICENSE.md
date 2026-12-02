# Link words

`words.txt` holds the words of an artifact's readable link (`/a/<w1>-<w2>-<w3>-<w4>`).

Source: EFF short wordlist 1, Electronic Frontier Foundation, https://www.eff.org/dice,
licensed under the Creative Commons Attribution 4.0 International licence (CC BY 4.0,
https://creativecommons.org/licenses/by/4.0/).

Modified (words removed): the dice numbers were dropped, and the words listed in
`removed.txt` were taken out of the original 1,296. They were removed because they name
a disease, violence, death, something sexual or body-intimate, a religion, politics, a
drug, a brand or trademark, are a fragment of a longer phrase, contain a hyphen, or would
embarrass someone reading the link at work. 1,148 words remain, one per line, lowercase
ASCII letters only.

A word is never removed from `words.txt` after release: a link already issued must keep
matching the list it was drawn from.
