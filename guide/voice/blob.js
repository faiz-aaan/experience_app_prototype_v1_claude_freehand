// The guide's body: a soft drop of colour, drawn on the graphics card. Its movement says what it is doing.

const VERTEX = "attribute vec2 p;varying vec2 v;void main(){v=p;gl_Position=vec4(p,0.,1.);}";
const FRAGMENT = `
precision highp float;
varying vec2 v;
uniform float time, wobble, size, swirl, beat;
float hash(vec2 p){p=fract(p*vec2(123.34,456.21));p+=dot(p,p+45.32);return fract(p.x*p.y);}
float noise(vec2 p){
  vec2 i=floor(p),f=fract(p);f=f*f*(3.-2.*f);
  return mix(mix(hash(i),hash(i+vec2(1,0)),f.x),mix(hash(i+vec2(0,1)),hash(i+vec2(1,1)),f.x),f.y);
}
void main(){
  float r=length(v);
  vec2 dir=v/max(r,.001);
  float edge=size+beat*.05
    +(noise(dir*1.3+vec2(time*.5,-time*.3))-.5)*wobble
    +(noise(dir*2.6-vec2(time*.7,time*.4))-.5)*wobble*(.35+beat*.6);
  float a=swirl*(1.-r)*2.4;
  vec2 q=mat2(cos(a),-sin(a),sin(a),cos(a))*v;
  float n1=noise(q*1.5+vec2(time*.22,time*.13));
  float n2=noise(q*1.9+n1*1.6-vec2(time*.16,-time*.2)+7.);
  vec3 mango=vec3(1.,.78,.16),chilli=vec3(1.,.3,.12),guava=vec3(1.,.55,.72),lime=vec3(.8,.92,.3);
  vec3 c=mix(mango,chilli,smoothstep(.3,.72,n1));
  c=mix(c,guava,smoothstep(.52,.86,n2));
  c=mix(c,lime,smoothstep(.62,.95,1.-n2)*.85);
  float depth=clamp(r/max(edge,.01),0.,1.);
  c=mix(c,c*vec3(.93,.72,.72),smoothstep(.55,1.,depth)*smoothstep(-.3,.9,dot(dir,vec2(.6,-.8)))*.6);
  c+=.22*smoothstep(.55,0.,length(v-vec2(-.24,.3)*(size/.7)));
  c+=(hash(gl_FragCoord.xy)-.5)*.03;
  float alpha=smoothstep(edge,edge-.012,r);
  gl_FragColor=vec4(min(c,1.)*alpha,alpha);
}`;

// speed, wobble, size, swirl
const MOODS = {
  idle: [0.35, 0.16, 0.7, 0],
  listening: [0.8, 0.24, 0.78, 0],
  thinking: [1.5, 0.12, 0.56, 1],
  speaking: [1.0, 0.3, 0.72, 0.2],
};

class Blob {
  constructor(button) {
    this.now = [...MOODS.idle];
    this.mood = "idle";
    this.beat = 0;
    this.time = Math.random() * 50;
    this.still = matchMedia("(prefers-reduced-motion: reduce)").matches;
    this.canvas = document.createElement("canvas");
    this.canvas.width = this.canvas.height = Math.min(860, 430 * (devicePixelRatio || 1));
    const gl = (this.gl = this.canvas.getContext("webgl", { alpha: true, antialias: false }));
    if (!gl || !this.compile(gl)) {
      this.gl = null;
      button.classList.add("flat");
      return;
    }
    button.append(this.canvas);
  }

  compile(gl) {
    const program = gl.createProgram();
    for (const [type, source] of [[gl.VERTEX_SHADER, VERTEX], [gl.FRAGMENT_SHADER, FRAGMENT]]) {
      const shader = gl.createShader(type);
      gl.shaderSource(shader, source);
      gl.compileShader(shader);
      gl.attachShader(program, shader);
    }
    gl.linkProgram(program);
    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) return false;
    gl.useProgram(program);
    gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
    const p = gl.getAttribLocation(program, "p");
    gl.enableVertexAttribArray(p);
    gl.vertexAttribPointer(p, 2, gl.FLOAT, false, 0, 0);
    this.at = Object.fromEntries(["time", "wobble", "size", "swirl", "beat"].map((k) => [k, gl.getUniformLocation(program, k)]));
    return true;
  }

  set(mood) {
    this.mood = mood;
    if (this.still) this.now = [...MOODS[mood]];
    this.run();
  }

  // Called on every word, heard or spoken
  pulse(strength = 1) {
    this.beat = Math.max(this.beat, strength);
  }

  run() {
    if (!this.gl || this.frame) return;
    let last = performance.now();
    const step = (t) => {
      this.frame = 0;
      this.keepUp(t - last);
      const dt = Math.min(0.05, Math.max(0, t - last) / 1000);
      last = t;
      this.now = this.now.map((x, i) => x + (MOODS[this.mood][i] - x) * Math.min(1, dt * 5));
      this.time += dt * this.now[0];
      this.beat *= Math.exp(-dt * 6);
      this.draw();
      if (!this.still && this.canvas.isConnected) this.frame = requestAnimationFrame(step);
    };
    this.frame = requestAnimationFrame(step);
  }

  // On a computer without a real graphics card, draw fewer dots so that the voice never stutters.
  keepUp(ms) {
    if (ms > 1000) return; // the tab was in the background
    this.slow = ms > 34 ? (this.slow || 0) + 1 : Math.max(0, (this.slow || 0) - 1);
    if (this.slow < 8 || this.canvas.width <= 110) return;
    this.slow = 0;
    this.canvas.width = this.canvas.height = Math.round(this.canvas.width / 2);
    this.gl.viewport(0, 0, this.canvas.width, this.canvas.height);
  }

  draw() {
    const { gl, at } = this;
    const [, wobble, size, swirl] = this.now;
    gl.uniform1f(at.time, this.time);
    gl.uniform1f(at.wobble, wobble);
    gl.uniform1f(at.size, size);
    gl.uniform1f(at.swirl, swirl);
    gl.uniform1f(at.beat, this.still ? 0 : this.beat);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
  }
}
