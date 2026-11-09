/* Gravação pelo navegador (alternativa ao agente do Windows).
 *
 * Capta dois canais separados:
 *  - "system": áudio da aba/janela/tela compartilhada (os participantes);
 *  - "mic":    o microfone de quem grava.
 * A cada 30 s cada canal vira um WAV mono 16 kHz e é enviado à API. A transcrição
 * acontece no Catalyst enquanto a call segue ("ao vivo").
 */
(function () {
  'use strict';

  const CHUNK_SECONDS = 30;
  const TARGET_RATE = 16000;

  const WORKLET = `
    class Tap extends AudioWorkletProcessor {
      process(inputs) {
        const ch = inputs[0] && inputs[0][0];
        if (ch) this.port.postMessage(ch.slice(0));
        return true;
      }
    }
    registerProcessor('callnotes-tap', Tap);`;

  function downsample(chunks, inRate) {
    const length = chunks.reduce((n, c) => n + c.length, 0);
    const input = new Float32Array(length);
    let offset = 0;
    for (const c of chunks) { input.set(c, offset); offset += c.length; }
    if (inRate === TARGET_RATE) return input;
    const ratio = inRate / TARGET_RATE;
    const out = new Float32Array(Math.floor(length / ratio));
    for (let i = 0; i < out.length; i++) {
      const start = Math.floor(i * ratio), end = Math.min(length, Math.floor((i + 1) * ratio));
      let sum = 0;
      for (let j = start; j < end; j++) sum += input[j];
      out[i] = sum / Math.max(1, end - start);
    }
    return out;
  }

  function encodeWav(samples) {
    const buffer = new ArrayBuffer(44 + samples.length * 2);
    const view = new DataView(buffer);
    const str = (o, s) => { for (let i = 0; i < s.length; i++) view.setUint8(o + i, s.charCodeAt(i)); };
    str(0, 'RIFF'); view.setUint32(4, 36 + samples.length * 2, true); str(8, 'WAVE');
    str(12, 'fmt '); view.setUint32(16, 16, true); view.setUint16(20, 1, true); view.setUint16(22, 1, true);
    view.setUint32(24, TARGET_RATE, true); view.setUint32(28, TARGET_RATE * 2, true);
    view.setUint16(32, 2, true); view.setUint16(34, 16, true);
    str(36, 'data'); view.setUint32(40, samples.length * 2, true);
    for (let i = 0; i < samples.length; i++) {
      const s = Math.max(-1, Math.min(1, samples[i]));
      view.setInt16(44 + i * 2, s < 0 ? s * 0x8000 : s * 0x7fff, true);
    }
    return new Blob([buffer], { type: 'audio/wav' });
  }

  class BrowserRecorder {
    /**
     * @param {object} opts
     * @param {(seq:number, channel:string, blob:Blob, expect:string[]) => Promise<void>} opts.upload
     * @param {(info:object) => void} [opts.onState]
     * @param {(err:Error, ctx:object) => void} [opts.onError]
     */
    constructor({ upload, onState, onError }) {
      this.upload = upload;
      this.onState = onState || (() => {});
      this.onError = onError || (() => {});
      this.buffers = {};
      this.seq = 0;
      this.queue = Promise.resolve();
      this.pending = 0;
      this.failed = 0;
      this.channels = [];
    }

    async start() {
      this.display = await navigator.mediaDevices.getDisplayMedia({ video: true, audio: true });
      let mic = null;
      try {
        mic = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
      } catch (err) {
        this.onError(err, { step: 'microfone' });
      }
      this.mic = mic;
      const hasSystem = this.display.getAudioTracks().length > 0;
      if (!hasSystem && !mic) {
        this.stopTracks();
        throw new Error('Nenhum áudio disponível. Marque "Compartilhar áudio" ao escolher a tela ou permita o microfone.');
      }
      this.ctx = new AudioContext();
      const url = URL.createObjectURL(new Blob([WORKLET], { type: 'application/javascript' }));
      await this.ctx.audioWorklet.addModule(url);
      URL.revokeObjectURL(url);

      const attach = (stream, channel) => {
        const src = this.ctx.createMediaStreamSource(stream);
        const node = new AudioWorkletNode(this.ctx, 'callnotes-tap');
        this.buffers[channel] = [];
        node.port.onmessage = (e) => { if (this.running) this.buffers[channel].push(e.data); };
        src.connect(node);
        const sink = this.ctx.createGain(); sink.gain.value = 0;   // mantém o grafo ativo sem eco
        node.connect(sink).connect(this.ctx.destination);
      };
      if (hasSystem) { attach(new MediaStream(this.display.getAudioTracks()), 'system'); this.channels.push('system'); }
      if (mic) { attach(mic, 'mic'); this.channels.push('mic'); }

      // Se a pessoa clicar em "Parar compartilhamento" no navegador, a gravação termina.
      this.display.getTracks().forEach((t) => t.addEventListener('ended', () => this.onState({ ended: true })));

      this.running = true;
      this.startedAt = Date.now();
      this.timer = setInterval(() => this.flush(), CHUNK_SECONDS * 1000);
      this.onState({ recording: true, channels: this.channels });
      return { channels: this.channels };
    }

    flush() {
      const rate = this.ctx.sampleRate;
      const seq = this.seq++;
      const expect = this.channels.slice();
      for (const ch of expect) {
        const chunks = this.buffers[ch];
        this.buffers[ch] = [];
        const blob = encodeWav(downsample(chunks, rate));
        this.pending++;
        this.queue = this.queue.then(() => this.sendWithRetry(seq, ch, blob, expect)).finally(() => {
          this.pending--;
          this.onState({ pending: this.pending });
        });
      }
      this.onState({ seq: this.seq, pending: this.pending });
    }

    async sendWithRetry(seq, channel, blob, expect) {
      for (let attempt = 1; attempt <= 4; attempt++) {
        try { await this.upload(seq, channel, blob, expect); return; }
        catch (err) {
          if (attempt === 4) { this.failed++; this.onError(err, { step: 'envio', seq, channel }); return; }
          await new Promise((r) => setTimeout(r, 2000 * attempt));
        }
      }
    }

    stopTracks() {
      [this.display, this.mic].forEach((s) => s && s.getTracks().forEach((t) => t.stop()));
    }

    /** Para, envia o último bloco e devolve {chunks, durationSec, failed}. */
    async stop() {
      if (!this.running) return { chunks: this.seq, durationSec: 0, failed: this.failed };
      clearInterval(this.timer);
      this.flush();
      this.running = false;
      this.stopTracks();
      await this.queue;
      try { await this.ctx.close(); } catch (_) { /* já fechado */ }
      return { chunks: this.seq, durationSec: Math.round((Date.now() - this.startedAt) / 1000),
               failed: this.failed, channels: this.channels };
    }
  }

  window.CallNotesRecorder = BrowserRecorder;
  window.CallNotesWav = { encodeWav, downsample };
})();
