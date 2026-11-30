# billwatch website: jobs to be done and design critique

Date: 2026-11-30. Scope: the public static site built by `billwatch site`.

## Who comes to the site, and why

The users are defined by their situation, not by demographics.

| # | Situation | Job to be done | How they arrive | Success looks like |
|---|---|---|---|---|
| 1 | **Alerted citizen.** A video, post or friend mentions a worrying bill. | "When I hear that a bill may affect my rights, help me check what it really does and whether I can still act, so I can decide if it is worth my time." | A shared link to one bill, or a search for its name or topic. | In under a minute they know what the bill is, what powers it gives, where it is in Parliament, and one thing they can do. |
| 2 | **Commentator, journalist or lawyer** (for example James Glissan). | "When I decide what to cover next, show me new bills that expand powers, with exact clauses I can quote, so I can explain them before they pass." | The home page or a feed, once or twice a week. | In five minutes they have a short list of bills and the clause references and quotes to cite. |
| 3 | **Submission writer or advocate.** | "When a committee asks for submissions, tell me the deadline and the provisions to address, so I can send a credible submission in time." | The deadlines page or the deadlines feed. | They see the closing date, the committee link and the flagged clauses together. |
| 4 | **Researcher.** | "Show me where a type of power appears across bills over time." | Flag pages and search with filters. | They can list every bill with, for example, warrants issued by a minister. |

Emotional and social jobs, for all four groups:

- **Feel informed, not alarmed.** The site shows facts and quotes. It does not campaign.
- **Trust the source.** Official text, a link to it, no political side.
- **Not feel stupid.** Parliamentary words (second reading, EM, Schedule 2 item 1) must be explained where they appear.

## The questions a visitor asks about a bill, in order

1. What is this bill about, in plain words?
2. Does it give anyone new powers over people?
3. How serious is it? (The government's own Statement of Compatibility is the strongest signal.)
4. Where is it in Parliament? Is it law yet?
5. Can I still do something? What, how, and by when?
6. Show me the proof: the clause and the official text.

## Critique of the current site

**Anti-patterns verdict: partial fail.** The site is clean but generic. It uses system fonts, a tinted note box with a thick left border, and quote blocks with a left border. Nothing makes it recognisable or says "civic record". It is not the AI colour palette, but it is the default look.

**Overall impression.** The data is strong, but the site is written for the person who built it. A first-time visitor cannot find search, cannot read the score, and meets parliamentary terms with no explanation. The single biggest opportunity is a bill page that answers the six questions at the top, in plain words, before the detail.

**What works.**
- Every claim has a clause reference and a quote, so a careful reader can check it.
- The deadlines table puts the date first, which is the right order for job 3.
- Pages are fast and light, and they work on a phone.

**Priority issues.**

1. **Search is hidden.** It is one word in the navigation, and the home page has no search box. Job 1 starts with a search, so the main way in is the least visible element. *Fix:* a search box in the header of every page, and a large search box at the top of the home page. Add filters for status, flag, bill type and open inquiry. *(onboard, arrange)*
2. **The bill page does not answer the visitor's questions in order.** It starts with the official summary, which is dense legal text. The flags come after it, and "what can I do" is not on the page at all. *Fix:* an "At a glance" section at the top. It gives the status in plain words with a simple stage track, the flagged powers as plain sentences with counts, one line on rights ("The government says this bill limits 11 human rights"), and a "What you can do" block. The detail stays below it. *(clarify, distill)*
3. **The score means nothing to a visitor.** "Score 13" has no scale and no unit. *Fix:* show two things people understand: the number of power types flagged, and the number of rights the government says the bill limits. Keep the score only for sorting. *(clarify)*
4. **The words are parliamentary.** Before Reps, second reading moved, EM, Statement of Compatibility, Sch 2 item 1, r7454. *Fix:* use plain labels with the official term in small text next to them, a short glossary, and inline explanations where a term appears. *(clarify)*
5. **There is no next step.** The visitor learns about a bill but is not told what to do. *Fix:* every bill page has "What you can do". If an inquiry is open: make a submission (date, link, how). If not: write to your MP or senators (link to the APH "find a member" page). Also: follow the bill (feed). *(onboard)*

**Minor observations.**
- The navigation labels "Amended" and "Flags" are internal words. "Changed late" and "Powers to check" say what the pages are for.
- The rights list for a big bill has 14 lines. Put it in an expandable section after a one-line summary.
- The changes page headings repeat every inserted section. They are hard to scan.
- Bill IDs (r7454) are not useful to visitors. Show them small, for people who cite them.

**Questions to consider.**
- What if the home page were only a search box, the deadlines, and "new powers this week"?
- Can a visitor understand a bill page without reading anything below "At a glance"?
- Does every page tell the visitor what to do next?
