// The first page Discord shows in the Activity (#423): sign in with the Embedded App SDK,
// then show the whiteboard of the party bound to this channel (/warden bind) in a frame.
// The SDK is served by Kettlewright (static/vendor): Discord's proxy cannot be redirected to its /esm mapping.
import { DiscordSDK } from '/activity/static/vendor/discord-embedded-app-sdk/embedded-app-sdk.js';

// `show(message, link)` reports a problem; `frame(url)` shows the board.
export async function openBoard({ sdk, config, post, show, frame }) {
  try {
    await sdk.ready();
    // Only "identify": Kettlewright needs to know who you are, nothing else from Discord.
    const { code } = await sdk.commands.authorize({
      client_id: config.clientId,
      response_type: 'code',
      state: '',
      prompt: 'none',
      scope: ['identify'],
    });
    const response = await post(config.tokenUrl, { code, guild_id: sdk.guildId, channel_id: sdk.channelId });
    let data = {};
    try {
      data = await response.json();
    } catch (_) {
      /* Shown as a general failure below. */
    }
    if (!response.ok || typeof data.board !== 'string') {
      show(data.message || config.messages.failed, data.link || '');
      return false;
    }
    frame(data.board, data.party || '');
    return true;
  } catch (_) {
    // Cancelled sign-in, a closed connection to Discord, or the network.
    show(config.messages.failed, '');
    return false;
  }
}

// Where a link on the board goes outside Discord: a page of Kettlewright's has the Activity's address there, so it gets
// the site's own. null for anything that is not a web page.
export function outsideLink(url, origin, siteUrl) {
  let link;
  try {
    link = new URL(url);
  } catch (_) {
    return null;
  }
  if (!['http:', 'https:'].includes(link.protocol)) return null;
  return link.origin === origin ? siteUrl + link.pathname + link.search + link.hash : link.href;
}

const configNode = globalThis.document?.getElementById('activity-config');
if (configNode) {
  const config = JSON.parse(configNode.textContent);
  const sdk = new DiscordSDK(config.clientId);
  const status = document.getElementById('activity-status');
  const link = document.getElementById('activity-link');
  openBoard({
    sdk,
    config,
    post: (url, body) =>
      fetch(url, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
        cache: 'no-store',
        signal: AbortSignal.timeout(20000),
      }),
    show(message, url) {
      document.getElementById('activity-message').textContent = message;
      link.hidden = !url;
      // Links leave Discord only through the SDK, which asks the player first.
      link.onclick = () => sdk.commands.openExternalLink({ url });
    },
    frame(url, party) {
      const board = document.createElement('iframe');
      board.id = 'activity-board';
      board.src = url;
      board.title = party;
      board.allow = 'clipboard-read; clipboard-write';
      document.body.append(board);
      window.addEventListener('message', (event) => {
        if (event.source !== board.contentWindow || event.origin !== location.origin) return;
        if (event.data?.type !== 'kw-open-link') return;
        const url = outsideLink(event.data.url, location.origin, config.siteUrl);
        if (url) sdk.commands.openExternalLink({ url }).catch(() => {});
      });
      status.hidden = true;
    },
  });
}
