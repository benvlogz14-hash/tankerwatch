/* TankerWatch voice input: microphone -> 16 kHz PCM -> POST /api/voice -> text.
 *
 *   TWVoiceInput.status()                              Promise<status object>, see tankerwatch/voice.py
 *   TWVoiceInput.setup(onProgress)                     downloads the model once; resolves when ready
 *   TWVoiceInput.listen({onLevel, onState, signal})    Promise<string>; '' when nothing was said
 *
 * onLevel(0..1) runs about 20 times a second. onState gets 'starting', 'listening', 'hearing', 'thinking'
 * and always ends with 'idle'. Aborting the signal rejects with an AbortError. Every other rejection is an
 * Error whose message can be shown as is. The microphone is released however listen() ends.
 */
(function (global) {
  'use strict';

  var RATE = 16000;
  var FRAME = 2048;              // samples per level reading, 43 ms at 48 kHz
  var END_SILENCE = 1.0;         // seconds of quiet after speech that end the clip
  var NO_SPEECH = 8;             // give up when nobody has said anything
  var MAX_TOTAL = 15;            // the server refuses anything longer
  var MIN_SPEECH = 0.12;         // shorter bursts are clicks and key presses
  var LEAD = 0.3, TAIL = 0.3;    // quiet kept either side; much more makes the model drop short words
  var FLOOR_WINDOW = 1.5;        // the quietest moment in this window is the room noise

  var WORKLET = [
    'registerProcessor("tw-capture", class extends AudioWorkletProcessor {',
    '  constructor() { super(); this.buf = new Float32Array(' + FRAME + '); this.n = 0; }',
    '  process(inputs) {',
    '    var ch = inputs[0][0];',
    '    if (ch) for (var i = 0; i < ch.length; i++) {',
    '      this.buf[this.n++] = ch[i];',
    '      if (this.n === this.buf.length) { this.port.postMessage(this.buf.slice(0)); this.n = 0; }',
    '    }',
    '    return true;',
    '  }',
    '});'
  ].join('\n');

  var active = false;

  // ---------------------------------------------------------------- server
  async function call(path, opts) {
    var res;
    try {
      res = await fetch(path, opts);
    } catch (e) {
      if (e && e.name === 'AbortError') throw e;
      throw new Error('TankerWatch is not answering. Is it still running?');
    }
    var body = await res.json().catch(function () { return {}; });
    if (!res.ok) throw new Error(typeof body.detail === 'string' ? body.detail : 'Voice failed (error ' + res.status + ').');
    return body;
  }

  function status() { return call('/api/voice/status'); }

  async function setup(onProgress) {
    var st = await call('/api/voice/setup', { method: 'POST', headers: { 'X-TankerWatch': '1' } });
    for (;;) {
      if (onProgress) onProgress(st);
      if (st.ready) return st;
      if (st.state === 'error') throw new Error(st.error);
      if (st.state === 'idle') throw new Error('The voice download stopped. Please try again.');
      await new Promise(function (r) { setTimeout(r, 500); });
      st = await status();
    }
  }

  // ---------------------------------------------------------------- when to stop
  /* Feed it one loudness reading per frame; it answers '' (carry on), 'done' or 'nothing'. */
  function Detector(frameSeconds) {
    this.dt = frameSeconds;
    this.t = 0;
    this.recent = [];
    this.run = 0;                // current unbroken stretch of sound
    this.start = null;           // seconds, once speech is confirmed
    this.last = 0;               // end of the latest sound
  }
  Detector.prototype.push = function (rms) {
    this.t += this.dt;
    this.recent.push(rms);
    if (this.recent.length > FLOOR_WINDOW / this.dt) this.recent.shift();
    var gate = Math.min(0.06, Math.max(0.006, Math.min.apply(null, this.recent) * 3));
    if (this.start != null) gate *= 0.7;       // word endings are quieter than word starts
    if (rms > gate) {
      this.run += this.dt;
      if (this.start == null && this.run >= MIN_SPEECH) this.start = this.t - this.run;
      if (this.start != null) this.last = this.t;
    } else {
      this.run = 0;
    }
    if (this.start == null) return this.t >= NO_SPEECH ? 'nothing' : '';
    return this.t - this.last >= END_SILENCE || this.t >= MAX_TOTAL ? 'done' : '';
  };

  // ---------------------------------------------------------------- audio
  function rmsOf(buf) {
    var sum = 0;
    for (var i = 0; i < buf.length; i++) sum += buf[i] * buf[i];
    return Math.sqrt(sum / buf.length);
  }

  /* Join the frames between two times, resample with the browser's own filter, convert to Int16. */
  async function toPcm(frames, rate, from, to) {
    var all = new Float32Array(frames.length * FRAME);
    frames.forEach(function (f, i) { all.set(f, i * FRAME); });
    var clip = all.subarray(Math.max(0, Math.floor(from * rate)), Math.min(all.length, Math.ceil(to * rate)));
    if (rate !== RATE) {
      var off = new OfflineAudioContext(1, Math.ceil(clip.length * RATE / rate), RATE);
      var buf = off.createBuffer(1, clip.length, rate);
      buf.copyToChannel(clip, 0);
      var src = off.createBufferSource();
      src.buffer = buf;
      src.connect(off.destination);
      src.start();
      clip = (await off.startRendering()).getChannelData(0);
    }
    var n = Math.min(clip.length, RATE * MAX_TOTAL), out = new DataView(new ArrayBuffer(n * 2));
    for (var i = 0; i < n; i++) out.setInt16(i * 2, Math.max(-1, Math.min(1, clip[i])) * 32767, true);
    return out.buffer;
  }

  function micError(e) {
    var msg = {
      NotAllowedError: 'Microphone access is blocked. Allow it for TankerWatch, and check Windows Settings > Privacy > Microphone.',
      NotFoundError: 'No microphone was found. Plug one in and try again.',
      NotReadableError: 'The microphone could not be opened. Another program may be using it.'
    };
    msg.SecurityError = msg.NotAllowedError;
    msg.OverconstrainedError = msg.NotFoundError;
    return new Error(msg[e && e.name] || 'The microphone could not be started.');
  }

  /* Deliver FRAME-sized Float32Arrays to onFrame: AudioWorklet, or ScriptProcessor where that fails. */
  async function capture(ctx, source, onFrame) {
    var node, url;
    try {
      url = URL.createObjectURL(new Blob([WORKLET], { type: 'text/javascript' }));
      await ctx.audioWorklet.addModule(url);
      node = new AudioWorkletNode(ctx, 'tw-capture', { channelCount: 1, channelCountMode: 'explicit' });
      node.port.onmessage = function (e) { onFrame(e.data); };
    } catch (e) {
      node = ctx.createScriptProcessor(FRAME, 1, 1);
      node.onaudioprocess = function (ev) { onFrame(new Float32Array(ev.inputBuffer.getChannelData(0))); };
    } finally {
      if (url) URL.revokeObjectURL(url);
    }
    source.connect(node);
    node.connect(ctx.destination);  // keeps it running; its output is silent
    return node;                    // the caller holds it so it is not garbage collected
  }

  /* Record one utterance. Resolves to PCM, or null when nobody spoke. */
  async function record(onLevel, onState, signal) {
    var stream, ctx, node, timer, onAbort;
    var aborted = new Promise(function (_, reject) {
      onAbort = function () { reject(new DOMException('Listening was cancelled.', 'AbortError')); };
      if (signal) signal.addEventListener('abort', onAbort);
    });
    aborted.catch(function () {});  // handled through the races below
    if (signal && signal.aborted) onAbort();
    try {
      if (!navigator.mediaDevices) throw new Error('The microphone only works when TankerWatch is opened at http://127.0.0.1.');
      var asking = navigator.mediaDevices.getUserMedia({
        audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true }
      });
      asking.then(function (s) {    // permission granted after a cancel: hand the microphone straight back
        if (signal && signal.aborted) release(s);
      }, function () {});
      try {
        stream = await Promise.race([asking, aborted]);
      } catch (e) {
        throw e && e.name === 'AbortError' && signal && signal.aborted ? e : micError(e);
      }
      var AC = global.AudioContext || global.webkitAudioContext;
      ctx = new AC();
      if (ctx.state === 'suspended') ctx.resume().catch(function () {});

      var frames = [], det = new Detector(FRAME / ctx.sampleRate);
      var finished = new Promise(function (resolve, reject) {
        var onFrame = function (frame) {
          try {
            var level = rmsOf(frame), before = det.start;
            frames.push(frame);
            var verdict = det.push(level);
            onLevel(Math.min(1, level * 8));
            if (before == null && det.start != null) onState('hearing');
            if (verdict) resolve();
          } catch (e) { reject(e); }
        };
        stream.getAudioTracks()[0].onended = function () { reject(new Error('The microphone was disconnected.')); };
        // Counting is by audio received, so this only fires if the device stops sending any.
        timer = setTimeout(function () {
          if (det.start != null) resolve(); else reject(new Error('No sound is coming from the microphone.'));
        }, (MAX_TOTAL + 2) * 1000);
        capture(ctx, ctx.createMediaStreamSource(stream), onFrame).then(function (n) {
          node = n;
          onState('listening');
        }).catch(reject);
      });
      await Promise.race([finished, aborted]);
      release(stream);              // the light goes off before the thinking starts
      return det.start == null ? null : await toPcm(frames, ctx.sampleRate, det.start - LEAD, det.last + TAIL);
    } finally {
      clearTimeout(timer);
      if (signal) signal.removeEventListener('abort', onAbort);
      if (stream) release(stream);
      if (node) {
        if (node.port) node.port.onmessage = null;
        node.onaudioprocess = null;
        node.disconnect();
      }
      if (ctx) ctx.close().catch(function () {});
    }
  }

  function release(stream) {
    stream.getTracks().forEach(function (t) { t.onended = null; t.stop(); });
  }

  async function listen(opts) {
    opts = opts || {};
    var onLevel = opts.onLevel || function () {}, onState = opts.onState || function () {};
    if (active) throw new Error('Already listening.');
    active = true;
    try {
      onState('starting');
      var pcm = await record(onLevel, onState, opts.signal);
      if (!pcm) return '';
      onState('thinking');
      var res = await call('/api/voice', {
        method: 'POST', body: pcm, signal: opts.signal,
        headers: { 'X-TankerWatch': '1', 'Content-Type': 'application/octet-stream' }
      });
      return res.text || '';
    } finally {
      active = false;
      onState('idle');
    }
  }

  global.TWVoiceInput = { status: status, setup: setup, listen: listen, _Detector: Detector };
})(window);
