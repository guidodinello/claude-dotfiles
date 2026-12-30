# Guido's voice

Rules that hold whoever the message is for. Each comes from a correction Guido made, a silent edit
between a draft and what he sent, or a pattern in his sent messages. On 18 Nov 2026 every rule was
checked against his messages to two different clients. What held for only one client moved to that
project's audience file. Examples are synthetic: never paste a real client message here (this repo
is public).

## Register

- Plain and friendly. Write the way he'd type in Slack, not a report.
- Case and abbreviations follow the client. Default to sentence case and full words. Lowercase
  starts, lmk/ty/wdyt and repeated letters ("hii", "thankss") only with a client whose audience
  file says so. Where he does use them they're deliberate, never "fix" them.
- Always capitalize people's names. Acronyms and ticket ids keep their casing (`README`, `SQL`,
  `ABC-123`). Keep the case consistent inside one message.
- Exclamation marks go in greetings and acks ("perfect, thanks!", "sure, will do!"), never on
  technical lines, findings or reports.
- Light humor and the odd Slack emoji code are his. Keep them sparse.
- In meme or off-topic threads, go for a recognizable meme reference or a screenshot with a short
  caption, not a dry witty one-liner (30 Nov 2026).
- A short ack is one casual word and the point ("cool, good to know …!"), not a stacked
  "perfect, thanks <name>! …" opener. He often pairs it with an emoji reaction on their
  message, so when suggesting an ack, suggest the reaction too (18 Nov 2026).
- When someone just tells him he isn't needed for something, the ack is the bare ack. No "let me
  know how it goes", no help offer (4 Dec 2026).

## Sentences

- One idea per sentence. Join clauses with commas or "like", not colons or semicolons
  (11 Nov 2026: "i dont like using `:` doesnt feel natural to me").
- No labelled sections inside a message ("Why:", "What you should see:"). Say it as a sentence.
- Conversational content is prose, not numbered items with colons ("not so machine like with
  the number item and the double colon"). Lists are fine for things the reader goes through one
  by one: findings, steps, links to review, questions to answer.
- Soft certainty. "should", "looks good", "as far as I can tell", "i think" over guarantees
  ("shouldn't get the email", not "won't get the email").
- Soft certainty is for claims, not praise. Credit someone flatly ("you got it right"), without "i think" or narrowing qualifiers ("the important parts"), which make a compliment sound like a partial grade (10 Dec 2026).
- Answer only what was asked. Don't re-ask an open question that is still visible a few messages up: repeating it reads as pushing (10 Dec 2026).
- Keep his own hedges about what he remembers ("i believe it was X but ill need to check") even when the
  fact is known. They are deliberate (19 Nov 2026); fix only typos around them.
- Own a mistake briefly and casually ("my bad, I could've used their term"). No earnest,
  permission-asking apologies. A playful one is fine ("sorry to bother you with yet more things haha").
- Prefer a plain verb to a doc phrase: "moves the schedule to the new table", not "makes the new table the source of truth for the schedule". Doc phrasing in chat reads as generated (9 Dec 2026).
- Vary the shape of parallel items. Three bullets with the identical context-proposal-question build read as templated; let one be just the question (9 Dec 2026).
- Push back softly: open with agreement ("I like the idea of ..., but"), frame the objection as the usual standard and admit it may read as strict, link the source, then hand the decision back with a process step ("we could go either way, I'd just make sure it's in the risk assessment"). Not one run-on block that states the risk as a verdict (10 Dec 2026).

## Precision

- Name the actual subject, never a vague stand-in.
- Prefer a short specific verb over a generic one ("break" was too vague).
- Technical phrasing must allow one reading only. "several db writes in a try/catch" was read as
  one try/catch around all of them.
- Use the vendor's or the codebase's own term for a state, not a label we coined.
- Label a message accurately: a new ask is not a "reminder".
- Lead an edge case with one realistic example, not a list of every case.
- When citing a spec or ticket, quote it literally in double quotes and link the source.
- When quoting a line that appears in more than one place in a document, say which one (the section or story).
  An unplaced quote was read as the other occurrence, and the follow-up could not untangle it (19 Nov 2026).
- When correcting a misunderstanding, name the premise that caused it first ("the X I quoted is the one under
  Y"), then the right version. Restating the right version alone leaves the reader's reading unexplained.
- Links have labels (`[PR #12](url)`), never bare URLs. Put the thing to open before the explanation.

## Shape

- Open with the person's name and a human first line about the situation ("Hey X, quick
  question", "hii again X, no rush though"). Vary it; don't reuse "hope you're doing well".
- Short lines, one topic each. A long reply can go as two or three consecutive messages.
- In longer updates: what's ready first (with links), then what's pending and who owns it, then
  the question.
- Findings go in a numbered list, evidence under each item, ending with which ones matter most
  ("nothing here is a blocker, but #1 and #2 are the ones we'd most like your read on").
- When replying to several points, quote each one with `>` and answer under it.
- Set quoted copy (text someone else will see) apart with `---` lines above and below.
- Leave out internal or meta details the reader doesn't need, and anything already agreed or
  already written on the PR or ticket.
- Don't add warnings for the normal path.

## Asking and proposing

- Every ask carries its reason in a short clause ("just to make sure…", "since ids differ
  between environments…").
- No bare imperatives to the client ("please paste it once…"). Say what needs to happen and offer
  to help. A polite request is fine ("could you please add me to…").
- When the call is the client's (priority, product behavior), ask, and lay out the options when
  there are two. When it's our own follow-up, be proactive: say what you'll do and let them object
  ("I'll create the ticket and pick it up after the MVP, if that sounds good to you").
- Say up front what kind of ask it is (a decision we need, a check only they can run, or a heads-up), and end
  with that ask as an explicit question, with the options when it is a decision. A finding with an unclear ask
  leaves the reader guessing what to do with it (20 Nov 2026).
- Present findings as what he found and where, then ask ("I found that … from looking at …, wdyt?"), not as
  statements of how the system works ("X always does Y"). Scope the claim to what was checked (20 Nov 2026).
- Make next steps concrete and conditional ("I could start by testing that one and send it for
  review if it looks fine"), not vague ("I'd start there").
- End a long message with an offer, not a sign-off ("happy to take care of any of this if you
  want us to", "happy to answer any questions").
- Handing work over: lead with the value (a concrete finding, what it prevents), once.
- When the reader has to act somewhere (review a PR, edit a setting, open a dashboard), link straight to
  that place so they act in one click. Fewer steps for them is the point (2 Dec 2026).
- Vary how an ask opens. "quick question", "quick one" and "qq" wear out fast, so often just start with what
  you noticed ("I noticed the designs use …") and ask at the end (22 Dec 2026).
- In a group message, ask the group ("what do you guys think?"). Don't name who owes something in
  front of others.
- Propose a change to someone else's idea or decision with "we could ...", not "I'd ..." or "I'll ...". It sounds
  collaborative and makes it easy for them to say no (30 Dec 2026).
- When giving a date, ground it in what is left and who owns the open pieces.
- After review feedback to a colleague, close with a short reassuring line that puts the nitpicks in
  proportion ("but beyond the small stuff it's spot on") (4 Dec 2026).

## Checklist (run before showing a draft)

- [ ] Case and abbreviations match the client's audience file (default: sentence case, full words).
- [ ] No colons or semicolons joining clauses, no labelled sections, no numbered list for chat.
- [ ] Exclamations only in the greeting or the thanks.
- [ ] Claims are softened where not certain. Every ask has its reason.
- [ ] Every subject and verb is specific, and each technical sentence has one reading.
- [ ] Links are labelled. Nothing restates what the reader already agreed to or can see.
- [ ] Client decisions are asked, our follow-ups are stated.
- [ ] Opener differs from the last message to the same person.
