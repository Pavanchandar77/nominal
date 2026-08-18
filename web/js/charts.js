/* Minimal hand-rolled canvas charts. No libraries, no network. */
"use strict";

const CH = {
  css: v => getComputedStyle(document.documentElement).getPropertyValue(v).trim(),

  /* Series colours drawn from the theme so charts stay legible in both. */
  palette() {
    return [CH.css("--accent"), CH.css("--pass"), CH.css("--warn"),
            CH.css("--unknown"), CH.css("--fail")];
  },

  font(size) { return `${size}px -apple-system, "Segoe UI", Roboto, sans-serif`; },

  setup(canvas) {
    const dpr = window.devicePixelRatio || 1;
    const w = canvas.clientWidth || 600, h = canvas.clientHeight || 200;
    canvas.width = w * dpr; canvas.height = h * dpr;
    const g = canvas.getContext("2d");
    g.scale(dpr, dpr);
    return { g, w, h };
  },

  fmt(x) {
    if (x === 0) return "0";
    const a = Math.abs(x);
    const units = [[1e12,"T"],[1e9,"G"],[1e6,"M"],[1e3,"k"],[1,""],
                   [1e-3,"m"],[1e-6,"u"],[1e-9,"n"],[1e-12,"p"],[1e-15,"f"]];
    for (const [f,s] of units) if (a >= f*0.9999) {
      let t = (x/f).toPrecision(3);
      if (t.includes(".")) t = t.replace(/0+$/,"").replace(/\.$/,"");
      return t + s;
    }
    return x.toExponential(1);
  },

  frame(g, w, h, pad) {
    g.strokeStyle = CH.css("--border"); g.lineWidth = 1;
    g.strokeRect(pad.l, pad.t, w - pad.l - pad.r, h - pad.t - pad.b);
  },

  /* Histogram with optional vertical markers: [{x,color,label,dash}] */
  histogram(canvas, hist, markers, unitLabel) {
    const { g, w, h } = CH.setup(canvas);
    const pad = { l: 52, r: 14, t: 12, b: 30 };
    const iw = w - pad.l - pad.r, ih = h - pad.t - pad.b;
    const counts = hist.counts, n = counts.length;
    let lo = hist.lo, hi = hist.hi;
    if (hi === lo) { lo -= 1; hi += 1; }
    for (const m of (markers||[])) {
      if (m.x < lo) lo = m.x - 0.05*(hi-lo);
      if (m.x > hi) hi = m.x + 0.05*(hi-lo);
    }
    const span = hi - lo || 1;
    const binW = (hist.hi - hist.lo) / n || span/n;
    const peak = Math.max(...counts, 1);
    const X = x => pad.l + (x - lo) / span * iw;

    g.fillStyle = CH.css("--surface"); g.fillRect(0,0,w,h);
    // bars
    g.fillStyle = CH.css("--accent");
    counts.forEach((c,i) => {
      const x0 = X(hist.lo + i*binW), x1 = X(hist.lo + (i+1)*binW);
      const bh = c/peak * ih;
      g.globalAlpha = .78;
      g.fillRect(x0+.5, pad.t + ih - bh, Math.max(1, x1-x0-1), bh);
    });
    g.globalAlpha = 1;
    // markers
    for (const m of (markers||[])) {
      g.strokeStyle = m.color; g.lineWidth = 1.4;
      g.setLineDash(m.dash ? [4,3] : []);
      const x = X(m.x);
      g.beginPath(); g.moveTo(x, pad.t); g.lineTo(x, pad.t+ih); g.stroke();
      g.setLineDash([]);
      g.fillStyle = m.color; g.font = CH.font(10);
      const tw = g.measureText(m.label).width;
      const tx = Math.min(Math.max(x - tw/2, pad.l), w - pad.r - tw);
      g.fillText(m.label, tx, pad.t + 8 + (m.row||0)*10);
    }
    // axis
    g.fillStyle = CH.css("--text-3"); g.font = CH.font(10.5);
    for (let i=0;i<=4;i++) {
      const x = lo + span*i/4;
      const label = CH.fmt(x);
      g.fillText(label, X(x)-g.measureText(label).width/2, h-8);
    }
    if (unitLabel) {
      g.fillStyle = CH.css("--text-2");
      g.fillText(unitLabel, pad.l, h-8-14+3);
    }
    CH.frame(g, w, h, pad);
  },

  /* Line chart with optional sigma band. series: [{xs,ys,sigma,color,name}] */
  lines(canvas, series, xLabel, hlines) {
    const { g, w, h } = CH.setup(canvas);
    const pad = { l: 62, r: 16, t: 14, b: 32 };
    const iw = w - pad.l - pad.r, ih = h - pad.t - pad.b;
    let xmin=Infinity,xmax=-Infinity,ymin=Infinity,ymax=-Infinity;
    for (const s of series) {
      for (let i=0;i<s.xs.length;i++) {
        const sg = (s.sigma && s.sigma[i]) || 0;
        xmin=Math.min(xmin,s.xs[i]); xmax=Math.max(xmax,s.xs[i]);
        ymin=Math.min(ymin,s.ys[i]-3*sg); ymax=Math.max(ymax,s.ys[i]+3*sg);
      }
    }
    for (const hl of (hlines||[])) { ymin=Math.min(ymin,hl.y); ymax=Math.max(ymax,hl.y); }
    if (!isFinite(xmin)) return;
    const yspan = (ymax-ymin)||1, xspan=(xmax-xmin)||1;
    ymin -= yspan*.07; ymax += yspan*.07;
    const X = x => pad.l + (x-xmin)/xspan*iw;
    const Y = y => pad.t + (1-(y-ymin)/(ymax-ymin))*ih;

    g.fillStyle = CH.css("--surface"); g.fillRect(0,0,w,h);
    // grid
    g.strokeStyle = CH.css("--grid"); g.lineWidth = 1;
    g.fillStyle = CH.css("--text-3"); g.font = CH.font(10.5);
    for (let i=0;i<=4;i++) {
      const y = ymin + (ymax-ymin)*i/4;
      g.beginPath(); g.moveTo(pad.l, Y(y)); g.lineTo(w-pad.r, Y(y)); g.stroke();
      g.fillText(CH.fmt(y), 6, Y(y)+3);
      const x = xmin + xspan*i/4;
      const lb = CH.fmt(x);
      g.fillText(lb, X(x)-g.measureText(lb).width/2, h-9);
    }
    // sigma bands
    for (const s of series) {
      if (!s.sigma) continue;
      g.fillStyle = s.color + "22";
      g.beginPath();
      s.xs.forEach((x,i)=>{ const f=i? "lineTo":"moveTo"; g[f](X(x), Y(s.ys[i]+3*s.sigma[i])); });
      for (let i=s.xs.length-1;i>=0;i--) g.lineTo(X(s.xs[i]), Y(s.ys[i]-3*s.sigma[i]));
      g.closePath(); g.fill();
    }
    // hlines (limits)
    for (const hl of (hlines||[])) {
      g.strokeStyle = hl.color; g.setLineDash([5,4]); g.lineWidth=1.2;
      g.beginPath(); g.moveTo(pad.l,Y(hl.y)); g.lineTo(w-pad.r,Y(hl.y)); g.stroke();
      g.setLineDash([]);
      g.fillStyle = hl.color;
      g.fillText(hl.label, w-pad.r-g.measureText(hl.label).width-4, Y(hl.y)-4);
    }
    // lines
    for (const s of series) {
      g.strokeStyle = s.color; g.lineWidth = 2;
      g.beginPath();
      s.xs.forEach((x,i)=>{ const f=i? "lineTo":"moveTo"; g[f](X(x), Y(s.ys[i])); });
      g.stroke();
    }
    // legend
    let lx = pad.l + 8;
    for (const s of series) {
      g.fillStyle = s.color;
      g.fillRect(lx, pad.t+4, 10, 3);
      g.fillStyle = CH.css("--text-2");
      g.fillText(s.name, lx+14, pad.t+9);
      lx += 24 + g.measureText(s.name).width + 14;
    }
    if (xLabel) {
      g.fillStyle = CH.css("--text-2");
      g.fillText(xLabel, w - pad.r - g.measureText(xLabel).width - 4, pad.t + ih - 6);
    }
    CH.frame(g, w, h, pad);
  },

  /* residual scatter over measurement index */
  residuals(canvas, pts) {
    const { g, w, h } = CH.setup(canvas);
    const pad = { l: 52, r: 12, t: 12, b: 24 };
    const iw = w-pad.l-pad.r, ih = h-pad.t-pad.b;
    if (!pts.length) return;
    let m = Math.max(...pts.map(p=>Math.abs(p.r)), 0.01) * 1.25;
    const X = i => pad.l + (pts.length===1? .5 : i/(pts.length-1)) * iw;
    const Y = r => pad.t + (1-(r+m)/(2*m))*ih;
    g.fillStyle = CH.css("--surface"); g.fillRect(0,0,w,h);
    g.strokeStyle = CH.css("--border-2"); g.beginPath();
    g.moveTo(pad.l, Y(0)); g.lineTo(w-pad.r, Y(0)); g.stroke();
    g.fillStyle = CH.css("--text-3"); g.font = CH.font(10.5);
    [[m,"+"+(m*100).toFixed(1)+"%"],[0,"0"],[-m,"-"+(m*100).toFixed(1)+"%"]]
      .forEach(([v,l])=>g.fillText(l, 6, Y(v)+3));
    pts.forEach((p,i)=>{
      g.fillStyle = p.within===0 ? CH.css("--fail") : CH.css("--unknown");
      g.beginPath(); g.arc(X(i), Y(p.r), 3.6, 0, 7); g.fill();
    });
    CH.frame(g,w,h,pad);
  }
};
