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

## Abbreviations he uses

With a prefix (ו, ד, כ, ל, ב, ש, מ) the same expansion applies. If an expansion makes no sense where it stands, work it out from the context instead.

- Arguing: אע"פ / אע"ג although; אעפ"כ / אפ"ה even so; מ"מ / מכ"מ in any case; א"כ if so; אא"כ unless; ע"כ perforce, or “up to here”; כ"ש all the more so; משא"כ which is not so with; נ"ל it seems to me; ול"נ but to me it seems; ר"ל meaning; פי' meaning, explanation; י"ל one can say; צ"ל it should read, or must be; צ"ע needs study; וא"ת and if you say; את"ל if you were to say; ת"ל Scripture teaches; ש"מ learn from this; קמ"ל it teaches us this; ה"ק this is what it means; ה"מ / בד"א when does this apply?; ה"נ so too; ה"ה the same applies; ה"ז this is; הו"ל he should have / it is counted as; הל"ל he should have said; מ"ש what he wrote, or what is the difference?; כמ"ש as he wrote; מ"ט what is the reason?; מש"ה / מ"ה for this reason; א"נ or alternatively; נ"א another version; א"צ need not; ק"ל it is difficult to me; קי"ל we hold; ס"ל he holds; לט"ז, ט"ו, י"ב and the like are usually numbers.
- People: ר"מ Rabbi Meir; ר"ש Rabbi Shimon; ר"ע Rabbi Akiva; ר"נ Rav Nachman, or Rabbi Nechemiah; רשב"ג Rabban Shimon ben Gamliel; רשב"ל / ר"ל Resh Lakish; ראב"י Rabbi Eliezer ben Yaakov; ת"ק the first Tanna; חכ"א the Sages say; ב"ש Beit Shammai; ב"ה Beit Hillel; מ"ד / למ"ד the one who says; כמ"ד like the one who says; א"ר Rabbi … said; א"ל he said to him; ת"ח Torah scholar.
- Sources: גמ' the Gemara; מתני' the Mishnah; תוס' the Tosefta (he lived before the printed Tosafot); ירושל' the Yerushalmi; ת"כ Torat Kohanim (the Sifra); מס' tractate; פ"ק the first chapter; פ"ג, פי"ב etc. chapter number.
- Things: ב"ד court; יו"ט Yom Tov; מעיו"ט from before Yom Tov; רה"י private domain; רה"ר public domain; עכו"ם idol worshipper / non-Jew; ע"ז idolatry; א"י the Land of Israel; ח"ל / חו"ל outside the Land; ז"ל of blessed memory; בזה"ז nowadays; נ"ט imparting flavour; שט"ח a note of debt; ע"י by means of; ע"מ on condition, in order to; ע"פ according to; בפ"ע by itself; בלע"ז in the vernacular.
- Ambiguous, decide from the context: א"א (“Avraham says” at the start, but “it is impossible” or “a married woman” inside an argument); ר"י (Rabbi Yehudah, Rabbi Yochanan, Rabbi Yehoshua, Rabbi Yose); ר"א (Rabbi Eliezer, Rabbi Elazar); ר"ה (Rosh Hashanah, Rav Huna); ר"ח (Rosh Chodesh, Rabbi Chiya, Rabbeinu Chananel); ע"ה (am ha'aretz, or “peace be upon him”); ב"ח (meat and milk, a living creature, a creditor, 12); ע"ג (on top of); ע"ד (regarding); ש"ח (unpaid guardian). If you cannot tell which sage, write “R. Y.” style initials rather than guess.

## If the chunk has a `commentary` field

It holds the Maggid Mishneh and/or Kessef Mishneh on that halacha. Use it to understand what the Raavad means: which Gemara he has in mind, what an abbreviation stands for, which reading is at issue. It is not his. Do not translate it, do not bring its arguments or sources into the English, and remember that it often quotes him in other words or argues against him. If it says outright how the Raavad understood a word, follow that. Where it contradicts his own words in `gloss`, the gloss wins.
