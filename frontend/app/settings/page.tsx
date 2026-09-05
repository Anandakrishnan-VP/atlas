/**
 * ATLAS — Settings / Connections Page Component
 * Phase: 0
 * Role: Connection dashboard rendering status for Gmail, SmartHome, Browser, and System
 * Depends on: React, ConnectionCard
 */

"use client";

import React, { useState, useEffect } from "react";
import { ConnectionCard } from "../../components/ConnectionCard";

const SERVICES = ["Gmail", "SmartHome", "Browser", "System"];

export default function SettingsPage() {
  const [connectionStatus, setConnectionStatus] = useState<Record<string, "connected" | "disconnected">>({
    Gmail: "disconnected",
    SmartHome: "disconnected",
    Browser: "disconnected",
    System: "disconnected",
  });

  useEffect(() => {
    // Fetch initial status via Electron IPC / backend token check
    fetchConnectionStatus();
  }, []);

  const fetchConnectionStatus = async () => {
    try {
      if (typeof window !== "undefined" && (window as any).electronAPI) {
        const statuses = await (window as any).electronAPI.getServicesStatus(SERVICES);
        setConnectionStatus(statuses);
      }
    } catch (err) {
      console.error("Failed to fetch connection status:", err);
    }
  };

  const handleConnect = async (service: string) => {
    try {
      if (typeof window !== "undefined" && (window as any).electronAPI) {
        await (window as any).electronAPI.startOAuthFlow(service);
        await fetchConnectionStatus();
      } else {
        // Fallback state update for dev/mock mode
        setConnectionStatus((prev) => ({ ...prev, [service]: "connected" }));
      }
    } catch (err) {
      console.error(`Connect failed for ${service}:`, err);
    }
  };

  const handleDisconnect = async (service: string) => {
    try {
      if (typeof window !== "undefined" && (window as any).electronAPI) {
        await (window as any).electronAPI.revokeToken(service);
        await fetchConnectionStatus();
      } else {
        // Fallback state update for dev/mock mode
        setConnectionStatus((prev) => ({ ...prev, [service]: "disconnected" }));
      }
    } catch (err) {
      console.error(`Disconnect failed for ${service}:`, err);
    }
  };

  return (
    <div style={{ maxWidth: "600px", margin: "0 auto", padding: "24px" }}>
      <h1 style={{ color: "#f0f6fc", marginBottom: "8px" }}>Connections & Services</h1>
      <p style={{ color: "#8b949e", marginBottom: "24px", fontSize: "14px" }}>
        Manage secure authentication tokens stored in your native OS Keyring.
      </p>

      {SERVICES.map((service) => (
        <ConnectionCard
          key={service}
          name={service}
          status={connectionStatus[service] || "disconnected"}
          onConnect={() => handleConnect(service)}
          onDisconnect={() => handleDisconnect(service)}
        />
      ))}
    </div>
  );
}
