/**
 * ATLAS — ConnectionCard Component
 * Phase: 0
 * Role: Renders individual service connection status and connect/disconnect affordances
 * Depends on: React
 */

import React from "react";

export interface ConnectionCardProps {
  name: string;
  status: "connected" | "disconnected";
  onConnect: () => void;
  onDisconnect: () => void;
}

export const ConnectionCard: React.FC<ConnectionCardProps> = ({
  name,
  status,
  onConnect,
  onDisconnect,
}) => {
  const isConnected = status === "connected";

  return (
    <div
      style={{
        border: "1px solid #30363d",
        borderRadius: "8px",
        padding: "16px",
        backgroundColor: "#0d1117",
        color: "#c9d1d9",
        display: "flex",
        justifyContent: "space-between",
        alignItems: "center",
        marginBottom: "12px",
      }}
    >
      <div>
        <h3 style={{ margin: "0 0 4px 0", fontSize: "16px", color: "#f0f6fc" }}>
          {name}
        </h3>
        <div style={{ display: "flex", alignItems: "center", gap: "6px" }}>
          <span
            style={{
              width: "8px",
              height: "8px",
              borderRadius: "50%",
              backgroundColor: isConnected ? "#238636" : "#8b949e",
              display: "inline-block",
            }}
          />
          <span style={{ fontSize: "13px", color: "#8b949e" }}>
            {isConnected ? "Connected" : "Not Connected"}
          </span>
        </div>
      </div>

      <button
        onClick={isConnected ? onDisconnect : onConnect}
        style={{
          padding: "6px 14px",
          borderRadius: "6px",
          border: "1px solid",
          borderColor: isConnected ? "#f85149" : "#238636",
          backgroundColor: isConnected ? "transparent" : "#238636",
          color: isConnected ? "#f85149" : "#ffffff",
          fontSize: "13px",
          fontWeight: 600,
          cursor: "pointer",
        }}
      >
        {isConnected ? "Disconnect" : "Connect"}
      </button>
    </div>
  );
};
