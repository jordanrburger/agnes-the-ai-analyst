export const GEL_VERTEX = `#version 300 es
in vec2 p; out vec2 uv; void main(){ uv = p; gl_Position = vec4(p,0.,1.); }`

export const GEL_FRAGMENT = `#version 300 es
precision highp float;
in vec2 uv; out vec4 o;
uniform vec3 col, col2;
uniform float dark;
uniform float shape, yaw, pitch, roll, lift, squash, px;
uniform float eyeOpen, eyeHappy, eyeWorry, eyeWide, eyeSleep, glow, desat, alpha;
uniform vec2 gaze;
uniform float mouthAmt, mouthCurve, mouthOpen;
uniform float sweep, sweepPhase;
mat3 R;
float sdRoundBox(vec3 p, vec3 b, float r){ vec3 q = abs(p) - b + r; return length(max(q,0.)) + min(max(q.x,max(q.y,q.z)),0.) - r; }
float smin(float a, float b, float k){ float h = clamp(.5 + .5*(b - a)/k, 0., 1.); return mix(b, a, h) - k*h*(1. - h); }
float body(vec3 p){
  int s = int(shape + .5);
  float d;
  if (s == 0) { d = sdRoundBox(p, vec3(.76, .66, .52), .52); d -= .07 * cos(p.x*1.7) * cos(p.y*1.9) * smoothstep(-.6, .5, p.z); }
  else if (s == 1) { d = sdRoundBox(p, vec3(.86, .56, .5), .5); d -= .08 * cos(p.x*1.4) * cos(p.y*2.2); }
  else if (s == 2) { vec3 q = p; q.x = max(abs(q.x) - .28, 0.); d = length(q * vec3(1., 1.08, 1.25)) - .58; }
  else if (s == 3) { d = smin(length((p - vec3(0., -.14, 0.)) * vec3(1., 1.05, 1.2)) - .66, length((p - vec3(0., .36, 0.)) * vec3(1., 1., 1.2)) - .44, .32); }
  else if (s == 4) { float a = length((p - vec3(-.36, -.1, 0.)) * vec3(1., 1., 1.25)) - .46; float b = length((p - vec3(.36, -.1, 0.)) * vec3(1., 1., 1.25)) - .46; float c = length((p - vec3(0., .2, 0.)) * vec3(1., 1., 1.25)) - .52; d = smin(smin(a, b, .3), c, .3); }
  else { float top = length((p - vec3(0., .1, 0.)) * vec3(1., 1., 1.25)) - .66; float base = sdRoundBox(p - vec3(0., -.3, 0.), vec3(.66, .32, .5), .3); d = smin(top, base, .25); }
  return d * .85;
}
float bodyMap(vec3 p){ p.y -= lift; p.y /= squash; p.xz *= sqrt(squash); return body(R * p) * min(squash, 1.); }
float map(vec3 p){ return bodyMap(p); }
vec3 nrm(vec3 p){ vec2 e = vec2(.002, 0.); return normalize(vec3(map(p+e.xyy)-map(p-e.xyy), map(p+e.yxy)-map(p-e.yxy), map(p+e.yyx)-map(p-e.yyx))); }
float ao(vec3 p, vec3 n){ float s = 0., w = 1.; for (int i = 1; i <= 5; i++){ float h = .06*float(i); s += w*(h - map(p + n*h)); w *= .6; } return clamp(1. - 2.2*s, 0., 1.); }
float thick(vec3 p, vec3 dir){ float t = .02; for (int i = 0; i < 20; i++){ float d = map(p + dir*t); if (d > 0.) break; t += max(-d, .03); } return t; }
float fill(float d, float aa){ return smoothstep(aa, -aa, d); }
float eye(vec2 f, float side, out float glint){
  vec2 c = vec2(side * .235 + gaze.x * .07, .1 + gaze.y * .055);
  float w = 1. + .2 * eyeWide;
  vec2 rr = vec2(.122, .17) * w;
  float aa = 1.4 * px;
  float open = max(eyeOpen, .0);
  vec2 rr2 = vec2(rr.x, rr.y * max(open, .06));
  float ell = (length((f - c) / rr2) - 1.) * min(rr2.x, rr2.y);
  float m = fill(ell, aa);
  float lid = c.y + rr.y * (1. - eyeWorry * .22) + eyeWorry * (f.x - c.x) * (-side) * .7;
  m *= fill(f.y - lid, aa);
  vec2 h = f - c - vec2(0., -.055);
  float arc = abs(length(h) - .095) - .028;
  arc = max(arc, -(h.y) );
  float happy = fill(arc, aa);
  vec2 sl = f - c - vec2(0., .07);
  float sleepArc = max(abs(length(sl) - .11) - .022, sl.y + .02);
  float sleep = fill(sleepArc, aa);
  float shut = smoothstep(.18, .05, open);
  m = mix(m, max(m, fill(abs(f.y - c.y) - .022, aa) * fill(abs(f.x - c.x) - rr.x, aa)), shut * (1. - eyeSleep));
  m = mix(m, sleep, eyeSleep);
  m = mix(m, happy, eyeHappy);
  glint = fill(length(f - c - vec2(.04, .065) * w) - .034 * w, aa) * (1. - eyeHappy) * (1. - eyeSleep) * smoothstep(.5, .9, open);
  return m;
}
float mouth(vec2 f){
  float aa = 1.4 * px;
  vec2 c = vec2(gaze.x * .07, -.13 + gaze.y * .05);
  vec2 m = f - c;
  float curve = m.y + mouthCurve * .06 * (1. - (m.x * m.x) / (.09 * .09));
  float line = max(abs(curve) - .02, abs(m.x) - .09);
  float hole = length(m / vec2(.065, .05 + .03 * mouthOpen)) - 1.;
  float d = mix(line, hole * .05, smoothstep(.05, .3, mouthOpen));
  return fill(d, aa) * mouthAmt;
}
vec3 grad(vec2 q){
  float k = clamp(dot(q, normalize(vec2(.7, -.7))) * .62 + .5, 0., 1.);
  return mix(col, col2, k);
}
vec4 shade(vec2 uv){
  vec3 ro = vec3(0., 0., 4.2);
  vec3 rd = normalize(vec3(uv * .272, -1.));
  float t = 0., d; bool hit = false;
  for (int i = 0; i < 90; i++){ d = map(ro + rd*t); if (d < .0008){ hit = true; break; } t += d; if (t > 8.) break; }
  float spread = 1. + lift * 1.2;
  vec2 g = vec2(uv.x * 1.25 / spread, (uv.y * 1.142 + .72) * 5.6 / spread);
  float shadow = mix(.28, .45, dark) * smoothstep(.03, .006, px) * exp(-dot(g, g) * 3.2) / (spread * spread) * alpha;
  if (!hit) return vec4(0., 0., 0., shadow);
  vec3 p = ro + rd*t; vec3 n = nrm(p); vec3 v = -rd; vec3 q = R * p;
  float nv = clamp(dot(n, v), 0., 1.);
  float bevel = clamp(1. - nv * nv / .36, 0., 1.);
  vec2 n2 = normalize(n.xy + 1e-5);
  vec2 bend = n2 * pow(bevel, 2.2);
  vec3 c = grad(q.xy - bend * .9);
  float luma = dot(c, vec3(.2126, .7152, .0722));
  c = clamp(mix(vec3(luma), c, 1.25) * 1.04, 0., 1.);
  c = mix(c, vec3(.73), .2);
  c = mix(c, vec3(dot(c, vec3(.2126, .7152, .0722))), desat);
  c += pow(c, vec3(.8)) * glow * .25;
  vec2 L = normalize(vec2(-.55, .83));
  float facing = dot(n2, L);
  float edge = smoothstep(.0, .025, nv);
  float sh = (max(-facing, 0.) * .8 + .2) * bevel * bevel * edge * mix(.32, .45, dark);
  float line = pow(bevel, 7.) * edge;
  float li = clamp((max(facing, 0.) * 1.25 + max(-facing, 0.) * .3) * line * 1.4 + max(facing, 0.) * bevel * bevel * .14, 0., 1.);
  c = c * (1. - sh);
  c = c * (1. - li) + vec3(li);
  float band = (uv.x * .8 + uv.y * .45) - mix(-1.6, 1.6, sweepPhase);
  c += vec3(1.) * exp(-band * band / .05) * .3 * sweep;
  if (q.z > 0.) {
    float g1, g2;
    float e = max(eye(q.xy, -1., g1), eye(q.xy, 1., g2));
    float mo = mouth(q.xy);
    c = mix(c, mix(vec3(1.), vec3(.06, .07, .1), dark), max(e, mo) * .96);
  }
  return vec4(c, 1.) * alpha;
}
void main(){
  float cr = cos(roll), sr = sin(roll);
  R = mat3(1.,0.,0., 0.,cos(pitch),sin(pitch), 0.,-sin(pitch),cos(pitch)) * mat3(cos(yaw),0.,-sin(yaw), 0.,1.,0., sin(yaw),0.,cos(yaw)) * mat3(cr, sr, 0., -sr, cr, 0., 0., 0., 1.);
  vec2 dx = vec2(px * .25, 0.), dy = vec2(0., px * .25);
  vec4 a = shade(uv + dx + dy), b = shade(uv - dx + dy), c2 = shade(uv + dx - dy), d2 = shade(uv - dx - dy);
  o = (a + b + c2 + d2) * .25;
}`
