"use strict";
// The VR view: shows the stereo picture from the PC with lens correction and sends the phone's
// orientation. Pictures arrive late, so each is turned by how far the head moved since. Uses
// app.js's connection (send, shared) once that has loaded.

// eslint-disable-next-line no-unused-vars
const vr = (() => {
  const view = document.getElementById("vr");
  const canvas = document.getElementById("vr-canvas");
  const note = document.getElementById("vr-note");
  const video = Object.assign(document.createElement("video"), {
    muted: true, playsInline: true, autoplay: true,
  });
  // Barrel distortion that cancels the lenses' (Cardboard v2's numbers).
  const K1 = 0.34, K2 = 0.55;
  const STATS_MS = 2000;
  // What can be set for the headset's lenses: key, name, limits, step and start.
  const LENS = [
    { key: "eyes", name: "Eye distance", min: 30, max: 60, step: 1, start: 42 },  // % of the width
    { key: "bend", name: "Lens bend", min: 0, max: 200, step: 5, start: 100 },
    { key: "zoom", name: "Zoom", min: 60, max: 150, step: 2, start: 100 },
  ];
  const GRID_MS = 5000;  // how long the grid stays after a change
  const lens = (index) => shared.vr?.[LENS[index].key] ?? LENS[index].start;
  const distance = document.getElementById("vr-distance");
  const self = { active: false, video };
  // How far one eye sees to the side and up on the screen: tangents of half the angle.
  const SIDE = Math.tan(85 / 2 * Math.PI / 180), UP = SIDE * 0.07 / 0.065;
  const HEADS_KEPT = 120;
  let setting = 0, lenses = null, gridUntil = 0;
  let peer = null, gl = null, uniforms = null, before = {};
  let drawn = 0, redrawn = 0, headless = 0, turned = 0;  // for the numbers
  let head = null;         // the phone's orientation now
  const heads = new Map(); // and what it was for each picture, by the picture's time stamp
  let reach = 1;           // how far the pictures go to each side and up and down, in radians
  let picture = null;      // time stamp of the picture on screen, null without one
  let turn = [0, 0, 0, 1]; // from that picture's orientation to the current one

  const tell = (message) => send({ vr: message });

  // ---------- orientation ----------

  function multiply([ax, ay, az, aw], [bx, by, bz, bw]) {
    return [aw * bx + ax * bw + ay * bz - az * by, aw * by - ax * bz + ay * bw + az * bx,
            aw * bz + ax * by - ay * bx + az * bw, aw * bw - ax * bx - ay * by - az * bz];
  }

  // Orientation of a camera looking out of the phone's back, in OpenXR's axes (x right, y up,
  // z backwards), from the angles of an orientation event and the screen's rotation.
  function orientation(alpha, beta, gamma, screenAngle) {
    const half = Math.PI / 360;
    const [x, y, z] = [beta * half, alpha * half, -gamma * half];
    const [s1, c1, s2, c2, s3, c3] = [Math.sin(x), Math.cos(x), Math.sin(y), Math.cos(y),
                                      Math.sin(z), Math.cos(z)];
    const device = [s1 * c2 * c3 + c1 * s2 * s3, c1 * s2 * c3 - s1 * c2 * s3,
                    c1 * c2 * s3 - s1 * s2 * c3, c1 * c2 * c3 + s1 * s2 * s3];
    const back = [-Math.SQRT1_2, 0, 0, Math.SQRT1_2];
    const turned = [0, 0, Math.sin(-screenAngle * half), Math.cos(-screenAngle * half)];
    return multiply(multiply(device, back), turned);
  }

  addEventListener("deviceorientation", (event) => {
    if (!self.active || event.alpha === null) return;
    head = orientation(event.alpha, event.beta, event.gamma, screen.orientation?.angle ?? 0);
    tell({ q: head.map((value) => +value.toFixed(5)) });
  });

  // ---------- video ----------

  function hangUp() {
    peer?.close();
    peer = null;
    video.srcObject = null;
    before = {};
    picture = null;
    heads.clear();
  }

  async function answer(sdp) {
    hangUp();
    const mine = peer = new RTCPeerConnection();
    mine.ontrack = ({ track, receiver }) => {
      // As little buffering as the browser allows.
      if ("jitterBufferTarget" in receiver) receiver.jitterBufferTarget = 0;
      video.srcObject = new MediaStream([track]);
      video.play().catch(() => {});
    };
    mine.onicecandidate = ({ candidate }) => candidate && mine === peer && tell({ candidate });
    mine.onconnectionstatechange = () => {
      if (mine === peer) note.textContent = `Video: ${mine.connectionState}`;
    };
    await mine.setRemoteDescription({ type: "offer", sdp });
    await mine.setLocalDescription();
    if (mine === peer) tell({ answer: mine.localDescription.sdp });
  }

  self.message = async (message) => {
    if (!self.active) return;
    if (message.at) {
      heads.set(message.at[0], message.at.slice(1));
      if (heads.size > HEADS_KEPT) heads.delete(heads.keys().next().value);
      return;
    }
    try {
      if (message.wait) {
        hangUp();
        clear();
        note.textContent = message.wait;
      } else if (message.error) {
        note.textContent = message.error;
      } else if (message.offer) {
        reach = message.view / 2 * Math.PI / 180;
        await answer(message.offer);
      } else if (message.candidate) {
        await peer?.addIceCandidate(message.candidate);
      }
    } catch (error) {
      note.textContent = String(error);
    }
  };

  setInterval(async () => {
    if (!peer) return;
    for (const report of (await peer.getStats()).values()) {
      if (report.type !== "inbound-rtp" || report.kind !== "video") continue;
      const since = (key) => (report[key] ?? 0) - (before[key] ?? 0);
      const each = (key, count) => Math.round(1000 * since(key) / Math.max(1, since(count)));
      const stats = {
        fps: report.framesPerSecond ?? 0, drawn: Math.round(drawn * 1000 / STATS_MS),
        dropped: since("framesDropped"), lost: since("packetsLost"),
        mbps: Math.round(since("bytesReceived") * 8 / STATS_MS / 100) / 10,
        bufferMs: each("jitterBufferDelay", "jitterBufferEmittedCount"),
        decodeMs: each("totalDecodeTime", "framesDecoded"),
        size: `${report.frameWidth}x${report.frameHeight}`,
        redrawn: Math.round(redrawn * 1000 / STATS_MS), headless, turned: Math.round(turned * 10) / 10,
      };
      redrawn = headless = turned = 0;
      before = report;
      drawn = 0;
      if (!stats.fps) continue;
      note.textContent = `${stats.fps} pictures/s, ${stats.bufferMs + stats.decodeMs} ms on the ` +
        `phone, ${stats.lost} lost`;
      tell({ stats });
    }
  }, STATS_MS);

  // ---------- drawing ----------

  function shader(type, source) {
    const made = gl.createShader(type);
    gl.shaderSource(made, source);
    gl.compileShader(made);
    if (!gl.getShaderParameter(made, gl.COMPILE_STATUS)) throw Error(gl.getShaderInfoLog(made));
    return made;
  }

  function prepare() {
    gl = canvas.getContext("webgl", { alpha: false, antialias: false, desynchronized: true });
    if (!gl) throw Error("This browser has no WebGL");
    const program = gl.createProgram();
    gl.attachShader(program, shader(gl.VERTEX_SHADER, `
      attribute vec2 corner; varying vec2 at;
      void main() { at = corner * 0.5 + 0.5; gl_Position = vec4(corner, 0.0, 1.0); }`));
    gl.attachShader(program, shader(gl.FRAGMENT_SHADER, `
      precision highp float;
      varying vec2 at; uniform sampler2D picture; uniform float aspect, k1, k2, eyes;
      uniform mat3 turn; uniform vec2 view; uniform float reach, bend, zoom, grid;
      void main() {
        float eye = step(0.5, at.x);
        // From the middle of the lens, which needn't be the middle of this half of the screen.
        vec2 p = vec2((at.x - 0.5 - (eye - 0.5) * eyes) * 4.0, at.y * 2.0 - 1.0);
        p.y /= aspect;  // the same distance on the screen in both directions
        float r = dot(p, p);
        // As tangents of the angle the eye sees it at.
        p *= (1.0 + bend * (k1 * r + k2 * r * r)) * view.x / zoom;
        if (any(greaterThan(abs(p), view))) { gl_FragColor = vec4(0, 0, 0, 1); return; }
        // Where this direction was in the picture, which has as many pixels for every degree.
        // Past its edge the last ones repeat.
        vec3 ray = turn * vec3(p, -1.0);
        if (ray.z > -0.05) { gl_FragColor = vec4(0, 0, 0, 1); return; }
        vec2 uv = clamp(atan(ray.xy / -ray.z) / reach * 0.5 + 0.5, 0.002, 0.998);
        gl_FragColor = texture2D(picture, vec2((uv.x + eye) * 0.5, 1.0 - uv.y));
        // Straight lines, to set the lenses by.
        vec2 line = abs(fract(p / 0.2 + 0.5) - 0.5) * 0.2;
        if (grid > 0.5 && min(line.x, line.y) < 0.005) gl_FragColor = vec4(1.0, 0.7, 0.0, 1.0);
      }`));
    gl.linkProgram(program);
    gl.useProgram(program);
    gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
    const corner = gl.getAttribLocation(program, "corner");
    gl.enableVertexAttribArray(corner);
    gl.vertexAttribPointer(corner, 2, gl.FLOAT, false, 0, 0);
    gl.bindTexture(gl.TEXTURE_2D, gl.createTexture());
    for (const [key, value] of [[gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE],
      [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE], [gl.TEXTURE_MIN_FILTER, gl.LINEAR],
      [gl.TEXTURE_MAG_FILTER, gl.LINEAR]]) gl.texParameteri(gl.TEXTURE_2D, key, value);
    uniforms = { aspect: gl.getUniformLocation(program, "aspect"),
                 eyes: gl.getUniformLocation(program, "eyes"),
                 turn: gl.getUniformLocation(program, "turn"),
                 reach: gl.getUniformLocation(program, "reach"),
                 bend: gl.getUniformLocation(program, "bend"),
                 zoom: gl.getUniformLocation(program, "zoom"),
                 grid: gl.getUniformLocation(program, "grid") };
    gl.uniform2f(gl.getUniformLocation(program, "view"), SIDE, UP);
    gl.uniform1f(gl.getUniformLocation(program, "k1"), K1);
    gl.uniform1f(gl.getUniformLocation(program, "k2"), K2);
    video.requestVideoFrameCallback(receive);
  }

  function clear() {
    if (!gl) return;
    gl.clearColor(0, 0, 0, 1);
    gl.clear(gl.COLOR_BUFFER_BIT);
  }

  function receive(_now, { rtpTimestamp }) {
    video.requestVideoFrameCallback(receive);
    if (!self.active || !peer) return;
    drawn += 1;
    picture = rtpTimestamp ?? 0;
    if (!heads.has(picture)) headless += 1;
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGB, gl.RGB, gl.UNSIGNED_BYTE, video);
  }

  function matrix([x, y, z, w]) {  // column by column
    return [1 - 2 * (y * y + z * z), 2 * (x * y + w * z), 2 * (x * z - w * y),
            2 * (x * y - w * z), 1 - 2 * (x * x + z * z), 2 * (y * z + w * x),
            2 * (x * z + w * y), 2 * (y * z - w * x), 1 - 2 * (x * x + y * y)];
  }

  // Every time the screen refreshes, also without a new picture.
  function draw() {
    if (!self.active) return;
    requestAnimationFrame(draw);
    if (picture === null) return;
    redrawn += 1;
    // Without its orientation (not here yet), the previous picture's turn is the best guess.
    const then = heads.get(picture);
    if (then && head) {
      turn = multiply([-then[0], -then[1], -then[2], then[3]], head);
      turned = Math.max(turned, Math.acos(Math.min(1, Math.abs(turn[3]))) * 360 / Math.PI);
    }
    const width = Math.round(view.clientWidth * devicePixelRatio);
    const height = Math.round(view.clientHeight * devicePixelRatio);
    if (canvas.width !== width || canvas.height !== height) Object.assign(canvas, { width, height });
    gl.viewport(0, 0, width, height);
    gl.uniform1f(uniforms.aspect, width / 2 / height);
    gl.uniform1f(uniforms.eyes, lens(0) / 100);
    gl.uniform1f(uniforms.bend, lens(1) / 100);
    gl.uniform1f(uniforms.zoom, lens(2) / 100);
    gl.uniform1f(uniforms.grid, gridShown() ? 1 : 0);
    showDistance();
    gl.uniform1f(uniforms.reach, reach);
    gl.uniformMatrix3fv(uniforms.turn, false, matrix(turn));
    gl.drawArrays(gl.TRIANGLES, 0, 3);
  }

  // ---------- lenses ----------

  function showDistance() {
    const text = `${LENS[setting].name} ${lens(setting)} \u203a`;
    if (distance.textContent !== text) distance.textContent = text;
  }

  function change(direction) {
    const { key, min, max, step } = LENS[setting];
    const value = Math.min(max, Math.max(min, Math.round(lens(setting)) + direction * step));
    shared.vr = { ...shared.vr, [key]: value };
    showDistance();
    send({ set: { path: ["vr", key], value } });
  }

  function gridShown() {
    const now = LENS.map((_, index) => lens(index)).join();
    if (lenses !== null && lenses !== now) gridUntil = performance.now() + GRID_MS;
    lenses = now;
    return performance.now() < gridUntil;
  }

  // ---------- opening and closing ----------

  async function open() {
    if (self.active) return;
    view.hidden = false;
    self.active = true;
    try {
      if (!window.isSecureContext) throw Error("VR needs the https address from the PC app");
      if (!gl) prepare();
    } catch (error) {
      note.textContent = String(error.message ?? error);
      return;
    }
    note.textContent = "Connecting";
    showDistance();
    requestAnimationFrame(draw);
    if (!shared.vr?.enabled) send({ set: { path: ["vr", "enabled"], value: true } });
    tell({ play: true });
    requestMotionPermission();
    await enterFullscreen();
    try {
      await screen.orientation.lock("landscape");
    } catch {
      // Not supported: the phone has to be turned by hand.
    }
  }

  function close() {
    if (!self.active) return;
    self.active = false;
    tell({ stop: true });
    hangUp();
    clear();
    view.hidden = true;
    screen.orientation?.unlock?.();
  }

  // After the connection was lost the PC has forgotten this phone.
  self.connected = () => { if (self.active) tell({ play: true }); };

  document.getElementById("open-vr").addEventListener("click", open);
  document.getElementById("vr-close").addEventListener("click", close);
  document.getElementById("vr-closer").addEventListener("click", () => change(-1));
  document.getElementById("vr-apart").addEventListener("click", () => change(1));
  distance.addEventListener("click", () => {
    setting = (setting + 1) % LENS.length;
    showDistance();
  });
  canvas.addEventListener("click", () => tell({ center: true }));
  // The phone's back gesture leaves fullscreen, and VR with it.
  document.addEventListener("fullscreenchange", () => {
    if (!document.fullscreenElement) close();
  });
  return self;
})();
