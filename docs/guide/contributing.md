# Improving the guide

[Guide](README.md) › Improving the guide

Anyone can help with this guide, and you don't need to code. Small fixes are welcome.

## Make a change

Each page is a Markdown file in [`docs/guide/`](.).

1. Open the page on GitHub and click the pencil (**Edit this file**).
2. Make your change and click **Propose changes**, then **Create pull request**.

Adding a page? Put it next to the others and add it to the table in [the index](README.md). Not sure
where something goes? [Open an issue](https://github.com/yochaigal/kettlewright/issues) and ask.

## Add a recording to the walkthrough

The [Walkthrough](walkthrough.md) has a placeholder under each step, with a comment naming the file it
expects. To fill one, put the WebM file in `docs/guide/videos/` and replace the placeholder with a link:

```markdown
▶ [Watch: creating a campaign](videos/new-campaign.webm)
```

Keep recordings short (one step, under 30 seconds), without sound, and use made-up data only.

## How we write

- Write for players and Wardens, not developers.
- Use the names on screen, in bold: **New Character**, **Join Code**.
- Keep it short. Say what to click and what happens.
- Link to another page instead of repeating it.
- Say when something is only for the Warden.
- Only mention Cairn, not other games.
