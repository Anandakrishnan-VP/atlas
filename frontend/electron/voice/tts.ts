/**
 * ATLAS — Text-to-Speech (TTS) Module
 * Phase: 7
 * Role: Incremental sentence-by-sentence local TTS synthesis using Piper to minimize time-to-first-audio.
 * Depends on: piper-tts, node:events, node:child_process
 */

import { ChildProcess, spawn } from "child_process";
import { EventEmitter } from "events";
import * as path from "path";
import { fileURLToPath } from "url";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

export interface SentenceAudioResult {
  sentenceIndex: number;
  text: string;
  audioPath: string;
  latencyMs: number;
  durationSec: number;
}

export interface TTSMetrics {
  timeToFirstAudioMs: number;
  totalSynthesisTimeMs: number;
  sentencesCount: number;
  totalAudioDurationSec: number;
}

export class TextToSpeechEngine extends EventEmitter {
  private workerProcess: ChildProcess | null = null;
  private reqCounter = 0;
  private pendingRequests = new Map<number, (res: any) => void>();

  constructor(private pythonPath?: string) {
    super();
  }

  public async initialize(): Promise<void> {
    if (this.workerProcess) return;

    const workerScript = path.join(__dirname, "tts_worker.py");
    const pythonCmd = this.pythonPath || (process.platform === "win32" ? "python" : "python3");

    this.workerProcess = spawn(pythonCmd, ["-u", workerScript], {
      stdio: ["pipe", "pipe", "pipe"],
      env: process.env,
    });

    this.workerProcess.stderr?.on("data", (data) => {
      console.error(data.toString().trim());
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
          // Ignore
        }
      }
    });

    await this.sendRequest({ action: "ping" });
  }

  private sendRequest(payload: Record<string, any>): Promise<any> {
    return new Promise((resolve, reject) => {
      if (!this.workerProcess || !this.workerProcess.stdin) {
        return reject(new Error("TTS worker not initialized"));
      }

      const id = ++this.reqCounter;
      this.pendingRequests.set(id, resolve);
      const reqStr = JSON.stringify({ id, ...payload }) + "\n";
      this.workerProcess.stdin.write(reqStr);
    });
  }

  /**
   * Synthesizes a single discrete sentence
   */
  public async synthesizeSentence(sentence: string, index: number = 0): Promise<SentenceAudioResult> {
    const cleanSentence = sentence.trim();
    if (!cleanSentence) {
      throw new Error("Sentence text cannot be empty");
    }

    this.emit("sentenceStart", index, cleanSentence);
    const res = await this.sendRequest({
      action: "synthesize_sentence",
      text: cleanSentence,
    });

    if (res.status !== "success") {
      throw new Error(res.message || "Sentence synthesis failed");
    }

    const result: SentenceAudioResult = {
      sentenceIndex: index,
      text: cleanSentence,
      audioPath: res.audio_path,
      latencyMs: res.latency_ms,
      durationSec: res.audio_duration_sec,
    };

    this.emit("sentenceAudio", result);
    return result;
  }

  /**
   * Ingests a streaming token iterator, accumulates text, splits on sentence boundaries
   * ([.!?\n]+), and synthesizes each sentence immediately upon completion.
   */
  public async synthesizeStream(tokenStream: AsyncIterable<string> | string[]): Promise<TTSMetrics> {
    const startTime = Date.now();
    let timeToFirstAudioMs = 0;
    let sentencesCount = 0;
    let totalAudioDurationSec = 0;
    let textBuffer = "";

    const sentenceDelimiters = /[.!?\n]+/;

    const processBuffer = async (force: boolean = false): Promise<void> => {
      while (true) {
        const match = textBuffer.match(sentenceDelimiters);
        if (!match && !force) break;

        let sentence = "";
        if (match && match.index !== undefined) {
          const cutIdx = match.index + match[0].length;
          sentence = textBuffer.slice(0, cutIdx).trim();
          textBuffer = textBuffer.slice(cutIdx);
        } else if (force) {
          sentence = textBuffer.trim();
          textBuffer = "";
        }

        if (!sentence) break;

        const sentIdx = sentencesCount++;
        const audioRes = await this.synthesizeSentence(sentence, sentIdx);
        totalAudioDurationSec += audioRes.durationSec;

        if (sentIdx === 0) {
          timeToFirstAudioMs = Date.now() - startTime;
          this.emit("firstAudio", timeToFirstAudioMs);
        }
      }
    };

    // Iterate over tokens
    for await (const token of tokenStream as any) {
      textBuffer += token;
      await processBuffer(false);
    }

    // Process remaining text in buffer
    await processBuffer(true);

    const totalSynthesisTimeMs = Date.now() - startTime;
    const metrics: TTSMetrics = {
      timeToFirstAudioMs,
      totalSynthesisTimeMs,
      sentencesCount,
      totalAudioDurationSec: Math.round(totalAudioDurationSec * 100) / 100,
    };

    this.emit("complete", metrics);
    return metrics;
  }

  public shutdown(): void {
    if (this.workerProcess) {
      this.workerProcess.kill();
      this.workerProcess = null;
    }
  }
}
