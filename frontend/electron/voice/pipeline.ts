/**
 * ATLAS — Voice Agent Pipeline
 * Phase: 7
 * Role: Bridges STT input, LangGraph orchestrator, and incremental TTS playback.
 * Depends on: frontend/electron/voice/stt.ts, frontend/electron/voice/tts.ts, orchestrator/graph.py
 */

import { spawn } from "child_process";
import * as path from "path";
import { fileURLToPath } from "url";
import { SpeechToTextEngine } from "./stt.js";
import { TextToSpeechEngine, TTSMetrics } from "./tts.js";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

export interface VoicePipelineResult {
  spokenInput: string;
  agentResponse: string;
  sttDurationMs: number;
  ttsMetrics: TTSMetrics;
}

export class VoicePipeline {
  private stt: SpeechToTextEngine;
  private tts: TextToSpeechEngine;

  constructor(pythonPath?: string) {
    this.stt = new SpeechToTextEngine({ pythonPath });
    this.tts = new TextToSpeechEngine(pythonPath);
  }

  public async initialize(): Promise<void> {
    await Promise.all([this.stt.initialize(), this.tts.initialize()]);
  }

  public getSTT(): SpeechToTextEngine {
    return this.stt;
  }

  public getTTS(): TextToSpeechEngine {
    return this.tts;
  }

  /**
   * Invokes the agent graph with a user text prompt using orchestrator/graph.py
   */
  public async executeAgentGraph(prompt: string): Promise<string> {
    return new Promise((resolve, reject) => {
      const pythonCmd = process.platform === "win32" ? "python" : "python3";
      const runnerCode = `
import sys, json
sys.path.insert(0, ".")
from orchestrator.graph import run_agent
res = run_agent(${JSON.stringify(prompt)})
last_msg = res["messages"][-1]["content"]
print(json.dumps({"response": last_msg}))
`;
      const proc = spawn(pythonCmd, ["-c", runnerCode], {
        cwd: path.resolve(__dirname, "../../../"),
        env: process.env,
      });

      let stdout = "";
      let stderr = "";

      proc.stdout.on("data", (data) => {
        stdout += data.toString();
      });

      proc.stderr.on("data", (data) => {
        stderr += data.toString();
      });

      proc.on("close", (code) => {
        if (code !== 0) {
          return reject(new Error(`Agent graph failed (exit ${code}): ${stderr}`));
        }
        try {
          const lines = stdout.trim().split("\n");
          const lastLine = lines[lines.length - 1];
          const parsed = JSON.parse(lastLine);
          resolve(parsed.response);
        } catch (e: any) {
          reject(new Error(`Failed to parse graph response: ${stdout}`));
        }
      });
    });
  }

  /**
   * Full end-to-end voice round trip:
   * Audio File -> Final Transcript -> Agent Graph Execution -> Incremental Sentence TTS Synthesis
   */
  public async processVoiceTurn(audioFilePath: string): Promise<VoicePipelineResult> {
    const sttStartTime = Date.now();
    const spokenInput = await this.stt.finalizeListening(audioFilePath);
    const sttDurationMs = Date.now() - sttStartTime;

    const agentResponse = await this.executeAgentGraph(spokenInput);

    // Stream sentences to TTS
    // Simulating token streaming chunks
    const tokenChunks: string[] = [];
    const words = agentResponse.split(" ");
    for (let i = 0; i < words.length; i += 3) {
      tokenChunks.push(words.slice(i, i + 3).join(" ") + " ");
    }

    const ttsMetrics = await this.tts.synthesizeStream(tokenChunks);

    return {
      spokenInput,
      agentResponse,
      sttDurationMs,
      ttsMetrics,
    };
  }

  public shutdown(): void {
    this.stt.shutdown();
    this.tts.shutdown();
  }
}
