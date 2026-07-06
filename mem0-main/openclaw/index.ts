export type OpenClawdConfig = {
  apiUrl?: string;
  graphUrl?: string;
  userId?: string;
  vault?: string;
};

export function resolveOpenClawdConfig(config: OpenClawdConfig = {}) {
  return {
    apiUrl: config.apiUrl || "http://localhost:8765",
    graphUrl: config.graphUrl || "http://localhost:8787/api/graph",
    userId: config.userId || "clawd",
    vault: config.vault || "MemeBRain/vault",
  };
}

export function openMemoryMcpUrl(config: OpenClawdConfig = {}, client = "openmemory") {
  const resolved = resolveOpenClawdConfig(config);
  return `${resolved.apiUrl.replace(/\/+$/, "")}/mcp/${client}/sse/${resolved.userId}`;
}

