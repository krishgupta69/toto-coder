// The ink press: draws a three.js scene as a printed comic. Pass one writes flat colour, normal, depth and an id
// per pixel. Pass two adds the light (lit or shade, with dots where they meet), the ink lines, the painted sky, and
// the wave that turns the print into falling code. Colours are screen colours all the way through.
const PAL = { ink: '#020806', paper: '#dcebcd', low: '#93c186', mid: '#2a6347', top: '#04130e', phos: '#2dff7f', red: '#d3342f', gold: '#eab33a', blue: '#2f78b8' };
const v3 = (h) => new V3(...hex(h));
const U = { uLeak: { value: 0 }, uFlash: { value: 0 }, uWave: { value: 0 }, uFrom: { value: new V3() } };
const paintTex = (w, h, draw, o = {}) => { const c = document.createElement('canvas'); c.width = w; c.height = h; const g = c.getContext('2d'); g.lineJoin = g.lineCap = 'round'; draw(g, w, h); const t = new THREE.CanvasTexture(c); t.anisotropy = 16; t.wrapS = t.wrapT = THREE.RepeatWrapping; if (o.nearest) { t.minFilter = t.magFilter = THREE.NearestFilter; t.generateMipmaps = false; } return t; };

// kind: 0 flat and unlit, 1 lit or shade, 2 always shade (a cast shadow), 3 ground. only: 1 before the wave, 2 after it
const MATS = {};
function inkMat({ kind = 1, only = 0, map = null, real = null, ground = 0 } = {}) {
  const key = [kind, only, map?.id, real?.id, ground].join();
  return MATS[key] ||= new THREE.ShaderMaterial({ glslVersion: THREE.GLSL3, side: THREE.DoubleSide, vertexColors: true, defines: { ...(map ? { MAP: 1 } : {}), ...(ground ? { GROUND: ground.toFixed(1) } : {}) },
    uniforms: { ...U, uId: { value: 0 }, uKind: { value: kind }, uOnly: { value: only }, map: { value: map }, mapB: { value: real || map } },
    vertexShader: `out vec3 vN, vC, vW; out vec2 vT; out float vD; void main(){ vec4 w = modelMatrix * vec4(position, 1.); vW = w.xyz; vN = mat3(modelMatrix) * normal; vC = color; vT = uv; vec4 v = viewMatrix * w; vD = -v.z; gl_Position = projectionMatrix * v; }`,
    fragmentShader: `layout(location = 0) out vec4 oA; layout(location = 1) out vec4 oN; in vec3 vN, vC, vW; in vec2 vT; in float vD; uniform float uId, uKind, uOnly, uWave; uniform vec3 uFrom; uniform sampler2D map, mapB;
      void main(){ bool real = distance(vW, uFrom) < uWave; if (uId > 510. && vD < 2.1) discard; if (uOnly == 1. && real || uOnly == 2. && !real) discard; vec3 c = vC;
        #ifdef MAP
        vec2 t = vT;
        #ifdef GROUND
        t = vW.xz / GROUND;
        #endif
        c *= real ? texture(mapB, t).rgb : texture(map, t).rgb;
        #endif
        vec3 n = normalize(vN); oA = vec4(c, uId * 4. + uKind); oN = vec4(gl_FrontFacing ? n : -n, vD); }` });
}
function stampId(r, s, c, g, m) { m.uniforms.uId.value = this.userData.id; m.uniformsNeedUpdate = true; }
const CAST = [];                                // everything that throws a shadow on the ground
function part(shape, parent, id, o = {}) {
  const m = new THREE.Mesh(shape instanceof Build ? shape.geo({ crease: o.crease ?? 62 }) : shape, inkMat(o)); m.userData.id = id; m.onBeforeRender = stampId; if (parent) parent.add(m); if (o.cast) CAST.push(m); return m;
}

class Press {
  constructor(canvas, glyphs) {
    const R = this.r = new THREE.WebGLRenderer({ canvas, antialias: false, preserveDrawingBuffer: true }); R.setPixelRatio(1); R.setSize(1080, 1920, false); R.outputColorSpace = THREE.LinearSRGBColorSpace; R.setClearColor(0x000000, 0);
    this.scene = new THREE.Scene(); this.cam = new THREE.PerspectiveCamera(44, 9 / 16, .08, 400); this.w = 2160; this.h = 3840;
    this.g = new THREE.WebGLRenderTarget(this.w, this.h, { count: 2, type: THREE.HalfFloatType, minFilter: THREE.NearestFilter, magFilter: THREE.NearestFilter });
    this.big = new THREE.WebGLRenderTarget(this.w, this.h, { depthBuffer: false });
    const vs = 'out vec2 vU; void main(){ vU = uv; gl_Position = vec4(position.xy, 0., 1.); }', S = (u, f) => new THREE.ShaderMaterial({ glslVersion: THREE.GLSL3, uniforms: u, vertexShader: vs, fragmentShader: 'out vec4 o; in vec2 vU; ' + f, depthTest: false, depthWrite: false });
    this.quad = new THREE.Mesh(new THREE.PlaneGeometry(2, 2)); this.quad.frustumCulled = false; this.qc = new THREE.OrthographicCamera(-1, 1, 1, -1, 0, 1);
    this.down = S({ t: { value: this.big.texture } }, 'uniform sampler2D t; void main(){ o = vec4(texture(t, vU).rgb, 1.); }');
    this.sun = new V3(-.62, .62, .48).normalize();
    this.ink = S({ ...U, tA: { value: this.g.textures[0] }, tN: { value: this.g.textures[1] }, tG: { value: glyphs }, uT: { value: 0 }, uEye: { value: new V3() }, uCam: { value: new THREE.Matrix3() }, uTan: { value: new THREE.Vector2() }, uSun: { value: this.sun }, uRay: { value: new V3(0, .3, -1) },
      INK: { value: v3(PAL.ink) }, LOW: { value: v3(PAL.low) }, MID: { value: v3(PAL.mid) }, TOP: { value: v3(PAL.top) }, PHOS: { value: v3(PAL.phos) } }, `
      uniform sampler2D tA, tN, tG; uniform float uT, uWave, uLeak, uFlash; uniform vec3 uEye, uFrom, uSun, uRay, INK, LOW, MID, TOP, PHOS; uniform mat3 uCam; uniform vec2 uTan;
      const vec2 RES = vec2(2160., 3840.); const vec3 SUN = vec3(.88, 1.02, .82), SHADE = vec3(.085, .205, .16);
      float h21(vec2 p){ uint h = uint(int(floor(p.x)) + 9999) * 1597334677u ^ uint(int(floor(p.y)) + 9999) * 3812015801u; h = (h ^ (h >> 15u)) * 2246822519u; h = (h ^ (h >> 13u)) * 3266489917u; h ^= h >> 16u; return float(h >> 8u) / 16777216.; }
      float vn(vec2 p){ vec2 i = floor(p), f = fract(p); f = f * f * (3. - 2. * f); return mix(mix(h21(i), h21(i + vec2(1, 0)), f.x), mix(h21(i + vec2(0, 1)), h21(i + vec2(1, 1)), f.x), f.y); }
      vec3 rayOf(vec2 u){ return uCam * vec3((u * 2. - 1.) * uTan, -1.); }
      float dotsAt(vec2 px, float cover){ vec2 q = mat2(.7071, .7071, -.7071, .7071) * px / 19.; return step(length(fract(q) - .5), sqrt(cover) * .6); }
      vec3 sky(vec3 d){ d = normalize(d); float h = d.y, az = atan(d.x, d.z); vec3 r = normalize(uRay), a = normalize(cross(r, vec3(0, 1, 0))), b = cross(a, r); vec2 q = vec2(dot(d, a), dot(d, b));
        float t = pow(clamp((h + .02) / .62, 0., 1.), .72) + sin(az * 6. + h * 9.) * .012; t = floor(t * 7.) / 7.; vec3 c = t < .5 ? mix(LOW, MID, t * 2.) : mix(MID, TOP, (t - .5) * 1.5);
        if (fract(atan(q.y, q.x) * 14. / 6.28318) < .5 && dot(d, r) > 0.) c = mix(c, LOW, .07);                                                 // printed rays behind the cloud
        for (int i = 0; i < 2; i++) { float n = i == 0 ? 210. : 130., cell = floor(az / 6.28318 * n), top = (i == 0 ? .085 : .05) * (.35 + h21(vec2(cell, float(i) + 3.))) + .015; if (h < top) c = i == 0 ? mix(MID, LOW, .22) : mix(TOP, MID, .62); }
        return c; }
      // the printed picture at one spot: flat colour, lit or shaded, with dots on the border between the two
      vec3 print(vec2 u, vec2 px, float dotty, out float lum){ vec4 A = texture(tA, u + vec2(1.6, -1.3) / RES * dotty), N = texture(tN, u); float kind = mod(texture(tA, u).a + .25, 4.); kind = floor(kind); if (N.w <= 0.) { lum = 0.; return sky(rayOf(u)); }
        if (mod(floor(A.a / 4.), 512.) != mod(floor(texture(tA, u).a / 4.), 512.)) A = texture(tA, u); vec3 c = A.rgb; float haze = floor(clamp((N.w - 13.) / 62., 0., 1.) * 5.) / 5. * .74; lum = dot(c, vec3(.3, .59, .11));
        if (kind > .5) { vec3 P = uEye + rayOf(u) * N.w; float ndl = dot(N.xyz, uSun), lit = step(.12, ndl), cover = smoothstep(-.30, .12, ndl) * .46;
          if (kind > 1.5 && kind < 2.5) { lit = 0.; cover = .05; } if (kind > 2.5) { float e = P.x - 3.6 - 1.5 * step(.5, fract(P.z / 27.)); lit = step(e, 0.); cover = smoothstep(1.3, 0., e) * .5; }
          float L = max(max(lit, dotty > .5 ? dotsAt(px, cover) : cover), uFlash * .8), id = floor(A.a / 4. + .01); vec3 V = normalize(rayOf(u)); c *= mix(SHADE, SUN, L); lum *= mix(.62, 1.12, L);
          if (id > 0. && id < 30.) { if (id < 12. && id != 4. && id != 9.) { float s = pow(max(dot(N.xyz, normalize(uSun - V)), 0.), 9.); c = mix(c, vec3(.42, .60, .51), max(step(.62, s), dotsAt(px, smoothstep(.16, .62, s) * .30)) * .8); }
            float rim = 1. - abs(dot(N.xyz, V)); if (dot(N.xyz, uCam * vec3(.92, .25, -.1)) > .25 && kind < 1.5) c = mix(c, c + PHOS * .34, step(.60, rim)); }
          if (kind > 2.5) { float wet = step(.47, vn(P.xz * vec2(.75, .42)) + .10 * vn(P.xz * 3.1)); vec3 m = V; m.y = abs(m.y); m.x += (vn(P.xz * 5. + uT * 1.5) - .5) * .10; c = mix(c * .62, sky(m) * .82, wet * .80); lum = max(lum * .8, wet * .30); } }
        lum *= 1. - haze * .35; return mix(c, mix(LOW, MID, .35), haze); }
      void main(){ vec2 px = vU * RES; float beat = floor(uT * 6.); vec2 wob = (vec2(vn(px * .011 + beat * 7.), vn(px * .011 + 40. + beat * 5.)) - .5) * 3.4; vec2 u = vU + wob / RES;
        vec4 A = texture(tA, u), N = texture(tN, u); float d = N.w > 0. ? N.w : 900., id = floor(A.a / 4. + .01), kind = floor(mod(A.a + .25, 4.)); vec3 P = uEye + rayOf(u) * d; float far = min(distance(P, uFrom), 105.); bool hero = id > 0. && id < 30.;
        float lum; vec3 c = print(u, px, 1., lum);
        // ink: where the id, the depth or the surface direction jumps
        float near = d; for (int i = 0; i < 4; i++) { vec2 q = vec2(i < 2 ? 1. : -1., i % 2 == 0 ? 1. : -1.) * 5.; float dn = texture(tN, u + q / RES).w; if (dn > 0.) near = min(near, dn); }
        bool drop = id > 510.;
        float R = clamp(9. / near + 2.1, 2.4, 6.2), e = 0., other = 0.;
        for (int i = 0; i < 8; i++) { float a = float(i) * .7854; vec2 q = vec2(cos(a), sin(a)) * R / RES; vec4 a2 = texture(tA, u + q), n2 = texture(tN, u + q); float d2 = n2.w > 0. ? n2.w : 900., id2 = floor(a2.a / 4. + .01), k2 = floor(mod(a2.a + .25, 4.));
          if (id2 > 0. && id2 < 30.) other = 1.; if (id2 > 510. || id > 510.) continue; bool flat2 = (kind > 1.5 || d > 800.) && (k2 > 1.5 || d2 > 800.);
          if (!flat2 && id2 != id) e = 1.; if (!flat2 && abs(d2 - d) > .05 * min(d, d2) + .06) e = max(e, step(abs(dot(N.xyz, normalize(rayOf(u)))) < .25 ? .3 : .0, abs(d2 - d) / min(d, d2))); }
        for (int i = 0; i < 4; i++) { float a = float(i) * 1.5708 + .4; vec2 q = vec2(cos(a), sin(a)) * R * .55 / RES; vec4 n2 = texture(tN, u + q); if (!drop && n2.w > 0. && kind == 1. && floor(texture(tA, u + q).a / 4. + .01) == id && dot(n2.xyz, N.xyz) < .45) e = 1.; }
        float haze = floor(clamp((near - 13.) / 62., 0., 1.) * 5.) / 5. * .74; vec3 line = mix(INK, mix(LOW, MID, .35), haze);
        // the wave: past it the same picture is set in falling code instead of dots
        bool real = far < uWave && !hero;
        if (real) { vec2 cell = vec2(30., 40.), k = floor(px / cell), m = (k + .5) * cell; float cl; vec3 cc = print(m / RES, m, 0., cl); vec4 cn = texture(tN, m / RES); if (cn.w <= 0.) cl = .05;
          float col = h21(vec2(k.x, 7.)), run = 1. - fract(k.y / 96. + uT * (.16 + .3 * col) + col * 9.), rain = pow(run, 5.), v = clamp(pow(cl, .75) * (.95 + .75 * run) + rain * (cn.w <= 0. ? .8 : .35), 0., 1.);
          float gi = floor(h21(k + floor(uT * (2. + 5. * h21(k)) ) * 17.) * 100.); vec2 f = fract(px / cell); float ink = texture(tG, vec2((mod(gi, 10.) + f.x) / 10., 1. - (floor(gi / 10.) + 1. - f.y) / 10.)).r;
          c = mix(vec3(.010, .045, .034), PHOS, .36 * pow(cl, 1.3)); c = mix(c, mix(PHOS * (.28 + .95 * v), vec3(.92, 1., .95), smoothstep(.86, 1., rain) * .9), ink * smoothstep(.05, .30, v)); line = PHOS * .62; e *= .85 * (1. - haze); }
        else { bool air = d > 800.; if (!hero && !drop && (air || (id > 39. && id < 320.))) { vec2 cell = vec2(34., 45.), k = floor(px / cell), f = fract(px / cell); float col = h21(vec2(k.x, 3.)), run = 1. - fract(k.y / 86. + uT * (.10 + .22 * col) + col * 7.), gi = floor(h21(k + floor(uT * 3.) * 13.) * 100.), q = texture(tG, vec2((mod(gi, 10.) + f.x) / 10., 1. - (floor(gi / 10.) + 1. - f.y) / 10.)).r;
            float on = step(1. - (air ? .80 : .16 + .70 * uLeak), h21(vec2(k.x, 11.))) * pow(run, 2.6); c = mix(c, mix(PHOS * .80, vec3(.88, 1., .9), step(.965, run)), q * on * (air ? .80 : .45 + .5 * uLeak)); }
          if (id != 15.) { float g = dot(c, vec3(.30, .59, .11)); vec3 duo = vec3(g * .56, g * .98, g * .66); c = mix(duo, c, hero ? (id > 16. ? .93 : .80) : .24); c = mix(c, c * c * (3. - 2. * c), .55); if (!hero) c = mix(c, vec3(.80, 1., .86), uFlash * (air ? .55 : .12)); } }
        if (hero && other > .5 && uWave > 1.5) line = INK;
        c = mix(c, line, e); if (!hero && e < .5 && other > .5 && uWave > 1.5) c = PHOS;
        float front = far - uWave; if (uWave > .01 && !hero && front > 0. && front < 1.1 + uWave * .05) c = mix(c, vec3(.93, 1., .95), step(h21(floor(px / 15.)), 1. - front / (1.1 + uWave * .05)));
        if (!real) c *= .965 + .05 * vn(px * .35); o = vec4(clamp(c, 0., 1.), 1.); }`);
  }
  pass(m, to) { this.quad.material = m; this.r.setRenderTarget(to); this.r.render(this.quad, this.qc); }
  shadows() {                                   // each shape again, pressed flat on the ground along the sunlight
    const s = this.sun, F = new THREE.Matrix4().set(1, -s.x / s.y, 0, 0, 0, 0, 0, .012, 0, -s.z / s.y, 1, 0, 0, 0, 0, 1); this.sh ||= CAST.map((m) => { const q = new THREE.Mesh(m.geometry, this.shade); q.userData.id = 0; q.onBeforeRender = stampId; q.matrixAutoUpdate = q.matrixWorldAutoUpdate = q.frustumCulled = false; this.scene.add(q); return q; });
    CAST.forEach((m, i) => { let v = true; for (let p = m; p; p = p.parent) v &&= p.visible; this.sh[i].visible = v; if (v) this.sh[i].matrixWorld.multiplyMatrices(F, m.matrixWorld); });
  }
  render(t) {
    const c = this.cam, u = this.ink.uniforms; this.scene.updateMatrixWorld(); this.shadows(); c.updateProjectionMatrix(); c.updateMatrixWorld();
    u.uT.value = t; u.uEye.value.copy(c.position); u.uCam.value.setFromMatrix4(c.matrixWorld); const k = Math.tan(c.fov * Math.PI / 360); u.uTan.value.set(k * 9 / 16, k);
    this.r.setRenderTarget(this.g); this.r.clear(); this.r.render(this.scene, c); this.pass(this.ink, this.big); this.pass(this.down, null);
  }
}
await document.fonts.load('500 40px "JetBrains Mono"');
const LETTERS = [...'ｱｲｳｴｵｶｷｸｹｺｻｼｽｾｿﾀﾁﾂﾃﾄﾅﾆﾇﾈﾊﾋﾌﾍﾎﾏﾐﾑﾒﾓﾔﾕﾖﾗﾘﾙﾚﾛﾜ', ...'अआइउएकखगघचछजटडतदनपबमयरलवशसह', ...'0123456789<>{}=+*:'];
const press = new Press($('gl'), paintTex(600, 800, (g) => { g.fillStyle = '#000'; g.fillRect(0, 0, 600, 800); g.fillStyle = '#fff'; g.textAlign = 'center'; g.textBaseline = 'middle'; g.font = '500 56px "JetBrains Mono","Yu Gothic","MS Gothic","Nirmala UI",monospace';
  for (let i = 0; i < 100; i++) g.fillText(LETTERS[i % LETTERS.length], (i % 10 + .5) * 60, (Math.floor(i / 10) + .53) * 80, 56); }));
