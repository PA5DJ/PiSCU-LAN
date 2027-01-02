// The world around the own station, as PathFinder draws it: azimuthal equidistant, so every direction from the middle is a heading and the edge is the
// other side of the earth. No page and no Pi in here: points are [latitude, longitude] in degrees.
// worldmap.bin is made by PathFinder's build_worldmap.py from Natural Earth 1:50m (public domain).

const RMAP_RAD = Math.PI / 180;
const RMAP_COLOURS = {
  light: { sea: [222, 236, 248], land: [205, 221, 186], coast: "#708670", border: "#a0aa96", ink: "#1b2a30", grid: "#1b2a3030", needle: "#c62828", target: "#0b5f9e", dusk: [255, 170, 40], night: [8, 12, 38] },
  dark: { sea: [22, 31, 44], land: [52, 63, 58], coast: "#7a8a84", border: "#58625e", ink: "#e6edf0", grid: "#ffffff28", needle: "#ff6b5e", target: "#7cc0ff", dusk: [255, 170, 40], night: [0, 0, 10] },
  red: { sea: [20, 4, 4], land: [62, 14, 12], coast: "#a03a30", border: "#6a2620", ink: "#ff7a6a", grid: "#ff7a6a30", needle: "#ff5a48", target: "#ffb0a4", dusk: [150, 50, 30], night: [0, 0, 0] },
};

let rmapData = null; // a promise of {w, h, land, coast, borders}

function rmapLoad() {
  rmapData ??= fetch("/worldmap.bin").then((answer) => {
    if (!answer.ok) throw new Error("The map is not on the Pi.");
    return answer.arrayBuffer();
  }).then(rmapRead).catch((error) => {
    rmapData = null;
    throw error;
  });
  return rmapData;
}

function rmapRead(buffer) {
  const bytes = new Uint8Array(buffer), view = new DataView(buffer);
  if (String.fromCharCode(...bytes.subarray(0, 4)) !== "PFWM" || bytes[4] !== 1) throw new Error("The map is damaged.");
  const w = view.getUint16(5, true), h = view.getUint16(7, true), land = new Uint8Array(w * h);
  let at = 13;
  const varint = () => {
    for (let value = 0, shift = 0; ; shift += 7) {
      const b = bytes[at++];
      value |= (b & 127) << shift;
      if (b < 128) return value;
    }
  };
  const end = at + view.getUint32(9, true);
  for (let cell = 0, is = 0; at < end; is ^= 1) {
    const run = varint();
    if (is) land.fill(1, cell, cell + run);
    cell += run;
  }
  const lines = () => {
    const all = Array(view.getUint32(at, true));
    at += 4;
    for (let i = 0; i < all.length; i++) {
      const points = new Float32Array(2 * varint());
      for (let j = 0; j < points.length; j++, at += 2) points[j] = view.getInt16(at, true) / 100;
      all[i] = points;
    }
    return all;
  };
  return { w, h, land, coast: lines(), borders: lines() };
}

// Where a point is, in parts of the radius: right and down.
function rmapTo(home, [lat, lon]) {
  const a = home[0] * RMAP_RAD, b = lat * RMAP_RAD, d = (lon - home[1]) * RMAP_RAD;
  const c = Math.acos(Math.max(-1, Math.min(1, Math.sin(a) * Math.sin(b) + Math.cos(a) * Math.cos(b) * Math.cos(d))));
  const way = Math.atan2(Math.sin(d) * Math.cos(b), Math.cos(a) * Math.sin(b) - Math.sin(a) * Math.cos(b) * Math.cos(d));
  return [(c / Math.PI) * Math.sin(way), (-c / Math.PI) * Math.cos(way)];
}

// The other way round.
function rmapFrom(home, x, y) {
  const c = Math.min(1, Math.hypot(x, y)) * Math.PI, way = Math.atan2(x, -y), a = home[0] * RMAP_RAD;
  const s = Math.max(-1, Math.min(1, Math.sin(a) * Math.cos(c) + Math.cos(a) * Math.sin(c) * Math.cos(way)));
  const lon = home[1] + Math.atan2(Math.sin(way) * Math.sin(c) * Math.cos(a), Math.cos(c) - Math.sin(a) * s) / RMAP_RAD;
  return [Math.asin(s) / RMAP_RAD, ((lon + 540) % 360) - 180];
}

// The point under the sun, well within a degree.
function rmapSun(time) {
  const d = time / 864e5 - 10957.5, g = (357.529 + 0.98560028 * d) * RMAP_RAD; // days since 2000-01-01 12:00 UTC
  const l = (280.459 + 0.98564736 * d + 1.915 * Math.sin(g) + 0.02 * Math.sin(2 * g)) * RMAP_RAD, e = 23.439 * RMAP_RAD;
  const lon = Math.atan2(Math.cos(e) * Math.sin(l), Math.cos(l)) / RMAP_RAD - ((18.697374558 + 24.06570982441908 * d) % 24) * 15;
  return [Math.asin(Math.sin(e) * Math.sin(l)) / RMAP_RAD, ((((lon + 180) % 360) + 360) % 360) - 180];
}

// Every pixel of a disc of ``size``: its latitude and longitude; NaN outside. Kept, for the night each minute.
function rmapPlaces(size, home) {
  const lat = new Float32Array(size * size).fill(NaN), lon = new Float32Array(size * size), half = size / 2;
  for (let j = 0, i = 0; j < size; j++) {
    for (let k = 0; k < size; k++, i++) {
      const x = (k + 0.5 - half) / half, y = (j + 0.5 - half) / half;
      if (x * x + y * y <= 1) [lat[i], lon[i]] = rmapFrom(home, x, y);
    }
  }
  return { size, home, lat, lon };
}

function rmapCanvas(size) {
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = size;
  return canvas;
}

function rmapLand(data, places, colours) {
  const { size, home, lat, lon } = places, canvas = rmapCanvas(size), pen = canvas.getContext("2d"), image = pen.createImageData(size, size), half = size / 2;
  const cell = (x, y) => data.land[Math.max(0, Math.min(data.h - 1, y)) * data.w + ((x + data.w) % data.w)];
  for (let i = 0; i < lat.length; i++) {
    if (Number.isNaN(lat[i])) continue;
    // Between four cells, so coasts stay smooth.
    const fx = ((lon[i] + 180) * data.w) / 360 - 0.5, fy = ((90 - lat[i]) * data.h) / 180 - 0.5, x = Math.floor(fx), y = Math.floor(fy), ax = fx - x, ay = fy - y;
    const part = (cell(x, y) * (1 - ax) + cell(x + 1, y) * ax) * (1 - ay) + (cell(x, y + 1) * (1 - ax) + cell(x + 1, y + 1) * ax) * ay;
    const colour = part >= 0.5 ? colours.land : colours.sea;
    for (let n = 0; n < 3; n++) image.data[i * 4 + n] = colour[n];
    image.data[i * 4 + 3] = 255;
  }
  pen.putImageData(image, 0, 0);
  pen.beginPath();
  pen.arc(half, half, half, 0, 7);
  pen.clip();
  for (const [lines, colour, width] of [[data.borders, colours.border, 0.6], [data.coast, colours.coast, 1]]) {
    pen.strokeStyle = colour;
    pen.lineWidth = (width * size) / 600;
    pen.beginPath();
    for (const points of lines) {
      let was = null;
      for (let i = 0; i < points.length; i += 2) {
        const [x, y] = rmapTo(home, [points[i], points[i + 1]]);
        // A long jump is on the other side of the earth, where everything is stretched round the edge.
        if (was && Math.hypot(x - was[0], y - was[1]) < 0.3) pen.lineTo(half + x * half, half + y * half);
        else pen.moveTo(half + x * half, half + y * half);
        was = [x, y];
      }
    }
    pen.stroke();
  }
  return canvas;
}

// The night over it, with a band where the sun is 0 to 6 degrees down.
function rmapNight(places, time, colours) {
  const { size, lat, lon } = places, canvas = rmapCanvas(size), pen = canvas.getContext("2d"), image = pen.createImageData(size, size), sun = rmapSun(time);
  const s = Math.sin(sun[0] * RMAP_RAD), c = Math.cos(sun[0] * RMAP_RAD);
  for (let i = 0; i < lat.length; i++) {
    if (Number.isNaN(lat[i])) continue;
    const b = lat[i] * RMAP_RAD, high = s * Math.sin(b) + c * Math.cos(b) * Math.cos((lon[i] - sun[1]) * RMAP_RAD);
    if (high >= 0) continue;
    const night = Math.min(-high / 0.2079, 1), dusk = Math.max(1 - Math.abs(high + 0.0523) / 0.0523, 0);
    for (let n = 0; n < 3; n++) image.data[i * 4 + n] = colours.night[n] + (colours.dusk[n] - colours.night[n]) * dusk;
    image.data[i * 4 + 3] = Math.max(night * 150, dusk * 110);
  }
  pen.putImageData(image, 0, 0);
  return canvas;
}
