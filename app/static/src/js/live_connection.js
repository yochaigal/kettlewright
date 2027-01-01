// The page's connection to the server, and how far it has got in what its user is told of.

// Set by socket_notifications.js: while it is live, changes arrive as news and nothing needs to be asked again. Its
// revision is another after each.
export const connection = { live: false, socket: null, revision: createRevision() };

/** The answer to a socket event; refused when none comes in time or the connection breaks first (Socket.IO 4.0 would
 * wait for ever). */
export const askServer = (socket, event, data, wait = 5000) =>
  new Promise((resolve, reject) => {
    let timer = null;
    const done = (settle, value) => {
      clearTimeout(timer);
      socket.off('disconnect', lost);
      settle(value);
    };
    const lost = () => done(reject, new Error('No answer'));
    timer = setTimeout(lost, wait);
    socket.on('disconnect', lost);
    socket.emit(event, data, (answer) => done(resolve, answer));
  });

/** Where the page is in the changes its user is told of (app/lib/revisions.py): the number it was made at, and one more
 * for each it hears of. The server says whether that is all of them. */
export function createRevision(made) {
  let mark = '';
  let count = 0;
  const revision = {
    set(text) {
      const [first, last] = String(text || '').split('.');
      mark = first;
      count = Number(last) || 0;
    },
    told() {
      count += 1;
    },
    toString: () => `${mark}.${count}`,
  };
  revision.set(made);
  return revision;
}
