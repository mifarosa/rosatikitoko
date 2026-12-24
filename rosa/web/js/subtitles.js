// Draws the exact ASS script the renderer uses, through libass compiled to WebAssembly.
import JASSUB from '/vendor/jassub/jassub.js';
import { HEIGHT, WIDTH } from './framing.js';

const BLANK = '[Script Info]\nScriptType: v4.00+\nPlayResX: 1080\nPlayResY: 1920\n\n[Events]\n';

export class SubtitleLayer {
  constructor(canvas, fonts) {
    this.time = 0;
    this.engine = new JASSUB({
      canvas, subContent: BLANK, fonts: Object.values(fonts), queryFonts: false, defaultFont: 'montserrat black',
      prescaleHeightLimit: HEIGHT, maxRenderHeight: HEIGHT,
    });
  }

  async load(script) {
    this.latest = script;
    await this.engine.ready;
    if (this.closed || this.latest !== script) return;
    await this.engine.renderer.setTrack(script);
    this.paint(this.time, true);
  }

  paint(time, repaint = false) {
    this.time = time;
    this.engine.ready.then(() => {
      if (!this.closed) this.engine.manualRender({ mediaTime: time, width: WIDTH, height: HEIGHT, expectedDisplayTime: performance.now() }, repaint).catch(() => {});
    });
  }

  close() {
    this.closed = true;
    this.engine.destroy().catch(() => {});
  }
}
