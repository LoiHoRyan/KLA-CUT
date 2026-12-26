import {readFile, mkdir, rename, rm} from 'node:fs/promises';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {bundle} from '@remotion/bundler';
import {selectComposition, renderMedia} from '@remotion/renderer';

const root = path.dirname(fileURLToPath(import.meta.url));
const request = JSON.parse(await readFile(process.argv[2], 'utf8'));
const output = path.resolve(request.output);
const transparent = request.props.background === 'transparent';
const partial = output + (transparent ? '.part.mov' : '.part.mp4');
await mkdir(path.dirname(output), {recursive: true});
let serveUrl;
try {
  serveUrl = await bundle({entryPoint: path.join(root, 'src/index.jsx'), publicDir: request.public});
  const inputProps = request.props;
  const composition = await selectComposition({serveUrl, id: 'KlacutCard', inputProps});
  const encoding = transparent
    ? {codec: 'prores', proResProfile: '4444', pixelFormat: 'yuva444p10le', imageFormat: 'png'}
    : {codec: 'h264'};
  await renderMedia({composition, serveUrl, ...encoding, outputLocation: partial,
    inputProps, concurrency: 2, overwrite: false,
    onProgress: ({progress}) => process.stderr.write(`Remotion: ${Math.round(progress * 100)}%\n`)});
  await rename(partial, output);
  process.stdout.write(JSON.stringify({out: output, duration: composition.durationInFrames / composition.fps,
    width: composition.width, height: composition.height}));
} finally {
  await rm(partial, {force: true});
  if (serveUrl) await rm(serveUrl, {recursive: true, force: true});
}
