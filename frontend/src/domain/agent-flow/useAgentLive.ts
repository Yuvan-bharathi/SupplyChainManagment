import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  agentLiveApi,
  readServerSentEvents,
  type AgentEvent,
  type AuditEntry,
  type AgentLiveStatus,
  type IntakeEmail,
  type LiveOrder,
} from '@/services/api/agentLiveApi';
import { ApiError } from '@/services/api/client';
import { buildLiveTrace, type LiveBundle, type LiveTrace } from './liveModel';

export type StreamState = 'off' | 'connecting' | 'live' | 'polling';

const STATUS_POLL_MS = 30_000;
const EVENT_POLL_MS = 10_000;
const STREAM_RETRY_MS = 30_000;
const LIST_REFRESH_DEBOUNCE_MS = 1_200;
const FEED_SIZE = 12;

export const errorText = (e: unknown): string =>
  e instanceof ApiError ? `${e.message}${e.code ? ` (${e.code})` : ''}` : e instanceof Error ? e.message : String(e);

export interface AgentLive {
  status: AgentLiveStatus | null;
  statusError: string | null;
  orders: LiveOrder[];
  ordersError: string | null;
  emailsByOrder: Record<string, IntakeEmail>;
  selectedId: string | null;
  select: (orderId: string) => void;
  bundle: LiveBundle | null;
  trace: LiveTrace | null;
  bundleLoading: boolean;
  bundleError: string | null;
  feed: AgentEvent[];
  freshOrderIds: Set<string>;
  stream: StreamState;
  refreshAll: () => void;
  refreshSelected: () => void;
}

/** Live data for the Agent Flow page. Does nothing while `enabled` is false. */
export function useAgentLive(enabled: boolean): AgentLive {
  const [status, setStatus] = useState<AgentLiveStatus | null>(null);
  const [statusError, setStatusError] = useState<string | null>(null);
  const [orders, setOrders] = useState<LiveOrder[]>([]);
  const [ordersError, setOrdersError] = useState<string | null>(null);
  const [emails, setEmails] = useState<IntakeEmail[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [bundle, setBundle] = useState<LiveBundle | null>(null);
  const [bundleLoading, setBundleLoading] = useState(false);
  const [bundleError, setBundleError] = useState<string | null>(null);
  const [feed, setFeed] = useState<AgentEvent[]>([]);
  const [freshOrderIds, setFresh] = useState<Set<string>>(new Set());
  const [stream, setStream] = useState<StreamState>('off');

  const selectedRef = useRef<string | null>(null);
  const listTimer = useRef<number | null>(null);

  const loadStatus = useCallback(async () => {
    try {
      setStatus(await agentLiveApi.status());
      setStatusError(null);
    } catch (e) {
      setStatusError(errorText(e));
    }
  }, []);

  const ordersRef = useRef<LiveOrder[]>([]);
  // One load per order at a time; refreshes requested meanwhile are merged into one follow-up load.
  const inflight = useRef<{ orderId: string; again: boolean } | null>(null);

  const loadBundle = useCallback(async function load(orderId: string, quiet = false): Promise<void> {
    if (inflight.current?.orderId === orderId) {
      inflight.current.again = true;
      return;
    }
    const mine = { orderId, again: false };
    inflight.current = mine;
    const current = () => selectedRef.current === orderId;
    if (!quiet) {
      setBundleLoading(true);
      setBundleError(null);
    }
    try {
      const detailP = agentLiveApi.order(orderId);
      detailP.catch(() => undefined);
      // Audit and explanation answer in about a second; the order detail can take several. Draw the path
      // from the list row first, then swap in the detail when it arrives.
      const [audit, explanation] = await Promise.all([
        agentLiveApi.audit(orderId).catch(() => [] as AuditEntry[]),
        agentLiveApi.explanation(orderId).catch(() => null),
      ]);
      const row = ordersRef.current.find((o) => o.order_id === orderId);
      if (current()) {
        setBundle((prev) => {
          const order = prev && prev.order.order_id === orderId ? prev.order : row;
          return order ? { order, audit: audit ?? [], explanation } : prev;
        });
      }
      const detail = await detailP;
      if (current()) {
        setBundle({ order: detail, audit: audit ?? [], explanation });
        setBundleError(null);
      }
    } catch (e) {
      if (current()) setBundleError(errorText(e));
    } finally {
      if (inflight.current === mine) inflight.current = null;
      if (current()) setBundleLoading(false);
      if (mine.again && current()) void load(orderId, true);
    }
  }, []);

  const select = useCallback(
    (orderId: string) => {
      selectedRef.current = orderId;
      setSelectedId(orderId);
      setFresh((s) => {
        if (!s.has(orderId)) return s;
        const n = new Set(s);
        n.delete(orderId);
        return n;
      });
      void loadBundle(orderId);
    },
    [loadBundle],
  );

  const loadLists = useCallback(async () => {
    try {
      const [list, inbox] = await Promise.all([agentLiveApi.orders(50), agentLiveApi.inbox(60).catch(() => [] as IntakeEmail[])]);
      ordersRef.current = list ?? [];
      setOrders(list ?? []);
      setEmails(inbox ?? []);
      setOrdersError(null);
      if (!selectedRef.current && list?.length) select(list[0].order_id);
    } catch (e) {
      setOrdersError(errorText(e));
    }
  }, [select]);

  const scheduleListRefresh = useCallback(() => {
    if (listTimer.current !== null) return;
    listTimer.current = window.setTimeout(() => {
      listTimer.current = null;
      void loadLists();
    }, LIST_REFRESH_DEBOUNCE_MS);
  }, [loadLists]);

  const onEvent = useCallback(
    (ev: AgentEvent) => {
      setFeed((f) => (f.some((x) => x.event_id === ev.event_id) ? f : [ev, ...f].slice(0, FEED_SIZE)));
      if (ev.order_id && ev.event_type === 'order.received') {
        setFresh((s) => new Set(s).add(ev.order_id as string));
      }
      scheduleListRefresh();
      if (ev.order_id && ev.order_id === selectedRef.current) void loadBundle(ev.order_id, true);
      if (!ev.order_id && ev.entity_type === 'proposal' && selectedRef.current) void loadBundle(selectedRef.current, true);
    },
    [scheduleListRefresh, loadBundle],
  );

  // Status + lists when switched on; status re-checked periodically (heartbeat age, degraded mode).
  useEffect(() => {
    if (!enabled) return;
    const first = window.setTimeout(() => {
      void loadStatus();
      void loadLists();
    }, 0);
    const t = window.setInterval(() => void loadStatus(), STATUS_POLL_MS);
    return () => {
      window.clearTimeout(first);
      window.clearInterval(t);
    };
  }, [enabled, loadStatus, loadLists]);

  const reachable = Boolean(status?.reachable);

  // Event stream with a polling fallback. New orders and state changes arrive here within seconds.
  useEffect(() => {
    if (!enabled || !reachable) return;
    let stopped = false;
    let lastId: string | undefined;
    let pollTimer: number | null = null;
    let retryTimer: number | null = null;
    const ctrl = new AbortController();

    const handle = (raw: string, id?: string) => {
      if (id) lastId = id;
      try {
        const ev = JSON.parse(raw) as AgentEvent;
        if (typeof ev.event_id === 'number') onEvent(ev);
      } catch {
        /* heartbeat or non-JSON keep-alive */
      }
    };

    const poll = async () => {
      if (stopped) return;
      try {
        if (lastId === undefined) {
          // Start from "now": skip to the newest event id without replaying history into the feed.
          let cursor = 0;
          for (let page = 0; page < 50; page++) {
            const rows = await agentLiveApi.events(cursor, 500);
            if (!rows?.length) break;
            cursor = rows[rows.length - 1].event_id;
            if (rows.length < 500) break;
          }
          lastId = String(cursor);
        }
        const rows = await agentLiveApi.events(Number(lastId), 100);
        for (const ev of rows ?? []) {
          lastId = String(ev.event_id);
          onEvent(ev);
        }
      } catch {
        /* keep polling */
      }
      if (!stopped) pollTimer = window.setTimeout(poll, EVENT_POLL_MS);
    };

    const connect = async () => {
      if (stopped) return;
      setStream('connecting');
      try {
        const res = await agentLiveApi.eventStream(ctrl.signal, lastId);
        if (pollTimer !== null) window.clearTimeout(pollTimer);
        pollTimer = null;
        setStream('live');
        for await (const msg of readServerSentEvents(res.body as ReadableStream<Uint8Array>)) {
          if (stopped) return;
          if (msg.event === 'heartbeat') {
            if (msg.id) lastId = msg.id;
            continue;
          }
          if (msg.data) handle(msg.data, msg.id);
        }
        throw new Error('stream ended');
      } catch {
        if (stopped) return;
        setStream('polling');
        if (pollTimer === null) void poll();
        retryTimer = window.setTimeout(connect, STREAM_RETRY_MS);
      }
    };

    void connect();
    return () => {
      stopped = true;
      ctrl.abort();
      if (pollTimer !== null) window.clearTimeout(pollTimer);
      if (retryTimer !== null) window.clearTimeout(retryTimer);
      setStream('off');
    };
  }, [enabled, reachable, onEvent]);

  useEffect(
    () => () => {
      if (listTimer.current !== null) window.clearTimeout(listTimer.current);
    },
    [],
  );

  const emailsByOrder = useMemo(() => {
    const m: Record<string, IntakeEmail> = {};
    for (const e of emails) if (e.order_id && !m[e.order_id]) m[e.order_id] = e;
    return m;
  }, [emails]);

  const trace = useMemo(() => (bundle && bundle.order.order_id === selectedId ? buildLiveTrace(bundle) : null), [bundle, selectedId]);

  return {
    status,
    statusError,
    orders,
    ordersError,
    emailsByOrder,
    selectedId,
    select,
    bundle,
    trace,
    bundleLoading,
    bundleError,
    feed,
    freshOrderIds,
    stream,
    refreshAll: () => {
      void loadStatus();
      void loadLists();
      if (selectedRef.current) void loadBundle(selectedRef.current);
    },
    refreshSelected: () => {
      if (selectedRef.current) void loadBundle(selectedRef.current, true);
    },
  };
}
