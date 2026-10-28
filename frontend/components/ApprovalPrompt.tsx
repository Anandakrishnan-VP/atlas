/**
 * ATLAS — ApprovalPrompt Component
 * Phase: 3
 * Role: Renders human-readable approval dialog for irreversible actions before tool execution
 * Depends on: React
 */

import React from "react";

export interface ApprovalPromptProps {
  toolName: string;
  args: Record<string, unknown>;
  onApprove: () => void;
  onDeny: () => void;
}

export const ApprovalPrompt: React.FC<ApprovalPromptProps> = ({
  toolName,
  args,
  onApprove,
  onDeny,
}) => {
  // Format human-readable description instead of displaying raw JSON
  const formatActionDescription = (name: string, parameters: Record<string, unknown>): string => {
    switch (name) {
      case "execute_command":
      case "run_terminal_command":
        return `Execute system command: "${parameters.command || parameters.cmd || ""}"`;
      case "send_email":
        return `Send approved Gmail draft [ID: ${parameters.draft_id || "unknown"}]${parameters.to ? ` to ${parameters.to}` : ""}${parameters.subject ? ` ("${parameters.subject}")` : ""}`;
      case "set_device_state":
        return `Change device "${parameters.entity_id || parameters.device || ""}" to state "${parameters.state || ""}"`;
      case "_test_irreversible_action":
        return `Execute test irreversible verification action with args: ${Object.entries(parameters).map(([k, v]) => `${k}=${v}`).join(", ") || "none"}`;
      default:
        // Format parameters nicely in human terms
        const paramsList = Object.entries(parameters)
          .map(([k, v]) => `${k}: ${v}`)
          .join(", ");
        return `Execute sensitive action '${name}' (${paramsList || "no parameters"})`;
    }
  };

  return (
    <div
      style={{
        position: "fixed",
        top: 0,
        left: 0,
        right: 0,
        bottom: 0,
        backgroundColor: "rgba(0, 0, 0, 0.75)",
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        zIndex: 9999,
      }}
    >
      <div
        style={{
          backgroundColor: "#161b22",
          border: "1px solid #f85149",
          borderRadius: "12px",
          padding: "24px",
          maxWidth: "520px",
          width: "90%",
          boxShadow: "0 8px 24px rgba(0, 0, 0, 0.5)",
          color: "#c9d1d9",
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: "10px", marginBottom: "16px" }}>
          <span
            style={{
              display: "inline-block",
              width: "12px",
              height: "12px",
              borderRadius: "50%",
              backgroundColor: "#f85149",
            }}
          />
          <h2 style={{ margin: 0, fontSize: "18px", color: "#f0f6fc" }}>
            Action Approval Required
          </h2>
        </div>

        <p style={{ margin: "0 0 16px 0", fontSize: "14px", lineHeight: "1.5", color: "#8b949e" }}>
          ATLAS is requesting permission to execute an action classified as <strong>irreversible</strong>:
        </p>

        <div
          style={{
            backgroundColor: "#0d1117",
            border: "1px solid #30363d",
            borderRadius: "6px",
            padding: "12px 16px",
            marginBottom: "20px",
            fontFamily: "monospace",
            fontSize: "13px",
            color: "#58a6ff",
            wordBreak: "break-word",
          }}
        >
          {formatActionDescription(toolName, args)}
        </div>

        <div style={{ display: "flex", justifyContent: "flex-end", gap: "12px" }}>
          <button
            onClick={onDeny}
            style={{
              padding: "8px 18px",
              borderRadius: "6px",
              border: "1px solid #30363d",
              backgroundColor: "#21262d",
              color: "#c9d1d9",
              fontSize: "13px",
              fontWeight: 600,
              cursor: "pointer",
            }}
          >
            Deny
          </button>
          <button
            onClick={onApprove}
            style={{
              padding: "8px 18px",
              borderRadius: "6px",
              border: "1px solid #f85149",
              backgroundColor: "#da3633",
              color: "#ffffff",
              fontSize: "13px",
              fontWeight: 600,
              cursor: "pointer",
            }}
          >
            Approve & Execute
          </button>
        </div>
      </div>
    </div>
  );
};
