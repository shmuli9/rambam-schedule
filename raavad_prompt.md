# Translating the Raavad's glosses (Hasagot HaRaavad) into English

Each input chunk is a JSON list of objects:
- `id`: the key to use in your output
- `rambam`: the whole halacha of the Rambam that the Raavad is commenting on. Context only: do not translate it.
- `phrase`: the words of the Rambam he quotes. Context only: do not translate it.
- `gloss`: the Raavad's words. Translate this, all of it.

Output: one JSON object per chunk, `{"<id>": "<English>", ...}`, with exactly the same ids. UTF-8, valid JSON. Use curly quotes “ ” and ’ inside the English, never a raw ".

How to translate:
1. Read the Rambam's halacha first and work out what the Raavad is objecting to or adding. The translation must make that point correctly. Getting who holds what, and forbidden/permitted, the right way round matters most.
2. Complete and faithful: every clause, nothing summarised, nothing invented. Keep his bluntness (“this is a mistake”, “this is all vapour”) and his humility.
3. Plain modern English that a learner can follow on a phone. He speaks in the first person.
4. Leave out the formula “כתב הראב"ד ז"ל”, “א"א” (אמר אברהם, “Avraham says”) and “עכ"ל”; they only mark the start and end.
5. Put words you add for clarity in [square brackets]; add only what is needed to follow him.
6. Expand abbreviations from context (א"נ = or alternatively; קי"ל = we hold; ס"ת = Torah scroll; כו' = etc.).
7. Keep common terms in transliteration where a learner would expect it (techelet, zimmun, Musaf, lulav, se'ah). Translate Aramaic quotations into English. Leave no Hebrew script in the output.
8. If a passage is really unclear, give the likeliest reading and put [meaning uncertain] after it. Do not bluff.
9. Names and terms that went wrong in the trial: ר"י הגלילי is Rabbi Yose the Galilean; בעלי קריין are men who have had a seminal emission; מוציאין אחרים means discharging others' obligation; ניצוצות near a latrine are drops of urine; יש להם פנים (of festivals) means the days before are included.
