/**
 * ATLAS — Desktop Application Renderer Controller
 * Manages assistant chat, on-demand Main Local vs Extra API switching,
 * OS permission prompts, UAC Admin elevation, folder picker IPC, tasks, Gmail, and memory.
 */

const appState = {
  chatMode: "local", // "local" | "api"
  history: [],
  activePrompt: "",
  pendingToolCall: null,
  pendingDraft: null,
  pendingDesktopAction: null,
  voiceOutput: false,
  overview: null,
  cpuHistory: [],
  memHistory: [],
  pcPollTimer: null,
  pullPollTimer: null,
  seenNotifIds: null,
};

document.addEventListener("DOMContentLoaded", () => {
  if (window.atlasDesktop?.onNavigateView) {
    window.atlasDesktop.onNavigateView((viewId) => switchView(viewId));
  }
  if (window.atlasDesktop?.onFocusComposer) {
    window.atlasDesktop.onFocusComposer(() => {
      switchView("assistant");
      const input = document.getElementById("chat-input");
      if (input) {
        input.focus();
        input.select();
      }
    });
  }
  if (window.atlasDesktop?.getRuntimeInfo) {
    window.atlasDesktop.getRuntimeInfo().then((info) => {
      const pill = document.getElementById("desktop-shortcut-pill");
      if (pill && info?.shortcut) {
        pill.innerText = `Quick summon: ${info.shortcut}`;
      }
    }).catch(() => {});
  }
  refreshOverview(true);
  loadSharedChatHistory();
  setInterval(() => refreshOverview(false), 12000);
});

const VIEW_HEADERS = {
  assistant: ["Assistant", "Your desktop assistant for schedule, tasks, files, emails, and PC health."],
  tasks: ["Schedule & Tasks", "Track your daily calendar events, action items, reminders, and alerts."],
  pc: ["PC Health & Access", "Grant system permissions, approve folders, or verify administrator privileges."],
  smarthome: ["Smart Home", "Control your Havells / Tuya Wi-Fi bulbs, ceiling fans, and smart plugs from one place."],
  models: ["AI Models", "Configure your primary offline local AI alongside optional cloud API models."],
  connections: ["Accounts & Tools", "Connect Google, phone messaging, call reminders, desktop startup, and extra tools."],
  memory: ["Memory & Notes", "Review facts ATLAS remembers and personal notes you saved."],
};

function switchView(viewId) {
  document.querySelectorAll(".nav-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.view === viewId);
  });
  document.querySelectorAll(".view").forEach((v) => {
    v.classList.toggle("active", v.id === `view-${viewId}`);
  });
  const [title, sub] = VIEW_HEADERS[viewId] || ["ATLAS", ""];
  document.getElementById("header-title").innerText = title;
  document.getElementById("header-subtitle").innerText = sub;

  if (appState.pcPollTimer) {
    clearInterval(appState.pcPollTimer);
    appState.pcPollTimer = null;
  }
  if (viewId !== "models" && appState.pullPollTimer) {
    clearInterval(appState.pullPollTimer);
    appState.pullPollTimer = null;
  }

  if (viewId === "tasks") loadTasksView();
  if (viewId === "pc") {
    loadPcView();
    appState.pcPollTimer = setInterval(loadPcView, 2500);
  }
  if (viewId === "smarthome") loadSmartHomeView();
  if (viewId === "assistant") loadSharedChatHistory();
  if (viewId === "models") loadModelsView();
  if (viewId === "connections") loadConnectionsView();
  if (viewId === "memory") loadMemoryView();
}

// ---------------------------------------------------------------------------
// Overview & Live Status
// ---------------------------------------------------------------------------
async function refreshOverview(isInitial = false) {
  try {
    const res = await fetch("/api/overview");
    if (!res.ok) return;
    const data = await res.json();
    appState.overview = data;

    const settings = data.settings || {};
    const llm = data.active_llm || {};
    const perms = data.permissions || {};

    const assistantName = String(settings.assistant_name || "ATLAS").trim() || "ATLAS";
    const brandEl = document.getElementById("brand-name");
    if (brandEl) {
      if (assistantName.toUpperCase() === "ATLAS") {
        brandEl.innerHTML = `<img src="brand/atlas-wordmark-light.svg" alt="ATLAS" class="app-wordmark-img">`;
      } else {
        brandEl.innerText = assistantName;
      }
    }
    if (isInitial && settings.active_llm_mode) {
      appState.chatMode = settings.active_llm_mode;
      updateModeButtons();
    }

    const localInfo = llm.local_llm || {};
    const apiInfo = llm.extra_api_llm || {};
    document.getElementById("seg-local-name").innerText = `(${shortModel(localInfo.model || "qwen2.5:3b")})`;
    document.getElementById("seg-api-name").innerText = apiInfo.ready ? `(${apiInfo.provider})` : "(Setup)";

    const dot = document.getElementById("brain-dot");
    const railLabel = document.getElementById("rail-llm-label");
    if (localInfo.ready || apiInfo.ready) {
      dot.classList.remove("warn");
      const activeShow = appState.chatMode === "api" && apiInfo.ready ? `${apiInfo.provider}` : `${localInfo.model || "Local AI"}`;
      railLabel.innerText = activeShow;
    } else {
      dot.classList.add("warn");
      railLabel.innerText = "Setup AI model";
    }

    const permCount = ["system_metrics", "filesystem_read", "filesystem_write", "filesystem_delete", "app_launch", "admin_elevation", "global_hotkey", "smarthome_control", "desktop_vision_control"].filter((k) => perms[k]).length;
    document.getElementById("rail-perm-summary").innerText = data.is_elevated
      ? "Administrator mode active"
      : `PC Permissions: ${permCount}/9 enabled`;

    const shortcutPill = document.getElementById("desktop-shortcut-pill");
    if (shortcutPill) {
      if (!perms.global_hotkey) {
        shortcutPill.innerText = "Quick summon: Off (Permission required)";
      } else {
        const lbl = String(settings.global_hotkey_combo || "Alt+Space").replace("CommandOrControl", "Ctrl");
        shortcutPill.innerText = `Quick summon: ${lbl}`;
      }
    }

    appState.voiceOutput = Boolean(settings.voice_output_enabled);
    const vEl = document.getElementById("voice-reply-toggle");
    if (vEl) vEl.checked = appState.voiceOutput;

    // Show onboarding on true first run
    if (isInitial && !settings.onboarding_completed && !sessionStorage.getItem("wizShown")) {
      sessionStorage.setItem("wizShown", "1");
      openOnboarding();
    } else if (!settings.onboarding_completed && !sessionStorage.getItem("noticeDismissed")) {
      document.getElementById("setup-notice").style.display = "flex";
    } else {
      document.getElementById("setup-notice").style.display = "none";
    }

    // Today glance
    const brief = data.briefing || {};
    const events = brief.today_events || [];
    const tasks = brief.pending_tasks || [];
    const rems = brief.upcoming_reminders || [];
    const evtEl = document.getElementById("glance-event-count");
    if (evtEl) evtEl.innerText = String(brief.today_events_count ?? events.length);
    document.getElementById("glance-task-count").innerText = String(brief.pending_tasks_count ?? tasks.length);
    document.getElementById("glance-rem-count").innerText = String(rems.length);

    const schedEl = document.getElementById("glance-schedule-list");
    if (schedEl) {
      schedEl.innerHTML = events.length
        ? events.slice(0, 3).map((ev) => `<div class="row-item"><span>${escapeHtml(ev.title)}</span><span class="tag">${escapeHtml(formatShortTime(ev.start_at))}</span></div>`).join("")
        : `<div class="muted">No events scheduled today.</div>`;
    }

    document.getElementById("glance-task-list").innerHTML = tasks.length
      ? tasks.slice(0, 4).map((t) => `<div class="row-item"><span>${escapeHtml(t.title)}</span><span class="tag">${escapeHtml(t.priority)}</span></div>`).join("")
      : `<div class="muted">No open tasks.</div>`;

    const unread = data.unread_notifications || 0;
    const badge = document.getElementById("nav-badge-notif");
    if (unread > 0) {
      badge.style.display = "inline-block";
      badge.innerText = String(unread);
    } else {
      badge.style.display = "none";
    }

    const notifs = data.notifications || [];
    document.getElementById("glance-alerts").innerHTML = notifs.length
      ? notifs.slice(0, 4).map((n) => `<div class="row-item"><span>${escapeHtml(n.message)}</span></div>`).join("")
      : `<div class="muted">No recent alerts.</div>`;

    const autoDelEl = document.getElementById("pref-auto-delete-reminders");
    if (autoDelEl) {
      autoDelEl.checked = Boolean(settings.auto_delete_fired_reminders);
    }

    // Track new notifications to refresh the Reminders list and fire browser notifications in headless mode
    const notifIds = new Set(notifs.map((n) => n.id).filter(Boolean));
    let hasNewNotif = false;
    if (appState.seenNotifIds === null) {
      appState.seenNotifIds = notifIds;
    } else {
      for (const n of notifs) {
        if (n.id && !appState.seenNotifIds.has(n.id)) {
          appState.seenNotifIds.add(n.id);
          hasNewNotif = true;
          if (!window.atlasDesktop?.isDesktop && typeof Notification !== "undefined" && Notification.permission === "granted") {
            try {
              new Notification(n.title || "ATLAS Reminder", { body: n.message || "" });
            } catch {
              // Ignore browser notification errors cleanly
            }
          }
        }
      }
      if (hasNewNotif && document.getElementById("view-tasks")?.classList.contains("active")) {
        loadTasksView();
      }
    }

    // Mini Computer Visual Summary in Sidebar
    const pcVis = document.getElementById("glance-pc-visual");
    if (pcVis) {
      if (!perms.system_metrics) {
        pcVis.innerHTML = `<div class="muted" style="margin-bottom:8px;">Monitoring paused for privacy.</div><button class="btn btn-secondary btn-sm" onclick="grantMetricsQuick()">Enable PC Health</button>`;
      } else {
        const hw = data.hardware || {};
        const cpuPct = Math.round(hw.cpu_percent || 0);
        const memPct = hw.memory_total_mb ? Math.round((hw.memory_used_mb / hw.memory_total_mb) * 100) : 0;
        const memGb = hw.memory_used_mb ? (hw.memory_used_mb / 1024).toFixed(1) : "--";
        pcVis.innerHTML = `
          <div class="visual-mini-grid">
            ${renderMiniDonut("CPU", cpuPct, `${hw.cpu_cores || 4} cores`)}
            ${renderMiniDonut("Memory", memPct, `${memGb} / ${hw.ram_gb || "--"} GB`)}
          </div>
        `;
      }
    }
  } catch {
    // Wait cleanly during initial startup
  }
}

function shortModel(name) {
  return String(name || "").split(":")[0].slice(0, 14);
}

function dismissNotice() {
  sessionStorage.setItem("noticeDismissed", "1");
  document.getElementById("setup-notice").style.display = "none";
}

async function clearUnreadAlerts() {
  await fetch("/api/notifications/clear", { method: "POST", body: "{}" });
  appState.seenNotifIds = new Set();
  const alertsEl = document.getElementById("glance-alerts");
  if (alertsEl) alertsEl.innerHTML = `<div class="muted">No recent alerts.</div>`;
  const badge = document.getElementById("nav-badge-notif");
  if (badge) badge.style.display = "none";
  refreshOverview(false);
}

// ---------------------------------------------------------------------------
// Chat & On-Demand Local / API Switcher
// ---------------------------------------------------------------------------
function setChatMode(mode) {
  appState.chatMode = mode;
  updateModeButtons();
  fetch("/api/settings", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ active_llm_mode: mode }),
  }).then(() => refreshOverview(false));
}

function updateModeButtons() {
  document.getElementById("seg-local")?.classList.toggle("active", appState.chatMode === "local");
  document.getElementById("seg-api")?.classList.toggle("active", appState.chatMode === "api");
}

function sendPreset(text) {
  document.getElementById("chat-input").value = text;
  handleSendMessage(new Event("submit"));
}

async function handleSendMessage(e) {
  if (e) e.preventDefault();
  const input = document.getElementById("chat-input");
  const prompt = input.value.trim();
  if (!prompt) return;

  input.value = "";
  appState.activePrompt = prompt;
  appendMessage("user", prompt);

  const thinking = appendMessage("assistant", "<em>Working on it...</em>");

  try {
    const res = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        prompt,
        llm_mode: appState.chatMode,
        current_draft: appState.pendingDraft,
        history: appState.history.slice(-8),
      }),
    });
    const data = await res.json();
    thinking.remove();

    if (data.error) {
      appendMessage("alert", escapeHtml(data.error));
      return;
    }

    if (data.current_draft !== undefined) {
      appState.pendingDraft = data.current_draft;
    }

    if (data.requires_permission && data.permission_request) {
      appendPermissionPromptCard(data.permission_request, prompt);
      return;
    }

    if (data.requires_approval) {
      appState.pendingToolCall = data.current_tool_call;
      openGateModal(data.tool_name, data.args, data.current_draft, data.gate_preview);
      appendMessage("alert", `Waiting for your approval to run ${escapeHtml(data.tool_name)}.`);
      return;
    }

    if (data.llm_meta?.warning) {
      appendMessage("alert", escapeHtml(data.llm_meta.warning));
    }

    const formatted = formatReply(data.response || "Done.");
    const visualHtml = buildChatVisualWidget(data);
    appState.history.push({ role: "user", content: prompt }, { role: "assistant", content: data.response || "" });
    const modelTag = data.llm_meta?.model ? `${data.llm_meta.provider}: ${data.llm_meta.model}` : data.tool_name;
    appendMessage("assistant", formatted + visualHtml, modelTag, data.duration_ms);
    if (appState.voiceOutput) speakReply(stripHtml(formatted));
    refreshOverview(false);
  } catch (err) {
    thinking.remove();
    appendMessage("alert", `Error: ${escapeHtml(err.message)}`);
  }
}

function openGateModal(toolName, args, draft, preview) {
  const details = document.getElementById("gate-details");
  if (toolName === "send_email" && draft) {
    details.innerText = `Action: Send Email\nRisk Gate: Irreversible\nTo: ${draft.to}\nSubject: ${draft.subject}\nPreview: ${draft.body_preview || ""}`;
  } else if (toolName === "delete_file" && preview?.resolved_path) {
    details.innerText = `Action: Move File to Recycle Bin / Trash\nRisk Gate: Irreversible (Always Required)\nFile: ${preview.resolved_path}\nSize: ${formatBytes(preview.size_bytes)}`;
  } else if (toolName === "delete_calendar_event") {
    details.innerText = `Action: Remove Calendar Event\nRisk Gate: Irreversible (Always Required)\nEvent ID: ${args?.event_id || ""}`;
  } else if (toolName === "open_application" && preview?.target) {
    details.innerText = `Action: Launch Desktop Application\nRisk Gate: Application Launch Gate\nApp: ${preview.app}\nTarget: ${preview.target}`;
  } else if (toolName === "create_folder") {
    details.innerText = `Action: Create Folder\nRisk Gate: Folder Creation Gate\nFolder: ${args?.folder_path || preview?.folder || ""}`;
  } else if (toolName === "control_smart_switch" && preview?.device) {
    details.innerText = `Action: Master Smart Home Switch\nRisk Gate: Bulk Smart Home Confirmation\nTarget: ${preview.device}\nState: ${String(preview.state || "off").toUpperCase()}`;
  } else {
    details.innerText = `Action: ${toolName}\nDetails:\n${JSON.stringify(args || {}, null, 2)}`;
  }
  document.getElementById("gate-modal").classList.add("open");
}

function appendPermissionPromptCard(permReq, originalPrompt) {
  const tierLabels = {
    read_only: "Read-Only Gate",
    reversible: "Reversible Gate",
    irreversible: "Irreversible Gate (Still Asks Per Action)",
    gated_launch: "Application Launch Gate",
  };
  const tierText = tierLabels[permReq.risk_tier] || "Permission Required";
  const suggested = Array.isArray(permReq.suggested_folders) ? permReq.suggested_folders : [];
  const existing = new Set((permReq.approved_folders || []).map((p) => p.toLowerCase()));
  const cardId = `perm-card-${Date.now()}`;

  const foldersSection = permReq.is_filesystem
    ? `
      <div style="margin-top:8px;">
        <div class="label">Approved folders ATLAS may access:</div>
        <div class="btn-group" style="margin-top:4px;">
          ${suggested.map((sf) => `
            <label class="checkbox-pill">
              <input type="checkbox" class="perm-folder-cb" data-card="${cardId}" value="${escapeHtml(sf.path)}" ${existing.has(sf.path.toLowerCase()) ? "checked" : ""}>
              <span>${escapeHtml(sf.label)}</span>
            </label>
          `).join("")}
          <button type="button" class="btn btn-secondary btn-sm" onclick="browseAndAddFolder()">Choose another folder...</button>
        </div>
      </div>
    `
    : "";

  const html = `
    <div><strong>Permission required to continue</strong> <span class="tag warn">${escapeHtml(tierText)}</span></div>
    <p class="muted" style="margin-top:4px;">${escapeHtml(permReq.label)}: ${escapeHtml(permReq.description)}</p>
    ${foldersSection}
    <div class="btn-group" style="margin-top:10px;">
      <button type="button" class="btn btn-primary btn-sm" onclick="approveMissingPermission('${escapeHtml(permReq.key)}', '${cardId}', ${JSON.stringify(originalPrompt).replace(/"/g, "&quot;")}, this)">Allow &amp; Continue</button>
      <button type="button" class="btn btn-ghost btn-sm" onclick="this.closest('.message').querySelector('.btn-group').innerHTML='<span class=muted>Permission declined.</span>'">Not now</button>
    </div>
  `;
  appendMessage("assistant", html);
}

async function approveMissingPermission(permKey, cardId, retryPrompt, btn) {
  btn.disabled = true;
  btn.innerText = "Enabling...";
  const folderBoxes = document.querySelectorAll(`.perm-folder-cb[data-card="${cardId}"]:checked`);
  for (const cb of folderBoxes) {
    await fetch("/api/permissions/folders/add", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ folder: cb.value }),
    });
  }
  await fetch("/api/permissions", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ [permKey]: true }),
  });
  await refreshOverview(false);
  btn.closest(".message").querySelector(".btn-group").innerHTML = `<span class="tag ok">Enabled '${escapeHtml(permKey)}'</span>`;
  sendPreset(retryPrompt);
}

function openDesktopPermissionPrompt(actionTitle, scopeText, onDecision) {
  const details = document.getElementById("gate-details");
  details.innerText = `Action: ${actionTitle}\nRisk Gate: OS Permission Required\nScope: ${scopeText}`;
  appState.pendingDesktopAction = onDecision;
  document.getElementById("gate-modal").classList.add("open");
}

async function resolveGateDecision(decision) {
  document.getElementById("gate-modal").classList.remove("open");
  if (typeof appState.pendingDesktopAction === "function") {
    const fn = appState.pendingDesktopAction;
    appState.pendingDesktopAction = null;
    await fn(decision === "approved");
    return;
  }
  appendMessage("user", decision === "approved" ? "Approved" : "Cancelled");
  const thinking = appendMessage("assistant", "<em>Resuming...</em>");

  try {
    const res = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        prompt: appState.activePrompt,
        approval: decision,
        llm_mode: appState.chatMode,
        current_tool_call: appState.pendingToolCall,
        current_draft: appState.pendingDraft,
        history: appState.history.slice(-8),
      }),
    });
    const data = await res.json();
    thinking.remove();
    appState.pendingToolCall = null;
    if (data.current_draft !== undefined) appState.pendingDraft = data.current_draft;
    const formatted = formatReply(data.response || "Done.");
    const visualHtml = buildChatVisualWidget(data);
    appendMessage("assistant", formatted + visualHtml, data.tool_name, data.duration_ms);
    if (appState.voiceOutput) speakReply(stripHtml(formatted));
    refreshOverview(false);
  } catch (err) {
    thinking.remove();
    appendMessage("alert", `Could not resume: ${escapeHtml(err.message)}`);
  }
}

function formatReply(raw) {
  const text = String(raw || "");
  if (text.startsWith("Response: {") || text.startsWith("Response: [")) {
    try {
      const obj = JSON.parse(text.slice("Response:".length).trim());
      if (obj && typeof obj === "object" && !Array.isArray(obj)) {
        if (obj.greeting) {
          return `<strong>${escapeHtml(obj.greeting)}</strong><br>Pending tasks: ${obj.pending_tasks_count || 0} &bull; Upcoming reminders: ${(obj.upcoming_reminders || []).length}`;
        }
        if ("cpu_percent" in obj) {
          return `CPU usage is <strong>${obj.cpu_percent}%</strong> &bull; Memory used: <strong>${obj.memory_used_mb} / ${obj.memory_total_mb} MB</strong>.`;
        }
        if (obj.cpu && obj.memory) {
          return `<strong>${escapeHtml(obj.os || "PC")}</strong><br>CPU: ${obj.cpu.percent}% (${obj.cpu.cores_logical} cores) &bull; RAM: ${obj.memory.used_gb} / ${obj.memory.total_gb} GB (${obj.memory.percent}%)`;
        }
        if (Array.isArray(obj.tasks)) {
          if (!obj.tasks.length) return "You have no pending tasks.";
          return obj.tasks.map((t) => `&bull; ${escapeHtml(t.title)} (${escapeHtml(t.priority)})`).join("<br>");
        }
        if (obj.remind_at && obj.snoozed_minutes) {
          return `Reminder snoozed ${obj.snoozed_minutes} min: <strong>${escapeHtml(obj.message)}</strong> (${escapeHtml(obj.remind_at)}).`;
        }
        if (obj.remind_at) {
          const recTxt = obj.recurrence && obj.recurrence !== "none" ? ` &bull; ${escapeHtml(obj.recurrence)}` : "";
          return `Reminder scheduled: <strong>${escapeHtml(obj.message)}</strong> (${escapeHtml(obj.remind_at)})${recTxt}${obj.auto_delete ? " &bull; auto-removes after firing" : ""}.`;
        }
        if (obj.reminder_id && obj.status === "deleted") {
          return `Reminder removed: <strong>${escapeHtml(obj.message || obj.reminder_id)}</strong>.`;
        }
        if (typeof obj.deleted_count === "number" && obj.status === "cleared") {
          return `Cleared <strong>${obj.deleted_count}</strong> fired reminder(s).`;
        }
      }
    } catch {
      // plain text fallback
    }
  }
  return escapeHtml(text).replace(/\n/g, "<br>");
}

function appendMessage(role, html, label = null, durationMs = null) {
  const feed = document.getElementById("chat-feed");
  const div = document.createElement("div");
  div.className = `message ${role}`;
  if (role === "assistant") {
    const meta = label
      ? `<div class="message-meta"><span>${escapeHtml(label)}${durationMs ? ` • ${durationMs}ms` : ""}</span><button class="text-btn" onclick="speakThis(this)">Listen</button></div>`
      : "";
    div.innerHTML = `<div class="message-sender">ATLAS</div><div class="message-content">${html}</div>${meta}`;
  } else {
    div.innerHTML = html;
  }
  feed.appendChild(div);
  feed.scrollTop = feed.scrollHeight;
  return div;
}

async function loadSharedChatHistory() {
  try {
    const res = await fetch("/api/chat/history?limit=40");
    if (!res.ok) return;
    const data = await res.json();
    const msgs = Array.isArray(data.messages) ? data.messages : [];
    const feed = document.getElementById("chat-feed");
    if (!feed || !msgs.length) return;
    // Skip re-render if unchanged and already populated
    const sig = `${msgs.length}:${msgs[msgs.length - 1]?.id || ""}`;
    if (feed.dataset.historySig === sig) return;
    feed.dataset.historySig = sig;
    appState.history = msgs.map((m) => ({ role: m.role === "user" ? "user" : "assistant", content: m.content }));
    feed.innerHTML = "";
    for (const m of msgs) {
      if (m.role === "user") {
        appendMessage("user", escapeHtml(m.content));
      } else {
        appendMessage("assistant", formatReply(m.content), m.label || null, m.duration_ms || null);
      }
    }
  } catch {
    // Ignore transient startup errors
  }
}

async function resetConversation() {
  appState.history = [];
  appState.pendingToolCall = null;
  await fetch("/api/chat/history/clear", { method: "POST", body: "{}" }).catch(() => {});
  const feed = document.getElementById("chat-feed");
  if (feed) {
    feed.dataset.historySig = "0:";
    feed.innerHTML = `
      <div class="message assistant">
        <div class="message-sender">ATLAS</div>
        <div class="message-content">Started a new conversation. How can I help?</div>
      </div>
    `;
  }
}

// ---------------------------------------------------------------------------
// Voice STT & TTS
// ---------------------------------------------------------------------------
let isRecording = false;
let speechRec = null;
let mediaRecorder = null;
let audioChunks = [];

function _resetMicUi(btn, inputEl, origPlaceholder) {
  isRecording = false;
  if (btn) btn.classList.remove("recording");
  if (inputEl && origPlaceholder) inputEl.placeholder = origPlaceholder;
}

function _startRecorderCapture(btn, inputEl, origPlaceholder) {
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    appendMessage("alert", "Microphone API is unavailable in this window.");
    return;
  }
  navigator.mediaDevices.getUserMedia({ audio: true }).then((stream) => {
    isRecording = true;
    btn.classList.add("recording");
    if (inputEl) inputEl.placeholder = "Listening... click mic to stop & transcribe";
    audioChunks = [];
    mediaRecorder = new MediaRecorder(stream);
    mediaRecorder.ondataavailable = (e) => {
      if (e.data && e.data.size > 0) audioChunks.push(e.data);
    };
    mediaRecorder.onstop = async () => {
      stream.getTracks().forEach((t) => t.stop());
      _resetMicUi(btn, inputEl, origPlaceholder);
      if (inputEl) inputEl.placeholder = "Transcribing audio...";
      try {
        const mimeType = mediaRecorder.mimeType || "audio/webm";
        const blob = new Blob(audioChunks, { type: mimeType });
        const res = await fetch("/api/stt", { method: "POST", body: blob });
        const data = await res.json();
        if (!res.ok || data.error) {
          appendMessage("alert", `Voice transcription failed: ${data.error || res.statusText}`);
          return;
        }
        if (data.text && data.text.trim()) {
          if (inputEl) inputEl.value = data.text.trim();
          handleSendMessage(new Event("submit"));
        } else {
          appendMessage("alert", "Didn't catch any speech — click the mic button, speak clearly, then click again.");
        }
      } catch (err) {
        appendMessage("alert", `Voice transcription error: ${err?.message || err}`);
      } finally {
        if (inputEl && origPlaceholder) inputEl.placeholder = origPlaceholder;
      }
    };
    mediaRecorder.start();
  }).catch((err) => {
    _resetMicUi(btn, inputEl, origPlaceholder);
    appendMessage("alert", `Microphone permission denied or unavailable (${err?.message || err}).`);
  });
}

function toggleMicCapture() {
  const btn = document.getElementById("mic-btn");
  const inputEl = document.getElementById("chat-input");
  const origPlaceholder = inputEl?.dataset.origPlaceholder || inputEl?.placeholder || "Write a message or task for ATLAS...";
  if (inputEl && !inputEl.dataset.origPlaceholder) inputEl.dataset.origPlaceholder = origPlaceholder;

  if (isRecording) {
    if (speechRec) {
      try { speechRec.stop(); } catch {}
    }
    if (mediaRecorder && mediaRecorder.state === "recording") {
      mediaRecorder.stop();
    } else {
      _resetMicUi(btn, inputEl, origPlaceholder);
    }
    return;
  }

  // Electron ships webkitSpeechRecognition without Chrome's cloud API keys, so always use MediaRecorder -> local Whisper (/api/stt)
  const isElectron = Boolean(window.atlasDesktop) || /Electron/i.test(navigator.userAgent);
  const SpeechRec = !isElectron && (window.SpeechRecognition || window.webkitSpeechRecognition);
  if (SpeechRec) {
    isRecording = true;
    btn.classList.add("recording");
    if (inputEl) inputEl.placeholder = "Listening... speak now";
    speechRec = new SpeechRec();
    speechRec.lang = "en-US";
    speechRec.onresult = (evt) => {
      if (inputEl) inputEl.value = evt.results[0][0].transcript;
      handleSendMessage(new Event("submit"));
    };
    speechRec.onerror = (evt) => {
      speechRec = null;
      _resetMicUi(btn, inputEl, origPlaceholder);
      if (evt?.error === "network" || evt?.error === "service-not-allowed") {
        _startRecorderCapture(btn, inputEl, origPlaceholder);
      } else if (evt?.error !== "aborted") {
        appendMessage("alert", `Speech error (${evt?.error || "unknown"}).`);
      }
    };
    speechRec.onend = () => {
      speechRec = null;
      _resetMicUi(btn, inputEl, origPlaceholder);
    };
    speechRec.start();
    return;
  }

  _startRecorderCapture(btn, inputEl, origPlaceholder);
}

async function toggleVoiceOutput(enabled) {
  appState.voiceOutput = enabled;
  await fetch("/api/settings", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ voice_output_enabled: enabled }),
  });
}

function speakThis(btn) {
  speakReply(btn.closest(".message").querySelector(".message-content").innerText);
}

async function speakReply(text) {
  try {
    const res = await fetch("/api/tts", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text }),
    });
    const data = await res.json();
    if (data.audio_url) new Audio(data.audio_url).play();
  } catch {
    // Graceful no-op
  }
}

// ---------------------------------------------------------------------------
// PC Health & Permissions View
// ---------------------------------------------------------------------------
async function loadPcView() {
  const res = await fetch("/api/pc-health");
  const data = await res.json();
  const perms = data.permissions || {};
  const health = data.health || {};
  const audit = data.audit || [];

  document.getElementById("perm-metrics").checked = Boolean(perms.system_metrics);
  document.getElementById("perm-files").checked = Boolean(perms.filesystem_read);
  document.getElementById("perm-write").checked = Boolean(perms.filesystem_write);
  document.getElementById("perm-delete").checked = Boolean(perms.filesystem_delete);
  document.getElementById("perm-apps").checked = Boolean(perms.app_launch);
  document.getElementById("perm-terminal").checked = Boolean(perms.terminal_commands);
  document.getElementById("perm-admin").checked = Boolean(perms.admin_elevation);
  const hkPermEl = document.getElementById("perm-hotkey");
  if (hkPermEl) hkPermEl.checked = Boolean(perms.global_hotkey);
  const shPermEl = document.getElementById("perm-smarthome");
  if (shPermEl) shPermEl.checked = Boolean(perms.smarthome_control);
  const ddPermEl = document.getElementById("perm-deskdive");
  if (ddPermEl) ddPermEl.checked = Boolean(perms.desktop_vision_control);

  const gates = perms.risk_gates || {};
  const cfEl = document.getElementById("gate-confirm-folder");
  const caEl = document.getElementById("gate-confirm-app");
  if (cfEl) cfEl.checked = Boolean(gates.confirm_create_folder);
  if (caEl) caEl.checked = gates.confirm_app_launch !== false;

  const adminTag = document.getElementById("admin-status-tag");
  if (data.is_elevated) {
    adminTag.className = "tag ok";
    adminTag.innerText = "Running as Administrator";
  } else if (perms.admin_elevation) {
    adminTag.className = "tag ok";
    adminTag.innerText = "UAC Elevation Authorized";
  } else {
    adminTag.className = "tag";
    adminTag.innerText = "Standard User Mode";
  }

  const healthEl = document.getElementById("pc-health-body");
  if (!health.permitted) {
    document.getElementById("pc-os-label").innerText = "Permission required";
    healthEl.innerHTML = `
      <div class="subpanel">
        <p class="muted" style="margin-bottom:10px;">System Health &amp; Hardware Metrics permission is currently off.</p>
        <button class="btn btn-primary btn-sm" onclick="updatePermission('system_metrics', true)">Allow PC Metrics</button>
      </div>
    `;
  } else {
    document.getElementById("pc-os-label").innerText = `${health.os || ""} • ${health.hostname || ""} • Uptime ${health.uptime_hours || 0}h`;
    const cpuPct = Math.round(health.cpu?.percent || 0);
    const memPct = Math.round(health.memory?.percent || 0);

    // Track rolling live history (last 30 points)
    appState.cpuHistory.push(cpuPct);
    appState.memHistory.push(memPct);
    if (appState.cpuHistory.length > 30) appState.cpuHistory.shift();
    if (appState.memHistory.length > 30) appState.memHistory.shift();

    const firstDisk = (health.disks || [])[0];
    const donuts = [
      renderMiniDonut("CPU Load", cpuPct, `${health.cpu?.cores_logical || 4} cores`),
      renderMiniDonut("Memory", memPct, `${health.memory?.used_gb || 0} / ${health.memory?.total_gb || 0} GB`),
      firstDisk ? renderMiniDonut(`Drive ${firstDisk.mount}`, Math.round(firstDisk.percent), `${firstDisk.free_gb} GB free`) : "",
      health.battery ? renderMiniDonut("Battery", Math.round(health.battery.percent), health.battery.plugged ? "Charging" : "On battery") : "",
    ].join("");

    const perCore = health.cpu?.per_core || [];
    const coresHtml = perCore.length
      ? `
        <div class="subpanel" style="margin-bottom:14px;">
          <div style="display:flex; justify-content:space-between; font-size:12px; font-weight:600; margin-bottom:6px;">
            <span>CPU Activity per Core</span>
            <span class="muted">${health.cpu?.freq_mhz ? health.cpu.freq_mhz + " MHz" : ""}</span>
          </div>
          <div class="cores-strip">
            ${perCore.map((val, idx) => `
              <div class="core-col" title="Core ${idx + 1}: ${val}%">
                <div class="core-bar-bg">
                  <div class="core-bar-fill" style="height:${Math.max(4, Math.min(100, val))}%; background:${pctColor(val)};"></div>
                </div>
                <span class="core-lbl">${idx + 1}</span>
              </div>
            `).join("")}
          </div>
        </div>
      `
      : "";

    const disksHtml = (health.disks || []).map((d) => `
      <div>
        <div style="display:flex; justify-content:space-between; font-size:12.5px;">
          <span>Drive ${escapeHtml(d.mount)} (${escapeHtml(d.fstype)})</span>
          <span>${d.used_gb} / ${d.total_gb} GB (${d.percent}%)</span>
        </div>
        <div class="bar-track"><div class="bar-fill" style="width:${d.percent}%; background:${pctColor(d.percent)};"></div></div>
      </div>
    `).join("");

    const maxProcMem = Math.max(100, ...(health.top_processes || []).map((p) => p.memory_mb || 0));
    const procsHtml = (health.top_processes || []).map((p) => {
      const w = Math.max(4, Math.round((p.memory_mb / maxProcMem) * 100));
      return `
        <div class="proc-visual-row">
          <div class="proc-visual-top">
            <span>${escapeHtml(p.name)}</span>
            <strong>${p.memory_mb} MB</strong>
          </div>
          <div class="proc-bar-bg"><div class="proc-bar-fill" style="width:${w}%;"></div></div>
        </div>
      `;
    }).join("");

    healthEl.innerHTML = `
      <div class="gauge-grid">${donuts}</div>
      ${renderLiveSparklineChart(appState.cpuHistory, appState.memHistory)}
      ${coresHtml}
      <div class="health-bars">${disksHtml}</div>
      <h3 style="font-size:13px; margin-bottom:8px;">Top Memory Usage by App</h3>
      <div class="clean-list">${procsHtml}</div>
    `;
  }

  // Suggested & Approved Folders
  const folders = perms.approved_folders || [];
  const folderSet = new Set(folders.map((p) => p.toLowerCase()));
  const sugEl = document.getElementById("suggested-folders-bar");
  if (sugEl) {
    const sug = data.suggested_folders || [];
    sugEl.innerHTML = sug
      .filter((s) => !folderSet.has(s.path.toLowerCase()))
      .map((s) => `<button class="btn btn-secondary btn-sm" onclick="addSpecificFolder('${encodeURIComponent(s.path)}')">+ Add ${escapeHtml(s.label)}</button>`)
      .join("");
  }

  document.getElementById("approved-folders-list").innerHTML = folders.length
    ? folders.map((f) => `
      <div class="row-item">
        <code>${escapeHtml(f)}</code>
        <button class="btn btn-ghost btn-sm" onclick="removeFolder('${encodeURIComponent(f)}')">Remove</button>
      </div>
    `).join("")
    : `<div class="muted">No folders added.</div>`;

  // Audit Trail
  document.getElementById("audit-log-list").innerHTML = audit.length
    ? audit.slice(0, 8).map((a) => `
      <div class="row-item">
        <div>
          <div>${escapeHtml(a.detail)}</div>
          <div class="muted">${escapeHtml(a.ts)}</div>
        </div>
        <span class="tag ${a.allowed ? "ok" : "warn"}">${a.allowed ? "Allowed" : "Blocked"}</span>
      </div>
    `).join("")
    : `<div class="muted">No security events logged yet.</div>`;
}

async function syncDesktopHotkey(enabled, comboOverride = null) {
  const combo =
    comboOverride ||
    document.getElementById("pref-hotkey-combo")?.value ||
    appState.overview?.settings?.global_hotkey_combo ||
    "Alt+Space";
  if (window.atlasDesktop?.syncHotkey) {
    const res = await window.atlasDesktop.syncHotkey(Boolean(enabled), combo);
    const pill = document.getElementById("desktop-shortcut-pill");
    if (pill && res?.shortcut) {
      pill.innerText = `Quick summon: ${res.shortcut}`;
    }
  }
}

function handlePermissionSwitch(key, checkboxEl) {
  const nextVal = Boolean(checkboxEl?.checked);
  if (key === "global_hotkey") {
    if (nextVal) {
      const combo =
        document.getElementById("pref-hotkey-combo")?.value ||
        appState.overview?.settings?.global_hotkey_combo ||
        "Alt+Space";
      const label = combo.replace("CommandOrControl", "Ctrl");
      openDesktopPermissionPrompt(
        `Enable Global Summon Shortcut (${label})`,
        `Allow ATLAS to register a system-wide OS keyboard shortcut (${label}) so you can open or hide ATLAS from any window.`,
        async (approved) => {
          if (!approved) {
            if (checkboxEl) checkboxEl.checked = false;
            return;
          }
          await updatePermission("global_hotkey", true);
          await syncDesktopHotkey(true, combo);
          const permEl = document.getElementById("perm-hotkey");
          const prefEl = document.getElementById("pref-hotkey-enabled");
          if (permEl) permEl.checked = true;
          if (prefEl) prefEl.checked = true;
        }
      );
      return;
    }
    updatePermission("global_hotkey", false).then(() => syncDesktopHotkey(false));
    const permEl = document.getElementById("perm-hotkey");
    const prefEl = document.getElementById("pref-hotkey-enabled");
    if (permEl) permEl.checked = false;
    if (prefEl) prefEl.checked = false;
    return;
  }
  if (key === "smarthome_control" && nextVal) {
    openDesktopPermissionPrompt(
      "Enable Smart Home Control",
      "Allow ATLAS to inspect device states and turn Wi-Fi smart bulbs (Havells/Tuya), fans, and smart plugs ON or OFF.",
      async (approved) => {
        if (!approved) {
          if (checkboxEl) checkboxEl.checked = false;
          return;
        }
        await updatePermission("smarthome_control", true);
        if (document.getElementById("view-smarthome")?.classList.contains("active")) {
          loadSmartHomeView();
        }
      }
    );
    return;
  }
  if (key === "desktop_vision_control" && nextVal) {
    openDesktopPermissionPrompt(
      "Allow Full Desktop Screen & Mouse Control (DeskDive)",
      "Use case: Lets ATLAS view open windows, click/type across desktop applications, draw screen highlights, and run autonomous screen or live voice/screen sessions via DeskDive.\n\nSafety: Screen capture/AI routing uses your selected model key (or local Ollama). Move your physical mouse or press Esc twice anytime to halt instantly.",
      async (approved) => {
        if (!approved) {
          if (checkboxEl) checkboxEl.checked = false;
          return;
        }
        await updatePermission("desktop_vision_control", true);
        const p1 = document.getElementById("perm-deskdive");
        const p2 = document.getElementById("conn-perm-deskdive");
        if (p1) p1.checked = true;
        if (p2) p2.checked = true;
        if (!appState.overview?.deskdive?.installed) {
          const fb = document.getElementById("deskdive-feedback");
          if (fb) fb.innerText = "Installing verified DeskDive binary (~6 MB)...";
          await installDeskDiveEngine();
        } else if (document.getElementById("view-connections")?.classList.contains("active")) {
          loadConnectionsView();
        }
      }
    );
    return;
  }
  updatePermission(key, nextVal);
  if (key === "desktop_vision_control") {
    const p1 = document.getElementById("perm-deskdive");
    const p2 = document.getElementById("conn-perm-deskdive");
    if (p1) p1.checked = nextVal;
    if (p2) p2.checked = nextVal;
    if (document.getElementById("view-connections")?.classList.contains("active")) {
      loadConnectionsView();
    }
  }
}

async function onHotkeyComboChange(combo) {
  await fetch("/api/settings", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ global_hotkey_combo: combo }),
  });
  const enabled = Boolean(appState.overview?.permissions?.global_hotkey);
  if (enabled) {
    await syncDesktopHotkey(true, combo);
  }
  refreshOverview(false);
}

async function updatePermission(key, value) {
  await fetch("/api/permissions", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ [key]: value }),
  });
  loadPcView();
  refreshOverview(false);
}

async function updateRiskGate(gateKey, value) {
  await fetch("/api/permissions", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ risk_gates: { [gateKey]: value } }),
  });
  loadPcView();
}

async function addSpecificFolder(encoded) {
  await fetch("/api/permissions/folders/add", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ folder: decodeURIComponent(encoded) }),
  });
  loadPcView();
}

async function requestAdminElevation() {
  const fb = document.getElementById("admin-feedback");
  fb.innerText = "Waiting for operating system administrator prompt...";
  const res = await fetch("/api/permissions/admin", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ reason: "User requested administrator/system-level access from ATLAS PC Health" }),
  });
  const data = await res.json();
  fb.innerText = data.granted
    ? "Administrator access verified and recorded."
    : (data.reason || "Elevation cancelled or denied by user.");
  loadPcView();
  refreshOverview(false);
}

async function browseAndAddFolder() {
  let folderPath = "";
  if (window.atlasDesktop?.pickFolder) {
    const picked = await window.atlasDesktop.pickFolder();
    if (picked.canceled || !picked.folder) return;
    folderPath = picked.folder;
  } else {
    folderPath = prompt("Enter full folder path ATLAS may read:") || "";
  }
  if (!folderPath.trim()) return;
  await fetch("/api/permissions/folders/add", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ folder: folderPath.trim() }),
  });
  loadPcView();
}

async function removeFolder(encoded) {
  await fetch("/api/permissions/folders/remove", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ folder: decodeURIComponent(encoded) }),
  });
  loadPcView();
}

// ---------------------------------------------------------------------------
// AI Models View (Main Local + Extra Cloud API)
// ---------------------------------------------------------------------------
async function loadModelsView() {
  const res = await fetch("/api/models");
  const data = await res.json();

  const hw = data.hardware || {};
  const settings = data.settings || {};
  const catalog = data.catalog || {};
  const secrets = data.secrets || {};
  const pullJobs = data.pull_jobs || {};
  const installedOllama = new Set(hw.ollama?.installed_models || []);

  document.getElementById("hw-summary").innerText = hw.tier_summary || "";
  document.getElementById("hw-spec-pill").innerText = `${hw.ram_gb || "--"} GB RAM • ${hw.cpu_cores || "--"} Cores`;

  document.getElementById("input-local-model").value = settings.local_model || hw.recommended_local_model || "qwen2.5:3b";
  document.getElementById("select-extra-provider").value = settings.extra_api_provider || "groq";
  document.getElementById("input-extra-model").value = settings.extra_api_model || "llama-3.3-70b-versatile";

  const localBadge = document.getElementById("local-llm-badge");
  if (hw.ollama?.running && installedOllama.size > 0) {
    localBadge.className = "tag ok";
    localBadge.innerText = `Ollama Ready (${installedOllama.size})`;
  } else {
    localBadge.className = "tag warn";
    localBadge.innerText = hw.ollama?.installed ? "Start Ollama" : "Install Ollama";
  }

  let hasActivePull = false;
  let activePullText = "";

  document.getElementById("local-models-list").innerHTML = (catalog.local_models || []).map((m) => {
    const isRec = m.id === hw.recommended_local_model || m.id === hw.recommended_fast_local_model;
    const isPulled = installedOllama.has(m.id);
    const job = pullJobs[m.id];
    const isPulling = job && job.status === "pulling";
    if (isPulling) {
      hasActivePull = true;
      activePullText = `Downloading ${m.id}: ${job.percent || 0}% (${job.detail || "downloading"})`;
    }
    const totalRam = hw.ram_gb || 8;
    const fitPct = Math.min(100, Math.round((m.min_ram_gb / totalRam) * 100));
    const fitColor = m.min_ram_gb <= totalRam ? "#047857" : "#b91c1c";
    return `
      <div class="mini-card ${isRec ? "highlight" : ""}">
        <div class="mini-card-head">
          <strong>${escapeHtml(m.name)}</strong>
          <span class="tag ${isRec ? "ok" : ""}">${isRec ? "Best for this PC" : escapeHtml(m.badge)}</span>
        </div>
        <div class="muted">Size: ${m.size_gb} GB • Requires ${m.min_ram_gb} GB RAM</div>
        <div class="ram-fit-wrap">
          <div class="ram-fit-labels"><span>Memory footprint vs your ${totalRam} GB</span><span>${m.min_ram_gb <= totalRam ? "Fits comfortably" : "May be slow"}</span></div>
          <div class="bar-track"><div class="bar-fill" style="width:${fitPct}%; background:${fitColor};"></div></div>
        </div>
        ${isPulling ? `
          <div class="ram-fit-wrap">
            <div class="ram-fit-labels"><span>${escapeHtml(job.detail || "Downloading...")}</span><span>${job.percent || 0}%</span></div>
            <div class="bar-track"><div class="bar-fill" style="width:${job.percent || 0}%; background:#2563eb;"></div></div>
          </div>
        ` : ""}
        ${job && job.status === "error" ? `<div class="muted" style="color:var(--danger);">${escapeHtml(job.detail || "Download failed")}</div>` : ""}
        <div class="muted">${escapeHtml(m.notes)}</div>
        <div class="btn-group" style="margin-top:4px;">
          <button class="btn btn-secondary btn-sm" onclick="selectLocalModel('${m.id}')">Use as Main Local</button>
          ${hw.ollama?.installed && !isPulled && !isPulling ? `<button class="btn btn-ghost btn-sm" onclick="pullOllamaModel('${m.id}', this)">Install model</button>` : ""}
          ${isPulling ? `<button class="btn btn-ghost btn-sm" disabled>Downloading ${job.percent || 0}%</button>` : ""}
          ${isPulled ? `<span class="tag ok">Installed</span>` : ""}
        </div>
      </div>
    `;
  }).join("");

  const statusEl = document.getElementById("model-test-status");
  if (hasActivePull) {
    if (statusEl) statusEl.innerText = activePullText;
    if (!appState.pullPollTimer) {
      appState.pullPollTimer = setInterval(loadModelsView, 1500);
    }
  } else if (appState.pullPollTimer) {
    clearInterval(appState.pullPollTimer);
    appState.pullPollTimer = null;
    if (statusEl && statusEl.innerText.startsWith("Downloading ")) {
      statusEl.innerText = "Model download finished.";
    }
  }

  document.getElementById("cloud-models-list").innerHTML = (catalog.cloud_models || []).map((m) => `
    <div class="mini-card">
      <div class="mini-card-head">
        <strong>${escapeHtml(m.name)}</strong>
        <span class="tag">${escapeHtml(m.provider)}</span>
      </div>
      <div class="muted">${escapeHtml(m.notes)}</div>
      <div class="btn-group" style="margin-top:4px;">
        <button class="btn btn-secondary btn-sm" onclick="selectExtraApi('${m.provider}', '${m.id}')">Use as Extra API</button>
      </div>
    </div>
  `).join("");

  document.getElementById("api-keys-grid").innerHTML = (catalog.third_party_apis || []).map((k) => {
    const st = secrets[k.id] || {};
    return `
      <div class="mini-card">
        <div class="mini-card-head">
          <strong>${escapeHtml(k.label)}</strong>
          <span class="tag ${st.configured ? "ok" : ""}">${st.configured ? escapeHtml(st.preview) : "Not set"}</span>
        </div>
        <div class="muted">${escapeHtml(k.description)}</div>
        <div class="row-form" style="margin:6px 0 0;">
          <input type="password" id="secret-${k.id}" placeholder="Enter key...">
          <button class="btn btn-secondary btn-sm" onclick="saveSecretKey('${k.id}')">Save</button>
          ${st.configured ? `<button class="btn btn-ghost btn-sm" onclick="clearSecretKey('${k.id}')">Clear</button>` : ""}
        </div>
      </div>
    `;
  }).join("");
}

function selectLocalModel(modelId) {
  document.getElementById("input-local-model").value = modelId;
  saveDualModelConfig();
}

function selectExtraApi(provider, modelId) {
  document.getElementById("select-extra-provider").value = provider;
  document.getElementById("input-extra-model").value = modelId;
  saveDualModelConfig();
}

function onExtraProviderChange() {
  const p = document.getElementById("select-extra-provider").value;
  const map = {
    groq: "llama-3.3-70b-versatile",
    gemini: "gemini-3.5-flash-lite",
    deepseek: "deepseek-chat",
    openai: "gpt-4o-mini",
    anthropic: "claude-sonnet-4-5",
    openrouter: "meta-llama/llama-3.3-70b-instruct:free",
  };
  if (map[p]) document.getElementById("input-extra-model").value = map[p];
}

async function saveDualModelConfig() {
  const local_model = document.getElementById("input-local-model").value.trim() || "qwen2.5:3b";
  const extra_api_provider = document.getElementById("select-extra-provider").value;
  const extra_api_model = document.getElementById("input-extra-model").value.trim();
  await fetch("/api/settings", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      llm_provider: "auto",
      local_model,
      extra_api_provider,
      extra_api_model,
      onboarding_completed: true,
    }),
  });
  document.getElementById("model-test-status").innerText = "Saved Main Local AI and Extra Cloud API preferences.";
  refreshOverview(false);
}

async function runModelTest(provider, model) {
  const fb = document.getElementById("model-test-status");
  fb.innerText = `Testing ${provider} (${model})...`;
  const res = await fetch("/api/models/test", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ provider, model }),
  });
  const data = await res.json();
  fb.innerText = data.ok ? `Connected: ${data.provider}/${data.model}` : `Connection failed: ${data.error}`;
}

async function pullOllamaModel(model, btn) {
  btn.disabled = true;
  btn.innerText = "Starting...";
  await fetch("/api/models/ollama/pull", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ model }),
  });
  document.getElementById("model-test-status").innerText = `Downloading ${model}: 0%`;
  loadModelsView();
}

async function saveSecretKey(key) {
  const val = document.getElementById(`secret-${key}`).value.trim();
  if (!val) return;
  await fetch("/api/secrets", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ secrets: { [key]: val } }),
  });
  loadModelsView();
  refreshOverview(false);
}

async function clearSecretKey(key) {
  await fetch("/api/secrets", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ secrets: { [key]: "" } }),
  });
  loadModelsView();
  refreshOverview(false);
}

// ---------------------------------------------------------------------------
// Schedule, Tasks, Connections, Memory
// ---------------------------------------------------------------------------
function formatShortTime(isoStr) {
  if (!isoStr) return "";
  try {
    const dt = new Date(isoStr);
    if (Number.isNaN(dt.getTime())) return String(isoStr).slice(0, 16);
    const today = new Date();
    const sameDay = dt.toDateString() === today.toDateString();
    const hm = dt.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    return sameDay ? hm : `${dt.toLocaleDateString([], { month: "short", day: "numeric" })} ${hm}`;
  } catch {
    return String(isoStr).slice(0, 16);
  }
}

async function loadTasksView() {
  const res = await fetch("/api/tasks");
  const data = await res.json();
  const events = data.events || [];
  const tasks = data.tasks || [];
  const rems = data.reminders || [];

  const schedBadge = document.getElementById("schedule-sync-badge");
  if (schedBadge) {
    const hasGoogle = events.some((ev) => ev.source === "google");
    schedBadge.innerText = hasGoogle ? "Local + Google Sync" : "Local Schedule";
  }

  const schedList = document.getElementById("schedule-events-list");
  if (schedList) {
    schedList.innerHTML = events.length
      ? events.map((ev) => `
        <div class="row-item">
          <div>
            <strong>${escapeHtml(ev.title)}</strong>
            <div class="muted">${escapeHtml(formatShortTime(ev.start_at))}${ev.end_at ? " – " + escapeHtml(formatShortTime(ev.end_at)) : ""}${ev.location ? " • " + escapeHtml(ev.location) : ""}</div>
          </div>
          <div class="btn-group">
            <span class="tag">${ev.source === "google" ? "Google" : "Local"}</span>
            <button class="btn btn-ghost btn-sm" onclick="deleteCalendarEventUI('${escapeHtml(ev.id)}')">Remove</button>
          </div>
        </div>
      `).join("")
      : `<div class="muted">No upcoming events scheduled yet. Add one above or ask ATLAS in chat.</div>`;
  }

  document.getElementById("tasks-full-list").innerHTML = tasks.length
    ? tasks.map((t) => `
      <div class="row-item ${t.status === "completed" ? "done" : ""}">
        <div>
          <strong>${escapeHtml(t.title)}</strong>
          <div class="muted">${escapeHtml(t.priority)}${t.due_at ? " • " + escapeHtml(t.due_at) : ""}</div>
        </div>
        <div class="btn-group">
          ${t.status !== "completed" ? `<button class="btn btn-secondary btn-sm" onclick="completeTask('${t.id}')">Done</button>` : ""}
          <button class="btn btn-ghost btn-sm" onclick="deleteTask('${t.id}')">Delete</button>
        </div>
      </div>
    `).join("")
    : `<div class="muted">No tasks added yet.</div>`;

  const autoDelEl = document.getElementById("pref-auto-delete-reminders");
  if (autoDelEl && appState.overview?.settings) {
    autoDelEl.checked = Boolean(appState.overview.settings.auto_delete_fired_reminders);
  }
  const clearFiredBtn = document.getElementById("btn-clear-fired-rems");
  if (clearFiredBtn) {
    clearFiredBtn.style.display = rems.some((r) => r.status === "fired") ? "inline-flex" : "none";
  }

  document.getElementById("reminders-full-list").innerHTML = rems.length
    ? rems.map((r) => {
      const recBadge = r.recurrence && r.recurrence !== "none" ? ` • ${escapeHtml(r.recurrence)}` : "";
      const autoBadge = r.auto_delete ? " • auto-remove" : "";
      return `
      <div class="row-item ${r.status === "fired" ? "done" : ""}">
        <div>
          <strong>${escapeHtml(r.message)}</strong>
          <div class="muted">${escapeHtml(r.remind_at)} • ${escapeHtml(r.channel)} • ${escapeHtml(r.status)}${recBadge}${autoBadge}</div>
        </div>
        <div class="btn-group">
          <button type="button" class="btn btn-secondary btn-sm" onclick="snoozeReminder('${escapeHtml(r.id)}', 10)">Snooze 10m</button>
          <button type="button" class="btn btn-ghost btn-sm" onclick="deleteReminder('${escapeHtml(r.id)}')">Remove</button>
        </div>
      </div>
    `;
    }).join("")
    : `<div class="muted">No reminders scheduled.</div>`;
}

async function createTask(e) {
  e.preventDefault();
  const title = document.getElementById("new-task-title").value.trim();
  const priority = document.getElementById("new-task-prio").value;
  await fetch("/api/tasks/add", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ title, priority }),
  });
  document.getElementById("new-task-title").value = "";
  loadTasksView();
  refreshOverview(false);
}

async function completeTask(id) {
  await fetch("/api/tasks/complete", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ id }),
  });
  loadTasksView();
  refreshOverview(false);
}

async function deleteTask(id) {
  await fetch("/api/tasks/delete", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ id }),
  });
  loadTasksView();
  refreshOverview(false);
}

async function createReminder(e) {
  e.preventDefault();
  const message = document.getElementById("new-rem-msg").value.trim();
  const remind_at = document.getElementById("new-rem-time").value.trim();
  const channel = document.getElementById("new-rem-channel").value;
  const autoDelChk = document.getElementById("new-rem-auto-delete");
  const auto_delete = Boolean(autoDelChk?.checked);
  const recSel = document.getElementById("new-rem-recurrence");
  const recurrence = recSel ? recSel.value : "none";
  if (!window.atlasDesktop?.isDesktop && typeof Notification !== "undefined" && Notification.permission === "default") {
    try {
      await Notification.requestPermission();
    } catch {
      // Ignore permission prompt cancellation
    }
  }
  await fetch("/api/reminders/add", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ message, remind_at, channel, auto_delete, recurrence }),
  });
  document.getElementById("new-rem-msg").value = "";
  if (autoDelChk) autoDelChk.checked = false;
  if (recSel) recSel.value = "none";
  loadTasksView();
  refreshOverview(false);
}

async function snoozeReminder(id, minutes = 10) {
  await fetch("/api/reminders/snooze", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ id, minutes }),
  });
  loadTasksView();
  refreshOverview(false);
}

async function deleteReminder(id) {
  await fetch("/api/reminders/delete", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ id }),
  });
  loadTasksView();
  refreshOverview(false);
}

async function clearFiredReminders() {
  await fetch("/api/reminders/clear-fired", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: "{}",
  });
  loadTasksView();
  refreshOverview(false);
}

async function toggleAutoDeleteReminders(enabled) {
  await fetch("/api/settings", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ auto_delete_fired_reminders: Boolean(enabled) }),
  });
  refreshOverview(false);
}

async function createCalendarEvent(e) {
  e.preventDefault();
  const title = document.getElementById("new-evt-title").value.trim();
  const start_time = document.getElementById("new-evt-when").value.trim();
  const location = document.getElementById("new-evt-loc").value.trim();
  const res = await fetch("/api/calendar/add", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ title, start_time, location }),
  });
  if (res.ok) {
    document.getElementById("new-evt-title").value = "";
    document.getElementById("new-evt-when").value = "";
    document.getElementById("new-evt-loc").value = "";
  }
  loadTasksView();
  refreshOverview(false);
}

async function deleteCalendarEventUI(id) {
  await fetch("/api/calendar/delete", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ id }),
  });
  loadTasksView();
  refreshOverview(false);
}

async function loadConnectionsView() {
  const [ovRes, mcpRes] = await Promise.all([fetch("/api/overview"), fetch("/api/mcps")]);
  const ov = await ovRes.json();
  const mcp = await mcpRes.json();

  const settings = ov.settings || {};
  document.getElementById("pref-user-name").value = settings.user_name || "User";
  document.getElementById("pref-assistant-name").value = settings.assistant_name || "ATLAS";
  document.getElementById("pref-briefing-time").value = settings.daily_briefing_time || "08:30";
  document.getElementById("pref-telegram-enabled").checked = Boolean(settings.telegram_enabled);

  const hkComboEl = document.getElementById("pref-hotkey-combo");
  if (hkComboEl) hkComboEl.value = settings.global_hotkey_combo || "Alt+Space";

  const hkEnabledEl = document.getElementById("pref-hotkey-enabled");
  if (hkEnabledEl) {
    hkEnabledEl.checked = Boolean(ov.permissions?.global_hotkey);
  }

  const autoLaunchEl = document.getElementById("pref-auto-launch");
  if (autoLaunchEl) {
    if (window.atlasDesktop?.getAutoLaunch) {
      autoLaunchEl.disabled = false;
      window.atlasDesktop.getAutoLaunch().then((r) => {
        autoLaunchEl.checked = Boolean(r?.openAtLogin);
      }).catch(() => {});
    } else {
      autoLaunchEl.disabled = true;
    }
  }

  const gBadge = document.getElementById("gmail-conn-badge");
  const btnDisc = document.getElementById("btn-gmail-disconnect");
  if (ov.gmail?.connected) {
    gBadge.className = "tag ok";
    gBadge.innerText = "Connected";
    btnDisc.style.display = "inline-flex";
  } else {
    gBadge.className = "tag";
    gBadge.innerText = ov.gmail?.credentials_configured ? "Ready" : "Not connected";
    btnDisc.style.display = "none";
  }

  // DeskDive desktop control readiness
  const dd = ov.deskdive || {};
  const ddTag = document.getElementById("deskdive-status-tag");
  const ddPerm = document.getElementById("conn-perm-deskdive");
  const ddHud = document.getElementById("pref-deskdive-hud");
  const ddVerbose = document.getElementById("pref-deskdive-verbose");
  const ddBtn = document.getElementById("btn-deskdive-install");
  if (ddPerm) ddPerm.checked = Boolean(ov.permissions?.desktop_vision_control);
  if (ddHud) ddHud.checked = settings.deskdive_hud_enabled !== false;
  if (ddVerbose) ddVerbose.checked = Boolean(settings.deskdive_verbose_logs);
  if (ddBtn) ddBtn.innerText = dd.installed ? "Reinstall / Update DeskDive" : "Install DeskDive Engine (~6 MB)";
  if (ddTag) {
    if (!dd.installed) {
      ddTag.className = "tag warn";
      ddTag.innerText = "Not installed";
    } else if (!ov.permissions?.desktop_vision_control) {
      ddTag.className = "tag";
      ddTag.innerText = "Installed (Permission Off)";
    } else {
      ddTag.className = "tag ok";
      ddTag.innerText = dd.active ? "Running Session" : "Ready (Full Power)";
    }
  }
  const ddHudBar = document.getElementById("deskdive-hud-bar");
  if (ddHudBar) ddHudBar.style.display = dd.active ? "flex" : "none";
  const ddFb = document.getElementById("deskdive-feedback");
  if (ddFb && dd.last_error) {
    ddFb.innerText = dd.last_error;
  }

  document.getElementById("mcp-servers-list").innerHTML = (mcp.servers || []).map((s) => `
    <div class="mini-card">
      <div class="mini-card-head">
        <strong>${escapeHtml(s.name)}</strong>
        <label class="switch">
          <input type="checkbox" ${s.enabled ? "checked" : ""} onchange="toggleMcp('${s.id}', this.checked)">
          <span class="slider"></span>
        </label>
      </div>
      <div class="muted">${escapeHtml(s.description)}</div>
      ${!s.builtin ? `<button class="btn btn-ghost btn-sm" onclick="removeCustomMcp('${s.id}')">Remove</button>` : ""}
    </div>
  `).join("");
}

async function saveProfilePreferences() {
  await fetch("/api/settings", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      user_name: document.getElementById("pref-user-name").value.trim() || "User",
      assistant_name: document.getElementById("pref-assistant-name").value.trim() || "ATLAS",
      daily_briefing_time: document.getElementById("pref-briefing-time").value || "08:30",
    }),
  });
  refreshOverview(false);
}

async function toggleAutoLaunchSetting(enabled, checkboxEl = null) {
  if (!window.atlasDesktop?.setAutoLaunch) return;
  const el = checkboxEl || document.getElementById("pref-auto-launch");
  if (enabled) {
    openDesktopPermissionPrompt(
      "Launch ATLAS on PC Startup",
      "Allow ATLAS to add itself to your operating system login startup items so it launches into the tray automatically when you sign in.",
      async (approved) => {
        if (!approved) {
          if (el) el.checked = false;
          return;
        }
        const res = await window.atlasDesktop.setAutoLaunch(true);
        if (el && res && typeof res.openAtLogin === "boolean") {
          el.checked = res.openAtLogin;
        }
      }
    );
    return;
  }
  const res = await window.atlasDesktop.setAutoLaunch(false);
  if (el && res && typeof res.openAtLogin === "boolean") {
    el.checked = res.openAtLogin;
  }
}

async function saveGmailClientCreds() {
  const client_id = document.getElementById("gmail-client-id").value.trim();
  const client_secret = document.getElementById("gmail-client-secret").value.trim();
  const res = await fetch("/api/gmail/credentials", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ client_id, client_secret }),
  });
  const data = await res.json();
  document.getElementById("gmail-feedback").innerText = data.error || "Saved Google OAuth credentials. Click Connect Gmail.";
  loadConnectionsView();
}

function uploadGmailJson(event) {
  const file = event.target.files[0];
  if (!file) return;
  const reader = new FileReader();
  reader.onload = async (ev) => {
    const res = await fetch("/api/gmail/credentials", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ raw_json: ev.target.result }),
    });
    const data = await res.json();
    document.getElementById("gmail-feedback").innerText = data.error || "Imported JSON. Click Connect Gmail.";
    loadConnectionsView();
  };
  reader.readAsText(file);
}

async function connectGmailFlow() {
  document.getElementById("gmail-feedback").innerText = "Opening Google sign-in window...";
  const res = await fetch("/api/gmail/connect", { method: "POST", body: "{}" });
  const data = await res.json();
  document.getElementById("gmail-feedback").innerText = data.connected ? "Gmail connected." : (data.error || "Failed to connect Gmail.");
  loadConnectionsView();
}

async function disconnectGmailFlow() {
  await fetch("/api/gmail/disconnect", { method: "POST", body: "{}" });
  document.getElementById("gmail-feedback").innerText = "Gmail disconnected.";
  loadConnectionsView();
}

async function toggleTelegramService(enabled) {
  await fetch("/api/settings", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ telegram_enabled: enabled }),
  });
}

async function toggleDeskDiveHud(enabled) {
  await fetch("/api/settings", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ deskdive_hud_enabled: Boolean(enabled) }),
  });
  const fb = document.getElementById("deskdive-feedback");
  if (fb) fb.innerText = enabled ? "DeskDive HUD pill & Confirm overlay enabled." : "DeskDive headless mode enabled.";
}

async function installDeskDiveEngine() {
  const fb = document.getElementById("deskdive-feedback");
  const btn = document.getElementById("btn-deskdive-install");
  if (btn) btn.disabled = true;
  if (fb) fb.innerText = "Downloading & verifying official DeskDive binary (SHA-256)...";
  try {
    const res = await fetch("/api/deskdive/install", { method: "POST", body: "{}" });
    const data = await res.json();
    if (fb) {
      fb.innerText = data.ok
        ? `DeskDive ${data.version || ""} installed (${data.binary_path}). Ready to use!`
        : `Install failed: ${data.error || "Unknown error"}`;
    }
  } finally {
    if (btn) btn.disabled = false;
    await refreshOverview(false);
    if (document.getElementById("view-connections")?.classList.contains("active")) {
      loadConnectionsView();
    }
  }
}

async function checkDeskDiveDoctor() {
  const fb = document.getElementById("deskdive-feedback");
  if (fb) fb.innerText = "Running DeskDive system readiness check (`deskdive doctor`)...";
  const res = await fetch("/api/deskdive/doctor", { method: "POST", body: "{}" });
  const data = await res.json();
  if (fb) {
    fb.innerText = data.ok
      ? `DeskDive ready at ${data.binary_path}.`
      : (data.error || "DeskDive check reported missing setup/API key.");
  }
}

async function launchDeskDiveInteractive() {
  const fb = document.getElementById("deskdive-feedback");
  const res = await fetch("/api/deskdive/launch", { method: "POST", body: "{}" });
  const data = await res.json();
  const hudBar = document.getElementById("deskdive-hud-bar");
  if (hudBar && data.ok) hudBar.style.display = "flex";
  if (fb) {
    if (data.ok) {
      if (data.already_running) {
        fb.innerText = "DeskDive floating HUD is already running. Speak, use the box above, or click the top pill.";
      } else {
        const voiceNote = data.voice_enabled
          ? `live mic (${data.speech_profile || "voice"}) active`
          : "text mode (add Gemini, Groq, or OpenAI key for voice)";
        const rateNote = data.rate_limit_risk
          ? " Groq free tier (8,000 TPM) can hit HTTP 429 on multi-step Live HUD — use ATLAS Assistant for compressed single screen checks."
          : "";
        fb.innerText = `DeskDive floating HUD launched silently (${voiceNote}; click top pill or type above; move mouse or tap Esc twice to stop).${rateNote}`;
      }
    } else {
      fb.innerText = data.error || "Could not start DeskDive.";
    }
  }
  if (data.ok && typeof refreshAll === "function") setTimeout(refreshAll, 500);
}

async function sendDeskDiveCommand(commandText) {
  const input = document.getElementById("deskdive-hud-input");
  const fb = document.getElementById("deskdive-feedback");
  const prompt = (typeof commandText === "string" ? commandText : (input?.value || "")).trim();
  if (!prompt) return;
  const res = await fetch("/api/deskdive/command", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ prompt }),
  });
  const data = await res.json();
  if (data.ok && input && typeof commandText !== "string") input.value = "";
  if (fb) fb.innerText = data.ok ? `Sent to DeskDive HUD: "${prompt}"` : (data.error || "Could not send command.");
  if (typeof refreshAll === "function") setTimeout(refreshAll, 1500);
}

async function stopDeskDiveSession() {
  await fetch("/api/deskdive/stop", { method: "POST", body: "{}" });
  const hudBar = document.getElementById("deskdive-hud-bar");
  if (hudBar) hudBar.style.display = "none";
  const fb = document.getElementById("deskdive-feedback");
  if (fb) fb.innerText = "DeskDive session stopped.";
  if (typeof refreshAll === "function") setTimeout(refreshAll, 300);
  if (document.getElementById("deskdive-logs-panel")?.open) {
    setTimeout(loadDeskDiveLogs, 350);
  }
}

async function toggleDeskDiveVerbose(enabled) {
  await fetch("/api/settings", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ deskdive_verbose_logs: Boolean(enabled) }),
  });
  const fb = document.getElementById("deskdive-feedback");
  if (fb) {
    fb.innerText = enabled
      ? "Verbose --dev tracing enabled for the next Live HUD launch."
      : "Verbose --dev tracing turned off.";
  }
}

async function loadDeskDiveLogs() {
  const outEl = document.getElementById("deskdive-log-output");
  const histEl = document.getElementById("deskdive-history-list");
  if (!outEl || !histEl) return;
  try {
    const res = await fetch("/api/deskdive/logs");
    const data = await res.json();
    const verbEl = document.getElementById("pref-deskdive-verbose");
    if (verbEl) verbEl.checked = Boolean(data.verbose_mode);

    const lines = Array.isArray(data.log_lines) ? data.log_lines : [];
    outEl.innerText = lines.length
      ? lines.join("\n")
      : (data.last_error ? data.last_error : "No DeskDive output logged yet.");
    outEl.scrollTop = outEl.scrollHeight;

    const history = Array.isArray(data.history) ? data.history : [];
    histEl.innerHTML = history.length
      ? history.map((turn) => {
        const ts = turn.timestamp_ms ? new Date(turn.timestamp_ms).toLocaleTimeString() : "";
        const steps = Array.isArray(turn.steps) ? turn.steps : [];
        const stepsHtml = steps.length
          ? steps.map((st) => {
            const disp = String(st.disposition || "");
            const tagCls = disp === "verified" || disp === "executed"
              ? "tag ok"
              : (disp === "applied_unverified" ? "tag warn" : "tag danger");
            const pt = Array.isArray(st.descriptor?.point)
              ? ` (${Number(st.descriptor.point[0]).toFixed(3)}, ${Number(st.descriptor.point[1]).toFixed(3)})`
              : "";
            return `<span class="${tagCls}" style="margin-right:4px;">${escapeHtml(st.action || "?")}${escapeHtml(pt)}: ${escapeHtml(disp)}</span>`;
          }).join("")
          : `<span class="muted">No tool steps</span>`;
        return `
          <div class="row-item" style="align-items:flex-start;">
            <div style="flex:1;min-width:0;">
              <div style="font-size:12px;"><strong>Turn ${escapeHtml(turn.turn_id)}</strong> &bull; ${escapeHtml(ts)} &bull; ${escapeHtml(turn.state || "")} &bull; ${escapeHtml(turn.elapsed_ms || 0)}ms</div>
              <div style="margin-top:4px;display:flex;flex-wrap:wrap;gap:4px;">${stepsHtml}</div>
            </div>
          </div>
        `;
      }).join("")
      : `<div class="muted">No recorded DeskDive turns yet.</div>`;
  } catch (err) {
    outEl.innerText = `Could not load DeskDive logs: ${err?.message || err}`;
  }
}

async function copyDeskDiveLogs() {
  const outEl = document.getElementById("deskdive-log-output");
  const fb = document.getElementById("deskdive-feedback");
  if (!outEl) return;
  try {
    await navigator.clipboard.writeText(outEl.innerText || "");
    if (fb) fb.innerText = "Copied DeskDive log output to clipboard.";
  } catch {
    if (fb) fb.innerText = "Could not copy automatically — select the text inside the log box.";
  }
}

async function clearDeskDiveLogs() {
  await fetch("/api/deskdive/logs/clear", { method: "POST", body: "{}" });
  loadDeskDiveLogs();
  const fb = document.getElementById("deskdive-feedback");
  if (fb) fb.innerText = "Cleared DeskDive log output.";
}

async function saveRemoteComms() {
  const secrets = {};
  const map = [
    ["quick-tg-token", "TELEGRAM_BOT_TOKEN"],
    ["quick-tg-userid", "TELEGRAM_ALLOWED_USER_ID"],
    ["quick-twilio-sid", "TWILIO_ACCOUNT_SID"],
    ["quick-twilio-token", "TWILIO_AUTH_TOKEN"],
    ["quick-twilio-from", "TWILIO_FROM_NUMBER"],
    ["quick-user-phone", "USER_PHONE_NUMBER"],
  ];
  for (const [elId, key] of map) {
    const val = document.getElementById(elId)?.value.trim();
    if (val) secrets[key] = val;
  }
  await fetch("/api/secrets", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ secrets }),
  });
  document.getElementById("comms-feedback").innerText = "Saved settings safely to OS Keyring.";
}

async function toggleMcp(id, enabled) {
  await fetch("/api/mcps/toggle", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ id, enabled }),
  });
}

async function addCustomMcp() {
  const id = document.getElementById("mcp-new-id").value.trim();
  const name = document.getElementById("mcp-new-name").value.trim();
  const command = document.getElementById("mcp-new-cmd").value.trim();
  const rawArgs = document.getElementById("mcp-new-args").value.trim();
  if (!id || !command) return;
  const args = rawArgs ? rawArgs.split(/\s+/) : [];
  await fetch("/api/mcps/add", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ id, name: name || id, command, args, enabled: true }),
  });
  loadConnectionsView();
}

async function removeCustomMcp(id) {
  await fetch("/api/mcps/delete", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ id }),
  });
  loadConnectionsView();
}

async function loadMemoryView() {
  const [memRes, taskRes] = await Promise.all([fetch("/api/memories"), fetch("/api/tasks")]);
  const memData = await memRes.json();
  const taskData = await taskRes.json();

  const memories = memData.results || [];
  document.getElementById("memories-list").innerHTML = memories.length
    ? memories.map((m) => `
      <div class="row-item">
        <span>${escapeHtml(m.text)}</span>
        ${m.id ? `<button class="btn btn-ghost btn-sm" onclick="deleteMemoryItem('${m.id}')">Delete</button>` : ""}
      </div>
    `).join("")
    : `<div class="muted">No saved memories yet.</div>`;

  const notes = taskData.notes || [];
  document.getElementById("notes-list").innerHTML = notes.length
    ? notes.map((n) => `
      <div class="row-item">
        <div><strong>${escapeHtml(n.title)}</strong><div class="muted">${escapeHtml(n.content)}</div></div>
      </div>
    `).join("")
    : `<div class="muted">No saved notes yet.</div>`;
}

async function addMemoryManual(e) {
  e.preventDefault();
  const text = document.getElementById("new-memory-text").value.trim();
  if (!text) return;
  await fetch("/api/memories/add", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text }),
  });
  document.getElementById("new-memory-text").value = "";
  loadMemoryView();
}

async function deleteMemoryItem(id) {
  await fetch("/api/memories/delete", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ id }),
  });
  loadMemoryView();
}

async function createNoteManual(e) {
  e.preventDefault();
  const title = document.getElementById("new-note-title").value.trim();
  const content = document.getElementById("new-note-content").value.trim();
  await fetch("/api/notes/add", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ title, content }),
  });
  document.getElementById("new-note-title").value = "";
  document.getElementById("new-note-content").value = "";
  loadMemoryView();
}

// ---------------------------------------------------------------------------
// Guided First-Run Onboarding Wizard
// ---------------------------------------------------------------------------
function openOnboarding() {
  const ov = appState.overview;
  if (ov?.hardware) {
    document.getElementById("wiz-hw-hint").innerText = ov.hardware.tier_summary || "";
    document.getElementById("wiz-local-model").value = ov.hardware.recommended_local_model || "qwen2.5:3b";
  }
  goWizardStep(1);
  document.getElementById("onboarding-modal").classList.add("open");
}

function closeOnboarding(markDone) {
  document.getElementById("onboarding-modal").classList.remove("open");
  if (markDone) {
    fetch("/api/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ onboarding_completed: true }),
    }).then(() => refreshOverview(false));
  }
}

function goWizardStep(step) {
  for (let i = 1; i <= 3; i++) {
    document.getElementById(`wiz-ind-${i}`).classList.toggle("active", i === step);
    document.getElementById(`wiz-pane-${i}`).classList.toggle("active", i === step);
  }
}

async function saveWizardPermissions() {
  const sysMetrics = document.getElementById("wiz-perm-metrics").checked;
  const fsRead = document.getElementById("wiz-perm-files").checked;
  const writeAndApps = document.getElementById("wiz-perm-write")?.checked;
  const wantHotkey = Boolean(document.getElementById("wiz-perm-hotkey")?.checked);
  const wantAdmin = document.getElementById("wiz-perm-admin").checked;

  await fetch("/api/permissions", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      system_metrics: sysMetrics,
      filesystem_read: fsRead,
      filesystem_write: Boolean(writeAndApps),
      app_launch: Boolean(writeAndApps),
      global_hotkey: wantHotkey,
    }),
  });
  await syncDesktopHotkey(wantHotkey, "Alt+Space");
  if (wantAdmin) {
    await fetch("/api/permissions/admin", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ reason: "Initial desktop setup authorization" }),
    });
  }
  goWizardStep(3);
}

async function finishOnboarding() {
  const user_name = document.getElementById("wiz-user-name").value.trim() || "User";
  const assistant_name = document.getElementById("wiz-assistant-name").value.trim() || "ATLAS";
  const local_model = document.getElementById("wiz-local-model").value.trim() || "qwen2.5:3b";
  const extra_api_provider = document.getElementById("wiz-api-provider").value;
  const apiKey = document.getElementById("wiz-api-key").value.trim();

  if (apiKey) {
    const keyMap = {
      groq: "GROQ_API_KEY",
      gemini: "GEMINI_API_KEY",
      openai: "OPENAI_API_KEY",
      anthropic: "ANTHROPIC_API_KEY",
    };
    const keyName = keyMap[extra_api_provider];
    if (keyName) {
      await fetch("/api/secrets", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ secrets: { [keyName]: apiKey } }),
      });
    }
  }

  await fetch("/api/settings", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      user_name,
      assistant_name,
      local_model,
      extra_api_provider,
      onboarding_completed: true,
    }),
  });

  document.getElementById("onboarding-modal").classList.remove("open");
  refreshOverview(false);
}

function escapeHtml(str) {
  return String(str || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function stripHtml(html) {
  const div = document.createElement("div");
  div.innerHTML = html;
  return div.textContent || div.innerText || "";
}

// ---------------------------------------------------------------------------
// Visual Data Charts, SVG Radial Gauges & Inline Chat Cards
// ---------------------------------------------------------------------------
function pctClass(pct) {
  if (pct >= 88) return "danger";
  if (pct >= 70) return "warn";
  return "ok";
}

function pctColor(pct) {
  if (pct >= 88) return "#b91c1c";
  if (pct >= 70) return "#b45309";
  return "#047857";
}

function renderMiniDonut(label, pct, subtext = "") {
  const safePct = Math.max(0, Math.min(100, Number(pct) || 0));
  const r = 31;
  const circ = 2 * Math.PI * r;
  const offset = circ - (safePct / 100) * circ;
  const cls = pctClass(safePct);
  return `
    <div class="donut-card">
      <div class="donut-wrap">
        <svg class="donut-svg" width="78" height="78" viewBox="0 0 78 78" aria-label="${escapeHtml(label)} ${safePct}%">
          <circle class="donut-track" cx="39" cy="39" r="${r}"></circle>
          <circle class="donut-arc ${cls}" cx="39" cy="39" r="${r}" stroke-dasharray="${circ.toFixed(1)}" stroke-dashoffset="${offset.toFixed(1)}"></circle>
        </svg>
        <div class="donut-center">${safePct}%</div>
      </div>
      <div class="donut-title">${escapeHtml(label)}</div>
      ${subtext ? `<div class="donut-sub">${escapeHtml(subtext)}</div>` : ""}
    </div>
  `;
}

function renderLiveSparklineChart(cpuHist, memHist) {
  const w = 440;
  const h = 88;
  const toPoints = (arr) => {
    const padded = arr.length >= 2 ? arr : [arr[0] || 0, arr[0] || 0];
    return padded.map((v, i) => {
      const x = (i / Math.max(1, padded.length - 1)) * w;
      const y = h - (Math.max(0, Math.min(100, v)) / 100) * (h - 10) - 5;
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    });
  };
  const cpuPts = toPoints(cpuHist);
  const memPts = toPoints(memHist);
  const curCpu = cpuHist.length ? cpuHist[cpuHist.length - 1] : 0;
  const curMem = memHist.length ? memHist[memHist.length - 1] : 0;

  return `
    <div class="sparkline-box">
      <div class="sparkline-head">
        <strong>Live Usage Timeline</strong>
        <div class="sparkline-legend">
          <span><span class="legend-dot" style="background:#18181b;"></span>CPU ${curCpu}%</span>
          <span><span class="legend-dot" style="background:#2563eb;"></span>Memory ${curMem}%</span>
        </div>
      </div>
      <svg class="sparkline-svg" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none">
        <line x1="0" y1="${h * 0.25}" x2="${w}" y2="${h * 0.25}" stroke="#e5e7eb" stroke-dasharray="3 3" />
        <line x1="0" y1="${h * 0.5}" x2="${w}" y2="${h * 0.5}" stroke="#e5e7eb" stroke-dasharray="3 3" />
        <line x1="0" y1="${h * 0.75}" x2="${w}" y2="${h * 0.75}" stroke="#e5e7eb" stroke-dasharray="3 3" />
        <polyline fill="none" stroke="#2563eb" stroke-width="2" points="${memPts.join(" ")}" />
        <polyline fill="none" stroke="#18181b" stroke-width="2.2" points="${cpuPts.join(" ")}" />
      </svg>
    </div>
  `;
}

async function grantMetricsQuick() {
  await fetch("/api/permissions", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ system_metrics: true }),
  });
  refreshOverview(false);
}

async function toggleTaskQuick(taskId, btn) {
  await fetch("/api/tasks/complete", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ id: taskId }),
  });
  if (btn) {
    btn.disabled = true;
    btn.innerText = "Completed";
  }
  refreshOverview(false);
}

function formatBytes(b) {
  if (b == null) return "";
  if (b < 1024) return `${b} B`;
  if (b < 1024 * 1024) return `${(b / 1024).toFixed(1)} KB`;
  return `${(b / (1024 * 1024)).toFixed(1)} MB`;
}

function buildChatVisualWidget(resp) {
  if (resp.permission_denied || resp.requires_permission) {
    return "";
  }

  const outputs = Array.isArray(resp.tool_outputs) ? resp.tool_outputs : [];
  if (!outputs.length) return "";

  const blocks = [];
  for (const item of outputs) {
    const tname = item.name;
    const d = item.data || {};

    if (tname === "get_pc_health" && d.cpu && d.memory) {
      const disk = (d.disks || [])[0];
      blocks.push(`
        <div class="visual-widget">
          <div class="visual-widget-head">
            <span>${escapeHtml(d.os || "Computer Health")}</span>
            <button class="text-btn" onclick="switchView('pc')">Open live monitor</button>
          </div>
          <div class="visual-mini-grid">
            ${renderMiniDonut("CPU", Math.round(d.cpu.percent || 0), `${d.cpu.cores_logical || 4} cores`)}
            ${renderMiniDonut("Memory", Math.round(d.memory.percent || 0), `${d.memory.used_gb} / ${d.memory.total_gb} GB`)}
            ${disk ? renderMiniDonut(`Drive ${disk.mount}`, Math.round(disk.percent || 0), `${disk.free_gb} GB free`) : ""}
            ${d.battery ? renderMiniDonut("Battery", Math.round(d.battery.percent || 0), d.battery.plugged ? "Plugged in" : "Battery") : ""}
          </div>
        </div>
      `);
    } else if (tname === "get_system_metrics" && "cpu_percent" in d) {
      const memPct = d.memory_total_mb ? Math.round((d.memory_used_mb / d.memory_total_mb) * 100) : 0;
      blocks.push(`
        <div class="visual-widget">
          <div class="visual-widget-head">
            <span>System Snapshot</span>
            <button class="text-btn" onclick="switchView('pc')">Live view</button>
          </div>
          <div class="visual-mini-grid">
            ${renderMiniDonut("CPU", Math.round(d.cpu_percent || 0), "Active load")}
            ${renderMiniDonut("Memory", memPct, `${(d.memory_used_mb / 1024).toFixed(1)} / ${(d.memory_total_mb / 1024).toFixed(1)} GB`)}
          </div>
        </div>
      `);
    } else if (tname === "get_daily_briefing") {
      const tasks = d.pending_tasks || [];
      const events = d.today_events || [];
      blocks.push(`
        <div class="visual-widget">
          <div class="visual-widget-head"><span>Daily Summary</span><button class="text-btn" onclick="switchView('tasks')">Open schedule</button></div>
          <div class="kpi-triple">
            <div class="kpi"><div class="kpi-val">${d.today_events_count ?? events.length}</div><div class="kpi-lbl">Events</div></div>
            <div class="kpi"><div class="kpi-val">${d.pending_tasks_count || 0}</div><div class="kpi-lbl">Tasks</div></div>
            <div class="kpi"><div class="kpi-val">${(d.upcoming_reminders || []).length}</div><div class="kpi-lbl">Reminders</div></div>
          </div>
          ${events.slice(0, 3).map((ev) => `
            <div class="row-item" style="margin-bottom:6px;">
              <span>${escapeHtml(ev.title)}</span>
              <span class="tag">${escapeHtml(formatShortTime(ev.start_at))}</span>
            </div>
          `).join("")}
          ${tasks.slice(0, 4).map((t) => `
            <div class="row-item" style="margin-bottom:6px;">
              <span>${escapeHtml(t.title)}</span>
              <button class="btn btn-secondary btn-sm" onclick="toggleTaskQuick('${t.id}', this)">Mark done</button>
            </div>
          `).join("")}
        </div>
      `);
    } else if (tname === "list_calendar_events" && Array.isArray(d.events)) {
      blocks.push(`
        <div class="visual-widget">
          <div class="visual-widget-head">
            <span>Schedule (${d.count ?? d.events.length})</span>
            <button class="text-btn" onclick="switchView('tasks')">Open Schedule</button>
          </div>
          <div class="clean-list">
            ${d.events.length
              ? d.events.slice(0, 6).map((ev) => `
                <div class="row-item">
                  <div>
                    <strong>${escapeHtml(ev.title)}</strong>
                    <div class="muted">${escapeHtml(formatShortTime(ev.start_at))}${ev.location ? " • " + escapeHtml(ev.location) : ""}</div>
                  </div>
                  <span class="tag">${ev.source === "google" ? "Google" : "Local"}</span>
                </div>
              `).join("")
              : `<div class="muted">No events found for this range.</div>`}
          </div>
        </div>
      `);
    } else if (tname === "create_calendar_event" && d.title) {
      blocks.push(`
        <div class="visual-widget">
          <div class="visual-widget-head">
            <span>Event Scheduled</span>
            <span class="tag ok">${d.synced_google ? "Google Synced" : "Local Calendar"}</span>
          </div>
          <div class="row-item">
            <div>
              <strong>${escapeHtml(d.title)}</strong>
              <div class="muted">${escapeHtml(formatShortTime(d.start_at))}${d.location ? " • " + escapeHtml(d.location) : ""}</div>
            </div>
            <button class="text-btn" onclick="switchView('tasks')">View all</button>
          </div>
        </div>
      `);
    } else if (tname === "delete_calendar_event" && d.event_id) {
      blocks.push(`
        <div class="visual-widget">
          <div class="visual-widget-head">
            <span>Event Removed</span>
            <span class="tag warn">Irreversible Gate Approved</span>
          </div>
          <div class="row-item"><span>Event ID <code>${escapeHtml(d.event_id)}</code> removed.</span></div>
        </div>
      `);
    } else if (tname === "list_tasks" && Array.isArray(d.tasks)) {
      blocks.push(`
        <div class="visual-widget">
          <div class="visual-widget-head"><span>Tasks (${d.tasks.length})</span><button class="text-btn" onclick="switchView('tasks')">Open Tasks</button></div>
          <div class="clean-list">
            ${d.tasks.slice(0, 5).map((t) => `
              <div class="row-item">
                <span>${escapeHtml(t.title)}</span>
                ${t.status !== "completed" ? `<button class="btn btn-secondary btn-sm" onclick="toggleTaskQuick('${t.id}', this)">Done</button>` : `<span class="tag ok">Done</span>`}
              </div>
            `).join("")}
          </div>
        </div>
      `);
    } else if (tname === "list_emails" && Array.isArray(d.messages)) {
      blocks.push(`
        <div class="visual-widget">
          <div class="visual-widget-head"><span>Inbox (${d.messages.length})</span></div>
          <div class="clean-list">
            ${d.messages.slice(0, 5).map((m) => `
              <div class="visual-email-item">
                <div><strong>${escapeHtml(m.subject)}</strong></div>
                <div class="muted">${escapeHtml(m.from)}</div>
                <div>${escapeHtml(m.snippet)}</div>
              </div>
            `).join("")}
          </div>
        </div>
      `);
    } else if (tname === "web_search" && Array.isArray(d)) {
      blocks.push(`
        <div class="visual-widget">
          <div class="visual-widget-head"><span>Web Sources</span></div>
          <div class="clean-list">
            ${d.slice(0, 4).map((r) => `
              <div class="visual-search-item">
                <a href="${escapeHtml(r.url)}" target="_blank" rel="noopener">${escapeHtml(r.title || r.url)}</a>
                <div class="muted">${escapeHtml(r.snippet || "")}</div>
              </div>
            `).join("")}
          </div>
        </div>
      `);
    } else if (tname === "search_pc_files" && Array.isArray(d.results)) {
      blocks.push(`
        <div class="visual-widget">
          <div class="visual-widget-head">
            <span>Found ${d.count} matching item(s)</span>
            <span class="tag ok">Read-Only Gate</span>
          </div>
          <div class="clean-list">
            ${d.results.length
              ? d.results.slice(0, 10).map((f) => `
                <div class="row-item">
                  <div>
                    <strong>${escapeHtml(f.name)}</strong>
                    <div class="muted"><code>${escapeHtml(f.folder)}</code></div>
                  </div>
                  <span class="tag">${f.type === "folder" ? "Folder" : formatBytes(f.size_bytes)}</span>
                </div>
              `).join("")
              : `<div class="muted">No files matched "${escapeHtml(d.query)}" in your approved folders.</div>`}
          </div>
        </div>
      `);
    } else if (tname === "create_folder" && d.path) {
      blocks.push(`
        <div class="visual-widget">
          <div class="visual-widget-head">
            <span>Folder Ready</span>
            <span class="tag">Reversible Gate</span>
          </div>
          <div class="row-item">
            <div><strong>${escapeHtml(d.name)}</strong><div class="muted"><code>${escapeHtml(d.path)}</code></div></div>
            <span class="tag ok">${d.already_existed ? "Exists" : "Created"}</span>
          </div>
        </div>
      `);
    } else if (tname === "delete_file" && d.deleted_path) {
      const recycled = d.deletion_mode === "recycle_bin";
      blocks.push(`
        <div class="visual-widget">
          <div class="visual-widget-head">
            <span>${recycled ? "Moved to Recycle Bin" : "File Deleted"}</span>
            <span class="tag warn">Irreversible Gate Approved</span>
          </div>
          <div class="row-item">
            <div><strong>${escapeHtml(d.name)}</strong><div class="muted"><code>${escapeHtml(d.deleted_path)}</code></div></div>
            <span class="tag">${formatBytes(d.size_bytes)}</span>
          </div>
        </div>
      `);
    } else if (tname === "open_application" && d.app) {
      blocks.push(`
        <div class="visual-widget">
          <div class="visual-widget-head">
            <span>Application Launched</span>
            <span class="tag ok">App Launch Gate</span>
          </div>
          <div class="row-item">
            <div><strong>${escapeHtml(d.app)}</strong><div class="muted"><code>${escapeHtml(d.target)}</code></div></div>
            <span class="tag ok">Opened</span>
          </div>
        </div>
      `);
    } else if (tname === "list_smart_devices" && Array.isArray(d.devices)) {
      blocks.push(`
        <div class="visual-widget">
          <div class="visual-widget-head">
            <span>Smart Home Devices (${d.devices.length})</span>
            <button class="text-btn" onclick="switchView('smarthome')">Open Smart Home</button>
          </div>
          <div class="clean-list">
            ${d.devices.map((dev) => `
              <div class="row-item">
                <div>
                  <strong>${escapeHtml(dev.name)}</strong>
                  <div class="muted">${escapeHtml(dev.room || "")} &bull; ${escapeHtml(dev.brand || dev.category)}</div>
                </div>
                <span class="tag ${dev.is_on ? "ok" : ""}">${dev.is_on ? "ON" : "OFF"}${dev.category === "light" && dev.is_on ? ` • ${dev.brightness}%` : ""}${dev.category === "fan" && dev.is_on ? ` • ${dev.speed}%` : ""}</span>
              </div>
            `).join("")}
          </div>
        </div>
      `);
    } else if ((tname === "control_smart_light" || tname === "control_smart_fan" || tname === "control_smart_switch") && (d.name || d.target)) {
      const title = d.name || "All Devices";
      const extra = d.brightness ? `${d.brightness}%${d.color ? " • " + d.color : ""}` : (d.speed ? `Speed ${d.speed}%` : "");
      blocks.push(`
        <div class="visual-widget">
          <div class="visual-widget-head">
            <span>Smart Home Updated</span>
            <span class="tag ${d.is_on ? "ok" : ""}">${escapeHtml(d.transport || "ok")}</span>
          </div>
          <div class="row-item">
            <div>
              <strong>${escapeHtml(title)}</strong>
              <div class="muted">${escapeHtml(d.room || "")}${extra ? " &bull; " + escapeHtml(extra) : ""}</div>
            </div>
            <span class="tag ${d.is_on ? "ok" : ""}">${d.is_on ? "ON" : "OFF"}</span>
          </div>
        </div>
      `);
    } else if (tname === "desktop_observe") {
      const imgHtml = d.preview_image
        ? `<img src="${d.preview_image}" alt="Captured Desktop Frame" style="width:100%; border-radius:6px; border:1px solid var(--border); margin-top:6px;">`
        : `<div class="muted">${escapeHtml(d.output || "Desktop frame observed.")}</div>`;
      blocks.push(`
        <div class="visual-widget">
          <div class="visual-widget-head">
            <span>DeskDive Screen Capture</span>
            <span class="tag ok">DeskDive MCP</span>
          </div>
          ${imgHtml}
        </div>
      `);
    } else if (tname === "deskdive_run_task" || tname === "desktop_smart_click" || tname === "desktop_act" || tname === "overlay_annotate" || tname === "session_stop") {
      blocks.push(`
        <div class="visual-widget">
          <div class="visual-widget-head">
            <span>DeskDive Action Complete</span>
            <span class="tag ok">${escapeHtml(tname)}</span>
          </div>
          <div class="muted">${escapeHtml(d.output || d.goal || JSON.stringify(d))}</div>
        </div>
      `);
    }
  }
  return blocks.join("");
}

// ---------------------------------------------------------------------------
// Smart Home View Controller (Havells Glamax / Tuya / Local Wi-Fi Bulbs & Fans)
// ---------------------------------------------------------------------------
function promptEnableSmartHome() {
  openDesktopPermissionPrompt(
    "Enable Smart Home Control",
    "Allow ATLAS to view status and turn Wi-Fi smart bulbs (Havells/Tuya), ceiling fans, and smart plugs ON or OFF.",
    async (approved) => {
      if (!approved) return;
      await fetch("/api/permissions", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ smarthome_control: true }),
      });
      await refreshOverview(false);
      loadSmartHomeView();
    }
  );
}

async function loadSmartHomeView() {
  const res = await fetch("/api/smarthome");
  const data = await res.json();
  const devices = data.devices || [];
  const permitted = Boolean(data.permitted);

  const banner = document.getElementById("sh-perm-banner");
  if (banner) banner.style.display = permitted ? "none" : "flex";

  const badge = document.getElementById("tuya-conn-badge");
  if (badge) {
    const hasReal = devices.some((d) => d.driver && d.driver !== "simulator");
    badge.className = data.tuya_configured || hasReal ? "tag ok" : "tag";
    badge.innerText = data.tuya_configured ? "Tuya Linked" : (hasReal ? "Wi-Fi LAN Active" : "Demo Mode");
  }

  const grid = document.getElementById("smarthome-devices-grid");
  if (!grid) return;
  grid.innerHTML = devices.length
    ? devices.map((dev) => {
      const drvLabel = dev.driver === "tuya_lan" ? "Wi-Fi LAN" : (dev.driver === "tuya_cloud" ? "Tuya Cloud" : "Simulated");
      const sliderHtml = dev.category === "light"
        ? `
          <div style="margin-top:8px;">
            <div class="ram-fit-labels"><span>Brightness</span><span>${dev.brightness || 80}%</span></div>
            <input type="range" min="5" max="100" value="${dev.brightness || 80}" onchange="controlSmartDevice('${escapeHtml(dev.id)}', 'light', 'on', Number(this.value))">
            <div class="btn-group" style="margin-top:6px;">
              ${["warm white", "cool white", "red", "blue", "green", "purple"].map((col) => `
                <button type="button" class="btn btn-ghost btn-sm" style="padding:3px 7px; font-size:11px;" onclick="controlSmartDevice('${escapeHtml(dev.id)}', 'light', 'on', null, '${col}')">${escapeHtml(col)}</button>
              `).join("")}
            </div>
          </div>
        `
        : (dev.category === "fan"
          ? `
            <div style="margin-top:8px;">
              <div class="ram-fit-labels"><span>Fan Speed</span><span>${dev.speed || 60}%</span></div>
              <input type="range" min="10" max="100" value="${dev.speed || 60}" onchange="controlSmartDevice('${escapeHtml(dev.id)}', 'fan', 'on', Number(this.value))">
            </div>
          `
          : "");
      return `
        <div class="mini-card">
          <div class="mini-card-head">
            <div>
              <strong>${escapeHtml(dev.name)}</strong>
              <div class="muted">${escapeHtml(dev.room || "Home")} &bull; ${escapeHtml(dev.brand || dev.category)}</div>
            </div>
            <label class="switch">
              <input type="checkbox" ${dev.is_on ? "checked" : ""} onchange="controlSmartDevice('${escapeHtml(dev.id)}', '${escapeHtml(dev.category)}', this.checked ? 'on' : 'off')">
              <span class="slider"></span>
            </label>
          </div>
          ${sliderHtml}
          <div class="btn-group" style="margin-top:8px; justify-content:space-between; align-items:center;">
            <span class="tag ${dev.driver !== "simulator" ? "ok" : ""}">${drvLabel}</span>
            <button type="button" class="btn btn-ghost btn-sm" onclick="removeSmartHomeDevice('${escapeHtml(dev.id)}')">Remove</button>
          </div>
        </div>
      `;
    }).join("")
    : `<div class="muted">No smart devices paired yet. Sync Smart Life or add one below.</div>`;
}

async function controlSmartDevice(deviceId, category, state, level = null, color = "") {
  const payload = { id: deviceId, category, state };
  if (category === "light" && level !== null) payload.brightness = level;
  if (category === "light" && color) payload.color = color;
  if (category === "fan" && level !== null) payload.speed = level;

  const res = await fetch("/api/smarthome/control", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (res.status === 403) {
    promptEnableSmartHome();
    loadSmartHomeView();
    return;
  }
  loadSmartHomeView();
}

async function saveAndSyncTuya() {
  const fb = document.getElementById("smarthome-sync-feedback");
  const access_id = document.getElementById("tuya-access-id").value.trim();
  const access_secret = document.getElementById("tuya-access-secret").value.trim();
  const uid = document.getElementById("tuya-user-uid").value.trim();
  const region = document.getElementById("tuya-region").value;

  const secrets = { TUYA_REGION: region };
  if (access_id) secrets.TUYA_ACCESS_ID = access_id;
  if (access_secret) secrets.TUYA_ACCESS_SECRET = access_secret;
  if (uid) secrets.TUYA_USER_UID = uid;

  await fetch("/api/secrets", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ secrets }),
  });
  if (fb) fb.innerText = "Scanning Wi-Fi LAN & syncing Smart Life devices...";
  await syncSmartHomeDevices();
}

async function syncSmartHomeDevices() {
  const fb = document.getElementById("smarthome-sync-feedback");
  if (fb) fb.innerText = "Scanning local Wi-Fi and syncing Tuya devices...";
  const res = await fetch("/api/smarthome/sync", { method: "POST", body: "{}" });
  const data = await res.json();
  if (fb) {
    fb.innerText = data.ok
      ? `Sync complete: ${data.synced_cloud || 0} Smart Life device(s), ${data.lan_discovered || 0} found on local Wi-Fi.`
      : (data.error || "Could not complete device sync.");
  }
  loadSmartHomeView();
}

async function addSmartHomeDevice(e) {
  e.preventDefault();
  const payload = {
    name: document.getElementById("sh-add-name").value.trim(),
    room: document.getElementById("sh-add-room").value.trim() || "Home",
    category: document.getElementById("sh-add-cat").value,
    tuya_id: document.getElementById("sh-add-id").value.trim(),
    ip: document.getElementById("sh-add-ip").value.trim(),
    local_key: document.getElementById("sh-add-key").value.trim(),
  };
  await fetch("/api/smarthome/device/add", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  document.getElementById("sh-add-name").value = "";
  document.getElementById("sh-add-id").value = "";
  document.getElementById("sh-add-ip").value = "";
  document.getElementById("sh-add-key").value = "";
  loadSmartHomeView();
}

async function removeSmartHomeDevice(id) {
  await fetch("/api/smarthome/device/delete", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ id }),
  });
  loadSmartHomeView();
}
