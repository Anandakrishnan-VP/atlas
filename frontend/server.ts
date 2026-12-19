/**
 * ATLAS — Unified Local Web Server & Backend Supervisor
 * Role: Launches the persistent Python orchestrator service (`backend_service.py`),
 *       handles local voice STT/TTS synthesis, and serves the clean light JARVIS UI.
 * Depends on: node:http, node:fs, node:child_process
 */

import http from "http";
import fs from "fs";
import path from "path";
import { ChildProcess, spawn } from "child_process";
import { fileURLToPath } from "url";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

const ROOT_DIR = path.resolve(__dirname, "..");
const PUBLIC_DIR = path.join(__dirname, "public");
const DATA_DIR = path.join(ROOT_DIR, "data");
const AUDIO_DIR = path.join(DATA_DIR, "audio_cache");
const PORT = Number(process.env.PORT || 3000);
const BACKEND_PORT = Number(process.env.ATLAS_BACKEND_PORT || 8765);
const BACKEND_BASE = `http://127.0.0.1:${BACKEND_PORT}`;

for (const dir of [DATA_DIR, AUDIO_DIR]) {
  if (!fs.existsSync(dir)) {
    fs.mkdirSync(dir, { recursive: true });
  }
}

function resolvePythonBin(): string {
  const venvWin = path.join(ROOT_DIR, ".venv", "Scripts", "python.exe");
  const venvPosix = path.join(ROOT_DIR, ".venv", "bin", "python");
  if (fs.existsSync(venvWin)) return venvWin;
  if (fs.existsSync(venvPosix)) return venvPosix;
  return process.platform === "win32" ? "python" : "python3";
}

const PYTHON_BIN = resolvePythonBin();
let backendProc: ChildProcess | null = null;

function startPythonBackend(): void {
  const servicePath = path.join(ROOT_DIR, "orchestrator", "backend_service.py");
  backendProc = spawn(PYTHON_BIN, ["-u", servicePath], {
    cwd: ROOT_DIR,
    env: { ...process.env, ATLAS_BACKEND_PORT: String(BACKEND_PORT) },
    stdio: ["ignore", "pipe", "pipe"],
  });

  backendProc.stdout?.on("data", (d) => {
    process.stdout.write(`[backend] ${d.toString()}`);
  });
  backendProc.stderr?.on("data", (d) => {
    const line = d.toString();
    if (!line.includes("HTTP/1.1")) {
      process.stderr.write(`[backend] ${line}`);
    }
  });
  backendProc.on("close", (code) => {
    console.error(`[ATLAS]: Python backend exited (code ${code}). Restarting in 2s...`);
    setTimeout(startPythonBackend, 2000);
  });
}

async function waitForBackend(timeoutMs = 15000): Promise<boolean> {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    try {
      const r = await fetch(`${BACKEND_BASE}/health`);
      if (r.ok) return true;
    } catch {
      // retry
    }
    await new Promise((r) => setTimeout(r, 300));
  }
  return false;
}

const MIME_TYPES: Record<string, string> = {
  ".html": "text/html; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".js": "application/javascript; charset=utf-8",
  ".json": "application/json",
  ".wav": "audio/wav",
  ".mp3": "audio/mpeg",
  ".ico": "image/x-icon",
  ".png": "image/png",
  ".svg": "image/svg+xml",
};

// Local Offline Piper TTS Synthesis
function synthesizeLocalPiper(text: string): Promise<string> {
  return new Promise((resolve, reject) => {
    const modelPath = path.join(DATA_DIR, "models", "piper", "en_US-lessac-low.onnx");
    if (!fs.existsSync(modelPath)) {
      return reject(new Error("Local Piper voice model not found. Run `npm run setup` to download it."));
    }
    const filename = `speech_${Date.now()}.wav`;
    const audioPath = path.join(AUDIO_DIR, filename);
    const script = `
from piper.voice import PiperVoice
import wave
v = PiperVoice.load(${JSON.stringify(modelPath)})
chunks = list(v.synthesize(${JSON.stringify(text)}))
if chunks:
    c = chunks[0]
    total_bytes = b"".join(chunk.audio_int16_bytes for chunk in chunks)
    with wave.open(${JSON.stringify(audioPath)}, 'wb') as f:
        f.setnchannels(c.sample_channels)
        f.setsampwidth(c.sample_width)
        f.setframerate(c.sample_rate)
        f.writeframes(total_bytes)
print("OK")
`;
    const proc = spawn(PYTHON_BIN, ["-c", script], { cwd: ROOT_DIR, env: process.env });
    let stderr = "";
    proc.stderr.on("data", (d) => (stderr += d.toString()));
    proc.on("close", (code) => {
      if (code === 0) resolve(`/audio/${filename}`);
      else reject(new Error(stderr || "Piper TTS synthesis failed"));
    });
  });
}

// Local Offline Faster-Whisper STT Transcription
function transcribeAudioFile(filePath: string): Promise<string> {
  return new Promise((resolve, reject) => {
    const script = `
from faster_whisper import WhisperModel
try:
    model = WhisperModel("tiny.en", device="cpu", compute_type="int8", local_files_only=True)
except Exception:
    model = WhisperModel("tiny.en", device="cpu", compute_type="int8")
segments, _ = model.transcribe(${JSON.stringify(filePath)}, beam_size=1)
text = " ".join(s.text.strip() for s in segments).strip()
print(text)
`;
    const proc = spawn(PYTHON_BIN, ["-c", script], { cwd: ROOT_DIR, env: process.env });
    let stdout = "";
    let stderr = "";
    proc.stdout.on("data", (d) => (stdout += d.toString()));
    proc.stderr.on("data", (d) => (stderr += d.toString()));
    proc.on("close", (code) => {
      if (code === 0) resolve(stdout.trim());
      else reject(new Error(stderr || "STT failed"));
    });
  });
}

async function readJsonBody(req: http.IncomingMessage): Promise<any> {
  const chunks: Buffer[] = [];
  for await (const c of req) chunks.push(Buffer.isBuffer(c) ? c : Buffer.from(c));
  const text = Buffer.concat(chunks).toString("utf-8");
  return text.trim() ? JSON.parse(text) : {};
}

async function proxyToBackend(
  req: http.IncomingMessage,
  res: http.ServerResponse,
  backendPath: string
): Promise<void> {
  try {
    const method = req.method || "GET";
    const init: RequestInit = { method };
    if (method !== "GET" && method !== "HEAD") {
      const body = await readJsonBody(req);
      init.headers = { "Content-Type": "application/json" };
      init.body = JSON.stringify(body);
    }
    const start = Date.now();
    const upstream = await fetch(`${BACKEND_BASE}${backendPath}`, init);
    const dataText = await upstream.text();
    let payload: any = dataText;
    try {
      const parsed = JSON.parse(dataText);
      if (backendPath === "/chat" && typeof parsed === "object" && parsed !== null) {
        parsed.duration_ms = Date.now() - start;
      }
      payload = JSON.stringify(parsed);
    } catch {
      // pass text cleanly
    }
    res.writeHead(upstream.status, { "Content-Type": "application/json" });
    res.end(payload);
  } catch (err: any) {
    res.writeHead(502, { "Content-Type": "application/json" });
    res.end(JSON.stringify({ error: `Backend unavailable: ${err?.message || err}` }));
  }
}

const server = http.createServer(async (req, res) => {
  const url = new URL(req.url || "/", `http://localhost:${PORT}`);
  const pathname = url.pathname;

  // 1. Voice TTS (Piper Offline or ElevenLabs if user saved key)
  if (req.method === "POST" && pathname === "/api/tts") {
    try {
      const payload = await readJsonBody(req);
      const text = String(payload.text || "ATLAS is online.").slice(0, 600);
      const audioUrl = await synthesizeLocalPiper(text);
      res.writeHead(200, { "Content-Type": "application/json" });
      res.end(JSON.stringify({ audio_url: audioUrl, engine: "piper-local" }));
    } catch (err: any) {
      res.writeHead(500, { "Content-Type": "application/json" });
      res.end(JSON.stringify({ error: err?.message || "TTS failed" }));
    }
    return;
  }

  // 2. Voice STT Upload (Offline Faster-Whisper fallback for non-WebSpeech browsers)
  if (req.method === "POST" && pathname === "/api/stt") {
    try {
      const chunks: Buffer[] = [];
      for await (const c of req) chunks.push(Buffer.isBuffer(c) ? c : Buffer.from(c));
      const tmpAudio = path.join(AUDIO_DIR, `mic_${Date.now()}.webm`);
      fs.writeFileSync(tmpAudio, Buffer.concat(chunks));
      const transcript = await transcribeAudioFile(tmpAudio);
      try {
        fs.unlinkSync(tmpAudio);
      } catch {}
      res.writeHead(200, { "Content-Type": "application/json" });
      res.end(JSON.stringify({ text: transcript }));
    } catch (err: any) {
      res.writeHead(500, { "Content-Type": "application/json" });
      res.end(JSON.stringify({ error: err?.message || "STT failed" }));
    }
    return;
  }

  // 3. Proxy all /api/* routes cleanly to the persistent Python backend
  if (pathname.startsWith("/api/")) {
    const backendPath = pathname.replace(/^\/api/, "") + url.search;
    await proxyToBackend(req, res, backendPath);
    return;
  }

  // 4. Generated audio serving
  if (req.method === "GET" && pathname.startsWith("/audio/")) {
    const filename = path.basename(pathname);
    const filePath = path.join(AUDIO_DIR, filename);
    if (fs.existsSync(filePath)) {
      res.writeHead(200, { "Content-Type": "audio/wav" });
      fs.createReadStream(filePath).pipe(res);
      return;
    }
  }

  // 5. Static frontend files
  const safeRel = pathname === "/" ? "index.html" : pathname.replace(/^\/+/, "");
  const filePath = path.join(PUBLIC_DIR, safeRel);
  const ext = path.extname(filePath);
  const contentType = MIME_TYPES[ext] || "text/plain";

  if (fs.existsSync(filePath) && fs.statSync(filePath).isFile()) {
    res.writeHead(200, { "Content-Type": contentType });
    fs.createReadStream(filePath).pipe(res);
  } else {
    res.writeHead(404, { "Content-Type": "text/plain" });
    res.end("404 Not Found");
  }
});

async function boot() {
  startPythonBackend();
  const ready = await waitForBackend();
  if (!ready) {
    console.warn("[ATLAS]: Python backend is still warming up; UI will connect once ready.");
  }
  server.listen(PORT, () => {
    console.log(`\n======================================================`);
    console.log(`  ATLAS — Personal AI Assistant Ready`);
    console.log(`  Open: http://localhost:${PORT}`);
    console.log(`======================================================\n`);
  });
}

process.on("SIGINT", () => {
  backendProc?.kill();
  process.exit(0);
});
process.on("SIGTERM", () => {
  backendProc?.kill();
  process.exit(0);
});

boot();
