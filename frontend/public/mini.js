/**
 * ATLAS — Mini Floating Tray Assistant Controller
 * Compact text + voice agent anchored near the OS tray with inline approval
 * gates, native task-completion notifications, and one-click Full View switch.
 */

const miniState = {
  mode: "local",
  history: [],
  activePrompt: "",
  pendingToolCall: null,
  pendingDraft: null,
  pinned: false,
  busy: false,
  recording: false,
  voiceOutput: false,
  mediaRecorder: null,
  audioChunks: [],
};

document.addEventListener("DOMContentLoaded", () => {
  syncMiniOverview();
  loadMiniChatHistory();

  if (window.atlasDesktop?.onFocusComposer) {
    window.atlasDesktop.onFocusComposer(() => {
      syncMiniOverview();
      loadMiniChatHistory();
      const input = document.getElementById("mini-input");
      if (input) {
        input.focus();
        input.select();
      }
    });
  }

  document.addEventListener("keydown", (evt) => {
    if (evt.key === "Escape" && !miniState.recording) {
      hideMiniAtlas();
    }
  });
});

function escapeMiniHtml(str) {
  return String(str || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function stripMiniHtml(html) {
  const div = document.createElement("div");
  div.innerHTML = String(html || "");
  return (div.textContent || div.innerText || "").trim();
}

function setMiniStatus(text, kind = "ready") {
  const lbl = document.getElementById("mini-status-text");
  const dot = document.getElementById("mini-dot");
  if (lbl) lbl.innerText = text;
  if (dot) {
    dot.className = kind === "busy" ? "mini-dot busy" : (kind === "rec" ? "mini-dot rec" : "mini-dot");
  }
}

function setMiniBusy(flag) {
  miniState.busy = Boolean(flag);
  if (window.atlasDesktop?.setMiniBusy) {
    window.atlasDesktop.setMiniBusy(miniState.busy || miniState.recording);
  }
  const sendBtn = document.getElementById("mini-send-btn");
  if (sendBtn) sendBtn.disabled = miniState.busy;
}

async function syncMiniOverview() {
  try {
    const res = await fetch("/api/overview");
    if (!res.ok) return;
    const data = await res.json();
    const settings = data.settings || {};
    miniState.mode = settings.active_llm_mode === "api" ? "api" : "local";
    miniState.voiceOutput = Boolean(settings.voice_output_enabled);
    updateMiniModeButtons();
  } catch {
    // Ignore transient startup errors
  }
}

function updateMiniModeButtons() {
  document.getElementById("mini-mode-local")?.classList.toggle("active", miniState.mode === "local");
  document.getElementById("mini-mode-api")?.classList.toggle("active", miniState.mode === "api");
}

function setMiniMode(mode) {
  miniState.mode = mode === "api" ? "api" : "local";
  updateMiniModeButtons();
  fetch("/api/settings", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ active_llm_mode: miniState.mode }),
  }).catch(() => {});
}

async function toggleMiniPin() {
  miniState.pinned = !miniState.pinned;
  const btn = document.getElementById("mini-pin-btn");
  if (btn) btn.classList.toggle("active", miniState.pinned);
  if (window.atlasDesktop?.setMiniPinned) {
    await window.atlasDesktop.setMiniPinned(miniState.pinned);
  }
}

function hideMiniAtlas() {
  if (window.atlasDesktop?.hideMini) {
    window.atlasDesktop.hideMini();
  } else {
    window.close();
  }
}

function openFullAtlas(viewId) {
  if (window.atlasDesktop?.openFullView) {
    window.atlasDesktop.openFullView(viewId);
  } else {
    window.open("/", "_blank");
  }
}

function appendMiniMsg(role, html) {
  const feed = document.getElementById("mini-feed");
  const div = document.createElement("div");
  div.className = `mini-msg ${role}`;
  div.innerHTML = html;
  feed.appendChild(div);
  feed.scrollTop = feed.scrollHeight;
  return div;
}

async function loadMiniChatHistory() {
  if (miniState.busy) return;
  try {
    const res = await fetch("/api/chat/history?limit=20");
    if (!res.ok) return;
    const data = await res.json();
    const msgs = Array.isArray(data.messages) ? data.messages : [];
    const feed = document.getElementById("mini-feed");
    if (!feed || !msgs.length) return;
    const sig = `${msgs.length}:${msgs[msgs.length - 1]?.id || ""}`;
    if (feed.dataset.historySig === sig) return;
    feed.dataset.historySig = sig;
    miniState.history = msgs.map((m) => ({ role: m.role === "user" ? "user" : "assistant", content: m.content }));
    feed.innerHTML = "";
    for (const m of msgs) {
      appendMiniMsg(m.role === "user" ? "user" : "assistant", m.role === "user" ? escapeMiniHtml(m.content) : formatMiniReply(m.content));
    }
  } catch {
    // Ignore transient startup errors
  }
}

async function clearMiniChat() {
  miniState.history = [];
  miniState.pendingToolCall = null;
  miniState.pendingDraft = null;
  await fetch("/api/chat/history/clear", { method: "POST", body: "{}" }).catch(() => {});
  const feed = document.getElementById("mini-feed");
  if (feed) {
    feed.dataset.historySig = "0:";
    feed.innerHTML = `
      <div class="mini-msg assistant">
        Started fresh. Type or tap the mic to assign a task.
      </div>
    `;
  }
  setMiniStatus("Ready", "ready");
}

function formatMiniReply(raw) {
  const text = String(raw || "");
  if (text.startsWith("Response: {") || text.startsWith("Response: [")) {
    try {
      const obj = JSON.parse(text.slice("Response:".length).trim());
      if (obj && typeof obj === "object" && !Array.isArray(obj)) {
        if (obj.greeting) {
          return `<strong>${escapeMiniHtml(obj.greeting)}</strong><br>Tasks: ${obj.pending_tasks_count || 0} &bull; Reminders: ${(obj.upcoming_reminders || []).length}`;
        }
        if (obj.cpu && obj.memory) {
          return `CPU: <strong>${obj.cpu.percent}%</strong> &bull; RAM: <strong>${obj.memory.used_gb}/${obj.memory.total_gb} GB</strong>`;
        }
        if ("cpu_percent" in obj) {
          return `CPU: <strong>${obj.cpu_percent}%</strong> &bull; RAM: <strong>${obj.memory_used_mb}/${obj.memory_total_mb} MB</strong>`;
        }
        if (Array.isArray(obj.tasks)) {
          if (!obj.tasks.length) return "No pending tasks.";
          return obj.tasks.slice(0, 6).map((t) => `&bull; ${escapeMiniHtml(t.title)}`).join("<br>");
        }
        if (obj.remind_at) {
          return `Reminder set: <strong>${escapeMiniHtml(obj.message)}</strong> (${escapeMiniHtml(obj.remind_at)})${obj.auto_delete ? " &bull; auto-remove" : ""}.`;
        }
        if (obj.reminder_id && obj.status === "deleted") {
          return `Reminder removed: <strong>${escapeMiniHtml(obj.message || obj.reminder_id)}</strong>.`;
        }
        if (typeof obj.deleted_count === "number" && obj.status === "cleared") {
          return `Cleared <strong>${obj.deleted_count}</strong> fired reminder(s).`;
        }
      }
    } catch {
      // Plain text fallback
    }
  }
  return escapeMiniHtml(text).replace(/\n/g, "<br>");
}

async function notifyDoneIfHidden(title, text) {
  const clean = stripMiniHtml(text).slice(0, 180) || "Task completed.";
  if (window.atlasDesktop?.notify) {
    let visible = false;
    try {
      visible = await window.atlasDesktop.isMiniVisible();
    } catch {
      visible = document.hasFocus();
    }
    if (!visible || !document.hasFocus()) {
      await window.atlasDesktop.notify(title, clean, "assistant");
    }
  } else if (typeof Notification !== "undefined" && Notification.permission === "granted" && !document.hasFocus()) {
    try {
      new Notification(title, { body: clean });
    } catch {}
  }
}

async function speakMiniReply(text) {
  if (!miniState.voiceOutput || !text) return;
  try {
    const res = await fetch("/api/tts", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text: text.slice(0, 300) }),
    });
    const data = await res.json();
    if (data.audio_url) {
      new Audio(data.audio_url).play().catch(() => {});
    }
  } catch {
    // Voice output is optional
  }
}

function renderMiniApprovalCard(data) {
  const toolName = data.tool_name || "action";
  const preview = data.gate_preview || {};
  let summary = `Allow <strong>${escapeMiniHtml(toolName)}</strong>?`;
  if (toolName === "send_email" && data.current_draft) {
    summary = `Send email to <strong>${escapeMiniHtml(data.current_draft.to)}</strong><br>${escapeMiniHtml(data.current_draft.subject)}`;
  } else if (toolName === "delete_file" && preview.resolved_path) {
    summary = `Move to Recycle Bin:<br><code>${escapeMiniHtml(preview.resolved_path)}</code>`;
  } else if (toolName === "open_application" && preview.app) {
    summary = `Launch <strong>${escapeMiniHtml(preview.app)}</strong>?`;
  }
  const el = appendMiniMsg(
    "alert",
    `<div>${summary}</div>
     <div class="mini-inline-actions">
       <button type="button" class="btn btn-primary btn-sm" data-act="approved">Approve</button>
       <button type="button" class="btn btn-secondary btn-sm" data-act="denied">Cancel</button>
     </div>`
  );
  el.querySelectorAll("button[data-act]").forEach((btn) => {
    btn.onclick = () => resolveMiniApproval(btn.dataset.act, el);
  });
  notifyDoneIfHidden("ATLAS Approval Needed", stripMiniHtml(summary));
}

function renderMiniPermissionCard(permReq, originalPrompt) {
  const el = appendMiniMsg(
    "alert",
    `<div><strong>Permission needed:</strong> ${escapeMiniHtml(permReq.label || permReq.key)}</div>
     <div class="mini-inline-actions">
       <button type="button" class="btn btn-primary btn-sm" data-act="allow">Allow &amp; Run</button>
       <button type="button" class="btn btn-ghost btn-sm" data-act="full">Open Settings</button>
     </div>`
  );
  el.querySelector('[data-act="allow"]').onclick = async () => {
    el.querySelector(".mini-inline-actions").innerHTML = `<span class="muted">Enabling...</span>`;
    await fetch("/api/permissions", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ [permReq.key]: true }),
    });
    el.querySelector(".mini-inline-actions").innerHTML = `<span class="tag ok">Enabled</span>`;
    runMiniPrompt(originalPrompt);
  };
  el.querySelector('[data-act="full"]').onclick = () => openFullAtlas("pc");
}

async function resolveMiniApproval(decision, cardEl) {
  const actions = cardEl.querySelector(".mini-inline-actions");
  if (actions) actions.innerHTML = `<span class="muted">${decision === "approved" ? "Approved..." : "Cancelled."}</span>`;
  setMiniBusy(true);
  setMiniStatus("Working...", "busy");
  const thinking = appendMiniMsg("assistant", "<em>Finishing task...</em>");
  try {
    const res = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        prompt: miniState.activePrompt,
        approval: decision,
        llm_mode: miniState.mode,
        current_tool_call: miniState.pendingToolCall,
        current_draft: miniState.pendingDraft,
        history: miniState.history.slice(-8),
      }),
    });
    const data = await res.json();
    thinking.remove();
    miniState.pendingToolCall = null;
    if (data.current_draft !== undefined) miniState.pendingDraft = data.current_draft;
    const html = formatMiniReply(data.response || "Done.");
    appendMiniMsg("assistant", html);
    setMiniStatus("Done", "ready");
    speakMiniReply(stripMiniHtml(html));
    await notifyDoneIfHidden("ATLAS Task Done", html);
  } catch (err) {
    thinking.remove();
    appendMiniMsg("alert", `Error: ${escapeMiniHtml(err.message)}`);
    setMiniStatus("Error", "ready");
  } finally {
    setMiniBusy(false);
  }
}

async function sendMiniPrompt(e) {
  if (e) e.preventDefault();
  const input = document.getElementById("mini-input");
  const prompt = input ? input.value.trim() : "";
  if (!prompt || miniState.busy) return;
  input.value = "";
  await runMiniPrompt(prompt);
}

async function runMiniPrompt(prompt) {
  miniState.activePrompt = prompt;
  appendMiniMsg("user", escapeMiniHtml(prompt));
  const thinking = appendMiniMsg("assistant", "<em>Working on it...</em>");
  setMiniBusy(true);
  setMiniStatus("Working...", "busy");

  try {
    const res = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        prompt,
        llm_mode: miniState.mode,
        current_draft: miniState.pendingDraft,
        history: miniState.history.slice(-8),
      }),
    });
    const data = await res.json();
    thinking.remove();

    if (data.error) {
      appendMiniMsg("alert", escapeMiniHtml(data.error));
      setMiniStatus("Error", "ready");
      return;
    }

    if (data.current_draft !== undefined) {
      miniState.pendingDraft = data.current_draft;
    }

    if (data.requires_permission && data.permission_request) {
      renderMiniPermissionCard(data.permission_request, prompt);
      setMiniStatus("Permission needed", "ready");
      return;
    }

    if (data.requires_approval) {
      miniState.pendingToolCall = data.current_tool_call;
      renderMiniApprovalCard(data);
      setMiniStatus("Needs approval", "ready");
      return;
    }

    const html = formatMiniReply(data.response || "Done.");
    miniState.history.push({ role: "user", content: prompt }, { role: "assistant", content: data.response || "" });
    appendMiniMsg("assistant", html);
    setMiniStatus("Done", "ready");
    speakMiniReply(stripMiniHtml(html));
    await notifyDoneIfHidden("ATLAS Task Done", html);
  } catch (err) {
    thinking.remove();
    appendMiniMsg("alert", `Error: ${escapeMiniHtml(err.message)}`);
    setMiniStatus("Error", "ready");
    await notifyDoneIfHidden("ATLAS Task Error", err.message || "Could not reach backend.");
  } finally {
    setMiniBusy(false);
  }
}

function _resetMiniMic() {
  miniState.recording = false;
  document.getElementById("mini-mic-btn")?.classList.remove("recording");
  const input = document.getElementById("mini-input");
  if (input) input.placeholder = "Ask or assign a task...";
  if (window.atlasDesktop?.setMiniBusy) {
    window.atlasDesktop.setMiniBusy(miniState.busy);
  }
  setMiniStatus(miniState.busy ? "Working..." : "Ready", miniState.busy ? "busy" : "ready");
}

function toggleMiniMic() {
  if (miniState.busy) return;
  if (miniState.recording) {
    if (miniState.mediaRecorder && miniState.mediaRecorder.state === "recording") {
      miniState.mediaRecorder.stop();
    } else {
      _resetMiniMic();
    }
    return;
  }
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    appendMiniMsg("alert", "Microphone is unavailable in this window.");
    return;
  }
  navigator.mediaDevices.getUserMedia({ audio: true }).then((stream) => {
    miniState.recording = true;
    miniState.audioChunks = [];
    document.getElementById("mini-mic-btn")?.classList.add("recording");
    const input = document.getElementById("mini-input");
    if (input) input.placeholder = "Listening... tap mic again";
    setMiniStatus("Listening...", "rec");
    if (window.atlasDesktop?.setMiniBusy) {
      window.atlasDesktop.setMiniBusy(true);
    }

    const rec = new MediaRecorder(stream);
    miniState.mediaRecorder = rec;
    rec.ondataavailable = (e) => {
      if (e.data && e.data.size > 0) miniState.audioChunks.push(e.data);
    };
    rec.onstop = async () => {
      stream.getTracks().forEach((t) => t.stop());
      _resetMiniMic();
      if (input) input.placeholder = "Transcribing...";
      setMiniStatus("Transcribing...", "busy");
      try {
        const blob = new Blob(miniState.audioChunks, { type: rec.mimeType || "audio/webm" });
        const res = await fetch("/api/stt", { method: "POST", body: blob });
        const data = await res.json();
        if (input) input.placeholder = "Ask or assign a task...";
        if (!res.ok || data.error) {
          appendMiniMsg("alert", `Voice error: ${escapeMiniHtml(data.error || res.statusText)}`);
          setMiniStatus("Ready", "ready");
          return;
        }
        if (data.text && data.text.trim()) {
          await runMiniPrompt(data.text.trim());
        } else {
          appendMiniMsg("alert", "Didn't catch that — tap mic, speak clearly, then tap again.");
          setMiniStatus("Ready", "ready");
        }
      } catch (err) {
        if (input) input.placeholder = "Ask or assign a task...";
        appendMiniMsg("alert", `Voice error: ${escapeMiniHtml(err?.message || err)}`);
        setMiniStatus("Ready", "ready");
      }
    };
    rec.start();
  }).catch((err) => {
    _resetMiniMic();
    appendMiniMsg("alert", `Mic unavailable: ${escapeMiniHtml(err?.message || err)}`);
  });
}
