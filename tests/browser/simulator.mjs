/** Two CTS400 units behind one Modbus TCP gateway, on loopback only. */
import net from "node:net";

export const PORT = 15020;

/** Registers of a healthy unit at speed 2 in winter. The values are invented. */
const HEALTHY = {
  input: {
    23: 0, 24: 470, 25: 450, 26: 0, 27: 65502, 28: 182, 29: 214, 30: 31, 31: 384, // -3.4 °C outside
    47: 640, 48: 0, 49: 0, 50: 0, 51: 0, 52: 0, 53: 0, 63: 2, 72: 1, 74: 0, 91: 0, 110: 67,
  },
  holding: { 45: 130, 48: 0, 50: 90, 69: 2, 70: 1 },
};

class Unit {
  writes = [];

  constructor() {
    this.set();
  }

  /** Make the unit healthy again, apart from the given registers, and forget the writes. */
  set({ input = {}, holding = {} } = {}) {
    this.input = { ...HEALTHY.input, ...input };
    this.holding = { ...HEALTHY.holding, ...holding };
    this.writes = [];
  }

  write(address, value) {
    this.writes.push([address, value]);
    if (address === 51) {
      // The reset clears itself and refills the timer.
      Object.assign(this.input, { 110: this.holding[50], 49: 0, 50: 0 });
      return;
    }
    this.holding[address] = value;
    this.input[63] = this.holding[70] ? this.holding[69] : 0;
  }
}

export const units = { 30: new Unit(), 31: new Unit() };

const reply = (unit, code, address, value, request) => {
  const bank = unit && { 3: unit.holding, 4: unit.input, 6: unit.holding }[code];
  if (!bank) return Buffer.from([code | 0x80, 2]);
  if (code === 6) {
    unit.write(address, value);
    return request;
  }
  const words = Array.from({ length: value }, (_, i) => bank[address + i]);
  if (words.includes(undefined)) return Buffer.from([code | 0x80, 2]);
  const body = Buffer.alloc(2 + 2 * value);
  body.set([code, 2 * value]);
  words.forEach((word, i) => body.writeUInt16BE(word, 2 + 2 * i));
  return body;
};

/** How long a unit takes to answer. A real one needs a moment, and a person can tap again. */
let delay = 0;
export const answerAfter = (milliseconds) => { delay = milliseconds; };

const sockets = new Set();
const server = net.createServer((socket) => {
  sockets.add(socket);
  let data = Buffer.alloc(0);
  socket.on("error", () => {}).on("close", () => sockets.delete(socket));
  socket.on("data", (chunk) => {
    data = Buffer.concat([data, chunk]);
    while (data.length >= 12) { // Every request of this integration has 12 bytes.
      const header = Buffer.from(data.subarray(0, 7));
      const request = Buffer.from(data.subarray(7, 12));
      data = data.subarray(12);
      setTimeout(() => {
        const body = reply(units[header[6]], request[0], request.readUInt16BE(1), request.readUInt16BE(3), request);
        header.writeUInt16BE(body.length + 1, 4);
        if (socket.writable) socket.write(Buffer.concat([header, body]));
      }, delay);
    }
  });
});

export const connect = () => new Promise((done) => server.listen(PORT, "127.0.0.1", done));

/** Cut the whole gateway, so that no unit answers. */
export const disconnect = () =>
  new Promise((done) => {
    server.close(done);
    sockets.forEach((socket) => socket.destroy());
  });
