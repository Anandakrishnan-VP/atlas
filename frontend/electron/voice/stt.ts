/**
 * ATLAS — Speech-to-Text (STT) Module
 * Phase: 7
 * Role: Provides local streaming speech-to-text with partial transcript emissions and silence/push-to-talk detection.
 * Depends on: faster_whisper, node:events, node:child_process
 */

import { ChildProcess, spawn } from "child_process";
import { EventEmitter } from "events";
import * as fs from "fs";
import * as path from "path";
import { fileURLToPath } from "url";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

export interface STTEventMap {
  partial: (text: string, latencyMs: number) => void;
  final: (text: string, durationMs: number) => void;
  state: (state: "listening" | "processing" | "idle") => void;
  error: (err: Error) => void;
}

export interface STTConfig {
  silenceThresholdMs?: number;
  rollingChunkIntervalMs?: number;
  pythonPath?: string;
}

export class SpeechToTextEngine extends EventEmitter {
  private workerProcess: ChildProcess | null = null;
  private isListening = false;
  private currentMode: "push_to_talk" | "silence_detection" = "push_to_talk";
  private silenceTimer: NodeJS.Timeout | null = null;
  private silenceThresholdMs = 900;
  private reqCounter = 0;
  private pendingRequests = new Map<number, (res: any) => void>();

  constructor(private config: STTConfig = {}) {
    super();
    if (config.silenceThresholdMs) {
      this.silenceThresholdMs = config.silenceThresholdMs;
    }
  }

  public async initialize(): Promise<void> {
    if (this.workerProcess) return;

    const workerScript = path.join(__dirname, "stt_worker.py");
    const pythonCmd = this.config.pythonPath || (process.platform === "win32" ? "python" : "python3");

    this.workerProcess = spawn(pythonCmd, ["-u", workerScript], {
      stdio: ["pipe", "pipe", "pipe"],
      env: process.env,
    });

    this.workerProcess.stderr?.on("data", (data) => {
      // Worker stderr logs
      const msg = data.toString();
      if (!msg.includes("UserWarning") && !msg.includes("warning")) {
        console.error(msg.trim());
      }
    });

    let stdoutBuffer = "";
    this.workerProcess.stdout?.on("data", (data) => {
      stdoutBuffer += data.toString();
      const lines = stdoutBuffer.split("\n");
      stdoutBuffer = lines.pop() || "";

      for (const line of lines) {
        if (!line.trim()) continue;
        try {
          const resp = JSON.parse(line.trim());
          const resolver = this.pendingRequests.get(resp.id);
          if (resolver) {
            this.pendingRequests.delete(resp.id);
            resolver(resp.result);
          }
        } catch (e) {
          // Ignore non-json lines
        }
      }
    });

    // Ping worker to ensure readiness
    await this.sendRequest({ action: "ping" });
  }

  private sendRequest(payload: Record<string, any>): Promise<any> {
    return new Promise((resolve, reject) => {
      if (!this.workerProcess || !this.workerProcess.stdin) {
        return reject(new Error("STT worker not initialized"));
      }

      const id = ++this.reqCounter;
      this.pendingRequests.set(id, resolve);
      const reqStr = JSON.stringify({ id, ...payload }) + "\n";
      this.workerProcess.stdin.write(reqStr);
    });
  }

  /**
   * Starts speech capture in either push_to_talk or silence_detection mode
   */
  public startListening(mode: "push_to_talk" | "silence_detection" = "push_to_talk"): void {
    this.isListening = true;
    this.currentMode = mode;
    this.emit("state", "listening");
  }

  /**
   * Ingests a short audio chunk (e.g. 500ms rolling chunk) and triggers partial transcription
   */
  public async processRollingChunk(audioFilePath: string): Promise<string> {
    if (!this.isListening) return "";

    try {
      const res = await this.sendRequest({
        action: "transcribe_chunk",
        file_path: audioFilePath,
      });

      if (res.status === "success" && res.transcript) {
        this.emit("partial", res.transcript, res.duration_ms);
        return res.transcript;
      }
    } catch (err: any) {
      this.emit("error", err);
    }
    return "";
  }

  /**
   * Called on silence detection or push-to-talk release to finalize transcription
   */
  public async finalizeListening(audioFilePath: string): Promise<string> {
    this.isListening = false;
    this.emit("state", "processing");

    try {
      const res = await this.sendRequest({
        action: "transcribe_final",
        file_path: audioFilePath,
      });

      this.emit("state", "idle");
      if (res.status === "success") {
        this.emit("final", res.transcript, res.duration_ms);
        return res.transcript;
      } else {
        throw new Error(res.message || "Final transcription failed");
      }
    } catch (err: any) {
      this.emit("state", "idle");
      this.emit("error", err);
      throw err;
    }
  }

  public shutdown(): void {
    if (this.workerProcess) {
      this.workerProcess.kill();
      this.workerProcess = null;
    }
  }
}
