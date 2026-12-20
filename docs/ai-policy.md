# AI policy

Kettlewright accepts contributions made with AI tools (chat assistants, coding assistants, agents) for **code
and automation**. Creative work, meaning writing, images and art of any kind, must be made by people. Whoever
opens the pull request is its author. They answer for every line, whatever tool wrote it. A change made with AI
follows the same rules for testing and documentation as any other. Its pull request also shows the result with
screenshots and data.

This page explains what that means for a pull request.

## What AI can be used for

- **Code:** Python, Jinja templates, JavaScript, CSS, database migrations, and their tests.
- **Automation:** CI workflows, scripts, the Dockerfile and other tooling.
- **The text that comes with a code change:** code comments, commit messages, the pull request description,
  translations of the new UI strings (see [Testing](#testing)), and the documentation the change needs (see
  [Documentation](#documentation)).
- **Reviewing:** finding bugs, explaining code, suggesting tests. See [Code review](#code-review).

## What AI can't be used for

- **Writing:** game content (monsters, items, tables, backgrounds, bonds, names, adventures and their articles,
  setting and flavour text) and any other creative writing.
- **Images and art:** portraits, tokens, maps, icons, logos, illustrations, fonts.
- **Other media:** music, sound and video.

The guide's recordings and the screenshots in a pull request are captures of the real app, not generated
images, so they're fine.

## Your responsibilities

- **Understand the change.** Read every line before you open the pull request, and be ready to explain or change
  any of it when a reviewer asks. "The AI wrote it" doesn't answer a review question.
- **Try it yourself.** Run the app and use what you changed, as a player and as a Warden where that matters.
- **Keep it focused.** One change per pull request. Leave out the unrelated rewrites, renames and reformatting
  that tools tend to add.
- **Say that AI was used.** A line at the end of the description is enough, for example `Generated with <tool>`,
  or a `Co-Authored-By:` line in the commits.
- **Keep secrets out.** Don't give an AI tool your `.env`, keys or passwords, or data from a real instance's
  database.

## Testing

CI runs these on every pull request, and they must pass. Run them before you push:

```bash
uv run ruff check . && uv run ruff format --check .   # Python lint and format
uv run ty check --error-on-warning                   # Python types
npm ci && npm run lint && npm run format:check       # ESLint; Prettier (JavaScript)
uv run pytest -n auto                                # Python tests
node --test 'tests/js/**/*.test.mjs'                 # JavaScript tests
```

`uv run pre-commit install` runs the linters and formatters on every commit.

- **Tests for the change.** A fix comes with a test that fails without it. A feature comes with tests for what
  it does. Python tests go in `tests/`, JavaScript ones in `tests/js/`.
- **Translations.** A new UI string gets a Spanish translation, and the other languages when you can translate
  it well. Commit both the `.po` and the compiled `.mo` files
  (`pybabel compile -d app/translations`). A renamed string is renamed in every language that has it.
- **Migrations.** A change to the database models comes with an Alembic migration in `migrations/versions/`,
  with a working `downgrade()`. Try the upgrade and the downgrade on a copy of a database that has data in it.
- **Pages.** Look at every page you changed at phone and desktop widths, and in dark mode when colours
  changed. Check the browser console for errors.

## Documentation

- **Setup, configuration or deployment** (a new setting, service or step): the [README](../README.md).
- **Technical features** (an API, a file format, how a part of the code works): a page in [`docs/`](.), linked
  from the README.
- **Anything players or Wardens see:** the matching page of the [user guide](guide/README.md), written as
  [How we write](guide/contributing.md#how-we-write) says.

## Pull requests

A pull request has two parts, in this order.

1. **Short summary, for reviewers.** `Closes #N.` for each issue it fixes, one or two sentences on what
   changes for users, then the screenshots. A reviewer should be able to judge the change from this part
   alone.
2. **Complete summary.** One section per change: what it does now, and for a bug, what was wrong and why. Then
   what stays the same: migrations (and what happens to existing data), translations, anything left out on
   purpose, anything a reviewer should test by hand.

Show that the change does what it should:

- **Screenshots** for every visible change. Take before and after shots, on desktop and on a phone, and in
  dark mode when colours changed. Put each one under the section it shows.
- **Data** for what a screenshot can't show. That means test results (how many ran and passed), timings or
  sizes before and after for performance work, the result of a migration on a copy of a database, or an API
  response before and after.

## Code review

- **A maintainer reviews and merges every pull request.** AI review tools may leave comments, but those are
  suggestions: the maintainer decides.
- **Review comments get real answers.** Make the change, or explain why not. You can use AI to make the
  change, but check the result as you did the first time.
- **Pull requests that don't follow this policy** get sent back for changes, or closed. That includes pull
  requests with AI-made writing or art, failing checks, or no screenshots or data for the change.
