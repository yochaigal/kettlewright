// A photo from a phone takes several MB, and a portrait is kept as a square of 256 pixels. Made small here it is sent
// sooner, one over the server's 2 MB can be used too, and the server needn't unpack it whole.
const SIDE = 512; // Pixels of its shorter side: twice what is kept.

/** The size to draw a picture at. */
export function drawnSize(width, height) {
  const scale = Math.min(1, SIDE / Math.min(width, height));
  return [Math.round(width * scale), Math.round(height * scale)];
}

/** The picture in this file, small; the same file when it already is, or when the browser can't. */
export async function smallPicture(file) {
  try {
    // Upright: a phone writes in the file which way it was held.
    const picture = await createImageBitmap(file, { imageOrientation: 'from-image' });
    const [width, height] = drawnSize(picture.width, picture.height);
    if (width === picture.width) return file;
    const canvas = document.createElement('canvas');
    canvas.width = width;
    canvas.height = height;
    const context = canvas.getContext('2d');
    context.imageSmoothingQuality = 'high';
    context.drawImage(picture, 0, 0, width, height);
    picture.close();
    const small = await new Promise((done) => canvas.toBlob(done, 'image/webp', 0.92));
    return small && small.size < file.size ? new File([small], file.name, { type: small.type }) : file;
  } catch (_) {
    return file; // The server says what is wrong with it.
  }
}

/** Make the picture chosen in a file input small, unless another one is chosen meanwhile. */
export async function shrinkChosen(input) {
  const file = input.files[0];
  const small = await smallPicture(file);
  if (small === file || input.files[0] !== file) return;
  const files = new DataTransfer();
  files.items.add(small);
  input.files = files.files;
}
