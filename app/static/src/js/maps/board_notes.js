// An article from the Warden's panel (board_docs.js), put on the whiteboard as a note (#664): dropped where it is let
// go, or in the middle of the view from the article's button. The note is an ordinary rectangle with text, so saving,
// live sync and undo need nothing new. It is a copy: editing it leaves the article as it was.
import { restoreElements, convertToExcalidrawElements, CaptureUpdateAction } from 'excalidraw';
import { ask } from './board_ask.js';

export const ARTICLE_TYPE = 'application/x-kettlewright-article';
const WIDTH = 320;

// Where a point of the window is on the board.
export function scenePoint(state, { x, y }) {
  return {
    x: (x - (state.offsetLeft || 0)) / state.zoom.value - state.scrollX,
    y: (y - (state.offsetTop || 0)) / state.zoom.value - state.scrollY,
  };
}

export function noteShape({ title, note }, id) {
  return {
    id,
    type: 'rectangle',
    x: 0,
    y: 0,
    width: WIDTH,
    height: 60,
    strokeColor: '#b08900',
    backgroundColor: '#fff3bf',
    fillStyle: 'solid',
    strokeWidth: 1,
    roughness: 0,
    roundness: null,
    label: {
      text: note ? `${title}\n\n${note}` : title,
      fontSize: 16,
      fontFamily: 2, // Helvetica: measured right at once, with no web font to wait for.
      strokeColor: '#1b1b1f',
      textAlign: 'left',
      verticalAlign: 'top',
    },
  };
}

// The middle of the board, beside the panel where it lies over the board and leaves enough of it.
export function middle(board, panel) {
  const right = panel && panel.left - board.left > 200 ? Math.min(board.right, panel.left) : board.right;
  return { x: (board.left + right) / 2, y: (board.top + board.bottom) / 2 };
}

export function setupBoardNotes({ editor, config, getApi, getGeneration, canInsert, beforeInsert }) {
  let busy = false;

  async function insert(id, point) {
    if (busy || !canInsert()) return false;
    busy = true;
    const generation = getGeneration();
    try {
      const response = await fetch(`${config.articlesUrl}/${id}`, {
        headers: { Accept: 'application/json' },
        cache: 'no-store',
        signal: AbortSignal.timeout(15000),
      });
      if (!response.ok || response.redirected) throw new Error(response.status);
      const article = await response.json();
      if (generation !== getGeneration() || !canInsert()) return false;
      // Everyone gets the whole drawing, so a note can't be the Warden's alone.
      if (!article.revealed && !(await ask(config.messages.noteHidden.replace('{title}', article.title)))) return false;
      if (generation !== getGeneration() || !canInsert()) return false;
      const api = getApi(),
        at = scenePoint(api.getAppState(), point);
      const made = restoreElements(
        convertToExcalidrawElements([noteShape(article, `note-${crypto.randomUUID()}`)], { regenerateIds: false }),
        null,
      );
      const box = made[0]; // It has grown to fit its text.
      const dx = at.x - box.width / 2,
        dy = at.y - Math.min(box.height / 2, 100); // A long note hangs from the pointer.
      beforeInsert();
      api.updateScene({
        elements: [
          ...api.getSceneElementsIncludingDeleted(),
          ...made.map((element) => ({ ...element, x: element.x + dx, y: element.y + dy })),
        ],
        appState: { selectedElementIds: { [box.id]: true } },
        captureUpdate: CaptureUpdateAction.IMMEDIATELY,
      });
      api.setActiveTool({ type: 'selection' });
      return true;
    } catch (_) {
      getApi()?.setToast({ message: config.messages.noteFailed });
      return false;
    } finally {
      busy = false;
    }
  }

  const isArticle = (event) => [...event.dataTransfer.types].includes(ARTICLE_TYPE);
  editor.addEventListener(
    'dragover',
    (event) => {
      if (!isArticle(event)) return;
      event.preventDefault();
      event.stopPropagation();
      event.dataTransfer.dropEffect = canInsert() ? 'copy' : 'none';
    },
    true,
  );
  editor.addEventListener(
    'drop',
    (event) => {
      if (!isArticle(event)) return;
      event.preventDefault();
      event.stopPropagation();
      const id = Number(event.dataTransfer.getData(ARTICLE_TYPE));
      if (id) insert(id, { x: event.clientX, y: event.clientY });
    },
    true,
  );
  // The article's button, for touch and the keyboard.
  document.addEventListener('kw-board-note', async ({ detail }) => {
    const panel = document.getElementById('board-docs')?.getBoundingClientRect();
    if (await insert(detail.id, middle(editor.getBoundingClientRect(), panel))) detail.added?.();
  });
}
