// A drawing's pictures. Saved, a drawing only says where each one is: an address whose picture browsers keep for good
// (app/lib/drawing_files.py). Excalidraw gets them whole, as data URLs, so what is copied, exported or saved to disk has
// them in it, and one that doesn't load is asked for again rather than marked as broken, for everybody.
const isKept = (file) => Boolean(file.dataURL?.startsWith('/drawing-images/'));

// The picture at an address, as a data URL. Nothing when it isn't there any more.
async function whole(address) {
  const response = await fetch(address);
  if (response.status === 404) return null;
  if (!response.ok) throw new Error(String(response.status));
  const picture = await response.blob();
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(picture);
  });
}

export function createPictures({
  getApi,
  load = whole,
  wait = (time) => new Promise((resolve) => setTimeout(resolve, time)),
}) {
  const kept = new Map(), // The files that are addresses, by id, as the server wrote them.
    here = new Set(), // Those Excalidraw has whole too. One it has that isn't here was lost, and has been added again.
    early = []; // Those that came before Excalidraw was there.
  let stopped = false;
  async function bring(id, { mimeType, created, dataURL: address }) {
    for (let time = 2000; !stopped; time = Math.min(time * 2, 60000)) {
      try {
        const dataURL = await load(address);
        if (stopped || !dataURL) return;
        here.add(id);
        const file = { id, mimeType, created, dataURL };
        if (getApi()) getApi().addFiles([file]);
        else early.push(file);
        return;
      } catch (_) {
        await wait(time);
      }
    }
  }
  return {
    // Ask for the pictures of a drawing that is about to open, and wait a moment for them. The ones this browser has kept
    // are here by then, and the drawing opens with them rather than with an empty place for each.
    async soon(files) {
      const asked = Object.entries(files).filter(([, file]) => isKept(file));
      for (const [id, file] of asked) kept.set(id, file);
      if (asked.length) await Promise.race([Promise.all(asked.map(([id, file]) => bring(id, file))), wait(150)]);
    },
    // Give Excalidraw the pictures of a drawing from the server, each as soon as it is here.
    show(files) {
      const given = early.splice(0);
      for (const [id, file] of Object.entries(files)) {
        if (!isKept(file)) given.push(structuredClone(file));
        else if (kept.get(id)?.dataURL !== file.dataURL) {
          kept.set(id, file);
          if (getApi().getFiles()[id]) here.add(id);
          else bring(id, file);
        }
      }
      if (given.length) getApi().addFiles(given);
    },
    // The server's answer to a save: where the pictures it was sent whole are.
    sent(files) {
      for (const [id, file] of Object.entries(files)) {
        kept.set(id, file);
        here.add(id);
      }
    },
    // Excalidraw's files as a drawing is saved with: only the ones the server hasn't got are whole.
    saved(files) {
      const result = { ...files };
      for (const [id, file] of kept) if (here.has(id) || !files[id]) result[id] = file;
      return result;
    },
    destroy() {
      stopped = true;
    },
  };
}
