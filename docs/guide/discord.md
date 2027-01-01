# Discord

[Guide](README.md) › Discord

You can play from a Discord channel: roll dice and update your sheet with `/pc` commands, and open the
whiteboard right in Discord. This only works if the site has set it up
(see [Discord integration](../discord.md#administrator-setup)).

## Connect your account

Click the Discord icon next to the language selector, then **Connect Discord**. Everyone connects their own
account.

## For the Warden

1. Add the Kettlewright app to your Discord server. The link is on the Discord page.
2. In your game's channel, run `/warden bind` and pick the party.

`/warden roll` rolls in private.

For play by post, `/warden` runs the party page's procedures from the channel: travel, Supply, Make Camp,
events, the next watch, dungeon search and rest, the calendar, a pin in a hex, and revealing an article.
Results post in the channel and the party's roll history. `/warden feed on:true` also posts the rolls made on the
website. The [Discord integration](../discord.md#warden-commands-warden) page lists every option.

## For players

1. Run `/kw select` and pick your character.
2. Use `/pc roll` to roll dice. Rolls also show in the party's roll history.

`/pc` has your character's commands: `/pc sheet` shows your sheet, and others change stats or the inventory.
`/kw party` shows the party and where it is, and `/kw jobs` the job board. The Discord page lists every command.

## The whiteboard in Discord

In a bound channel, start **Kettlewright** from the Activities (rocket) button. The party's whiteboard
opens inside Discord, in sync with the website. Select a token to change its HP and conditions, or open
**Character sheet** at the top; the Warden has every character there, and **Articles** too.
