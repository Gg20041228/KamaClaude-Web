import { FormEvent, KeyboardEvent, useCallback, useEffect, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";

type Session = {
  id: string;
  title: string;
  status: string;
  updated_at: string;
  run_ids: string[];
  workspace_path: string;
};

type CoreEvent = Record<string, unknown> & { type: string; run_id?: string; ts?: string };
type TimelineItem =
  | { kind: "user"; id: string; content: string }
  | { kind: "assistant"; id: string; runId?: string; content: string; streaming: boolean; final?: boolean }
  | { kind: "tool"; id: string; name: string; params: Record<string, unknown>; output?: string; error?: string; elapsed?: number }
  | { kind: "permission"; id: string; toolUseId: string; name: string; preview: string; resolved?: string }
  | { kind: "status"; id: string; text: string; tone?: "ok" | "bad" };

type Pending = { resolve: (value: Record<string, unknown>) => void; reject: (error: Error) => void };

const commandId = () => crypto.randomUUID();
const shortTime = (value: string) => new Intl.DateTimeFormat("zh-CN", { month: "short", day: "numeric" }).format(new Date(value));
const workspaceName = (path: string) => path.replace(/\/+$/, "").split("/").pop() || path;

const latestAssistantIndex = (items: TimelineItem[], runId: string) => {
  for (let index = items.length - 1; index >= 0; index -= 1) {
    const item = items[index];
    if (item.kind === "assistant" && item.runId === runId) return index;
  }
  return -1;
};

const historyToTimeline = (history: Array<{ role: string; content: unknown }>) => {
  const items: TimelineItem[] = [];
  const tools = new Map<string, number>();

  const appendAssistantText = (text: string, index: number) => {
    if (!text) return;
    const previous = items.at(-1);
    if (previous?.kind === "assistant") {
      previous.content += text;
      return;
    }
    items.push({ kind: "assistant", id: `history-assistant-${index}-${items.length}`, content: text, streaming: false });
  };

  history.forEach((message, messageIndex) => {
    if (typeof message.content === "string") {
      if (message.role === "user") {
        items.push({ kind: "user", id: `history-user-${messageIndex}`, content: message.content });
      } else {
        appendAssistantText(message.content, messageIndex);
      }
      return;
    }
    if (!Array.isArray(message.content)) return;

    for (const rawBlock of message.content) {
      if (typeof rawBlock !== "object" || rawBlock === null || !("type" in rawBlock)) continue;
      const block = rawBlock as Record<string, unknown>;
      if (message.role === "assistant" && block.type === "text") {
        appendAssistantText(String(block.text ?? ""), messageIndex);
      } else if (message.role === "assistant" && block.type === "tool_use") {
        const id = String(block.id ?? commandId());
        tools.set(id, items.length);
        items.push({
          kind: "tool",
          id,
          name: String(block.name ?? "tool"),
          params: (block.input as Record<string, unknown>) ?? {},
        });
      } else if (message.role === "user" && block.type === "tool_result") {
        const id = String(block.tool_use_id ?? "");
        const toolIndex = tools.get(id);
        const tool = toolIndex === undefined ? undefined : items[toolIndex];
        if (toolIndex !== undefined && tool?.kind === "tool") {
          const result = String(block.content ?? "");
          items[toolIndex] = block.is_error
            ? { ...tool, error: result }
            : { ...tool, output: result };
        }
      }
    }
  });

  let finalAssistantIndex = -1;
  for (let index = items.length - 1; index >= 0; index -= 1) {
    if (items[index].kind === "assistant") {
      finalAssistantIndex = index;
      break;
    }
  }
  if (finalAssistantIndex >= 0) {
    const item = items[finalAssistantIndex];
    if (item.kind === "assistant") items[finalAssistantIndex] = { ...item, final: true };
  }
  return items;
};

function App() {
  const [connected, setConnected] = useState(false);
  const [sessions, setSessions] = useState<Session[]>([]);
  const [activeSession, setActiveSession] = useState<string | null>(null);
  const [timeline, setTimeline] = useState<TimelineItem[]>([]);
  const [input, setInput] = useState("");
  const [running, setRunning] = useState(false);
  const [contextPct, setContextPct] = useState(0);
  const [model, setModel] = useState("Waiting for Core");
  const [workspaceDialog, setWorkspaceDialog] = useState(false);
  const [workspaceInput, setWorkspaceInput] = useState("");
  const [workspaceError, setWorkspaceError] = useState("");
  const [openingWorkspace, setOpeningWorkspace] = useState(false);
  const socketRef = useRef<WebSocket | null>(null);
  const pendingRef = useRef(new Map<string, Pending>());
  const conversationRef = useRef<HTMLElement | null>(null);
  const bottomRef = useRef<HTMLDivElement | null>(null);
  const followOutputRef = useRef(true);
  const [showLatest, setShowLatest] = useState(false);
  const [showTop, setShowTop] = useState(false);
  const recentWorkspaces = Array.from(
    new Map(
      sessions
        .filter((session) => Boolean(session.workspace_path))
        .map((session) => [session.workspace_path, session] as const),
    ).values(),
  ).slice(0, 5);

  const sendCommand = useCallback((method: string, params: Record<string, unknown> = {}) => {
    return new Promise<Record<string, unknown>>((resolve, reject) => {
      const socket = socketRef.current;
      if (!socket || socket.readyState !== WebSocket.OPEN) {
        reject(new Error("Core connection is not ready"));
        return;
      }
      const id = commandId();
      pendingRef.current.set(id, { resolve, reject });
      socket.send(JSON.stringify({ kind: "command", id, method, params }));
    });
  }, []);

  const refreshSessions = useCallback(async () => {
    try {
      const result = await sendCommand("session.list");
      setSessions((result.sessions as Session[]) ?? []);
    } catch {
      // Connection status already communicates the failure.
    }
  }, [sendCommand]);

  const handleEvent = useCallback((event: CoreEvent) => {
    const type = event.type;
    if (type === "session.message_received") {
      setTimeline((items) => [...items, { kind: "user", id: commandId(), content: String(event.content ?? "") }]);
    } else if (type === "run.started") {
      setRunning(true);
      setTimeline((items) => [...items, {
        kind: "assistant", id: `answer-${event.run_id}-0`, runId: String(event.run_id), content: "", streaming: true,
      }]);
    } else if (type === "llm.token") {
      const runId = String(event.run_id ?? "");
      setTimeline((items) => {
        const index = latestAssistantIndex(items, runId);
        if (index < 0) return [...items, {
          kind: "assistant", id: `answer-${runId}-${commandId()}`, runId,
          content: String(event.token ?? ""), streaming: true,
        }];
        return items.map((item, itemIndex) => itemIndex === index && item.kind === "assistant"
          ? { ...item, content: item.content + String(event.token ?? ""), streaming: true }
          : item);
      });
    } else if (type === "llm.model_selected") {
      setModel(String(event.model ?? "Unknown model"));
      const runId = String(event.run_id ?? "");
      setTimeline((items) => {
        const index = latestAssistantIndex(items, runId);
        if (index === items.length - 1) return items;
        return [...items, {
          kind: "assistant", id: `answer-${runId}-${commandId()}`, runId, content: "", streaming: true,
        }];
      });
    } else if (type === "llm.usage") {
      setContextPct(Math.round(Number(event.context_pct ?? 0) * 100));
    } else if (type === "tool.call_started") {
      const runId = String(event.run_id ?? "");
      setTimeline((items) => {
        const index = latestAssistantIndex(items, runId);
        const next = [...items];
        const assistant = index >= 0 ? next[index] : undefined;
        if (assistant?.kind === "assistant") {
          if (assistant.content) next[index] = { ...assistant, streaming: false };
          else next.splice(index, 1);
        }
        return [...next, {
          kind: "tool", id: String(event.tool_use_id), name: String(event.tool_name),
          params: (event.params as Record<string, unknown>) ?? {},
        }];
      });
    } else if (type === "tool.call_finished") {
      setTimeline((items) => items.map((item) => item.kind === "tool" && item.id === event.tool_use_id
        ? { ...item, output: String(event.output ?? ""), elapsed: Number(event.elapsed_ms ?? 0) }
        : item));
    } else if (type === "tool.call_failed") {
      setTimeline((items) => items.map((item) => item.kind === "tool" && item.id === event.tool_use_id
        ? { ...item, error: String(event.error_message ?? "Tool failed"), elapsed: Number(event.elapsed_ms ?? 0) }
        : item));
    } else if (type === "permission.requested") {
      setTimeline((items) => [...items, {
        kind: "permission", id: `permission-${event.tool_use_id}`, toolUseId: String(event.tool_use_id),
        name: String(event.tool_name), preview: String(event.param_preview ?? ""),
      }]);
    } else if (type === "permission.granted" || type === "permission.denied") {
      setTimeline((items) => items.map((item) => item.kind === "permission" && item.toolUseId === event.tool_use_id
        ? { ...item, resolved: String(event.decision) }
        : item));
    } else if (type === "context.compacted") {
      setTimeline((items) => [...items, { kind: "status", id: commandId(), text: `Context compressed · ${event.original_tokens} → ${event.summary_tokens} tokens`, tone: "ok" }]);
    } else if (type === "subagent.started") {
      setTimeline((items) => [...items, { kind: "status", id: `sub-${event.run_id}`, text: `Sub-agent started · ${event.description}` }]);
    } else if (type === "subagent.finished") {
      setTimeline((items) => [...items, { kind: "status", id: commandId(), text: `Sub-agent ${event.status}`, tone: event.status === "success" ? "ok" : "bad" }]);
    } else if (type === "run.finished") {
      setRunning(false);
      const runId = String(event.run_id ?? "");
      setTimeline((items) => {
        const finalIndex = latestAssistantIndex(items, runId);
        return items.map((item, index) => item.kind === "assistant" && item.runId === runId
          ? { ...item, streaming: false, final: index === finalIndex }
          : item);
      });
      void refreshSessions();
    }
  }, [refreshSessions]);

  useEffect(() => {
    let retry: number | undefined;
    let disposed = false;
    const connect = () => {
      const protocol = location.protocol === "https:" ? "wss" : "ws";
      const socket = new WebSocket(`${protocol}://${location.host}/ws`);
      socketRef.current = socket;
      socket.onmessage = (message) => {
        const payload = JSON.parse(message.data) as Record<string, unknown>;
        if (payload.kind === "ready") {
          setConnected(true);
          void sendCommand("event.subscribe", { topics: ["*"], scope: "global" });
          void refreshSessions();
        } else if (payload.kind === "event") {
          handleEvent(payload.event as CoreEvent);
        } else if (payload.kind === "response") {
          const pending = pendingRef.current.get(String(payload.id));
          if (pending) {
            pendingRef.current.delete(String(payload.id));
            payload.error ? pending.reject(new Error(String((payload.error as { message: string }).message))) : pending.resolve((payload.result as Record<string, unknown>) ?? {});
          }
        }
      };
      socket.onclose = () => {
        setConnected(false);
        for (const pending of pendingRef.current.values()) pending.reject(new Error("Connection closed"));
        pendingRef.current.clear();
        if (!disposed) retry = window.setTimeout(connect, 1500);
      };
    };
    connect();
    return () => {
      disposed = true;
      if (retry) clearTimeout(retry);
      socketRef.current?.close();
    };
  }, [handleEvent, refreshSessions, sendCommand]);

  useEffect(() => {
    if (followOutputRef.current) {
      bottomRef.current?.scrollIntoView({ block: "end" });
    }
  }, [timeline]);

  useEffect(() => {
    followOutputRef.current = true;
    setShowLatest(false);
    requestAnimationFrame(() => bottomRef.current?.scrollIntoView({ block: "end" }));
  }, [activeSession]);

  const handleConversationScroll = () => {
    const container = conversationRef.current;
    if (!container) return;
    const distanceFromBottom = container.scrollHeight - container.scrollTop - container.clientHeight;
    const nearBottom = distanceFromBottom < 96;
    followOutputRef.current = nearBottom;
    setShowLatest(!nearBottom);
    setShowTop(container.scrollTop > 360);
  };

  const scrollToLatest = () => {
    followOutputRef.current = true;
    setShowLatest(false);
    bottomRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  };

  const scrollToTop = () => {
    followOutputRef.current = false;
    conversationRef.current?.scrollTo({ top: 0, behavior: "smooth" });
  };

  const createSession = () => {
    const current = sessions.find((session) => session.id === activeSession);
    setWorkspaceInput(current?.workspace_path || recentWorkspaces[0]?.workspace_path || "");
    setWorkspaceError("");
    setWorkspaceDialog(true);
  };

  const openWorkspace = async (workspacePath: string) => {
    if (openingWorkspace) return;
    setWorkspaceError("");
    setOpeningWorkspace(true);
    try {
      const result = await sendCommand("session.create", {
        mode: "chat",
        title: "",
        workspace_path: workspacePath.trim(),
      });
      const requestedWorkspace = workspacePath.trim();
      const acceptedWorkspace = String(result.workspace_path ?? "");
      if (requestedWorkspace && !acceptedWorkspace) {
        throw new Error("The running Core is outdated and ignored the workspace. Restart kama-core, then try again.");
      }
      const id = String(result.session_id);
      setActiveSession(id);
      setTimeline([]);
      setWorkspaceDialog(false);
      await refreshSessions();
    } catch (error) {
      setWorkspaceError(error instanceof Error ? error.message : "Unable to open workspace");
    } finally {
      setOpeningWorkspace(false);
    }
  };

  const confirmWorkspace = (event: FormEvent) => {
    event.preventDefault();
    void openWorkspace(workspaceInput);
  };

  const openSession = async (session: Session) => {
    setActiveSession(session.id);
    setTimeline([]);
    const result = await sendCommand("session.get_history", { session_id: session.id });
    const history = (result.messages as Array<{ role: string; content: unknown }>) ?? [];
    setTimeline(historyToTimeline(history));
  };

  const submit = async (event?: FormEvent) => {
    event?.preventDefault();
    const content = input.trim();
    if (!content || running) return;
    let sessionId = activeSession;
    if (!sessionId) {
      const created = await sendCommand("session.create", { mode: "chat", title: content.slice(0, 40) });
      sessionId = String(created.session_id);
      setActiveSession(sessionId);
    }
    setInput("");
    try {
      await sendCommand("session.send_message", { session_id: sessionId, content });
    } catch (error) {
      setRunning(false);
      setTimeline((items) => [...items, { kind: "status", id: commandId(), text: error instanceof Error ? error.message : "Request failed", tone: "bad" }]);
    }
  };

  const handleKey = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      void submit();
    }
  };

  const decide = async (toolUseId: string, decision: string) => {
    await sendCommand("permission.respond", { tool_use_id: toolUseId, decision });
    setTimeline((items) => items.map((item) => item.kind === "permission" && item.toolUseId === toolUseId ? { ...item, resolved: decision } : item));
  };

  return (
    <div className="shell">
      <aside className="sidebar">
        <div className="brand"><span className="brand-mark">K</span><span>KamaClaude</span></div>
        <button className="new-button" onClick={createSession} disabled={!connected}><span>＋</span> Open workspace <kbd>⌘ K</kbd></button>
        <div className="section-label">RECENT SESSIONS</div>
        <nav className="session-list">
          {sessions.map((session) => (
            <button key={session.id} className={`session-item ${activeSession === session.id ? "active" : ""}`} onClick={() => void openSession(session)}>
              <span className="session-icon">◇</span><span className="session-copy"><strong>{session.title || "Untitled session"}</strong><small>{shortTime(session.updated_at)} · {session.run_ids.length} runs</small></span>
            </button>
          ))}
        </nav>
        <div className="sidebar-footer"><span className={`status-dot ${connected ? "online" : ""}`} /><span>{connected ? "Core connected" : "Reconnecting…"}</span><span className="version">v0.1</span></div>
      </aside>

      <main className="workspace">
        <header className="topbar">
          <div><h1>{sessions.find((session) => session.id === activeSession)?.title || "Agent workspace"}</h1><p>{sessions.find((session) => session.id === activeSession)?.workspace_path || "Open a project directory to begin"}</p></div>
          <div className="runtime"><div><span>MODEL</span><strong>{model}</strong></div><div className="context"><span>CONTEXT</span><strong>{contextPct}%</strong><i><b style={{ width: `${contextPct}%` }} /></i></div></div>
        </header>

        <div className="conversation-wrap">
          <section className="conversation" ref={conversationRef} onScroll={handleConversationScroll}>
            {timeline.length === 0 ? (
              <div className="empty-state">
                <div className="orb"><span>K</span></div>
                <p className="eyebrow">LOCAL AGENT RUNTIME</p>
                <h2>What should we build?</h2>
                <p>Plan a feature, inspect a repository, or delegate a complex task. You stay in control of every tool call.</p>
                <div className="suggestions">
                  {["Review this repository and map its architecture", "Create a plan, then implement the first milestone", "Find a bug and explain the safest fix"].map((text) => <button key={text} onClick={() => setInput(text)}><span>↗</span>{text}</button>)}
                </div>
              </div>
            ) : (
              <div className="timeline">
                {timeline.map((item) => <Timeline key={item.id} item={item} decide={decide} />)}
                <div ref={bottomRef} className="bottom-anchor" />
              </div>
            )}
          </section>
          <div className="scroll-actions" aria-label="Conversation navigation">
            {showTop && <button className="scroll-button top" onClick={scrollToTop} aria-label="Back to top" title="Back to top">↑</button>}
            {showLatest && <button className="latest-button" onClick={scrollToLatest}><span>↓</span> Back to latest</button>}
          </div>
        </div>

        <form className="composer-wrap" onSubmit={(event) => void submit(event)}>
          <div className="composer">
            <textarea value={input} onChange={(event) => setInput(event.target.value)} onKeyDown={handleKey} placeholder={activeSession ? "Continue the task…" : "Give KamaClaude a goal…"} rows={2} />
            <div className="composer-meta"><span><kbd>/</kbd> skills</span><span><kbd>⇧ ↵</kbd> new line</span></div>
            <button aria-label="Send message" disabled={!input.trim() || running || !connected}>{running ? <span className="spinner" /> : "↑"}</button>
          </div>
          <p className="disclaimer">KamaClaude can modify files and run commands. Review permission requests carefully.</p>
        </form>
      </main>
      {workspaceDialog && (
        <div className="dialog-backdrop" role="presentation" onMouseDown={() => setWorkspaceDialog(false)}>
          <form className="workspace-dialog" onSubmit={(event) => void confirmWorkspace(event)} onMouseDown={(event) => event.stopPropagation()}>
            <div className="dialog-icon">◇</div>
            <div><p className="dialog-eyebrow">NEW SESSION</p><h2>Open a workspace</h2><p className="dialog-help">Enter the absolute path of the project this agent may access. File tools will be confined to this directory.</p></div>
            {recentWorkspaces.length > 0 && <section className="recent-workspaces" aria-label="Recent workspaces">
              <p>RECENT WORKSPACES</p>
              <div className="recent-workspace-list">
                {recentWorkspaces.map((workspace) => <button
                  type="button"
                  className={workspaceInput === workspace.workspace_path ? "selected" : ""}
                  disabled={openingWorkspace || !connected}
                  key={workspace.workspace_path}
                  onClick={() => {
                    setWorkspaceInput(workspace.workspace_path);
                    void openWorkspace(workspace.workspace_path);
                  }}
                >
                  <span className="workspace-folder">▱</span>
                  <span className="workspace-copy"><strong>{workspaceName(workspace.workspace_path)}</strong><small>{workspace.workspace_path}</small></span>
                  <time>{shortTime(workspace.updated_at)}</time>
                </button>)}
              </div>
            </section>}
            {recentWorkspaces.length > 0 && <div className="dialog-divider"><span>OR ENTER A PATH</span></div>}
            <label htmlFor="workspace-path">Project path</label>
            <input id="workspace-path" autoFocus={recentWorkspaces.length === 0} value={workspaceInput} onChange={(event) => setWorkspaceInput(event.target.value)} placeholder="/Users/you/projects/my-app" />
            <p className="path-hint">Leave empty to use the directory where kama-core was started.</p>
            {workspaceError && <p className="dialog-error">{workspaceError}</p>}
            <div className="dialog-actions"><button type="button" onClick={() => setWorkspaceDialog(false)}>Cancel</button><button className="primary" disabled={!connected || openingWorkspace}>{openingWorkspace ? "Opening…" : "Open workspace"}</button></div>
          </form>
        </div>
      )}
    </div>
  );
}

function Timeline({ item, decide }: { item: TimelineItem; decide: (id: string, decision: string) => Promise<void> }) {
  if (item.kind === "user") return <article className="message user"><div className="avatar">Y</div><div><label>You</label><p>{item.content}</p></div></article>;
  if (item.kind === "assistant") return <article className="message assistant"><div className="avatar agent">K</div><div><label>KamaClaude {item.streaming && <span className="live">thinking</span>}</label><div className="markdown"><ReactMarkdown>{item.content || "Working…"}</ReactMarkdown></div>{item.final && item.content && <div className="response-finished" role="status" aria-label="Response complete"><span /></div>}</div></article>;
  if (item.kind === "tool") return <details className={`tool-card ${item.error ? "error" : ""}`}><summary><span className="tool-symbol">⌘</span><div><strong>{item.name}</strong><small>{JSON.stringify(item.params).slice(0, 90)}</small></div><span className="tool-state">{item.error ? "failed" : item.output !== undefined ? item.elapsed !== undefined ? `${item.elapsed} ms` : "done" : "running"}</span></summary>{(item.output || item.error) && <pre>{item.error || item.output}</pre>}</details>;
  if (item.kind === "permission") return <div className="permission-card"><div className="shield">!</div><div className="permission-copy"><strong>Permission required</strong><p><b>{item.name}</b> wants to run · {item.preview}</p>{item.resolved ? <span className="resolved">Resolved · {item.resolved}</span> : <div className="permission-actions"><button onClick={() => void decide(item.toolUseId, "allow_once")}>Allow once</button><button onClick={() => void decide(item.toolUseId, "always_allow")}>Always allow</button><button className="deny" onClick={() => void decide(item.toolUseId, "deny_once")}>Deny</button></div>}</div></div>;
  return <div className={`system-line ${item.tone ?? ""}`}><span />{item.text}</div>;
}

export default App;
