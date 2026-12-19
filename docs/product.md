# Product

What Second Brain is for its user. The [architecture](architecture.md) says how it is built; the [MVP plan](plans/mvp.md) says in what order.

## The promise

Put anything in with one gesture. Get it back as an answer you can check.

Two moments have to be excellent. Everything else stays plain.

1. **Fast capture.** Open, type or paste, done. Nothing to fill in and nothing to organise.
2. **A checked answer.** Ask a question and get statements with numbered sources that open on the exact quote.

## What goes in

| Kind | Example | In the MVP |
|---|---|---|
| Quick thought | Two lines typed on the phone | Captured as is. No title needed. |
| Working note | Markdown written at the desk: decisions, learning, interview prep | Typed or pasted into the capture box, or uploaded as a `.md` file. |
| Link | A URL and why it matters | The link and your comment are stored. The page itself is not fetched until v2. |
| Meeting or person | Who said what, follow-ups | An ordinary note. People become first-class in v2. |

## No organising

There are no folders and no required fields. Tags are optional. Finding things is the system's job, through search and questions. PARA classification, links between notes and task extraction arrive with the agent in v2.

## AI titles

A quick capture rarely has a useful title, and a note is found largely through its title. So after every capture, a background step has the model write one.

- Every note gets an **AI title**: a specific, descriptive phrase naming the topic and the key fact, at most 80 characters, in the note's language. "idea for tmrw" becomes "Use prepaid Mistral credits as the demo spend cap".
- A note can also have a **human title**, if you typed one or the uploaded file starts with a heading. It is never overwritten.
- What you see: your title when there is one, otherwise the AI title with a small marker. Editing an AI title makes it your title; clear yours and the AI title shows again.
- What search uses: both.
- Capture does not wait for it. The note is saved and searchable at once under its first line, and the AI title appears a few seconds later. If the model is unavailable, the note stays as it is and the title is retried a few times.
- Editing a note's content refreshes its AI title. The old one stays until the new one is ready.

The MVP generates a title and nothing else. A one-line summary, the questions a note answers, tags and people are v2.

The benchmark measures retrieval with and without AI titles, so the README shows whether the idea pays off.

## The web page

For the owner, on a phone first. It looks like a French school notebook: a pink margin line that holds dates and kinds, blue ink, ruled squares where you write, plain paper where you read, and a highlighter on quoted sources. A dark version follows the device's setting.

- **Top:** the capture box. Multi-line, accepts pasted text, a URL, or a `.md` file. If saving fails, the text stays in the box, and unsent text survives closing the app.
- **Below:** the timeline, newest first. Each entry shows the title, the first lines, the date and the kind of capture.
- **One box to search and ask.** Matching notes appear as you pause typing; Ask writes an answer. An answer is a list of statements with numbered markers; tapping one opens the source note at the highlighted quote. List questions return notes, not prose.
- **A note** opens to its content, an edit button and its version history, with restore. It can be deleted, on a second press.
- **Settings:** API tokens and connected apps, each revocable.

On a wide screen, the note opens beside the answer, so a claim and its source are read together. It installs to the phone's home screen. There is no build step and no framework.

## Inside Claude

The MCP server is the surface for agents. Connected to Claude, the second brain can be searched, asked and added to from any conversation, on any device. This is also where multi-turn conversation happens in the MVP, because Claude holds the thread.

## The public demo

A separate instance on an invented vault. Visitors can search and ask, with limits; they cannot capture. It exists so an interviewer can try the checked-answer moment in thirty seconds.

## Not in the MVP

Voice capture, fetching the content of links, summaries and auto-tags, suggestions that need approval, tasks and Cockpit, conversation on the web page, French and English mixed content, the tree view. All are in [v2](plans/v2.md).
